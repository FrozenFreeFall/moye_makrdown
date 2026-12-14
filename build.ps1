$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$python = '.\.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python)) {
    python -m venv .venv
    if ($LASTEXITCODE) { throw 'Failed to create the virtual environment.' }
}
& $python -m pip install -r requirements.txt pyinstaller==6.22.3
if ($LASTEXITCODE) { throw 'Failed to install dependencies.' }

New-Item -ItemType Directory -Force -Path build | Out-Null
& $python -c "from PySide6.QtWidgets import QApplication; from icons import icon; app=QApplication(['build','-platform','offscreen']); assert icon('logo',size=128).pixmap(128,128).save('build/moye.ico')"
if ($LASTEXITCODE) { throw 'Failed to create the icon.' }
& $python -X utf8 -m unittest discover -s tests
if ($LASTEXITCODE) { throw 'Tests failed.' }
$name = [string][char]0x58A8 + [char]0x9875
& $python -m PyInstaller --noconfirm --onedir --windowed --name $name --icon build/moye.ico --log-level WARN main.py
if ($LASTEXITCODE) { throw 'Failed to build.' }
& $python -c "import shutil,sys; n=sys.argv[1]; shutil.make_archive('dist/'+n+'-Windows-x64','zip','dist',n)" $name
if ($LASTEXITCODE) { throw 'Failed to create the portable ZIP.' }
Get-Item -LiteralPath ".\dist\$name\$name.exe", ".\dist\$name-Windows-x64.zip" | Select-Object FullName, Length
