# 주간 성적 카톡 (2026-12-05 추가)
# 일요일 저녁(한국 시간 20시 이후 첫 실행)에 한 번, 이번 주(월~일) 앱에 나온 매수 알림이
# 지금까지 어떻게 됐는지와 시장 한 주 등락을 카톡으로 보내요. 카톡은 주인에게만 가요.
#   - 수익률은 알림 때 가격 → 가장 최근 종가 (수수료·세금 전, 실제로 샀는지와 상관없이 계산한 참고값)
#   - 목표가(매도 기준가)·손절가는 알림 다음 거래일부터 닿았는지 봐요 (같은 날 둘 다면 손절로 셈)
#   - 비밀값 ALERT_SETTINGS에 "카톡_주간_성적": false 를 넣으면 꺼져요
# 공개 실행 기록에는 개수만 남기고 종목 이름은 찍지 않아요.

from datetime import timedelta

import app_bridge as ab
import signal_stats as ss

SEND_HOUR = 20                                   # 일요일 이 시각(한국) 이후 첫 실행에 보냄
IDX = [("코스피", "^KS11", "kr"), ("S&P500", "^GSPC", "us"), ("비트코인", "BTC-KRW", "crypto")]


def week_key(k):
    y, w, _ = k.isocalendar()
    return f"{y}-{w:02d}"


def due(book, now, kst):
    k = now.astimezone(kst)
    return k.weekday() == 6 and k.hour >= SEND_HOUR and book["flags"].get("wk_kakao") != week_key(k)


def _last(df):
    try:
        c = df["Close"].dropna()
        return float(c.iloc[-1]) if len(c) else None
    except Exception:
        return None


def week_change(df, start, tz):
    """주 시작(월요일 0시) 전 마지막 종가 → 가장 최근 종가 (%)"""
    try:
        c = df["Close"].dropna()
        loc = c.index.tz_convert(tz) if c.index.tz is not None else c.index.tz_localize(tz)
        before = c[loc < start.astimezone(tz)]
        if not len(before) or not len(c):
            return None
        return round((float(c.iloc[-1]) / float(before.iloc[-1]) - 1) * 100, 2)
    except Exception:
        return None


def build(rt, now):
    """→ (카톡 줄 목록, 알림 수)"""
    k = now.astimezone(rt.KST)
    start = (k - timedelta(days=k.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    alerts = ss.fetch_alerts(start)
    by = {}
    for a in alerts:
        by.setdefault(a["market"], set()).add(a["yt"])
    data = {}
    for ts in by.values():
        ts = sorted(ts)
        for i in range(0, len(ts), 40):
            data.update(rt.fetch_many(ts[i:i + 40], "1mo", "1d"))
    rules = ss.rec_rules()
    rows = []
    for a in alerts:
        last = _last(data.get(a["yt"]))
        if not last or not a.get("price"):
            continue
        try:
            o = ss.outcome(a, data.get(a["yt"]), rt.TZ.get(a["market"], rt.KST)) or {}
        except Exception:
            o = {}
        rec = bool(rules and rules.get(a["market"]) and ab.passes({**a, "side": "buy"}, rules[a["market"]]))
        rows.append({"name": a.get("name") or a["yt"], "m": a["market"], "ret": (last / float(a["price"]) - 1) * 100,
                     "hit": o.get("hit"), "rec": rec})
    lines = [f"📒 이번 주 타점 성적 ({start:%m/%d}~{start + timedelta(days=6):%m/%d})"]
    if rows:
        cnt = {m: sum(r["m"] == m for r in rows) for m in ("kr", "us", "crypto")}
        lines.append(f"매수 알림 {len(rows)}개 · " + " · ".join(f"{rt.MARKET_KO[m]} {n}" for m, n in cnt.items() if n))
        avg = sum(r["ret"] for r in rows) / len(rows)
        up = sum(r["ret"] > 0 for r in rows)
        lines.append(f"지금까지 평균 {avg:+.1f}% · 오른 것 {up}개({round(up / len(rows) * 100)}%)")
        tg, st = sum(r["hit"] == "target" for r in rows), sum(r["hit"] == "stop" for r in rows)
        if tg or st:
            lines.append(f"🎯 목표가 도달 {tg} · 🛑 손절가 {st}")
        recs = [r for r in rows if r["rec"]]
        if rules:
            lines.append(f"'기본' 조건 통과 {len(recs)}개" + (f" · 평균 {sum(r['ret'] for r in recs) / len(recs):+.1f}%" if recs else ""))
        best, worst = max(rows, key=lambda r: r["ret"]), min(rows, key=lambda r: r["ret"])
        lines.append(f"👍 {best['name'][:14]} {best['ret']:+.1f}%")
        if len(rows) > 1:
            lines.append(f"👎 {worst['name'][:14]} {worst['ret']:+.1f}%")
    else:
        lines.append("이번 주 매수 알림 없음")
    idx = rt.fetch_many([t for _, t, _ in IDX], "1mo", "1d")
    mk = []
    for nm, t, m in IDX:
        ch = week_change(idx.get(t), start, rt.TZ.get(m, rt.KST))
        if ch is not None:
            mk.append(f"{nm} {ch:+.1f}%")
    if mk:
        lines.append("한 주 시장: " + " · ".join(mk))
    lines.append("알림 때 가격 기준 · 수수료 전 · 참고용")
    return lines, len(rows)


def run(rt, book, now):
    if not rt.S.get("카톡_주간_성적", True) or not ab.enabled() or not due(book, now, rt.KST):
        return ""
    lines, n = build(rt, now)                    # 계산이 실패하면 다음 실행에 다시 해 봐요
    token = rt.base.get_access_token()
    book["flags"]["wk_kakao"] = week_key(now.astimezone(rt.KST))   # 보내기 시작하면 같은 주에 두 번 보내지 않게 표시
    msgs = rt.kakao_chunks(lines)
    sent = 0
    for msg in msgs:
        try:
            rt.send_short(token, msg)
            sent += 1
        except Exception as e:
            rt.log(f"주간 성적 카톡 실패 ({type(e).__name__})")
    return f" · 주간 성적 카톡 {sent}건 (알림 {n}개)"
