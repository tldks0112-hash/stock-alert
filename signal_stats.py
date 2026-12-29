# 매수 신호 실제 성적 (2026-11-28 추가 · 2026-12-29 '실제로 샀다면' 기준 추가)
# 앱에 저장된 매수 알림을 하루 한 번 다시 확인해서 → kv 'sig_stats'
#   - real (앱이 먼저 보여 주는 숫자): 1시간봉으로 매수 기준가에 실제로 닿은 신호만 '샀다'고 보고(16시간 안),
#     손절가 · 목표가(산 가격보다 높을 때만) · 20거래일 중 먼저 닿은 것으로 판 결과. 수수료 · 세금(rt.FEE) 뺀 값.
#     같은 날짜에 대표 지수(KODEX 200 · SPY · 비트코인)를 샀다가 팔았다면 몇 %였는지도 나란히.
#   - 예전 숫자(r1~r20 · tgt · stp · win): 알림 때 가격 기준 · 체결 여부와 비용을 안 따짐 → 앱에서는 '참고'로만
#   - 시장별 · '추천' 조건 통과 알림만 · 종목별
# 공개 실행 기록에는 개수만 남겨요.

from datetime import timedelta
from zoneinfo import ZoneInfo

import pandas as pd
import requests

import app_bridge as ab

H = (1, 3, 5, 20)
WINDOW = 20
DAYS_BACK = 200
KST = ZoneInfo("Asia/Seoul")


def fetch_alerts(since):
    r = ab._check(requests.get(f"{ab.URL}/rest/v1/alerts", timeout=20, headers=ab._headers(), params={
        "select": "id,created_at,market,yt,name,price,buy,stop,sell,score,grade,misses,flags",
        "side": "eq.buy", "created_at": f"gte.{since.isoformat()}", "order": "created_at.asc", "limit": "5000"}))
    return [x for x in r.json() if x.get("yt") and x.get("price")]


def outcome(a, df, tz):
    """알림 하나 → {r1, r3, r5, r20, hit: target|stop|None, days, done, win}"""
    price = float(a["price"])
    if df is None or not len(df) or price <= 0:
        return None
    df = df.dropna(subset=["Close"])
    t0 = pd.Timestamp(a["created_at"])
    loc = df.index.tz_convert(tz) if df.index.tz is not None else df.index
    dates = pd.Index(loc.date)
    if len(dates) == 0 or dates[0] > t0.tz_convert(tz).date():
        return None
    after = df[dates > t0.tz_convert(tz).date()]
    out = {}
    for h in H:
        if len(after) >= h:
            out[f"r{h}"] = round((float(after["Close"].iloc[h - 1]) / price - 1) * 100, 2)
    tgt, stp = a.get("sell"), a.get("stop")
    hit, days = None, None
    if tgt and stp:
        for k in range(min(len(after), WINDOW)):
            lo, hi = float(after["Low"].iloc[k]), float(after["High"].iloc[k])
            if lo <= stp:
                hit, days = "stop", k + 1
                break
            if hi >= tgt:
                hit, days = "target", k + 1
                break
    done = hit is not None or len(after) >= WINDOW
    win = (hit == "target") if hit else (out.get("r20", 0) > 0 if len(after) >= WINDOW else None)
    return {**out, "hit": hit, "days": days, "done": done, "win": win, "n_after": int(len(after))}


FILL_BARS = 16                                  # 매수 기준가를 기다리는 1시간봉 개수 (엔진과 같음)


