# Build the Windows installer.
#   powershell -ExecutionPolicy Bypass -File packaging\build.ps1
# Output: shell\dist\LiveSubtitle-Setup-<version>.exe
# Requires: uv, Node.js. GPU (CUDA/cuDNN) DLLs are NOT bundled; the app downloads them on demand.
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

Write-Host "== 1/3 Python dependencies"
uv sync --extra local
if ($LASTEXITCODE -ne 0) { throw "uv sync failed" }

Write-Host "== 2/3 Core (PyInstaller)"
uv run pyinstaller packaging/core_entry.py `
  --name lso-core --onedir --noconfirm --clean `
  --distpath build/core --workpath build/work --specpath build `
  --add-data "$root/config/default.json;config" `
  --add-data "$root/core/web;core/web" `
  --collect-data faster_whisper `
  --collect-binaries ctranslate2 `
  --collect-all sounddevice `
  --paths "$root" `
  --hidden-import core.engines.mock `
  --hidden-import core.engines.asr.streaming `
  --hidden-import core.engines.asr.faster_whisper `
  --hidden-import core.engines.mt.ollama `
  --hidden-import core.engines.mt.deepl `
  --hidden-import core.engines.http `
  --hidden-import core.vad.silero `
  --hidden-import core.tools.fetch_models `
  --hidden-import core.tools.set_key `
  --collect-submodules uvicorn `
  --hidden-import keyring.backends.Windows `
  --exclude-module nvidia `
  --exclude-module torch `
  --exclude-module tkinter `
  --exclude-module pytest
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }

Write-Host "== 3/3 Electron installer (electron-builder)"
Set-Location "$root/shell"
npm install
if ($LASTEXITCODE -ne 0) { throw "npm install failed" }
npx electron-builder --win nsis --publish never
if ($LASTEXITCODE -ne 0) { throw "electron-builder failed" }
Get-ChildItem "$root/shell/dist/*.exe" | ForEach-Object { "{0}  {1:N0} MB" -f $_.Name, ($_.Length / 1MB) }
