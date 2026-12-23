# Build portable Windows executables (GUI + CLI) and zip them.
# Tests run first and stop the build on failure.
$ErrorActionPreference = "Stop"
Set-Location -Path $PSScriptRoot

python -m pip install --upgrade pip
python -m pip install -r requirements.txt pyinstaller

python run_tests.py
if ($LASTEXITCODE -ne 0) { throw "Test suite failed; build stopped." }

$common = @(
  "--noconfirm", "--clean",
  "--collect-all", "librosa",
  "--collect-all", "soundfile",
  "--collect-all", "mutagen",
  "--collect-all", "soxr",
  "--collect-all", "audioread",
  "--hidden-import", "sklearn",
  "--hidden-import", "joblib",
  "--hidden-import", "pooch",
  "--hidden-import", "numba"
)

python -m PyInstaller @common --windowed --name CamelotMashupEngine app.py
if ($LASTEXITCODE -ne 0) { throw "GUI build failed." }

python -m PyInstaller @common --console --name CamelotMashupCLI cli.py
if ($LASTEXITCODE -ne 0) { throw "CLI build failed." }

if (Test-Path "dist\CamelotMashupEngine-win64.zip") { Remove-Item "dist\CamelotMashupEngine-win64.zip" -Force }
Compress-Archive -Path "dist\CamelotMashupEngine", "dist\CamelotMashupCLI" -DestinationPath "dist\CamelotMashupEngine-win64.zip"

Write-Host "GUI: dist\CamelotMashupEngine\CamelotMashupEngine.exe"
Write-Host "CLI: dist\CamelotMashupCLI\CamelotMashupCLI.exe"
Write-Host "Zip: dist\CamelotMashupEngine-win64.zip"
