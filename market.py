# -*- coding: utf-8 -*-
"""沪深大盘次日方向预测与验证。

标的: 上证指数(1.000001)、深证成指(0.399001)。
数据源: 东方财富公开行情接口。
落盘: data/market.json（预测记录 + 次日验证结果），供网页读取。
"""
import os
import json
from datetime import datetime, timedelta

import pandas as pd
import curl_cffi.requests as curl_requests

from stock_predict import (
    calculate_rsi, calculate_macd, calculate_ma, calculate_bollinger,
)

BASE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE, "data")
STORE = os.path.join(DATA_DIR, "market.json")

INDEXES = [
    {"name": "上证指数", "secid": "1.000001"},
    {"name": "深证成指", "secid": "0.399001"},
]

_session = curl_requests.Session(impersonate="chrome")


# ---------------- 行情 ----------------
def get_index_kline(secid, days=200):
    """获取指数日K（含当日）。"""
    url = "https://push2his.eastmoney.com/api/qt/stock/kline/get"
    params = {
        "secid": secid,
        "fields1": "f1,f2,f3,f4,f5,f6,f7,f8,f9,f10,f11,f12,f13",
        "fields2": "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61",
        "klt": 101,
        "fqt": 1,
        "beg": (datetime.now() - timedelta(days=days)).strftime("%Y%m%d"),
        "end": datetime.now().strftime("%Y%m%d"),
    }
    data = None
    for _ in range(3):
        try:
            r = _session.get(url, params=params)
            data = r.json()
            if data.get("data") and data["data"].get("klines"):
                break
        except Exception:
            pass
    if not data or not data.get("data") or not data["data"].get("klines"):
        return None

    klines = data["data"]["klines"]
    df = pd.DataFrame(
        [x.split(",") for x in klines],
        columns=["日期", "开盘", "收盘", "最高", "最低", "成交量", "成交额",
                 "振幅", "涨跌幅", "涨跌额", "换手率"],
    )
    for c in ["开盘", "收盘", "最高", "最低", "成交量"]:
        df[c] = df[c].astype(float)
    return df


# ---------------- 分析 ----------------
def analyze(df):
    """基于技术指标给出次日方向倾向。返回 score / direction / confidence / reasons。"""
    score = 0
    reasons = []

    rsi = calculate_rsi(df)
    if rsi is not None:
        if rsi < 30:
            score += 2
            reasons.append(f"RSI超卖 {rsi:.1f}")
        elif rsi > 70:
            score -= 2
            reasons.append(f"RSI超买 {rsi:.1f}")
        else:
            reasons.append(f"RSI {rsi:.1f}")

    macd = calculate_macd(df)
    if macd["macd"] is not None and macd["signal"] is not None:
        if macd["macd"] > macd["signal"]:
            score += 2
            reasons.append("MACD多头(金叉)")
        else:
            score -= 2
            reasons.append("MACD空头(死叉)")
        if macd["histogram"] is not None and macd["histogram_prev"] is not None:
            if macd["histogram"] > macd["histogram_prev"]:
                score += 1
                reasons.append("MACD红柱放大")
            else:
                score -= 1
                reasons.append("MACD绿柱放大")

    ma = calculate_ma(df)
    for key, label, w in (("above_ma5", "5日线", 1), ("above_ma10", "10日线", 1), ("above_ma20", "20日线", 2)):
        if ma.get(key):
            score += w
            reasons.append(f"站上{label}")
        else:
            score -= w
            reasons.append(f"跌破{label}")

    boll = calculate_bollinger(df)
    if boll.get("position") is not None:
        if boll["position"] < 0.2:
            score += 1
            reasons.append("接近布林下轨")
        elif boll["position"] > 0.8:
            score -= 1
            reasons.append("接近布林上轨")

    if score >= 2:
        direction = "看涨"
    elif score <= -2:
        direction = "看跌"
    else:
        direction = "震荡"
    confidence = min(90, 50 + abs(score) * 8)
    return {"score": score, "direction": direction, "confidence": confidence, "reasons": reasons}


