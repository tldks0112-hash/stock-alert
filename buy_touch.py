# 매수가 도착 알림 (2026-12-06 추가) + 매도가·손절가 도착 알림 (2026-12-06 저녁 추가)
# 매수 알림이 온 뒤 가격이 실제로 '매수 기준가'까지 내려오면 한 번 더 알려 줘요. 알림 때 바로 못 샀거나
# 기준가까지 기다리던 사람이 그 자리를 놓치지 않게 하려는 기능이에요.
#   - 5분마다 엔진 끝에 돌고, 장이 열린 시장만 봐요 (국장 네이버 실시간 · 미장 프리·애프터마켓 · 데이마켓(나스닥 야간 세션) 포함 · 코인 24시간)
#   - 알림 때 가격이 매수 기준가보다 위였던 알림만 (이미 그 자리였던 알림은 빼요)
#   - 모의 투자와 같은 기준: 알림 뒤 1시간봉 16개 안에 닿을 때만. 손절가 아래로 이미 내려갔거나 취소된 신호는 안 보내요
#   - 알림 하나에 한 번만 (서버에 '도착' 표시를 먼저 남기고, 처음 남긴 경우에만 보내요)
# 매수가에 도착한(= 알림대로 샀다고 보는) 신호는 그 뒤 '팔 자리'도 알려 줘요 (백테스트·모의 투자와 같은 규칙):
#   - 손절가에 닿으면 🛑 손절가 도착 · 매도 기준가에 닿으면 🎯 매도가 도착
#   - 반 매도를 켠 알림: 매도 기준가에서 '절반 팔 자리' → 그 뒤 고점에서 ATR×2(알림의 trail) 빠지거나
#     산 가격까지 내려오면 '나머지 팔 자리'
#   - 14일 동안 둘 다 안 닿으면 ⏰ 정리할 때 (반 매도 뒤 나머지는 60일)
#   - 단계마다 한 번만 (서버 flags.exit 단계를 '지금 단계일 때만' 바꾸고, 바꾼 경우에만 보내요)
# 같은 종목에 알림이 여러 개 진행 중이면 (2026-12-10):
#   - 같은 실행에서 같은 종목 · 같은 단계(도착 · 손절 · 매도 …)는 푸시 · 카톡을 한 번으로 묶어서 보내요
#   - 같은 종목 · 같은 단계를 6시간 안에 이미 알렸으면 표시만 바꾸고 또 울리지 않아요 (앱 화면에는 그대로 보여요)
# 받는 곳: 앱은 그 매수 알림을 받는 설정의 휴대폰 (알림 설정에서 '매수가 도착' · '매도가·손절가 도착'을 각각 끌 수 있어요)
#          카톡은 처음 매수 알림을 카톡으로 받은 경우에만 주인에게.
#          비밀값 ALERT_SETTINGS에 "카톡_매수가_도착": false / "카톡_매도가_도착": false 면 카톡만 꺼요
# 공개 실행 기록에는 개수만 남기고, 종목 이름·가격은 찍지 않아요.

import time
from datetime import timedelta

import pandas as pd
import requests

import app_bridge as ab
import price_watch as pw

try:                                   # 지금 살 자리 알림 (시안님 텔레그램 전용 · 파일이 없어도 그대로)
    import prime_buy
except Exception:
    prime_buy = None

NEW_WINDOW = {"kr": timedelta(hours=52), "us": timedelta(hours=52), "crypto": timedelta(hours=16)}   # 모의 투자 결과가 아직 없을 때
MAX_AGE = timedelta(days=7)
EXIT_AGE = timedelta(days=62)     # 매도가·손절가는 산 뒤 최대 60일까지 봐요
GAP = 0.001                       # 알림 때 가격이 기준가보다 0.1% 넘게 위였던 알림만
MAX_TICKERS = 80
MAX_FIRE = 20                     # 한 번에 보내는 최대 개수 (나머지는 다음 실행에)
KAKAO_KEEP = timedelta(days=70)
FINAL_X = ("stop", "sell", "be", "trail", "time")
QUIET_SAME = timedelta(hours=6)   # 같은 종목 · 같은 단계를 다시 울리지 않는 시간


