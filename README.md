# A股次日预测与验证系统

基于东方财富公开行情接口，每日收盘后预测次日倾向上涨的 A 股（技术面评分 + 预期收益），
并在下一交易日用真实日K自动验证预测结果，统计命中率。

## 功能

- **预测**：抓取两市涨幅榜（剔除涨停）→ 对候选股做 RSI / MACD / 均线 / 布林带 / 量能评分 → 输出次日看涨 TOP 10。
- **验证**：根据真实日K校验历史预测的次日方向、是否触发止盈/止损，以及实现收益。
- **网页**：展示今日预测、历史验证明细与命中率统计；支持一键预测 / 验证。
- **定时**：默认每个交易日 15:35（北京时间）自动预测，09:10 自动验证上一交易日预测。

## 文件说明

| 文件 | 说明 |
| --- | --- |
| `app.py` | Flask 网页应用，复用 `stock_predict.py` 的选股逻辑，新增验证与统计 |
| `stock_predict.py` | 核心预测逻辑（行情抓取 + 技术指标评分） |
| `templates/index.html` | 网页模板 |
| `requirements.txt` | Python 依赖 |
| `render.yaml` | Render 一键部署配置（Blueprint） |
| `data/` | 运行期生成：`predictions.json`（预测）、`verification.json`（验证） |

## 本地运行

```bash
pip install -r requirements.txt
python app.py
# 浏览器打开 http://localhost:5000
```

命令行直接跑预测（不启动网页）：

```bash
python stock_predict.py
```

## 一、上传到 GitHub

在项目目录下执行（把 `<你的仓库地址>` 换成实际地址）：

```bash
git init
git add app.py stock_predict.py templates/index.html requirements.txt render.yaml .gitignore README.md
git commit -m "feat: A股次日预测与验证网页应用"
git branch -M main
git remote add origin <你的仓库地址>
git push -u origin main
```

> 仓库根目录必须是本项目目录（`render.yaml`、`app.py` 位于根目录）。
> 若使用网页版 GitHub，也可先创建空仓库，再按提示推送。

## 二、部署到 Render

1. 登录 [Render Dashboard](https://dashboard.render.com/)，点击 **New → Blueprint**。
2. 连接刚才的 GitHub 仓库，Render 会自动读取根目录的 `render.yaml`。
3. 确认后点击 **Deploy Blueprint**，等待构建完成。
4. 部署成功后会得到一个 `https://<name>.onrender.com` 网址，打开即为预测网页。

也可以在 Render 里选 **New → Web Service** 手动配置：

- Build Command：`pip install -r requirements.txt`
- Start Command：`gunicorn app:app --bind 0.0.0.0:$PORT --workers 1 --threads 4 --timeout 300`
- 环境变量：`PYTHON_VERSION=3.11.10`

## 三、每日自动化

- 应用内置定时任务（APScheduler，Asia/Shanghai）：交易日 15:35 预测、09:10 验证。
- 注意：Render 免费实例在一段时间无访问后会休眠，休眠期间内置定时不会触发。
  如需稳定每日运行，可二选一：
  1. 升级实例保持常驻；或
  2. 在 Render 新建 **Cron Job**（付费）每日定时请求 `https://<你的网址>/api/run?mode=all` 唤醒并执行。

手动触发接口：

```
GET /api/run?mode=predict   # 仅预测
GET /api/run?mode=verify    # 仅验证
GET /api/run?mode=all       # 预测 + 验证
GET /api/data               # 查看当前数据
```

## 说明与风险提示

- 数据来自东方财富公开接口，仅供研究学习使用。
- 预测依据公开行情与技术指标，**不构成任何投资建议**。投资有风险，入市需谨慎。
- Render 免费实例磁盘为临时存储，重新部署会清空历史 `data/`；如需长期留存，请挂载持久化磁盘。
