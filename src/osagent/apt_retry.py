"""Hardened apt/dpkg install with diagnose → repair → retry (live USB friendly)."""

from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from osagent.tools.linux_exec import package_manager, run_cmd, which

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
    if hasattr(os, "geteuid") and os.geteuid() != 0 and which("sudo"):
        return ["sudo", "-n"]
    return []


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
    """Drop-in apt config so Terminal/History never resolve to /var/log/apt."""
    body = (
        f'Dir::Log "{log_dir}";\n'
        f'Dir::Log::Terminal "{log_dir / "term.log"}";\n'
        f'Dir::Log::History "{log_dir / "history.log"}";\n'
        f'DPkg::Log "{log_dir / "dpkg.log"}";\n'
        'APT::Get::Assume-Yes "true";\n'
        'Dpkg::Use-Pty "0";\n'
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
    _write_apt_conf(log_dir)
    archives = apt_archives_dir()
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
        # Keep .debs off broken overlay /var/cache when possible
        "-o",
        f"Dir::Cache::Archives={archives}",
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


def ensure_debian_apt_sources() -> InstallAttempt:
    """
    Ensure live USB can install packages from deb.debian.org.

    PicoSoul often boots with cdrom-only / live-medium apt sources. Small
    packages may still install from a partial online index while large ones
    like libwebkit2gtk-4.1-0 fail on version skew against the ISO pool.
    """
    notes: list[str] = []
    # Disable ISO / live-medium lines (and drop dedicated live-media list files)
    for path in list(_iter_apt_source_files()):
        name_low = path.name.lower()
        if "live-media" in name_low or "debian-live" in name_low:
            prefix = _apt_prefix()
            code, _, _ = _run([*prefix, "rm", "-f", str(path)], timeout=10)
            if code == 0:
                notes.append(f"removed {path.name}")
            continue
        raw = _read_text(path)
        if not raw:
            continue
        if not any(_is_offline_live_source_line(ln) for ln in raw.splitlines()):
            # still comment classic cdrom: if present
            if "cdrom:" not in raw.lower() and "/run/live/medium" not in raw.lower():
                continue
        lines: list[str] = []
        changed = False
        for ln in raw.splitlines(keepends=True):
            if _is_offline_live_source_line(ln):
                lines.append("# " + ln if not ln.lstrip().startswith("#") else ln)
                changed = True
            else:
                lines.append(ln)
        if changed and _write_root_file(path, "".join(lines)):
            notes.append(f"disabled live/cdrom in {path.name}")

    if debian_online_sources_present():
        detail = "debian online sources ok"
        if notes:
            detail = "; ".join(notes) + "; " + detail
        return InstallAttempt(0, "ensure_apt_sources", True, detail)

    codename = _debian_codename()
    body = (
        f"# Managed by PicoSoul — online Debian mirrors for live apt\n"
        f"deb http://deb.debian.org/debian {codename} main contrib non-free non-free-firmware\n"
        f"deb http://deb.debian.org/debian {codename}-updates main contrib non-free non-free-firmware\n"
        f"deb http://security.debian.org/debian-security {codename}-security main contrib non-free non-free-firmware\n"
    )
    if not _write_root_file(_PICOSOUL_DEBIAN_LIST, body):
        main = Path("/etc/apt/sources.list")
        existing = _read_text(main)
        if not _write_root_file(main, existing.rstrip() + "\n" + body):
            return InstallAttempt(
                0,
                "ensure_apt_sources",
                False,
                "could not write Debian apt sources (need root)",
            )
        notes.append("appended mirrors to sources.list")
    else:
        notes.append(f"wrote {_PICOSOUL_DEBIAN_LIST.name} ({codename})")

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
    Wipe broken apt package indexes and recreate the lists dir.

    Classic live-USB failure:
      E: Encountered a section with no Package: header
      E: Problem with MergeList ..._Packages
    """
    prefix = _apt_prefix()
    lists = Path("/var/lib/apt/lists")
    reason = apt_lists_corrupt_reason() or "force refresh"
    bits = [f"reason={reason}"]

    # Remove indexes (keep directory). Never touch dpkg status.
    script = (
        "mkdir -p /var/lib/apt/lists/partial && "
        "find /var/lib/apt/lists -mindepth 1 -maxdepth 1 "
        "! -name partial ! -name lock -exec rm -rf {} + 2>/dev/null; "
        "rm -f /var/lib/apt/lists/lock /var/lib/apt/lists/partial/lock 2>/dev/null; "
        "mkdir -p /var/lib/apt/lists/partial; "
        "true"
    )
    code, out, err = _run([*prefix, "bash", "-lc", script], timeout=60)
    bits.append("wiped /var/lib/apt/lists" if code == 0 else f"wipe exit {code}")
    if err:
        bits.append((err or "")[:120])

    # Also clear any partial .deb that may be HTML error pages
    for archives in (apt_archives_dir(), Path("/var/cache/apt/archives")):
        try:
            for deb in archives.glob("*.deb"):
                try:
                    head = deb.read_bytes()[:20]
                except OSError:
                    continue
                if head.lstrip().startswith((b"<", b"!")):
                    _run([*prefix, "rm", "-f", str(deb)], timeout=10)
                    bits.append(f"removed junk {deb.name}")
        except OSError:
            pass

    ok = code == 0
    return InstallAttempt(0, "fix_corrupt_apt_lists", ok, "; ".join(bits))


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
    """
    Hardened install for large packages (libwebkit2gtk-4.1-0) on live USB.

    1) Fix sources (disable live ISO pool)
    2) apt update + normal install into PicoSoul apt-archives dir
    3) Fallback: download-only then install from local .debs
    """
    pkgs = expand_packages([name])
    report = InstallReport(ok=False, message="", packages=pkgs)
    attempts: list[InstallAttempt] = []

    def _prog(msg: str) -> None:
        if on_progress:
            try:
                on_progress(msg)
            except Exception:
                pass
        print(f"  {msg}", flush=True)

    attempts.append(repair_var_log_apt())
    attempts.append(ensure_debian_apt_sources())
    _prog(f"apt sources: {attempts[-1].detail}")

    # Proactive: wipe MergeList corruption before update
    corrupt = apt_lists_corrupt_reason()
    if corrupt:
        _prog(f"corrupt apt lists detected ({corrupt}) — wiping…")
        attempts.append(fix_corrupt_apt_lists())

    att_u = repair_step("apt_update")
    attempts.append(att_u)
    if not att_u.ok or looks_like_corrupt_lists(att_u.detail or ""):
        _prog("apt update failed/corrupt — wipe lists and retry update…")
        attempts.append(fix_corrupt_apt_lists())
        att_u = repair_step("apt_update")
        attempts.append(att_u)
        if not att_u.ok:
            _prog(f"apt update warning: {(att_u.detail or '')[:200]}")

    if all(_pkg_installed(p) for p in pkgs):
        report.ok = True
        report.installed = list(pkgs)
        report.message = f"Already installed: {', '.join(pkgs)}"
        report.attempts = attempts
        return report

    _prog(f"apt-get install {name}…")
    ok, detail = _install_once(pkgs, no_recommends=True, stream=True)
    attempts.append(InstallAttempt(1, f"install {name}", ok, detail[-600:]))
    if ok and _pkg_installed(name):
        report.ok = True
        report.installed = [name]
        report.message = f"Installed {name}"
        report.attempts = attempts
        return report

    # MergeList corruption → wipe + update + retry once before download-only
    if looks_like_corrupt_lists(detail):
        _prog("MergeList corrupt — wiping apt lists and retrying install…")
        attempts.append(fix_corrupt_apt_lists())
        attempts.append(repair_step("apt_update"))
        ok, detail = _install_once(pkgs, no_recommends=True, stream=True)
        attempts.append(InstallAttempt(1, f"install {name} after wipe", ok, detail[-600:]))
        if ok and _pkg_installed(name):
            report.ok = True
            report.installed = [name]
            report.message = f"Installed {name} after fixing apt lists"
            report.attempts = attempts
            return report

    # Fallback: download into our archives dir, then install from files
    archives = apt_archives_dir()
    _prog(f"download-only into {archives} then local install…")
    prefix = _apt_prefix()
    dl_cmd = [
        *prefix,
        "apt-get",
        *_apt_log_opts(),
        "install",
        "-y",
        "--download-only",
        "--no-install-recommends",
        "--",
        name,
    ]
    code, out, err = _run(dl_cmd, timeout=1200, capture=True)
    blob = ((err or "") + "\n" + (out or "")).strip()
    if looks_like_corrupt_lists(blob):
        attempts.append(fix_corrupt_apt_lists())
        attempts.append(repair_step("apt_update"))
        code, out, err = _run(dl_cmd, timeout=1200, capture=True)
        blob = ((err or "") + "\n" + (out or "")).strip()
    attempts.append(
        InstallAttempt(2, "download-only", code == 0, blob[-600:] or f"exit {code}")
    )
    if code != 0:
        report.attempts = attempts
        report.message = (
            f"Still missing: {name}. Last apt error: {(detail or blob)[:700]}"
        )
        return report

    # Install whatever .debs landed in archives (webkit + deps)
    debs = sorted(archives.glob("*.deb"))
    if not debs:
        # Default apt archives location as secondary
        debs = sorted(Path("/var/cache/apt/archives").glob("*webkit*.deb"))
        debs += sorted(Path("/var/cache/apt/archives").glob("*javascriptcore*.deb"))
    if not debs:
        report.attempts = attempts
        report.message = (
            f"Still missing: {name}. Download-only reported OK but no .deb in {archives}"
        )
        return report

    _prog(f"apt-get install {len(debs)} local .deb(s)…")
    inst_cmd = [
        *prefix,
        "apt-get",
        *_apt_log_opts(),
        "install",
        "-y",
        "--no-install-recommends",
        "--",
        *[str(p) for p in debs],
    ]
    code2, out2, err2 = _run(inst_cmd, timeout=900, capture=True)
    blob2 = ((err2 or "") + "\n" + (out2 or "")).strip()
    ok2 = code2 == 0 and _pkg_installed(name)
    attempts.append(
        InstallAttempt(3, "install-local-debs", ok2, blob2[-600:] or f"exit {code2}")
    )
    report.attempts = attempts
    if ok2:
        report.ok = True
        report.installed = [name]
        report.message = f"Installed {name} via local .deb cache"
        return report

    # Last resort: dpkg -i + apt -f
    _prog("dpkg -i + apt-get -f install…")
    _run([*prefix, "dpkg", *_dpkg_log_args(), "-i", "--", *[str(p) for p in debs]], timeout=600)
    repair_step("apt_fix_broken")
    if _pkg_installed(name):
        report.ok = True
        report.installed = [name]
        report.message = f"Installed {name} via dpkg -i"
        report.attempts = attempts
        return report

    report.message = (
        f"Still missing: {name}. Last apt error: "
        f"{(blob2 or detail or blob)[:700]}"
    )
    return report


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

    # Live USB: empty/cdrom apt sources → every package looks "Unable to locate"
    try:
        att_src = ensure_debian_apt_sources()
    except OSError as exc:
        att_src = InstallAttempt(0, "ensure_apt_sources", False, f"OSError: {exc}")
    attempts.append(att_src)
    if live and att_src.detail:
        print(f"  apt sources: {att_src.detail[:200]}", flush=True)

    # Truncated Packages indexes → MergeList / "no Package: header"
    try:
        corrupt = apt_lists_corrupt_reason()
    except OSError:
        corrupt = None
    if corrupt:
        if live:
            print(f"  corrupt apt lists ({corrupt}) — wiping…", flush=True)
        attempts.append(fix_corrupt_apt_lists())

    if update_first:
        if live:
            print("  apt-get update…", flush=True)
        att = repair_step("apt_update")
        att.n = 0
        attempts.append(att)
        if not att.ok or looks_like_corrupt_lists(att.detail or ""):
            if live:
                print("  apt update produced bad lists — wipe + retry…", flush=True)
            attempts.append(fix_corrupt_apt_lists())
            att = repair_step("apt_update")
            att.n = 0
            attempts.append(att)
        if live and not att.ok:
            print(f"  apt update warning: {(att.detail or '')[:200]}", flush=True)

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
