# -*- coding: utf-8 -*-
"""A股次日上涨预测与验证 Web 应用（用于 Render 部署）。

功能:
  - 预测: 收盘后抓取涨幅榜 -> 对候选股做技术面评分 -> 产出"次日看涨"TOP N
  - 验证: 次日依据真实日K校验历史预测(方向 / 止盈止损 / 实现收益)
  - 展示: 网页呈现今日预测、历史验证与命中率统计

数据源: 东方财富公开行情接口(与 stock_predict.py 一致)。
"""
import os
import json
import threading
from datetime import datetime

from flask import Flask, render_template, jsonify, request

from stock_predict import get_top_stocks, evaluate_stock, get_stock_history

# ---------------- 配置 ----------------
BASE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE, "data")
PRED_FILE = os.path.join(DATA_DIR, "predictions.json")
VER_FILE = os.path.join(DATA_DIR, "verification.json")

TOP_N_CANDIDATES = int(os.environ.get("TOP_N_CANDIDATES", "40"))  # 参与评分的候选数
MIN_SCORE = int(os.environ.get("MIN_SCORE", "3"))                 # 入选最低评分
TOP_PICKS = int(os.environ.get("TOP_PICKS", "10"))               # 每日推荐数
HORIZON_DAYS = 3          # 入场后最多跟踪 3 个交易日判定止盈/止损
STOP_PCT = 0.05           # 止损位: 入场价下方 5%

app = Flask(__name__)

# ---------------- 运行状态(内存) ----------------
_state_lock = threading.Lock()
STATE = {
    "running": False,
    "mode": "",
    "message": "空闲",
    "started": "",
    "finished": "",
}


def _set_message(msg):
    with _state_lock:
        STATE["message"] = msg


