param(
    [Parameter(Mandatory = $true)]
    [string]$File
)

$ErrorActionPreference = "Stop"

if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    throw "未找到 docker，请先安装并启动 Docker Desktop。"
}
if (-not (Test-Path $File)) {
    throw "备份文件不存在：$File"
}

$compose = @("-f", "docker-compose.yml", "-f", "docker-compose.prod.yml")
$containerPath = "/tmp/claimflow_restore.dump"

& docker compose @compose cp $File "db:$containerPath"
if ($LASTEXITCODE -ne 0) {
    throw "复制备份文件失败，退出码 $LASTEXITCODE"
}

& docker compose @compose exec -T db pg_restore -U claimflow -d claimflow --clean --if-exists $containerPath
if ($LASTEXITCODE -ne 0) {
    throw "pg_restore 失败，退出码 $LASTEXITCODE"
}

& docker compose @compose exec -T db rm -f $containerPath | Out-Null
Write-Host "恢复完成：$File"
