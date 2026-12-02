param([int]$Port = 8000)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
if (-not (Test-Path -LiteralPath '.venv\Scripts\python.exe')) {
    uv venv --python 3.11 .venv
    if ($LASTEXITCODE -ne 0) { throw '虚拟环境创建失败' }
}
if (-not (Test-Path -LiteralPath '.env')) {
    Copy-Item -LiteralPath '.env.example' -Destination '.env'
}
Write-Host "操作页面：http://127.0.0.1:$Port/"
Write-Host "接口文档：http://127.0.0.1:$Port/docs"
& '.\.venv\Scripts\python.exe' -X utf8 -m uvicorn app.main:create_app --factory --host 127.0.0.1 --port $Port
