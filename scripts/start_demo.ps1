# Start the decoupled motorARM demo:
#   engine        http://localhost:8000  (protected by ARM_ENGINE_API_KEY)
#   orchestrator  http://localhost:8100  (calls the engine over HTTP with X-API-Key,
#                                         reads ERPNext, uses the local Ollama model)
#
# Requirements: motorARM/.venv with both packages installed, a running ERPNext with
# ERPNEXT_URL / ERPNEXT_API_KEY / ERPNEXT_API_SECRET in the repo .env, and Ollama with
# the model pulled (ollama pull qwen3:4b-instruct).
#
# Usage:  powershell -ExecutionPolicy Bypass -File scripts\start_demo.ps1 [-EngineApiKey <key>]
# Stop:   Ctrl+C stops the orchestrator; the engine window/process is stopped on exit.

param(
    [string]$EngineApiKey = $env:ARM_ENGINE_API_KEY,
    [int]$EnginePort = 8000,
    [int]$OrchestratorPort = 8100
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) { throw "Python venv not found at $python" }

if (-not $EngineApiKey) {
    # Random per-run key: never written to disk, never sent to the browser.
    $EngineApiKey = [Convert]::ToBase64String((1..24 | ForEach-Object { Get-Random -Maximum 256 }))
}

Write-Host "Starting engine on port $EnginePort ..."
$engineEnv = @{ ARM_ENGINE_API_KEY = $EngineApiKey }
$previous = @{}
foreach ($k in $engineEnv.Keys) { $previous[$k] = [Environment]::GetEnvironmentVariable($k); [Environment]::SetEnvironmentVariable($k, $engineEnv[$k]) }
$engine = Start-Process -FilePath $python -PassThru -NoNewWindow `
    -WorkingDirectory (Join-Path $root "engine") `
    -ArgumentList "-m", "uvicorn", "decision_engine.api:app", "--host", "127.0.0.1", "--port", "$EnginePort"

try {
    $healthy = $false
    for ($i = 0; $i -lt 30; $i++) {
        Start-Sleep -Seconds 1
        try { Invoke-RestMethod "http://localhost:$EnginePort/v1/health" | Out-Null; $healthy = $true; break } catch {}
    }
    if (-not $healthy) { throw "Engine did not become healthy on port $EnginePort" }

    $env:ARM_ENGINE_URL = "http://localhost:$EnginePort"
    $env:ARM_ENGINE_API_KEY = $EngineApiKey
    $env:ARM_ERP_PROVIDER = "erpnext"
    $env:ARM_LLM_PROVIDER = "ollama"

    Write-Host "Starting orchestrator on http://localhost:$OrchestratorPort (engine over HTTP, ERPNext, Ollama) ..."
    & $python -m uvicorn arm_orchestrator.server:app --host 127.0.0.1 --port $OrchestratorPort
}
finally {
    if ($engine -and -not $engine.HasExited) { Stop-Process -Id $engine.Id -Force }
    foreach ($k in $previous.Keys) { [Environment]::SetEnvironmentVariable($k, $previous[$k]) }
}
