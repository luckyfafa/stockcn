# -*- coding: utf-8 -*-
"""美股次日看涨预测（定时任务用，无需 Futu OpenD）。

与 stock_predict_us.py 的差别只在取数层：
- stock_predict_us.py 走本地 Futu OpenD（127.0.0.1:11111），只能在装了 OpenD 的机器上跑；
- 本脚本走东方财富公开行情接口（secid 105/106/107 + 日K），可在 GitHub Actions / Render 上跑。

指标、评分、入场/目标/止损口径与 stock_predict_us.py 保持一致，
输出同一份 predictions/us_<基准交易日>.json，供网页只读展示。

用法: python us_daily.py
"""
import os
import json
import time
from datetime import datetime

import pandas as pd
import curl_cffi.requests as curl_requests

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PRED_DIR = os.path.join(BASE_DIR, "predictions")
DATA_DIR = os.path.join(BASE_DIR, "data")
SECID_CACHE = os.path.join(DATA_DIR, "us_secid.json")

# 过滤/推荐参数（与 stock_predict_us.py 对齐）
MIN_PRICE = 5.0
TOP_GAINERS = 200
CANDIDATES_PER_BUCKET = 12
TOP_PER_BUCKET = 4
MIN_SCORE = 10
PRICE_BUCKETS = [("<$50", 0, 50), ("$50-$100", 50, 100),
                 ("$100-$200", 100, 200), (">$200", 200, 10 ** 9)]

# 观察池：成交活跃、覆盖各价位档的美股
UNIVERSE = [
    "AAPL", "MSFT", "NVDA", "AMZN", "GOOGL", "META", "AVGO", "TSLA", "AMD", "NFLX",
    "CRM", "ORCL", "ADBE", "CSCO", "QCOM", "MU", "INTC", "TXN", "AMAT", "LRCX",
    "KLAC", "ASML", "TSM", "ARM", "SMCI", "DELL", "HPQ", "NTAP", "STX", "WDC",
    "SNPS", "CDNS", "ANET", "NOW", "PANW", "ZS", "NET", "DDOG", "MDB", "SNOW",
    "PLTR", "CRWV", "IREN", "SAIL", "DOCN", "FTAI", "TLN", "CEG", "VST", "NRG",
    "PI", "SHOP", "UBER", "ABNB", "COIN", "MSTR", "HOOD", "SOFI", "RBLX", "U",
    "BABA", "JD", "PDD", "NIO", "LI", "XPEV", "BIDU", "TCEHY", "SE", "GRAB",
    "JPM", "BAC", "GS", "MS", "C", "WFC", "SCHW", "V", "MA", "PYPL",
    "XOM", "CVX", "OXY", "SLB", "FCX", "NEM", "AA", "CLF", "X", "CAT",
    "BA", "GE", "LMT", "RTX", "UNH", "LLY", "PFE", "MRK", "ABBV", "MRNA",
    "KO", "PEP", "MCD", "SBUX", "NKE", "DIS", "WMT", "COST", "TGT", "HD",
]

# 取数保护：单请求超时、总时限、连续失败阈值
REQUEST_TIMEOUT = 8
TOTAL_DEADLINE = 300        # 秒；超过则用已取到的数据出结果或直接失败
MAX_CONSECUTIVE_FAIL = 8

_session = curl_requests.Session(impersonate="chrome")
_COLS = ["日期", "开盘", "收盘", "最高", "最低", "成交量"]


def _norm(df):
    for c in ("开盘", "收盘", "最高", "最低", "成交量"):
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df = df.dropna(subset=["收盘", "最高", "最低"])
    df["日期"] = df["日期"].astype(str).str[:10]
    return df[_COLS].reset_index(drop=True)


# ---------------- 取数源 ----------------
def _from_eastmoney(ticker, cache):
    url = "https://push2his.eastmoney.com/api/qt/stock/kline/get"
    prefixes = [cache.get(ticker)] if cache.get(ticker) else ["105", "106", "107"]
    err = None
    for pref in prefixes:
        params = {
            "secid": f"{pref}.{ticker}",
            "fields1": "f1,f2,f3,f4,f5,f6",
            "fields2": "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61",
            "klt": 101, "fqt": 1,
            "beg": (datetime.now().replace(year=datetime.now().year - 1)).strftime("%Y%m%d"),
            "end": datetime.now().strftime("%Y%m%d"),
        }
        try:
            data = _session.get(url, params=params, timeout=REQUEST_TIMEOUT).json().get("data") or {}
            klines = data.get("klines") or []
            if not klines:
                continue
            cache[ticker] = pref
            raw = pd.DataFrame([x.split(",") for x in klines],
                               columns=["日期", "开盘", "收盘", "最高", "最低", "成交量"])
            return _norm(raw)
        except Exception as e:
            err = e
    if err is not None:
        raise err
    return None


