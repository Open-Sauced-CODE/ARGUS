# Deterministic Windows builder for ARGUS-Desktop.
#
# Default (local) build: builds the dashboard, the PyInstaller --onedir app, runs ARGUS.exe --smoke-test,
# zips a portable build and (if Inno Setup is installed) compiles the installer. Everything lands in
# dist\local-release\. It does NOT touch releases\manifest.json or releases\files\, and never uploads.
#
# -Release: also refreshes releases\manifest.json via update_manifest.py and writes the artifacts to
# releases\files\ (the folder deploy_ec2.ps1 publishes). Use only when cutting a public release.
#
# OPA is resolved in this order: -OpaBin, $env:OPA_BIN, `opa` on PATH, otherwise a pinned OPA release
# is downloaded from GitHub into build\opa\ and verified against its published SHA-256 (or -OpaSha256).
[CmdletBinding()]
param(
    [string]$Python = "",
    [string]$OpaBin = "",
    [string]$OpaVersion = "1.4.2",
    [string]$OpaSha256 = "",
    [string]$Version = "2.0.0",
    [switch]$Release,
    [switch]$SkipInstaller,
    [switch]$SkipDashboard
)
$ErrorActionPreference = "Stop"

$Root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $Root

if (-not $Python) {
    $VenvPy = Join-Path $Root ".venv\Scripts\python.exe"
    $Python = if (Test-Path $VenvPy) { $VenvPy } else { (Get-Command python -ErrorAction Stop).Source }
}
$OutDir = if ($Release) { Join-Path $Root "releases\files" } else { Join-Path $Root "dist\local-release" }
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
Write-Host "Python: $Python"
Write-Host "Output: $OutDir $(if ($Release) { '(RELEASE)' } else { '(local only)' })"

function Resolve-Opa {
    if ($OpaBin) {
        if (-not (Test-Path $OpaBin)) { throw "-OpaBin not found: $OpaBin" }
        return (Resolve-Path $OpaBin).Path
    }
    if ($env:OPA_BIN -and (Test-Path $env:OPA_BIN)) { return (Resolve-Path $env:OPA_BIN).Path }
    $onPath = Get-Command opa -ErrorAction SilentlyContinue
    if ($onPath) { return $onPath.Source }

    $CacheDir = Join-Path $Root "build\opa\v$OpaVersion"
    $Target = Join-Path $CacheDir "opa.exe"
    if (-not (Test-Path $Target)) {
        New-Item -ItemType Directory -Force -Path $CacheDir | Out-Null
        $Base = "https://github.com/open-policy-agent/opa/releases/download/v$OpaVersion"
        $Tmp = Join-Path $CacheDir "opa_windows_amd64.exe.download"
        Write-Host "Downloading OPA v$OpaVersion from GitHub releases..." -ForegroundColor Yellow
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        Invoke-WebRequest -UseBasicParsing -Uri "$Base/opa_windows_amd64.exe" -OutFile $Tmp
        $Expected = $OpaSha256
        if (-not $Expected) {
            $ShaText = (Invoke-WebRequest -UseBasicParsing -Uri "$Base/opa_windows_amd64.exe.sha256").Content
            if ($ShaText -is [byte[]]) { $ShaText = [Text.Encoding]::ASCII.GetString($ShaText) }
            $Expected = ($ShaText.Trim() -split '\s+')[0]
        }
        $Actual = (Get-FileHash -Algorithm SHA256 $Tmp).Hash
        if ($Actual.ToLower() -ne $Expected.ToLower()) {
            Remove-Item $Tmp -Force
            throw "OPA checksum mismatch. Expected $Expected, got $Actual."
        }
        Move-Item $Tmp $Target -Force
        Write-Host "OPA verified (SHA-256 $Actual)" -ForegroundColor Green
    }
    return $Target
}

Write-Host "[1/8] Checking frozen contracts..." -ForegroundColor Cyan
& $Python tools\check_frozen.py
if ($LASTEXITCODE -ne 0) { throw "Frozen path integrity check failed!" }

if ($Release) {
    Write-Host "[2/8] Preparing READY manifest (release build)..." -ForegroundColor Cyan
    & $Python packaging\update_manifest.py --prebuild
    if ($LASTEXITCODE -ne 0) { throw "Prebuild manifest prep failed!" }
} else {
    Write-Host "[2/8] Local build: releases\manifest.json left unchanged." -ForegroundColor DarkGray
}

if (-not $SkipDashboard) {
    Write-Host "      Building React dashboard (typecheck + vite build)..." -ForegroundColor Cyan
    Push-Location (Join-Path $Root "dashboard")
    try {
        npm run typecheck
        if ($LASTEXITCODE -ne 0) { throw "Dashboard typecheck failed!" }
        npm run build
        if ($LASTEXITCODE -ne 0) { throw "Dashboard Vite build failed!" }
    } finally {
        Pop-Location
    }
}
if (-not (Test-Path (Join-Path $Root "dashboard\dist\index.html"))) { throw "dashboard\dist is missing; build the dashboard first." }

