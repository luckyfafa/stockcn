import pandas as pd
import numpy as np
import curl_cffi.requests as curl_requests
from datetime import datetime, timedelta
import time

session = curl_requests.Session(impersonate="chrome")

def get_limit_up_threshold(symbol, name):
    if name.startswith('*ST') or name.startswith('ST'):
        return 5
    if symbol.startswith('30') or symbol.startswith('68'):
        return 20
    if symbol.startswith('8') or symbol.startswith('4'):
        return 30
    return 10

def get_top_stocks():
    print("正在获取A股实时数据...")
    
    url = "https://push2.eastmoney.com/api/qt/clist/get"
    params = {
        "pn": 1,
        "pz": 1000,
        "po": 1,
        "np": 1,
        "ut": "bd1d9ddb04089700cf9c27f6f7426281",
        "fltt": 2,
        "invt": 2,
        "fid": "f3",
        "fs": "m:0+t:6,m:0+t:80,m:1+t:2,m:1+t:23",
        "fields": "f1,f2,f3,f4,f5,f6,f7,f8,f9,f10,f12,f13,f14,f15,f16,f17,f18,f20,f21,f23,f24,f25,f26,f27,f28,f30,f31,f32,f33,f34,f35,f36,f37,f38,f39,f40,f41,f42,f43,f44,f45,f46,f47,f48,f49,f50,f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61,f62,f63,f64,f65,f66,f67,f68,f69,f70,f71,f72,f73,f74,f75,f76,f77,f78,f79,f80,f81,f82,f83,f84,f85,f86,f87,f88,f89,f90"
    }
    
    for _ in range(3):
        try:
            r = session.get(url, params=params)
            data = r.json()
            if data.get("data") and data["data"].get("diff"):
                break
        except Exception as e:
            print(f"尝试获取数据失败: {e}")
            time.sleep(2)
    else:
        raise Exception("获取数据失败，请检查网络连接")
    
    df = pd.DataFrame(data["data"]["diff"])
    df.columns = ["f1", "f2", "f3", "f4", "f5", "f6", "f7", "f8", "f9", "f10", 
                  "代码", "f13", "名称", "f15", "f16", "f17", "f18", "f20", "f21", 
                  "f23", "f24", "f25", "f26", "f27", "f28", "f30", "f31", "f32", 
                  "f33", "f34", "f35", "f36", "f37", "f38", "f39", "f40", "f41", 
                  "f42", "f43", "f44", "f45", "f46", "f47", "f48", "f49", "f50", 
                  "f51", "f52", "f53", "f54", "f55", "f56", "f57", "f58", "f59", 
                  "f60", "f61", "f62", "f63", "f64", "f65", "f66", "f67", "f68", 
                  "f69", "f70", "f71", "f72", "f73", "f74", "f75", "f76", "f77", 
                  "f78", "f79", "f80", "f81", "f82", "f83", "f84", "f85", "f86", 
                  "f87", "f88", "f89", "f90"]
    
    df['最新价'] = df['f2']
    df['涨跌幅'] = df['f3']
    df['成交量'] = df['f5']
    df['成交额'] = df['f6']
    df['换手率'] = df['f8']
    
    df = df[df['涨跌幅'] > 0]
    
    df['涨停阈值'] = df.apply(lambda row: get_limit_up_threshold(str(row['代码']), str(row['名称'])), axis=1)
    df = df[df['涨跌幅'] < df['涨停阈值'] * 0.98]
    
    df = df.sort_values(by='涨跌幅', ascending=False).head(100)
    
    return df[['代码', '名称', '最新价', '涨跌幅', '成交量', '成交额', '换手率']]

def get_stock_history(symbol):
    url = f"https://push2his.eastmoney.com/api/qt/stock/kline/get"
    params = {
        "secid": f"1.{symbol}" if symbol.startswith("6") else f"0.{symbol}",
        "fields1": "f1,f2,f3,f4,f5,f6,f7,f8,f9,f10,f11,f12,f13",
        "fields2": "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61",
        "klt": 101,
        "fqt": 1,
        "beg": (datetime.now()-timedelta(60)).strftime("%Y%m%d"),
        "end": datetime.now().strftime("%Y%m%d")
    }
    
    try:
        r = session.get(url, params=params)
        data = r.json()
        if not data.get("data"):
            return None
        
        kline_data = data["data"]["klines"]
        df = pd.DataFrame([line.split(",") for line in kline_data], 
                         columns=["日期", "开盘", "收盘", "最高", "最低", "成交量", "成交额", "振幅", "涨跌幅", "涨跌额", "换手率"])
        
        df['收盘'] = df['收盘'].astype(float)
        df['开盘'] = df['开盘'].astype(float)
        df['最高'] = df['最高'].astype(float)
        df['最低'] = df['最低'].astype(float)
        df['成交量'] = df['成交量'].astype(float)
        
        return df
    except Exception as e:
        print(f"获取历史数据失败 {symbol}: {e}")
        return None

