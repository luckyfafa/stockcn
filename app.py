# -*- coding: utf-8 -*-
"""周度选股网页应用（Render 部署）。

- 选股: 每周五收盘后筛选下周值得持有的 A 股（周线趋势 + 日线配合）
- 验证: 持仓 5 个交易日后用真实行情判定止盈/止损/到期收益
- 数据: 由 GitHub Actions 每周自动更新并提交，网页直接读取 data/weekly.json
"""
import os
import glob
import json
import re
import threading
from datetime import datetime

from flask import Flask, render_template, jsonify, request

import weekly

app = Flask(__name__)

PRED_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "predictions")
SENT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "sentiment")
_US_RE = re.compile(r"us_(\d{4}-\d{2}-\d{2})\.json$")

_state_lock = threading.Lock()
STATE = {"running": False, "mode": "", "message": "空闲", "started": "", "finished": ""}


def _load_us_prediction(limit_days=5):
    """读取 predictions/us_<日期>.json（由定时任务或本地脚本产出，页面只读）。"""
    if not os.path.isdir(PRED_DIR):
        return None
    items = []
    for fp in glob.glob(os.path.join(PRED_DIR, "us_*.json")):
        m = _US_RE.search(os.path.basename(fp))
        if not m:
            continue
        items.append((m.group(1), fp))
    if not items:
        return None
    items.sort(reverse=True)
    latest = None
    history = []
    for date_str, fp in items[:limit_days]:
        try:
            with open(fp, "r", encoding="utf-8") as f:
                payload = json.load(f)
        except Exception:
            continue
        payload["asof"] = payload.get("date", date_str)
        if latest is None:
            latest = payload
        history.append({"asof": payload["asof"], "generated_at": payload.get("generated_at"),
                        "count": len(payload.get("picks") or [])})
    return {"latest": latest, "history": history}



def _load_sentiment(limit_days=7):
    """读取 data/sentiment/<日期>.json（定时任务产出，仅展示，不参与选股）。"""
    if not os.path.isdir(SENT_DIR):
        return None
    files = sorted(glob.glob(os.path.join(SENT_DIR, "*.json")), reverse=True)
    latest = None
    history = []
    for fp in files[:limit_days]:
        try:
            with open(fp, "r", encoding="utf-8") as f:
                payload = json.load(f)
        except Exception:
            continue
        if latest is None:
            latest = payload
        history.append({"date": payload.get("date"), "n": len(payload.get("items") or []),
                        "avg_chg_pct": (payload.get("summary") or {}).get("avg_chg_pct")})
    if latest is None:
        return None
    return {"latest": latest, "history": history}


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
        "us": _load_us_prediction(),
        "sentiment": _load_sentiment(),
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
