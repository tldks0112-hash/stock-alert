# 매수 타점 켜짐 · 쉼 상태 — "왜 요즘 매수 알림이 없지?"에 답하고, 다시 켜지면 알려 줘요
#
# 시장마다 매수 타점을 쉬는 이유는 두 가지예요.
#   1) 하락장 보호: 시장 추세(대표 지수 200일·50일 평균과 기울기)가 하락장이면 아주 강한 신호(8점↑)만 남겨요.
#      기본 설정은 '시장' 조건(대표 지수가 200일선 위)도 켜져 있어서, 하락장이거나 200일선 아래면 사실상 매수 타점을 쉬어요.
#   2) 검증된 조건 없음: 주간 연구에서 앞·뒤 기간 모두 이익인 조합이 없으면 그 시장 매수 알림을 쉬어요 (kv presets의 off).
#
# 상태는 kv 'buy_gate'에 저장하고(앱이 읽어요), 쉬다가 다시 켜지거나 켜져 있다가 쉬게 되면
# 시안님 텔레그램 · 앱 푸시로 한 번 알려요. 같은 시장은 3일에 한 번까지만 알려요(하락장 경계에서 들쭉날쭉할 때).
# 공개 실행 기록에는 시장 이름과 개수만 남겨요.

from datetime import datetime, timedelta

import app_bridge as ab

KEY = "buy_gate"
MIN_HOLD = timedelta(days=3)          # 이 기간 넘게 이어진 상태가 바뀔 때만 알림
GAP = timedelta(days=3)               # 같은 시장 알림 최소 간격
FRESH = timedelta(days=4)             # 이보다 오래된 시장 추세는 안 씀 (긴 연휴 대비)
APP_URL = "https://tldks0112-hash.github.io/stock-alert/"
MK_KO = {"kr": "국장", "us": "미장", "crypto": "코인"}
IDX_KO = {"kr": "코스피", "us": "S&P500", "crypto": "비트코인"}


def _iso(s):
    try:
        return datetime.fromisoformat(s)
    except (TypeError, ValueError):
        return None


def judge(rt, book, mk, now):
    """시장 하나 → (쉬는지, 이유 'off'·'down'·'', 대표 지수 200일선 대비 %) · 추세를 모르면 (None, '', None)"""
    off = mk in getattr(rt, "BUY_OFF", set())
    reg = ((book or {}).get("flags", {}).get("regime") or {}).get(mk) or {}
    at = _iso(reg.get("at"))
    st = reg.get("st") if at and now - at <= FRESH else None
    items = reg.get("items") or []
    main = next((x for x in items if x.get("n") == IDX_KO[mk]), items[0] if items else None)
    gap = main.get("gap") if main else None
    rules = getattr(rt, "KAKAO_RULES", None) or {}             # 기본 설정이 '시장' 조건을 쓰면 200일선 아래도 사실상 쉼
    need_mkt = "시장" in ((rules.get(mk) or {}).get("need") or ["시장"])
    below = isinstance(gap, (int, float)) and gap < 0
    down = rt.guard_on(mk, "시장_필터") and (st == "down" or (need_mkt and below))
    if off:
        return True, "off", gap
    if st is None:
        return None, "", gap
    return bool(down), "down" if down else "", gap


def message(mk, paused, why, gap):
    g = f"{IDX_KO[mk]}가 200일 평균보다 {abs(gap):.0f}% {'아래' if gap < 0 else '위'}" if isinstance(gap, (int, float)) else ""
    if not paused:
        title = f"🟢 {MK_KO[mk]} 매수 타점이 다시 켜졌어요"
        body = (f"{g}예요. " if g else "") + "이제 조건에 맞는 매수 타점이 다시 와요. 참고용이에요."
    elif why == "off":
        title = f"⏸ {MK_KO[mk]} 매수 타점을 쉬어요"
        body = "이번 주 검증에서 앞·뒤 기간 모두 이익인 조건이 없었어요. 매주 다시 확인해서 생기면 자동으로 켜요. 매도·손절 알림은 계속 와요."
    else:
        title = f"⏸ {MK_KO[mk]} 매수 타점을 쉬어요 (하락장 보호)"
        body = (f"{g}인 하락장이에요. " if g else "하락장이에요. ") + "아주 강한 신호만 남기고 매수 타점을 쉬어요. 매도·손절 알림은 계속 와요."
    return title, body


