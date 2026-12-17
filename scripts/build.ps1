# Step 6.6: build a one-folder app in dist\copilot\ (run from the repo root, venv active).
# Usage:  powershell -ExecutionPolicy Bypass -File scripts\build.ps1
$ErrorActionPreference = "Stop"
pip install "pyinstaller>=6.6"
pyinstaller --noconfirm --clean --onedir --noconsole --name copilot `
  --add-data "config.toml;." `
  --add-data "copilot\agent\prompt.md;copilot\agent" `
  --collect-all claude_agent_sdk --collect-all faster_whisper --collect-all silero_vad `
  --collect-all piper --collect-all onnxruntime --collect-all uiautomation `
  --hidden-import pynput.keyboard._win32 --hidden-import pynput.mouse._win32 --hidden-import pystray._win32 `
  copilot\__main__.py
Write-Host "Built dist\copilot\copilot.exe. Start it once by hand, then run scripts\install_autostart.ps1."