def real_outcome(a, h, idx_d, tz, fee):
    """1시간봉으로 '알림대로 샀다면' → {state: unfilled|pending|skip|open|done, net, idx, why, days}"""
    try:
        buy, stp = float(a.get("buy") or 0), float(a.get("stop") or 0)
        tgt = float(a.get("sell") or 0)
    except (TypeError, ValueError):
        return None
    if h is None or not len(h) or buy <= 0 or stp <= 0 or stp >= buy:
        return None
    h = h.dropna(subset=["Close"])
    idx = h.index.tz_convert("UTC") if h.index.tz is not None else h.index.tz_localize("UTC")
    t0 = pd.Timestamp(a["created_at"]).tz_convert("UTC")
    pos = int(idx.searchsorted(t0, side="right"))
    O, Hh, L, C = (h[c].to_numpy(dtype=float) for c in ("Open", "High", "Low", "Close"))
    n = len(C)
    e = next((k for k in range(pos, min(n, pos + FILL_BARS)) if L[k] <= buy), None)
    if e is None:
        return {"state": "unfilled" if n - pos >= FILL_BARS else "pending"}
    entry = min(O[e], buy)
    if entry <= stp:
        return {"state": "skip"}                                  # 손절가 아래로 바로 열림 → 안 삼
    local = idx.tz_convert(tz)
    days = pd.Index(local.date)
    d0 = days[e]
    uniq = sorted({d for d in days[e:]})
    last_day = uniq[WINDOW - 1] if len(uniq) >= WINDOW else None
    exit_px, why, k = None, None, e
    for k in range(e, n):
        if last_day is not None and days[k] > last_day:
            exit_px, why = C[k - 1], "time"
            break
        if L[k] <= stp:
            exit_px, why = (stp if k == e else min(O[k], stp)), "stop"
            break
        if tgt > entry and k > e and Hh[k] >= tgt:
            exit_px, why = max(O[k], tgt), "target"
            break
    state = "done" if exit_px is not None else "open"
    if exit_px is None:
        exit_px = C[-1]
    net = exit_px / entry - 1 - fee
    ix = None
    try:                                                          # 같은 날 대표 지수 종가로 사고팔았다면
        di = idx_d.dropna(subset=["Close"])
        dl = pd.Index((di.index.tz_convert(tz) if di.index.tz is not None else di.index).date)
        c0 = di["Close"][dl <= d0]
        c1 = di["Close"][dl <= days[min(k, n - 1)]]
        if len(c0) and len(c1):
            ix = float(c1.iloc[-1]) / float(c0.iloc[-1]) - 1
    except Exception:
        ix = None
    end = k - 1 if why == "time" else k
    return {"state": state, "net": round(float(net) * 100, 2), "idx": round(float(ix) * 100, 2) if ix is not None else None,
            "why": why, "days": len({d for d in days[e:end + 1]})}


def real_agg(rows):
    """'실제로 샀다면' 묶음 → 신호 수 · 체결 · 끝난 거래 승률 · 평균(비용 뺀) · 같은 기간 지수"""
    xs = [x.get("real") for x in rows if x.get("real")]
    done = [x for x in xs if x["state"] == "done"]
    opn = [x for x in xs if x["state"] == "open"]
    ix = [x["idx"] for x in done if x.get("idx") is not None]
    out = {"sig": len(rows), "filled": len(done) + len(opn), "unfilled": sum(x["state"] == "unfilled" for x in xs),
           "pending": sum(x["state"] == "pending" for x in xs), "done": len(done), "open": len(opn)}
    if done:
        out.update(win=round(sum(x["net"] > 0 for x in done) / len(done) * 100),
                   avg=round(float(sum(x["net"] for x in done) / len(done)), 2),
                   idx=round(sum(ix) / len(ix), 2) if ix else None,
                   tgt=sum(x["why"] == "target" for x in done), stp=sum(x["why"] == "stop" for x in done),
                   time=sum(x["why"] == "time" for x in done))
    if opn:
        out["open_avg"] = round(float(sum(x["net"] for x in opn) / len(opn)), 2)
    return out


def agg(rows):
    out = {"n": len(rows)}
    for h in H:
        xs = [x[f"r{h}"] for x in rows if f"r{h}" in x]
        out[f"r{h}"] = {"n": len(xs), "avg": round(sum(xs) / len(xs), 2) if xs else None,
                        "up": round(sum(v > 0 for v in xs) / len(xs) * 100) if xs else None}
    done = [x for x in rows if x["done"]]
    out["done"] = len(done)
    if done:
        out["tgt"] = round(sum(x["hit"] == "target" for x in done) / len(done) * 100)
        out["stp"] = round(sum(x["hit"] == "stop" for x in done) / len(done) * 100)
        w = [x for x in done if x["win"] is not None]
        out["win"] = round(sum(bool(x["win"]) for x in w) / len(w) * 100) if w else None
    out["real"] = real_agg(rows)
    return out


