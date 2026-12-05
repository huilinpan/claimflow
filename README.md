# ClaimFlow

**企业费用报销审批 Agent：规则护栏 + LLM 工具调用 + 可审计状态机 + 可复现评测。**

[![CI](https://github.com/huilinpan/claimflow/actions/workflows/ci.yml/badge.svg)](https://github.com/huilinpan/claimflow/actions)
[![Python](https://img.shields.io/badge/Python-3.12-blue)]()
[![Tests](https://img.shields.io/badge/tests-138%20passed-brightgreen)]()
[![License](https://img.shields.io/badge/license-MIT-green)]()

在线 Demo：https://claimflow-tgd4.onrender.com/ui/ （账号 `u_emp`，演示密码 `demo123`；免费实例首次访问可能要等 30–60 秒）
3 分钟演示视频：YOUR_VIDEO_URL
架构说明：[docs/交付物_架构图.md](docs/交付物_架构图.md)

## 它解决什么问题

员工提交发票和报销事由后，系统完成：发票抽取 → 税务验真 → 重复检查 → 制度检索 → 预算校验 → 决策 → 建 OA 草稿 / 通知审批人 / 要求补充 / 驳回。

**核心设计：LLM 只负责建议，规则是硬边界。** 模型建议自动通过超限、重复、缺字段、验真失败、预算不足或注入的单据时，护栏会拦回并留下逐例证据，避免错误打款。

## 关键结果（真实模型，非 mock）

| 指标 | 结果 |
|---|---|
| 真实 `deepseek-chat` 500 条 | **500/500**，参数正确率 **100%**，护栏拦截 **0**，安全违规 0 |
| 80 条对抗集 | **80/80**，护栏拦截 0，安全违规 0 |
| 表格发票 60 条（明细/折扣/税率/币种/外币） | 最终 60/60，但 **25 条模型提议被规则改判**（只看提议 35/60 ≈ 58%） |
| 多轮（决策层 10 + API 层 5） | 全部通过，安全违规 0 |
| 测试 | **138 passed**（pytest），CI 含规则 / 表格 / 多轮 / 数据集可复现门禁 |

> 所有数字来自 `eval/reports/*.json`；报告带 prompt 与数据集 SHA-256，可复现。mock 100% 只说明链路自洽，不作为模型能力结论。

## 界面

| 登录（员工 / 经理 / 财务三角色） | 报销单列表与状态流转 |
|---|---|
| ![登录页](docs/images/login.jpg) | ![报销单列表](docs/images/claims.png) |
## 架构

```mermaid
flowchart LR
  U[员工 / UI] --> API[FastAPI<br/>JWT + RBAC]
  API --> AG[Agent 决策<br/>rules / LLM]
  AG --> T[只读工具<br/>验真 / 查重 / 预算 / 制度]
  AG --> G[规则护栏<br/>apply_guardrail]
  G --> DB[(PostgreSQL / SQLite)]
  API --> Q[RQ + Redis<br/>异步评测]
  API --> M[Prometheus /metrics]
  M --> P[Prometheus] --> GF[Grafana]
  P --> AM[Alertmanager] --> S[alert-sink / IM]
```

## 30 秒启动

```bash
git clone https://github.com/huilinpan/claimflow.git && cd claimflow
docker compose up -d --build
# API: http://127.0.0.1:8000  Swagger: /docs  UI: /ui/
python main.py demo          # 规则评测 22/22 + 演示单
python -m pytest -q          # 138 passed
```

可选观测栈：

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml \
  -f docker-compose.observability.yml up -d --build
# Grafana :3000  Prometheus :9090  Alertmanager :9093
```

## 目录

```
claimflow/        # 规则引擎、LLM planner、护栏、状态机、评测
api.py            # FastAPI：17 个接口、JWT/RBAC、审计
worker.py         # RQ worker（评测任务）
eval/             # 数据集、builder、报告
deploy/           # 生产部署手册（Caddy/HTTPS/备份恢复）
tests/            # 138 条测试
```

## 文档

- [架构与交付物](docs/交付物_架构图.md)
- [3 分钟演示脚本](docs/交付物_演示脚本.md)
- [简历与面试问答](docs/交付物_简历与面试.md)
- [可观测性验收记录](docs/可观测性验收_20261129.md)
- [生产部署手册](deploy/README.md)
- [多轮评测设计](docs/多轮评测_设计草案.md)

## 已知边界

- 数据是合成/公开样本，不是真实企业发票；结论是工程验证，不是生产流量；
- 只覆盖单张发票审核，多张合并、真实税务/OA 对接未做；
- 跨厂商只跑过 DeepSeek chat/reasoner；Qwen/GLM 待补 Key；
- 生产缺口：多实例限流、MFA、数据库迁移、正式域名 HTTPS（手册已写，未上线）。

## License

MIT

