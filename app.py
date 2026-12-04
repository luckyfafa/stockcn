# -*- coding: utf-8 -*-
"""沪深大盘次日预测与验证 · 网页应用（Render 部署）。

- 预测: 上证指数 / 深证成指 的次日方向（看涨/看跌/震荡）与信心
- 验证: 次日用真实收盘价校验方向是否命中
- 数据: 由 GitHub Actions 每日自动更新并提交，网页直接读取 data/market.json
"""
import os
import threading
from datetime import datetime

from flask import Flask, render_template, jsonify, request

import market

app = Flask(__name__)

_state_lock = threading.Lock()
STATE = {"running": False, "mode": "", "message": "空闲", "started": "", "finished": ""}


def _set_message(msg):
    with _state_lock:
        STATE["message"] = msg


def _run_async(mode, job):
    with _state_lock:
        if STATE["running"]:
            return False
        STATE.update({"running": True, "mode": mode, "message": "启动中...",
                      "started": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "finished": ""})

    def worker():
        try:
            job()
            with _state_lock:
                STATE.update({"running": False, "message": "完成",
                              "finished": datetime.now().strftime("%Y-%m-%d %H:%M:%S")})
        except Exception as e:
            with _state_lock:
                STATE.update({"running": False, "message": f"出错: {e}",
                              "finished": datetime.now().strftime("%Y-%m-%d %H:%M:%S")})

    threading.Thread(target=worker, daemon=True).start()
    return True


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/data")
def api_data():
    store = market._load()
    records = sorted(store.get("records", []), key=lambda r: (r["date"], r["name"]), reverse=True)

    # 每个指数取最近一条
    latest = {}
    for r in records:
        latest.setdefault(r["name"], r)
    latest_list = [latest[idx["name"]] for idx in market.INDEXES if idx["name"] in latest]

    return jsonify({
        "status": STATE,
        "latest": latest_list,
        "records": records[:120],
        "stats": market.compute_stats(store.get("records", [])),
    })


@app.route("/api/run", methods=["POST", "GET"])
def api_run():
    mode = request.args.get("mode", "all")
    force = request.args.get("force", "0") == "1"

    def job():
        if mode == "predict":
            _set_message(f"预测完成: 新增 {len(market.predict_today(force=force))} 条")
        elif mode == "verify":
            _set_message(f"验证完成: {market.verify_pending()} 条")
        else:
            res = market.run_daily()
            _set_message(f"预测新增 {len(res['predicted'])} 条, 验证 {res['verified']} 条")

    started = _run_async(mode, job)
    return jsonify({"started": started, "status": STATE})


@app.route("/healthz")
def healthz():
    return "ok"


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "5000")), debug=False)
