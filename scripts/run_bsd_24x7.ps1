<#
.SYNOPSIS
    7/24 Watchdog & Web Konsol Başlatıcısı — İDRAK / REINMANN BSD Otonom Araştırma Motoru.
    - Otomatik olarak `$HOME\.elan\bin` yolunu PATH'e ekler.
    - Web Arayüzünü (`http://127.0.0.1:8787`) başlatır (zaten açıksa tekrar başlatmaz).
    - `scripts\run_bsd_research.py` araştırma motorunu 7/24 izler, heartbeat donarsa kurtarır,
      Milenyum hedefi kapanınca (EXIT CODE 42) temiz şekilde durur.
#>
param(
    [int]$Port = 8787,
    [int]$StalenessMinutes = 45,
    [int]$MaxRestarts = 0,
    [switch]$DashboardOnly,
    [switch]$NoDashboard
)

$ErrorActionPreference = "Stop"

$AmsRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$PythonExe = "C:\Users\cagla\OneDrive\Belgeler\GitHub\Reinmann\.venv\Scripts\python.exe"
if (-not (Test-Path $PythonExe)) {
    $LocalVenv = Join-Path $AmsRoot ".venv\Scripts\python.exe"
    if (Test-Path $LocalVenv) { $PythonExe = $LocalVenv }
    else { throw "Python venv bulunamadi: $PythonExe" }
}

$RunnerScript = Join-Path $AmsRoot "scripts\run_bsd_research.py"
$RunnerDir = Join-Path $AmsRoot "reports\bsd_runner"
$HeartbeatFile = Join-Path $RunnerDir "heartbeat.txt"
$WatchdogLog = Join-Path $RunnerDir "watchdog_24x7.log"
$DashLog = Join-Path $RunnerDir "dashboard.log"

New-Item -ItemType Directory -Force -Path $RunnerDir | Out-Null

$ElanBin = Join-Path $env:USERPROFILE ".elan\bin"
if ((Test-Path $ElanBin) -and ($env:PATH -notlike "*$ElanBin*")) {
    $env:PATH = "$ElanBin;$env:PATH"
}
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"
$env:PYTHONPATH = Join-Path $AmsRoot "src"

function Write-WLog {
    param([string]$Msg)
    $line = "[{0}] {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $Msg
    Write-Host $line
    Add-Content -Path $WatchdogLog -Value $line -Encoding UTF8
}

if (-not $NoDashboard) {
    $listening = $false
    try {
        $resp = Invoke-WebRequest -Uri "http://127.0.0.1:$Port/api/state" -TimeoutSec 2 -UseBasicParsing -ErrorAction Stop
        if ($resp.StatusCode -eq 200) { $listening = $true }
    } catch { $listening = $false }

    if (-not $listening) {
        Write-WLog "Web Konsolu baslatiliyor -> http://127.0.0.1:$Port"
        $dashProc = Start-Process -FilePath $PythonExe `
            -ArgumentList @("-m", "reinmann.cli", "bsd-dashboard", "--host", "127.0.0.1", "--port", "$Port") `
            -WorkingDirectory $AmsRoot `
            -RedirectStandardOutput $DashLog `
            -RedirectStandardError (Join-Path $RunnerDir "dashboard.err.log") `
            -PassThru -WindowStyle Hidden
        Write-WLog "Web Konsolu PID=$($dashProc.Id) calisiyor: http://127.0.0.1:$Port"
    } else {
        Write-WLog "Web Konsolu zaten aktif: http://127.0.0.1:$Port"
    }
}

if ($DashboardOnly) {
    Write-WLog "DashboardOnly modu — yalnizca Web Konsolu acik birakildi."
    exit 0
}

$backoffSec = 10
$restarts = 0
$RunnerLog = Join-Path $RunnerDir "runner.log"
$PidFile = Join-Path $RunnerDir "runner.pid"

function Get-LiveRunnerPid {
    if (Test-Path $PidFile) {
        try {
            $rawPid = (Get-Content $PidFile -ErrorAction Stop | Select-Object -First 1).Trim()
            if ($rawPid -match '^\d+$') {
                $p = Get-Process -Id ([int]$rawPid) -ErrorAction SilentlyContinue
                if ($null -ne $p) { return [int]$rawPid }
            }
        } catch {}
    }
    return 0
}

while ($true) {
    if ($MaxRestarts -gt 0 -and $restarts -ge $MaxRestarts) {
        Write-WLog "MaxRestarts=$MaxRestarts sinirina ulasildi; durduruluyor."
        break
    }

    $existingPid = Get-LiveRunnerPid
    if ($existingPid -gt 0) {
        Write-WLog "Mevcut BSD kosucusu zaten aktif (PID=$existingPid); cift baslatilmadan izleniyor..."
        Start-Sleep -Seconds 30
        continue
    }

    $launchTime = Get-Date
    Write-WLog "BSD 7/24 arastirma motoru baslatiliyor (restart=#$restarts)..."
    $proc = Start-Process -FilePath $PythonExe `
        -ArgumentList @($RunnerScript, "--waves", "0", "--log-file", $RunnerLog) `
        -WorkingDirectory $AmsRoot `
        -PassThru -NoNewWindow
    Write-WLog "BSD motoru PID=$($proc.Id) basladi. Konsol: http://127.0.0.1:$Port"

    while (-not $proc.HasExited) {
        Start-Sleep -Seconds 45
        $proc.Refresh()
        if ($proc.HasExited) { break }
        if (Test-Path $HeartbeatFile) {
            try {
                $upMin = ((Get-Date) - $launchTime).TotalMinutes
                $ageMin = ((Get-Date) - (Get-Item $HeartbeatFile).LastWriteTime).TotalMinutes
                if ($upMin -gt $StalenessMinutes -and $ageMin -gt $StalenessMinutes) {
                    Write-WLog ("STALE HEARTBEAT ({0:N1} dk > {1} dk, uptime={2:N1} dk) PID={3}; yeniden baslatiliyor." -f $ageMin, $StalenessMinutes, $upMin, $proc.Id)
                    & taskkill /PID $proc.Id /T /F 2>&1 | Out-Null
                    $liveChild = Get-LiveRunnerPid
                    if ($liveChild -gt 0 -and $liveChild -ne $proc.Id) {
                        & taskkill /PID $liveChild /T /F 2>&1 | Out-Null
                    }
                    if (Test-Path $PidFile) {
                        Remove-Item -Path $PidFile -Force -ErrorAction SilentlyContinue
                    }
                    break
                }
            } catch {
                Write-WLog "Heartbeat kontrol uyarisi: $($_.Exception.Message)"
            }
        }
    }

    $proc.WaitForExit()
    $code = $proc.ExitCode
    $upSec = ((Get-Date) - $launchTime).TotalSeconds
    Write-WLog ("BSD motoru PID={0} cikis={1} (calisma={2:N1}s)." -f $proc.Id, $code, $upSec)

    if ($code -eq 42) {
        Write-WLog "MİLENYUM HEDEFİ LEAN 4 KERNEL TARAFINDAN DOĞRULANDI (EXIT 42) — İNSAN DENETİMİ İÇİN DURDURULDU!"
        exit 0
    }

    if ($upSec -ge 300) { $backoffSec = 10 } else { $backoffSec = [Math]::Min(300, $backoffSec * 2) }
    $restarts++
    Write-WLog "Yeniden baslatma #$restarts icin ${backoffSec}s bekleniyor..."
    Start-Sleep -Seconds $backoffSec
}
