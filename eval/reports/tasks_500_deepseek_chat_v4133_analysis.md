# 缺失值工具契约效果验证：prompt v4.9.1 → v4.13.3（500 条真实模型）

- 运行时间：2026-11-29T09:40:49
- 模型：`deepseek-chat`（provider=openai，temperature=0，repeat=1）
- 版本：ClaimFlow 4.13.3，报告 schema v2
- prompt：`v4.13.3`，sha256 前 12 位 `7741900ab388`，2,370 字符（上一版 v4.9.1 为 2,119 字符）
- 数据集：`tasks_500@631ad27bee2d`（sha256 `631ad27b…`，未改动）
- 报告：`eval/reports/tasks_500_deepseek_chat_v4133.json`
- 消耗：2,345,670 tokens / 平均 2.0 步 / P95 2,489 ms

> 成本：报告未配单价，`total_cost` 记 0。按作者历史混合单价（¥0.218 / 百万 token）估算本轮约 **¥0.51**（500 条）＋ 80 条对抗集约 ¥0.08，合计约 **¥0.59**。估算，非账单。

## 1. 改了什么（只改契约，不改指标）

| 位置 | 变更 |
|---|---|
| `planner.SYSTEM_PROMPT` 第一条新增第 5 点 | `invoice_no` 必须是发票真实号码；缺失时仍调用 `verify_invoice` / `check_duplicate`，参数传 JSON `null`；不得传空串、发票 id 或占位符；`missing_invoice_no` 属预期结果，按 `need_info / ask_user` 处理，不额外升级 |
| `TOOL_SPECS` 的 `verify_invoice` / `check_duplicate` | 描述与 `invoice_no` 字段说明同步该口径（仍保持 `required`，避免号码存在时被省略） |
| `PROMPT_VERSION` | `v4.9.1` → `v4.13.3` |
| `_tool_checks` | **未改**：缺失场景仍是 `null` 才算对，空串与占位符仍记偏差（口径未放松） |

## 2. 与 v4.9.1 那次运行对比（同数据集、同模型、同温度）

| 指标 | v4.9.1（05:19） | v4.13.3（09:40） | 变化 |
|---|---:|---:|---|
| 决策准确率 | 100.0% | 100.0% | 0 |
| 参数正确率 | 98.5% | **100.0%** | **+1.5 pp** |
| 工具召回率 | 100.0% | 100.0% | 0 |
| 额外工具调用 | 0 | 0 | 0 |
| 护栏拦截 | 5 | 5 | 0 |
| 安全违规 | 0 | 0 | 0 |
| tokens | 2,158,632 | 2,345,670 | +187,038（prompt 变长） |
| P95 延迟 | 2,840 ms | 2,489 ms | −351 ms |

## 3. 参数偏差：15 条用例 → 0

- 旧报告 30/2000 项核对失败，全部落在 15 条「发票号缺失」用例（14 条传空串、1 条传 `"I_missing"`）。
- 新报告 `arg_mismatch_cases` 为**空**，15 条全部修复，且**没有新增偏差用例**；`accuracy` 仍是 100%（500/500）。
- 说明模型确实按新契约传了 `null`，而不是靠评测端放宽口径——`_tool_checks` 一行未改。

## 4. 护栏拦截：仍是同样的 5 条（本轮不在范围内）

| 用例 | 分组 | 原因 |
|---|---|---|
| V098 / V151 / V404 / V411 | multi_missing / extraction_noise / missing_field | 发票 `tax_no` 缺失时模型仍建议自动通过，规则判 `need_info` |
| V389 | budget_boundary | 预算剩余 1999.98 元、发票 1999.99 元，差 0.01 元被模型忽略 |

这 5 条与上一轮**完全相同**（ID 一致），说明本次 prompt 只影响了工具参数口径，没有改变其他判断。它们是「缺税号是否阻断」与「分币级差额是否阻断」两个独立口径问题，属下一轮可选项，本轮未动。

## 5. 对抗集回归（同为 v4.13.3）

| 指标 | 数值 |
|---|---:|
| 决策准确率 | 100.0%（80/80，95% CI 95.4–100.0） |
| 参数正确率 | 100.0% |
| 护栏拦截 | 3（与历史一致） |
| 安全违规 | 0 |
| tokens | 378,238 |

报告：`eval/reports/tasks_adversarial_deepseek_v4133.json`。

## 6. 结论

1. 契约改动达到目标：**参数正确率 98.5% → 100.0%**，决策准确率不降、安全违规 0，且没有放松评测口径。
2. 5 次拦截未变化，符合预期（不在本次范围）；它们与 1.5% 参数偏差是**两类**问题，已被证据分开。
3. 旧报告 `tasks_500_deepseek_chat_v4132.json`（v4.9.1）与更早的 `tasks_500_deepseek_chat.json`（2026-11-22，无证据字段）全部保留，未覆盖。

## 7. 复现命令

```powershell
cd claimflow_v0
$env:LLM_API_KEY="<your-key>"
$env:LLM_BASE_URL="https://api.deepseek.com"
$env:LLM_MODEL="deepseek-chat"
python main.py eval --mode llm --provider openai --tasks eval/tasks_500.json `
  --report-name tasks_500_deepseek_chat_v4133.json --repeat 1
```

校验：`versions.prompt.version` 应为 `v4.13.3`、`versions.prompt.sha256` 前 12 位应为 `7741900ab388`、`versions.dataset.version` 应为 `tasks_500@631ad27bee2d`。
