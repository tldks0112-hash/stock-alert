# 매수가 도착 알림 (2026-12-06 추가)
# 매수 알림이 온 뒤 가격이 실제로 '매수 기준가'까지 내려오면 한 번 더 알려 줘요. 알림 때 바로 못 샀거나
# 기준가까지 기다리던 사람이 그 자리를 놓치지 않게 하려는 기능이에요.
#   - 5분마다 엔진 끝에 돌고, 장이 열린 시장만 봐요 (국장 네이버 실시간 · 미장 프리·애프터마켓 포함 · 코인 24시간)
#   - 알림 때 가격이 매수 기준가보다 위였던 알림만 (이미 그 자리였던 알림은 빼요)
#   - 모의 투자와 같은 기준: 알림 뒤 1시간봉 16개 안에 닿을 때만. 손절가 아래로 이미 내려갔거나 취소된 신호는 안 보내요
#   - 알림 하나에 한 번만 (서버에 '도착' 표시를 먼저 남기고, 처음 남긴 경우에만 보내요)
#   - 앱: 그 매수 알림을 받는 설정의 휴대폰에 푸시 ('알림 설정 → 매수가 도착 알림'을 끈 휴대폰은 빼요)
#   - 카톡: 처음 매수 알림을 카톡으로 받은 경우에만 주인에게. 비밀값 ALERT_SETTINGS에 "카톡_매수가_도착": false 면 꺼요
# 공개 실행 기록에는 개수만 남기고, 종목 이름·가격은 찍지 않아요.

import time
from datetime import timedelta

import pandas as pd

import app_bridge as ab
import price_watch as pw

NEW_WINDOW = {"kr": timedelta(hours=52), "us": timedelta(hours=52), "crypto": timedelta(hours=16)}   # 모의 투자 결과가 아직 없을 때
MAX_AGE = timedelta(days=7)
GAP = 0.001                       # 알림 때 가격이 기준가보다 0.1% 넘게 위였던 알림만
MAX_TICKERS = 80
MAX_FIRE = 20                     # 한 번에 보내는 최대 개수 (나머지는 다음 실행에)
KAKAO_KEEP = timedelta(days=8)


def money(market, v):
    return pw.money(market, float(v))


def remember_kakao(book, alerts, now):
    """이번에 카톡으로 보낸 매수 알림의 앱 번호를 기억 (나중에 매수가 도착 카톡을 보낼지 정할 때) — 종목 이름은 안 남김"""
    tk = book["flags"].setdefault("tk", {})
    for a in alerts:
        if a.get("side") == "buy" and a.get("kakao") and a.get("app_id"):
            tk[str(a["app_id"])] = now.isoformat()
    cut = (now - KAKAO_KEEP).isoformat()
    for k in [k for k, v in tk.items() if not isinstance(v, str) or v < cut]:
        tk.pop(k, None)


def waiting(a, now):
    """아직 '매수 기준가를 기다리는' 알림인가"""
    f = a.get("flags")
    if not isinstance(f, dict) or f.get("cancel") or f.get("touch"):
        return False
    try:
        price, buy, stop = float(a["price"]), float(a["buy"]), float(a["stop"])
    except (TypeError, ValueError, KeyError):
        return False
    if not (price > buy * (1 + GAP) and buy > stop > 0):
        return False
    age = pd.Timestamp(now) - pd.Timestamp(a["created_at"]).tz_convert("UTC")
    out = a.get("out")
    if isinstance(out, dict) and out.get("st"):
        return out["st"] == "wait" and age <= MAX_AGE           # 1시간마다 도는 모의 투자 계산이 '아직 기다리는 중'이라고 한 것만
    return age <= NEW_WINDOW.get(a["market"], NEW_WINDOW["kr"])


