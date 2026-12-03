# One-time setup (Windows): backend virtualenv + dependencies, frontend packages.
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location "$root\backend"
$py = $null
foreach ($c in @("py -3.14", "py -3.13", "py -3.12", "python3", "python")) {
    try { $v = & cmd /c "$c --version 2>&1"; if ($v -match "Python 3\.(1[2-9])") { $py = $c; break } } catch {}
}
if (-not $py) { throw "Python 3.12 or newer is required." }
Write-Host "Using $py"
if (-not (Test-Path ".venv")) { & cmd /c "$py -m venv .venv" }
& .\.venv\Scripts\python.exe -m pip install --upgrade pip | Out-Null
& .\.venv\Scripts\python.exe -m pip install -e ".[dev]"
if (-not (Test-Path ".env") -and (Test-Path "..\.env.example")) { Copy-Item "..\.env.example" ".env" }
Set-Location "$root\frontend"
if (Test-Path "package.json") { npm install }
Write-Host "Setup complete. Next: scripts\migrate.ps1, scripts\seed.ps1, scripts\dev.ps1"
