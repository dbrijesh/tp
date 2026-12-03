# Wipe the database and files, migrate and seed again (Windows).
param([string]$Scale = "small")
$root = Split-Path -Parent $PSScriptRoot
Set-Location "$root\backend"
& .\.venv\Scripts\python.exe -m app.seed --reset --scale $Scale
