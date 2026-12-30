<#
.SYNOPSIS
    Starts the full AuditProof local stack (Ollama, FastAPI backend, Next.js web UI).

.DESCRIPTION
    Windows PowerShell 5.1 compatible launcher for AuditProof.
    Reuses already-running Ollama and FastAPI instances and only stops
    child processes that this script itself started on Ctrl+C / exit.

.PARAMETER ApiPort
    Port for the FastAPI backend (default: 8000).

.PARAMETER WebPort
    Port for the Next.js frontend (default: 3000).

.PARAMETER SkipOllama
    Skip checking/starting local Ollama.

.PARAMETER Production
    Run the Next.js production server (`pnpm start`) instead of `pnpm dev`.
#>
[CmdletBinding()]
param(
    [int]$ApiPort = 8000,
    [int]$WebPort = 3000,
    [switch]$SkipOllama,
    [switch]$Production
)

$ErrorActionPreference = "Stop"

$RepoRoot = $PSScriptRoot
$BackendDir = Join-Path $RepoRoot "backend"
$WebDir = Join-Path $RepoRoot "web"
$LogDir = Join-Path $RepoRoot "data\logs"
$BackendPython = Join-Path $BackendDir ".venv\Scripts\python.exe"

$OllamaUrl = "http://127.0.0.1:11434/api/tags"
$HealthUrl = "http://127.0.0.1:$ApiPort/api/v1/health"
$PublicApiUrl = "http://localhost:$ApiPort/api/v1"
$PublicWebUrl = "http://localhost:$WebPort"

if (-not (Test-Path $LogDir)) {
    New-Item -ItemType Directory -Path $LogDir -Force | Out-Null
}

$StartedProcesses = @()
$PreviousApiUrl = $env:NEXT_PUBLIC_AUDITPROOF_API_URL
$PushedWebDir = $false

function Invoke-JsonProbe {
    param(
        [Parameter(Mandatory = $true)][string]$Url,
        [int]$TimeoutSec = 2
    )
    try {
        return Invoke-RestMethod -Uri $Url -Method Get -TimeoutSec $TimeoutSec -ErrorAction Stop
    } catch {
        return $null
    }
}

function Wait-ForJsonEndpoint {
    param(
        [Parameter(Mandatory = $true)][string]$Url,
        [Parameter(Mandatory = $true)][int]$MaxWaitSec,
        [Parameter(Mandatory = $true)][string]$Label
    )
    $deadline = (Get-Date).AddSeconds($MaxWaitSec)
    while ((Get-Date) -lt $deadline) {
        $resp = Invoke-JsonProbe -Url $Url -TimeoutSec 2
        if ($null -ne $resp) {
            return $resp
        }
        Start-Sleep -Milliseconds 500
    }
    Write-Warning "$Label did not respond at $Url within ${MaxWaitSec}s."
    return $null
}

function Find-OllamaExecutable {
    $cmd = Get-Command ollama -ErrorAction SilentlyContinue
    if ($null -ne $cmd -and $cmd.Source) {
        return $cmd.Source
    }
    if ($env:LOCALAPPDATA) {
        $candidate = Join-Path $env:LOCALAPPDATA "Programs\Ollama\ollama.exe"
        if (Test-Path $candidate) {
            return $candidate
        }
    }
    return $null
}

function Register-StartedProcess {
    param(
        [Parameter(Mandatory = $true)][System.Diagnostics.Process]$Process,
        [Parameter(Mandatory = $true)][string]$Name
    )
    $script:StartedProcesses += [PSCustomObject]@{
        Name    = $Name
        Process = $Process
    }
}

$OllamaModels = @()
$OllamaStatus = "skipped"
$HealthData = $null

