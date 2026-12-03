# Create PicoSoul persistence for a Ventoy USB from Windows (recommended).
# Live-booting from the same Ventoy stick usually cannot mount the data volume
# (device busy / VentoyPart), so do this from Windows + WSL instead.
#
#   .\scripts\distro\setup_ventoy_persistence.ps1
#   .\scripts\distro\setup_ventoy_persistence.ps1 -SizeMB 8192 -Drive E
#
# Then: Ventoy → PicoSoul ISO → GRUB "PicoSoul (persistence)"

[CmdletBinding()]
param(
    [string]$Drive = "",
    [int]$SizeMB = 4096,
    [string]$IsoPattern = "/picosoul*.iso"
)

$ErrorActionPreference = "Stop"

function Find-VentoyDrive {
    $vols = @(Get-Volume -ErrorAction SilentlyContinue | Where-Object {
        $_.FileSystemLabel -eq "Ventoy" -and $_.DriveLetter
    })
    if ($vols.Count -lt 1) { return $null }
    return [string]$vols[0].DriveLetter
}

function Convert-ToWslPath([string]$WinPath) {
    $full = $WinPath
    if (-not [System.IO.Path]::IsPathRooted($full)) {
        $full = Join-Path (Get-Location) $full
    }
    $full = $full -replace '/', '\'
    if ($full -match '^([A-Za-z]):\\(.*)$') {
        $letter = $Matches[1].ToLowerInvariant()
        $rest = ($Matches[2] -replace '\\', '/')
        if ([string]::IsNullOrEmpty($rest)) {
            return "/mnt/$letter"
        }
        return "/mnt/$letter/$rest"
    }
    throw "Cannot convert path to WSL: $WinPath"
}

Write-Host "PicoSoul — Ventoy persistence setup (Windows)" -ForegroundColor Cyan

if (-not $Drive) {
    $Drive = Find-VentoyDrive
}
if (-not $Drive) {
    Write-Host "No volume labeled 'Ventoy' found. Plug in the USB and retry, or pass -Drive E" -ForegroundColor Red
    exit 1
}
$Drive = $Drive.TrimEnd(':').Substring(0, 1).ToUpperInvariant()
$root = "${Drive}:\"
if (-not (Test-Path $root)) {
    Write-Host "Drive ${Drive}: not found." -ForegroundColor Red
    exit 1
}

Write-Host "Ventoy drive: ${Drive}:\"
$iso = @(Get-ChildItem -Path $root -Filter "*.iso" -File -ErrorAction SilentlyContinue |
    Where-Object { $_.Name -match 'picosoul|PicoSoul' })
if ($iso.Count -lt 1) {
    $iso = @(Get-ChildItem -Path $root -Filter "*.iso" -File -ErrorAction SilentlyContinue)
}
if ($iso.Count -ge 1) {
    $IsoPattern = "/" + $iso[0].Name
    Write-Host "ISO: $($iso[0].Name)"
} else {
    Write-Host "No ISO on ${Drive}: — will use fuzzy pattern $IsoPattern"
}

$wsl = Get-Command wsl -ErrorAction SilentlyContinue
if (-not $wsl) {
    Write-Host @"

WSL is required to create an ext4 persistence image from Windows.

Fast alternative (no WSL): reinstall Ventoy with reserved space
  1. Run Ventoy2Disk.exe
  2. Option → reserve 8192 MB at end of disk
  3. Re-install Ventoy, copy PicoSoul ISO back
  4. Boot PicoSoul → sudo picosoul-make-persistence /dev/sdX
     (creates a real ext4 persistence partition — no Ventoy mount needed)

Or: wsl --install, reboot, re-run this script.
"@ -ForegroundColor Yellow
    exit 2
}

$imgName = "picosoul-persistence.img"
$imgWin = Join-Path $root $imgName
$ventoyDir = Join-Path $root "ventoy"
$jsonWin = Join-Path $ventoyDir "ventoy.json"

if (Test-Path $imgWin) {
    Write-Host "Existing $imgName found — leaving it (delete on the USB to recreate)."
} else {
    Write-Host "Creating ${SizeMB} MiB ext4 image via WSL (several minutes)…"
    $imgWsl = Convert-ToWslPath $imgWin
    $scriptPath = Join-Path $env:TEMP "picosoul-mkpersist.sh"
    $bashLines = @(
        '#!/bin/bash'
        'set -euo pipefail'
        "IMG='$imgWsl'"
        "SIZE=$SizeMB"
        'echo "Image: $IMG ($SIZE MiB)"'
        'rm -f "$IMG"'
        'dd if=/dev/zero of="$IMG" bs=1M count=$SIZE status=progress'
        'LOOP=$(losetup -f --show "$IMG")'
        'mkfs.ext4 -F -L persistence "$LOOP"'
        'TMP=$(mktemp -d)'
        'mount "$LOOP" "$TMP"'
        'printf "%s\n" "/ union" >"$TMP/persistence.conf"'
        'sync'
        'umount "$TMP"'
        'rmdir "$TMP"'
        'losetup -d "$LOOP"'
        'sync'
        'ls -lh "$IMG"'
    )
    [System.IO.File]::WriteAllText($scriptPath, ($bashLines -join "`n") + "`n")
    $scriptWsl = Convert-ToWslPath $scriptPath
    wsl -e sudo bash $scriptWsl
    if (-not (Test-Path $imgWin)) {
        Write-Host "Image was not created at $imgWin" -ForegroundColor Red
        exit 1
    }
}

New-Item -ItemType Directory -Force -Path $ventoyDir | Out-Null
$backend = "/$imgName"
$json = @"
{
    "persistence": [
        {
            "image": "$IsoPattern",
            "backend": "$backend",
            "autosel": 1,
            "timeout": 5
        }
    ]
}
"@
[System.IO.File]::WriteAllText($jsonWin, $json.Trim() + "`n")
Write-Host "Wrote $jsonWin"

$pico = Join-Path $root "PicoSoul"
foreach ($sub in @("payload", "state", "portable", "models")) {
    New-Item -ItemType Directory -Force -Path (Join-Path $pico $sub) | Out-Null
}

Write-Host @"

OK — Ventoy persistence is ready on ${Drive}:\

Next:
  1. Reboot and enter Ventoy
  2. Boot the PicoSoul ISO (persistence backend auto-selected)
  3. At GRUB choose:  PicoSoul (persistence)

"@ -ForegroundColor Green
