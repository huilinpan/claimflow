# ClaimFlow 生产部署手册

面向单机 Docker Compose 部署（一台 Linux 云主机 / 内网服务器）。目标是**能按步骤上线、能备份恢复、能回滚、出问题能定位**，不追求多活。

> 本手册不包含任何真实密钥。所有示例值都是占位符，部署时用命令生成并写进服务器上的 `.env`（`.env` 已在 `.gitignore` 中，禁止提交）。

## 0. 前提

- 一台安装 Docker 24+ 与 Docker Compose v2 的主机；
- 域名一条 A 记录指向主机公网 IP（例如 `claimflow.example.com`）；
- 防火墙放行 80 / 443（Caddy 申请证书与反代）；数据库 / Redis 不对外暴露；
- 服务器能访问镜像仓库与 LLM API（如果启用真实模型）。

## 1. 环境变量

在项目根目录创建 `.env`（从 `.env.example` 复制后修改）：

```bash
cp .env.example .env
```

| 变量 | 必填 | 示例 / 生成方式 | 说明 |
|---|---|---|---|
| `CLAIMFLOW_DOMAIN` | 是 | `claimflow.example.com` | 不设置时默认 `:80`，只提供 HTTP 演示；设置后 Caddy 自动申请并续期 HTTPS |
| `CLAIMFLOW_ENV` | 是 | `production` | 生产模式；配合下一条启用 JWT fail-fast |
| `CLAIMFLOW_JWT_SECRET` | 是 | `python -c "import secrets;print(secrets.token_urlsafe(48))"` | **至少 32 字符**；默认值 / 弱密钥 / 短密钥会让 API 拒绝启动 |
| `CLAIMFLOW_JWT_OLD_SECRETS` | 否 | 逗号分隔 | 密钥轮换期间保留旧密钥，存量 token 不失效 |
| `POSTGRES_PASSWORD` | 是 | `openssl rand -hex 24` | 初始化数据库时写入；**首次启动后修改不会自动改库密码**，需 `ALTER USER` |
| `CLAIMFLOW_DEMO_PASSWORD` | 是 | 强密码 | 演示账号密码；不需要演示账号时也不要保留 `demo123` |
| `LLM_PROVIDER` / `LLM_BASE_URL` / `LLM_MODEL` / `LLM_API_KEY` | 按需 | `openai` / `https://api.deepseek.com` / `deepseek-chat` / `sk-...` | 评测与真实模型调用；不配置时用 mock |
| `GRAFANA_ADMIN_PASSWORD` | 观测栈必填 | 强密码 | 只有启用 `docker-compose.observability.yml` 时需要 |
| `CLAIMFLOW_API_PORT` | 否 | `8000` | API 只绑定 `127.0.0.1`，对外统一走 Caddy |

检查配置是否能被 Compose 正确解析（不打印敏感值）：

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml config -q
```

## 2. 首次部署

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build
docker compose -f docker-compose.yml -f docker-compose.prod.yml ps
```

验证：

```bash
curl -fsS http://127.0.0.1:8000/health        # 本机直连，应为 {"status":"ok",...}
curl -fsS https://claimflow.example.com/health # 经 Caddy + HTTPS
curl -fsS https://claimflow.example.com/metrics | head
docker compose -f docker-compose.yml -f docker-compose.prod.yml logs --tail=50 caddy
```

期望：`/health` 里 `db=postgres`、`queue=ok`、`alerts=[]`；Caddy 日志显示证书申请成功（首次约 10–30 秒）。

如果 API 起不来并报 `CLAIMFLOW_ENV=production 时必须设置至少 32 字符的 CLAIMFLOW_JWT_SECRET`，按第 1 节生成强密钥后 `up -d` 重建 API 即可。

## 3. 安全基线

- API / worker 使用 `no-new-privileges`、`cap_drop: ALL`，容器内非 root 用户 `app`；
- API 端口只绑定 `127.0.0.1`，对外只有 Caddy 的 80 / 443；
- `.env` 不入库；CI / 日志不得打印 `LLM_API_KEY`、`CLAIMFLOW_JWT_SECRET`、`POSTGRES_PASSWORD`；
- 上线后立即修改 `CLAIMFLOW_DEMO_PASSWORD`，或删除演示账号；
- 生产模式必须设置 `CLAIMFLOW_ENV=production`，否则默认密钥只会被当作演示配置；
- 建议在 Caddy 前再加一层云防火墙 / WAF，并限制 `/metrics` 只允许内网抓取。