def push_of(a, last, session_name=""):
    m = a["market"]
    body = f"매수 기준가 {money(m, a['buy'])}에 닿았어요 · 지금 {money(m, last)}" + (f" ({session_name})" if session_name else "") + \
           f"\n손절 {money(m, a['stop'])} · 매도 {money(m, a['sell'])} · 사기 전에 차트를 한 번 더 보세요"
    return {"title": f"🎯 매수가 도착 · {a.get('name') or a['yt']}", "body": body, "url": f"./#/alert/{a['id']}", "tag": f"t{a['id']}"}


def kakao_of(rt, a, last, session_name=""):
    m = a["market"]
    lines = [f"🎯 매수가 도착 · {a.get('name') or a['yt']}",
             f"매수 기준가 {money(m, a['buy'])}에 닿았어요. 지금 {money(m, last)}" + (f" ({session_name})" if session_name else ""),
             f"손절 {money(m, a['stop'])} · 매도 {money(m, a['sell'])}",
             "알림 뒤 시간이 지났으니 차트를 한 번 더 보고 정하세요"]
    text = "\n".join(lines)
    while rt.u16len(text) > 200 and len(lines) > 2:              # 카톡 200자 제한
        lines.pop()
        text = "\n".join(lines)
    return text


def run(rt, book, now):
    if not ab.enabled():
        return ""
    rows = ab.buy_alerts_since(now - MAX_AGE)
    wait = [a for a in rows if waiting(a, now)]
    if not wait:
        return ""
    live = [a for a in wait if pw.watching(rt, a["market"], now)]
    if not live:
        return f" · 매수가 도착 대기 {len(wait)}개"
    yts = []
    for a in live:                                                # 최근 알림 종목부터
        if a["yt"] not in yts:
            yts.append(a["yt"])
    yts = set(yts[:MAX_TICKERS])
    live = [a for a in live if a["yt"] in yts]
    data = pw.live_data(rt, live, now)
    hits = []
    for a in live:
        try:
            since = pd.Timestamp(a["created_at"]).tz_convert("UTC") + timedelta(minutes=5)   # 알림이 나온 봉은 빼요
            last = pw.touched(data.get(a["yt"]), "down", float(a["buy"]), since, now)
        except Exception:
            last = None
        if last is not None and last > float(a["stop"]):         # 손절가 아래로 빠진 경우는 안 보냄
            hits.append((a, last))
    if not hits:
        return f" · 매수가 도착 대기 {len(wait)}개"
    tk = book["flags"].get("tk") or {}
    use_kakao = rt.S.get("카톡_매수가_도착", True)
    subs = None
    fired = pushed = kakao = 0
    token = None
    for a, last in hits[:MAX_FIRE]:
        sname = pw.us_name(rt, now) if a["market"] == "us" else ""
        try:
            first = ab.touch_alert(a["id"], {"at": now.isoformat(), "px": float(last)})
        except Exception as e:
            rt.log(f"매수가 도착 표시 실패 ({ab.why(e)})")
            continue
        if not first:
            continue
        fired += 1
        if ab.VAPID_PRIVATE:
            try:
                if subs is None:                                  # '매수가 도착 알림'을 끈 휴대폰은 빼요
                    subs = [s for s in ab.get_subs() if (s.get("prefs") or {}).get("touch", True) is not False]
                row = {k: a.get(k) for k in ("market", "side", "score", "grade", "misses", "flags")}
                n, _ = ab.send_push(subs, [(row, push_of(a, last, sname))], now)
                pushed += n
            except Exception as e:
                rt.log(f"매수가 도착 푸시 실패 ({ab.why(e)})")
        if use_kakao and str(a["id"]) in tk:
            try:
                token = token or rt.base.get_access_token()
                rt.send_short(token, kakao_of(rt, a, last, sname))
                kakao += 1
                time.sleep(1)
            except Exception as e:
                rt.log(f"매수가 도착 카톡 실패 ({type(e).__name__})")
    return f" · 매수가 도착 {fired}건 (푸시 {pushed}건 · 카톡 {kakao}건)" if fired else f" · 매수가 도착 대기 {len(wait)}개"
