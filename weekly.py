# -*- coding: utf-8 -*-
"""周度选股：每周五收盘后筛选下周值得持有的 A 股。

策略思路（与日级别的区别）：
- 看周线趋势（周 MACD / 周均线多头排列 / 周 RSI），过滤日线噪声
- 持仓周期：5 个交易日（一周）
- 止损：入场价 -8%（周级别波动更大，避免被洗出）
- 目标：周线压力位 / 前高，预期收益 > 8% 才入选

数据：东方财富公开行情接口。
落盘：data/weekly.json（每周选股 + 下周验证结果）。
"""
import os
import json
from datetime import datetime, timedelta

import pandas as pd
import curl_cffi.requests as curl_requests

from stock_predict import (
    get_top_stocks, get_stock_history,
    calculate_rsi, calculate_macd, calculate_ma, calculate_bollinger,
)

BASE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE, "data")
STORE = os.path.join(DATA_DIR, "weekly.json")

# 选股参数
CANDIDATE_COUNT = 60      # 从涨幅榜取前 N 只做评分
MIN_SCORE = 5             # 入选最低评分（周级别满分约 12）
TOP_PICKS = 10            # 每周推荐数量
HOLD_DAYS = 5             # 持仓交易日数
STOP_PCT = 0.08           # 止损 8%
MIN_EXPECTED = 8.0        # 最低预期收益 %

_session = curl_requests.Session(impersonate="chrome")


# ---------------- 行情 ----------------
def get_weekly_kline(symbol, weeks=60):
    """获取周K线。"""
    secid = f"1.{symbol}" if symbol.startswith("6") else f"0.{symbol}"
    url = "https://push2his.eastmoney.com/api/qt/stock/kline/get"
    params = {
        "secid": secid,
        "fields1": "f1,f2,f3,f4,f5,f6",
        "fields2": "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61",
        "klt": 102,          # 102 = 周K
        "fqt": 1,
        "beg": (datetime.now() - timedelta(days=weeks * 7 + 30)).strftime("%Y%m%d"),
        "end": datetime.now().strftime("%Y%m%d"),
    }
    for _ in range(3):
        try:
            r = _session.get(url, params=params)
            data = r.json()
            if data.get("data") and data["data"].get("klines"):
                break
        except Exception:
            pass
    else:
        return None

    df = pd.DataFrame(
        [x.split(",") for x in data["data"]["klines"]],
        columns=["日期", "开盘", "收盘", "最高", "最低", "成交量", "成交额",
                 "振幅", "涨跌幅", "涨跌额", "换手率"],
    )
    for c in ["开盘", "收盘", "最高", "最低", "成交量"]:
        df[c] = df[c].astype(float)
    return df


