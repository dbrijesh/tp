$root = Split-Path -Parent $PSScriptRoot
& "$rootackend\.venv\Scripts\python.exe" "$PSScriptRoot\ai_models.py" @args
