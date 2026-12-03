# Backend tests (and frontend unit tests when present) (Windows).
$root = Split-Path -Parent $PSScriptRoot
Set-Location "$root\backend"
& .\.venv\Scripts\python.exe -m pytest tests -q @args
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
if (Test-Path "$root\frontend\package.json") { Set-Location "$root\frontend"; npm run test --if-present }