# ---------------- 周线分析 ----------------
def analyze_weekly(symbol, current_price):
    """基于周线 + 日线综合评分，返回 score / entry / target / reasons。"""
    wk = get_weekly_kline(symbol)
    if wk is None or len(wk) < 12:
        return None
    dk = get_stock_history(symbol)
    if dk is None or len(dk) < 20:
        return None

    score = 0
    reasons = []

    # 1) 周 MACD 多头
    wmacd = calculate_macd(wk)
    if wmacd["macd"] is not None and wmacd["signal"] is not None:
        if wmacd["macd"] > wmacd["signal"]:
            score += 3
            reasons.append("周MACD金叉")
        else:
            score -= 2
            reasons.append("周MACD死叉")
        if wmacd["histogram"] is not None and wmacd["histogram_prev"] is not None:
            if wmacd["histogram"] > wmacd["histogram_prev"]:
                score += 1
                reasons.append("周MACD红柱放大")

    # 2) 周均线多头排列 (MA5 > MA10 > MA20)
    wma = calculate_ma(wk)
    if all(wma[k] is not None for k in ("ma5", "ma10", "ma20")):
        if wma["ma5"] > wma["ma10"] > wma["ma20"]:
            score += 3
            reasons.append("周均线多头排列")
        elif wma["ma5"] < wma["ma10"] < wma["ma20"]:
            score -= 2
            reasons.append("周均线空头排列")
        if wma["above_ma20"]:
            score += 1
            reasons.append("站上20周线")

    # 3) 周 RSI 健康区间 (40-70)
    wrsi = calculate_rsi(wk)
    if wrsi is not None:
        if 40 < wrsi < 70:
            score += 2
            reasons.append(f"周RSI健康 {wrsi:.0f}")
        elif wrsi >= 75:
            score -= 1
            reasons.append(f"周RSI超买 {wrsi:.0f}")
        elif wrsi < 35:
            score += 1
            reasons.append(f"周RSI超卖 {wrsi:.0f}")

    # 4) 日线配合：站上20日线 + 日MACD多头
    dma = calculate_ma(dk)
    if dma["above_ma20"]:
        score += 1
        reasons.append("日站上20日线")
    dmacd = calculate_macd(dk)
    if dmacd["macd"] is not None and dmacd["signal"] is not None and dmacd["macd"] > dmacd["signal"]:
        score += 1
        reasons.append("日MACD多头")

    # 5) 周量能：本周量 > 5周均量
    if len(wk) >= 6:
        avg_vol = wk["成交量"].iloc[-6:-1].mean()
        cur_vol = wk["成交量"].iloc[-1]
        if cur_vol > avg_vol:
            score += 1
            reasons.append(f"周放量 {cur_vol/avg_vol:.1f}倍")

    # 过滤：现价偏离周MA5超过15%，短期暴涨超买，不推荐
    if wma["ma5"] and current_price > wma["ma5"] * 1.15:
        return None

    # 入场价：周MA5，但限制在现价的 93%~99% 之间，避免等不到成交
    if wma["ma5"]:
        entry = max(wma["ma5"], current_price * 0.93)
    else:
        entry = current_price * 0.97
    entry = min(entry, current_price * 0.99)
    entry = round(entry, 2)

    # 目标价：周布林上轨 / 前高 * 1.02，取较高者
    wboll = calculate_bollinger(wk)
    recent_high = wk["最高"].tail(10).max()
    targets = []
    if wboll["upper"]:
        targets.append(wboll["upper"])
    targets.append(recent_high * 1.02)
    target = max(targets)

    # 目标价必须高于现价，否则说明已超买，不推荐
    if target <= current_price:
        return None
    # 目标价上限：不超过现价 * 1.30（周级别 30%）
    target = min(target, current_price * 1.30)
    target = round(target, 2)

    expected = round((target - entry) / entry * 100, 2)

    return {
        "score": score,
        "reasons": reasons,
        "entry": entry,
        "target": target,
        "stop": round(entry * (1 - STOP_PCT), 2),
        "expected_return": expected,
    }


# ---------------- 存储 ----------------
def _load():
    if not os.path.exists(STORE):
        return {"batches": []}
    try:
        with open(STORE, "r", encoding="utf-8") as f:
            data = json.load(f)
        data.setdefault("batches", [])
        return data
    except Exception:
        return {"batches": []}


def _save(store):
    os.makedirs(DATA_DIR, exist_ok=True)
    tmp = STORE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(store, f, ensure_ascii=False, indent=2)
    os.replace(tmp, STORE)


def _week_label(date_str=None):
    """返回形如 2026-W49 的周标签。"""
    d = datetime.strptime(date_str, "%Y-%m-%d") if date_str else datetime.now()
    iso = d.isocalendar()
    return f"{iso[0]}-W{iso[1]:02d}"


# ---------------- 选股 ----------------
def screen_weekly(force=False):
    """每周选股。若本周已有批次则跳过（force=True 可重跑）。"""
    week = _week_label()
    store = _load()
    if not force and any(b["week"] == week for b in store["batches"]):
        return {"skipped": True, "week": week}

    print(f"[周选股] 开始筛选第 {week} 周候选股...")
    top = get_top_stocks()
    candidates = top.head(CANDIDATE_COUNT)

    picks = []
    for i, (_, row) in enumerate(candidates.iterrows(), 1):
        if i % 10 == 0:
            print(f"  分析中 {i}/{len(candidates)} ...")
        try:
            res = analyze_weekly(str(row["代码"]), float(row["最新价"]))
        except Exception:
            continue
        if not res or res["score"] < MIN_SCORE or res["expected_return"] < MIN_EXPECTED:
            continue
        picks.append({
            "code": str(row["代码"]),
            "name": str(row["名称"]),
            "price": round(float(row["最新价"]), 2),
            "chg_pct": round(float(row["涨跌幅"]), 2),
            "turnover": round(float(row.get("换手率", 0) or 0), 2),
            "score": res["score"],
            "entry": res["entry"],
            "target": res["target"],
            "stop": res["stop"],
            "expected_return": res["expected_return"],
            "reasons": res["reasons"],
            # 验证字段，下周填充
            "exit_date": None, "exit_price": None, "exit_reason": None,
            "realized_ret_pct": None,
        })

    picks.sort(key=lambda x: (x["score"], x["expected_return"]), reverse=True)
    picks = picks[:TOP_PICKS]

    today = datetime.now().strftime("%Y-%m-%d")
    store["batches"] = [b for b in store["batches"] if b["week"] != week]
    store["batches"].append({
        "week": week,
        "date": today,
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "picks": picks,
    })
    store["batches"].sort(key=lambda b: b["week"], reverse=True)
    _save(store)
    print(f"[周选股] 第 {week} 周完成，入选 {len(picks)} 只")
    return {"skipped": False, "week": week, "count": len(picks)}


