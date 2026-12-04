# 새 보호 장치 효과 확인 — "11월 말에 더한 보호 장치가 실제로 손실을 줄였을까?"
# 지표 연구(research.py)와 똑같이 지난 약 2년 1시간봉의 매수 알림 후보를 만든 뒤,
# 후보마다 그 시점에 아래 보호 장치가 막았을지를 (그 시점 이전 데이터만으로) 계산해서
# 매매 기준(기본 · 신중하게 · 기회 많이)마다 '보호 장치 없이'와 '켰을 때' 성적을 비교해요.
#   · 장세: 시장 하락장이면 강한 신호(8점↑)만 (앱 기준) / 하락장이면 모두 막기 (카톡 기준)
#   · 돌파: 가짜 돌파(저항선 넘었다가 다시 아래, 또는 10일 저점 이탈)면 막기
#   · 일정: FOMC 금리 결정 앞뒤면 막기 (과거 CPI·PCE 날짜는 없어서 FOMC만)
#   · 레버: 레버리지 ETF 전용 기준 (연구 종목에 레버리지 ETF가 있을 때만)
#   · 수급(외국인·기관)은 과거 자료를 받을 수 없어서 빠져요.
# 결과는 앱 서버 kv 'protect_check'에만 저장하고, 공개 실행 기록에는 개수만 남겨요 (종목 이름 X).
#
#   python protect_check.py

import sys
import time
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd

import app_bridge
import backtest_check as bt
import market_ctx as mc
import realtime_alert as rt
import research

# 과거 FOMC 금리 결정 (미국 동부 14:00) — 2026-12 이후는 market_ctx.MACRO에 이미 있음
FOMC_PAST = [
    "2024-01-31", "2024-03-20", "2024-05-01", "2024-06-12", "2024-07-31", "2024-09-18", "2024-11-07", "2024-12-18",
    "2025-01-29", "2025-03-19", "2025-05-07", "2025-06-18", "2025-07-30", "2025-09-17", "2025-10-29", "2025-12-10",
    "2026-01-28", "2026-03-18", "2026-04-29", "2026-06-17", "2026-07-29", "2026-09-16", "2026-10-28",
]
EXTRA_EV = [("FOMC", d + " 14:00") for d in FOMC_PAST]
PROTECTS = ["장세", "돌파", "일정", "레버"]
MK_KO = {"kr": "국장", "us": "미장", "crypto": "코인"}

_loaded = {}
_orig_load = bt.load_market


def _load(market, tickers):                      # research.market_candidates가 받은 데이터를 다시 쓰려고 붙잡아 둠
    out = _orig_load(market, tickers)
    _loaded[market] = out
    return out


bt.load_market = _load


def _closed(df, tz, day_ord):
    """day_ord(그 시간대의 날짜 번호) 전날까지의 일봉"""
    if df is None or not len(df):
        return None
    df = df.dropna(subset=["Close"])
    return df[bt.local_dates(df.index, tz) < day_ord]


def _today(now, tz):
    return now.astimezone(tz).date().toordinal()


def regime_at(idx_daily, market, now, cache):
    """그 시각 기준, 지수마다 '오늘' 전까지의 일봉으로 본 시장 상태 (실시간과 같은 판단, 미래 정보 X)"""
    ts = [(t, mc.IDX_TZ.get(t, timezone.utc)) for _, t in mc.REGIME_IDX.get(market, [])]
    key = tuple(_today(now, tz) for _, tz in ts)
    if key in cache:
        return cache[key]
    sliced = {t: _closed(idx_daily.get(t), tz, _today(now, tz)) for t, tz in ts}
    try:
        R = mc.regime(sliced, market, now)
    except Exception:
        R = None
    cache[key] = R
    return R


def flags_for(market, x, h, d, idx_daily, base_daily, rcache):
    """후보 하나 → {장세: 'ok'|'down'|None, 돌파: none|ok|weak|fail, 일정: 0|1|2, 레버: True|False|None}"""
    tz = rt.TZ[market]
    i, ta = x["i"], h.index[x["i"]]
    day = int(h["DAY"].iloc[i])
    now = (ta + pd.Timedelta(hours=1)).to_pydatetime()          # 1시간봉이 끝난 시각에 알림이 났다고 봄
    out = {}
    R = regime_at(idx_daily, market, now, rcache)
    semi = mc.is_semi(x["t"])
    st, crash = mc.state_for(R, semi)
    out["장세"] = st
    # 가짜 돌파 (실시간은 1분봉, 여기서는 그날 1시간봉으로 계산)
    closed = _closed(d, tz, day)
    if market == "crypto":
        m_today = h[(h.index > ta - pd.Timedelta(hours=24)) & (h.index <= ta)]
    else:
        m_today = h.iloc[:i + 1][h["DAY"].iloc[:i + 1] == h["DAY"].iloc[i]]
    price = float(h["Close"].iloc[i])
    volr = float(h["VOLR"].iloc[max(0, i - 1): i + 1].max())
    avg_vol = float(closed["Volume"].iloc[-20:].mean()) if closed is not None and len(closed) >= 20 else None
    try:
        pace = mc.day_pace(market, m_today, avg_vol, ta + pd.Timedelta(hours=1))
        out["돌파"] = mc.breakout(closed, m_today, price, volr, pace)["st"]
    except Exception:
        out["돌파"] = "none"
    # 경제 일정 (FOMC)
    ev = mc.event_check(market, x["t"], semi, now, None, EXTRA_EV)
    out["일정"] = ev["lvl"]
    # 레버리지 ETF
    L = mc.lev_of(x["t"])
    out["레버"] = None
    if L:
        lx, base, _ = L
        try:
            btz = mc.IDX_TZ.get(base, tz)
            bd = _closed(base_daily.get(base), btz, _today(now, btz))
            li = mc.lev_info(lx, closed, bd)
            bs = mc.index_state(bd, btz, now, mc.CRASH[market]) if bd is not None else None
            ok, _, _ = mc.lev_check(lx, li, (bs or {}).get("st") or st, (bs or {}).get("crash", crash), ev["lvl"],
                                    x["score"], rt.min_score(market) + 1)
            out["레버"] = bool(ok)
        except Exception:
            out["레버"] = None
    return out


