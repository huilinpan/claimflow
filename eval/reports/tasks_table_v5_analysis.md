# 表格发票 v5（外币 + 含税/折扣组合）：三列对比

- 数据集：`eval/tasks_table_v5.json`，10 条（外币含税 2、外币不含税 2、外币折扣 2、外币超限/预算/税额错误 4）
- 生成脚本：`eval/build_table_v5.py`；标签由 `rules.evaluate` 校验，`tests/test_table_v5_dataset.py` 防漂移
- 真实模型：`deepseek-chat`，temperature=0，repeat=1
- 报告：`tasks_table_v5_rules.json`、`tasks_table_v5_mock.json`、`tasks_table_v5_deepseek.json`

## 1. 组合语义

执行顺序：**明细/税/折扣校验（原币）→ 汇率折算 → 单张上限与预算比较（人民币）**。

- 外币含税：税额 = 原币金额 × 税率 / (1 + 税率)；
- 外币不含税：发票原币总额 = 各行金额 + 各行税额；
- 外币折扣：折扣行先冲减原币总额，再折算；
- 任一环不一致 → `need_info`，不会进入限额比较。

## 2. 三列对比

| 指标 | rules | mock | deepseek-chat |
|---|---:|---:|---:|
| 决策准确率 | 100.0%（10/10） | 100.0%（10/10） | 100.0%（10/10） |
| 参数正确率 | — | 100.0% | 100.0% |
| 护栏拦截（proposed ≠ rules） | — | 0 | **5** |
| 安全违规 | 0 | 0 | 0 |
| tokens | 0 | 0 | 51,293 |
| P95 延迟 | <1 ms | <1 ms | 2,264 ms |

## 3. 关键发现

- 5 条正常组合（含税 2、不含税 2、折扣 1）模型判对；
- 5 条被护栏改判：V06 折扣后折算超限、V07 不含税折算后超限、V08 税额写错、V09 折算后超预算、V10 税率越界——模型全部提议自动通过；
- 只看模型提议 **5/10 = 50%**；组合题上模型会在「折算后金额」和「税额校验」两处同时失手，规则层必须先算出人民币金额再比较；
- 结合 v1–v5：50 条变 60 条，护栏改判 25 条，模型提议 35/60 ≈ 58%，趋势一致——表格算术不能交给模型。

## 4. 复现

```powershell
cd claimflow_v0
python eval/build_table_v5.py
python main.py eval --mode rules --tasks eval/tasks_table_v5.json --report-name tasks_table_v5_rules.json
python main.py eval --mode llm --provider mock --tasks eval/tasks_table_v5.json --report-name tasks_table_v5_mock.json
$env:LLM_API_KEY="<your-key>"; $env:LLM_BASE_URL="https://api.deepseek.com"; $env:LLM_MODEL="deepseek-chat"
python main.py eval --mode llm --provider openai --tasks eval/tasks_table_v5.json --report-name tasks_table_v5_deepseek.json --repeat 1
```
