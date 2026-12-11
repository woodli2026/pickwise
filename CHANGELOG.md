# Changelog

本文件记录 `procurement-price-compare` 的版本变更。版本号遵循语义化版本（SemVer）。

## v2.2.1（2026-12-11）

### 修正

- 用法与输出口径对齐 v2.2.0：`description` 与品类边界补唯品会；报告模板「产品参数/价格明细」补型号/SKU 与历史锚点/价格水位说明；README 测试断言数更正为 20，并补可选字段说明。

## v2.2.0（2026-12-11）

### 新增

- 平台池扩展唯品会：`DEFAULT_PLATFORM_WEIGHTS` 与 `platform_key` 支持唯品会（默认权重 0，可用 `platformWeights["唯品会"]` 覆盖）；不做苏宁、不做全动态平台池。
- 历史价锚点（`historicalPrice`）：可选 per-offer 字段，语义为历史最低整单到手价；脚本换算为历史单位价后作为价格分锚点（取可比组最低单位价与历史单位价的更低者），并输出价格水位标签（历史低位 / 接近历史低位 / 高于历史低位 / 明显高于历史低位）；当当前最低到手价仍高于历史低位时，结论追加「整体价格偏高」提示。
- 同款 SKU 精确匹配（`sku`/`model`）：可选字段，有值时按归一化 SKU/model 精确比对，不一致标 `POSSIBLE_MISMATCH`；无值才回退标题 Jaccard 启发式。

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
