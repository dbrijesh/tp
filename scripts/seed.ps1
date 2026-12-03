# Seed the demo world (Windows). Usage: scripts\seed.ps1 [-Scale small|medium|large] [-Reset]
param([string]$Scale = "small", [switch]$Reset)
$root = Split-Path -Parent $PSScriptRoot
Set-Location "$root\backend"
$args = @("-m", "app.seed", "--scale", $Scale)
if ($Reset) { $args += "--reset" }
& .\.venv\Scripts\python.exe @args
