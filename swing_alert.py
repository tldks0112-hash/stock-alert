# 스윙 타점: 며칠~몇 주 들고 가는 매수 신호 (2026-12-19 주간 연구에서 검증된 방법만 써요)
#
#  국장: 코스피가 200일선 위일 때 ① 상승 추세 속 눌림 ② 20일 고점 돌파 + 거래량
#  미장: ③ 급락 눌림 (볼린저 아래 + RSI2 5 미만)
#  코인: 검증됐지만 하락장 해에 크게 잃어서 쉬어요
#
#  흐름
#   1) 장 마감 뒤 하루 한 번 일봉으로 신호 확인 → "내일(국장) / 오늘 밤(미장) 시가 매수 후보" 알림
#   2) 다음 장 시가에 샀다고 기록 → 손절가 = 산 가격 − 2ATR
#   3) 매일 마감 뒤 손절가를 '가장 높은 종가 − 3ATR'까지 올려요 (내리지는 않아요)
#   4) 장중 가격이 손절가에 닿으면 바로 매도 알림 · 40거래일이 지나면 그날 종가로 정리
#   한 시장에 최대 10종목까지만 (연구도 같은 조건으로 계산했어요)
#
#  기록은 앱 서버 kv 'swing_live' (앱 '스윙 타점' 화면이 이걸 읽어요) · 공개 기록에는 숫자만 남겨요

import json
import time
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd

import app_bridge as ab
import swing_research as sr

ON = True
MAXPOS = 10
STRATS = {"kr": [("pull", "up"), ("brk", "up")], "us": [("weak", "any")]}
ATR_STOP, ATR_TRAIL, MAX_DAYS = 2.0, 3.0, 40
SCAN_AFTER = {"kr": 20, "us": 10}                # 정규장 마감 몇 분 뒤에 신호를 볼지 (일봉이 올라올 시간)
SCAN_UNTIL = {"kr": 330, "us": 300}              # 마감 뒤 이 분 안에 일봉이 안 올라오면 그날은 건너뜀
STRAT_KO = {"pull": "상승 추세 속 눌림", "brk": "20일 고점 돌파", "weak": "급락 눌림"}
MK_KO = {"kr": "국장", "us": "미장", "crypto": "코인"}
APP_URL = "https://tldks0112-hash.github.io/stock-alert/#/swing"
# 연구 결과 (2017~2026 · 대형주 · 한 번에 최대 10종목 · 종목당 10% · 수수료 포함) — 앱 화면에 같이 보여요
BT = {"run": "20261219-0521",
      "kr": [{"strat": "pull", "cagr": 16.5, "mdd": 28.3, "win": 43.6, "avg": 3.9, "n": 901, "hold": 22},
             {"strat": "brk", "cagr": 16.7, "mdd": 17.2, "win": 40.5, "avg": 3.4, "n": 613, "hold": 15}],
      "us": [{"strat": "weak", "cagr": 16.7, "mdd": 28.4, "win": 41.0, "avg": 2.6, "n": 1295, "hold": 20}],
      "bh": {"kr": {"cagr": 8.3, "mdd": 48.5, "name": "코스피"}, "us": {"cagr": 13.8, "mdd": 33.7, "name": "S&P500"}}}

KR_NAMES = {"005930.KS": "삼성전자", "000660.KS": "SK하이닉스", "373220.KS": "LG에너지솔루션", "207940.KS": "삼성바이오로직스",
            "005380.KS": "현대차", "000270.KS": "기아", "068270.KS": "셀트리온", "035420.KS": "NAVER", "035720.KS": "카카오",
            "105560.KS": "KB금융", "055550.KS": "신한지주", "012330.KS": "현대모비스", "051910.KS": "LG화학", "006400.KS": "삼성SDI",
            "028260.KS": "삼성물산", "066570.KS": "LG전자", "003550.KS": "LG", "096770.KS": "SK이노베이션", "017670.KS": "SK텔레콤",
            "030200.KS": "KT", "034730.KS": "SK", "015760.KS": "한국전력", "032830.KS": "삼성생명", "011200.KS": "HMM",
            "009150.KS": "삼성전기", "010130.KS": "고려아연", "042700.KS": "한미반도체", "298040.KS": "효성중공업",
            "010120.KS": "LS ELECTRIC", "012450.KS": "한화에어로스페이스", "329180.KS": "HD현대중공업", "086790.KS": "하나금융지주",
            "000810.KS": "삼성화재", "033780.KS": "KT&G", "047050.KS": "포스코인터내셔널", "005490.KS": "POSCO홀딩스",
            "247540.KQ": "에코프로비엠", "086520.KQ": "에코프로", "196170.KQ": "알테오젠", "069500.KS": "KODEX 200"}