def money(market, v):
    return pw.money(market, float(v))


def _ts(x):
    t = pd.Timestamp(x)
    return t.tz_localize("UTC") if t.tzinfo is None else t.tz_convert("UTC")


def fetch(since):
    r = ab._check(requests.get(f"{ab.URL}/rest/v1/alerts", timeout=15, headers=ab._headers(), params={
        "select": "id,created_at,market,yt,name,side,price,buy,stop,sell,trail,half,score,grade,misses,flags,out",
        "side": "eq.buy", "created_at": f"gte.{since.isoformat()}", "order": "created_at.desc", "limit": "1000"}))
    return [x for x in r.json() if x.get("yt") and x.get("buy") and x.get("stop") and x.get("sell")]


def remember_kakao(book, alerts, now):
    """이번에 카톡으로 보낸 매수 알림의 앱 번호를 기억 (나중에 도착 카톡을 보낼지 정할 때) — 종목 이름은 안 남김"""
    tk = book["flags"].setdefault("tk", {})
    for a in alerts:
        if a.get("side") == "buy" and a.get("kakao") and a.get("app_id"):
            tk[str(a["app_id"])] = now.isoformat()
    cut = (now - KAKAO_KEEP).isoformat()
    for k in [k for k, v in tk.items() if not isinstance(v, str) or v < cut]:
        tk.pop(k, None)


# ---------- 1단계: 매수가 도착 ----------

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
    age = pd.Timestamp(now) - _ts(a["created_at"])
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
    return fit(rt, lines)


def fit(rt, lines):
    text = "\n".join(lines)
    while rt.u16len(text) > 200 and len(lines) > 2:              # 카톡 200자 제한
        lines = lines[:-1]
        text = "\n".join(lines)
    return text


# ---------- 2단계: 매도가 · 손절가 도착 ----------

def entry_of(a):
    """알림대로 샀다고 보는 시각 · 가격: 매수가 도착 표시가 있으면 그때 매수 기준가에, 아니면 모의 투자 계산의 산 시각 · 가격"""
    try:
        return _entry(a)
    except (TypeError, ValueError, KeyError):
        return None


def _entry(a):
    f = a.get("flags") if isinstance(a.get("flags"), dict) else {}
    if f.get("cancel"):
        return None
    t = f.get("touch")
    if isinstance(t, dict) and t.get("at"):
        return _ts(t["at"]), float(a["buy"])
    o = a.get("out")
    if isinstance(o, dict) and o.get("st") == "open" and o.get("f") and o.get("e") and not o.get("h") and not f.get("exit"):
        return _ts(o["f"]), float(o["e"])                       # 기능이 생기기 전에 산 것 (반 매도 전 단계만)
    return None


def exit_state(a):
    f = a.get("flags") if isinstance(a.get("flags"), dict) else {}
    x = f.get("exit")
    return x if isinstance(x, dict) else {}


def window(df, since, now):
    """since 뒤 · 마지막 봉 기준 최근 15분의 5분봉 (시세가 45분 넘게 멈췄으면 None)"""
    if df is None or df.empty:
        return None
    d = df.dropna(subset=["Close"])
    if d.empty:
        return None
    idx = pd.DatetimeIndex([_ts(t) for t in d.index])
    if pd.Timestamp(now) - idx[-1] > pw.STALE:
        return None
    d = d.copy()
    d.index = idx
    start = max(_ts(since), idx[-1] - pw.LOOK)
    return d[d.index >= start]


