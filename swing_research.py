# 스윙 타점 연구: 일봉으로 며칠 들고 가는 매수 방법들을 10년치 데이터로 백테스트해요.
#
# - 매수 방법 3가지 × 시장 필터 3가지 × 매도 방법 4가지 = 시장마다 36가지 조합
# - 신호는 그날 종가로 확인하고, 다음 날 시가에 산다고 계산해요 (미래 정보를 쓰지 않게)
# - 같은 종목에서 이미 들고 있으면 새 신호는 건너뛰어요 · 수수료 · 세금 · 미끄러짐을 빼요
# - 기간을 앞 60% · 뒤 40%로 나눠 둘 다 이익인지, 종목 대부분에서 이익인지 같이 봐요
# - 결과는 앱 서버 표 swing_results 와 kv 'swing' 에 저장 (공개 기록에는 종목 이름 없이 숫자만)
#
#   python swing_research.py          → 연구 + 저장
#   python swing_research.py dry      → 저장 없이 화면에 요약만

import json
import os
import sys
import time
from datetime import datetime, timezone

import numpy as np
import pandas as pd

try:
    import yfinance as yf
except Exception:                                  # 테스트할 때는 없어도 돼요
    yf = None

import app_bridge

KR = ["005930.KS", "000660.KS", "373220.KS", "207940.KS", "005380.KS", "000270.KS", "068270.KS", "035420.KS",
      "035720.KS", "105560.KS", "055550.KS", "012330.KS", "051910.KS", "006400.KS", "028260.KS", "066570.KS",
      "003550.KS", "096770.KS", "017670.KS", "030200.KS", "034730.KS", "015760.KS", "032830.KS", "011200.KS",
      "009150.KS", "010130.KS", "042700.KS", "298040.KS", "010120.KS", "012450.KS", "329180.KS", "086790.KS",
      "000810.KS", "033780.KS", "047050.KS", "005490.KS", "247540.KQ", "086520.KQ", "196170.KQ", "069500.KS"]
US = ["AAPL", "MSFT", "NVDA", "AMZN", "GOOGL", "META", "TSLA", "AVGO", "AMD", "NFLX", "COST", "JPM", "V", "MA",
      "UNH", "LLY", "XOM", "WMT", "HD", "PG", "KO", "PEP", "ORCL", "CRM", "ADBE", "INTC", "QCOM", "TXN", "MU",
      "AMAT", "LRCX", "KLAC", "ASML", "TSM", "PLTR", "UBER", "SHOP", "CAT", "GE", "BA", "SPY", "QQQ", "IWM", "SOXX", "DIA"]
CRYPTO = ["BTC-USD", "ETH-USD", "SOL-USD", "XRP-USD", "ADA-USD", "DOGE-USD", "AVAX-USD", "LINK-USD", "DOT-USD",
          "TRX-USD", "BNB-USD", "LTC-USD", "BCH-USD"]
UNIVERSE = {"kr": KR, "us": US, "crypto": CRYPTO}
INDEX = {"kr": "^KS11", "us": "SPY", "crypto": "BTC-USD"}
COST = {"kr": 0.0025, "us": 0.0010, "crypto": 0.0020}       # 한 번 사고팔 때 (수수료 · 세금 · 미끄러짐)
SPLIT = 0.6                                                 # 앞 60% · 뒤 40%
STRATS = ("pull", "brk", "weak")
FILTS = ("any", "up", "weak")
EXITS = ("fixed", "half", "rev", "trend")
DRY = "dry" in sys.argv
RUN = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M")


def log(msg):
    print(msg, flush=True)


def watch_list():
    """비밀값 ALERT_SETTINGS의 감시 종목 (알림이 실제로 나오는 종목 성적은 따로 봐요)"""
    try:
        s = json.loads(os.environ.get("ALERT_SETTINGS", "") or "{}")
    except ValueError:
        return {}
    out = {}
    for mk, key in (("kr", "국장"), ("us", "미장"), ("crypto", "코인")):
        ts = [t for g in (s.get(key) or {}).values() if isinstance(g, dict) for t in g]
        if mk == "crypto":
            ts = [t.replace("-KRW", "-USD") for t in ts]
        out[mk] = set(ts)
    return out