def calculate_rsi(data, period=14):
    delta = data['收盘'].diff(1)
    gain = delta.where(delta > 0, 0)
    loss = -delta.where(delta < 0, 0)
    avg_gain = gain.rolling(window=period).mean()
    avg_loss = loss.rolling(window=period).mean()
    rs = avg_gain / avg_loss
    rsi = 100 - (100 / (1 + rs))
    return rsi.iloc[-1] if len(rsi) > 0 else None

def calculate_macd(data):
    ema12 = data['收盘'].ewm(span=12, adjust=False).mean()
    ema26 = data['收盘'].ewm(span=26, adjust=False).mean()
    macd_line = ema12 - ema26
    signal_line = macd_line.ewm(span=9, adjust=False).mean()
    histogram = macd_line - signal_line
    return {
        'macd': macd_line.iloc[-1] if len(macd_line) > 0 else None,
        'signal': signal_line.iloc[-1] if len(signal_line) > 0 else None,
        'histogram': histogram.iloc[-1] if len(histogram) > 0 else None,
        'histogram_prev': histogram.iloc[-2] if len(histogram) > 1 else None
    }

def calculate_ma(data):
    ma5 = data['收盘'].rolling(window=5).mean().iloc[-1] if len(data) >= 5 else None
    ma10 = data['收盘'].rolling(window=10).mean().iloc[-1] if len(data) >= 10 else None
    ma20 = data['收盘'].rolling(window=20).mean().iloc[-1] if len(data) >= 20 else None
    close = data['收盘'].iloc[-1] if len(data) > 0 else None
    return {
        'ma5': ma5,
        'ma10': ma10,
        'ma20': ma20,
        'close': close,
        'above_ma5': close > ma5 if close and ma5 else None,
        'above_ma10': close > ma10 if close and ma10 else None,
        'above_ma20': close > ma20 if close and ma20 else None
    }

def calculate_bollinger(data):
    ma20 = data['收盘'].rolling(window=20).mean()
    std20 = data['收盘'].rolling(window=20).std()
    upper = ma20 + 2 * std20
    lower = ma20 - 2 * std20
    close = data['收盘'].iloc[-1] if len(data) > 0 else None
    upper_val = upper.iloc[-1] if len(upper) > 0 else None
    lower_val = lower.iloc[-1] if len(lower) > 0 else None
    return {
        'close': close,
        'upper': upper_val,
        'lower': lower_val,
        'position': (close - lower_val) / (upper_val - lower_val) if upper_val and lower_val and upper_val != lower_val else None
    }

def calculate_entry_price(data, current_price):
    ma = calculate_ma(data)
    bollinger = calculate_bollinger(data)
    
    if ma['ma5']:
        entry_price = ma['ma5']
    elif bollinger['lower']:
        entry_price = bollinger['lower']
    else:
        entry_price = current_price * 0.98
    
    return round(entry_price, 2)

def calculate_target_price(data, current_price):
    ma = calculate_ma(data)
    bollinger = calculate_bollinger(data)
    
    recent_high = data['最高'].max() if len(data) > 0 else current_price
    avg_change = data['收盘'].pct_change().mean() if len(data) > 1 else 0
    
    target1 = current_price * (1 + avg_change * 2)
    target2 = bollinger['upper'] if bollinger['upper'] else current_price * 1.05
    target3 = recent_high * 1.02
    
    target_price = max(target1, target2, target3)
    
    return round(target_price, 2)

