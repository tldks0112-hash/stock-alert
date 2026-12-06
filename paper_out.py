# 모의 투자용 알림 결과 (2026-12-06 추가)
# 앱 '지표 설정'의 모의 투자가 쓰는 값이에요. 매수 알림마다 "알림대로 샀다면" 언제 얼마에 사서
# 언제 얼마에 팔았는지를 백테스트(research.sim_one)·실전 기록과 같은 규칙으로 계산해 alerts.out 에 저장해요.
#   - 알림 뒤 1시간봉 16개 안에 매수 기준가가 오면 삼 (그 봉 시가가 더 낮으면 시가). 안 오면 안 삼
#   - 손절가에 닿으면 손절, 매도 기준가에 닿으면 매도
#     (반 매도를 켠 알림은 절반을 팔고, 나머지는 고점에서 ATR×2 빠지면 매도)
#   - 14일 안에 둘 다 안 닿으면 그때 가격으로 정리 (반 매도 뒤 나머지는 최대 60일)
#   - 1시간에 한 번, 아직 안 끝난 알림만 다시 계산해요. 공개 실행 기록에는 개수만 남겨요
# 앱은 이 값과 이용자 휴대폰에 저장된 지표 설정으로 가상 계좌(현금·보유·손익)를 계산해요. 서버에는 이용자 정보가 없어요.

from datetime import timedelta

import pandas as pd
import requests

import app_bridge as ab

LOOKBACK_DAYS = 75                 # 이 기간 안의 매수 알림만 (1시간봉 3개월치로 덮을 수 있는 만큼)
EVERY = timedelta(minutes=55)
MAX_TICKERS = 120                  # 한 번에 받을 종목 수 (남으면 다음 실행에)
FINAL = ("done", "nofill", "skip")


def fetch(since):
    r = ab._check(requests.get(f"{ab.URL}/rest/v1/alerts", timeout=20, headers=ab._headers(), params={
        "select": "id,created_at,market,yt,buy,stop,sell,trail,half,out",
        "side": "eq.buy", "created_at": f"gte.{since.isoformat()}", "order": "created_at.asc", "limit": "3000"}))
    return [x for x in r.json() if x.get("yt") and x.get("buy") and x.get("stop") and x.get("sell")]


def _iso(t):
    return pd.Timestamp(t).tz_convert("UTC").strftime("%Y-%m-%dT%H:%M:%SZ")


def _r(v):
    return float(f"{float(v):.6g}")


def sim(a, df, rt):
    """알림 하나 → out (st: wait|nofill|skip|open|done, f·e: 산 시각·가격, h·hp: 절반 매도, x·xp·why: 판 시각·가격·이유, last·lt: 지금 가격)"""
    if df is None or not len(df):
        return None
    d = df.dropna(subset=["Open", "High", "Low", "Close"])
    if not len(d):
        return None
    idx = d.index.tz_convert("UTC") if d.index.tz is not None else d.index.tz_localize("UTC")
    o, hi, lo, cl = (d[k].astype(float).tolist() for k in ("Open", "High", "Low", "Close"))
    n = len(cl)
    t0 = pd.Timestamp(a["created_at"]).tz_convert("UTC")
    i = int(idx.searchsorted(t0, side="right")) - 1          # 알림이 나온 봉
    if i < 0:
        return None
    buy, stop, sell = float(a["buy"]), float(a["stop"]), float(a["sell"])
    half = bool(a.get("half")) and bool(a.get("trail"))
    trail_dist = float(a.get("trail") or 0)
    end_fill = i + 1 + rt.FILL_BARS_H
    e = next((k for k in range(i + 1, min(n, end_fill)) if lo[k] <= buy), None)
    if e is None:
        return {"st": "nofill" if n >= end_fill else "wait"}
    entry = min(o[e], buy)
    if entry <= stop:
        return {"st": "skip"}
    end1, end2 = idx[e] + timedelta(days=rt.HOLD_DAYS), idx[e] + timedelta(days=rt.RUN_DAYS)
    bar = timedelta(hours=1)
    first = first_t = peak = None
    exit_px = exit_t = why = None
    for k in range(e, n):
        if first is None:
            if idx[k] > end1:
                exit_px, exit_t, why = cl[k - 1], idx[k - 1] + bar, "time"
                break
            if lo[k] <= stop:
                exit_px, exit_t, why = (stop if k == e else min(o[k], stop)), idx[k] + bar, "stop"
                break
            if hi[k] >= sell and k > e:
                hit = max(o[k], sell)
                if not half:
                    exit_px, exit_t, why = hit, idx[k] + bar, "target"
                    break
                first, first_t, peak = hit, idx[k] + bar, hi[k]
                continue
        else:
            tp = max(entry, peak - trail_dist)
            if idx[k] > end2:
                exit_px, exit_t, why = cl[k - 1], idx[k - 1] + bar, "time"
                break
            if lo[k] <= tp:
                exit_px, exit_t, why = min(o[k], tp), idx[k] + bar, "trail"
                break
            peak = max(peak, hi[k])
    out = {"st": "done" if exit_px is not None else "open", "f": _iso(idx[e]), "e": _r(entry)}
    if first is not None:
        out.update({"h": _iso(first_t), "hp": _r(first)})
    if exit_px is not None:
        out.update({"x": _iso(exit_t), "xp": _r(exit_px), "why": why})
    else:
        out.update({"last": _r(cl[-1]), "lt": _iso(idx[-1] + bar)})
    return out


def run(rt, book, now):
    flags = book["flags"]
    if not ab.enabled():
        return ""
    last = flags.get("paper_out")
    if last and now - pd.Timestamp(last).to_pydatetime() < EVERY:
        return ""
    flags["paper_out"] = now.isoformat()
    alerts = [a for a in fetch(now - timedelta(days=LOOKBACK_DAYS))
              if not (isinstance(a.get("out"), dict) and a["out"].get("st") in FINAL)]
    if not alerts:
        return ""
    want, by = [], {}
    for a in alerts:                                         # 오래된 알림부터, 종목 수 제한
        if a["yt"] not in by and len(by) >= MAX_TICKERS:
            continue
        by.setdefault(a["yt"], a["market"])
        want.append(a)
    data = {}
    for m in ("kr", "us", "crypto"):
        ts = sorted(t for t, mk in by.items() if mk == m)
        for i in range(0, len(ts), 40):
            data.update(rt.fetch_many(ts[i:i + 40], "3mo", "1h"))
    rows = []
    for a in want:
        try:
            out = sim(a, data.get(a["yt"]), rt)
        except Exception:
            out = None
        if out and out != a.get("out"):
            rows.append({"id": a["id"], "out": out})
    for i in range(0, len(rows), 200):
        ab.rpc("engine_alert_out", {"p": rows[i:i + 200]})
    done = sum(r["out"]["st"] in FINAL for r in rows)
    return f" · 모의 투자 결과 {len(rows)}개 갱신 (끝남 {done})"