def tell(rt, mk, paused, why, gap, now):
    title, body = message(mk, paused, why, gap)
    sent = 0
    try:                                           # 시안님: 텔레그램 (연결 안 됐으면 카톡)
        rt.base.send_kakao(rt.base.get_access_token(), f"{title}\n{body}", link=APP_URL, button="타점노트 열기")
    except Exception as e:
        print(f"매수 상태 알림 실패 ({type(e).__name__})")
    if not ab.enabled() or not getattr(ab, "VAPID_PRIVATE", None):
        return sent
    try:                                           # 앱: 그 시장을 보는 사람 · '매수 쉼·재개 안내'를 끄지 않은 사람
        k = now.astimezone(rt.KST)
        for s in ab.get_subs():
            p = s.get("prefs") or {}
            if p.get("gate") is False:
                continue
            mks = p.get("markets")
            if isinstance(mks, list) and mks and mk not in mks:
                continue
            msg = {"title": title, "body": body, "url": "./#/", "tag": f"gate-{mk}"}
            if p.get("quiet") and k.hour < 7:
                msg["silent"] = True
            res = ab.push_one(s["sub"], msg)
            if res == "ok":
                sent += 1
            elif res == "gone":
                try:
                    ab.delete_sub(s["endpoint"])
                except Exception:
                    pass
    except Exception as e:
        print(f"매수 상태 앱 푸시 실패 ({type(e).__name__})")
    return sent


def run(rt, book, now):
    """5분마다: 시장별 상태를 kv에 쓰고, 오래 이어진 상태가 바뀌면 한 번 알려요 → 엔진 기록용 짧은 문구"""
    if not ab.enabled():
        return ""
    old = ab.get_kv(KEY) or {}
    out, notes = {}, []
    for mk, cats in rt.MARKETS.items():
        if not cats:
            continue
        paused, why, gap = judge(rt, book, mk, now)
        prev = old.get(mk) if isinstance(old.get(mk), dict) else {}
        if paused is None:                         # 추세를 아직 모름 → 예전 상태 그대로
            if prev:
                out[mk] = prev
            continue
        cur = {"paused": paused, "why": why, "gap": gap, "since": prev.get("since") or now.isoformat(),
               "noted": prev.get("noted"), "at": now.isoformat()}
        if "paused" in prev and (prev["paused"] != paused or (paused and prev.get("why") != why)):
            since, noted = _iso(prev.get("since")), _iso(prev.get("noted"))
            long_enough = since is not None and now - since >= MIN_HOLD
            quiet_enough = noted is None or now - noted >= GAP
            if long_enough and quiet_enough and prev["paused"] != paused:
                tell(rt, mk, paused, why, gap, now)
                cur["noted"] = now.isoformat()
                notes.append(f"{MK_KO[mk]} {'쉼' if paused else '재개'} 알림")
            cur["since"] = now.isoformat()
        out[mk] = cur
    strip = lambda d: {m: {k: v for k, v in x.items() if k != "at"} for m, x in d.items() if isinstance(x, dict)}
    last = min((_iso(x.get("at")) for x in old.values() if isinstance(x, dict) and _iso(x.get("at"))), default=None)
    if strip(out) != strip(old) or last is None or now - last >= timedelta(minutes=30):
        ab.put_kv(KEY, out)
    off = [MK_KO[m] for m, v in out.items() if v.get("paused")]
    return (" · 쉼 " + "·".join(off) if off else "") + "".join(" · " + n for n in notes)
