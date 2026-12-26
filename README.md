# 周度选股 · 下周潜力股

每周五收盘后自动筛选**下周值得持有的 A 股**，基于周线趋势 + 日线配合，
持仓约 5 个交易日，下周末用真实行情验证止盈/止损/到期收益。

**全自动**：GitHub Actions 每周五 15:35（北京时间）自动选股并验证上周结果，
提交回仓库；Render 页面自动更新，无需手动操作。

## 为什么每周选股比每天预测好？

| 维度 | 每天预测 | 每周选股（本方案） |
| --- | --- | --- |
| 趋势噪声 | 日线波动大，容易假突破 | 周线过滤噪声，趋势更可靠 |
| 交易成本 | 频繁调仓，手续费/滑点高 | 一周一次，成本低 |
| 止损空间 | 日级止损（-5%）易被洗出 | 周级止损（-8%）更合理 |
| 精力 | 每天盯盘 | 周末看一眼即可 |
| 验证周期 | 次日验证，样本噪声大 | 一周验证，统计更稳 |

## 选股策略

## 选股策略（2026-12 改版，依据 2021-2026 共 286 周回放）

候选池 = **当日跌幅居前的回调股**（原为当日涨幅榜，回放显示追高在 5 日尺度上是负 alpha）。

硬过滤（不满足直接剔除）：
- **周线未破位**：现价 ≥ 周 MA20
- **周 RSI ≤ 70**（原为只扣 1 分）
- **现价偏离周 MA20 ≤ 10%**
- **当日放量回调**：成交量 ≥ 前 5 日均量（回放中把每选股期望从 −0.148% 抬到 +0.096%，配对 t=3.0）
- 票池剔除 ST / 退市整理股

综合评分（满分 9），**评分 ≥7 且预期收益 ≥8%** 才入选：
- **周 MACD**：金叉 +3，死叉 -2；红柱放大 +1
- **周 RSI**：40-70 健康区间 +2，超卖(<35) +1
- **日线配合**：站上 20 日线 +1，日 MACD 多头 +1
- **周量能**：本周量 > 5 周均量 +1

> 原「周均线多头排列 +3、站上 20 周线 +1」已删除：回放中这三项在 5 日尺度上是减分项。

**仓位管理**：
- 入场价：周 MA5 与现价×0.93 取高者，不高于现价 ×0.99
- 止损：入场价 −8%
- 目标：**固定现价 +7%**（原为周布林上轨/前高×1.02、上限现价×1.30，5 日内几乎不可达）
- 持仓：不超过 5 个交易日，到期未止盈止损则按收盘价结算

## 记账口径

- 主指标：**每选股期望（未成交按 0 计）+ 成交率 + 样本量 n + 95% 置信区间**（按周聚类 bootstrap）
- 只有最低价触及「建议买入价」才算成交
- 「未成交」不写出场价，其是否曾触及目标价仅作信息展示，**不参与任何胜率/达标率**
- 成交扫描窗口与到期结算统一为 5 根 K 线

## 美股预测（独立区块）

- 产出文件：`predictions/us_<基准交易日>.json`（字段：`code/name/bucket/asof/price/change_pct/score/entry/target/stop/exp_ret/risk_reward/reasons`）
- 定时任务 `.github/workflows/us-daily.yml`（美股收盘后 22:30 UTC，周一至周五）运行 `us_daily.py`，走东方财富美股行情，产出后提交回仓库
- 页面只读仓库文件，不在运行时访问行情接口

## 文件说明

| 文件 | 说明 |
| --- | --- |
| `weekly.py` | 周线数据抓取、综合评分选股、持仓验证、统计 |
| `app.py` | Flask 网页应用（读取 `data/weekly.json` 与 `predictions/us_*.json`） |
| `templates/index.html` | 网页模板 |
| `us_daily.py` | 美股次日看涨预测（东方财富行情，定时任务用） |
| `.github/workflows/weekly.yml` | 每周五自动选股并提交 |
| `.github/workflows/us-daily.yml` | 每个交易日美股收盘后产出预测并提交 |
| `data/weekly.json` | 选股与验证数据（由 Actions 每周更新） |
| `predictions/us_*.json` | 美股预测数据（由 Actions 每个交易日更新） |
| `stock_predict.py` | 提供技术指标计算函数（RSI/MACD/MA/布林带） |
| `render.yaml` / `requirements.txt` | Render 部署配置与依赖 |

## 本地运行

```bash
pip install -r requirements.txt
python -c "import weekly; print(weekly.run_weekly())"   # 生成 data/weekly.json
python us_daily.py                                       # 生成 predictions/us_<日期>.json（美股）
python app.py                                            # 启动网页 http://localhost:5000
```

## 一、上传到 GitHub

（当前分支为 `main`）

```bash
git push -u origin main
```

推送后到仓库 **Settings → Actions → General → Workflow permissions**
选 **Read and write permissions** 保存。
然后 **Actions** 页选 `weekly-pick` / `us-daily` → **Run workflow** 手动跑一次确认。

## 二、部署到 Render

1. [Render Dashboard](https://dashboard.render.com/) → **New → Blueprint**。
2. 连接 `luckyfafa/stockcn` 仓库，**分支选 `main`**，Render 读取 `render.yaml`。
3. Deploy 后访问 `https://weekly-stock-pick.onrender.com`。

## 风险提示

数据来自东方财富公开接口，仅供研究学习。选股结果由公开行情与技术指标自动生成，
**不构成任何投资建议**。投资有风险，入市需谨慎。
