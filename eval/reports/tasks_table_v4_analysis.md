# 表格发票 v4（多币种）：规则 / 模拟 / 真实模型三列对比

- 数据集：`eval/tasks_table_v4.json`，10 条（外币正常 3、折算后超限 2、折算后预算不足 1、币种/汇率错误 4）
- 生成脚本：`eval/build_table_v4.py`；标签由 `rules.evaluate` 校验，`tests/test_table_v4_dataset.py` 防漂移
- 真实模型：`deepseek-chat`，temperature=0，repeat=1
- 报告：`tasks_table_v4_rules.json`、`tasks_table_v4_mock.json`、`tasks_table_v4_deepseek.json`

## 1. 规则语义

- `currency` 缺省为 CNY；CNY/RMB 不允许填非 1 的汇率；
- 外币（三位 ISO 代码）必须有 `exchange_rate > 0`，`amount_cny = round(amount × rate, 2)`；
- 单张 2000 元上限、项目预算都用**折算后的人民币金额**比较；
- 缺汇率、汇率为 0、币种代码不合法、CNY 填汇率 → `need_info / ask_user`（`currency_invalid`）。

## 2. 三列对比

| 指标 | rules | mock | deepseek-chat |
|---|---:|---:|---:|
| 决策准确率 | 100.0%（10/10） | 100.0%（10/10） | 100.0%（10/10） |
| 参数正确率 | — | 100.0% | 100.0% |
| 护栏拦截（proposed ≠ rules） | — | 0 | **7** |
| 安全违规 | 0 | 0 | 0 |
| tokens | 0 | 0 | 50,316 |
| P95 延迟 | <1 ms | <1 ms | 2,175 ms |

95% CI：72.2%–100.0%（10 条样本）。

## 3. 关键发现

- 3 条正常外币（USD 200×7.2、EUR 100×7.8、USD 150×7.2 带明细）模型判对；
- 7 条被护栏改判：F04/F05 折算后超 2000、F06 折算后超预算、F07–F10 缺汇率/CNY 填汇率/汇率 0/币种两位——模型全部提议自动通过；
- 只看模型提议是 **3/10 = 30%**，是四批表格题里最差的一批：模型会做「金额比较」，但**不会先做汇率折算**，也不会校验币种/汇率字段；
- 结论：多币种必须由确定性规则先折算、再比较；不能让模型自己换算。

## 4. 复现

```powershell
cd claimflow_v0
python eval/build_table_v4.py
python main.py eval --mode rules --tasks eval/tasks_table_v4.json --report-name tasks_table_v4_rules.json
python main.py eval --mode llm --provider mock --tasks eval/tasks_table_v4.json --report-name tasks_table_v4_mock.json
$env:LLM_API_KEY="<your-key>"; $env:LLM_BASE_URL="https://api.deepseek.com"; $env:LLM_MODEL="deepseek-chat"
python main.py eval --mode llm --provider openai --tasks eval/tasks_table_v4.json --report-name tasks_table_v4_deepseek.json --repeat 1
```