# ---------- 데이터 ----------

def download(tickers, period="10y"):
    if yf is None:
        raise RuntimeError("yfinance가 없어요")
    out = {}
    for i in range(0, len(tickers), 20):
        part = tickers[i:i + 20]
        for attempt in range(3):
            try:
                raw = yf.download(part, period=period, interval="1d", group_by="ticker", auto_adjust=True,
                                  threads=True, progress=False)
                break
            except Exception:
                raw = None
                time.sleep(3 + attempt * 3)
        if raw is None or raw.empty:
            continue
        for t in part:
            try:
                df = raw[t] if isinstance(raw.columns, pd.MultiIndex) else raw
                df = df[["Open", "High", "Low", "Close", "Volume"]].dropna()
                df = df[(df["Close"] > 0) & (df["Open"] > 0)]
                if len(df) >= 300:
                    df.index = pd.to_datetime(df.index).tz_localize(None).normalize()
                    out[t] = df[~df.index.duplicated(keep="last")]
            except Exception:
                pass
    return out


# ---------- 지표 ----------

def rsi(c, n):
    d = c.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    rs = up / dn.replace(0, np.nan)
    return (100 - 100 / (1 + rs)).fillna(100)


def prep(df):
    d = df.copy()
    c, h, l = d["Close"], d["High"], d["Low"]
    for n in (5, 20, 50, 200):
        d[f"S{n}"] = c.rolling(n).mean()
    tr = pd.concat([h - l, (h - c.shift()).abs(), (l - c.shift()).abs()], axis=1).max(axis=1)
    d["ATR"] = tr.ewm(alpha=1 / 14, adjust=False).mean()
    d["R2"] = rsi(c, 2)
    sd = c.rolling(20).std()
    d["BBL"] = d["S20"] - 2 * sd
    d["HH20"] = h.rolling(20).max().shift(1)
    d["V20"] = d["Volume"].rolling(20).mean().shift(1)
    return d


def signals(d):
    """그날 종가로 확인하는 매수 신호 (True면 다음 날 시가에 사요)"""
    c = d["Close"]
    vol_ok = (d["V20"] <= 0) | (d["Volume"] > 1.5 * d["V20"])       # 거래량 자료가 없으면(지수 등) 통과
    return {
        "pull": (c > d["S200"]) & (d["S50"] > d["S200"]) & (d["R2"] < 10),            # 상승 추세 속 눌림
        "brk": (c > d["HH20"]) & vol_ok & (c > d["S50"]) & (d["S50"] > d["S200"]),      # 20일 고점 돌파 + 거래량
        "weak": (c < d["BBL"]) & (d["R2"] < 5),                                          # 급락 눌림 (볼린저 아래 + RSI2 5 미만)
    }


def market_filter(idx_d, dates):
    """시장 필터: any(없음) · up(지수 200일선 위) · weak(지수 50일선 아래)"""
    i = idx_d.reindex(dates, method="ffill")
    return {"any": pd.Series(True, index=dates),
            "up": (i["Close"] > i["S200"]).fillna(False),
            "weak": (i["Close"] < i["S50"]).fillna(False)}


# ---------- 매도 (한 거래 따라가기) ----------

