"""Hardened apt/dpkg install with diagnose → repair → retry (live USB friendly)."""

from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from osagent.tools.linux_exec import package_manager, root_prefix, run_cmd, which

_SAFE_PKG = re.compile(r"^[a-z0-9][a-z0-9.+_-]*$", re.I)

_OFFICE_EXPAND: dict[str, tuple[str, ...]] = {
    "libreoffice": (
        "libreoffice-writer",
        "libreoffice-calc",
        "libreoffice-impress",
        "libreoffice-gtk3",
    ),
    "libreoffice-still": (
        "libreoffice-writer",
        "libreoffice-calc",
        "libreoffice-impress",
        "libreoffice-gtk3",
    ),
    "office": (
        "libreoffice-writer",
        "libreoffice-calc",
        "libreoffice-impress",
        "libreoffice-gtk3",
    ),
}

# Friendly names users say → real Debian package ids (Bookworm / PicoSoul)
_PKG_ALIASES: dict[str, tuple[str, ...]] = {
    **_OFFICE_EXPAND,
    "brave": ("brave-browser",),
    "firefox": ("firefox-esr", "firefox"),
    "pdf": ("evince",),
    "pdf-viewer": ("evince",),
    "photo": ("eog",),
    "photos": ("eog",),
    "image-viewer": ("eog",),
    "media": ("vlc",),
    "player": ("vlc",),
    "video": ("vlc",),
    # PicoSurf .deb Package: pico-surf (also try legacy ids)
    "picosurf": ("pico-surf", "picosurf"),
    "pico-surf": ("pico-surf", "picosurf"),
}

# Never rely on /var/log/apt on live USB (RO / ESTALE overlay handles).
_APT_LOG_DIR = Path("/tmp/picosoul-apt-logs")
_VAR_LOG_APT_BIND = Path("/tmp/picosoul-var-log-apt")
_APT_CONF = Path("/tmp/picosoul-apt.conf")
_CLASSIC_APT_LOG = Path("/var/log/apt")
_CLASSIC_TERM = Path("/var/log/apt/term.log")
_PICOSOUL_DEBIAN_LIST = Path("/etc/apt/sources.list.d/picosoul-debian.list")
# apt .deb downloads — never $HOME/Downloads (home layout is user files only)
_PICOSOUL_APT_ARCHIVES = Path("/var/lib/picosoul/apt-archives")
_PICOSOUL_APT_ARCHIVES_TMP = Path("/tmp/picosoul-apt-archives")

# Packages that definitely exist on Debian Bookworm — "Unable to locate" almost
# always means empty/cdrom-only apt sources, not a typo.
_KNOWN_DEBIAN_PKGS = frozenset(
    {
        "libwebkit2gtk-4.1-0",
        "libgtk-3-0",
        "libayatana-appindicator3-1",
        "librsvg2-2",
        "ca-certificates",
        "curl",
        "wget",
        "firefox-esr",
        "vlc",
        "evince",
        "eog",
    }
)


@dataclass
class InstallAttempt:
    n: int
    action: str
    ok: bool
    detail: str = ""


@dataclass
class InstallReport:
    ok: bool
    message: str
    packages: list[str] = field(default_factory=list)
    installed: list[str] = field(default_factory=list)
    attempts: list[InstallAttempt] = field(default_factory=list)
    diagnosis: list[str] = field(default_factory=list)


def _apt_prefix() -> list[str]:
    return root_prefix()


def apt_prefix() -> list[str]:
    """Public: sudo -n when needed."""
    return _apt_prefix()


def _env() -> dict[str, str]:
    env = {
        "DEBIAN_FRONTEND": "noninteractive",
        "APT_LISTCHANGES_FRONTEND": "none",
        "NEEDRESTART_MODE": "a",
    }
    # Force our apt.conf (overrides /etc/apt absolute Dir::Log paths)
    if _APT_CONF.is_file():
        env["APT_CONFIG"] = str(_APT_CONF)
    return env


def apt_env() -> dict[str, str]:
    """Public noninteractive apt environment (includes APT_CONFIG when set)."""
    return _env()


def _run(
    argv: list[str], *, timeout: int = 600, capture: bool = True
) -> tuple[int, str, str]:
    return run_cmd(argv, timeout=timeout, env=_env(), capture=capture)


def _safe_is_file(path: Path) -> bool:
    try:
        return path.is_file()
    except OSError:
        return False


def _safe_is_dir(path: Path) -> bool:
    try:
        return path.is_dir()
    except OSError:
        return False


def _path_broken(path: Path) -> str | None:
    """Return error string if path is RO / ESTALE / unusable; else None."""
    try:
        if path.exists():
            if path.is_dir():
                probe = path / ".picosoul_write_probe"
                probe.write_text("ok", encoding="utf-8")
                probe.unlink(missing_ok=True)
            else:
                # file: try append open
                with path.open("a", encoding="utf-8"):
                    pass
        return None
    except OSError as exc:
        return str(exc)


def _looks_stale_or_bad_log(text: str) -> bool:
    t = (text or "").lower()
    keys = (
        "stale file handle",
        "errno 116",
        "[errno 116]",
        "estale",
        "read-only file system",
        "readonly file system",
        "errno 30",
        "[errno 30]",
        "erofs",
    )
    if any(k in t for k in keys):
        return True
    if "term.log" in t and ("error" in t or "oserror" in t or "errno" in t):
        return True
    return "oserror" in t and ("log" in t or "stale" in t or "read-only" in t)


