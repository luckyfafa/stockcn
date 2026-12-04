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

综合评分（满分约 12），**评分 ≥5 且预期收益 ≥8%** 才入选：

- **周 MACD**：金叉 +3，死叉 -2；红柱放大 +1
- **周均线**：多头排列（MA5>MA10>MA20）+3，空头 -2；站上 20 周线 +1
- **周 RSI**：40-70 健康区间 +2，超买 -1，超卖 +1
- **日线配合**：站上 20 日线 +1，日 MACD 多头 +1
- **周量能**：本周量 > 5 周均量 +1

**仓位管理**：
- 入场价：周 MA5（不高于现价 *0.99）
- 止损：入场价 -8%
- 目标：周布林上轨 / 前高 *1.02（上限入场价 *1.30）
- 持仓：不超过 5 个交易日，到期未止盈止损则按收盘价结算

## 文件说明

| 文件 | 说明 |
| --- | --- |
| `weekly.py` | 周线数据抓取、综合评分选股、持仓验证、统计 |
| `app.py` | Flask 网页应用（读取 `data/weekly.json`） |
| `templates/index.html` | 网页模板 |
| `.github/workflows/weekly.yml` | 每周五自动选股并提交 |
| `data/weekly.json` | 选股与验证数据（由 Actions 每周更新） |
| `stock_predict.py` | 提供技术指标计算函数（RSI/MACD/MA/布林带） |
| `render.yaml` / `requirements.txt` | Render 部署配置与依赖 |

## 本地运行

```bash
pip install -r requirements.txt
python -c "import weekly; print(weekly.run_weekly())"   # 生成 data/weekly.json
python app.py                                            # 启动网页 http://localhost:5000
```

## 一、上传到 GitHub

（当前分支为 `weekly`，推送后在 GitHub 切换到该分支查看）

```bash
git push -u origin weekly
```

推送后到仓库 **Settings → Actions → General → Workflow permissions**
选 **Read and write permissions** 保存。
然后 **Actions** 页选 `weekly-pick` → **Run workflow** 手动跑一次确认。

## 二、部署到 Render

1. [Render Dashboard](https://dashboard.render.com/) → **New → Blueprint**。
2. 连接 `luckyfafa/stockcn` 仓库，**分支选 `weekly`**，Render 读取 `render.yaml`。
3. Deploy 后访问 `https://weekly-stock-pick.onrender.com`。

## 风险提示

数据来自东方财富公开接口，仅供研究学习。选股结果由公开行情与技术指标自动生成，
**不构成任何投资建议**。投资有风险，入市需谨慎。
