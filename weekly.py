# -*- coding: utf-8 -*-
"""周度选股：每周五收盘后筛选下周值得持有的 A 股。

策略（2026-12 改版，依据 286 周回放）：
- 候选池：当日回调（跌幅居前）且周线未破位的票，而不是当日涨幅榜（追高在 5 日尺度上是负 alpha）
- 硬过滤：周 RSI > 70 剔除；现价偏离周 MA20 > 10% 剔除；现价跌破周 MA20 剔除；
  **当日必须「放量回调」（成交量 ≥ 前 5 日均量）**——回放中这一条把每选股期望从 -0.148% 抬到 +0.096%（配对 t=3.0）
- 票池剔除 ST / 退市整理股，与回测口径一致
- 打分只保留有信息量的项：周 MACD 方向 / 周 RSI 健康度 / 周量能 / 日线配合
  （原「周均线多头排列 +3、站上 20 周线 +1、日 MACD 多头 +1」已删除：回放显示为减分项）
- 目标价固定 +7%（原为周布林上轨/前高*1.02，上限现价*1.30，5 日内几乎不可达）
- 止损 8%，持仓 5 个交易日

记账口径（2026-12 改版）：
- 主指标 = 每选股期望（未成交按 0 计）+ 成交率 + 样本量 + 95% 置信区间（按周聚类 bootstrap）
- 「未成交」只在未成交时记录，不再把目标价写进 exit_price；是否曾触及目标价另存 target_touched
- 成交扫描窗口与到期结算统一为 HOLD_DAYS 根 K 线

数据：东方财富公开行情接口。
落盘：data/weekly.json（每周选股 + 下周验证结果）。
"""
import os
import json
import random
from datetime import datetime, timedelta

import pandas as pd
import curl_cffi.requests as curl_requests

from stock_predict import (
    get_stock_history,
    calculate_rsi, calculate_macd, calculate_ma,
)

BASE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE, "data")
STORE = os.path.join(DATA_DIR, "weekly.json")

# 选股参数
CANDIDATE_COUNT = 60      # 从跌幅榜取前 N 只做评分
MIN_SCORE = 7             # 入选最低评分（改版后满分 9；7 分 ≈ 要求周MACD金叉+RSI健康+至少一项日线/量能配合）
TOP_PICKS = 10            # 每周推荐数量
HOLD_DAYS = 5             # 持仓交易日数
STOP_PCT = 0.08           # 止损 8%
MIN_EXPECTED = 8.0        # 最低预期收益 %
TARGET_GAIN = 0.07        # 目标价固定 +7%（原需求区间 +6%~+8%）
MAX_WEEK_RSI = 70.0       # 周 RSI 高于此值直接剔除
MAX_DEV_MA20 = 0.10       # 现价偏离周 MA20 超过此比例直接剔除
DROP_MIN_PCT = -9.5       # 候选池跌幅下限（排除接近跌停）
DROP_MAX_PCT = -0.5       # 候选池跌幅上限（必须是回调）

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


