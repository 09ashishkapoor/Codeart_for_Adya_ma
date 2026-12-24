# Downloads FFmpeg and the two models bundled with the Windows release into
# build\assets. Files already there with the right SHA-256 are reused.
[CmdletBinding()]
param()

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"  # the progress bar slows downloads badly
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$assets = Join-Path (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path "build\assets"

# Changing FFmpeg? Update the version and source links in THIRD-PARTY-NOTICES.md too.
$downloads = @(
    @{ Path = "ffmpeg-9.1-essentials_build.zip"
       Url = "https://github.com/GyanD/codexffmpeg/releases/download/9.1/ffmpeg-9.1-essentials_build.zip"
       Sha256 = "b9bbbb3acece000cbeec994f856649354e52c773807841e78908374b24d658fd" },
    @{ Path = "u2net\u2net.onnx"
       Url = "https://github.com/danielgatis/rembg/releases/download/v0.0.0/u2net.onnx"
       Sha256 = "8d10d2f3bb75ae3b6d527c77944fc5e7dcd94b29809d47a739a7a728a912b491" },
    @{ Path = "models\depth_anything_v2_small.onnx"
       Url = "https://huggingface.co/onnx-community/depth-anything-v2-small/resolve/4472b7362082ad9968fee890ca0f1e5aca36b93d/onnx/model.onnx"
       Sha256 = "afb6a5c28f3b6bf1618c6e43f02073ef9dfdc70e937502d51603e57b0a1df10c" }
)

# Get-FileHash is missing when Windows PowerShell is started from PowerShell 7.
function Get-Sha256($Path) {
    $sha = [Security.Cryptography.SHA256]::Create()
    $stream = [IO.File]::OpenRead($Path)
    try { [BitConverter]::ToString($sha.ComputeHash($stream)).Replace("-", "") }
    finally { $stream.Dispose(); $sha.Dispose() }
}

foreach ($item in $downloads) {
    $target = Join-Path $assets $item.Path
    if ((Test-Path -LiteralPath $target) -and
        (Get-Sha256 $target) -eq $item.Sha256) { continue }
    New-Item -ItemType Directory -Force -Path (Split-Path $target) | Out-Null
    Write-Host "Downloading $($item.Path)..."
    $partial = "$target.partial"
    Invoke-WebRequest -UseBasicParsing -Uri $item.Url -OutFile $partial
    if ((Get-Sha256 $partial) -ne $item.Sha256) {
        Remove-Item -LiteralPath $partial
        throw "Checksum mismatch for $($item.Url)"
    }
    Move-Item -Force -LiteralPath $partial -Destination $target
}

# Keep only what the app uses; ffplay and the FFmpeg manuals stay out.
Add-Type -AssemblyName System.IO.Compression.FileSystem
$ffmpeg = Join-Path $assets "ffmpeg"
New-Item -ItemType Directory -Force -Path $ffmpeg | Out-Null
$zip = [IO.Compression.ZipFile]::OpenRead((Join-Path $assets $downloads[0].Path))
try {
    foreach ($name in "bin/ffmpeg.exe", "bin/ffprobe.exe", "LICENSE", "README.txt") {
        $entry = $zip.Entries | Where-Object { $_.FullName -eq "ffmpeg-9.1-essentials_build/$name" }
        if (-not $entry) { throw "$name is missing from the FFmpeg archive" }
        [IO.Compression.ZipFileExtensions]::ExtractToFile($entry, (Join-Path $ffmpeg $entry.Name), $true)
    }
} finally { $zip.Dispose() }
Write-Host "Release assets ready: $assets"
