[CmdletBinding()]
param(
    [switch]$SkipInstaller
)

$ErrorActionPreference = "Stop"

$root = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$distRoot = Join-Path $root "dist"
$distApp = Join-Path $distRoot "ASCII Reel Studio"
$workPath = Join-Path $root "build\pyinstaller"
$specPath = Join-Path $PSScriptRoot "ASCII Reel Studio.spec"
$issPath = Join-Path $PSScriptRoot "installer.iss"
$installerPath = Join-Path $distRoot "installer\ASCII-Reel-Studio-Setup-1.0.0.exe"

Write-Host "Checking build dependencies..."
& py -3 -c "import PyInstaller, PySide6, numpy, PIL, cv2, rembg, onnxruntime"
if ($LASTEXITCODE -ne 0) {
    throw "Build dependencies are missing. Run: py -3 -m pip install -r packaging\windows\requirements-build.txt"
}

foreach ($target in @($distApp, $workPath)) {
    if (Test-Path -LiteralPath $target) {
        $resolved = (Resolve-Path -LiteralPath $target).Path
        if (-not $resolved.StartsWith($root, [System.StringComparison]::OrdinalIgnoreCase)) {
            throw "Refusing to clean a build path outside the repository: $resolved"
        }
        Remove-Item -LiteralPath $resolved -Recurse -Force
    }
}
New-Item -ItemType Directory -Path $distRoot -Force | Out-Null

Write-Host "Building the onedir application..."
& py -3 -m PyInstaller --noconfirm --clean --distpath $distRoot --workpath $workPath $specPath
if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller build failed."
}

$exePath = Join-Path $distApp "ASCII Reel Studio.exe"
if (-not (Test-Path -LiteralPath $exePath)) {
    throw "Build finished without producing $exePath"
}
Write-Host "Application bundle: $distApp"

if ($SkipInstaller) {
    Write-Host "Skipped the installer build (-SkipInstaller)."
    exit 0
}

$iscc = @(
    (Get-Command iscc -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty Source),
    (Join-Path ${env:ProgramFiles(x86)} "Inno Setup 6\ISCC.exe"),
    (Join-Path $env:ProgramFiles "Inno Setup 6\ISCC.exe"),
    (Join-Path $env:LOCALAPPDATA "Programs\Inno Setup 6\ISCC.exe")
) | Where-Object { $_ -and (Test-Path -LiteralPath $_) } | Select-Object -First 1

if (-not $iscc) {
    throw "Inno Setup 6 compiler (ISCC.exe) was not found. Install Inno Setup 6 or rerun with -SkipInstaller."
}

Write-Host "Building the installer with $iscc..."
& $iscc $issPath
if ($LASTEXITCODE -ne 0) {
    throw "Inno Setup build failed."
}
if (-not (Test-Path -LiteralPath $installerPath)) {
    throw "Inno Setup finished without producing $installerPath"
}
Write-Host "Installer: $installerPath"
