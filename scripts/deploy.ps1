<#
Pull the latest code from GitHub and (re)start the HR assistant on this machine.

    powershell -ExecutionPolicy Bypass -File scripts\deploy.ps1             # pull, test, restart
    powershell -ExecutionPolicy Bypass -File scripts\deploy.ps1 -SkipTests  # faster, skip pytest

Steps: refuse if there are uncommitted local edits -> git pull (fast-forward only) ->
uv sync -> pytest -> rebuild the policy index -> start Ollama if needed -> restart Streamlit.
The app runs in the background; its log is logs\app.log.
#>
param([switch]$SkipTests, [int]$Port = 8501)

$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)
function Step($msg) { Write-Host "`n==> $msg" -ForegroundColor Cyan }

Step "Checking for local changes"
if (git status --porcelain --untracked-files=no) {
    Write-Host "You have uncommitted edits here. Commit/push them or run 'git stash' first, then deploy again." -ForegroundColor Yellow
    git status --short --untracked-files=no
    exit 1
}

Step "Pulling latest code from GitHub"
$before = git rev-parse HEAD
git pull --ff-only
if ($LASTEXITCODE -ne 0) { throw "git pull failed (did someone rewrite history on GitHub?)" }
$after = git rev-parse HEAD
if ($before -eq $after) { Write-Host "Already up to date ($($after.Substring(0,7)))." }
else { git log --oneline "$before..$after" }

Step "Installing dependencies"
uv sync
if ($LASTEXITCODE -ne 0) { throw "uv sync failed" }

if (-not $SkipTests) {
    Step "Running tests"
    uv run pytest -q
    if ($LASTEXITCODE -ne 0) { throw "Tests failed: not restarting the app. The previous version is still running." }
}

Step "Rebuilding the policy index"
uv run python -m src.ingest
if ($LASTEXITCODE -ne 0) { throw "Indexing failed" }

$provider = (Select-String -Path .env -Pattern '^LLM_PROVIDER=(.+)$' -ErrorAction SilentlyContinue).Matches.Groups[1].Value
if ($provider -ne "anthropic") {
    Step "Checking Ollama"
    try { Invoke-RestMethod http://127.0.0.1:11434/api/tags -TimeoutSec 3 | Out-Null; Write-Host "Ollama is running." }
    catch {
        Write-Host "Starting Ollama..."
        Start-Process ollama -ArgumentList "serve" -WindowStyle Hidden
        Start-Sleep -Seconds 5
    }
}

Step "Restarting the app on port $Port"
Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue |
    ForEach-Object { Stop-Process -Id $_.OwningProcess -Force -Confirm:$false }
New-Item -ItemType Directory -Force logs | Out-Null
Start-Process uv -ArgumentList "run", "streamlit", "run", "app.py", "--server.headless", "true", "--server.port", "$Port" `
    -WindowStyle Hidden -RedirectStandardOutput logs\app.log -RedirectStandardError logs\app-error.log

for ($i = 0; $i -lt 60; $i++) {
    try {
        if ((Invoke-RestMethod "http://localhost:$Port/_stcore/health" -TimeoutSec 2) -eq "ok") {
            Write-Host "`nDeployed $((git rev-parse --short HEAD)). App: http://localhost:$Port" -ForegroundColor Green
            exit 0
        }
    } catch {}
    Start-Sleep -Seconds 1
}
throw "App did not start within 60s. See logs\app-error.log"