def get_pullback_candidates(limit=CANDIDATE_COUNT):
    """当日回调候选池：按跌幅从大到小取前 N（替代原先的涨幅榜）。

    与原 get_top_stocks 一致：排除接近跌停/停牌（最新价 > 0、跌幅未到跌停线 98%）。
    """
    url = "https://push2.eastmoney.com/api/qt/clist/get"
    rows = []
    for pn in (1, 2, 3):
        params = {
            "pn": pn,
            "pz": 100,
            "po": 0,             # 0 = 按 f3 升序（跌幅榜）
            "np": 1,
            "ut": "bd1d9ddb04089700cf9c27f6f7426281",
            "fltt": 2,
            "invt": 2,
            "fid": "f3",
            "fs": "m:0+t:6,m:0+t:80,m:1+t:2,m:1+t:23",
            "fields": "f2,f3,f5,f6,f8,f12,f13,f14",
        }
        diff = None
        for _ in range(3):
            try:
                diff = (_session.get(url, params=params).json().get("data") or {}).get("diff")
                if diff:
                    break
            except Exception:
                pass
        if not diff:
            if rows:
                break
            raise Exception("获取跌幅榜失败，请检查网络连接")
        rows.extend(diff)
        df = pd.DataFrame(rows)
        df = df.rename(columns={"f12": "代码", "f13": "市场", "f14": "名称", "f2": "最新价",
                                "f3": "涨跌幅", "f5": "成交量", "f6": "成交额", "f8": "换手率"})
        for c in ("最新价", "涨跌幅"):
            df[c] = pd.to_numeric(df[c], errors="coerce")
        ok = df[(df["最新价"] > 0) & (df["涨跌幅"] >= DROP_MIN_PCT) & (df["涨跌幅"] <= DROP_MAX_PCT)]
        if len(ok) >= limit:
            break

    df = pd.DataFrame(rows).drop_duplicates(subset=["f12"])
    df = df.rename(columns={"f12": "代码", "f13": "市场", "f14": "名称", "f2": "最新价",
                            "f3": "涨跌幅", "f5": "成交量", "f6": "成交额", "f8": "换手率"})
    df["代码"] = df["代码"].astype(str)
    # 与回测票池保持一致：剔除 ST / 退市整理股（涨跌停 5%，规则口径不同）
    df = df[~df["名称"].astype(str).str.contains("ST|退", na=False)]
    for c in ("最新价", "涨跌幅", "换手率"):
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df = df[df["最新价"] > 0]
    df = df[(df["涨跌幅"] >= DROP_MIN_PCT) & (df["涨跌幅"] <= DROP_MAX_PCT)]
    df = df.sort_values(by="涨跌幅", ascending=True).head(limit)
    return df[["代码", "名称", "最新价", "涨跌幅", "成交量", "成交额", "换手率"]]


