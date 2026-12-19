# 听讼 · 本机一键启动（PostgreSQL 55432 → MongoDB 27017 → 听讼服务 8765）
# 用法：pwsh -File .\scripts\start-local.ps1
param([switch]$NoOpen)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$rt = Join-Path $root '.hearing-data\runtime'
$pgBin = 'D:\PostgreSQL16\bin'

function Test-Port([int]$Port) {
  return [bool](Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue)
}
function Wait-Port([int]$Port, [int]$Seconds = 30) {
  for ($i = 0; $i -lt $Seconds * 2; $i++) {
    if (Test-Port $Port) { return $true }
    Start-Sleep -Milliseconds 500
  }
  return $false
}

if (-not (Test-Path (Join-Path $rt 'pgdata\PG_VERSION'))) { throw "缺少项目专用 PostgreSQL 数据目录：$rt\pgdata" }
if (-not (Test-Port 55432)) {
  Start-Process -FilePath (Join-Path $pgBin 'postgres.exe') -ArgumentList @('-D', "`"$(Join-Path $rt 'pgdata')`"") -WindowStyle Hidden -RedirectStandardOutput (Join-Path $rt 'pg-stdout.log') -RedirectStandardError (Join-Path $rt 'pg-stderr.log') | Out-Null
  if (-not (Wait-Port 55432)) { throw 'PostgreSQL 启动失败，请查看 .hearing-data\runtime\pg-stderr.log' }
}
Write-Host 'PostgreSQL 已就绪  127.0.0.1:55432'

$mongod = (Get-ChildItem (Join-Path $rt 'mongodb') -Recurse -Filter 'mongod.exe' -ErrorAction SilentlyContinue | Select-Object -First 1).FullName
if (-not $mongod) { throw "缺少 MongoDB 可执行文件：$rt\mongodb" }
if (-not (Test-Port 27017)) {
  New-Item -ItemType Directory -Force -Path (Join-Path $rt 'mongodata') | Out-Null
  Start-Process -FilePath $mongod -ArgumentList @('--dbpath', "`"$(Join-Path $rt 'mongodata')`"", '--port', '27017', '--bind_ip', '127.0.0.1', '--logpath', "`"$(Join-Path $rt 'mongo.log')`"") -WindowStyle Hidden | Out-Null
  if (-not (Wait-Port 27017)) { throw 'MongoDB 启动失败，请查看 .hearing-data\runtime\mongo.log' }
}
Write-Host 'MongoDB 已就绪     127.0.0.1:27017'

# 本地开源模型：Ollama + qwen3.5:4b（本机推理，不依赖云端 API 密钥）
$ollama = (Get-Command ollama -ErrorAction SilentlyContinue).Source
if (-not $ollama) { $ollama = Join-Path $env:LOCALAPPDATA 'Programs\Ollama\ollama.exe' }
$modelsDir = Join-Path $rt 'ollama-models'
if (Test-Path $ollama) {
  if (-not (Test-Port 11434)) {
    New-Item -ItemType Directory -Force -Path $modelsDir | Out-Null
    $ollamaEnv = @{
      OLLAMA_HOST            = '127.0.0.1:11434'
      OLLAMA_MODELS          = $modelsDir
      OLLAMA_CONTEXT_LENGTH  = '16384'
      OLLAMA_KV_CACHE_TYPE   = 'q8_0'
      OLLAMA_FLASH_ATTENTION = '1'
      OLLAMA_KEEP_ALIVE      = '30m'
      OLLAMA_MAX_LOADED_MODELS = '1'
      NO_PROXY               = '127.0.0.1,localhost,::1'
    }
    Start-Process -FilePath $ollama -ArgumentList 'serve' -WindowStyle Hidden -Environment $ollamaEnv -RedirectStandardOutput (Join-Path $rt 'ollama.out.log') -RedirectStandardError (Join-Path $rt 'ollama.err.log') | Out-Null
    if (-not (Wait-Port 11434 30)) { Write-Warning 'Ollama 启动较慢，本地模型暂不可用；不影响使用云端 API 模型。' }
  }
  if (Test-Port 11434) {
    try {
      $tags = Invoke-RestMethod 'http://127.0.0.1:11434/api/tags' -TimeoutSec 3
      $hasModel = @($tags.models | ForEach-Object { $_.name }) -match '^qwen3\.5:4b'
      if (-not $hasModel) {
        Write-Host '首次运行：正在下载本地开源模型 qwen3.5:4b（约 3.3GB，需要联网）…'
        $env:OLLAMA_HOST = '127.0.0.1:11434'
        $env:OLLAMA_MODELS = $modelsDir
        & $ollama pull qwen3.5:4b
      }
    } catch {}
    Write-Host '本地开源模型已就绪  http://127.0.0.1:11434  （qwen3.5:4b，本机推理）'
  }
} else {
  Write-Warning '未找到 Ollama，跳过本地模型启动（可在网页右上角「模型设置」填写云端 API Key）。'
}

$python = Join-Path $root '.venv\Scripts\python.exe'
if (-not (Test-Path $python)) { throw '缺少 .venv，请先按 README 创建虚拟环境并安装 requirements.txt' }

if (-not (Test-Port 8765)) {
  $env:PYTHONUTF8 = '1'
  Start-Process -FilePath $python -ArgumentList 'run.py' -WorkingDirectory $root -RedirectStandardOutput (Join-Path $rt 'server.out.log') -RedirectStandardError (Join-Path $rt 'server.err.log') -WindowStyle Hidden | Out-Null
  $ready = $false
  for ($i = 0; $i -lt 60; $i++) {
    Start-Sleep -Milliseconds 500
    try {
      if ((Invoke-WebRequest 'http://127.0.0.1:8765/api/config' -TimeoutSec 2 -UseBasicParsing).StatusCode -eq 200) { $ready = $true; break }
    } catch {}
  }
  if (-not $ready) { throw '听讼服务启动失败，请查看 .hearing-data\runtime\server.err.log' }
}
Write-Host '听讼服务已就绪    http://127.0.0.1:8765/'
if (-not $NoOpen) { Start-Process 'http://127.0.0.1:8765/' }