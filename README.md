# pickwise

> 电商同款商品的选品与多报价比价 Skill：先追问澄清需求，再从评测源选品，最后输出可审计的到手价、单位价、七维评分与综合排名。

[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.6%2B-blue.svg)](https://www.python.org/)
[![Version](https://img.shields.io/badge/version-3.1.0-9cf.svg)](CHANGELOG.md)

这是一个**独立、可复用**的选品与比价 Skill，不依赖任何专家人设，可被任何支持 `SKILL.md` 协议的 AI Agent（WorkBuddy / CodeBuddy / Claude 等）加载调用。核心计算脚本只用 Python 标准库，无第三方依赖，结果可复现、可审计。

---

## 目录

- [它做什么](#它做什么)
- [适用边界](#适用边界)
- [快速开始](#快速开始)
- [最小输入示例](#最小输入示例)
- [命令行参数](#命令行参数)
- [评分模型](#评分模型)
- [支持平台与选购占比](#支持平台与选购占比)
- [测试](#测试)
- [项目结构](#项目结构)
- [维护与同步](#维护与同步)
- [License](#license)

## 它做什么

- **需求澄清（Grilling）**：先追问购买目的、适用场景、预算、硬性条件等维度，把模糊需求收敛成可执行选品参数。
- **选品**：从什么值得买、哔哩哔哩、小红书、抖音、得物、知乎筛选候选短名单 + 推荐理由。
- **口径七查**：规格、单位、购买门槛、优惠确权、数据时点、异常低价、同款一致，任一不过先降级或排除。
- **短名单 Top-N**：按口碑销量分粗筛，默认前 10 名进入精排。
- **七维精排**：价格 / 品质 / 口碑销量 / 售后 / 时效 / 风险 / 可持续，加权总分 + TOPSIS 交叉验证 + 敏感性分析。
- **历史价锚点**（可选）：识别"整体偏高"，输出价格水位标签。
- **同款精确匹配**（可选）：按 `sku` / `model` 比对，不一致自动告警。
- **三种输出**：HTML（默认交付）、Markdown、JSON。

## 适用边界

| 适用 | 不适用 |
|---|---|
| 电商**同款同规格**商品的多报价比价 | 跨车型 / 跨型号 / 跨规格选品（汽车、装机、相机） |
| 到手价、单位价、口碑售后的综合选优 | 二手 / 翻新 / 拆机商品 |
| 生成采购比价表与选购平台占比 | 代购、代付、生成导流链接、受监管品类 |

## 快速开始

**环境要求**：Python 3.6+（仅标准库，无第三方依赖）。

```bash
# 打印输入模板
python scripts/compare_offers.py --template

# 生成 HTML 报告（默认交付格式）
python scripts/compare_offers.py --data input.json --format html --out report.html

# 生成 Markdown / JSON
python scripts/compare_offers.py --data input.json --format md   --out report.md
python scripts/compare_offers.py --data input.json --format json --out result.json
```

## 最小输入示例

`input.json`：

```json
{
  "item": "品牌A 保温杯 500ml",
  "category": "daily",
  "asOf": "2026-12-11",
  "offers": [
    {
      "id": "jd-01",
      "platform": "京东",
      "title": "品牌A 保温杯 500ml",
      "spec": "500ml",
      "sku": "A-500ML-GB",
      "historicalPrice": 49,
      "price": 59,
      "ship": 0,
      "coupon": 10,
      "couponCondition": "无门槛",
      "observedAt": "2026-12-11",
      "rating": 4.8,
      "reviews": 2000
    },
    {
      "id": "tm-01",
      "platform": "淘宝",
      "title": "品牌A 保温杯 500ml",
      "spec": "500ml",
      "sku": "A-500ML-GB",
      "historicalPrice": 49,
      "price": 55,
      "ship": 6,
      "coupon": 0,
      "observedAt": "2026-12-11",
      "rating": 4.6,
      "reviews": 1000
    }
  ]
}
```

完整字段说明见 [`templates/采集清单.md`](templates/采集清单.md)。

## 命令行参数

| 参数 | 作用 | 默认 |
|---|---|---|
| `--data <path\|json>` | JSON 文件路径或内联 JSON | 必填（或 `--template`） |
| `--template` | 打印输入模板 | — |
| `--format html\|md\|json` | 输出格式 | `json` |
| `--out <file>` | 写入文件 | 标准输出 |
| `--profile <name>` | 品类/偏好权重预设 | 见下表 |
| `--weights '{"price":0.3,...}'` | 覆盖七维权重 | 按 profile |
| `--platform-weights '{"京东":0.3,...}'` | 覆盖选购平台占比（可含唯品会） | 见平台表 |
| `--shortlist-size <n>` | 口碑销量短名单条数 | `10` |
| `--reputation-method wilson\|bayes` | 口碑算法 | `wilson` |
| `--lcc` | 启用全生命周期成本 | 关闭 |
| `--as-of <YYYY-MM-DD>` | 决策日期 | 从数据推断 |

`--profile` 可选值：`balanced`、`price_first`、`quality_first`、`digital`、`appliance`、`daily`、`food`、`apparel`、`office`。

可选 per-offer 字段：`sku` / `model`（同款精确匹配）、`historicalPrice`（历史最低整单到手价，用于价格锚点与价格水位）。

## 评分模型

1. **门槛层**：规格、单位、购买门槛、优惠确权、时点、异常低价、同款一致（有 `sku`/`model` 时精确匹配优先），任一不过先降级或排除。
2. **短名单**：对门槛通过的可比对象按口碑销量分取前 N 名（默认 10）。
3. **精排**：七维加权（价格 100 × 锚点 ÷ 本单位价，锚点取可比组最低单位价与历史单位价的更低者）+ TOPSIS 交叉验证 + 敏感性分析。

口碑销量分 = 商品口碑 40%（Wilson 下界或贝叶斯均值）+ 跨平台销量 30%（各平台 p90 对数归一）+ 店铺评价 20% + 投诉 10%。

详细口径见 [`references/B_评分与口径规则.md`](references/B_评分与口径规则.md)。

## 支持平台与选购占比

选购平台占比表示实际从各平台选购的比例，同时决定搜索采样量，**不参与商品评分**。

| 平台 | 默认占比 |
|---|---:|
| 京东 | 30% |
| 淘宝 | 30% |
| 拼多多 | 20% |
| 抖音 | 20% |
| 唯品会 | 0%（可选） |
| 得物 | 0%（可选） |

## 测试

```bash
python scripts/run_evals.py
# 20 项确定性断言，exit 0 即通过
```

覆盖中文数量词解析、受监管品类拦截、评测来源清洗、LCC 贴现率 clamp、低证据强制"暂定"、唯品会识别、历史价锚点与价格水位、SKU 精确匹配、端到端 HTML/JSON 输出等。

## 项目结构

```text
pickwise/
├── SKILL.md                        # 入口：触发描述、硬规则、三阶段工作流、资源路由、校验清单
├── README.md                       # 本文件
├── CHANGELOG.md                    # 版本变更记录
├── LICENSE                         # MIT 许可证
├── agents/openai.yaml              # 可选：OpenAI/类 Agent 的触发与调用策略
├── evals/evals.json                # 评测用例
├── references/                     # 规则与依据（按需懒加载，省 token）
│   ├── A_行业框架与依据.md
│   ├── B_评分与口径规则.md          # 核心：口径七查、七维计分、短名单
│   ├── C_品类适配库.md
│   ├── D_平台陷阱与时机.md
│   ├── E_评测资料源与引用规范.md
│   └── F_选品源与引用规范.md        # 选品阶段：四内容平台分级与短名单
├── templates/                      # 输入模板、采集清单、报告模板
└── scripts/
    ├── compare_offers.py           # 纯标准库，确定性评分脚本
    └── run_evals.py                # 确定性自测
```

## 维护与同步

本仓库为开发主仓（单一来源）。改算法或规则后：

1. 改本目录，跑 `python scripts/run_evals.py` 确认通过；
2. 提交并打 tag 推送到 GitHub；
3. 同步覆盖到两处运行态副本：
   - `~/.workbuddy/skills/pickwise/`
   - 专家内嵌目录 `plugins/marketplaces/my-experts/plugins/pickwise/skills/pickwise/`

## License

[MIT](LICENSE) © 2026 woodli2026
