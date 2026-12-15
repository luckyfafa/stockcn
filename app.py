# -*- coding: utf-8 -*-
"""周度选股网页应用（Render 部署）。

- 选股: 每周五收盘后筛选下周值得持有的 A 股（周线趋势 + 日线配合）
- 验证: 持仓 5 个交易日后用真实行情判定止盈/止损/到期收益
- 数据: 由 GitHub Actions 每周自动更新并提交，网页直接读取 data/weekly.json
"""
import os
import threading
from datetime import datetime

from flask import Flask, render_template, jsonify, request

import weekly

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
    store = weekly._load()
    batches = sorted(store.get("batches", []), key=lambda b: b["week"], reverse=True)
    latest = batches[0] if batches else None
    return jsonify({
        "status": STATE,
        "latest": latest,
        "batches": batches[:12],
        "stats": weekly.compute_stats(store.get("batches", [])),
    })


@app.route("/api/run", methods=["POST", "GET"])
def api_run():
    mode = request.args.get("mode", "all")
    force = request.args.get("force", "0") == "1"

    # 默认选股不覆盖已有批次；需要重选时必须显式带 force=1
    if mode == "screen" and not force and not STATE["running"]:
        batches = weekly._load().get("batches", [])
        batch = max(batches, key=lambda b: b["week"]) if batches else None
        if batch:
            msg = (f"已有批次 {batch['week']}（{batch['date']}，{len(batch['picks'])} 只），"
                   f"未重新选股；如需重选请点「强制重选」")
            _set_message(msg)
            return jsonify({"started": False, "skipped": True, "week": batch["week"],
                            "message": msg, "status": STATE})

    def job():
        if mode == "screen":
            r = weekly.screen_weekly(force=force)
            _set_message(f"选股完成: {r}")
        elif mode == "verify":
            _set_message(f"验证完成: {weekly.verify_batches()} 条")
        else:
            r = weekly.run_weekly()
            _set_message(f"选股 {r['screen']}; 验证 {r['verified']} 条")

    started = _run_async(mode, job)
    return jsonify({"started": started, "status": STATE})


@app.route("/healthz")
def healthz():
    return "ok"


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "5000")), debug=False)