def blocked(x, p, kakao=False):
    f = x["pf"]
    if p == "장세":
        return f["장세"] == "down" and (kakao or x["score"] < mc.DOWN_MIN_SCORE)
    if p == "돌파":
        return f["돌파"] == "fail"
    if p == "일정":
        return f["일정"] >= 2
    if p == "레버":
        return f["레버"] is False
    return False


def take(cands, min_score, need, card):
    """research.evaluate와 같은 규칙 (반 매도 · 연속 손실 멈춤 없음) → 실제로 산 후보 목록"""
    by_t, taken = {}, []
    for x in cands:
        if x["score"] < min_score or not all(x["g"][g] for g in need) or (card and not x["card"]["ok"]):
            continue
        by_t.setdefault(x["t"], []).append(x)
    for xs in by_t.values():
        busy, last_day = -1, None
        for x in sorted(xs, key=lambda z: z["i"]):
            if x["i"] <= busy or x["day"] == last_day:
                continue
            last_day = x["day"]
            busy = x["half"]["busy"]
            if x["half"]["filled"]:
                taken.append(x)
    taken.sort(key=lambda z: z["ta"])
    return taken


def summ(taken, mid):
    m = research.metrics([(x["ta"], x["half"]["tx"], x["half"]["ret"], x["half"]["open"]) for x in taken], mid)
    m.pop("mon", None)
    return m


def compare(cands, rule, mid):
    need, s, card = tuple(rule.get("need") or ()), int(rule.get("score", 5)), bool(rule.get("card"))
    base = take(cands, s, need, card)
    out = {"base": summ(base, mid), "with": {}, "avoided": {}}
    variants = [(p, [p], False) for p in PROTECTS] + [("모두", PROTECTS, False), ("장세_카톡", ["장세"], True)]
    for name, ps, kk in variants:
        keep = [x for x in cands if not any(blocked(x, p, kk) for p in ps)]
        out["with"][name] = summ(take(keep, s, need, card), mid)
        gone = [x for x in base if any(blocked(x, p, kk) for p in ps)]      # 보호 장치가 없을 때 샀던 것 중 막혔을 것
        rets = [x["half"]["ret"] for x in gone if not x["half"]["open"]]
        out["avoided"][name] = {"n": len(gone), "sum": round(float(np.sum(rets)) * research.UNIT, 2) if rets else 0.0,
                                "avg": round(float(np.mean(rets)) * 100, 3) if rets else None,
                                "wins": int(sum(1 for r in rets if r > 0))}
    return out


def main():
    if not app_bridge.enabled():
        sys.exit("앱 서버 연결 설정이 없어요")
    started = time.time()
    presets = (app_bridge.get_kv("presets") or {}).get("list") or []
    result = {"made": datetime.now(rt.KST).isoformat(), "fomc_only": True, "markets": {}}
    for market, cats in rt.MARKETS.items():
        tickers = [t for group in cats.values() for t in group]
        if not tickers:
            continue
        cands, _, _, span, failed = research.market_candidates(market, tickers)
        if not cands or span[0] is None:
            continue
        daily, hourly, _ = _loaded[market]
        extra_idx = list(dict.fromkeys(mc.regime_tickers(market) + mc.lev_bases(tickers)))
        idx_daily = rt.fetch_many(extra_idx, "5y", "1d")
        rcache, hs = {}, {}
        for x in cands:
            t = x["t"]
            if t not in hs:
                hs[t] = bt.prep_hourly(hourly[t], market)
            x["pf"] = flags_for(market, x, hs[t], daily.get(t), idx_daily, idx_daily, rcache)
        mid = span[0] + (span[1] - span[0]) / 2
        cnt = {"장세_하락": sum(1 for x in cands if x["pf"]["장세"] == "down"),
               "장세_모름": sum(1 for x in cands if x["pf"]["장세"] is None),
               "돌파_실패": sum(1 for x in cands if x["pf"]["돌파"] == "fail"),
               "돌파_약함": sum(1 for x in cands if x["pf"]["돌파"] == "weak"),
               "일정": sum(1 for x in cands if x["pf"]["일정"] >= 2),
               "레버_대상": sum(1 for x in cands if x["pf"]["레버"] is not None),
               "레버_막힘": sum(1 for x in cands if x["pf"]["레버"] is False)}
        res = {"span": [span[0].isoformat(), span[1].isoformat()], "cands": len(cands), "failed": failed, "flags": cnt,
               "presets": {}}
        for p in presets:
            rule = (p.get("rules") or {}).get(market)
            if rule:
                res["presets"][p.get("label") or p.get("id")] = compare(cands, rule, mid)
        res["presets"]["점수 5 이상 전부"] = compare(cands, {"score": 5, "need": [], "card": False}, mid)
        result["markets"][market] = res
        print(f"[{market}] 후보 {len(cands)}개 · 하락장 {cnt['장세_하락']} · 가짜 돌파 {cnt['돌파_실패']} · "
              f"일정 {cnt['일정']} · 레버 대상 {cnt['레버_대상']}")
    app_bridge.put_kv("protect_check", result)
    print(f"보호 장치 확인 끝: {time.time() - started:.0f}초")


if __name__ == "__main__":
    main()
