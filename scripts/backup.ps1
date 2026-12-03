# Online backup of the SQLite database and uploaded files into backups\<timestamp> (Windows).
$root = Split-Path -Parent $PSScriptRoot
$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$dest = "$root\backups\$stamp"
New-Item -ItemType Directory -Force $dest | Out-Null
Set-Location "$root\backend"
& .\.venv\Scripts\python.exe -c "import sqlite3,sys; s=sqlite3.connect('data/etreasury.db'); d=sqlite3.connect(sys.argv[1]); s.backup(d); d.close(); s.close()" "$dest\etreasury.db"
if (Test-Path "$root\backend\data\files") { Copy-Item "$root\backend\data\files" "$dest\files" -Recurse }
Write-Host "Backup written to $dest"