# ---------------- 读写工具 ----------------
def _load(path, default):
    if not os.path.exists(path):
        return default
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def _save(path, obj):
    os.makedirs(DATA_DIR, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def _f(v, default=0.0):
    try:
        f = float(v)
        return default if f != f else f  # NaN -> default
    except (TypeError, ValueError):
        return default


# ---------------- 预测 ----------------
def _make_pick(row, ev):
    price = _f(row.get("最新价"))
    entry = _f(ev.get("entry_price")) or round(price * 0.98, 2)
    target = _f(ev.get("target_price")) or round(price * 1.05, 2)
    exp = round((target - entry) / entry * 100, 2) if entry > 0 else 0.0
    return {
        "code": str(row.get("代码")),
        "name": str(row.get("名称")),
        "price": round(price, 2),
        "chg": round(_f(row.get("涨跌幅")), 2),
        "turnover": round(_f(row.get("换手率")), 2),
        "score": int(ev.get("score", 0)),
        "entry": round(entry, 2),
        "target": round(target, 2),
        "stop": round(entry * (1 - STOP_PCT), 2),
        "expected_return": exp,
        "reasons": ev.get("reasons", []),
    }


def run_prediction(force=False):
    """抓取并进行预测，写入 predictions.json。已存在当日批次时默认跳过。"""
    today = datetime.now().strftime("%Y-%m-%d")
    store = _load(PRED_FILE, {"batches": {}})
    if not force and today in store.get("batches", {}):
        return {"skipped": True, "date": today, "count": len(store["batches"][today]["picks"])}

    _set_message("正在抓取涨幅榜...")
    top = get_top_stocks()
    candidates = top.head(TOP_N_CANDIDATES)
    total = len(candidates)

    picks = []
    for i, (_, row) in enumerate(candidates.iterrows(), 1):
        _set_message(f"评估候选股 {i}/{total} ...")
        try:
            ev = evaluate_stock(str(row["代码"]), _f(row["最新价"]))
        except Exception:
            continue
        if ev and ev.get("score", 0) >= MIN_SCORE:
            picks.append(_make_pick(row, ev))

    picks.sort(key=lambda x: (x["score"], x["expected_return"], x["chg"]), reverse=True)
    picks = picks[:TOP_PICKS]

    store.setdefault("batches", {})[today] = {
        "asof": today,
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "picks": picks,
    }
    _save(PRED_FILE, store)
    return {"skipped": False, "date": today, "count": len(picks)}


# ---------------- 验证 ----------------
def verify_pick(pick):
    """用真实日K验证单条预测；若次日行情尚未产生返回 None。"""
    df = get_stock_history(pick["code"])
    if df is None or len(df) == 0:
        return None
    after = df[df["日期"] > pick["asof"]].reset_index(drop=True)
    if after.empty:
        return None

    pred_close = _f(pick["price"])
    entry = _f(pick["entry"])
    target = _f(pick["target"])
    stop = _f(pick["stop"])
    if pred_close <= 0 or entry <= 0:
        return None

    first = after.iloc[0]
    rec = {
        "code": pick["code"],
        "name": pick["name"],
        "asof": pick["asof"],
        "price": pred_close,
        "entry": entry,
        "target": target,
        "stop": stop,
        "score": pick.get("score"),
        "next_date": first["日期"],
        "next_close": round(_f(first["收盘"]), 2),
        "next_chg_pct": round((_f(first["收盘"]) / pred_close - 1) * 100, 2),
        "direction_ok": bool(_f(first["收盘"]) > pred_close),
    }

    # 在 horizon 内跟踪入场与止盈/止损(同日双触发时保守取止损)
    filled = None
    for i in range(min(HORIZON_DAYS, len(after))):
        bar = after.iloc[i]
        if filled is None and _f(bar["最低"]) <= entry:
            filled = i
        if filled is not None:
            if _f(bar["最低"]) <= stop:
                rec.update({"entry_filled": True, "exit_reason": "止损",
                            "exit_price": stop, "exit_date": bar["日期"]})
                break
            if _f(bar["最高"]) >= target:
                rec.update({"entry_filled": True, "exit_reason": "止盈",
                            "exit_price": target, "exit_date": bar["日期"]})
                break

    if "exit_reason" not in rec:
        if filled is None:
            rec.update({"entry_filled": False, "exit_reason": "未入场",
                        "exit_price": None, "exit_date": None})
        else:
            last = after.iloc[min(HORIZON_DAYS, len(after)) - 1]
            rec.update({"entry_filled": True, "exit_reason": "持有到期",
                        "exit_price": round(_f(last["收盘"]), 2), "exit_date": last["日期"]})

    if rec.get("entry_filled") and rec.get("exit_price"):
        rec["realized_ret_pct"] = round((rec["exit_price"] / entry - 1) * 100, 2)
    else:
        rec["realized_ret_pct"] = None
    return rec


def run_verification():
    """校验所有历史预测中有次日行情的批次，累积写入 verification.json。"""
    store = _load(PRED_FILE, {"batches": {}})
    vstore = _load(VER_FILE, {"records": []})
    existing = {(r["code"], r["asof"]) for r in vstore.get("records", [])}

    new = []
    batches = store.get("batches", {})
    for asof in sorted(batches.keys()):
        for pick in batches[asof]["picks"]:
            if (pick["code"], asof) in existing:
                continue
            _set_message(f"验证 {asof} {pick['code']} {pick['name']} ...")
            try:
                rec = verify_pick(pick)
            except Exception:
                rec = None
            if rec:
                new.append(rec)

    if new:
        vstore.setdefault("records", []).extend(new)
        vstore["records"].sort(key=lambda r: (r["asof"], r["code"]))
        _save(VER_FILE, vstore)
    return {"verified": len(new)}


def compute_stats(records):
    n = len(records)
    if n == 0:
        return {"samples": 0}
    filled = [r for r in records if r.get("entry_filled")]
    reals = [r["realized_ret_pct"] for r in filled if r.get("realized_ret_pct") is not None]
    return {
        "samples": n,
        "direction_rate": round(sum(1 for r in records if r.get("direction_ok")) / n * 100, 1),
        "avg_next_chg": round(sum(_f(r.get("next_chg_pct")) for r in records) / n, 2),
        "fill_rate": round(len(filled) / n * 100, 1),
        "win_rate": round(sum(1 for r in filled if r["exit_reason"] == "止盈") / len(filled) * 100, 1) if filled else 0,
        "stop_rate": round(sum(1 for r in filled if r["exit_reason"] == "止损") / len(filled) * 100, 1) if filled else 0,
        "avg_realized": round(sum(reals) / len(reals), 2) if reals else 0,
    }


# ---------------- 后台任务 ----------------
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


def _do_all(force=False):
    r1 = run_prediction(force=force)
    _set_message(f"预测完成: {r1}")
    r2 = run_verification()
    _set_message(f"预测 {r1}; 验证 {r2}")


# ---------------- 路由 ----------------
@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/data")
def api_data():
    store = _load(PRED_FILE, {"batches": {}})
    vstore = _load(VER_FILE, {"records": []})
    batches = sorted(store.get("batches", {}).values(), key=lambda b: b["asof"], reverse=True)
    records = sorted(vstore.get("records", []), key=lambda r: (r["asof"], r["code"]), reverse=True)
    return jsonify({
        "status": STATE,
        "today": batches[0] if batches else None,
        "batches": batches[:30],
        "records": records[:200],
        "stats": compute_stats(vstore.get("records", [])),
    })


@app.route("/api/run", methods=["POST", "GET"])
def api_run():
    mode = request.args.get("mode", "all")
    force = request.args.get("force", "0") == "1"

    def job():
        if mode == "predict":
            _set_message(f"预测完成: {run_prediction(force=force)}")
        elif mode == "verify":
            _set_message(f"验证完成: {run_verification()}")
        else:
            _do_all(force=force)

    started = _run_async(mode, job)
    return jsonify({"started": started, "status": STATE})


@app.route("/healthz")
def healthz():
    return "ok"


# ---------------- 每日定时任务 ----------------
def _start_scheduler():
    """每日自动: 15:35(收盘后)预测, 09:10 验证上一交易日预测。"""
    if os.environ.get("DISABLE_SCHEDULER") == "1":
        return
    try:
        from apscheduler.schedulers.background import BackgroundScheduler
        sched = BackgroundScheduler(timezone="Asia/Shanghai")
        sched.add_job(lambda: _run_async("predict", lambda: _do_all()),
                      "cron", day_of_week="mon-fri", hour=15, minute=35)
        sched.add_job(lambda: _run_async("verify", run_verification),
                      "cron", day_of_week="mon-fri", hour=9, minute=10)
        sched.start()
    except Exception as e:  # 调度器不可用时不阻塞 Web 服务
        print(f"[scheduler] 未启动: {e}")


_start_scheduler()


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "5000")), debug=False)