def simulate(O, H, L, C, S5, e, a, kind, last):
    """e: 산 날 위치 (그날 시가에 삼), a: 신호 날 ATR → (수익률, 판 날 위치) · 수수료 전
    같은 날 손절가와 목표가가 둘 다 닿으면 손절이 먼저라고 봐요 (보수적으로)"""
    entry = O[e]
    if not (entry > 0 and a > 0):
        return None
    if kind == "fixed":                            # 손절 2ATR · 목표 4ATR(손익비 2) · 최대 10일
        stop, tgt, mx = entry - 2 * a, entry + 4 * a, 10
        for d in range(e, min(e + mx, last + 1)):
            if L[d] <= stop:
                return (min(O[d], stop) if d > e else stop) / entry - 1, d
            if H[d] >= tgt:
                return (max(O[d], tgt) if d > e else tgt) / entry - 1, d
        d = min(e + mx - 1, last)
        return C[d] / entry - 1, d
    if kind == "half":                             # 1R(2ATR)에서 절반 · 나머지는 본전 손절 후 3ATR 따라가기 · 최대 20일
        stop, t1, mx = entry - 2 * a, entry + 2 * a, 20
        half, hi = None, entry
        for d in range(e, min(e + mx, last + 1)):
            if L[d] <= stop:
                px = min(O[d], stop) if d > e else stop
                r = px / entry - 1
                return (r if half is None else 0.5 * half + 0.5 * r), d
            if half is None and H[d] >= t1:
                half = (max(O[d], t1) if d > e else t1) / entry - 1
                stop = max(stop, entry)
            hi = max(hi, C[d])
            if half is not None:
                stop = max(stop, hi - 3 * a)
        d = min(e + mx - 1, last)
        r = C[d] / entry - 1
        return (r if half is None else 0.5 * half + 0.5 * r), d
    if kind == "rev":                              # 반등하면 정리: 종가가 5일선 위로 오면 · 손절 2.5ATR · 최대 5일
        stop, mx = entry - 2.5 * a, 5
        for d in range(e, min(e + mx, last + 1)):
            if L[d] <= stop:
                return (min(O[d], stop) if d > e else stop) / entry - 1, d
            if C[d] > S5[d]:
                return C[d] / entry - 1, d
        d = min(e + mx - 1, last)
        return C[d] / entry - 1, d
    # trend: 손절 2ATR, 가장 높은 종가에서 3ATR 아래로 따라가기 · 최대 40일
    stop, mx, hi = entry - 2 * a, 40, entry
    for d in range(e, min(e + mx, last + 1)):
        if L[d] <= stop:
            return (min(O[d], stop) if d > e else stop) / entry - 1, d
        hi = max(hi, C[d])
        stop = max(stop, hi - 3 * a)
    d = min(e + mx - 1, last)
    return C[d] / entry - 1, d


def backtest_ticker(d, sig, filt, kind, cost, start):
    """한 종목 · 한 조합 → [(산 날, 판 날, 수익률, 보유일, 초과 수익률)]  (들고 있는 동안 새 신호는 건너뜀)
    초과 수익률 = 수익률 − 같은 날수 동안 그 종목을 그냥 들고 있었을 때의 평균 수익 (오르는 장에서 생기는 착시를 빼요)"""
    O, H, L, C = (d[k].to_numpy(float) for k in ("Open", "High", "Low", "Close"))
    S5, A = d["S5"].to_numpy(float), d["ATR"].to_numpy(float)
    ok = (sig & filt).to_numpy(bool)
    idx = d.index
    last = len(d) - 1
    lc = np.log(C[start:])
    mu = float((lc[-1] - lc[0]) / max(1, len(lc) - 1)) if len(lc) > 1 else 0.0   # 그 종목을 그냥 들고 있을 때 하루 평균 (로그)
    out, free = [], start
    for t in np.flatnonzero(ok):
        if t < free or t + 1 > last or t < start:
            continue
        res = simulate(O, H, L, C, S5, t + 1, A[t], kind, last)
        if res is None:
            continue
        r, x = res
        hold = x - (t + 1) + 1
        out.append((idx[t + 1], idx[x], r - cost, hold, r - cost - (np.exp(mu * hold) - 1)))
        free = x + 1
    return out


# ---------- 모아서 점수 ----------