try {
    # ------------------------------------------------------------------
    # Step 1: Ollama
    # ------------------------------------------------------------------
    if (-not $SkipOllama) {
        Write-Host "[1/3] Checking Ollama ($OllamaUrl)..." -ForegroundColor Cyan
        $tagsResp = Invoke-JsonProbe -Url $OllamaUrl -TimeoutSec 2
        if ($null -ne $tagsResp) {
            $OllamaStatus = "running (existing)"
        } else {
            $ollamaExe = Find-OllamaExecutable
            if ($null -eq $ollamaExe) {
                $OllamaStatus = "not installed"
                Write-Warning "Ollama executable not found in PATH or `$env:LOCALAPPDATA\Programs\Ollama\ollama.exe. Continuing without Ollama."
            } else {
                $ollamaOut = Join-Path $LogDir "ollama.log"
                $ollamaErr = Join-Path $LogDir "ollama.err.log"
                Write-Host "      Starting Ollama serve (logs: $ollamaOut)..." -ForegroundColor DarkGray
                $ollamaProc = Start-Process -FilePath $ollamaExe `
                    -ArgumentList "serve" `
                    -RedirectStandardOutput $ollamaOut `
                    -RedirectStandardError $ollamaErr `
                    -WindowStyle Hidden `
                    -PassThru
                Register-StartedProcess -Process $ollamaProc -Name "Ollama (PID $($ollamaProc.Id))"
                $tagsResp = Wait-ForJsonEndpoint -Url $OllamaUrl -MaxWaitSec 15 -Label "Ollama"
                if ($null -ne $tagsResp) {
                    $OllamaStatus = "running (started PID $($ollamaProc.Id))"
                } else {
                    $OllamaStatus = "unresponsive (check $ollamaErr)"
                }
            }
        }

        if ($null -ne $tagsResp -and $null -ne $tagsResp.models) {
            foreach ($m in $tagsResp.models) {
                if ($m.name) {
                    $OllamaModels += [string]$m.name
                }
            }
        }
    } else {
        Write-Host "[1/3] Skipping Ollama (-SkipOllama)." -ForegroundColor DarkGray
    }

    # ------------------------------------------------------------------
    # Step 2: FastAPI Backend
    # ------------------------------------------------------------------
    Write-Host "[2/3] Checking FastAPI backend ($HealthUrl)..." -ForegroundColor Cyan
    $HealthData = Invoke-JsonProbe -Url $HealthUrl -TimeoutSec 2
    if ($null -ne $HealthData) {
        Write-Host "      Backend already running." -ForegroundColor Green
    } else {
        if (-not (Test-Path $BackendPython)) {
            throw "Backend virtualenv Python not found at '$BackendPython'. Set up backend\.venv first."
        }
        $backendOut = Join-Path $LogDir "backend.log"
        $backendErr = Join-Path $LogDir "backend.err.log"
        $uvicornArgs = @("-m", "uvicorn", "auditproof.api:app", "--host", "127.0.0.1", "--port", "$ApiPort")
        Write-Host "      Starting FastAPI backend (logs: $backendOut)..." -ForegroundColor DarkGray
        $backendProc = Start-Process -FilePath $BackendPython `
            -ArgumentList $uvicornArgs `
            -WorkingDirectory $BackendDir `
            -RedirectStandardOutput $backendOut `
            -RedirectStandardError $backendErr `
            -WindowStyle Hidden `
            -PassThru
        Register-StartedProcess -Process $backendProc -Name "FastAPI backend (PID $($backendProc.Id))"
        $HealthData = Wait-ForJsonEndpoint -Url $HealthUrl -MaxWaitSec 20 -Label "FastAPI backend"
        if ($null -eq $HealthData) {
            Write-Warning "Check backend logs at $backendOut and $backendErr."
        }
    }

    # ------------------------------------------------------------------
    # Status Summary
    # ------------------------------------------------------------------
    Write-Host ""
    Write-Host "========================================" -ForegroundColor Green
    Write-Host "  AuditProof Local Stack" -ForegroundColor Green
    Write-Host "========================================" -ForegroundColor Green
    Write-Host "  Web UI      : $PublicWebUrl"
    Write-Host "  Backend API : $PublicApiUrl/health"
    if ($null -ne $HealthData) {
        $docCount = $HealthData.documents_indexed
        $provider = $HealthData.llm_provider
        $model = $HealthData.llm_model
        Write-Host "  Health      : $($HealthData.status) | provider=$provider | model=$model | docs=$docCount"
    } else {
        Write-Host "  Health      : unreachable" -ForegroundColor Yellow
    }
    if ($OllamaModels.Count -gt 0) {
        Write-Host "  Ollama      : $OllamaStatus | models: $($OllamaModels -join ', ')"
    } else {
        Write-Host "  Ollama      : $OllamaStatus"
    }
    Write-Host "  Press Ctrl+C to stop services started by this script."
    Write-Host "========================================" -ForegroundColor Green
    Write-Host ""

    # ------------------------------------------------------------------
    # Step 3: Next.js Web UI
    # ------------------------------------------------------------------
    $modeLabel = "dev"
    $pnpmScript = "dev"
    if ($Production) {
        $modeLabel = "production"
        $pnpmScript = "start"
    }

    $pnpmCmd = Get-Command pnpm -ErrorAction SilentlyContinue
    if ($null -eq $pnpmCmd) {
        throw "pnpm was not found in PATH. Install pnpm to start the Next.js web UI."
    }

    Write-Host "[3/3] Starting Next.js web UI ($modeLabel) on port $WebPort..." -ForegroundColor Cyan
    $env:NEXT_PUBLIC_AUDITPROOF_API_URL = $PublicApiUrl

    Push-Location $WebDir
    $PushedWebDir = $true
    & $pnpmCmd.Source $pnpmScript -p $WebPort
} finally {
    if ($PushedWebDir) {
        Pop-Location
    }

    if ($null -eq $PreviousApiUrl) {
        Remove-Item Env:NEXT_PUBLIC_AUDITPROOF_API_URL -ErrorAction SilentlyContinue
    } else {
        $env:NEXT_PUBLIC_AUDITPROOF_API_URL = $PreviousApiUrl
    }

    if ($StartedProcesses.Count -gt 0) {
        Write-Host ""
        Write-Host "Stopping services started by this script..." -ForegroundColor Cyan
        for ($i = $StartedProcesses.Count - 1; $i -ge 0; $i--) {
            $entry = $StartedProcesses[$i]
            try {
                if ($null -ne $entry.Process -and -not $entry.Process.HasExited) {
                    Write-Host "  Stopping $($entry.Name)..." -ForegroundColor DarkGray
                    & taskkill /PID $entry.Process.Id /T /F 2>$null | Out-Null
                    if (-not $entry.Process.HasExited) {
                        Stop-Process -Id $entry.Process.Id -Force -ErrorAction SilentlyContinue
                    }
                }
            } catch {
                Write-Warning "Failed to stop $($entry.Name): $($_.Exception.Message)"
            }
        }
    }
}