# ---------------- 存储 ----------------
def _load():
    if not os.path.exists(STORE):
        return {"records": []}
    try:
        with open(STORE, "r", encoding="utf-8") as f:
            data = json.load(f)
        data.setdefault("records", [])
        return data
    except Exception:
        return {"records": []}


def _save(store):
    os.makedirs(DATA_DIR, exist_ok=True)
    tmp = STORE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(store, f, ensure_ascii=False, indent=2)
    os.replace(tmp, STORE)


# ---------------- 预测 ----------------
def predict_today(force=False):
    """对每个指数，若最新交易日尚无预测记录则新增。返回新增记录列表。"""
    store = _load()
    added = []
    for idx in INDEXES:
        df = get_index_kline(idx["secid"])
        if df is None or len(df) < 30:
            continue
        date = str(df.iloc[-1]["日期"])
        existing = next((r for r in store["records"]
                         if r["date"] == date and r["name"] == idx["name"]), None)
        if existing and not force:
            continue

        a = analyze(df)
        rec = {
            "date": date,
            "name": idx["name"],
            "secid": idx["secid"],
            "close": round(float(df.iloc[-1]["收盘"]), 2),
            "chg_pct": round(float(df.iloc[-1]["涨跌幅"]), 2),
            "score": a["score"],
            "direction": a["direction"],
            "confidence": a["confidence"],
            "reasons": a["reasons"],
            "next_date": None,
            "next_close": None,
            "next_chg_pct": None,
            "actual": None,
            "hit": None,
        }
        if existing:
            existing.update(rec)
            added.append(existing)
        else:
            store["records"].append(rec)
            added.append(rec)

    store["records"].sort(key=lambda r: (r["date"], r["name"]))
    _save(store)
    return added


# ---------------- 验证 ----------------
def verify_pending():
    """为已有预测填充次日实际涨跌与命中结果。返回本次验证条数。"""
    store = _load()
    done = 0
    for r in store["records"]:
        if r.get("next_date"):
            continue
        df = get_index_kline(r["secid"])
        if df is None:
            continue
        after = df[df["日期"] > r["date"]]
        if after.empty:
            continue
        nb = after.iloc[0]
        r["next_date"] = str(nb["日期"])
        r["next_close"] = round(float(nb["收盘"]), 2)
        r["next_chg_pct"] = round((float(nb["收盘"]) / r["close"] - 1) * 100, 2)
        r["actual"] = "涨" if r["next_chg_pct"] > 0 else ("跌" if r["next_chg_pct"] < 0 else "平")
        if r["direction"] == "看涨":
            r["hit"] = r["actual"] == "涨"
        elif r["direction"] == "看跌":
            r["hit"] = r["actual"] == "跌"
        else:
            r["hit"] = None  # 震荡不下注，不计入命中率
        done += 1
    _save(store)
    return done


# ---------------- 统计 ----------------
def compute_stats(records):
    judged = [r for r in records if r.get("hit") is not None]
    changes = [r["next_chg_pct"] for r in records if r.get("next_chg_pct") is not None]
    by_index = []
    for idx in INDEXES:
        rs = [r for r in judged if r["name"] == idx["name"]]
        ss = [r for r in records if r["name"] == idx["name"] and r.get("next_chg_pct") is not None]
        by_index.append({
            "name": idx["name"],
            "samples": len(ss),
            "hit_rate": round(sum(1 for r in rs if r["hit"]) / len(rs) * 100, 1) if rs else 0,
            "avg_next_chg": round(sum(r["next_chg_pct"] for r in ss) / len(ss), 2) if ss else 0,
        })
    return {
        "predictions": len(records),
        "samples": len(changes),
        "hit_rate": round(sum(1 for r in judged if r["hit"]) / len(judged) * 100, 1) if judged else 0,
        "avg_next_chg": round(sum(changes) / len(changes), 2) if changes else 0,
        "by_index": by_index,
    }


# ---------------- 每日任务入口 ----------------
def run_daily():
    added = predict_today()
    done = verify_pending()
    return {"predicted": added, "verified": done}
