# Playwright end-to-end suite against a freshly seeded demo (Windows). Starts the backend on port 8010 with a throw-away database.
$root = Split-Path -Parent $PSScriptRoot
$env:DATABASE_URL = "sqlite+aiosqlite:///$($root.Replace('\','/'))/backend/data/e2e.db"
$env:DISABLE_SCHEDULER = "1"
$env:LOGIN_IP_LIMIT = "100000"   # the browser suite signs in many times from one address
Set-Location "$root\backend"
& .\.venv\Scripts\python.exe -m app.seed --reset --scale small
$be = Start-Process "$root\backend\.venv\Scripts\python.exe" -ArgumentList "-m", "uvicorn", "app.main:app", "--port", "8010" -PassThru
try {
    Set-Location "$root\frontend"
    $env:E2E_API = "http://127.0.0.1:8010"
    npx playwright test @args
} finally { Stop-Process -Id $be.Id -Force -ErrorAction SilentlyContinue }
