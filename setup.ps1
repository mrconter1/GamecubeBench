# Downloads Felk's Dolphin build with Python scripting into emulator\dolphin.
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$tag = 'scripting-preview4'
$url = "https://github.com/Felk/dolphin/releases/download/$tag/dolphin-$tag-x64.7z"
$dl = Join-Path $root 'emulator\_download'
$dest = Join-Path $root 'emulator\dolphin'
$sevenZip = 'C:\Program Files\7-Zip\7z.exe'

if (Test-Path (Join-Path $dest 'Dolphin.exe')) { Write-Host "Dolphin already in $dest"; exit 0 }
if (-not (Test-Path $sevenZip)) { throw "7-Zip not found at $sevenZip" }
New-Item -ItemType Directory -Force $dl | Out-Null
$archive = Join-Path $dl 'dolphin.7z'
Write-Host "Downloading $url"
Invoke-WebRequest -Uri $url -OutFile $archive
& $sevenZip x -y "-o$dest" $archive | Out-Null
Write-Host "Dolphin ready in $dest"
