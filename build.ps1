$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$python = '.\.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python)) {
    python -m venv .venv
    if ($LASTEXITCODE) { throw 'Failed to create the virtual environment.' }
}
& $python -m pip install -r requirements.txt pyinstaller==6.22.3
if ($LASTEXITCODE) { throw 'Failed to install dependencies.' }

& $python -X utf8 -m unittest discover -s tests
if ($LASTEXITCODE) { throw 'Tests failed.' }
$name = 'Markleaf'
$outputRoot = Join-Path $PSScriptRoot 'dist'
$currentExe = Join-Path $outputRoot "$name\$name.exe"
# PyInstaller cleans its destination before collecting DLLs. Never clean a live installation.
if (Get-Process -Name $name -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq $currentExe }) {
    $outputRoot = Join-Path $PSScriptRoot 'build\portable'
    Write-Host 'The editor is running. Keeping its installation intact and updating the portable ZIP.'
}
& $python -m PyInstaller --noconfirm --onedir --windowed --name $name --distpath $outputRoot `
    --icon assets/markleaf.ico --version-file assets/markleaf.version --runtime-hook early_open.py `
    --add-data ".venv/Lib/site-packages/spellchecker/resources/en.json.gz:spellchecker/resources" `
    --copy-metadata latex2mathml --collect-data ziamath --collect-data ziafont --collect-data latex2mathml --collect-data docx `
    --add-data "assets/markleaf.ico:assets" --add-data "assets/markdown.ico:assets" --log-level WARN main.py
if ($LASTEXITCODE) { throw 'Failed to build.' }
$check = Start-Process -FilePath "$outputRoot\$name\$name.exe" -WindowStyle Hidden -Wait -PassThru -ArgumentList '--self-test'
if ($check.ExitCode -ne 0) { throw 'Portable export or editor self-test failed.' }
foreach ($icon in 'markleaf.ico', 'markdown.ico') {
    if (-not (Test-Path -LiteralPath "$outputRoot\$name\_internal\assets\$icon" -PathType Leaf)) {
        throw "Missing file association icon in the portable build: $icon"
    }
}
& $python -c "import shutil,sys; n=sys.argv[1]; shutil.make_archive('dist/'+n+'-Windows-x64','zip',sys.argv[2],n)" $name $outputRoot
if ($LASTEXITCODE) { throw 'Failed to create the portable ZIP.' }
Get-Item -LiteralPath "$outputRoot\$name\$name.exe", ".\dist\$name-Windows-x64.zip" | Select-Object FullName, Length