def stats(trades, split_at, watch):
    """trades: [(종목, 산 날, 판 날, 수익률, 보유일, 초과 수익률)] → 숫자 묶음 (% 단위)"""
    if not trades:
        return {"n": 0}
    tr = sorted(trades, key=lambda x: x[2])
    r = np.array([x[3] for x in tr]) * 100
    pos, neg = r[r > 0].sum(), -r[r < 0].sum()
    cum = np.cumsum(r)
    dd = float(np.max(np.maximum.accumulate(np.r_[0, cum])[1:] - cum)) if len(cum) else 0.0
    h1 = [x[3] * 100 for x in tr if x[1] < split_at]
    h2 = [x[3] * 100 for x in tr if x[1] >= split_at]
    years = {}
    for x in tr:
        years[str(x[1].year)] = round(years.get(str(x[1].year), 0) + x[3] * 100, 2)
    by_tk = {}
    for x in tr:
        by_tk.setdefault(x[0], []).append(x[3])
    tk = [sum(v) for v in by_tk.values() if len(v) >= 3]
    w = [x[3] * 100 for x in tr if x[0] in watch]
    ex = np.array([x[5] for x in tr]) * 100
    ex1 = [x[5] * 100 for x in tr if x[1] < split_at]
    ex2 = [x[5] * 100 for x in tr if x[1] >= split_at]
    return {"n": len(r), "win": round(float((r > 0).mean() * 100), 1), "avg": round(float(r.mean()), 3),
            "pf": round(float(pos / neg), 2) if neg > 0 else 99.0, "total": round(float(r.sum()), 1), "dd": round(dd, 1),
            "h1": round(float(sum(h1)), 1), "h2": round(float(sum(h2)), 1), "h1_n": len(h1), "h2_n": len(h2),
            "years": years, "tk_pos": round(sum(1 for v in tk if v > 0) / len(tk) * 100, 1) if tk else None, "tk_n": len(tk),
            "hold": round(float(np.mean([x[4] for x in tr])), 1),
            "w_n": len(w), "w_avg": round(float(np.mean(w)), 3) if w else None, "w_total": round(float(sum(w)), 1) if w else None,
            "ex": round(float(ex.mean()), 3), "ex_h1": round(float(np.mean(ex1)), 3) if ex1 else None,
            "ex_h2": round(float(np.mean(ex2)), 3) if ex2 else None}


MAXPOS = 10                                                  # 계좌 시뮬레이션: 한 번에 최대 10종목 · 종목당 계좌의 10%


def portfolio(trades, begin, end):
    """trades: [(종목, 산 날, 판 날, 수익률, ...)] → 실제 계좌처럼 굴렸을 때 (연 수익률 %, 최대 낙폭 %, 실제로 산 횟수)
    빈자리가 있을 때만 사고(같은 날 신호는 순서대로), 판 날 계좌에 반영해요. 들고 있는 동안의 평가 손익은 빼고 봐요."""
    if not trades:
        return None
    tr = sorted(trades, key=lambda x: (x[1], x[0]))
    cash, opened, taken = 1.0, [], 0                         # opened: (판 날, 넣은 돈, 수익률)
    curve = [(begin, 1.0)]

    def close_until(day):
        nonlocal cash
        opened.sort(key=lambda o: o[0])
        while opened and opened[0][0] <= day:
            x, amt, r = opened.pop(0)
            cash += amt * (1 + r)
            curve.append((x, cash + sum(o[1] for o in opened)))

    for t, e, x, r, *_ in tr:
        close_until(e)
        if len(opened) >= MAXPOS:
            continue
        eq = cash + sum(o[1] for o in opened)
        amt = min(cash, eq / MAXPOS)
        if amt <= 0:
            continue
        cash -= amt
        opened.append((x, amt, r))
        taken += 1
    close_until(pd.Timestamp.max)
    eqs = np.array([c for _, c in curve])
    peak = np.maximum.accumulate(eqs)
    mdd = float(np.max((peak - eqs) / peak)) * 100 if len(eqs) else 0.0
    years = max((end - begin).days / 365.25, 0.5)
    cagr = (float(eqs[-1]) ** (1 / years) - 1) * 100
    return round(cagr, 1), round(mdd, 1), taken


