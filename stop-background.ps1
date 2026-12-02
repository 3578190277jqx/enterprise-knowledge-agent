param([switch]$Optimized)
$ErrorActionPreference = 'Stop'
$pidFileName = if ($Optimized) { 'data\optimized-server.pid' } else { 'data\background-server.pid' }
$pidFile = Join-Path $PSScriptRoot $pidFileName
if (-not (Test-Path -LiteralPath $pidFile)) {
    Write-Host '没有记录的后台演示服务。前台 start.ps1 启动的服务请在终端按 Ctrl+C。'
    exit 0
}
$servicePid = [int](Get-Content -LiteralPath $pidFile)
$service = Get-CimInstance Win32_Process -Filter "ProcessId=$servicePid"
if (-not $service) { Write-Host '后台服务已经退出。'; exit 0 }
$expectedPython = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if ($service.CommandLine -notmatch [regex]::Escape($expectedPython) -or $service.CommandLine -notmatch 'uvicorn.+app\.main:create_app') {
    throw '记录的进程不属于本项目，未执行停止。'
}
# Windows venv Python may launch a child interpreter; only stop our verified tree.
$children = @(Get-CimInstance Win32_Process -Filter "ParentProcessId=$servicePid")
foreach ($child in $children) {
    if ($child.CommandLine -match 'uvicorn.+app\.main:create_app') {
        Stop-Process -Id $child.ProcessId -ErrorAction SilentlyContinue
    }
}
Stop-Process -Id $servicePid -ErrorAction SilentlyContinue
Write-Host '已停止本项目的后台演示服务。'