def evaluate_stock(symbol, current_price):
    data = get_stock_history(symbol)
    
    if data is None or len(data) < 10:
        return {'score': 0, 'reasons': ['数据不足'], 'entry_price': current_price, 'target_price': current_price}
    
    score = 0
    reasons = []
    
    rsi = calculate_rsi(data)
    if rsi and 20 < rsi < 75:
        score += 1
        reasons.append(f"RSI: {rsi:.1f}")
    
    macd = calculate_macd(data)
    if macd['macd'] and macd['signal']:
        if macd['macd'] > macd['signal']:
            score += 2
            reasons.append("MACD金叉")
        if macd['histogram'] and macd['histogram_prev']:
            if macd['histogram'] > macd['histogram_prev']:
                score += 1
                reasons.append("MACD红柱放大")
    
    ma = calculate_ma(data)
    if ma['above_ma5']:
        score += 1
        reasons.append("站在5日均线")
    if ma['above_ma10']:
        score += 1
        reasons.append("站在10日均线")
    if ma['above_ma20']:
        score += 2
        reasons.append("站在20日均线")
    
    bollinger = calculate_bollinger(data)
    if bollinger['position'] and bollinger['position'] > 0:
        score += 1
        reasons.append(f"布林带位置: {bollinger['position']:.2f}")
    
    volume = data['成交量']
    if len(volume) > 5:
        avg_volume = volume.iloc[-6:-1].mean()
        today_volume = volume.iloc[-1]
        if today_volume > avg_volume:
            score += 1
            reasons.append(f"量能: {today_volume/avg_volume:.2f}倍")
    
    entry_price = calculate_entry_price(data, current_price)
    target_price = calculate_target_price(data, current_price)
    
    if score == 0:
        reasons.append("指标无明显信号")
    
    return {'score': score, 'reasons': reasons, 'entry_price': entry_price, 'target_price': target_price}

def main():
    print("获取涨幅前100且未涨停股票...")
    top_stocks = get_top_stocks()
    print(f"共获取 {len(top_stocks)} 只股票")
    
    results = []
    for idx, row in top_stocks.iterrows():
        symbol = row['代码']
        name = row['名称']
        current_price = row['最新价']
        change = row['涨跌幅']
        
        eval_result = evaluate_stock(symbol, current_price)
        
        if eval_result['score'] >= 3:
            entry_price = eval_result['entry_price']
            target_price = eval_result['target_price']
            expected_return = ((target_price - entry_price) / entry_price * 100) if entry_price > 0 else 0
            
            results.append({
                '代码': symbol,
                '名称': name,
                '收盘价': current_price,
                '涨幅': change,
                '换手率': row.get('换手率', 0),
                '评分': eval_result['score'],
                '推荐入手价': entry_price,
                '预期价格': target_price,
                '预期收益': expected_return,
                '理由': eval_result['reasons']
            })
        
        if (idx + 1) % 10 == 0:
            print(f"已分析 {idx + 1} 只股票，当前找到 {len(results)} 只潜力股")
    
    results = sorted(results, key=lambda x: (x['评分'], x['预期收益'], x['涨幅']), reverse=True)[:10]
    
    print("\n" + "="*90)
    print(f"预测第二天继续上涨的股票（TOP 10）  {datetime.now().strftime('%Y-%m-%d %H:%M')}")
    print("="*90)
    print(f"{'排名':<4} {'股票名称':<10} {'代码':<10} {'收盘价':>8} {'涨幅':>6} {'评分':>4} {'推荐价':>8} {'预期价':>8} {'预期收益':>8}")
    print("-"*90)
    
    if not results:
        print("\n暂无符合条件的股票")
    else:
        for i, stock in enumerate(results, 1):
            print(f"{i:<4} {stock['名称']:<10} {stock['代码']:<10} {stock['收盘价']:>8.2f} {stock['涨幅']:>6.2f}% {stock['评分']:>4}/10 {stock['推荐入手价']:>8.2f} {stock['预期价格']:>8.2f} {stock['预期收益']:>8.2f}%")
    
    print("\n" + "="*90)
    print("详细分析：")
    print("="*90)
    
    for i, stock in enumerate(results, 1):
        print(f"\n{i}. {stock['名称']} ({stock['代码']})")
        print(f"   收盘价: {stock['收盘价']:.2f}元")
        print(f"   涨幅: {stock['涨幅']:.2f}%")
        print(f"   换手率: {stock['换手率']:.2f}%")
        print(f"   评分: {stock['评分']}/10")
        print(f"   推荐入手价: {stock['推荐入手价']:.2f}元")
        print(f"   预期价格: {stock['预期价格']:.2f}元")
        print(f"   预期收益: {stock['预期收益']:.2f}%")
        print("   理由:")
        for reason in stock['理由']:
            print(f"         - {reason}")
    
    print("\n" + "="*90)
    print("风险提示：股票预测仅供参考，投资有风险，入市需谨慎！")
    print("="*90)

if __name__ == "__main__":
    main()