# ---------------- 验证 ----------------
def verify_batches():
    """验证所有未验证批次：取入场后 5 个交易日的真实行情判定止盈/止损/到期。

    窗口内盘中最高价触及目标价即达标；若当时尚未成交，记为「止盈(未成交)」。
    窗口未走满 5 个交易日时不下终局结论，留待下次重判。
    """
    store = _load()
    verified = 0
    for batch in store["batches"]:
        for p in batch["picks"]:
            if p.get("exit_reason"):
                continue
            df = get_stock_history(p["code"])
            if df is None:
                continue
            after = df[df["日期"] > batch["date"]].reset_index(drop=True)
            if len(after) < 1:
                continue

            entry = p["entry"]
            target = p["target"]
            stop = p["stop"]

            filled_idx = None
            for i in range(min(HOLD_DAYS + 2, len(after))):
                bar = after.iloc[i]
                if filled_idx is None and float(bar["最低"]) <= entry:
                    filled_idx = i
                if filled_idx is not None:
                    if float(bar["最低"]) <= stop:
                        p["exit_date"] = str(bar["日期"])
                        p["exit_price"] = stop
                        p["exit_reason"] = "止损"
                        break
                    if float(bar["最高"]) >= target:
                        p["exit_date"] = str(bar["日期"])
                        p["exit_price"] = target
                        p["exit_reason"] = "止盈"
                        break
                elif float(bar["最高"]) >= target:
                    # 未成交但盘中已触及目标价：单独归类，不计入成交胜率
                    p["exit_date"] = str(bar["日期"])
                    p["exit_price"] = target
                    p["exit_reason"] = "止盈(未成交)"
                    break

            if not p.get("exit_reason"):
                # 窗口未走满 5 个交易日，暂不落终局结论，留待下次重判
                if len(after) < HOLD_DAYS:
                    continue
                if filled_idx is None:
                    # 窗口内未到入场价，未成交
                    p["exit_reason"] = "未入场"
                else:
                    last = after.iloc[min(HOLD_DAYS, len(after)) - 1]
                    p["exit_date"] = str(last["日期"])
                    p["exit_price"] = round(float(last["收盘"]), 2)
                    p["exit_reason"] = "持有到期"

            if p["exit_reason"] in ("止盈", "止损", "持有到期"):
                p["realized_ret_pct"] = round((p["exit_price"] - entry) / entry * 100, 2)
            verified += 1

    _save(store)
    return verified


# ---------------- 统计 ----------------
def compute_stats(batches):
    all_picks = [p for b in batches for p in b["picks"]]
    traded = [p for p in all_picks if p.get("exit_reason") in ("止盈", "止损", "持有到期")]
    untraded_hits = [p for p in all_picks if p.get("exit_reason") == "止盈(未成交)"]
    untraded = [p for p in all_picks if p.get("exit_reason") == "未入场"]
    finalized = traded + untraded_hits + untraded
    realized = [p["realized_ret_pct"] for p in traded if p.get("realized_ret_pct") is not None]
    wins = [p for p in traded if p["exit_reason"] == "止盈"]
    reached = len(wins) + len(untraded_hits)
    return {
        "weeks": len(batches),
        "total_picks": len(all_picks),
        "judged": len(traded),
        "wins": len(wins),
        "win_rate": round(len(wins) / len(traded) * 100, 1) if traded else 0,
        "untraded_hits": len(untraded_hits),
        "untraded": len(untraded),
        "finalized": len(finalized),
        "hit_rate_incl_untraded": round(reached / len(finalized) * 100, 1) if finalized else 0,
        "avg_realized": round(sum(realized) / len(realized), 2) if realized else 0,
        "best": round(max(realized), 2) if realized else 0,
        "worst": round(min(realized), 2) if realized else 0,
    }


# ---------------- 入口 ----------------
def run_weekly():
    res = screen_weekly()
    done = verify_batches()
    return {"screen": res, "verified": done}


if __name__ == "__main__":
    r = run_weekly()
    print(r)
