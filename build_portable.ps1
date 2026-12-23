# Build a portable Windows app (PyInstaller --onedir) and zip it.
# Usage:  .\build_portable.ps1
$ErrorActionPreference = "Stop"
Set-Location -Path $PSScriptRoot

python -m pip install --upgrade pip
python -m pip install -r requirements.txt pyinstaller

python -m PyInstaller --noconfirm --clean --windowed `
  --name CamelotMashupEngine `
  --collect-all librosa `
  --collect-all soundfile `
  --collect-all mutagen `
  --collect-all soxr `
  --collect-all audioread `
  --hidden-import sklearn `
  --hidden-import joblib `
  --hidden-import pooch `
  --hidden-import numba `
  app.py

if (Test-Path "dist\CamelotMashupEngine-win64.zip") { Remove-Item "dist\CamelotMashupEngine-win64.zip" -Force }
Compress-Archive -Path "dist\CamelotMashupEngine" -DestinationPath "dist\CamelotMashupEngine-win64.zip"

Write-Host "Portable build: dist\CamelotMashupEngine\CamelotMashupEngine.exe"
Write-Host "Zip:            dist\CamelotMashupEngine-win64.zip"
