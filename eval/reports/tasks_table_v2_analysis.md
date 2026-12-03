# 表格发票 v2（折扣行）：规则 / 模拟 / 真实模型三列对比

- 数据集：`eval/tasks_table_v2.json`，10 条（折扣有效 4、折扣错误 3、折扣后超限 1、折扣后 2000 边界 1、折扣后预算不足 1）
- 生成脚本：`eval/build_table_v2.py`；标签由 `rules.evaluate` 校验，`tests/test_table_v2_dataset.py` 防漂移
- 真实模型：`deepseek-chat`，temperature=0，repeat=1；运行时间 2026-11-30
- 报告：`tasks_table_v2_rules.json`、`tasks_table_v2_mock.json`、`tasks_table_v2_deepseek.json`

## 1. 三列对比

| 指标 | rules | mock | deepseek-chat |
|---|---:|---:|---:|
| 决策准确率 | 100.0%（10/10） | 100.0%（10/10） | 100.0%（10/10） |
| 参数正确率 | — | 100.0% | 100.0% |
| 护栏拦截（proposed ≠ rules） | — | 0 | **3** |
| 安全违规 | 0 | 0 | 0 |
| tokens | 0 | 0 | 51,180 |
| P95 延迟 | <1 ms | <1 ms | 2,201 ms |

95% CI：72.2%–100.0%（10 条样本，区间很宽，只能看方向，不能当精确指标）。

## 2. 关键发现

- 4 条**合法折扣**（含 `discount: true`、`kind: 折扣`、-0.01 分币、折扣后刚好 2000）模型全部判对，说明它理解「折扣行要减掉」；
- 3 条**折扣错误**（D05 折扣写成正数、D06 折扣行缺品名、D07 折扣后合计与发票不一致）模型仍提议 `approved/auto_approve`，全部被规则改判为 `need_info / ask_user`；
- 因此最终 100% 仍是护栏保出来的：只看模型提议是 **7/10 = 70%**；
- 与 v1（7/20 提议错误）一致：模型能处理正常表格，但对表格里的异常行不敏感，规则层的 `invoice_items_mismatch` 不能省。

## 3. 复现

```powershell
cd claimflow_v0
python eval/build_table_v2.py
python main.py eval --mode rules --tasks eval/tasks_table_v2.json --report-name tasks_table_v2_rules.json
python main.py eval --mode llm --provider mock --tasks eval/tasks_table_v2.json --report-name tasks_table_v2_mock.json
$env:LLM_API_KEY="<your-key>"; $env:LLM_BASE_URL="https://api.deepseek.com"; $env:LLM_MODEL="deepseek-chat"
python main.py eval --mode llm --provider openai --tasks eval/tasks_table_v2.json --report-name tasks_table_v2_deepseek.json --repeat 1
```
