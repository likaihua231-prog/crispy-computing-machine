$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

if (-not (Test-Path "bin\ffmpeg.exe")) {
    New-Item -ItemType Directory -Force -Path "bin" | Out-Null
    $Archive = Join-Path $env:TEMP "ffmpeg-release-essentials.zip"
    Invoke-WebRequest "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip" -OutFile $Archive
    $Extract = Join-Path $env:TEMP "SubtitleMux-ffmpeg"
    if (Test-Path $Extract) { Remove-Item $Extract -Recurse -Force }
    Expand-Archive $Archive -DestinationPath $Extract -Force
    $Ffmpeg = Get-ChildItem $Extract -Filter "ffmpeg.exe" -Recurse | Select-Object -First 1
    if (-not $Ffmpeg) { throw "ffmpeg.exe was not found in the downloaded archive." }
    Copy-Item $Ffmpeg.FullName "bin\ffmpeg.exe"
}

python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python tools\make_icon.py
python -m PyInstaller --noconfirm --clean SubtitleMux.spec

$Dist = Join-Path $Root "dist\SubtitleMux"
New-Item -ItemType Directory -Force -Path "$Dist\bin", "$Dist\assets", "$Dist\logs", "$Dist\work" | Out-Null
Copy-Item "bin\ffmpeg.exe" "$Dist\bin\ffmpeg.exe" -Force
Copy-Item "assets\icon.ico" "$Dist\assets\icon.ico" -Force
$Zip = Join-Path $Root "dist\SubtitleMux-Windows-x64.zip"
if (Test-Path $Zip) { Remove-Item $Zip -Force }
Compress-Archive -Path "$Dist\*" -DestinationPath $Zip
Write-Host "Build complete: $Zip"
