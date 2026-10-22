$ErrorActionPreference = 'Stop'
Set-Location (Join-Path $PSScriptRoot 'frontend')
npm ci
if ($LASTEXITCODE -ne 0) { throw 'npm install failed' }
npm start