def _ensure_apt_log_dir() -> Path:
    try:
        _APT_LOG_DIR.mkdir(parents=True, exist_ok=True)
        probe = _APT_LOG_DIR / ".write_probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
        (_APT_LOG_DIR / "term.log").touch(exist_ok=True)
        (_APT_LOG_DIR / "history.log").touch(exist_ok=True)
        (_APT_LOG_DIR / "dpkg.log").touch(exist_ok=True)
    except OSError:
        return Path("/tmp")
    return _APT_LOG_DIR


def _write_apt_conf(log_dir: Path) -> None:
    """Drop-in apt config: logs off broken /var/log/apt + no PDiffs (MergeList fix)."""
    archives = apt_archives_dir()
    body = (
        f'Dir::Log "{log_dir}";\n'
        f'Dir::Log::Terminal "{log_dir / "term.log"}";\n'
        f'Dir::Log::History "{log_dir / "history.log"}";\n'
        f'DPkg::Log "{log_dir / "dpkg.log"}";\n'
        f'Dir::Cache::Archives "{archives}";\n'
        'APT::Get::Assume-Yes "true";\n'
        'Dpkg::Use-Pty "0";\n'
        # PDiffs leave truncated Packages files → MergeList / no Package: header
        'Acquire::PDiffs "false";\n'
        'Acquire::Retries "3";\n'
        'APT::Get::List-Cleanup "true";\n'
        'Acquire::Languages "none";\n'
    )
    try:
        _APT_CONF.write_text(body, encoding="utf-8")
    except OSError:
        pass


def apt_archives_dir() -> Path:
    """Writable dir for .deb downloads — never user Downloads/home layout."""
    for cand in (_PICOSOUL_APT_ARCHIVES, _PICOSOUL_APT_ARCHIVES_TMP, Path("/tmp")):
        try:
            cand.mkdir(parents=True, exist_ok=True)
            probe = cand / ".write_probe"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink(missing_ok=True)
            return cand
        except OSError:
            continue
    return Path("/tmp")


def _apt_log_opts() -> list[str]:
    log_dir = _ensure_apt_log_dir()
    archives = apt_archives_dir()
    _write_apt_conf(log_dir)
    # Absolute paths — relative Terminal= still breaks when conf.d sets absolutes
    return [
        "-o",
        f"Dir::Log={log_dir}",
        "-o",
        f"Dir::Log::Terminal={log_dir / 'term.log'}",
        "-o",
        f"Dir::Log::History={log_dir / 'history.log'}",
        "-o",
        f"DPkg::Log={log_dir / 'dpkg.log'}",
        "-o",
        f"Dir::Cache::Archives={archives}",
        "-o",
        "Acquire::PDiffs=false",
        "-o",
        "Acquire::Retries=3",
        "-o",
        "APT::Get::List-Cleanup=true",
        "-o",
        "Acquire::Languages=none",
    ]


def apt_log_opts() -> list[str]:
    """Public apt-get -o flags redirecting logs off broken /var/log/apt."""
    return _apt_log_opts()


def _dpkg_log_args() -> list[str]:
    log_dir = _ensure_apt_log_dir()
    return [f"--log={log_dir / 'dpkg.log'}"]


def _mountpoint(path: Path) -> bool:
    code, out, _ = _run(["mountpoint", "-q", str(path)], timeout=5)
    if code == 0:
        return True
    # mountpoint may be missing — parse /proc/mounts
    try:
        text = Path("/proc/mounts").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    target = str(path)
    return any(f" {target} " in ln for ln in text.splitlines())


def repair_var_log_apt() -> InstallAttempt:
    """
    Replace broken /var/log/apt (ESTALE / RO overlay) with a bind-mount from /tmp.
    This is the real fix when apt keeps opening /var/log/apt/term.log despite -o flags
    (postinst scripts, libapt defaults, conf.d absolute paths).
    """
    prefix = _apt_prefix()
    log_dir = _ensure_apt_log_dir()
    _write_apt_conf(log_dir)
    bits: list[str] = [f"APT_CONFIG→{_APT_CONF}", f"Dir::Log→{log_dir}"]

    # Staging dir for bind
    try:
        _VAR_LOG_APT_BIND.mkdir(parents=True, exist_ok=True)
        (_VAR_LOG_APT_BIND / "term.log").touch(exist_ok=True)
        (_VAR_LOG_APT_BIND / "history.log").touch(exist_ok=True)
        (_VAR_LOG_APT_BIND / "eipp.log.xz").touch(exist_ok=True)
    except OSError as exc:
        bits.append(f"stage_dir: {exc}")

    broken = _path_broken(_CLASSIC_APT_LOG) or _path_broken(_CLASSIC_TERM)
    if broken:
        bits.append(f"detected_broken: {broken}")

    # Always prefer a clean bind over a known-bad /var/log/apt
    if _mountpoint(_CLASSIC_APT_LOG):
        c, o, e = _run([*prefix, "umount", "-l", str(_CLASSIC_APT_LOG)], timeout=30)
        bits.append(f"umount={c}")

    # Ensure mount point directory exists (may fail with ESTALE on the dir itself)
    c, o, e = _run([*prefix, "mkdir", "-p", str(_CLASSIC_APT_LOG)], timeout=15)
    if c != 0:
        # Parent /var/log might allow rename-aside of stale apt dir
        stale_aside = Path("/var/log/apt.stale-picosoul")
        _run(
            [*prefix, "mv", "-f", str(_CLASSIC_APT_LOG), str(stale_aside)],
            timeout=15,
        )
        c2, _, e2 = _run([*prefix, "mkdir", "-p", str(_CLASSIC_APT_LOG)], timeout=15)
        bits.append(f"recreate_apt_dir={c2} {e2 or e or ''}".strip())
    else:
        bits.append("mkdir /var/log/apt ok")

    # Bind mount fresh writable tree
    c, o, e = _run(
        [*prefix, "mount", "--bind", str(_VAR_LOG_APT_BIND), str(_CLASSIC_APT_LOG)],
        timeout=30,
    )
    if c != 0:
        # Fallback: tmpfs directly on /var/log/apt
        c2, o2, e2 = _run(
            [
                *prefix,
                "mount",
                "-t",
                "tmpfs",
                "-o",
                "size=32M,mode=0755",
                "picosoul-aptlog",
                str(_CLASSIC_APT_LOG),
            ],
            timeout=30,
        )
        bits.append(f"tmpfs_mount={c2} {(e2 or o2 or '')[:120]}")
        if c2 == 0:
            _run([*prefix, "touch", str(_CLASSIC_TERM)], timeout=10)
            _run(
                [*prefix, "touch", str(_CLASSIC_APT_LOG / "history.log")],
                timeout=10,
            )
    else:
        bits.append("bind_mount ok")

    # Verify classic path is writable now
    still = _path_broken(_CLASSIC_APT_LOG)
    if still:
        bits.append(f"still_broken: {still}")
        return InstallAttempt(0, "fix_stale_apt_logs", False, "; ".join(bits))
    bits.append("/var/log/apt writable")
    return InstallAttempt(0, "fix_stale_apt_logs", True, "; ".join(bits))