def rec_rules():
    try:
        for p in (ab.get_kv("presets") or {}).get("list", []):
            if p.get("id") == "추천" and isinstance(p.get("rules"), dict):
                return p["rules"]
    except Exception:
        pass
    return None


def build(rt, now):
    alerts = fetch_alerts(now - timedelta(days=DAYS_BACK))
    if not alerts:
        return {"at": now.isoformat(), "h": list(H), "all": {"n": 0}, "mk": {}, "rec": None, "tk": {}, "recent": []}
    by = {}
    for a in alerts:
        by.setdefault(a["market"], set()).add(a["yt"])
    data, hourly = {}, {}
    for mk, ts in by.items():
        ts = sorted(ts)
        for i in range(0, len(ts), 40):
            data.update(rt.fetch_many(ts[i:i + 40], "1y", "1d"))
            hourly.update(rt.fetch_many(ts[i:i + 40], "1y", "60m"))
    idx_d = rt.fetch_many(sorted({rt.INDEX[m] for m in by if m in rt.INDEX}), "1y", "1d")
    fee = float(getattr(rt, "FEE", 0.002))
    rules = rec_rules()
    rows = []
    for a in alerts:
        try:
            o = outcome(a, data.get(a["yt"]), rt.TZ.get(a["market"], rt.KST))
        except Exception:
            o = None
        if o is None:
            continue
        try:
            o["real"] = real_outcome(a, hourly.get(a["yt"]), idx_d.get(rt.INDEX.get(a["market"])),
                                     rt.TZ.get(a["market"], rt.KST), fee)
        except Exception:
            o["real"] = None
        rec = bool(rules and rules.get(a["market"]) and ab.passes({**a, "side": "buy"}, rules[a["market"]]))
        rows.append({**o, "id": a["id"], "yt": a["yt"], "name": a.get("name"), "m": a["market"], "at": a["created_at"],
                     "score": a.get("score"), "rec": rec, "cancel": bool((a.get("flags") or {}).get("cancel"))})
    mks = sorted({x["m"] for x in rows})
    tk = {}
    for x in rows:
        tk.setdefault(x["yt"], []).append(x)
    tks = {}
    for yt, xs in sorted(tk.items(), key=lambda kv: -len(kv[1]))[:80]:
        g = agg(xs)
        tks[yt] = {"name": xs[-1]["name"], "m": xs[-1]["m"], "n": g["n"], "done": g["done"], "win": g.get("win"),
                   "tgt": g.get("tgt"), "stp": g.get("stp"), "r5": g["r5"]["avg"], "r20": g["r20"]["avg"], "real": g["real"]}
    recent = [{**{k: x.get(k) for k in ("id", "yt", "name", "m", "at", "score", "rec", "r1", "r5", "r20", "hit", "days", "cancel")},
               "real": x.get("real")} for x in sorted(rows, key=lambda x: x["at"], reverse=True)[:30]]
    recs = [x for x in rows if x["rec"]]
    return {"at": now.isoformat(), "from": rows[0]["at"] if rows else None, "h": list(H), "window": WINDOW,
            "fee": round(fee * 100, 2), "v": 2,
            "all": agg(rows), "mk": {m: agg([x for x in rows if x["m"] == m]) for m in mks},
            "rec": {"all": agg(recs), "mk": {m: agg([x for x in recs if x["m"] == m]) for m in mks}} if rules else None,
            "tk": tks, "recent": recent}


def run(rt, book, now):
    """하루 한 번 (한국 시간 아침 7시 반 이후, 미장 마감 뒤)"""
    if not ab.enabled():
        return ""
    k = now.astimezone(KST)
    flags = book["flags"]
    fresh = flags.get("sig_stats") == k.date().isoformat()
    if fresh and (ab.get_kv("sig_stats") or {}).get("v") == 2:
        return ""
    if not fresh and (k.hour, k.minute) < (7, 30) and (ab.get_kv("sig_stats") or {}).get("v") == 2:
        return ""
    flags["sig_stats"] = k.date().isoformat()
    out = build(rt, now)
    ab.put_kv("sig_stats", out)
    return f" · 신호 성적 {out['all'].get('n', 0)}건"
