# 국장 실시간 1분봉 — 네이버 금융 시세
# 야후 국장 시세는 15~20분 늦어서, 엔진이 국장 타점·가격 알림을 볼 때 오늘 정규장(09:00~15:30) 1분봉은 네이버에서 받아요.
# 네이버는 1분마다 '종가 · 누적 거래량'만 줘서 시가·고가·저가는 종가로 채우고, 거래량은 누적값의 차이로 계산해요.
# 받지 못한 종목은 야후 시세를 그대로 써요. 끄려면 GitHub 비밀값/환경변수 KR_LIVE=0
#   (공개 실행 기록에는 개수만 남겨요 · 종목 이름 X)

import os
import re
from concurrent.futures import ThreadPoolExecutor
from zoneinfo import ZoneInfo

import pandas as pd
import requests

KST = ZoneInfo("Asia/Seoul")
URL = "https://api.finance.naver.com/siseJson.naver"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
ON = os.environ.get("KR_LIVE", "1").strip() != "0"
ROW = re.compile(r'\["(\d{8})(\d{4})",\s*[^,\]]*,\s*[^,\]]*,\s*[^,\]]*,\s*([\d.]+),\s*([\d.]+)')
COLS = ["Open", "High", "Low", "Close", "Volume"]


def code_of(t):
    m = re.match(r"^([0-9A-Z]{6})\.K[SQ]$", t or "")
    return m.group(1) if m else None


def parse(text, day):
    """siseJson 응답 → 그날 정규장 1분봉 (없으면 None)"""
    rows = []
    for d, hm, px, cv in ROW.findall(text or ""):
        h = int(hm)
        if d != day or h < 900 or h > 1530 or float(px) <= 0:
            continue
        rows.append((pd.Timestamp(f"{d[:4]}-{d[4:6]}-{d[6:]} {hm[:2]}:{hm[2:]}", tz=KST), float(px), float(cv)))
    if not rows:
        return None
    df = pd.DataFrame(rows, columns=["ts", "Close", "Cum"]).drop_duplicates("ts", keep="last").sort_values("ts").set_index("ts")
    vol = df["Cum"].diff()
    vol.iloc[0] = df["Cum"].iloc[0]
    out = pd.DataFrame({"Open": df["Close"], "High": df["Close"], "Low": df["Close"], "Close": df["Close"],
                        "Volume": vol.clip(lower=0)})
    out.index.name = None
    return out


def minutes(code, day):
    r = requests.get(URL, params={"symbol": code, "requestType": 1, "startTime": day, "endTime": day, "timeframe": "minute"},
                     headers={"User-Agent": UA, "Referer": "https://finance.naver.com/"}, timeout=8)
    r.raise_for_status()
    return parse(r.text, day)


def fetch(tickers, now):
    """{티커: 오늘 정규장 1분봉} — 못 받은 종목은 빠져요"""
    if not ON:
        return {}
    day = now.astimezone(KST).strftime("%Y%m%d")
    pairs = [(t, code_of(t)) for t in dict.fromkeys(tickers)]
    pairs = [(t, c) for t, c in pairs if c]

    def one(p):
        try:
            return p[0], minutes(p[1], day)
        except Exception:
            return p[0], None

    with ThreadPoolExecutor(max_workers=4) as ex:
        res = list(ex.map(one, pairs))
    return {t: df for t, df in res if df is not None and len(df)}


def merge(old, new):
    """야후 1분봉(어제까지) + 네이버(오늘) — 네이버가 더 최신일 때만 바꿔요"""
    if new is None or not len(new):
        return old
    if old is None or not len(old):
        return new
    tz = old.index.tz or KST
    oi = old.index if old.index.tz is not None else old.index.tz_localize(KST)
    new = new.tz_convert(tz)
    if new.index[-1] < oi[-1]:
        return old
    keep = old[pd.Index(oi.tz_convert(KST).date) < new.index[0].tz_convert(KST).date()]
    return pd.concat([keep[[c for c in COLS if c in keep.columns]], new[COLS]])


def apply(minute, tickers, now, log=None):
    """엔진의 1분봉 사전에서 국장 종목을 네이버 실시간으로 바꿔요 → 바꾼 종목 수"""
    try:
        live = fetch(tickers, now)
    except Exception as e:
        if log:
            log(f"[kr] 네이버 1분봉 실패 ({type(e).__name__}) → 야후 그대로")
        return 0
    n = 0
    for t, df in live.items():
        merged = merge(minute.get(t), df)
        if merged is not None and merged is not minute.get(t):
            minute[t] = merged
            n += 1
    if log:
        log(f"[kr] 네이버 실시간 1분봉 {n}/{len([t for t in tickers if code_of(t)])}종목")
    return n
