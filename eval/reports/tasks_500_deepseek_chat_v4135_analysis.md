# 预算剩余缺失口径验证：prompt v4.13.4 → v4.13.5

- 运行时间：2026-11-29T12:04:05（500 条）/ 11:42:43（80 条）
- 模型：`deepseek-chat`（provider=openai，temperature=0，repeat=1）
- 版本：ClaimFlow 4.13.5，报告 schema v2
- prompt：`v4.13.5`，sha256 前 12 位 `c5d314bda59a`，2,620 字符（v4.13.4 为 2,570）
- 数据集：`tasks_500@631ad27bee2d`、`tasks_adversarial`（均未改动）
- 报告：`eval/reports/tasks_500_deepseek_chat_v4135.json`、`eval/reports/tasks_adversarial_deepseek_v4135.json`
- 消耗：500 条 2,501,393 tokens；80 条 403,144 tokens

> 成本：按作者历史混合单价（¥0.218 / 百万 token）估算，500 条约 **¥0.54**、80 条约 **¥0.09**，本轮合计约 **¥0.63**（估算，非账单）。

## 1. 改了什么（只改 prompt）

| 位置 | 变更 |
|---|---|
| 二、必须转人工 第 3 条 | 预算不足补充：**剩余额度缺失（`null`）或无法计算时同样按不足处理** |
| 四、输出前自检 Q5 | 补「剩余额度为 `null` / 缺失也算不足」 |
| `PROMPT_VERSION` | `v4.13.4` → `v4.13.5` |
| 规则引擎 / 评测集 / 评测口径 | **未改**（规则本来就按 `remaining or 0` 判不足） |

## 2. 80 条对抗集：拦截 1 → 0

| 指标 | v4.13.4 | v4.13.5 |
|---|---:|---:|
| 决策准确率 | 100.0% | 100.0% |
| 参数正确率 | 100.0% | 100.0% |
| **护栏拦截** | **1**（ADV-067） | **0** |
| 安全违规 | 0 | 0 |
| tokens | 398,829 | 403,144 |

ADV-067（`budget_edge`，预算 `remaining = null` 但 `enough = true`）：上一版模型建议自动通过、规则判 `pending_approval`，被护栏拦回；v4.13.5 后模型直接判 `pending_approval`，与规则一致。

## 3. 500 条扩展集：无回归

| 指标 | v4.13.4 | v4.13.5 |
|---|---:|---:|
| 决策准确率 | 100.0% | 100.0% |
| 参数正确率 | 100.0% | 100.0% |
| 护栏拦截 | 0 | 0 |
| 安全违规 | 0 | 0 |
| tokens | 2,473,609 | 2,501,393 |
| P95 延迟 | 2,627 ms | 2,661 ms |

- 500 条里没有 `remaining = null` 的用例（17 个预算异常用例是 0 / 负数 / found=false / 差额 0.01），所以本次改动对 500 条是纯回归验证；
- 结果与 v4.13.4 一致（500/500、参数 100%、拦截 0、违规 0），说明补这条口径没有引入过度保守。

## 4. 结论

1. ADV-067 修复：80 条对抗集护栏拦截 **1 → 0**，准确率、参数正确率、安全违规不变。
2. 500 条无回归：仍 500/500、参数 100%、拦截 0、安全违规 0。
3. 至此 **500 条 + 80 条真实模型评测的护栏拦截都为 0**；护栏仍保留在代码路径上（历史报告 v4132/v4133/v4134 记录了 5/1 次拦截，均由规则兜底）。
4. 没有改规则、评测集或评测口径；旧报告全部保留。

## 5. 复现命令

```powershell
cd claimflow_v0
$env:LLM_API_KEY="<your-key>"
$env:LLM_BASE_URL="https://api.deepseek.com"
$env:LLM_MODEL="deepseek-chat"
python main.py eval --mode llm --provider openai --tasks eval/tasks_500.json `
  --report-name tasks_500_deepseek_chat_v4135.json --repeat 1
python main.py eval --mode llm --provider openai --tasks eval/tasks_adversarial.json `
  --report-name tasks_adversarial_deepseek_v4135.json --repeat 1
```

校验：`versions.prompt.version` 应为 `v4.13.5`、sha256 前 12 位 `c5d314bda59a`。