def _from_stooq(ticker):
    url = f"https://stooq.com/q/d/l/?s={ticker.lower()}.us&i=d"
    txt = _session.get(url, timeout=REQUEST_TIMEOUT).text
    if not txt.startswith("Date,"):
        return None
    from io import StringIO
    raw = pd.read_csv(StringIO(txt))
    raw = raw.rename(columns={"Date": "日期", "Open": "开盘", "Close": "收盘",
                              "High": "最高", "Low": "最低", "Volume": "成交量"})
    return _norm(raw)


def _from_yahoo(ticker):
    url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{ticker}"
           "?range=1y&interval=1d")
    data = _session.get(url, timeout=REQUEST_TIMEOUT).json()["chart"]["result"][0]
    ts = data["timestamp"]
    q = data["indicators"]["quote"][0]
    raw = pd.DataFrame({"日期": [datetime.utcfromtimestamp(t).strftime("%Y-%m-%d") for t in ts],
                        "开盘": q["open"], "收盘": q["close"], "最高": q["high"],
                        "最低": q["low"], "成交量": q["volume"]})
    return _norm(raw)


SOURCES = {"eastmoney": _from_eastmoney, "stooq": _from_stooq, "yahoo": _from_yahoo}


def pick_source(cache):
    """用一个标的探测可用数据源，避免 100 多只全量重试。"""
    for name in ("eastmoney", "stooq", "yahoo"):
        fn = SOURCES[name]
        try:
            df = fn("AAPL", cache) if name == "eastmoney" else fn("AAPL")
            if df is not None and len(df) >= 20:
                print(f"数据源: {name}")
                return name
        except Exception as e:
            print(f"数据源 {name} 不可用: {str(e)[:60]}")
    return None


def fetch_all(cache):
    name = pick_source(cache)
    if name is None:
        raise SystemExit("三个行情源（东方财富/stooq/yahoo）均不可用，本次不产出预测")
    fn = SOURCES[name]
    bars, fails, t0 = {}, 0, time.time()
    for i, tk in enumerate(UNIVERSE, 1):
        if time.time() - t0 > TOTAL_DEADLINE:
            print(f"  ! 超过总时限 {TOTAL_DEADLINE}s，用已取到的 {len(bars)} 只继续")
            break
        try:
            df = fn(tk, cache) if name == "eastmoney" else fn(tk)
        except Exception:
            df = None
        if df is not None and len(df) >= 20:
            bars[tk] = df
            fails = 0
        else:
            fails += 1
            if fails >= MAX_CONSECUTIVE_FAIL:
                print(f"  ! 连续 {fails} 只取数失败，判定接口不可用，提前结束")
                break
        if i % 20 == 0:
            print(f"  取数 {i}/{len(UNIVERSE)}，成功 {len(bars)}")
        time.sleep(0.1)
    return bars, name