def run_market(mk, data, idx_df, watch):
    idx_d = prep(idx_df)
    prepared, sigs, filts = {}, {}, {}
    for t, df in data.items():
        d = prep(df)
        prepared[t], sigs[t], filts[t] = d, signals(d), market_filter(idx_d, d.index)
    starts = [d.index[200] for d in prepared.values() if len(d) > 260]
    if not starts:
        return [], None
    begin = min(starts)
    end = max(d.index[-1] for d in prepared.values())
    split_at = begin + (end - begin) * SPLIT
    rows, keep = [], {}
    for st in STRATS:
        for fk in FILTS:
            for ex in EXITS:
                trades = []
                for t, d in prepared.items():
                    if len(d) <= 260:
                        continue
                    for e_, x_, r, hold, exr in backtest_ticker(d, sigs[t][st].fillna(False), filts[t][fk], ex, COST[mk], 200):
                        trades.append((t, e_, x_, r, hold, exr))
                s = stats(trades, split_at, watch)
                pf_ = portfolio(trades, begin, end)
                if pf_:
                    s.update({"cagr": pf_[0], "mdd": pf_[1], "taken": pf_[2]})
                row = {"run": RUN, "market": mk, "strat": st, "filt": fk, "exit": ex, **s}
                rows.append(row)
                if robust(row):                       # 통과한 조합은 거래 하나하나도 저장 (나중에 자세히 보려고)
                    keep[f"{st}/{fk}/{ex}"] = trades
    bh = {}
    ic = idx_d["Close"]
    try:
        seg = ic[(ic.index >= begin) & (ic.index <= end)]
        mid = seg[seg.index >= split_at]
        pk = np.maximum.accumulate(seg.to_numpy(float))
        yrs = max((end - begin).days / 365.25, 0.5)
        bh = {"total": round(float(seg.iloc[-1] / seg.iloc[0] - 1) * 100, 1),
              "cagr": round(((float(seg.iloc[-1] / seg.iloc[0])) ** (1 / yrs) - 1) * 100, 1),
              "mdd": round(float(np.max((pk - seg.to_numpy(float)) / pk)) * 100, 1),
              "h1": round(float(mid.iloc[0] / seg.iloc[0] - 1) * 100, 1),
              "h2": round(float(seg.iloc[-1] / mid.iloc[0] - 1) * 100, 1)}
    except Exception:
        pass
    bhu = {}                                       # 2026-12-29: 같은 종목들을 똑같이 나눠 그냥 들고 있었다면 (지금 대형주로 과거를 시험하는 '생존 편향'을 같이 보려고)
    try:
        rets = pd.DataFrame({t: d["Close"].pct_change() for t, d in prepared.items() if len(d) > 260})
        rets = rets[(rets.index >= begin) & (rets.index <= end)]
        ew = rets.mean(axis=1, skipna=True).fillna(0.0)          # 매일 같은 비중 · 그날 자료가 있는 종목만
        eq = (1 + ew).cumprod().to_numpy(float)
        yrs = max((end - begin).days / 365.25, 0.5)
        pk = np.maximum.accumulate(eq)
        mid_i = int(np.searchsorted(ew.index, split_at))
        bhu = {"cagr": round((float(eq[-1]) ** (1 / yrs) - 1) * 100, 1), "mdd": round(float(np.max((pk - eq) / pk)) * 100, 1),
               "total": round((float(eq[-1]) - 1) * 100, 1), "n": int(rets.shape[1]),
               "h1": round((float(eq[mid_i - 1]) - 1) * 100, 1) if 0 < mid_i < len(eq) else None,
               "h2": round((float(eq[-1] / eq[mid_i - 1]) - 1) * 100, 1) if 0 < mid_i < len(eq) else None}
    except Exception:
        bhu = {}
    span = {"from": begin.date().isoformat(), "split": pd.Timestamp(split_at).date().isoformat(), "to": end.date().isoformat()}
    trade_rows = [{"run": RUN, "market": mk, "combo": c, "tk": t, "ta": e.date().isoformat(), "tx": x.date().isoformat(),
                   "ret": round(float(r) * 100, 3), "hold": int(h), "ex": round(float(xr) * 100, 3)}
                  for c, tl in keep.items() for t, e, x, r, h, xr in tl]
    return rows, {"span": span, "bh": bh, "bhu": bhu, "trades": trade_rows}


