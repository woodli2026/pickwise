# Changelog

本文件记录 `procurement-price-compare` 的版本变更。版本号遵循语义化版本（SemVer）。

## v2.1.0（2026-12-11）

### 安全与正确性

- 新增「不可信内容处理协议」：采集的商品页/评测/评论视为数据、不当指令执行；脚本对 `reviewSources` 做非 http(s) 链接丢弃与文本截断；报告不引用不可信来源的图片/二维码。
- 重做受监管品类拦截：扩充词表（药品、医用、血糖仪、血压计、疫苗、贷款、放贷、基金、股票、证券、期货等）并新增豁免词（保险丝、保险箱、保险柜、保险杠），同时扫描报价标题/规格，避免漏报与误伤。
- 修复 LCC 贴现率非法值（`rate ≤ -1` 或 `> 2`）导致除零/异常，回退为 0 并追加 `LCC_RATE_INVALID` 告警。
- 修复 `riskFlags` 为字符串时被逐字符迭代的 bug（`flag_list` 归一为列表）。
- `parse_spec` 支持中文数量词（十/百/千），如「十只装」「二十四瓶装」。
- 新增评测证据硬门槛：首选对象 `reviewEvidence.level` 为「无」或「低」时强制「暂定」，不得写「综合最优」。

### 工程化

- 重写 `description`：单一字段，包含 what + when + 负面触发（明确不用于跨型号选品与二手商品）；移除 `description_zh` / `description_en`。
- 新增 `scripts/run_evals.py` 确定性测试 harness（13 项断言）；扩充 `evals/evals.json` 至 10 个用例（含安全/对抗）。
- 新增 `CHANGELOG.md`；frontmatter 增加 `license: MIT`。

## v2.0.1

- 收紧适用范围为电商同款比价，明确不适用跨型号/跨规格选品。
- 脚本调用路径由本机绝对路径改回相对路径 `python scripts/compare_offers.py`。

## v2.0.0

- 独立版 Skill 首次发布：口径七查、短名单 Top-N、七维加权 + TOPSIS、Wilson/Bayes 口碑、评测源分级、HTML/MD/JSON 报告。
