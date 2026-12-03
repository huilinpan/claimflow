param(
    [string]$OutDir = "backups",
    [int]$Keep = 7
)

$ErrorActionPreference = "Stop"

if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    throw "未找到 docker，请先安装并启动 Docker Desktop。"
}

$compose = @("-f", "docker-compose.yml", "-f", "docker-compose.prod.yml")
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null

$stamp = Get-Date -Format "yyyyMMdd_HHmmss"
$localPath = Join-Path $OutDir "claimflow_$stamp.dump"
$containerPath = "/tmp/claimflow_$stamp.dump"

& docker compose @compose exec -T db pg_dump -U claimflow -d claimflow -Fc -f $containerPath
if ($LASTEXITCODE -ne 0) {
    throw "pg_dump 失败，退出码 $LASTEXITCODE"
}

& docker compose @compose cp "db:$containerPath" $localPath
if ($LASTEXITCODE -ne 0) {
    throw "导出备份失败，退出码 $LASTEXITCODE"
}

& docker compose @compose exec -T db rm -f $containerPath | Out-Null
Write-Host "备份完成：$localPath"

Get-ChildItem $OutDir -Filter "claimflow_*.dump" |
    Sort-Object LastWriteTime -Descending |
    Select-Object -Skip $Keep |
    Remove-Item -Force