US_NAMES = {"AAPL": "애플", "MSFT": "마이크로소프트", "NVDA": "엔비디아", "AMZN": "아마존", "GOOGL": "알파벳(구글)", "META": "메타",
            "TSLA": "테슬라", "AVGO": "브로드컴", "AMD": "AMD", "NFLX": "넷플릭스", "COST": "코스트코", "JPM": "JP모건", "V": "비자",
            "MA": "마스터카드", "UNH": "유나이티드헬스", "LLY": "일라이 릴리", "XOM": "엑슨모빌", "WMT": "월마트", "HD": "홈디포",
            "PG": "P&G", "KO": "코카콜라", "PEP": "펩시코", "ORCL": "오라클", "CRM": "세일즈포스", "ADBE": "어도비", "INTC": "인텔",
            "QCOM": "퀄컴", "TXN": "텍사스 인스트루먼트", "MU": "마이크론", "AMAT": "어플라이드 머티리얼즈", "LRCX": "램리서치",
            "KLAC": "KLA", "ASML": "ASML", "TSM": "TSMC", "PLTR": "팔란티어", "UBER": "우버", "SHOP": "쇼피파이", "CAT": "캐터필러",
            "GE": "GE 에어로스페이스", "BA": "보잉", "SPY": "S&P500 SPY", "QQQ": "나스닥100 QQQ", "IWM": "러셀2000 IWM",
            "SOXX": "반도체 SOXX", "DIA": "다우 DIA"}

def bt_now():
    """앱에 보일 연구 결과: 고른 방식 숫자(BT) + 최근 주간 연구의 '같은 종목 똑같이 나눠 들고 있기'(생존 편향 확인용)"""
    bt = json.loads(json.dumps(BT))
    try:
        mk_ = ((ab.get_kv("swing") or {}).get("markets") or {})
        for mk in ("kr", "us"):
            u = (mk_.get(mk) or {}).get("bhu") or {}
            if u.get("cagr") is not None and u.get("mdd") is not None:
                bt.setdefault("bhu", {})[mk] = {"cagr": u["cagr"], "mdd": u["mdd"], "n": u.get("n")}
    except Exception:
        pass
    return bt


STATE = None                                     # 이번 실행에서 읽은 kv 'swing_live'
DIRTY = False


def money(mk, v):
    v = float(v)
    return f"${v:,.2f}" if mk == "us" else (f"{v:,.0f}원" if v >= 100 else f"{v:,.2f}원")


def pct(v):
    return f"{v:+.1f}%"


# ---------- 기록 ----------

def load():
    global STATE, DIRTY
    if STATE is None:
        try:
            s = ab.get_kv("swing_live") if ab.enabled() else None
        except Exception:
            s = None
        STATE = s if isinstance(s, dict) else {}
        STATE.setdefault("v", 1)
        STATE.setdefault("pos", [])
        STATE.setdefault("closed", [])
        STATE.setdefault("scan", {})
        STATE.setdefault("sig", {})
        DIRTY = not isinstance(s, dict)                  # 처음이면 연구 결과(bt)라도 저장해서 앱에 화면이 생기게
        if not (STATE.get("bt") or {}).get("bhu") and ((ab.get_kv("swing") or {}).get("markets") or {}).get("kr", {}).get("bhu"):
            DIRTY = True                                 # 주간 연구에 '같은 종목 들고 있기'가 새로 생기면 한 번 저장
    return STATE


def save(now):
    global DIRTY
    if not DIRTY or STATE is None or not ab.enabled():
        return
    STATE["bt"] = bt_now()
    STATE["at"] = now.isoformat()
    STATE["closed"] = STATE["closed"][-200:]
    try:
        ab.put_kv("swing_live", STATE)
        DIRTY = False
    except Exception as e:
        print(f"스윙 기록 저장 실패 ({type(e).__name__})")


