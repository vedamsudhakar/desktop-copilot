# Step 6.6: start the copilot at log-on for this user (not as admin).
# Usage:  powershell -ExecutionPolicy Bypass -File scripts\install_autostart.ps1 [-Remove]
param([switch]$Remove)
$name = "DesktopCopilot"
if ($Remove) {
  schtasks /Delete /TN $name /F
  Write-Host "Removed the log-on task."
  exit 0
}
$exe = Join-Path (Resolve-Path "$PSScriptRoot\..") "dist\copilot\copilot.exe"
if (Test-Path $exe) {
  $cmd = "`"$exe`""
} else {
  # Not built: run from source with the repo's virtual environment.
  $root = Resolve-Path "$PSScriptRoot\.."
  $pyw = Join-Path $root ".venv\Scripts\pythonw.exe"
  $cmd = "cmd /c cd /d `"$root`" && `"$pyw`" -m copilot supervisor"
}
schtasks /Create /TN $name /TR $cmd /SC ONLOGON /RL LIMITED /F
Write-Host "The copilot will start when you sign in. Remove with: scripts\install_autostart.ps1 -Remove"
