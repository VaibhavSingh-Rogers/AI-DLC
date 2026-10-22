$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
if (-not (Test-Path '.env')) { throw 'Copy .env.example to .env and configure it first' }
if (-not (Test-Path '.venv')) { py -3 -m venv .venv; if ($LASTEXITCODE -ne 0) { throw 'Failed to create Python venv' } }
& '.\.venv\Scripts\python.exe' -m pip install -r requirements.txt
if ($LASTEXITCODE -ne 0) { throw 'pip install failed' }
& '.\.venv\Scripts\python.exe' -m uvicorn app.main:app --host 127.0.0.1 --port 8000