# ---------------- 周线分析 ----------------
def analyze_pullback(symbol, current_price):
    """周线未破位 + 当日回调的票，返回 score / entry / target / reasons；不合格返回 None。"""
    wk = get_weekly_kline(symbol)
    if wk is None or len(wk) < 20:
        return None
    dk = get_stock_history(symbol)
    if dk is None or len(dk) < 20:
        return None

    score = 0
    reasons = []

    wma = calculate_ma(wk)
    if wma["ma20"] is None:
        return None
    # 硬过滤 1：周线未破位（现价仍在 20 周线之上）
    if current_price < wma["ma20"]:
        return None
    # 硬过滤 2：现价偏离周 MA20 超过 10%（短期过热）
    if current_price > wma["ma20"] * (1 + MAX_DEV_MA20):
        return None

    # 1) 周 MACD 方向（保留：方向信息仍有区分度）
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

    # 2) 周 RSI：高于 70 直接剔除（原为只扣 1 分）
    wrsi = calculate_rsi(wk)
    if wrsi is not None:
        if wrsi > MAX_WEEK_RSI:
            return None
        if 40 < wrsi < MAX_WEEK_RSI:
            score += 2
            reasons.append(f"周RSI健康 {wrsi:.0f}")
        elif wrsi < 35:
            score += 1
            reasons.append(f"周RSI超卖 {wrsi:.0f}")

    # 3) 日线配合（不奖励“站上 20 日线”之外的趋势延伸）
    dma = calculate_ma(dk)
    if dma["above_ma20"]:
        score += 1
        reasons.append("日站上20日线")
    dmacd = calculate_macd(dk)
    if dmacd["macd"] is not None and dmacd["signal"] is not None and dmacd["macd"] > dmacd["signal"]:
        score += 1
        reasons.append("日MACD多头")

    # 硬过滤 3：当日「放量回调」（成交量 ≥ 前 5 日均量）。
    # 286 周回放：这一条把每选股期望从 -0.148% 抬到 +0.096%，周均 -0.283% → +0.097%（配对 t=3.0）；
    # 换手率区间过滤经检验无贡献，故不加。
    if len(dk) >= 6:
        v_prev5 = dk["成交量"].iloc[-6:-1].mean()
        v_today = dk["成交量"].iloc[-1]
        if not v_prev5 or v_prev5 <= 0:
            return None
        vr = v_today / v_prev5
        if vr < 1.0:
            return None
        reasons.append(f"放量回调 {vr:.1f}倍")

    # 4) 周量能：本周量 > 5周均量
    if len(wk) >= 6:
        avg_vol = wk["成交量"].iloc[-6:-1].mean()
        cur_vol = wk["成交量"].iloc[-1]
        if cur_vol > avg_vol:
            score += 1
            reasons.append(f"周放量 {cur_vol/avg_vol:.1f}倍")

    # 入场价：周MA5 与现价*0.93 取高者，但不超过现价*0.99（回踩型标的通常自然落在 *0.99）
    if wma["ma5"]:
        entry = max(wma["ma5"], current_price * 0.93)
    else:
        entry = current_price * 0.97
    entry = min(entry, current_price * 0.99)
    entry = round(entry, 2)

    # 目标价：固定 +7%
    target = round(current_price * (1 + TARGET_GAIN), 2)
    expected = round((target - entry) / entry * 100, 2)

    return {
        "score": score,
        "reasons": reasons,
        "entry": entry,
        "target": target,
        "stop": round(entry * (1 - STOP_PCT), 2),
        "expected_return": expected,
        "dev_ma20": round((current_price / wma["ma20"] - 1) * 100, 2),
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

    print(f"[周选股] 开始筛选第 {week} 周候选股（当日回调池）...")
    candidates = get_pullback_candidates(CANDIDATE_COUNT)

    picks = []
    for i, (_, row) in enumerate(candidates.iterrows(), 1):
        if i % 10 == 0:
            print(f"  分析中 {i}/{len(candidates)} ...")
        try:
            res = analyze_pullback(str(row["代码"]), float(row["最新价"]))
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
            "dev_ma20": res["dev_ma20"],
            "reasons": res["reasons"],
            # 验证字段，下周填充
            "exit_date": None, "exit_price": None, "exit_reason": None,
            "realized_ret_pct": None, "target_touched": None,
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
    print(f"[周选股] 第 {week} 周完成，入选 {len(picks)} 只 / 候选 {len(candidates)} 只")
    return {"skipped": False, "week": week, "count": len(picks), "candidates": len(candidates)}


# ---------------- 验证 ----------------
TRADED_REASONS = ("止盈", "止损", "持有到期")


def verify_batches():
    """验证所有未验证批次：用选股日之后真实行情判定止盈/止损/到期/未成交。

    - 成交扫描窗口与到期结算统一为 HOLD_DAYS 根 K 线（原来扫描 7 根、结算 5 根，口径不一致）
    - 未成交只记「未成交」，不写 exit_price；是否曾触及目标价另存 target_touched（仅信息，不参与胜率）
    - 窗口未走满 HOLD_DAYS 根时不下终局结论，留待下次重判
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

            entry, target, stop = p["entry"], p["target"], p["stop"]
            win = after.iloc[:HOLD_DAYS]

            filled_idx = None
            for i in range(len(win)):
                if float(win.iloc[i]["最低"]) <= entry:
                    filled_idx = i
                    break

            p["target_touched"] = bool((win["最高"] >= target).any())

            exit_reason = exit_price = exit_date = None
            if filled_idx is not None:
                for i in range(filled_idx, len(win)):
                    bar = win.iloc[i]
                    if float(bar["最低"]) <= stop:
                        exit_reason, exit_price, exit_date = "止损", stop, str(bar["日期"])
                        break
                    if float(bar["最高"]) >= target:
                        exit_reason, exit_price, exit_date = "止盈", target, str(bar["日期"])
                        break

            if exit_reason is None:
                # 窗口未走满，且尚未触发止盈/止损 → 留待下次重判
                if len(after) < HOLD_DAYS:
                    continue
                if filled_idx is None:
                    p["exit_reason"] = "未成交"
                    p["exit_price"] = None
                    p["realized_ret_pct"] = None
                    p["exit_date"] = None
                    p["note"] = "未成交；窗口内曾触及目标价" if p["target_touched"] else "未成交；窗口内未触及目标价"
                else:
                    last = win.iloc[HOLD_DAYS - 1]
                    p["exit_reason"] = "持有到期"
                    p["exit_price"] = round(float(last["收盘"]), 2)
                    p["exit_date"] = str(last["日期"])
                    p["realized_ret_pct"] = round((p["exit_price"] - entry) / entry * 100, 2)
                    p["note"] = ""
            else:
                p["exit_reason"] = exit_reason
                p["exit_price"] = exit_price
                p["exit_date"] = exit_date
                p["realized_ret_pct"] = round((exit_price - entry) / entry * 100, 2)
                p["note"] = ""
            verified += 1

    _save(store)
    return verified


# ---------------- 统计 ----------------
def _cluster_bootstrap_ci(clusters, iters=2000, seed=7):
    """按周聚类 bootstrap 求均值 95% 置信区间（同周 10 只高度相关，不能按单票独立算）。"""
    clusters = [c for c in clusters if c]
    if len(clusters) < 2:
        return (None, None)
    rnd = random.Random(seed)
    n = len(clusters)
    means = []
    for _ in range(iters):
        tot, cnt = 0.0, 0
        for _ in range(n):
            c = clusters[rnd.randrange(n)]
            tot += sum(c)
            cnt += len(c)
        if cnt:
            means.append(tot / cnt)
    means.sort()
    lo = means[int(0.025 * len(means))]
    hi = means[min(int(0.975 * len(means)), len(means) - 1)]
    return (round(lo, 2), round(hi, 2))


def compute_stats(batches):
    """主口径：每选股期望（未成交计 0）+ 成交率 + 样本量 + 95%CI。"""
    rows = []
    for b in batches:
        for p in b["picks"]:
            rows.append({"week": b["week"], "p": p})

    total = len(rows)
    filled, untraded, touch = [], [], []
    for r in rows:
        reason = r["p"].get("exit_reason")
        if reason in TRADED_REASONS and r["p"].get("realized_ret_pct") is not None:
            r["filled"] = True
            filled.append(r)
        elif reason:
            # 「未成交」以及历史遗留的「止盈(未成交)」都算买不到，不参与任何胜率
            r["filled"] = False
            untraded.append(r)
            if r["p"].get("target_touched") or reason == "止盈(未成交)":
                touch.append(r)

    finalized = filled + untraded
    wins = [r for r in filled if r["p"]["exit_reason"] == "止盈"]
    stops = [r for r in filled if r["p"]["exit_reason"] == "止损"]
    expiries = [r for r in filled if r["p"]["exit_reason"] == "持有到期"]

    # 每选股期望：已成交按实现收益，未成交按 0
    per_week = {}
    for r in finalized:
        v = r["p"]["realized_ret_pct"] if r["filled"] else 0.0
        per_week.setdefault(r["week"], []).append(float(v))
    all_vals = [v for vs in per_week.values() for v in vs]
    exp_all = round(sum(all_vals) / len(all_vals), 3) if all_vals else None
    ci = _cluster_bootstrap_ci([v for v in per_week.values()])

    realized = [r["p"]["realized_ret_pct"] for r in filled]

    def _avg(vals):
        return round(sum(vals) / len(vals), 2) if vals else None

    return {
        "weeks": len(batches),
        "total_picks": total,
        "finalized": len(finalized),
        # 成交
        "judged": len(filled),
        "fill_rate": round(len(filled) / len(finalized) * 100, 1) if finalized else 0,
        "wins": len(wins),
        "win_rate": round(len(wins) / len(filled) * 100, 1) if filled else 0,
        "stops": len(stops),
        "stop_rate": round(len(stops) / len(filled) * 100, 1) if filled else 0,
        "expiries": len(expiries),
        "expiry_rate": round(len(expiries) / len(filled) * 100, 1) if filled else 0,
        # 期望（未成交计 0）
        "expectancy_pct": exp_all,
        "expectancy_n": len(all_vals),
        "expectancy_ci95": list(ci) if ci[0] is not None else None,
        # 已成交的平均实现收益（必须带 n）
        "avg_realized": _avg(realized),
        "avg_realized_n": len(realized),
        "best": round(max(realized), 2) if realized else None,
        "worst": round(min(realized), 2) if realized else None,
        # 未成交（单独展示，不参与胜率/达标率）
        "untraded": len(untraded),
        "untraded_rate": round(len(untraded) / len(finalized) * 100, 1) if finalized else 0,
        "untraded_target_touch": len(touch),
        "untraded_target_touch_rate": round(len(touch) / len(untraded) * 100, 1) if untraded else None,
        # 全部选股曾触及目标价（仅信息）
        "target_touch_rate": round(len(touch) / len(finalized) * 100, 1) if finalized else None,
    }


# ---------------- 入口 ----------------
def run_weekly():
    res = screen_weekly()
    done = verify_batches()
    return {"screen": res, "verified": done}


if __name__ == "__main__":
    r = run_weekly()
    print(r)
