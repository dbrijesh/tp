$root = Split-Path -Parent $PSScriptRoot
& "$rootackend\.venv\Scripts\python.exe" "$PSScriptRoot\ai_bakeoff.py" @args