def touch():
    global DIRTY
    DIRTY = True


# ---------- 날짜 ----------

def local(rt, mk, now):
    return now.astimezone(rt.TZ[mk])


def next_session_day(rt, mk, day):
    """day(날짜) 다음 거래일"""
    d = datetime.combine(day, datetime.min.time()).replace(hour=12, tzinfo=rt.TZ[mk])
    for _ in range(10):
        d += timedelta(days=1)
        if rt.session(mk, d):
            return d.date()
    return (datetime.combine(day, datetime.min.time()) + timedelta(days=1)).date()


def norm(df, rt, mk):
    """일봉 날짜를 그 시장 날짜(시간 없음)로"""
    d = df.copy()
    idx = pd.to_datetime(d.index)
    if idx.tz is not None:
        idx = idx.tz_convert(rt.TZ[mk]).tz_localize(None)
    d.index = idx.normalize()
    return d[~d.index.duplicated(keep="last")]


def names_of(rt, mk):
    base = KR_NAMES if mk == "kr" else US_NAMES
    out = dict(base)
    for g in (rt.MARKETS.get(mk) or {}).values():          # 감시 종목도 같이 (이름은 감시 목록 이름)
        for t, n in (g or {}).items():
            out.setdefault(t, n)
    return out


# ---------- 메시지 ----------

def tell_owner(rt, text):
    try:
        tok = rt.base.get_access_token()
        rt.base.send_kakao(tok, text, link=APP_URL, button="스윙 타점 보기")
        return True
    except Exception as e:
        print(f"스윙 알림 보내기 실패 ({type(e).__name__})")
        return False


def push_app(rt, mk, title, body, now, tag):
    """앱 푸시: 스윙 알림을 켠 사람(기본 켜짐) · 그 시장을 보는 사람만"""
    if not ab.enabled() or not getattr(ab, "VAPID_PRIVATE", None):
        return 0
    sent = 0
    try:
        k = now.astimezone(rt.KST)
        for s in ab.get_subs():
            p = s.get("prefs") or {}
            if p.get("swing") is False:
                continue
            mks = p.get("markets")
            if isinstance(mks, list) and mks and mk not in mks:
                continue
            msg = {"title": title, "body": body, "url": "./#/swing", "tag": tag}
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
        print(f"스윙 앱 푸시 실패 ({type(e).__name__})")
    return sent


# ---------- 1) 장 마감 뒤: 신호 · 손절가 올리기 · 기간 정리 ----------

def scan_due(rt, mk, now):
    """오늘 마감 뒤 신호를 볼 때인가 → (그 시장 오늘 날짜, 마감 뒤 몇 분) 또는 None"""
    t = local(rt, mk, now)
    s = rt.session(mk, now)
    if not s:
        return None
    after = t.hour * 60 + t.minute - s[1]
    if after < SCAN_AFTER[mk] or after > SCAN_UNTIL[mk]:
        return None
    day = t.date()
    if (load()["scan"] or {}).get(mk) == day.isoformat():
        return None
    return day, after


