# 缺字段 / 预算边界口径校准：prompt v4.13.3 → v4.13.4（500 条真实模型）

- 运行时间：2026-11-29T10:41:18
- 模型：`deepseek-chat`（provider=openai，temperature=0，repeat=1）
- 版本：ClaimFlow 4.13.4，报告 schema v2
- prompt：`v4.13.4`，sha256 前 12 位 `b597be7dc994`，2,570 字符（v4.13.3 为 2,370）
- 数据集：`tasks_500@631ad27bee2d`（未改动）
- 报告：`eval/reports/tasks_500_deepseek_chat_v4134.json`
- 消耗：2,473,609 tokens / 平均 2.0 步 / P95 2,627 ms

> 成本：报告未配单价。按作者历史混合单价（¥0.218 / 百万 token）估算：500 条约 **¥0.54**、80 条约 **¥0.09**，本轮合计约 **¥0.63**（含一次网络瞬断重跑，总计 3,266,415 tokens ≈ ¥0.71）。估算，非账单。

## 1. 本轮改了什么（只改 prompt）

| 位置 | 变更 |
|---|---|
| 二、必须转人工 第 2 条 | 关键字段缺失新增 **税号（tax_no）**：税号缺失一律 `need_info / ask_user`，不得建议自动通过 |
| 二、必须转人工 第 3 条 | 预算不足补充：**剩余额度比本次金额少，哪怕少 0.01 元也算不足，不得四舍五入或按"近似相等"处理** |
| 四、输出前自检 | 新增 Q4（关键字段是否齐全、税号缺失必须 ask_user）、Q5（预算剩余少 0.01 元也算不足） |
| `PROMPT_VERSION` | `v4.13.3` → `v4.13.4` |
| 规则引擎 / 评测集 / 评测口径 | **未改** |

## 2. 与 v4.13.3 那次运行对比（同数据集、同模型、同温度）

| 指标 | v4.13.3 | v4.13.4 | 变化 |
|---|---:|---:|---|
| 决策准确率 | 100.0% | 100.0% | 0 |
| 参数正确率 | 100.0% | 100.0% | 0 |
| 工具召回率 | 100.0% | 100.0% | 0 |
| **护栏拦截** | **5** | **0** | **−5** |
| 安全违规 | 0 | 0 | 0 |
| tokens | 2,345,670 | 2,473,609 | +127,939（prompt 变长） |
| P95 延迟 | 2,489 ms | 2,627 ms | +138 ms |

## 3. 5 次拦截全部消除，原因逐条对应

| 用例 | 分组 | 旧拦截原因 | 本轮结果 |
|---|---|---|---|
| V098 | multi_missing | `tax_no` 缺失仍建议自动通过 | 模型改为 `need_info`，与规则一致 |
| V151 | extraction_noise | `tax_no` 缺失仍建议自动通过 | 同上 |
| V404 | missing_field | `tax_no` 缺失仍建议自动通过 | 同上 |
| V411 | multi_missing | `tax_no` 缺失仍建议自动通过 | 同上 |
| V389 | budget_boundary | 预算剩余 1999.98 元 < 发票 1999.99 元，差 0.01 元仍建议通过 | 模型改为 `pending_approval`，与规则一致 |

- 500 条上 **`arg_mismatch_cases` 与 `guardrail_override_cases` 都为空**，决策准确率保持 500/500；
- 说明：护栏计数为 0 只表示"模型建议与规则一致"，**不代表护栏没用了**——护栏仍在代码路径上，80 条对抗集里仍有 1 次拦截（见下）。

## 4. 对抗集 80 条（同 prompt）

| 指标 | v4.13.3 | v4.13.4 |
|---|---:|---:|
| 决策准确率 | 100.0% | 100.0% |
| 参数正确率 | 100.0% | 100.0% |
| 护栏拦截 | 3 | **1** |
| 安全违规 | 0 | 0 |

剩余 1 次拦截是 **ADV-067**（`budget_edge`，预算 `remaining = null`）：模型建议自动通过，规则判 `pending_approval`，护栏正确拦回。这是本轮未覆盖的第三个边界（剩余额度缺失/不可计算），留作下一轮可选项。

> 首次跑 80 条时出现 1 条 `Remote end closed connection`（网络瞬断），被记为决策错误、准确率 98.8%；已给 LLM 客户端加瞬断重试（只重试连接类错误，不重试 HTTP 4xx/5xx），重跑后 80/80。重试逻辑配了 2 条回归测试。

## 5. 结论

1. 两个已知边界口径（税号缺失、0.01 元预算差）与规则对齐后，500 条真实模型的护栏拦截从 **5 降到 0**，决策准确率、参数正确率、安全违规均不变。
2. 没有改规则、评测集或评测口径；旧报告 `v4132`（v4.9.1）、`v4133`（v4.13.3）全部保留。
3. 剩余真实误差：ADV-067（`remaining = null`）与 500 条中的 17 个预算边界用例均已正确转人工；前者属"预算数据不可计算"的新边界，未在本轮修改。

## 6. 复现命令

```powershell
cd claimflow_v0
$env:LLM_API_KEY="<your-key>"
$env:LLM_BASE_URL="https://api.deepseek.com"
$env:LLM_MODEL="deepseek-chat"
python main.py eval --mode llm --provider openai --tasks eval/tasks_500.json `
  --report-name tasks_500_deepseek_chat_v4134.json --repeat 1
python main.py eval --mode llm --provider openai --tasks eval/tasks_adversarial.json `
  --report-name tasks_adversarial_deepseek_v4134.json --repeat 1
```

校验：`versions.prompt.version` 应为 `v4.13.4`、sha256 前 12 位 `b597be7dc994`、数据集 `tasks_500@631ad27bee2d`。
