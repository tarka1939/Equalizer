# Buduje pracę: build\praca.docx (Word) i build\praca.pdf (LaTeX przez Tectonic)
# z jednego źródła: chapters\*.md + bibliografia.bib + metadata.yaml.
#   .\build.ps1            -> docx + pdf
#   .\build.ps1 -Figures   -> najpierw przelicza wykresy i diagramy
#   .\build.ps1 -DocxOnly / -PdfOnly
param([switch]$Figures, [switch]$DocxOnly, [switch]$PdfOnly)
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot

$pandoc = (Get-Command pandoc -ErrorAction SilentlyContinue).Source
if (-not $pandoc) { $pandoc = "$env:LOCALAPPDATA\Pandoc\pandoc.exe" }
$tectonic = (Get-Command tectonic -ErrorAction SilentlyContinue).Source
if (-not $tectonic) { $tectonic = "$env:LOCALAPPDATA\Programs\tectonic\tectonic.exe" }
$py = 'python'                                     # python-docx
$venvPy = Join-Path $PSScriptRoot '..\.venv\Scripts\python.exe'
if (-not (Test-Path $venvPy)) { $venvPy = Join-Path $PSScriptRoot '..\..\..\..\.venv\Scripts\python.exe' }

if ($Figures) {
    & $venvPy figures\make_figures.py
    & .\figures\svg_to_png.ps1
}
New-Item -ItemType Directory -Force build | Out-Null
if (-not (Test-Path styles\reference.docx)) { & $py styles\make_reference_docx.py $pandoc }
$chapters = Get-ChildItem chapters -Filter *.md | Sort-Object Name | ForEach-Object { $_.FullName }
$common = @('--from=markdown+raw_attribute+pipe_tables+tex_math_dollars', '--metadata-file=metadata.yaml',
            '--lua-filter=styles/eqnum.lua', '--lua-filter=styles/tablerules.lua', '--citeproc', '--resource-path=.;figures/out')

if (-not $PdfOnly) {
    & $pandoc @common @chapters --number-sections --reference-doc=styles/reference.docx -o build/praca.docx
    if ($LASTEXITCODE) { throw 'pandoc docx' }
    & $py styles\postprocess_docx.py build\praca.docx title
    if ($LASTEXITCODE) { throw 'postprocess docx' }
}
if (-not $DocxOnly) {
    & $pandoc @common @chapters --to=latex --standalone -H styles/pg-header.tex -B styles/pg-before.tex -o praca.tex
    if ($LASTEXITCODE) { throw 'pandoc latex' }
    $env:FONTCONFIG_FILE = Join-Path $PSScriptRoot 'styles\fonts.conf'   # silences Fontconfig's "no config file"
    & $tectonic -X compile --keep-logs --outdir build praca.tex
    if ($LASTEXITCODE) { throw 'tectonic' }
}
Write-Host 'Gotowe: build\praca.docx, build\praca.pdf'
