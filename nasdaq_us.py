# 미장 데이마켓(나스닥 23시간 거래의 야간 세션) 1분 시세 — 나스닥 공식 사이트(api.nasdaq.com)
# 2026-12-07(월) 11:00(한국)부터 나스닥이 평일 23시간 거래를 시작했는데, 야후 시세에는 이 시간(뉴욕 21:00~04:00)이 안 들어와요.
# 그래서 엔진이 이 시간에 매수가·매도가·손절가 도착, 가격 알림을 볼 때 나스닥 사이트의 1분 시세를 받아 덧붙여요.
#   - 주식: chart?assetclass=stocks&charttype=rs (가격 + 거래량) · ETF: chart?assetclass=etf (가격만)
#   - 1분마다 '가격'만 와서 시가·고가·저가는 그 가격으로 채워요
#   - 한 번에 몰아 부르면 막혀서 한 종목씩 차례로, 3번 연달아 실패하면 이번 실행은 그만 받아요
#   - 받지 못한 종목은 야후 시세(전날 애프터마켓까지)를 그대로 써요. 끄려면 GitHub 비밀값/환경변수 US_NIGHT=0
#   (공개 실행 기록에는 개수만 남겨요 · 종목 이름 X)

import os
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pandas as pd
import requests

ET = ZoneInfo("America/New_York")
URL = "https://api.nasdaq.com/api/quote/{sym}/chart"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
ON = os.environ.get("US_NIGHT", "1").strip() != "0"
START = datetime(2026, 12, 7, 2, 0, tzinfo=timezone.utc)      # 2026-12-06(일) 21:00 뉴욕
MAX_TICKERS = 30
_kind = {}                                                     # 티커 → 'stocks'/'etf' (한 번 맞힌 건 기억)
_cache = {}                                                    # 티커 → (받은 시각, 1분봉) · 같은 실행에서 가격 알림·도착 알림이 두 번 안 묻게


def night_open(rt, now):
    """지금이 나스닥 야간 세션(뉴욕 21:00~04:00)인가 — 이 세션은 다음 거래일 몫이라 그날이 거래일일 때만"""
    if now < START:
        return False
    t = now.astimezone(ET)
    m = t.hour * 60 + t.minute
    if m >= 1260:
        return bool(rt.session("us", now + timedelta(days=1)))
    if m < 240:
        return bool(rt.session("us", now))
    return False


def sym_of(t):
    t = (t or "").strip().upper()
    return t.replace("-", ".") if t and t.replace("-", "").replace(".", "").isalnum() and len(t) <= 8 else None


def _get(sym, kind):
    q = {"assetclass": kind}
    if kind == "stocks":
        q["charttype"] = "rs"
    r = requests.get(URL.format(sym=sym), params=q, timeout=8,
                     headers={"User-Agent": UA, "Accept": "application/json", "Referer": "https://www.nasdaq.com/"})
    if r.status_code != 200:
        return None
    try:
        j = r.json()
    except ValueError:
        return None
    rows = ((j or {}).get("data") or {}).get("chart") or []
    return rows if rows else None


def parse(rows, now):
    """나스닥 chart 점들 → 이번 야간 세션(뉴욕 21:00~04:00) 1분봉"""
    out = []
    for p in rows:
        try:
            wall = pd.Timestamp(int(p["x"]), unit="ms")               # 나스닥 x는 '뉴욕 시계 시각'을 UTC처럼 적은 값이에요
            ts = wall.tz_localize(ET, ambiguous=False, nonexistent="shift_forward").tz_convert("UTC")
            px = float(p["y"])
        except (KeyError, TypeError, ValueError):
            continue
        m = wall.hour * 60 + wall.minute
        if px <= 0 or not (m >= 1260 or m < 240) or pd.Timestamp(now) - ts > timedelta(hours=8) or ts > pd.Timestamp(now) + timedelta(minutes=5):
            continue
        out.append((ts, px, float(p.get("w") or 0)))
    if not out:
        return None
    df = pd.DataFrame(out, columns=["ts", "Close", "Volume"]).drop_duplicates("ts", keep="last").sort_values("ts").set_index("ts")
    res = pd.DataFrame({"Open": df["Close"], "High": df["Close"], "Low": df["Close"], "Close": df["Close"], "Volume": df["Volume"]})
    res.index.name = None
    return res


def fetch(rt, tickers, now):
    """{티커: 이번 야간 세션 1분봉} — 야간 세션이 아니거나 못 받은 종목은 빠져요"""
    if not ON or not night_open(rt, now):
        return {}
    got, fails = {}, 0
    for t in list(dict.fromkeys(tickers))[:MAX_TICKERS]:
        sym = sym_of(t)
        if not sym:
            continue
        hit = _cache.get(t)
        if hit and time.time() - hit[0] < 90:
            got[t] = hit[1]
            continue
        rows = None
        for kind in ([_kind[t]] if t in _kind else ["stocks", "etf"]):
            try:
                rows = _get(sym, kind)
            except requests.RequestException:
                rows = None
            if rows:
                _kind[t] = kind
                break
            time.sleep(0.4)
        if rows:
            df = parse(rows, now)
            if df is not None and len(df):
                got[t] = df
                _cache[t] = (time.time(), df)
            fails = 0
        else:
            fails += 1
            if fails >= 3:                                     # 나스닥이 막은 듯 → 이번 실행은 그만
                break
        time.sleep(0.35)
    return got


def merge(base, night):
    """야후 5분봉(전날 애프터마켓까지) 뒤에 야간 세션 시세를 5분봉으로 묶어 붙여요"""
    if night is None or not len(night):
        return base
    n5 = night.resample("5min", label="left", closed="left").agg(
        {"Open": "first", "High": "max", "Low": "min", "Close": "last", "Volume": "sum"}).dropna(subset=["Close"])
    if base is None or not len(base):
        return n5
    b = base.copy()
    if b.index.tz is None:
        b.index = b.index.tz_localize("UTC")
    n5.index = n5.index.tz_convert(b.index.tz)
    b = b[b.index < n5.index[0]]
    return pd.concat([b, n5[[c for c in b.columns if c in n5.columns]]]).sort_index()
