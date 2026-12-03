# Run the Vite dev server on http://localhost:5173, proxying /api and /ws to the backend (Windows).
$root = Split-Path -Parent $PSScriptRoot
Set-Location "$root\frontend"
npm run dev
