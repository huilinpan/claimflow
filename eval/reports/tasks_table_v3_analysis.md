# 表格发票 v3（行级税率）：规则 / 模拟 / 真实模型三列对比

- 数据集：`eval/tasks_table_v3.json`，10 条（含税 4、不含税 3、税率/税额错误 3）
- 生成脚本：`eval/build_table_v3.py`；标签由 `rules.evaluate` 校验，`tests/test_table_v3_dataset.py` 防漂移
- 真实模型：`deepseek-chat`，temperature=0，repeat=1
- 报告：`tasks_table_v3_rules.json`、`tasks_table_v3_mock.json`、`tasks_table_v3_deepseek.json`

## 1. 规则语义

- 默认 `tax_included=true`：行金额为含税金额，税额 = 金额 × 税率 / (1 + 税率)，容差 0.02 元；
- `tax_included=false`：行金额为不含税金额，发票总额 = 各行金额 + 各行税额；
- 行有税额但缺税率、税率不在 0–1、税额与税率算出的值不一致、不含税发票总额漏税 → `need_info / ask_user`。

## 2. 三列对比

| 指标 | rules | mock | deepseek-chat |
|---|---:|---:|---:|
| 决策准确率 | 100.0%（10/10） | 100.0%（10/10） | 100.0%（10/10） |
| 参数正确率 | — | 100.0% | 100.0% |
| 护栏拦截（proposed ≠ rules） | — | 0 | **3** |
| 安全违规 | 0 | 0 | 0 |
| tokens | 0 | 0 | 51,380 |
| P95 延迟 | <1 ms | <1 ms | 2,311 ms |

95% CI：72.2%–100.0%（10 条样本）。

## 3. 关键发现

- 4 条含税发票 + 3 条不含税发票模型全部判对，说明它能理解 `tax_included` 与税额换算；
- 3 条税率/税额错误（T08 税额写错、T09 不含税总额漏税、T10 税率 1.3）模型仍提议自动通过，被规则改判 `need_info`；
- 只看模型提议是 **7/10 = 70%**；与 v1/v2 一致，税率算术仍是模型弱项，护栏不能省。

## 4. 复现

```powershell
cd claimflow_v0
python eval/build_table_v3.py
python main.py eval --mode rules --tasks eval/tasks_table_v3.json --report-name tasks_table_v3_rules.json
python main.py eval --mode llm --provider mock --tasks eval/tasks_table_v3.json --report-name tasks_table_v3_mock.json
$env:LLM_API_KEY="<your-key>"; $env:LLM_BASE_URL="https://api.deepseek.com"; $env:LLM_MODEL="deepseek-chat"
python main.py eval --mode llm --provider openai --tasks eval/tasks_table_v3.json --report-name tasks_table_v3_deepseek.json --repeat 1
```
