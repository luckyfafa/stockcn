# 沪深大盘次日预测与验证

只看**沪深大盘**（上证指数、深证成指）：每日收盘后自动预测次日方向（看涨/看跌/震荡），
并在下一交易日用真实收盘价验证是否命中，网页实时展示预测、验证明细与命中率。

**全自动**：由 GitHub Actions 每个交易日 15:35（北京时间）自动运行预测+验证，
并把结果提交回仓库；Render 页面直接读取结果，无需你手动操作。

## 预测原理

基于指数的日K技术指标综合打分：

- **MACD**：金叉/死叉、红绿柱变化
- **均线**：是否站上 5 / 10 / 20 日线
- **RSI**：超买（>70）/ 超卖（<30）
- **布林带**：位置是否接近上/下轨

综合得分 ≥2 判为「看涨」、≤-2 判为「看跌」，其余为「震荡」（震荡不下注、不计入命中率）。

## 文件说明

| 文件 | 说明 |
| --- | --- |
| `market.py` | 大盘数据抓取、方向预测、次日验证、统计 |
| `app.py` | Flask 网页应用（读取 `data/market.json`） |
| `templates/index.html` | 网页模板 |
| `run_daily.py` | 每日任务入口（预测+验证+落盘），供 GitHub Actions 调用 |
| `.github/workflows/daily.yml` | 每交易日自动运行并提交结果 |
| `data/market.json` | 预测与验证数据（由 Actions 每日更新并提交） |
| `stock_predict.py` | 提供技术指标计算函数 |
| `render.yaml` / `requirements.txt` | Render 部署配置与依赖 |

## 本地运行

```bash
pip install -r requirements.txt
python run_daily.py     # 生成/更新 data/market.json
python app.py           # 启动网页 http://localhost:5000
```

网页按钮（立即预测 / 验证历史）仅用于手动刷新，日常无需点击。

## 一、上传到 GitHub

在项目目录执行（仓库地址替换为你的）：

```bash
git init
git add app.py market.py run_daily.py stock_predict.py templates/index.html \
        .github/workflows/daily.yml requirements.txt render.yaml .gitignore README.md data/market.json
git commit -m "feat: 沪深大盘次日预测与验证"
git branch -M main
git remote add origin https://github.com/<用户名>/<仓库名>.git
git push -u origin main
```

推送后：仓库 **Actions** 页会出现 `daily-market` 工作流，可按 **Run workflow** 先手动跑一次；
之后每个交易日会自动更新。

> 若工作流需要推送权限：仓库 **Settings → Actions → General → Workflow permissions**
> 选择 **Read and write permissions** 并保存。

## 二、部署到 Render

1. [Render Dashboard](https://dashboard.render.com/) → **New → Blueprint**。
2. 连接该 GitHub 仓库，Render 自动读取根目录 `render.yaml`。
3. 点击 **Deploy Blueprint**，完成后访问 `https://<name>.onrender.com`。

手动配置等价方式：

- Build Command：`pip install -r requirements.txt`
- Start Command：`gunicorn app:app --bind 0.0.0.0:$PORT --workers 1 --threads 4 --timeout 120`

Render 开启了自动部署：Actions 每次提交 `data/market.json` 后，页面会自动更新为最新数据。

## 接口

```
GET /                 # 网页
GET /api/data         # 当前预测/验证/统计数据
GET /api/run?mode=all # 手动触发预测+验证（网页按钮用）
GET /healthz          # 健康检查
```

## 风险提示

数据来自东方财富公开接口，仅供研究学习。本页结论由公开行情与技术指标自动生成，
**不构成任何投资建议**。投资有风险，入市需谨慎。
