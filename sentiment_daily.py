# -*- coding: utf-8 -*-
"""每日市场舆情落盘（仅展示，不进入任何选股/验证逻辑）。

数据：东方财富个股人气榜前 50（公开接口），并补齐名称/现价/当日涨幅。
输出：data/sentiment/<日期>.json，由 GitHub Actions 每个交易日提交回仓库，
      网页（Render）只读，不在运行时访问行情接口。

与昨日落盘文件对比可得到排名变化、新上榜/掉榜，因此攒够样本后可做"人气榜因子"回测。
"""
import glob
import json
import os
import time
from datetime import datetime

import curl_cffi.requests as curl_requests

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SENT_DIR = os.path.join(BASE_DIR, "data", "sentiment")

TOP_N = 50
HOT_API = "https://emappdata.eastmoney.com/stockrank/getAllCurrentList"
QUOTE_HOSTS = ["82.push2.eastmoney.com", "push2delay.eastmoney.com"]
QUOTE_FIELDS = "f12,f13,f14,f2,f3"

_session = curl_requests.Session(impersonate="chrome")


def fetch_hot_rank(top=TOP_N):
    """东财个股人气榜，返回 [{code, market, rank}]。"""
    body = {"appId": "appId01", "globalId": "786e4c21-70dc-435a-93bb-38",
            "marketType": "", "pageNo": 1, "pageSize": max(top, 100)}
    r = _session.post(HOT_API, json=body, timeout=15,
                      headers={"Referer": "https://guba.eastmoney.com/",
                               "Content-Type": "application/json"})
    rows = (r.json() or {}).get("data") or []
    out = []
    for i, x in enumerate(rows[:top], 1):
        sc = str(x.get("sc") or "")
        if len(sc) < 8:
            continue
        out.append({"rank": i, "market": sc[:2], "code": sc[2:]})
    if not out:
        raise RuntimeError("人气榜返回为空")
    return out


def fetch_quotes(items):
    """按 secid 批量补齐名称/现价/涨幅。"""
    secids = ",".join(f"{'1' if it['market'] == 'SH' else '0'}.{it['code']}" for it in items)
    last = None
    for host in QUOTE_HOSTS:
        for _ in range(2):
            try:
                r = _session.get(f"https://{host}/api/qt/ulist.np/get",
                                 params={"fltt": 2, "invt": 2, "secids": secids,
                                         "fields": QUOTE_FIELDS}, timeout=12)
                diff = ((r.json() or {}).get("data") or {}).get("diff") or []
                if diff:
                    return {str(x.get("f12")): x for x in diff}
            except Exception as e:
                last = e
                time.sleep(0.4)
    print(f"  ! 行情补齐失败，仅保留代码/排名: {str(last)[:80]}")
    return {}


def prev_file(today_path):
    files = sorted(glob.glob(os.path.join(SENT_DIR, "*.json")))
    files = [f for f in files if os.path.abspath(f) != os.path.abspath(today_path)]
    return files[-1] if files else None


def build():
    today = datetime.now().strftime("%Y-%m-%d")
    path = os.path.join(SENT_DIR, f"{today}.json")
    hot = fetch_hot_rank()
    quotes = fetch_quotes(hot)

    prev_path = prev_file(path)
    prev_rank = {}
    prev_date = None
    if prev_path:
        try:
            with open(prev_path, "r", encoding="utf-8") as f:
                prev = json.load(f)
            prev_date = prev.get("date")
            prev_rank = {x["code"]: x["rank"] for x in prev.get("items") or []}
        except Exception:
            prev_rank = {}

    items = []
    for it in hot:
        q = quotes.get(it["code"]) or {}
        code = it["code"]
        items.append({
            "rank": it["rank"],
            "code": code,
            "name": q.get("f14") or "",
            "price": q.get("f2") if isinstance(q.get("f2"), (int, float)) else None,
            "chg_pct": q.get("f3") if isinstance(q.get("f3"), (int, float)) else None,
            "rank_prev": prev_rank.get(code),
            "rank_delta": (prev_rank[code] - it["rank"]) if code in prev_rank else None,
            "is_new": bool(prev_rank) and code not in prev_rank,
        })

    up = [x for x in items if isinstance(x["chg_pct"], (int, float))]
    chg = [x["chg_pct"] for x in up]
    payload = {
        "date": today,
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "prev_date": prev_date,
        "source": "东方财富个股人气榜（emappdata.eastmoney.com）",
        "note": "舆情热度仅供展示，未进入选股与验证逻辑",
        "summary": {
            "n": len(items),
            "with_quote": len(chg),
            "up": sum(1 for c in chg if c > 0),
            "down": sum(1 for c in chg if c < 0),
            "avg_chg_pct": round(sum(chg) / len(chg), 2) if chg else None,
            "new_entries": sum(1 for x in items if x["is_new"]),
        },
        "items": items,
    }
    os.makedirs(SENT_DIR, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=1)
    return path, payload


if __name__ == "__main__":
    try:
        p, d = build()
    except Exception as e:
        raise SystemExit(f"舆情抓取失败: {e}")
    s = d["summary"]
    print(f"已写入 {p}")
    print(f"  前 {s['n']} 名，有行情 {s['with_quote']} 只，上涨 {s['up']} / 下跌 {s['down']}，"
          f"均涨幅 {s['avg_chg_pct']}%，新上榜 {s['new_entries']}")
