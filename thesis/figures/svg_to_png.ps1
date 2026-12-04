# Zamienia diagramy SVG z tego folderu na PNG (3x) w out\, przeglądarką Edge bez okna.
$ErrorActionPreference = 'Stop'
$here = $PSScriptRoot
$out = Join-Path $here 'out'
New-Item -ItemType Directory -Force $out | Out-Null
$edge = @("${env:ProgramFiles(x86)}\Microsoft\Edge\Application\msedge.exe",
          "$env:ProgramFiles\Microsoft\Edge\Application\msedge.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $edge) { throw 'Brak przeglądarki Edge' }
$tmp = Join-Path $env:TEMP 'thesis-svg'
New-Item -ItemType Directory -Force $tmp | Out-Null
foreach ($svg in Get-ChildItem $here -Filter *.svg) {
    $xml = [xml](Get-Content $svg.FullName -Raw -Encoding UTF8)
    $w = [int]$xml.svg.width; $h = [int]$xml.svg.height
    $html = Join-Path $tmp ($svg.BaseName + '.html')
    $body = Get-Content $svg.FullName -Raw -Encoding UTF8
    "<!DOCTYPE html><html><head><meta charset='utf-8'><style>html,body{margin:0;padding:0;background:#fff;overflow:hidden}</style></head><body>$body</body></html>" |
        Set-Content $html -Encoding UTF8
    $png = Join-Path $out ($svg.BaseName + '.png')
    & $edge --headless=new --disable-gpu --hide-scrollbars --force-device-scale-factor=3 `
        "--window-size=$w,$h" "--screenshot=$png" ("file:///" + ($html -replace '\\','/')) 2>$null | Out-Null
    Start-Sleep -Milliseconds 300
    Write-Host "zapisano $($svg.BaseName)"
}
