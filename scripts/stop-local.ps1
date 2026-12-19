# 听讼 · 本机一键停止（听讼服务 → MongoDB → PostgreSQL）
# 用法：pwsh -File .\scripts\stop-local.ps1
$root = Split-Path -Parent $PSScriptRoot
$rt = Join-Path $root '.hearing-data\runtime'

$conn = Get-NetTCPConnection -State Listen -LocalPort 8765 -ErrorAction SilentlyContinue | Select-Object -First 1
if ($conn) {
  Stop-Process -Id $conn.OwningProcess -Force -ErrorAction SilentlyContinue
  Write-Host "已停止听讼服务（pid $($conn.OwningProcess)）"
}

$ollama = Get-NetTCPConnection -State Listen -LocalPort 11434 -ErrorAction SilentlyContinue | Select-Object -First 1
if ($ollama) {
  Stop-Process -Id $ollama.OwningProcess -Force -ErrorAction SilentlyContinue
  Write-Host "已停止本地模型服务 Ollama（pid $($ollama.OwningProcess)）"
}

$mongo = Get-NetTCPConnection -State Listen -LocalPort 27017 -ErrorAction SilentlyContinue | Select-Object -First 1
if ($mongo) {
  Stop-Process -Id $mongo.OwningProcess -Force -ErrorAction SilentlyContinue
  Write-Host "已停止 MongoDB（pid $($mongo.OwningProcess)）"
}

if (Get-NetTCPConnection -State Listen -LocalPort 55432 -ErrorAction SilentlyContinue) {
  & 'D:\PostgreSQL16\bin\pg_ctl.exe' stop -D (Join-Path $rt 'pgdata') -m fast -w | Out-Null
  Write-Host '已停止 PostgreSQL'
}