def daily_scan(rt, mk, now, day, after, my_hold):
    st = load()
    names = names_of(rt, mk)
    tickers = sorted(names)
    idx_t = sr.INDEX[mk]
    raw = rt.fetch_many(sorted(set(tickers + [idx_t])), "2y", "1d")
    data = {t: norm(df, rt, mk) for t, df in raw.items() if df is not None and len(df) > 0}
    idx_df = data.get(idx_t)
    fresh = [t for t, d in data.items() if len(d) and d.index[-1].date() == day]
    if idx_df is None or len(fresh) < max(3, len(tickers) // 3):
        if after >= SCAN_UNTIL[mk] - 10:                       # 오늘 일봉이 끝내 안 올라옴 → 오늘은 건너뜀
            st["scan"][mk] = day.isoformat()
            touch()
            return f"스윙 {MK_KO[mk]}: 오늘 일봉이 없어 건너뜀"
        return ""                                              # 다음 실행에서 다시
    msgs, closed_now = [], []
    # (a) 들고 있는 것: 놓친 손절 · 손절가 올리기 · 40거래일 정리
    for p in [p for p in st["pos"] if p["mk"] == mk and p["status"] == "open"]:
        d = data.get(p["yt"])
        if d is None or not len(d) or d.index[-1].date() != day:
            continue
        bar = d.iloc[-1]
        if day.isoformat() > p.get("last_day", ""):
            if float(bar["Low"]) <= p["stop"]:
                px = min(float(bar["Open"]), p["stop"]) if day.isoformat() > p["entry_day"] else p["stop"]
                closed_now.append(close_pos(p, px, day.isoformat(), "stop"))
                continue
            p["days"] = int(p.get("days", 1)) + (1 if day.isoformat() > p["entry_day"] else 0)
            p["hi"] = max(float(p.get("hi", p["entry"])), float(bar["Close"]))
            p["stop"] = round(max(float(p["stop"]), p["hi"] - ATR_TRAIL * float(p["atr"])), 4)
            p["last"] = float(bar["Close"])
            p["last_day"] = day.isoformat()
            if p["days"] >= MAX_DAYS:
                closed_now.append(close_pos(p, float(bar["Close"]), day.isoformat(), "time"))
    for c in closed_now:
        st["pos"].remove(c["_p"])
        c.pop("_p", None)
        st["closed"].append(c)
        msgs.append(c)
    # (b) 새 신호
    idx_d = sr.prep(idx_df)
    held = {p["yt"] for p in st["pos"] if p["mk"] == mk}
    free = MAXPOS - len(held)
    cands = []
    for t in tickers:
        d0 = data.get(t)
        if d0 is None or len(d0) < 220 or d0.index[-1].date() != day or t in held:
            continue
        d = sr.prep(d0)
        sig = sr.signals(d)
        flt = sr.market_filter(idx_d, d.index)
        last = d.iloc[-1]
        for strat, fk in STRATS[mk]:
            if bool(sig[strat].iloc[-1]) and bool(flt[fk].iloc[-1]):
                rank = float(last["R2"]) if strat != "brk" else -float(last["Volume"] / last["V20"]) if last["V20"] > 0 else 0
                cands.append({"yt": t, "name": names.get(t, t), "strat": strat, "close": round(float(last["Close"]), 4),
                              "atr": round(float(last["ATR"]), 4), "rank": rank})
                break
    cands.sort(key=lambda c: (0 if c["strat"] != "brk" else 1, c["rank"]))
    take, skipped = cands[:max(0, free)], max(0, len(cands) - max(0, free))
    entry_day = next_session_day(rt, mk, day).isoformat()
    new_pos = []
    for c in take:
        new_pos.append({"id": f"{mk}-{c['yt']}-{day.isoformat()}", "mk": mk, "yt": c["yt"], "name": c["name"], "strat": c["strat"],
                        "sig_day": day.isoformat(), "sig_close": c["close"], "atr": c["atr"], "status": "wait",
                        "entry_day": entry_day, "stop_est": round(c["close"] - ATR_STOP * c["atr"], 4)})
    st["pos"] += new_pos
    il = idx_d.iloc[-1]
    up = bool(il["Close"] > il["S200"]) if il["S200"] == il["S200"] else None
    st["sig"][mk] = {"day": day.isoformat(), "entry_day": entry_day, "skipped": skipped,
                     "items": [{k: c[k] for k in ("yt", "name", "strat", "close", "atr")} for c in take],
                     "idx": {"up": up, "gap": round(float(il["Close"] / il["S200"] - 1) * 100, 1) if up is not None else None,
                             "block": up is False and all(fk == "up" for _, fk in STRATS[mk])}}
    st["scan"][mk] = day.isoformat()
    touch()
    # (c) 알림
    when = "내일 아침" if mk == "kr" else "오늘 밤"
    if take:
        lines = [f"🌊 스윙 매수 후보 · {MK_KO[mk]} ({when} 시가)"]
        for c in take:
            lines.append(f"• {c['name']} · {STRAT_KO[c['strat']]} · 종가 {money(mk, c['close'])} · 손절가 약 {money(mk, c['close'] - ATR_STOP * c['atr'])}")
        lines.append("시가 근처에서 사고, 손절가는 매일 마감 뒤 올려 드려요. 보통 2~4주 들고 가요. 참고용이에요.")
        if skipped:
            lines.append(f"(자리가 꽉 차서 {skipped}개는 뺐어요 · 한 시장 최대 {MAXPOS}종목)")
        tell_owner(rt, "\n".join(lines))
        push_app(rt, mk, f"🌊 스윙 매수 후보 {len(take)}개 · {MK_KO[mk]}",
                 ", ".join(c["name"] for c in take[:5]) + (" 외" if len(take) > 5 else "") + f" · {when} 시가 기준 · 손절가는 앱에서", now, f"swing-{mk}-{day}")
    for c in msgs:
        sell_alert(rt, c, now, my_hold, daily=True)
    tt = getattr(rt, "toss_trade", None)
    if tt:                                                     # 토스증권 자동 매매 (켜져 있을 때만): '사기' 단추 · 40거래일 정리
        for c in msgs:
            tt.on_swing_close(c, now)
        if new_pos:
            tt.propose_swing(rt, mk, new_pos, entry_day, now, fx=usd_krw(rt) if mk == "us" else None)
    return f"스윙 {MK_KO[mk]}: 후보 {len(take)}개" + (f" (자리 없어 뺀 것 {skipped})" if skipped else "") + (f" · 정리 {len(msgs)}개" if msgs else "")


def usd_krw(rt):
    """원/달러 (미장 1회 금액 계산용) — 못 받으면 1,400원으로"""
    try:
        d = rt.fetch_many(["KRW=X"], "5d", "1d").get("KRW=X")
        v = float(d["Close"].dropna().iloc[-1])
        return v if 800 < v < 3000 else 1400.0
    except Exception:
        return 1400.0


def close_pos(p, px, day, why):
    r = (float(px) / float(p["entry"]) - 1) * 100 - sr.COST[p["mk"]] * 100
    return {"_p": p, "id": p["id"], "mk": p["mk"], "yt": p["yt"], "name": p["name"], "strat": p["strat"],
            "entry_day": p["entry_day"], "entry": p["entry"], "exit_day": day, "exit": round(float(px), 4),
            "ret": round(r, 2), "why": why, "days": int(p.get("days", 1))}


def sell_alert(rt, c, now, my_hold, daily=False):
    mk = c["mk"]
    why = "손절가 도착" if c["why"] == "stop" else f"{MAX_DAYS}거래일이 지나 정리"
    title = f"🌊 스윙 매도 · {c['name']} · {why}"
    body = f"{money(mk, c['exit'])}에 정리 기준이에요 (산 가격 {money(mk, c['entry'])} 대비 {pct(c['ret'])} · 수수료 뺀 값). 참고용이에요."
    held = c["yt"] in ((my_hold or {}).get(mk) or {})
    if held:                                                    # 텔레그램: 매도는 보유 종목만
        tell_owner(rt, f"{title}\n{body}")
    push_app(rt, mk, title, body, now, f"swing-x-{c['id']}")


# ---------- 2) 다음 장 시가에 샀다고 기록 ----------

def fill_entries(rt, mk, now):
    st = load()
    waits = [p for p in st["pos"] if p["mk"] == mk and p["status"] == "wait"]
    if not waits:
        return 0
    t = local(rt, mk, now)
    s = rt.session(mk, now)
    today = t.date().isoformat()
    if not s or t.hour * 60 + t.minute < s[0] + 3:       # 휴장이거나 장 시작 3분 전 → 기다려요
        return 0
    due = [p for p in waits if p["entry_day"] <= today]
    if not due:
        return 0
    opens = {}
    if mk == "kr":
        try:
            import naver_kr
            for tk, df in naver_kr.fetch([p["yt"] for p in due], now).items():
                df = df[df.index >= pd.Timestamp(datetime.combine(t.date(), datetime.min.time()), tz=rt.KST)] if df.index.tz else df
                if len(df):
                    opens[tk] = float(df["Open"].iloc[0])
        except Exception:
            pass
    miss = [p["yt"] for p in due if p["yt"] not in opens]
    if miss:
        for tk, df in rt.fetch_many(miss, "5d", "1d").items():
            d = norm(df, rt, mk)
            if len(d) and d.index[-1].date() == t.date():
                opens[tk] = float(d["Open"].iloc[-1])
    done = []
    for p in due:
        o = opens.get(p["yt"])
        if not o or o <= 0:
            continue
        p.update({"status": "open", "entry_day": today, "entry": round(o, 4), "stop": round(o - ATR_STOP * float(p["atr"]), 4),
                  "hi": round(o, 4), "days": 1, "last": round(o, 4), "checked": now.isoformat()})
        done.append(p)
    if done:
        touch()
        lines = [f"🌊 스윙 매수 기록 · {MK_KO[mk]} (오늘 시가 기준)"]
        lines += [f"• {p['name']} · 시가 {money(mk, p['entry'])} · 손절가 {money(mk, p['stop'])}" for p in done]
        lines.append("손절가는 시가에서 다시 정했어요. 매일 마감 뒤 따라 올라가요. 참고용이에요.")
        tell_owner(rt, "\n".join(lines))
        push_app(rt, mk, f"🌊 스윙 매수 기록 {len(done)}개 · {MK_KO[mk]}",
                 " · ".join(f"{p['name']} 손절가 {money(mk, p['stop'])}" for p in done[:3]) + (" 외" if len(done) > 3 else ""), now, f"swing-fill-{mk}-{today}")
    return len(done)


# ---------- 3) 장중: 손절가에 닿으면 바로 ----------

def check_stops(rt, now, my_hold):
    """열린 시장의 스윙 종목 가격을 보고 손절가에 닿았으면 정리 + 알림 → 정리한 개수"""
    st = load()
    live = [p for p in st["pos"] if p["status"] == "open" and rt.session(p["mk"], now)
            and rt.session(p["mk"], now)[0] <= rt._hm(now, p["mk"])[1] <= rt.session(p["mk"], now)[1]]
    if not live:
        return 0
    try:
        import price_watch as pw
        data = pw.live_data(rt, [{"yt": p["yt"], "market": p["mk"]} for p in live], now)
    except Exception:
        return 0
    out = 0
    for p in live:
        df = data.get(p["yt"])
        if df is None or not len(df):
            continue
        since = pd.Timestamp(p.get("checked") or now.isoformat())
        idx = pd.to_datetime(df.index)
        if idx.tz is None:
            idx = idx.tz_localize("UTC")
        day0 = pd.Timestamp(datetime.combine(local(rt, p["mk"], now).date(), datetime.min.time()), tz=rt.TZ[p["mk"]])
        rec = df[(idx >= max(since - pd.Timedelta(minutes=5), day0)) & (idx <= pd.Timestamp(now))]
        if not len(rec):
            continue
        p["checked"] = now.isoformat()
        low = float(rec["Low"].min())
        if low <= p["stop"]:
            first = rec[rec["Low"] <= p["stop"]].iloc[0]
            px = min(float(first["Open"]), p["stop"])
            c = close_pos(p, px, local(rt, p["mk"], now).date().isoformat(), "stop")
            st["pos"].remove(p)
            c.pop("_p", None)
            st["closed"].append(c)
            sell_alert(rt, c, now, my_hold)
            out += 1
        else:
            p["last"] = round(float(rec["Close"].iloc[-1]), 4)
    touch()
    return out


# ---------- 매 실행 ----------

def run(rt, now, my_hold=None):
    """5분 실행마다: 장중 시가 기록 · 손절 확인, 마감 뒤 하루 한 번 신호 · 손절가 올리기"""
    if not ON or not ab.enabled():
        return ""
    load()
    notes = []
    for mk in STRATS:
        try:
            n = fill_entries(rt, mk, now)
            if n:
                notes.append(f"스윙 {MK_KO[mk]} 매수 기록 {n}개")
        except Exception as e:
            notes.append(f"스윙 {MK_KO[mk]} 매수 기록 실패 ({type(e).__name__})")
    try:
        n = check_stops(rt, now, my_hold)
        if n:
            notes.append(f"스윙 손절 {n}개")
    except Exception as e:
        notes.append(f"스윙 손절 확인 실패 ({type(e).__name__})")
    for mk in STRATS:
        due = scan_due(rt, mk, now)
        if not due:
            continue
        try:
            note = daily_scan(rt, mk, now, due[0], due[1], my_hold)
            if note:
                notes.append(note)
        except Exception as e:
            notes.append(f"스윙 {MK_KO[mk]} 신호 확인 실패 ({type(e).__name__})")
    save(now)
    st = load()
    opn = sum(1 for p in st["pos"] if p["status"] == "open")
    wait = sum(1 for p in st["pos"] if p["status"] == "wait")
    base = f"스윙 보유 {opn} · 대기 {wait}"
    return " · ".join([base] + notes)