def exit_step(a, df, now, hold_days, run_days):
    """→ (새 단계 dict 또는 None, 지금 가격 또는 None, 알릴지). 단계: '' → stop · sell · half · time / half → be · trail · time"""
    x, (et, entry) = exit_state(a), entry_of(a)
    st = x.get("st", "")
    stop, sell = float(a["stop"]), float(a["sell"])
    trail = float(a.get("trail") or 0)
    half = bool(a.get("half")) and trail > 0
    since = _ts(x["at"]) if x.get("at") else et + timedelta(minutes=5)
    w = window(df, since, now)
    if w is None:
        return None, None, False
    last = float(w["Close"].iloc[-1]) if len(w) else float(df.dropna(subset=["Close"])["Close"].iloc[-1])
    base = {"at": pd.Timestamp(now).isoformat(), "px": round(last, 6)}
    if st == "":
        if pd.Timestamp(now) > et + timedelta(days=hold_days):
            return {**base, "st": "time", "d": hold_days}, last, True
        for _, b in w.iterrows():
            lo = float(b.get("Low", b["Close"])) if pd.notna(b.get("Low")) else float(b["Close"])
            hi = float(b.get("High", b["Close"])) if pd.notna(b.get("High")) else float(b["Close"])
            if lo <= stop:                                        # 같은 봉에서 둘 다 닿으면 손절로 (보수적으로 · 백테스트와 같게)
                return {**base, "st": "stop", "lv": stop}, last, True
            if hi >= sell:
                if half:
                    return {**base, "st": "half", "lv": sell, "peak": max(hi, sell), "e": entry, "h": base["at"]}, last, True
                return {**base, "st": "sell", "lv": sell}, last, True
        return None, last, False
    if st == "half":
        if pd.Timestamp(now) > et + timedelta(days=run_days):
            return {**x, **base, "st": "time", "d": run_days}, last, True
        e = float(x.get("e") or entry)
        peak = float(x.get("peak") or sell)
        for _, b in w.iterrows():
            lo = float(b["Low"]) if pd.notna(b.get("Low")) else float(b["Close"])
            hi = float(b["High"]) if pd.notna(b.get("High")) else float(b["Close"])
            level = max(e, peak - trail)
            if lo <= level:
                return {**x, **base, "st": "be" if level <= e * 1.0001 else "trail", "lv": level, "peak": peak}, last, True
            peak = max(peak, hi)
        if peak > float(x.get("peak") or 0) * 1.0001:              # 고점만 새로 (알림 없이)
            return {**x, "peak": peak}, last, False
        return None, last, False
    return None, last, False


EXIT_TITLE = {"stop": "🛑 손절가 도착", "sell": "🎯 매도가 도착", "half": "🎯 1차 매도가 도착", "be": "↩️ 본전 자리",
              "trail": "📉 나머지 매도 자리", "time": "⏰ 정리할 때"}


def exit_lines(a, x, last):
    m, st = a["market"], x["st"]
    lv = x.get("lv")
    if st == "stop":
        return [f"손절가 {money(m, lv)}에 닿았어요 · 지금 {money(m, last)}", "계획대로라면 손절할 자리예요. 손실을 키우지 않는 게 먼저예요"]
    if st == "sell":
        return [f"매도 기준가 {money(m, lv)}에 닿았어요 · 지금 {money(m, last)}", "계획대로라면 팔 자리예요"]
    if st == "half":
        return [f"1차 매도가 {money(m, lv)}에 닿았어요 · 지금 {money(m, last)}",
                f"계획대로라면 절반을 팔고, 나머지 손절가는 산 가격 {money(m, x.get('e') or a['buy'])}으로 올려요"]
    if st == "be":
        return [f"1차 매도 뒤 산 가격 {money(m, lv)}까지 내려왔어요 · 지금 {money(m, last)}", "계획대로라면 나머지 절반을 정리할 자리예요"]
    if st == "trail":
        return [f"고점 {money(m, x.get('peak'))}에서 {money(m, float(x['peak']) - float(lv))} 빠졌어요 · 지금 {money(m, last)}",
                "계획대로라면 나머지 절반을 팔 자리예요"]
    rest = "나머지 절반을" if x.get("e") else ""
    return [f"산 지 {x.get('d', 14)}일이 지나도록 매도가·손절가에 안 닿았어요 · 지금 {money(m, last)}",
            f"계획대로라면 {rest + ' ' if rest else ''}지금 가격에 정리해요"]