def _load_cache():
    if os.path.exists(SECID_CACHE):
        try:
            with open(SECID_CACHE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {}


def _save_cache(cache):
    if not cache:
        return
    os.makedirs(DATA_DIR, exist_ok=True)
    with open(SECID_CACHE, "w", encoding="utf-8") as f:
        json.dump(cache, f, ensure_ascii=False, indent=2, sort_keys=True)


# ---------------- 技术指标（与 stock_predict_us.py 一致） ----------------
def calculate_rsi(data, period=14):
    delta = data["收盘"].diff(1)
    gain = delta.where(delta > 0, 0)
    loss = -delta.where(delta < 0, 0)
    rs = gain.rolling(period).mean() / loss.rolling(period).mean()
    rsi = 100 - (100 / (1 + rs))
    return rsi.iloc[-1] if len(rsi) > 0 else None


def calculate_macd(data):
    ema12 = data["收盘"].ewm(span=12, adjust=False).mean()
    ema26 = data["收盘"].ewm(span=26, adjust=False).mean()
    macd_line = ema12 - ema26
    signal_line = macd_line.ewm(span=9, adjust=False).mean()
    histogram = macd_line - signal_line
    return {"macd": macd_line.iloc[-1], "signal": signal_line.iloc[-1],
            "histogram": histogram.iloc[-1],
            "histogram_prev": histogram.iloc[-2] if len(histogram) > 1 else None}


def calculate_ma(data):
    ma5 = data["收盘"].rolling(5).mean()
    ma10 = data["收盘"].rolling(10).mean()
    ma20 = data["收盘"].rolling(20).mean()
    close = data["收盘"].iloc[-1]
    ma5_val, ma10_val, ma20_val = ma5.iloc[-1], ma10.iloc[-1], ma20.iloc[-1]
    ma20_slope = (ma20.iloc[-1] - ma20.iloc[-5]) / ma20.iloc[-5] * 100 if len(ma20) > 5 else 0
    return {"ma5": ma5_val, "ma10": ma10_val, "ma20": ma20_val, "close": close,
            "above_ma5": close > ma5_val, "above_ma10": close > ma10_val,
            "above_ma20": close > ma20_val,
            "ma5_above_ma10": ma5_val > ma10_val, "ma10_above_ma20": ma10_val > ma20_val,
            "ma20_slope": ma20_slope}


def calculate_bollinger(data):
    ma20 = data["收盘"].rolling(20).mean()
    std20 = data["收盘"].rolling(20).std()
    upper, lower = ma20 + 2 * std20, ma20 - 2 * std20
    close = data["收盘"].iloc[-1]
    width = upper.iloc[-1] - lower.iloc[-1]
    return {"close": close, "upper": upper.iloc[-1], "lower": lower.iloc[-1],
            "position": (close - lower.iloc[-1]) / width if width else None}


def calculate_kdj(data):
    low9 = data["最低"].rolling(9).min()
    high9 = data["最高"].rolling(9).max()
    rsv = (data["收盘"] - low9) / (high9 - low9) * 100
    k = rsv.ewm(alpha=1 / 3, adjust=False).mean()
    d = k.ewm(alpha=1 / 3, adjust=False).mean()
    return {"k": k.iloc[-1], "d": d.iloc[-1], "k_above_d": k.iloc[-1] > d.iloc[-1]}


def calculate_volume_ratio(data):
    if len(data) < 6:
        return 0
    avg_vol = data["成交量"].iloc[-6:-1].mean()
    return data["成交量"].iloc[-1] / avg_vol if avg_vol > 0 else 0


def calc_entry(data, current_price):
    ma = calculate_ma(data)
    if ma["ma5"]:
        return round(min(ma["ma5"], current_price * 0.98), 2)
    return round(current_price * 0.98, 2)


def calc_target(data, current_price):
    recent_high = data["最高"].iloc[-20:].max()
    bol = calculate_bollinger(data)
    return round(max(recent_high * 1.03, bol["upper"] or 0, current_price * 1.08), 2)


def calc_stop(data, current_price):
    ma = calculate_ma(data)
    if ma["ma20"]:
        return round(min(ma["ma20"], current_price * 0.95), 2)
    return round(current_price * 0.95, 2)


def evaluate(data, current_price):
    if data is None or len(data) < 20:
        return {"score": 0, "reasons": ["K线数据不足"], "entry": None, "target": None, "stop": None}
    score, reasons = 0, []
    rsi = calculate_rsi(data)
    if rsi and 30 < rsi < 70:
        score += 1
        reasons.append(f"RSI:{rsi:.1f}")
    macd = calculate_macd(data)
    if macd["macd"] and macd["signal"]:
        if macd["macd"] > macd["signal"]:
            score += 2
            reasons.append("MACD金叉")
        if macd["histogram"] and macd["histogram_prev"]:
            if macd["histogram"] > macd["histogram_prev"] > 0:
                score += 1
                reasons.append("MACD红柱放大")
    ma = calculate_ma(data)
    if ma["above_ma5"]:
        score += 1
        reasons.append("站上MA5")
    if ma["above_ma10"]:
        score += 1
        reasons.append("站上MA10")
    if ma["above_ma20"]:
        score += 1
        reasons.append("站上MA20")
    if ma["ma5_above_ma10"] and ma["ma10_above_ma20"]:
        score += 2
        reasons.append("均线多头")
    if ma["ma20_slope"] > 1:
        score += 1
        reasons.append(f"MA20向上:{ma['ma20_slope']:.1f}%")
    bol = calculate_bollinger(data)
    if bol["position"] and 0.3 < bol["position"] < 0.7:
        score += 1
        reasons.append(f"布林适中:{bol['position']:.2f}")
    kdj = calculate_kdj(data)
    if kdj["k_above_d"] and kdj["k"] < 80:
        score += 1
        reasons.append(f"KDJ金叉 K:{kdj['k']:.1f}")
    vr = calculate_volume_ratio(data)
    if vr >= 1:
        score += 1
        reasons.append(f"量能:{vr:.2f}x")
    row = data.iloc[-1]
    if row["收盘"] > row["开盘"]:
        rng = row["最高"] - row["最低"]
        if rng > 0 and abs(row["收盘"] - row["开盘"]) / rng > 0.5:
            score += 1
            reasons.append("阳线实体大")
    if current_price > data["最高"].iloc[-20:].max() * 0.95:
        score += 1
        reasons.append("近20日高位")

    entry, target, stop = calc_entry(data, current_price), calc_target(data, current_price), calc_stop(data, current_price)
    if stop >= entry:
        stop = round(entry * 0.97, 2)
    return {"score": score, "reasons": reasons, "entry": entry, "target": target, "stop": stop}


# ---------------- 主流程 ----------------
def main():
    print(f"美股次日看涨预测  {datetime.now().strftime('%Y-%m-%d %H:%M')}")
    cache = _load_cache()
    bars, source = fetch_all(cache)
    _save_cache(cache)
    if len(bars) < 10:
        raise SystemExit(f"美股行情只取到 {len(bars)} 只，不足以筛选，本次不产出预测")

    asof = pd.Series([df["日期"].iloc[-1] for df in bars.values()]).mode().iloc[0]
    rows = []
    for tk, df in bars.items():
        last = df.iloc[-1]
        prev_close = df["收盘"].iloc[-2]
        chg = (last["收盘"] / prev_close - 1) * 100
        rows.append({"ticker": tk, "price": float(last["收盘"]), "chg": chg})
    snap = pd.DataFrame(rows)
    snap = snap[(snap["price"] >= MIN_PRICE) & (snap["chg"] > 0)]
    gainers = snap.sort_values("chg", ascending=False).head(TOP_GAINERS)
    print(f"基准交易日 {asof}；上涨且价格≥${MIN_PRICE} 的标的 {len(gainers)} 只")
    if gainers.empty:
        raise SystemExit("当日没有上涨标的，不覆盖已有预测文件")

    calc = {}
    for _, row in gainers.iterrows():
        tk = row["ticker"]
        if tk not in calc:
            calc[tk] = evaluate(bars[tk], float(row["price"]))

    picks = []
    for bname, lo, hi in PRICE_BUCKETS:
        sub = gainers[(gainers["price"] >= lo) & (gainers["price"] < hi)].head(CANDIDATES_PER_BUCKET)
        recs = []
        for _, row in sub.iterrows():
            ev = calc.get(row["ticker"]) or {}
            if (ev.get("score") or 0) < MIN_SCORE or not ev.get("entry"):
                continue
            entry, target, stop = ev["entry"], ev["target"], ev["stop"]
            risk = entry - stop
            recs.append({
                "code": f"US.{row['ticker']}", "name": row["ticker"], "bucket": bname,
                "asof": str(bars[row["ticker"]]["日期"].iloc[-1]),
                "price": round(float(row["price"]), 2), "change_pct": round(float(row["chg"]), 2),
                "market_cap": None, "turnover_rate": None,
                "score": ev["score"], "entry": entry, "target": target, "stop": stop,
                "exp_ret": round((target - entry) / entry * 100, 2) if entry else 0,
                "risk_reward": round((target - entry) / risk, 2) if risk > 0 else 0,
                "reasons": ev["reasons"],
            })
        recs.sort(key=lambda x: (x["risk_reward"], x["score"], x["exp_ret"]), reverse=True)
        picks.extend(recs[:TOP_PER_BUCKET])
        print(f"  {bname}: 候选 {len(sub)} 只 → 推荐 {len(recs[:TOP_PER_BUCKET])} 只")

    if not picks:
        raise SystemExit("本次没有达到评分门槛的标的，不覆盖已有预测文件")

    os.makedirs(PRED_DIR, exist_ok=True)
    path = os.path.join(PRED_DIR, f"us_{asof}.json")
    payload = {
        "date": asof,
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "source": source,
        "tickers_ok": len(bars),
        "params": {"min_price": MIN_PRICE, "top_gainers": TOP_GAINERS,
                   "candidates_per_bucket": CANDIDATES_PER_BUCKET,
                   "top_per_bucket": TOP_PER_BUCKET, "min_score": MIN_SCORE},
        "picks": picks,
    }
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    print(f"已保存 {os.path.basename(path)}（{len(picks)} 只）")


if __name__ == "__main__":
    main()