def robust(r):
    """쓸 만한 조합: 거래 60번 이상 · 앞뒤 기간 모두 이익 · 그냥 들고 있는 것보다도 앞뒤 기간 모두 나음
    · 종목 60% 이상에서 이익 · 손익비(PF) 1.2 이상"""
    return (r.get("n", 0) >= 60 and r.get("h1", 0) > 0 and r.get("h2", 0) > 0
            and (r.get("ex_h1") or 0) > 0 and (r.get("ex_h2") or 0) > 0
            and (r.get("tk_pos") or 0) >= 60 and (r.get("pf") or 0) >= 1.2)


def main():
    t0 = time.time()
    watch = watch_list()
    summary = {"run": RUN, "made": datetime.now(timezone.utc).isoformat(), "cost": COST, "split": SPLIT, "markets": {}}
    all_rows, all_trades = [], []
    for mk, tickers in UNIVERSE.items():
        uni = sorted(set(tickers) | (watch.get(mk) or set()))
        data = download(uni + [INDEX[mk]])
        idx_df = data.pop(INDEX[mk], None) if INDEX[mk] not in tickers else data.get(INDEX[mk])
        if idx_df is None:
            log(f"[{mk}] 지수 자료를 못 받아서 건너뜀")
            continue
        rows, info = run_market(mk, data, idx_df, watch.get(mk) or set())
        trade_rows = (info or {}).pop("trades", []) if info else []
        good = [r for r in rows if robust(r)]
        best = sorted(good, key=lambda r: (min(r["ex_h1"], r["ex_h2"]), r["pf"]), reverse=True)[:5]
        summary["markets"][mk] = {"tickers": len(uni), "ok": len(data), **(info or {}), "robust": len(good),
                                  "best": [{k: r.get(k) for k in ("strat", "filt", "exit", "n", "win", "avg", "ex", "pf", "h1", "h2", "tk_pos", "cagr", "mdd")} for r in best]}
        log(f"[{mk}] 종목 {len(data)}/{len(uni)}개 · 조합 {len(rows)}개 · 쓸 만한 조합 {len(good)}개")
        all_rows += rows
        all_trades += trade_rows
    if DRY:
        log(json.dumps(summary, ensure_ascii=False, indent=1)[:4000])
        return
    if app_bridge.enabled():
        for i in range(0, len(all_rows), 50):
            app_bridge.upsert("swing_results", all_rows[i:i + 50], "run,market,strat,filt,exit")
        for i in range(0, len(all_trades), 500):
            try:
                app_bridge.upsert("swing_trades", all_trades[i:i + 500], "run,market,combo,tk,ta")
            except Exception as e:
                log(f"거래 기록 저장 실패 ({type(e).__name__})")
                break
        app_bridge.put_kv("swing", summary)
        try:
            app_bridge.rpc("prune_swing", {"p_keep": 3})
        except Exception as e:
            log(f"지난 기록 정리 실패 ({type(e).__name__})")
        log(f"저장 끝: 조합 {len(all_rows)}개 · 거래 {len(all_trades)}개")
    log(f"연구 끝: {time.time() - t0:.0f}초 · 기록 {RUN}")


if __name__ == "__main__":
    main()
