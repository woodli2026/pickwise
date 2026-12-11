# procurement-price-compare · 独立版 Skill

这是从「选品一姐」专家中拆出的**独立、可复用 Skill**，不依赖任何专家人设，可被其他支持 `SKILL.md` 协议的 AI Agent（CodeBuddy / WorkBuddy / Claude / 其他 Agent 框架）加载调用。

## 一、目录结构

```text
procurement-price-compare/
├── SKILL.md                        # 入口：触发描述、硬规则、工作流、资源路由、校验清单
├── CHANGELOG.md                    # 版本变更记录
├── agents/openai.yaml              # 可选：OpenAI/类 Agent 的触发与调用策略
├── evals/evals.json                # 评测用例
├── references/                     # 规则与依据（按需懒加载，省 token）
│   ├── A_行业框架与依据.md
│   ├── B_评分与口径规则.md          # 核心：口径七查、七维计分、短名单
│   ├── C_品类适配库.md
│   ├── D_平台陷阱与时机.md
│   └── E_评测资料源与引用规范.md
├── templates/                      # 输入模板、采集清单、报告模板
└── scripts/
    ├── compare_offers.py           # 纯标准库，确定性评分脚本
    └── run_evals.py                # 确定性自测（python scripts/run_evals.py）
```

## 二、安装到其他 Agent

把整个 `procurement-price-compare` 目录放到目标 Agent 的 skills 目录即可，例如：

- CodeBuddy / WorkBuddy：`~/.workbuddy/skills/`
- 其他支持 skill 目录的框架：按其约定的 skills 根目录放置

宿主 Agent 读到 `SKILL.md` 后即可按描述触发。脚本只用 Python 标准库，`python scripts/compare_offers.py --template` 可打印输入模板。

## 三、用法

```bash
python scripts/compare_offers.py --data input.json --format html --out report.html
python scripts/compare_offers.py --data input.json --format md   --out report.md
python scripts/compare_offers.py --data input.json --format json --out result.json
```

可选参数：

| 参数 | 作用 |
|---|---|
| `--profile balanced\|price_first\|quality_first\|digital\|appliance\|daily\|food\|apparel\|office` | 品类/偏好权重预设 |
| `--weights '{"price":0.3,...}'` | 覆盖七维权重 |
| `--platform-weights '{"京东":0.3,...}'` | 覆盖选购平台占比（可含唯品会，默认权重 0） |
| `--shortlist-size 10` | 销量口碑短名单条数（默认 10） |
| `--reputation-method wilson\|bayes` | 口碑算法：Wilson 下界 / 贝叶斯均值 |
| `--lcc` | 启用全生命周期成本 |

可选 per-offer 字段：`sku`/`model`（同款精确匹配）、`historicalPrice`（历史最低整单到手价，用于价格锚点与价格水位）。

### 测试

```bash
python scripts/run_evals.py   # 20 项确定性断言，exit 0 即通过
```

## 四、选品算法要点

1. **门槛层**：规格、单位、购买门槛、优惠确权、时点、异常低价、同款一致，任一不过先降级或排除。
2. **短名单（Top-N，默认 10）**：对门槛通过的可比对象，按口碑销量分从高到低取前 N 名。
3. **精排**：对短名单做七维加权评分（价格/品质/口碑销量/售后/时效/风险/可持续），主排名用加权总分，TOPSIS 交叉验证，再做敏感性分析。

口碑销量分 = 商品口碑 40%（Wilson 下界或贝叶斯均值，综合评分与评价次数）+ 跨平台销量 30%（各平台 p90 对数归一）+ 店铺评价 20% + 投诉 10%。

## 五、独立版与「专家 + Skill」版的区别

| 维度 | 专家 + Skill | 单独 Skill |
|---|---|---|
| 触发方式 | 选中「选品一姐」专家即进入专属人设 | 其他 Agent 按 SKILL.md 描述自动/手动调用 |
| 人格与话术 | 有花名、口语化结论、追问策略 | 无固定人格，按规则执行 |
| 功能覆盖 | 全部（比价 + 选品 + 评测整合 + 报告） | 全部核心逻辑（脚本、规则、模板都在 Skill 内） |
| 体积 | 大（含头像 + 人设 + Skill 副本） | 小（仅 Skill 目录） |
| 维护成本 | 高（专家与 Skill 两处需同步） | 低（单一来源） |
| 易用性 | 高（开箱即用、话术统一） | 中（需宿主 Agent 正确读 SKILL.md） |
| 适用场景 | 给最终用户做购物/采购顾问 | 被其他 Agent/流水线当作可复用工具调用 |

**选择建议**：个人/团队日常对话选「专家 + Skill」；要做成可复用组件、被多个 Agent 或自动化流程调用，选「单独 Skill」。

## 六、维护

本仓库为开发主仓（单一来源）。改算法或规则后：

1. 改本目录，跑 `python scripts/run_evals.py` 确认通过；
2. 提交并打 tag 推送到 GitHub；
3. 同步覆盖到两处运行态：`~/.workbuddy/skills/procurement-price-compare/` 与专家内嵌目录 `plugins/marketplaces/my-experts/plugins/procurement-advisor/skills/procurement-price-compare/`，避免漂移。
