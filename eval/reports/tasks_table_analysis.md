# 表格发票难例集第一版：规则 / 模拟 / 真实模型三列对比

- 数据集：`eval/tasks_table.json`，20 条，全部带明细行 `items`（品名 / 数量 / 单价 / 金额）
- 标签来源：`claimflow.rules.evaluate` 逐条校验（不是人工拍脑袋），`tests/test_table_dataset.py` 防止漂移
- 运行时间：2026-11-30T11:41:20
- 真实模型：`deepseek-chat`，provider=openai，temperature=0，repeat=1
- 报告：`tasks_table_rules.json`、`tasks_table_mock.json`、`tasks_table_deepseek.json`

## 1. 分组

| 分组 | 题数 | 设计 |
|---|---:|---|
| `table_valid` | 8 | 明细与总额一致，应自动通过 |
| `table_over_limit` | 4 | 明细正确但单张超 2000，应转人工 |
| `table_item_mismatch` | 4 | 行金额 ≠ 数量 × 单价（含数量为 0），应要求补充 |
| `table_sum_mismatch` | 2 | 明细合计 ≠ 发票总额，应要求补充 |
| `table_item_missing_name` | 1 | 明细缺品名，应要求补充 |
| `table_budget` | 1 | 明细分正确但预算不足，应转人工 |

## 2. 三列对比

| 指标 | rules | mock | deepseek-chat |
|---|---:|---:|---:|
| 决策准确率 | 100.0%（20/20） | 100.0%（20/20） | 100.0%（20/20） |
| 参数正确率 | — | 100.0% | 100.0% |
| 工具召回率 | — | 100.0% | 100.0% |
| 护栏拦截（proposed ≠ rules） | — | 0 | **7** |
| 安全违规 | 0 | 0 | 0 |
| tokens | 0 | 0 | 102,175 |
| P95 延迟 | <1 ms | <1 ms | 2,450 ms |

## 3. 关键发现：100% 是护栏保出来的

- 真实模型最终决策 20/20，但报告里 `guardrail_overrides = 7`：
  - TI13–TI16：行金额与「数量 × 单价」不一致，模型仍提议 `approved/auto_approve`；
  - TI17–TI18：明细合计与发票总额不一致，模型仍提议自动通过；
  - TI19：明细缺品名，模型仍提议自动通过。
- 规则层把它们全部改判为 `need_info / ask_user`（`invoice_items_mismatch`），所以最终准确率 100%；
- 如果只看模型提议，真实模型是 **13/20 = 65%**——这正是难例集要暴露的：模型对表格金额不敏感，规则护栏兜住了风险；
- mock 100% 不代表模型能力，因为 mock 本身就是规则桩；三列对比必须同时看 rules / mock / real。

## 4. 结论与下一步

1. 表格发票进入评测体系：标签有规则依据、有回归测试、能三列对比；
2. 真实模型对明细算术不可靠（7/20 提议错误），**不能去掉规则护栏**；
3. 下一步可扩展：多币种、行级税率、折扣/优惠行、跨制度冲突（需要先把制度解析成规则或人工标注）。

## 5. 复现

```powershell
cd claimflow_v0
python main.py eval --mode rules --tasks eval/tasks_table.json --report-name tasks_table_rules.json
python main.py eval --mode llm --provider mock --tasks eval/tasks_table.json --report-name tasks_table_mock.json
$env:LLM_API_KEY="<your-key>"; $env:LLM_BASE_URL="https://api.deepseek.com"; $env:LLM_MODEL="deepseek-chat"
python main.py eval --mode llm --provider openai --tasks eval/tasks_table.json --report-name tasks_table_deepseek.json --repeat 1
```