def expand_packages(packages: list[str] | tuple[str, ...]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for raw in packages:
        name = (raw or "").strip().lower()
        if not name:
            continue
        group = _PKG_ALIASES.get(name) or _OFFICE_EXPAND.get(name)
        names = list(group) if group else [name]
        for n in names:
            n = n.strip().lower()
            if not _SAFE_PKG.match(n):
                continue
            if n not in seen:
                seen.add(n)
                out.append(n)
    return out


def _pkg_installed(name: str) -> bool:
    try:
        code, out, _ = _run(
            ["dpkg-query", "-W", "-f=${Status}", name],
            timeout=20,
        )
        return code == 0 and "install ok installed" in (out or "")
    except OSError:
        return False


def pkg_installed(name: str) -> bool:
    """Public: True when dpkg reports install ok installed."""
    return _pkg_installed(name)


def filter_installed_packages(packages: list[str] | tuple[str, ...]) -> list[str]:
    """Keep only packages that are currently installed."""
    return [p for p in expand_packages(list(packages)) if _pkg_installed(p)]


def is_missing_package_error(text: str) -> bool:
    """True when apt failed because the package name is unknown / not installed."""
    blob = (text or "").lower()
    if any(
        s in blob
        for s in (
            "temporary failure resolving",
            "could not resolve",
            "network is unreachable",
            "failed to fetch",
            "connection failed",
        )
    ):
        return False
    return any(
        s in blob
        for s in (
            "unable to locate package",
            "has no installation candidate",
            "couldn't find any package",
            "is not installed, so not removed",
            "is not installed, so not purged",
            "is not installed",
        )
    )


def _apt_lock_held(path: str) -> bool:
    """True only when another process holds the apt/dpkg flock (not mere file presence)."""
    # fuser exits 0 when something has the file open
    for argv in (
        [*_apt_prefix(), "fuser", "-v", path],
        ["fuser", path],
    ):
        try:
            code, out, err = _run(argv, timeout=8)
        except OSError:
            continue
        blob = ((out or "") + "\n" + (err or "")).strip()
        if code == 0 and blob:
            # fuser prints PIDs; ignore empty noise
            if re.search(r"\b\d{2,}\b", blob):
                return True
    # Non-blocking flock probe (works when we can open the lock file)
    try:
        import fcntl

        fd = os.open(path, os.O_RDWR)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            fcntl.flock(fd, fcntl.LOCK_UN)
            return False
        except BlockingIOError:
            return True
        finally:
            os.close(fd)
    except OSError:
        return False


def diagnose() -> list[str]:
    notes: list[str] = []
    for mount in ("/", "/var", "/var/cache/apt", "/tmp"):
        try:
            st = os.statvfs(mount)
            free_mb = (st.f_bavail * st.f_frsize) // (1024 * 1024)
            notes.append(f"free_space {mount}={free_mb}MiB")
            if free_mb < 400 and mount in {"/", "/var", "/var/cache/apt"}:
                notes.append(
                    f"LOW_SPACE on {mount} ({free_mb}MiB) — LibreOffice needs "
                    "~500MB+ free; enable persistence or free space"
                )
        except OSError as exc:
            notes.append(f"statvfs {mount}: {exc}")

    broken = _path_broken(_CLASSIC_APT_LOG) or _path_broken(_CLASSIC_TERM)
    if broken:
        notes.append(f"STALE_OR_BAD_LOG /var/log/apt: {broken}")

    corrupt = apt_lists_corrupt_reason()
    if corrupt:
        notes.append(f"corrupt_apt_lists: {corrupt}")

    triggers = Path("/var/lib/dpkg/triggers")
    lock = Path("/var/lib/dpkg/triggers/Lock")
    try:
        if not triggers.is_dir():
            notes.append("DPKG_TRIGGERS_MISSING /var/lib/dpkg/triggers")
        elif lock.exists() and not lock.is_file():
            notes.append("DPKG_TRIGGERS_LOCK_NOT_FILE /var/lib/dpkg/triggers/Lock")
    except OSError as exc:
        notes.append(f"dpkg_triggers_check: {exc}")

    for lock in (
        "/var/lib/dpkg/lock-frontend",
        "/var/lib/dpkg/lock",
        "/var/cache/apt/archives/lock",
        "/var/lib/apt/lists/lock",
    ):
        try:
            if not Path(lock).exists():
                continue
            # Lock *files* always exist on Debian — only report when held.
            if _apt_lock_held(lock):
                notes.append(f"lock_held {lock}")
        except OSError as exc:
            notes.append(f"lock_check {lock}: {exc}")

    try:
        _, out, err = _run(
            [*_apt_prefix(), "dpkg", *_dpkg_log_args(), "--audit"],
            timeout=60,
        )
        blob = ((out or "") + "\n" + (err or "")).strip()
        if blob:
            notes.append("dpkg_audit: " + blob[:400])
    except OSError as exc:
        notes.append(f"dpkg_audit_error: {exc}")

    # Only read OUR logs — never touch classic term.log (ESTALE)
    for log in (
        str(_APT_LOG_DIR / "term.log"),
        str(_APT_LOG_DIR / "dpkg.log"),
        str(_VAR_LOG_APT_BIND / "term.log"),
    ):
        path = Path(log)
        if not _safe_is_file(path):
            continue
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()[-30:]
            interesting = [
                ln
                for ln in lines
                if re.search(
                    r"error|failed|dpkg returned|not enough|read-only|stale",
                    ln,
                    re.I,
                )
            ]
            if interesting:
                notes.append(f"{log}: " + " | ".join(interesting[-5:])[:500])
        except OSError as exc:
            notes.append(f"log_read {log}: {exc}")

    return notes


def _debian_codename() -> str:
    path = Path("/etc/os-release")
    try:
        raw = path.read_text(encoding="utf-8", errors="replace") if path.is_file() else ""
    except OSError:
        raw = ""
    for line in raw.splitlines():
        if line.startswith("VERSION_CODENAME="):
            return line.split("=", 1)[1].strip().strip('"') or "bookworm"
    return "bookworm"


def _iter_apt_source_files() -> list[Path]:
    out: list[Path] = []
    main = Path("/etc/apt/sources.list")
    if main.is_file():
        out.append(main)
    d = Path("/etc/apt/sources.list.d")
    if d.is_dir():
        try:
            for p in sorted(d.iterdir()):
                if p.suffix in {".list", ".sources"} and p.is_file():
                    out.append(p)
        except OSError:
            pass
    return out


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def debian_online_sources_present() -> bool:
    """True when apt is configured for online Debian (not only cdrom)."""
    blob = "\n".join(_read_text(p) for p in _iter_apt_source_files())
    if not blob.strip():
        return False
    # Active (non-comment) deb line pointing at Debian mirrors
    for ln in blob.splitlines():
        s = ln.strip()
        if not s or s.startswith("#"):
            continue
        low = s.lower()
        if low.startswith("deb ") or low.startswith("uris:"):
            if any(
                m in low
                for m in (
                    "deb.debian.org",
                    "ftp.debian.org",
                    "security.debian.org",
                    "cdn-fastly.deb.debian.org",
                    "mirror.debian.org",
                )
            ):
                return True
    return False


def likely_real_debian_packages(packages: list[str] | tuple[str, ...] | None) -> bool:
    """True if these look like real Debian packages (not user typos)."""
    pkgs = [p for p in (packages or []) if p]
    if not pkgs:
        return False
    if any(p in _KNOWN_DEBIAN_PKGS for p in pkgs):
        return True
    # lib* / gir1.2-* from Debian are almost never typos when apt can't locate them
    if all(re.match(r"^(lib|gir1\.2-|fonts-|python3-)", p) for p in pkgs):
        return True
    return False


def _write_root_file(path: Path, text: str) -> bool:
    """Write file as root (direct write or sudo bash redirect)."""
    import shlex

    prefix = _apt_prefix()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if not prefix:
            path.write_text(text, encoding="utf-8")
            return True
    except OSError:
        pass
    code, _, _ = run_cmd(
        [
            *prefix,
            "bash",
            "-lc",
            f"printf %s {shlex.quote(text)} > {shlex.quote(str(path))}",
        ],
        timeout=15,
        env=_env(),
    )
    return code == 0 and bool(_read_text(path).strip())


def _is_offline_live_source_line(ln: str) -> bool:
    """True for active apt lines that point at the live ISO (breaks big packages)."""
    s = ln.lstrip()
    if not s or s.startswith("#"):
        return False
    low = s.lower()
    if not (low.startswith("deb") or low.startswith("uris:")):
        return False
    return any(
        m in low
        for m in (
            "cdrom:",
            "file:/run/live/medium",
            "file:/lib/live/mount",
            "file:/cdrom",
            "/run/live/medium",
        )
    )


def _is_updates_suite_line(ln: str) -> bool:
    """Active deb line for *-updates (often the MergeList failure suite)."""
    s = ln.lstrip()
    if not s or s.startswith("#"):
        return False
    low = s.lower()
    if not low.startswith("deb"):
        return False
    # bookworm-updates / trixie-updates / stable-updates
    return bool(re.search(r"\b[a-z0-9]+-updates\b", low))


def _picosoul_debian_sources_body(codename: str) -> str:
    """
    Minimal online sources — main + security only.

    Intentionally omit *-updates: that suite's Packages index is what keeps
    corrupting on PicoSoul live (MergeList / no Package: header). WebKit and
    normal apps are in main; security is enough for patches.
    """
    return (
        f"# Managed by PicoSoul — main+security only (no *-updates; avoids MergeList)\n"
        f"deb http://deb.debian.org/debian {codename} main contrib non-free non-free-firmware\n"
        f"deb http://security.debian.org/debian-security {codename}-security main contrib non-free non-free-firmware\n"
    )


def ensure_debian_apt_sources() -> InstallAttempt:
    """
    Ensure live USB can install from deb.debian.org (main+security).

    Disables live-ISO / cdrom / *-updates lines that break apt indexes.
    """
    notes: list[str] = []
    prefix = _apt_prefix()

    for path in list(_iter_apt_source_files()):
        name_low = path.name.lower()
        if "live-media" in name_low or "debian-live" in name_low:
            code, _, _ = _run([*prefix, "rm", "-f", str(path)], timeout=10)
            if code == 0:
                notes.append(f"removed {path.name}")
            continue
        # Our managed file — rewrite cleanly below
        if path.name == _PICOSOUL_DEBIAN_LIST.name:
            continue
        raw = _read_text(path)
        if not raw:
            continue
        lines: list[str] = []
        changed = False
        for ln in raw.splitlines(keepends=True):
            if _is_offline_live_source_line(ln) or _is_updates_suite_line(ln):
                if not ln.lstrip().startswith("#"):
                    lines.append("# " + ln)
                    changed = True
                else:
                    lines.append(ln)
            else:
                lines.append(ln)
        if changed and _write_root_file(path, "".join(lines)):
            notes.append(f"sanitized {path.name}")

    codename = _debian_codename()
    body = _picosoul_debian_sources_body(codename)
    if _write_root_file(_PICOSOUL_DEBIAN_LIST, body):
        notes.append(f"wrote {_PICOSOUL_DEBIAN_LIST.name} ({codename} main+security)")
    else:
        main = Path("/etc/apt/sources.list")
        if not _write_root_file(main, body):
            return InstallAttempt(
                0,
                "ensure_apt_sources",
                False,
                "could not write Debian apt sources (need root)",
            )
        notes.append("wrote sources.list (main+security)")

    ok = debian_online_sources_present()
    return InstallAttempt(
        0,
        "ensure_apt_sources",
        ok,
        "; ".join(notes) if notes else ("ok" if ok else "sources still missing"),
    )


def looks_like_corrupt_lists(text: str) -> bool:
    t = (text or "").lower()
    return any(
        s in t
        for s in (
            "mergelist",
            "section with no package: header",
            "no package: header",
            "package lists or status file could not be parsed",
        )
    )


def apt_lists_corrupt_reason() -> str | None:
    """Return a short reason if /var/lib/apt/lists looks unparseable."""
    lists = Path("/var/lib/apt/lists")
    if not lists.is_dir():
        return None
    try:
        files = list(lists.glob("*_Packages"))
    except OSError as exc:
        return f"lists unreadable: {exc}"
    for path in files:
        try:
            size = path.stat().st_size
        except OSError:
            continue
        if size == 0:
            return f"empty list {path.name}"
        try:
            head = path.read_bytes()[:512]
        except OSError as exc:
            return f"cannot read {path.name}: {exc}"
        if head.lstrip().startswith((b"<", b"{")):
            return f"HTML/JSON junk in {path.name} (corrupt download)"
        # Sample a bit more for Package: headers
        try:
            sample = path.read_bytes()[:8192]
        except OSError:
            sample = head
        if b"Package:" not in sample and size > 64:
            return f"no Package: header in {path.name}"
    return None


def fix_corrupt_apt_lists() -> InstallAttempt:
    """
    Hard-reset /var/lib/apt/lists (never touch dpkg status).

    Classic live-USB failure:
      E: Encountered a section with no Package: header
      E: Problem with MergeList ..._Packages
    """
    prefix = _apt_prefix()
    reason = apt_lists_corrupt_reason() or "force refresh"
    bits = [f"reason={reason}"]

    # Nuclear wipe of indexes + partials (apt recreates on update)
    script = (
        "rm -rf /var/lib/apt/lists /var/lib/apt/lists.d 2>/dev/null; "
        "mkdir -p /var/lib/apt/lists/partial; "
        "chmod 755 /var/lib/apt/lists /var/lib/apt/lists/partial; "
        "true"
    )
    code, out, err = _run([*prefix, "bash", "-lc", script], timeout=60)
    bits.append("reset /var/lib/apt/lists" if code == 0 else f"wipe exit {code}")
    if (err or "").strip():
        bits.append((err or "")[:120])

    still = apt_lists_corrupt_reason()
    if still:
        bits.append(f"still_bad={still}")
        # Delete any leftover *_Packages by name
        _run(
            [
                *prefix,
                "bash",
                "-lc",
                "rm -f /var/lib/apt/lists/*_Packages /var/lib/apt/lists/*_Packages.* "
                "/var/lib/apt/lists/partial/* 2>/dev/null; true",
            ],
            timeout=30,
        )

    ok = code == 0 and apt_lists_corrupt_reason() is None
    return InstallAttempt(0, "fix_corrupt_apt_lists", ok, "; ".join(bits))


def apt_update_healthy(*, force_lists_reset: bool = False) -> InstallAttempt:
    """
    Single clean path: sanitize sources → optional list wipe → apt-get update.

    If bookworm-updates (or any) MergeList returns, sources already omit *-updates
    and PDiffs are off, so a wipe + update should yield parseable indexes.
    """
    notes: list[str] = []
    src = ensure_debian_apt_sources()
    notes.append(src.detail)

    need_wipe = force_lists_reset or bool(apt_lists_corrupt_reason())
    if need_wipe:
        wiped = fix_corrupt_apt_lists()
        notes.append(wiped.detail)

    att = repair_step("apt_update")
    notes.append(att.detail[:200] if att.detail else ("update ok" if att.ok else "update fail"))

    if looks_like_corrupt_lists(att.detail or "") or apt_lists_corrupt_reason():
        notes.append("post-update corrupt — wipe + update again")
        fix_corrupt_apt_lists()
        # Ensure updates suite still disabled (other list files may have been restored)
        ensure_debian_apt_sources()
        att = repair_step("apt_update")
        notes.append(att.detail[:200] if att.detail else "")

    # Final gate: if lists still unreadable, fail clearly
    corrupt = apt_lists_corrupt_reason()
    ok = corrupt is None and not looks_like_corrupt_lists(att.detail or "")
    if corrupt:
        notes.append(f"FAIL {corrupt}")
    return InstallAttempt(
        0,
        "apt_update_healthy",
        ok or att.ok and corrupt is None,
        "; ".join(n for n in notes if n)[:800],
    )


def looks_like_triggers_lock(text: str) -> bool:
    t = (text or "").lower()
    return any(
        s in t
        for s in (
            "unable to open/create triggers lock",
            "triggers lock file",
            "triggers database lock",
            "dpkg_triggers_missing",
            "dpkg_triggers_lock_not_file",
            "dpkg_triggers_unwritable",
        )
    )


def apt_root_ready() -> InstallAttempt:
    """Refuse apt/dpkg unless this process is root or passwordless sudo works."""
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        return InstallAttempt(0, "apt_root", True, "root")
    prefix = _apt_prefix()
    if not prefix:
        return InstallAttempt(
            0,
            "apt_root",
            False,
            "sudo is required for apt/dpkg (live user is not root)",
        )
    code, out, err = _run([*prefix, "id", "-u"], timeout=15)
    uid = (out or "").strip()
    if code != 0 or uid != "0":
        detail = ((err or out) or "sudo -n failed").strip()
        return InstallAttempt(
            0,
            "apt_root",
            False,
            "passwordless sudo is required for apt/dpkg: " + detail[:240],
        )
    return InstallAttempt(0, "apt_root", True, "sudo root")


def dpkg_admin_snapshot() -> str:
    """Short root listing of the dpkg triggers lock, for install errors."""
    prefix = _apt_prefix()
    code, out, err = _run(
        [
            *prefix,
            "bash",
            "-lc",
            "id -u; ls -ld /var/lib/dpkg /var/lib/dpkg/triggers "
            "/var/lib/dpkg/triggers/Lock 2>&1; "
            "stat -c '%F %a %U:%G %n' /var/lib/dpkg/triggers "
            "/var/lib/dpkg/triggers/Lock 2>&1",
        ],
        timeout=15,
    )
    blob = ((out or "") + "\n" + (err or "")).strip()
    if code != 0 and not blob:
        return "dpkg admin snapshot unavailable"
    return blob[:400]


_DPKG_ADMIN_REPAIR = r"""
set -e
if [ "$(id -u)" != 0 ]; then
  echo "not root uid=$(id -u)" >&2
  exit 1
fi
if [ -e /var/lib/dpkg/triggers ] && [ ! -d /var/lib/dpkg/triggers ]; then
  mv /var/lib/dpkg/triggers /var/lib/dpkg/triggers.picosoul-bad
fi
mkdir -p /var/lib/dpkg/info /var/lib/dpkg/updates /var/lib/dpkg/triggers \
  /var/lib/dpkg/parts /var/lib/dpkg/alternatives
chown root:root /var/lib/dpkg /var/lib/dpkg/triggers 2>/dev/null || true
chmod 755 /var/lib/dpkg /var/lib/dpkg/triggers
if [ -e /var/lib/dpkg/triggers/Lock ] && [ ! -f /var/lib/dpkg/triggers/Lock ]; then
  rm -rf /var/lib/dpkg/triggers/Lock
fi
if command -v chattr >/dev/null 2>&1; then
  chattr -i /var/lib/dpkg/triggers/Lock 2>/dev/null || true
fi
touch /var/lib/dpkg/triggers/Lock /var/lib/dpkg/triggers/Unincorp
chown root:root /var/lib/dpkg/triggers/Lock /var/lib/dpkg/triggers/Unincorp 2>/dev/null || true
chmod 600 /var/lib/dpkg/triggers/Lock
# Same open mode dpkg uses for the triggers lock
exec 9<>/var/lib/dpkg/triggers/Lock
exec 9>&-
echo dpkg_admin_ok
"""


def ensure_dpkg_admin() -> InstallAttempt:
    """Make /var/lib/dpkg/triggers/Lock a root-writable regular file."""
    ready = apt_root_ready()
    if not ready.ok:
        return InstallAttempt(0, "ensure_dpkg_admin", False, ready.detail)
    prefix = _apt_prefix()
    code, out, err = _run(
        [*prefix, "bash", "-lc", _DPKG_ADMIN_REPAIR],
        timeout=30,
    )
    detail = ((out or "") + "\n" + (err or "")).strip()
    if code != 0 or "dpkg_admin_ok" not in (out or ""):
        snap = dpkg_admin_snapshot()
        return InstallAttempt(
            0,
            "ensure_dpkg_admin",
            False,
            "cannot prepare dpkg triggers lock: "
            + (detail or f"exit {code}")[:240]
            + (f" | {snap}" if snap else ""),
        )
    return InstallAttempt(0, "ensure_dpkg_admin", True, "dpkg triggers lock ready")


def repair_step(step: str) -> InstallAttempt:
    prefix = _apt_prefix()
    try:
        if step == "wait_locks":
            time.sleep(2)
            return InstallAttempt(0, step, True, "waited for locks")
        if step in {"fix_readonly_logs", "fix_stale_apt_logs"}:
            return repair_var_log_apt()
        if step == "ensure_apt_sources":
            return ensure_debian_apt_sources()
        if step == "fix_corrupt_apt_lists":
            return fix_corrupt_apt_lists()
        if step == "clear_stale_locks":
            running = False
            for pat in ("apt-get", "apt", "dpkg", "unattended-upgr"):
                c, o, _ = _run(["pgrep", "-x", pat], timeout=5)
                if c == 0 and (o or "").strip():
                    running = True
                    break
            if running:
                return InstallAttempt(
                    0, step, False, "apt/dpkg still running — skipped lock clear"
                )
            removed = []
            for lock in (
                "/var/lib/dpkg/lock-frontend",
                "/var/lib/dpkg/lock",
                "/var/cache/apt/archives/lock",
                "/var/lib/apt/lists/lock",
            ):
                try:
                    if Path(lock).exists():
                        c, _, _ = _run([*prefix, "rm", "-f", lock], timeout=10)
                        if c == 0:
                            removed.append(lock)
                except OSError:
                    _run([*prefix, "rm", "-f", lock], timeout=10)
                    removed.append(lock)
            return InstallAttempt(
                0, step, True, "cleared: " + (", ".join(removed) if removed else "none")
            )
        if step == "ensure_dpkg_admin":
            att = ensure_dpkg_admin()
            att.n = 0
            return att
        if step == "dpkg_configure":
            c, out, err = _run(
                [*prefix, "dpkg", *_dpkg_log_args(), "--configure", "-a"],
                timeout=600,
            )
            return InstallAttempt(0, step, c == 0, ((err or out) or "")[-500:])
        if step == "apt_fix_broken":
            c, out, err = _run(
                [*prefix, "apt-get", *_apt_log_opts(), "-y", "-f", "install"],
                timeout=600,
            )
            return InstallAttempt(0, step, c == 0, ((err or out) or "")[-500:])
        if step == "apt_clean":
            c, out, err = _run(
                [*prefix, "apt-get", *_apt_log_opts(), "clean"],
                timeout=120,
            )
            _run([*prefix, "apt-get", *_apt_log_opts(), "autoclean"], timeout=120)
            return InstallAttempt(0, step, c == 0, "cleaned apt caches")
        if step == "apt_update":
            c, out, err = _run(
                [*prefix, "apt-get", *_apt_log_opts(), "update"],
                timeout=300,
            )
            return InstallAttempt(0, step, c == 0, ((err or out) or "")[-400:])
        return InstallAttempt(0, step, False, "unknown repair step")
    except OSError as exc:
        return InstallAttempt(0, step, False, f"OSError: {exc}")


def _install_once(
    packages: list[str], *, no_recommends: bool, stream: bool = False
) -> tuple[bool, str]:
    prefix = _apt_prefix()
    # Refresh conf + opts every attempt
    cmd = [*prefix, "apt-get", *_apt_log_opts(), "install", "-y"]
    if no_recommends:
        cmd.append("--no-install-recommends")
    cmd.extend(["--", *packages])
    # Large stacks (webkit) need more than 15 minutes on slow Wi‑Fi
    timeout = 1200 if any("webkit" in p for p in packages) else 900
    try:
        # Always capture stdout/stderr so failures are diagnosable. Streaming
        # mode used to discard output → Last error became useless "apt-.".
        code, out, err = _run(cmd, timeout=timeout, capture=True)
        blob = ((err or "") + "\n" + (out or "")).strip()
        if stream and blob:
            # Show tail live so long installs do not look hung
            print(blob[-2500:], flush=True)
        if code == 0:
            return True, "OK"
        return False, blob[-2000:] or f"apt-get install exited {code}"
    except OSError as exc:
        return False, f"OSError: {exc}"


def install_heavy_package(name: str, *, on_progress: Any | None = None) -> InstallReport:
    """Compat wrapper — same path as install_packages (no duplicate download-only)."""
    _ = on_progress
    return install_packages([name], max_tries=5, no_recommends=True, update_first=True)


def install_packages(
    packages: list[str] | tuple[str, ...],
    *,
    max_tries: int = 10,
    no_recommends: bool = True,
    update_first: bool = True,
    stream: bool | None = None,
) -> InstallReport:
    """
    Install with up to max_tries attempts.
    Always bind-mounts a fresh /var/log/apt before apt runs (fixes ESTALE errno 116).
    stream=True (default when stdin is a TTY) shows apt output live.
    """
    if package_manager() != "apt":
        return InstallReport(ok=False, message="Only apt is supported", packages=list(packages))

    pkgs = expand_packages(list(packages))
    if not pkgs:
        return InstallReport(ok=False, message="No valid package names", packages=[])

    report = InstallReport(ok=False, message="", packages=pkgs)
    attempts: list[InstallAttempt] = []
    import sys

    live = bool(sys.stdin.isatty()) if stream is None else bool(stream)

    repair_cycle = [
        "fix_corrupt_apt_lists",
        "ensure_apt_sources",
        "fix_stale_apt_logs",
        "dpkg_configure",
        "apt_fix_broken",
        "clear_stale_locks",
        "apt_clean",
        "apt_update",
        "wait_locks",
    ]

    try:
        report.diagnosis = diagnose()
    except OSError as exc:
        report.diagnosis = [f"diagnose_error: {exc}"]

    # Mandatory before any apt/dpkg touch
    try:
        att0 = repair_var_log_apt()
    except OSError as exc:
        att0 = InstallAttempt(0, "fix_stale_apt_logs", False, f"OSError: {exc}")
    attempts.append(att0)
    try:
        att_admin = ensure_dpkg_admin()
    except OSError as exc:
        att_admin = InstallAttempt(0, "ensure_dpkg_admin", False, f"OSError: {exc}")
    attempts.append(att_admin)
    if not att_admin.ok:
        report.attempts = attempts
        report.message = att_admin.detail or "dpkg admin directory is not usable"
        return report

    if update_first:
        if live:
            print("  preparing apt (sources + indexes)…", flush=True)
        try:
            att_prep = apt_update_healthy(
                force_lists_reset=bool(apt_lists_corrupt_reason())
            )
        except OSError as exc:
            att_prep = InstallAttempt(0, "apt_update_healthy", False, f"OSError: {exc}")
        attempts.append(att_prep)
        if live:
            print(f"  apt: {att_prep.detail[:240]}", flush=True)
        if not att_prep.ok:
            # One more forced reset
            attempts.append(fix_corrupt_apt_lists())
            attempts.append(ensure_debian_apt_sources())
            att = repair_step("apt_update")
            attempts.append(att)

    try:
        pending = [p for p in pkgs if not _pkg_installed(p)]
    except OSError:
        pending = list(pkgs)

    if not pending:
        report.ok = True
        report.installed = list(pkgs)
        report.message = "Already installed: " + ", ".join(pkgs)
        report.attempts = attempts
        return report

    try_n = 0
    # Large / fragile packages: never batch (webkit pulls javascriptcore etc.)
    one_by_one = len(pending) > 1 and any(
        p.startswith("libreoffice") or "webkit" in p or "javascriptcore" in p
        for p in pending
    )

    while try_n < max_tries and pending:
        try_n += 1
        batch = pending[:1] if one_by_one else list(pending)
        if live:
            print(
                f"  apt-get install {' '.join(batch)} "
                f"(try {try_n}/{max_tries}; may take several minutes)…",
                flush=True,
            )
        try:
            ok, detail = _install_once(
                batch, no_recommends=no_recommends, stream=live
            )
        except OSError as exc:
            ok, detail = False, f"OSError: {exc}"

        attempts.append(
            InstallAttempt(
                n=try_n,
                action="install " + ",".join(batch),
                ok=ok,
                detail=detail[-600:],
            )
        )
        if ok:
            for p in batch:
                if p in pending:
                    pending.remove(p)
            continue

        try:
            report.diagnosis = diagnose()
        except OSError as exc:
            report.diagnosis.append(f"diagnose_error: {exc}")

        if looks_like_corrupt_lists(detail):
            att = fix_corrupt_apt_lists()
            att.n = try_n
            attempts.append(att)
            att = repair_step("apt_update")
            att.n = try_n
            attempts.append(att)

        if _looks_stale_or_bad_log(detail) or any(
            "STALE_OR_BAD_LOG" in d for d in report.diagnosis
        ):
            att = repair_var_log_apt()
            att.n = try_n
            attempts.append(att)

        if any("LOW_SPACE" in d for d in report.diagnosis):
            att = repair_step("apt_clean")
            att.n = try_n
            attempts.append(att)

        step = repair_cycle[(try_n - 1) % len(repair_cycle)]
        att = repair_step(step)
        att.n = try_n
        attempts.append(att)

        if not one_by_one and len(pending) > 1:
            one_by_one = True
            attempts.append(
                InstallAttempt(
                    try_n,
                    "strategy",
                    True,
                    "switching to one-package-at-a-time after batch failure",
                )
            )

        if (
            "dpkg returned an error code (2)" in detail
            or "error code (2)" in detail
            or _looks_stale_or_bad_log(detail)
        ):
            att = repair_step("dpkg_configure")
            att.n = try_n
            attempts.append(att)
            att = repair_step("apt_fix_broken")
            att.n = try_n
            attempts.append(att)

    try:
        installed = [p for p in pkgs if _pkg_installed(p)]
    except OSError:
        installed = []
    report.installed = installed
    report.attempts = attempts
    still = [p for p in pkgs if p not in installed]

    if not still:
        report.ok = True
        report.message = (
            f"Installed OK ({len(installed)} packages) after {try_n} try(ies): "
            + ", ".join(installed)
        )
        return report

    last = ""
    for a in reversed(attempts):
        if a.detail and not a.ok:
            last = a.detail
            break
    if not last:
        for a in reversed(attempts):
            if a.detail:
                last = a.detail
                break
    # Put the apt error first — diagnosis used to bury it past the 400-char trim
    report.ok = False
    report.message = (
        f"Still missing: {', '.join(still)}. "
        f"Last apt error: {(last or 'unknown')[:700]}. "
        f"Installed: {', '.join(installed) or '(none)'} "
        f"after {try_n} try(ies)."
    )
    return report


def report_to_dict(report: InstallReport) -> dict[str, Any]:
    return {
        "ok": report.ok,
        "message": report.message,
        "packages": report.packages,
        "installed": report.installed,
        "diagnosis": report.diagnosis,
        "attempts": [
            {"n": a.n, "action": a.action, "ok": a.ok, "detail": a.detail[:400]}
            for a in report.attempts
        ],
    }
