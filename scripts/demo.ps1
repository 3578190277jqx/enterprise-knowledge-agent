param([string]$BaseUrl = 'http://127.0.0.1:8000')
$ErrorActionPreference = 'Stop'
function Run-Agent([string]$Message) {
    $payload = @{ message = $Message } | ConvertTo-Json -Compress
    Invoke-RestMethod -Method Post -Uri "$BaseUrl/agent/run" -ContentType 'application/json; charset=utf-8' -Body ([Text.Encoding]::UTF8.GetBytes($payload))
}
$health = Invoke-RestMethod "$BaseUrl/health"
Write-Host "当前模式：$($health.mode)"
Write-Host '1. 查询制度与来源'
$policy = Run-Agent '请假需要哪些信息？'
$policy | ConvertTo-Json -Depth 8
if ($policy.status -eq 'failed') { throw $policy.answer }
Write-Host '2. 查询余额'
$balance = Run-Agent '我还剩多少年假余额？'
$balance | ConvertTo-Json -Depth 8
Write-Host '3. 创建草稿（不提交、不扣余额）'
$nextDate = (Get-Date).AddDays(7).ToString('yyyy-MM-dd')
$application = Run-Agent "申请年假2天，开始日期$nextDate，原因：家庭事务"
$application | ConvertTo-Json -Depth 8
if ($application.status -ne 'awaiting_confirmation') { throw '没有生成可确认草稿，请查看输出' }
$draft = $application.drafts[0]
Write-Host '4. 脚本显式模拟员工确认（这一步会扣除演示余额 2 天）'
$confirmation = @{ confirmation_token = $draft.confirmation_token } | ConvertTo-Json -Compress
Invoke-RestMethod -Method Post -Uri "$BaseUrl/drafts/$($draft.draft_id)/confirm" -ContentType 'application/json' -Body $confirmation | ConvertTo-Json
Write-Host '5. 重复确认：验证不会再次扣除余额'
Invoke-RestMethod -Method Post -Uri "$BaseUrl/drafts/$($draft.draft_id)/confirm" -ContentType 'application/json' -Body $confirmation | ConvertTo-Json
Write-Host '6. 读取运行轨迹（草稿生成时的历史快照）'
Invoke-RestMethod "$BaseUrl/runs/$($application.run_id)" | ConvertTo-Json -Depth 8