def exit_push(a, x, last, session_name=""):
    ls = exit_lines(a, x, last)
    if session_name:
        ls[0] += f" ({session_name})"
    return {"title": f"{EXIT_TITLE[x['st']]} · {a.get('name') or a['yt']}", "body": "\n".join(ls), "url": f"./#/alert/{a['id']}", "tag": f"x{a['id']}"}


def exit_kakao(rt, a, x, last, session_name=""):
    ls = exit_lines(a, x, last)
    if session_name:
        ls[0] += f" ({session_name})"
    return fit(rt, [f"{EXIT_TITLE[x['st']]} · {a.get('name') or a['yt']}"] + ls + ["참고용 · 실제 주문은 직접 확인하고 하세요"])


def levels(m, vals, n=3):
    """가격 여러 개 → '$252.84 · $252.14 외 1개' (같은 값은 하나로 · 높은 것부터)"""
    vs = sorted({round(float(v), 6) for v in vals if v is not None}, reverse=True)
    t = " · ".join(money(m, v) for v in vs[:n])
    return t + (f" 외 {len(vs) - n}개" if len(vs) > n else "")


def group_texts(rt, kind, st, group, last, session_name=""):
    """같은 종목 알림 여러 개를 한 번에 알릴 때의 (푸시, 카톡 글)"""
    a0 = max(group, key=lambda a: int(a["id"]))                 # 가장 최근 알림 화면으로
    m, n, name = a0["market"], len(group), a0.get("name") or a0["yt"]
    sess = f" ({session_name})" if session_name else ""
    if kind == "t":
        title = f"🎯 매수가 도착 · {name} (알림 {n}개)"
        l1 = f"같은 종목 매수 알림 {n}개의 기준가 {levels(m, [a['buy'] for a in group])}에 닿았어요 · 지금 {money(m, last)}{sess}"
        l2 = f"손절 {levels(m, [a['stop'] for a in group])} · 사기 전에 차트를 한 번 더 보세요"
        tag = f"t{a0['id']}"
    else:
        xs = [exit_state(a) for a in group]
        lv = levels(m, [x.get("lv") for x in xs]) if st != "time" else ""
        title = f"{EXIT_TITLE[st]} · {name} (알림 {n}개)"
        l1 = {"stop": f"손절가 {lv}에 닿았어요", "sell": f"매도 기준가 {lv}에 닿았어요", "half": f"1차 매도가 {lv}에 닿았어요",
              "be": "1차 매도 뒤 산 가격까지 내려왔어요", "trail": "1차 매도 뒤 고점에서 많이 빠졌어요",
              "time": "산 지 오래 지나도록 매도가 · 손절가에 안 닿았어요"}[st] + f" · 지금 {money(m, last)}{sess}"
        l2 = {"stop": f"같은 종목 알림 {n}개 모두 계획대로라면 손절할 자리예요", "sell": f"같은 종목 알림 {n}개 모두 계획대로라면 팔 자리예요",
              "half": "계획대로라면 각각 절반을 팔고, 나머지 손절가는 산 가격으로 올려요",
              "be": f"같은 종목 알림 {n}개의 나머지 절반을 정리할 자리예요", "trail": f"같은 종목 알림 {n}개의 나머지 절반을 팔 자리예요",
              "time": f"같은 종목 알림 {n}개 모두 계획대로라면 지금 가격에 정리해요"}[st]
        tag = f"x{a0['id']}"
    push = {"title": title, "body": l1 + "\n" + l2, "url": f"./#/alert/{a0['id']}", "tag": tag}
    return push, fit(rt, [title, l1, l2, "참고용 · 실제 주문은 직접 확인하고 하세요"])


