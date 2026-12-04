# -*- coding: utf-8 -*-
"""每日任务入口：预测 + 验证，并把结果落盘到 data/market.json。

由 GitHub Actions 在交易日收盘后自动调用，无需人工运行：
    python run_daily.py
"""
from market import run_daily, compute_stats, _load


def main():
    res = run_daily()
    store = _load()
    stats = compute_stats(store.get("records", []))

    print(f"[预测] 新增 {len(res['predicted'])} 条")
    for r in res["predicted"]:
        print(f"  {r['date']} {r['name']} 收{r['close']} -> {r['direction']}(信心{r['confidence']}%)")
    print(f"[验证] 本次验证 {res['verified']} 条")
    print(f"[统计] 已预测 {stats['predictions']} 条, 已验证 {stats['samples']} 条, "
          f"方向命中率 {stats['hit_rate']}%, 平均次日涨跌 {stats['avg_next_chg']}%")


if __name__ == "__main__":
    main()
