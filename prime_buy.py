# 지금 살 자리 알림 (2026-12-29 추가) — 시안님 텔레그램에만 가요. 앱 이용자 알림 · 앱 통계는 그대로예요.
#
# 살 때 (모두 만족해야 보내요 · 국장만)
#   - 신호 점수 8점 이상 · 시장 상승 추세 · 종목 상승 추세 · 변동성 보통 · 경제 일정/수급에 걸린 것 없음 · 취소 안 됨
#   - 국장 매수 타점이 '쉼' 상태가 아님 (보내기 직전에 다시 확인)
#   - 가격이 매수 기준가에 실제로 닿았고, 지금도 기준가 근처(+1% 안)이고, 손절가 위
#   - 같은 종목을 이미 이 규칙으로 들고 있지 않음
# 팔 때 (research.sim_trend 와 같은 규칙: 절반 매도 없이 추세를 따라감)
#   - 처음 손절가에서 시작 → 날이 바뀔 때마다 '산 뒤 가장 높은 종가 − ATR×3'으로 손절가를 올림 (내리지 않음)
#   - 손절가에 닿거나 40거래일이 지나면 정리 알림
# 과거 테스트(2024-01~2026-12, 145번, 비용 포함): 평균 +2.7% · 이익으로 끝난 비율 26%. 앞으로도 그렇다는 뜻은 아니에요.
#
# 기록은 kv 'prime' (산 가격 · 판 가격 · 같은 기간 KODEX 200). 공개 실행 기록에는 개수만 남겨요.

from datetime import timedelta

import pandas as pd

import app_bridge as ab
import price_watch as pw

try:
    import buy_gate
except Exception:
    buy_gate = None

KEY = "prime"
MARKET = "kr"
INDEX = "069500.KS"
MIN_SCORE = 8
NEED = ("시장", "추세", "변동성")          # 반드시 통과
NOT_BAD = ("일정", "수급")                 # 확인됐는데 나쁘면 제외 (정보가 없으면 통과)
NEAR = 0.01                                # 기준가보다 이만큼까지만 '지금'으로 봄
WAIT = timedelta(hours=52)                 # 매수가 도착 알림과 같은 대기 시간
TREND_ATR, TREND_DAYS = 3.0, 40
KEEP = 300                                 # 끝난 기록 보관 개수


def fits(a):
    """조건을 모두 통과한 매수 알림인가 (가격 · 시장 쉼 상태는 따로)"""
    f = a.get("flags")
    if a.get("market") != MARKET or not isinstance(f, dict) or "cancel" in f:
        return False
    try:
        ok = float(a["buy"]) > float(a["stop"]) > 0 and float(a.get("trail") or 0) > 0 and int(a.get("score") or 0) >= MIN_SCORE
    except (TypeError, ValueError, KeyError):
        return False
    return ok and all(f.get(k) is True for k in NEED) and all(f.get(k) is not False for k in NOT_BAD)


def gate_open(rt, book, now):
    """국장 매수 타점이 켜져 있나 · 모르면 안 보냄"""
    return buy_gate is not None and buy_gate.judge(rt, book, MARKET, now)[0] is False


def frame(df, now):
    """5분봉 → 시간순 · UTC 정리. 시세가 45분 넘게 멈췄으면 None"""
    if df is None or df.empty:
        return None
    d = df.dropna(subset=["Close"]).copy()
    if d.empty:
        return None
    d.index = pd.DatetimeIndex([pw._ts(t) for t in d.index])
    d = d.sort_index()
    return None if pd.Timestamp(now) - d.index[-1] > pw.STALE else d


def last_px(d):
    return None if d is None else float(d["Close"].iloc[-1])


def follow(it, d, tz, now):
    """들고 있는 자리 하나를 한 번 진행 → (새 상태, 끝났으면 이유 'stop'·'time' 아니면 None)"""
    it = dict(it)
    dates = pd.Index(d.index.tz_convert(tz).strftime("%Y-%m-%d"))
    today = dates[-1]
    entry_day = pd.Timestamp(it["at"]).tz_convert(tz).strftime("%Y-%m-%d")
    # 1) 끝난 날의 종가를 반영해서 손절가 올리기
    for day in sorted(set(dates)):
        if day >= today or day < entry_day or day <= (it.get("day") or ""):
            continue
        close = float(d["Close"][dates == day].iloc[-1])
        it["hc"] = max(float(it.get("hc") or 0), close)
        it["n"] = int(it.get("n") or 0) + 1
        it["day"] = day
        it["stop"] = max(float(it["stop"]), it["hc"] - TREND_ATR * float(it["atr"]))
    # 2) 마지막 확인 뒤의 봉에서 손절가에 닿았나 (산 봉은 뺌)
    since = max(pw._ts(it["at"]) + timedelta(minutes=5), pw._ts(it.get("chk") or it["at"]) - 2 * pw.LOOK)
    w = d[(d.index >= since) & (dates == today)]
    px = last_px(d)
    it["chk"] = pd.Timestamp(now).isoformat()
    if len(w):
        lows = w["Low"].fillna(w["Close"]) if "Low" in w else w["Close"]
        if float(lows.min()) <= it["stop"]:
            it["xp"] = min(px, float(it["stop"]))
            return it, "stop"
    if it.get("n", 0) >= TREND_DAYS:
        it["xp"] = px
        return it, "time"
    return it, None


