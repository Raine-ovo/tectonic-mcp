# Install the pinned Tectonic release (0.17.0) on Windows (x86_64).
#
# Downloads the official release zip, verifies its SHA-256 against the value pinned
# below, and installs the single `tectonic.exe`. No TeX Live / no admin required.
#
# Usage (PowerShell 5.1+ or PowerShell 7+):
#   powershell -ExecutionPolicy Bypass -File scripts/install-tectonic.ps1
#   powershell -ExecutionPolicy Bypass -File scripts/install-tectonic.ps1 -InstallDir C:\tools\tectonic
#   powershell -ExecutionPolicy Bypass -File scripts/install-tectonic.ps1 -Force
#
# Parameters:
#   -InstallDir DIR   Install directory (default: $env:TECTONIC_INSTALL_DIR, else
#                     %LOCALAPPDATA%\Programs\tectonic\bin)
#   -Force            Reinstall even if the target already reports version 0.17.0
#
# Supported platform: Windows x86_64. Linux/macOS: use scripts/install-tectonic.sh.
# After install, add the install directory to PATH (the script prints the exact command).

[CmdletBinding()]
param(
    [string]$InstallDir = "",
    [switch]$Force
)

$ErrorActionPreference = "Stop"

$Version = "0.17.0"
$ReleaseTag = "tectonic%40$Version"
$ReleaseBase = "https://github.com/tectonic-typesetting/tectonic/releases/download/$ReleaseTag"
$Asset = "tectonic-$Version-x86_64-pc-windows-msvc.zip"
# SHA-256 of the official Tectonic 0.17.0 Windows x86_64 MSVC asset.
$ExpectedSha256 = "f61ce51f0b0ade1015b7de7ef368541c5424e9756ecbd0d7af97d6d48030845f"

if (-not $InstallDir -or $InstallDir.Trim() -eq "") {
    if ($env:TECTONIC_INSTALL_DIR -and $env:TECTONIC_INSTALL_DIR.Trim() -ne "") {
        $InstallDir = $env:TECTONIC_INSTALL_DIR
    } elseif ($env:LOCALAPPDATA) {
        $InstallDir = Join-Path $env:LOCALAPPDATA "Programs\tectonic\bin"
    } else {
        $InstallDir = Join-Path $HOME ".local\bin"
    }
}

$arch = [System.Runtime.InteropServices.RuntimeInformation]::OSArchitecture
if ($arch -ne [System.Runtime.InteropServices.Architecture]::X64) {
    Write-Error "Unsupported Windows architecture: $arch. The pinned asset is x86_64 (Windows x64, including x64 emulation on ARM64)."
    exit 1
}

$target = Join-Path $InstallDir "tectonic.exe"

if ((Test-Path -LiteralPath $target) -and -not $Force) {
    $current = ""
    try {
        $current = (& $target --version 2>$null | Out-String).Trim()
    } catch {
        $current = ""
    }
    if ($current -match "\b$([regex]::Escape($Version))\b") {
        Write-Host "Tectonic $Version is already installed at $target (use -Force to reinstall)."
        exit 0
    }
}

$tmp = Join-Path ([System.IO.Path]::GetTempPath()) ("tectonic-install-" + [System.Guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $tmp -Force | Out-Null
$zipPath = Join-Path $tmp $Asset
$url = "$ReleaseBase/$Asset"

try {
    Write-Host "Downloading Tectonic $Version ($Asset)..."
    $curl = Get-Command curl.exe -ErrorAction SilentlyContinue
    if ($curl) {
        & $curl.Source -fsSL --retry 3 --retry-delay 2 -o $zipPath $url
        if ($LASTEXITCODE -ne 0) {
            throw "curl failed with exit code $LASTEXITCODE while downloading $url"
        }
    } else {
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        Invoke-WebRequest -Uri $url -OutFile $zipPath -UseBasicParsing
    }

    if (-not (Test-Path -LiteralPath $zipPath)) {
        throw "Download did not produce $zipPath"
    }

    Write-Host "Verifying SHA-256..."
    $actual = (Get-FileHash -LiteralPath $zipPath -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($actual -ne $ExpectedSha256) {
        throw "SHA-256 mismatch for $Asset. Expected $ExpectedSha256, got $actual. Refusing to install an unverified binary."
    }
    Write-Host "SHA-256 OK: $actual"

    Write-Host "Extracting..."
    $extractDir = Join-Path $tmp "extract"
    Expand-Archive -LiteralPath $zipPath -DestinationPath $extractDir -Force
    $exe = Get-ChildItem -LiteralPath $extractDir -Filter "tectonic.exe" -Recurse -File | Select-Object -First 1
    if (-not $exe) {
        throw "tectonic.exe was not found inside $Asset"
    }

    New-Item -ItemType Directory -Path $InstallDir -Force | Out-Null
    Copy-Item -LiteralPath $exe.FullName -Destination $target -Force
    Write-Host "Installed: $target"

    $installed = (& $target --version 2>&1 | Out-String).Trim()
    Write-Host "Version:   $installed"
    if ($installed -notmatch "\b$([regex]::Escape($Version))\b") {
        throw "Installed binary did not report version $Version (got: $installed)"
    }

    $pathEntries = ($env:PATH -split ";") | ForEach-Object { $_.TrimEnd("\") }
    if ($pathEntries -notcontains $InstallDir.TrimEnd("\")) {
        Write-Host ""
        Write-Host "NOTE: $InstallDir is not on PATH. Add it for the current session with:"
        Write-Host "  `$env:PATH = `"$InstallDir;`$env:PATH`""
        Write-Host "Or permanently (user scope):"
        Write-Host "  [Environment]::SetEnvironmentVariable('Path', `"$InstallDir;`" + [Environment]::GetEnvironmentVariable('Path', 'User'), 'User')"
    }

    Write-Host ""
    Write-Host "Next steps:"
    Write-Host "  tectonic --version"
    Write-Host "  tectonic-mcp doctor"
    Write-Host "  tectonic-mcp warmup"
} finally {
    if (Test-Path -LiteralPath $tmp) {
        Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue
    }
}