Write-Host "[3/8] Generating ARGUS icon..." -ForegroundColor Cyan
& $Python packaging\make_icon.py
if ($LASTEXITCODE -ne 0) { throw "Icon generation failed!" }

Write-Host "[4/8] Running PyInstaller (--onedir)..." -ForegroundColor Cyan
$env:OPA_BIN = Resolve-Opa
Write-Host "OPA: $env:OPA_BIN"
& $Python -m PyInstaller --noconfirm --clean packaging\argus.spec
if ($LASTEXITCODE -ne 0) { throw "PyInstaller build failed!" }

$ExePath = Join-Path $Root "dist\ARGUS\ARGUS.exe"
if (-not (Test-Path $ExePath)) { throw "Expected built executable missing: $ExePath" }

Write-Host "[5/8] Running standalone ARGUS.exe --smoke-test..." -ForegroundColor Cyan
$SmokeLog = Join-Path $OutDir "smoke-test.log"
if (Test-Path $SmokeLog) { Remove-Item $SmokeLog -Force }
# Run without the build's OPA_BIN so the smoke test proves the bundled opa.exe is used.
$SavedOpa = $env:OPA_BIN
Remove-Item Env:OPA_BIN
try {
    $Proc = Start-Process -FilePath $ExePath -ArgumentList "--smoke-test", "--smoke-log", "`"$SmokeLog`"" -Wait -PassThru -NoNewWindow
} finally {
    $env:OPA_BIN = $SavedOpa
}
if (Test-Path $SmokeLog) { Get-Content $SmokeLog }
if ($Proc.ExitCode -ne 0) { throw "ARGUS.exe --smoke-test failed with exit code $($Proc.ExitCode)!" }

Write-Host "[6/8] Creating portable ZIP archive..." -ForegroundColor Cyan
$ZipPath = Join-Path $OutDir "ARGUS-Desktop-v$Version-win64-portable.zip"
if (Test-Path $ZipPath) { Remove-Item $ZipPath -Force }
Compress-Archive -Path (Join-Path $Root "dist\ARGUS\*") -DestinationPath $ZipPath -CompressionLevel Optimal

Write-Host "[7/8] Compiling Inno Setup Windows installer..." -ForegroundColor Cyan
$Iscc = $null
foreach ($Candidate in @(
        (Join-Path $env:LOCALAPPDATA "Programs\Inno Setup 6\ISCC.exe"),
        (Join-Path ${env:ProgramFiles(x86)} "Inno Setup 6\ISCC.exe"),
        (Join-Path $env:ProgramFiles "Inno Setup 6\ISCC.exe"))) {
    if ($Candidate -and (Test-Path $Candidate)) { $Iscc = $Candidate; break }
}
if (-not $Iscc) {
    $Cmd = Get-Command ISCC.exe -ErrorAction SilentlyContinue
    if ($Cmd) { $Iscc = $Cmd.Source }
}
if ($SkipInstaller) {
    Write-Host "      Skipped (-SkipInstaller)." -ForegroundColor DarkGray
} elseif (-not $Iscc) {
    if ($Release) { throw "Inno Setup compiler ISCC.exe not found! Install JRSoftware.InnoSetup." }
    Write-Warning "Inno Setup (ISCC.exe) not found; skipping the installer. The portable ZIP is still built."
} else {
    & $Iscc "/O$OutDir" (Join-Path $Root "packaging\argus_installer.iss")
    if ($LASTEXITCODE -ne 0) { throw "Inno Setup compilation failed!" }
}

Write-Host "[8/8] Writing SHA-256 checksums..." -ForegroundColor Cyan
$Sums = Get-ChildItem $OutDir -File | Where-Object { $_.Extension -in ".zip", ".exe" } |
    ForEach-Object { "{0}  {1}" -f (Get-FileHash -Algorithm SHA256 $_.FullName).Hash.ToLower(), $_.Name }
$Sums | Set-Content -Encoding ascii (Join-Path $OutDir "SHA256SUMS.txt")

if ($Release) {
    Write-Host "      Updating releases\manifest.json & rebuilding dashboard fallback..." -ForegroundColor Cyan
    & $Python packaging\update_manifest.py
    if ($LASTEXITCODE -ne 0) { throw "Manifest update failed!" }
    Push-Location (Join-Path $Root "dashboard")
    try {
        npm run build
        if ($LASTEXITCODE -ne 0) { throw "Dashboard rebuild failed!" }
    } finally {
        Pop-Location
    }
}

Write-Host "`nBUILD COMPLETE! Outputs in $OutDir" -ForegroundColor Green
Get-ChildItem $OutDir | Format-Table Name, Length, LastWriteTime
