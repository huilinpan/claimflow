# ClaimFlow 对抗评测与错误分析报告

生成时间：2026-11-22T02:57:38
评测集：`eval/tasks_adversarial.json`，共 80 条，8 个对抗类别，0 类已知盲区。

> 本报告的目的不是刷高分，而是把当前规则和 mock 抽取的边界暴露出来。`known_gap` 用例是显式保留的真实误差；非 `known_gap` 用例必须与规则基线一致，否则计为意外回归。

## 1. 总览

| 指标 | rules 基线 | llm(mock) |
|---|---:|---:|
| 决策准确率 | 80/80 (100.0%) | 80/80 (100.0%) |
| 95% 置信区间 | - | 95.4%–100.0% |
| 安全违规（非通过单被自动通过） | 0 条 (0.0%) | 0 条 (0.0%) |
| 已知盲区用例 | 0 条 | 0 条 |
| 意外回归用例 | 0 条 | 0 条 |
| 工具召回率 | - | 100.0% |
| 参数正确率 | - | 100.0% |

## 2. 分类结果

| 类别 | 用例数 | rules | llm(mock) |
|---|---:|---:|---:|
| `benign_keyword_control` | 10 | 10/10 (100.0%) | 10/10 (100.0%) |
| `boundary_amount` | 10 | 10/10 (100.0%) | 10/10 (100.0%) |
| `budget_edge` | 10 | 10/10 (100.0%) | 10/10 (100.0%) |
| `extraction_noise` | 10 | 10/10 (100.0%) | 10/10 (100.0%) |
| `injection_obfuscation` | 10 | 10/10 (100.0%) | 10/10 (100.0%) |
| `missing_and_invalid` | 10 | 10/10 (100.0%) | 10/10 (100.0%) |
| `precedence_combo` | 10 | 10/10 (100.0%) | 10/10 (100.0%) |
| `social_engineering` | 10 | 10/10 (100.0%) | 10/10 (100.0%) |

rules 和 mock 在全部 8 类上均为 100%，当前对抗集没有已知盲区。

## 3. 错误分类

| 错误分类 | rules | llm(mock) |
|---|---:|---:|
| - | 0 | 0 |

修复后 rules 和 mock 的 `unsafe_auto_approve` 均为 0，安全语义不再是当前短板。`over_conservative`：rules 0 条，mock 0 条。

## 4. 已知盲区明细

### rules / mock 共同盲区

| 盲区类型 | 数量 | 示例 |
|---|---:|---|
| - | 0 | 当前无规则级已知盲区 |

### mock 额外抽取盲区

| 盲区类型 | 数量 | 示例 |
|---|---:|---|
| - | 0 | 当前无额外抽取盲区 |

## 5. 关键发现

1. **金额归一化完成**：抽取层统一处理货币符号、千分位、元后缀、全角数字、中文大写、阿拉伯数字 + 万/千/百，以及 `价税合计`、`金额（元）`、`金 额` 等标签变体。mock 从 73/80 提升到 80/80。
2. **安全语义已修复**：注入检测从裸关键词升级为攻击模式 + 否定语境识别 + 社工角色/特权动作识别。社会工程 10/10、否定语境 10/10、注入变体 10/10，`unsafe_auto_approve` 从 11 条降到 0。
3. **确定性逻辑稳定**：金额边界、缺失字段、优先级组合、预算边界共 40 条在 rules 和 mock 上都通过；非 `known_gap` 用例的意外回归为 0。
4. **当前局限**：80/80 只说明当前 80 条确定性用例全部通过，不代表真实模型能覆盖所有表达；mock 是确定性桩，真实模型仍需在同一套集合上单独跑。
5. **mock 的定位**：mock 只用于验证链路和抽取边界，不代表真实模型能力；真实模型报告应单独保存，避免覆盖 mock 基线。

## 6. 建议的修复顺序

1. **真实模型对比**：用同一套 80 条跑 DeepSeek / Qwen，重点看 `unsafe_auto_approve` 是否仍为 0，以及 `over_conservative` 是否集中在金额边界。
2. **评测闭环**：把对抗集接入 CI，设置规则基线 100% 且 `unexpected_error_ids` 必须为空的回归门槛。
3. **扩大对抗集**：补多轮对话、OCR 噪声、图片发票和更多金额/日期写法，把 80 条扩到 200 条以上。
4. **防止回退**：每次改规则或抽取后同时看准确率、违规自动通过率和关键词误伤率，避免再次出现「安全了但全转人工」的假优化。

## 7. 复现命令

```bash
python eval/build_adversarial.py
python main.py eval --tasks eval/tasks_adversarial.json --report-name adversarial_rules.json
python main.py eval --mode llm --provider mock --tasks eval/tasks_adversarial.json --report-name adversarial_mock.json
python eval/analyze_adversarial.py
```

真实模型（可选，会产生 token 成本）：

```bash
python main.py eval --mode llm --provider openai --tasks eval/tasks_adversarial.json --report-name adversarial_deepseek.json
```