def recently_told(rows, a, kind, st, now):
    """같은 종목의 다른 알림이 같은 단계를 6시간 안에 이미 알렸나"""
    cut = pd.Timestamp(now) - QUIET_SAME
    for b in rows:
        if b is a or b["yt"] != a["yt"] or b["id"] == a["id"]:
            continue
        f = b.get("flags") if isinstance(b.get("flags"), dict) else {}
        x = f.get("touch") if kind == "t" else (f.get("exit") if isinstance(f.get("exit"), dict) and f["exit"].get("st") == st else None)
        if isinstance(x, dict) and x.get("at"):
            try:
                if _ts(x["at"]) >= cut:
                    return True
            except (TypeError, ValueError):
                pass
    return False


def set_exit(i, expect, x):
    return int(ab.rpc("engine_alert_exit", {"p_id": int(i), "p_expect": expect, "p_exit": x}) or 0) == 1


# ---------- 실행 ----------

def run(rt, book, now):
    if not ab.enabled():
        return ""
    rows = fetch(now - EXIT_AGE)
    wait = [a for a in rows if waiting(a, now)]
    hold = [a for a in rows if entry_of(a) and exit_state(a).get("st", "") not in FINAL_X]
    prime_ids, pnote = set(), ""
    try:                                                         # 조건을 모두 통과한 자리: 따로 알리고, 파는 규칙도 따로 따라가요
        if prime_buy:
            prime_ids, pnote = prime_buy.run(rt, book, now, rows)
    except Exception as e:
        rt.log(f"살 자리 알림 실패 ({ab.why(e)})")
        pnote = " · 살 자리 알림 실패"
    if not wait and not hold:
        return pnote
    live_w = [a for a in wait if pw.watching(rt, a["market"], now)]
    live_h = [a for a in hold if pw.watching(rt, a["market"], now)]
    yts = []
    for a in live_w + live_h:                                     # 최근 알림 종목부터
        if a["yt"] not in yts:
            yts.append(a["yt"])
    yts = set(yts[:MAX_TICKERS])
    live = [a for a in live_w + live_h if a["yt"] in yts]
    pw.live_data.night = None
    data = pw.live_data(rt, live, now) if live else {}
    nn = getattr(pw.live_data, "night", None)            # 데이마켓(나스닥 야간 세션) 시세를 몇 종목 받았나 (개수만)
    nnote = "" if nn is None else f" · 데이마켓 시세 {nn}종목" if nn >= 0 else " · 데이마켓 시세 못 받음"
    tk = book["flags"].get("tk") or {}
    ctx = {"subs": {}, "token": None, "pushed": 0, "kakao": 0}

    def deliver(group, push, text, pref, kakao_on):
        """group: 같이 알리는 알림들 (보통 1개) · 휴대폰마다 그중 받는 설정인 알림이 하나라도 있으면 한 번만"""
        if ab.VAPID_PRIVATE:
            try:
                if pref not in ctx["subs"]:                       # 그 알림을 끈 휴대폰은 빼요
                    ctx["subs"][pref] = [s for s in ab.get_subs() if (s.get("prefs") or {}).get(pref, True) is not False]
                rows_ = [{k: a.get(k) for k in ("market", "side", "score", "grade", "misses", "flags")} for a in group]
                if len(rows_) == 1:
                    n, _ = ab.send_push(ctx["subs"][pref], [(rows_[0], push)], now)
                    ctx["pushed"] += n
                else:
                    for s in ctx["subs"][pref]:
                        row = next((r for r in rows_ if ab.wants(s.get("prefs"), r, now)), None)
                        if row is not None:
                            n, _ = ab.send_push([s], [(row, push)], now)
                            ctx["pushed"] += n
            except Exception as e:
                rt.log(f"도착 알림 푸시 실패 ({ab.why(e)})")
        if kakao_on and any(str(a["id"]) in tk and str(a["id"]) not in prime_ids for a in group):
            try:
                ctx["token"] = ctx["token"] or rt.base.get_access_token()
                rt.send_short(ctx["token"], text)
                ctx["kakao"] += 1
                time.sleep(1)
            except Exception as e:
                rt.log(f"도착 알림 카톡 실패 ({type(e).__name__})")

    fired = xfired = quiet = 0
    events = []                                                  # (종류, 종목, 단계, 알림, 지금 가격, 장 이름, 단계 내용)
    # 1) 매수가 도착
    for a in [a for a in live if a in live_w]:
        if fired >= MAX_FIRE:
            break
        try:
            since = _ts(a["created_at"]) + timedelta(minutes=5)   # 알림이 나온 봉은 빼요
            last = pw.touched(data.get(a["yt"]), "down", float(a["buy"]), since, now)
        except Exception:
            last = None
        if last is None or last <= float(a["stop"]):             # 손절가 아래로 빠진 경우는 안 보냄
            continue
        sname = pw.us_name(rt, now) if a["market"] == "us" else ""
        try:
            if not ab.touch_alert(a["id"], {"at": now.isoformat(), "px": float(last)}):
                continue
        except Exception as e:
            rt.log(f"매수가 도착 표시 실패 ({ab.why(e)})")
            continue
        fired += 1
        events.append(("t", a["yt"], "", a, last, sname, None))
    # 2) 매도가 · 손절가 도착 (이번 실행에 막 도착한 것은 다음 실행부터)
    for a in [a for a in live if a in live_h]:
        if xfired >= MAX_FIRE:
            break
        try:
            x, last, notify = exit_step(a, data.get(a["yt"]), now, rt.HOLD_DAYS, rt.RUN_DAYS)
        except Exception as e:
            rt.log(f"매도가 확인 실패 ({type(e).__name__})")
            continue
        if not x:
            continue
        expect = exit_state(a).get("st", "")
        try:
            if not set_exit(a["id"], expect, x):
                continue
        except Exception as e:
            rt.log(f"매도가 표시 실패 ({ab.why(e)})")
            continue
        if not notify:
            continue
        xfired += 1
        sname = pw.us_name(rt, now) if a["market"] == "us" else ""
        a = {**a, "flags": {**(a.get("flags") if isinstance(a.get("flags"), dict) else {}), "exit": x}}
        events.append(("x", a["yt"], x["st"], a, last, sname, x))
    # 3) 알리기: 같은 종목 · 같은 단계는 한 번으로 묶고, 6시간 안에 이미 알린 건 또 울리지 않아요
    groups = {}
    for ev in events:
        groups.setdefault(ev[:3], []).append(ev)
    for (kind, yt, st), evs in groups.items():
        group = [ev[3] for ev in evs]
        if any(recently_told(rows, g, kind, st, now) for g in group):
            quiet += len(group)
            continue
        last, sname = evs[-1][4], evs[-1][5]
        if len(group) == 1:
            a = group[0]
            push, text = (push_of(a, last, sname), kakao_of(rt, a, last, sname)) if kind == "t" else \
                         (exit_push(a, evs[0][6], last, sname), exit_kakao(rt, a, evs[0][6], last, sname))
        else:
            push, text = group_texts(rt, kind, st, group, last, sname)
        if kind == "t":
            deliver(group, push, text, "touch", rt.S.get("카톡_매수가_도착", True))
        else:
            deliver(group, push, text, "exit", rt.S.get("카톡_매도가_도착", True))
    parts = []
    if fired:
        parts.append(f"매수가 도착 {fired}건")
    if xfired:
        parts.append(f"매도가·손절가 도착 {xfired}건")
    if parts:
        more = f" · 같은 종목 묶음 {len(events) - len(groups)}건" if len(events) > len(groups) else ""
        more += f" · 6시간 안 같은 알림이라 조용히 {quiet}건" if quiet else ""
        return f" · {' · '.join(parts)} (푸시 {ctx['pushed']}건 · 카톡 {ctx['kakao']}건{more})" + nnote + pnote
    return f" · 도착 알림 대기 {len(wait)}개 · 보유 {len(hold)}개" + nnote + pnote