def buy_text(a, px):
    m, stop = a["market"], float(a["stop"])
    return "\n".join([f"🟢 지금 살 자리 · {a.get('name') or a['yt']}",
                      f"조건 모두 통과 + 매수가 도착. 지금 {pw.money(m, px)}",
                      f"손절 {pw.money(m, stop)} ({(stop / px - 1) * 100:.1f}%) · 꼭 같이 걸어 두세요",
                      f"{pw.money(m, float(a['buy']) * (1 + NEAR))} 넘으면 따라 사지 마세요",
                      "과거엔 4번 중 3번이 손실로 끝났어요. 잃어도 되는 만큼만"])


def sell_text(it, why):
    m, px = MARKET, float(it["xp"])
    r = (px / float(it["e"]) - 1) * 100
    head = "🔴 지금 팔 자리" if why == "stop" else "⏰ 정리할 때"
    line = f"올려 온 손절가 {pw.money(m, float(it['stop']))}에 닿았어요" if why == "stop" else f"산 지 {TREND_DAYS}거래일이 됐어요"
    return "\n".join([f"{head} · {it['name']}", line, f"산 가격 {pw.money(m, float(it['e']))} → {pw.money(m, px)} ({r:+.1f}%)",
                      "'지금 살 자리'로 산 것만 해당해요"])


def send(rt, text):
    rt.send_short(rt.base.get_access_token(), text)


def run(rt, book, now, rows):
    """rows: 최근 매수 알림들 → (이 규칙이 맡은 알림 번호들, 엔진 기록용 짧은 문구)"""
    kv = ab.get_kv(KEY) or {}
    items = dict(kv.get("open") or {})
    closed = list(kv.get("closed") or [])
    mine = set(items) | {str(c.get("id")) for c in closed}
    if not rt.is_open(MARKET, now):
        return mine, f" · 살 자리 보유 {len(items)}개" if items else ""
    held = {it["yt"] for it in items.values()}
    out_at = {c["yt"]: pw._ts(c["xt"]) for c in closed}          # 판 종목은 판 뒤에 새로 나온 알림만
    cands = []
    if gate_open(rt, book, now):
        cands = [a for a in rows if str(a["id"]) not in mine and fits(a) and a["yt"] not in held
                 and not (a["yt"] in out_at and pw._ts(a["created_at"]) <= out_at[a["yt"]])
                 and timedelta(0) <= pd.Timestamp(now) - pw._ts(a["created_at"]) <= WAIT]
    if not items and not cands:
        return mine, ""
    want = [{"yt": y, "market": MARKET} for y in sorted(held | {a["yt"] for a in cands} | {INDEX})]
    raw = pw.live_data(rt, want, now)
    data = {y: frame(raw.get(y), now) for y in {w["yt"] for w in want}}
    ix = last_px(data.get(INDEX))
    tz, bought, sold, failed = rt.TZ[MARKET], 0, 0, 0

    def save():
        ab.put_kv(KEY, {"at": now.isoformat(), "open": items, "closed": closed[-KEEP:]})

    # 1) 들고 있는 자리
    for i, it in list(items.items()):
        d = data.get(it["yt"])
        if d is None:
            continue
        new, why = follow(it, d, tz, now)
        if why is None:
            items[i] = new
            continue
        done = {**new, "id": i, "why": why, "xt": now.isoformat(), "ix1": ix,
                "ret": round((float(new["xp"]) / float(new["e"]) - 1 - rt.FEE) * 100, 2)}
        items.pop(i)
        closed.append(done)
        save()                                       # 먼저 저장하고 보내요 (같은 알림이 되풀이되지 않게)
        try:
            send(rt, sell_text(new, why))
            sold += 1
        except Exception:                            # 못 보냈으면 되돌려서 다음 실행에 다시
            closed.pop()
            items[i] = it
            failed += 1
    # 2) 새로 살 자리 (같은 종목은 가장 최근 알림 하나만)
    for a in sorted(cands, key=lambda x: int(x["id"]), reverse=True):
        if a["yt"] in {it["yt"] for it in items.values()}:
            continue
        d, buy, stop = data.get(a["yt"]), float(a["buy"]), float(a["stop"])
        px = pw.touched(d, "down", buy, pw._ts(a["created_at"]) + timedelta(minutes=5), now) if d is not None else None
        if px is None or px <= stop or px > buy * (1 + NEAR):
            continue
        i = str(a["id"])
        items[i] = {"yt": a["yt"], "name": a.get("name") or a["yt"], "at": now.isoformat(), "e": px, "stop": stop, "stop0": stop,
                    "atr": float(a["trail"]) / rt.TRAIL_ATR, "ix0": ix, "n": 0}
        save()
        try:
            send(rt, buy_text(a, px))
            mine.add(i)
            bought += 1
        except Exception:
            items.pop(i)
            failed += 1
    save()
    note = f" · 살 자리 보유 {len(items)}개"
    note += f" · 살 자리 알림 {bought}건" if bought else ""
    note += f" · 팔 자리 알림 {sold}건" if sold else ""
    note += f" · 살 자리 알림 실패 {failed}건" if failed else ""
    return mine, note

# ---- 파일 끝 ----