## 4. 备份与恢复

备份（Windows / Linux 都可用，脚本会把 `pg_dump` 产物写进 `backups/`，默认保留最近 7 份）：

```powershell
powershell -ExecutionPolicy Bypass -File scripts/backup.ps1
```

Linux 等价命令：

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml exec -T db \
  pg_dump -U claimflow -d claimflow -Fc > backups/claimflow_$(date +%Y%m%d_%H%M%S).dump
```

恢复：

```bash
# 1) 先停 API / worker，避免写入
docker compose -f docker-compose.yml -f docker-compose.prod.yml stop api worker
# 2) 恢复（Windows 用 scripts/restore.ps1，Linux 直接 pg_restore）
docker compose -f docker-compose.yml -f docker-compose.prod.yml exec -T db \
  pg_restore -U claimflow -d claimflow --clean --if-exists < backups/claimflow_YYYYMMDD_HHMMSS.dump
# 3) 重新拉起
docker compose -f docker-compose.yml -f docker-compose.prod.yml start api worker
```

建议每周自动备份 + 每月做一次**恢复演练**；备份文件要落到另一块盘或对象存储，不要只留在容器卷。
### 恢复演练记录（2026-11-30）

- 备份：`scripts/backup.ps1` → `backups/claimflow_20261130_112103.dump`（33,896 字节）；
- 恢复：`createdb claimflow_restore_check` + `pg_restore --clean --if-exists`（exit 0）；
- 计数对比（主库 vs 恢复库）：users 3/3、claims 6/6、eval_jobs 0/0、invoices 100/100；
- 演练后已 `dropdb` 删除临时库、清理容器内 dump；主库与 API 未受影响；
- 没有直接执行 `scripts/restore.ps1`（它会覆盖主库演示数据），验证的是同一条 `pg_restore` 链路；证据见 `docs/evidence/backup_restore_20261130.txt`。

## 5. 升级与回滚

升级前先打镜像标签，便于回滚：

```bash
docker tag claimflow:latest claimflow:rollback-$(date +%Y%m%d)
docker compose -f docker-compose.yml -f docker-compose.prod.yml build
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d
```

回滚：

```bash
docker tag claimflow:rollback-YYYYMMDD claimflow:latest
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --no-build
```

数据库结构变更由启动时 `init_db()` 幂等执行；升级前仍建议先备份。跨大版本回滚时，如果新版本已经写入新字段，回滚镜像可能读不了新数据，优先用「备份 + 恢复」而不是只回滚镜像。

## 6. 排障速查

| 现象 | 先看什么 | 常见原因 |
|---|---|---|
| API 反复重启 | `docker compose ... logs api --tail=50` | JWT 密钥不合规 / 数据库密码不对 / 端口占用 |
| 502 / 504 | `logs caddy`、`logs api`、`curl 127.0.0.1:8000/health` | API 没起来、Caddy 与 api 网络不通 |
| HTTPS 证书失败 | `logs caddy`、DNS、80/443 是否放行 | 域名未解析、端口被占用、Let's Encrypt 限流 |
| 队列积压 | `/health` 的 `queue_depth`、`/metrics` 的 `claimflow_queue_depth` | worker 挂了或 Redis 不可用 |
| 评测任务卡住 | `logs worker`、`/health` 的 `heartbeat_age_seconds` | worker 重启、任务心跳超时；`auto_resume` 会自愈 |

## 7. 可选：观测栈

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml \
  -f docker-compose.observability.yml up -d --build
```

Grafana `127.0.0.1:3000`、Prometheus `127.0.0.1:9090`、Alertmanager `127.0.0.1:9093` 都只绑定本机；远程查看请用 SSH 隧道，不要直接暴露公网。告警转发在 `CLAIMFLOW_ALERT_FORWARD_URL` 配置（飞书 / 企微 / Slack），详见主 README 的可观测章节。

---

相关文件：`docker-compose.prod.yml`（资源限制 / Caddy）、`deploy/Caddyfile`（反代与安全头）、`scripts/backup.ps1`、`scripts/restore.ps1`、`.env.example`（不含真实值）。

