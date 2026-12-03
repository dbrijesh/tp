# Start backend and frontend together (Windows). Ctrl+C stops both.
$root = Split-Path -Parent $PSScriptRoot
$be = Start-Process powershell -ArgumentList "-NoProfile", "-File", "$PSScriptRoot\dev-backend.ps1" -PassThru
$fe = Start-Process powershell -ArgumentList "-NoProfile", "-File", "$PSScriptRoot\dev-frontend.ps1" -PassThru
Write-Host "Backend  http://localhost:8000   (API docs /docs)"
Write-Host "Frontend http://localhost:5173   (demo logins: README.md)"
try { Wait-Process -Id $be.Id, $fe.Id } finally { Stop-Process -Id $be.Id, $fe.Id -Force -ErrorAction SilentlyContinue }
