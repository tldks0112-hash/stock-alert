# 토스증권 자동 매매 — 시안님 계좌 하나만 · 텔레그램 '사기' 단추를 눌러야 주문해요
#
# 흐름
#   1) 제안: 국장 5분 매수 타점(검증된 조건 통과 + 안전 점검 '높음') · 스윙 매수 후보(국장·미장)가 나오면
#      텔레그램으로 [✅ 사기] [건너뛰기] 단추를 보내요. 5분 타점은 10분 안, 스윙은 다음 장 시작 전까지 눌러야 해요.
#   2) 주문: '사기'를 누르면 1회 금액(기본 10만원) 안에서 정수 주식만 사요. 하루 최대 3번 · 자동 보유 최대 5종목.
#      5분 타점은 알림의 매수 기준가로 지정가(당일 유효), 스윙은 장 시작 3분 뒤 시장가.
#   3) 체결되면 바로 토스증권에 조건주문을 걸어요: 5분 타점은 손절·목표 OCO, 스윙은 손절 하나(손절가가 3% 넘게
#      오르면 새로 걸어요). 서버가 멈춰도 증권사가 지켜요.
#   4) 손절가를 지났는데 아직 들고 있거나, 스윙 40거래일이 지나거나, 조건주문이 끝나면 [팔기] 단추를 보내요.
#
# 안전장치
#   - 기본은 꺼짐. 앱 개발자 화면이나 텔레그램에 '자동매매 켜기' · '자동매매 끄기'로 켜고 꺼요 (꺼도 걸어 둔 조건주문은 그대로).
#   - 단추는 시안님 대화방에서 누른 것만 받아요. 같은 단추를 여러 번 눌러도 주문은 한 번(clientOrderId).
#   - 토스증권 API는 허용 IP만 받아 줘서 고정 IP 중계(Fixie)를 거쳐요. 보유 자동 반영과 합쳐 한 달 490번에서 멈춰요.
#   - 키 · 토큰 · 계좌 · 종목 이름 · 금액은 공개 실행 기록에 남기지 않아요 (개수만).
# 참고용 도구예요. 수익을 보장하지 않고, 주문 결과의 책임은 계좌 주인에게 있어요.

import math
import re
import time
import uuid
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import requests

import app_bridge as ab
import broker_sync as bs
import tg

KST = ZoneInfo("Asia/Seoul")
NY = ZoneInfo("America/New_York")
KEY_CFG, KEY_ST = "auto_trade", "auto_trade_state"
DEFAULT_CFG = {"on": False, "amt": 100000, "max_day": 3, "max_open": 5, "kr5": True, "swing": True}
AMT_CHOICES = (100000, 300000, 500000, 1000000)
KR5_WINDOW = timedelta(minutes=10)               # 5분 타점 제안은 10분 안에 '사기'
STOP_SLIP = 0.015                                # 손절 조건주문: 감시가보다 1.5% 낮은 지정가로 (갭 하락 대비)
TRAIL_STEP = 0.03                                # 스윙 손절가가 걸어 둔 것보다 3% 넘게 오르면 새로 걸기
OCO_DAYS, STOP_DAYS = 30, 90                     # 조건주문 유효 기간
TRADE_CAP = 490                                  # 중계 호출 한 달 한도 (보유 자동 반영 450번 + 주문 몫)
LIMIT_CHECK = timedelta(minutes=30)              # 지정가가 아직 안 닿았으면 30분마다만 확인 (중계 호출 아끼기)
MK_KO = {"kr": "국장", "us": "미장"}
STRAT_KO = {"pull": "상승 추세 속 눌림", "brk": "20일 고점 돌파", "weak": "급락 눌림"}
RUN_NOTE = []                                    # 이번 실행 공개 기록용 (개수만)


class TossError(Exception):
    def __init__(self, code, msg=""):
        super().__init__(f"{code} {msg}".strip())
        self.code, self.msg = code, msg


# ---------- 설정 · 상태 ----------

def cfg():
    c = dict(DEFAULT_CFG)
    try:
        c.update({k: v for k, v in (ab.get_kv(KEY_CFG) or {}).items() if k in DEFAULT_CFG})
    except Exception:
        pass
    c["amt"] = int(c["amt"]) if int(c.get("amt") or 0) in AMT_CHOICES else DEFAULT_CFG["amt"]
    return c


def set_on(on, now, by="telegram"):
    c = cfg()
    c["on"] = bool(on)
    ab.put_kv(KEY_CFG, {**c, "at": now.isoformat(), "by": by})
    return c


STATE = None


def load():
    global STATE
    if STATE is None:
        s = ab.get_kv(KEY_ST) or {}
        STATE = {"props": s.get("props") or [], "pos": s.get("pos") or [], "log": s.get("log") or [],
                 "day": s.get("day") or {}, "seen": s.get("seen") or [], "acct": s.get("acct"), "dirty": False}
    return STATE


def touch():
    load()["dirty"] = True


def save(now):
    st = load()
    if not st.pop("dirty", False):
        return
    cut = (now - timedelta(days=14)).isoformat()
    st["props"] = [p for p in st["props"] if p.get("status") in ("wait", "ok") or p.get("at", "") >= cut][-80:]
    st["pos"] = [p for p in st["pos"] if p.get("status") in ("ordered", "open", "selling") or p.get("closed", "") >= cut][-60:]
    st["log"] = st["log"][-40:]
    st["seen"] = st["seen"][-300:]
    keep = sorted(st["day"])[-10:]
    st["day"] = {d: st["day"][d] for d in keep}
    ab.put_kv(KEY_ST, {**st, "at": now.isoformat()})
    st["dirty"] = False


def note(st, now, kind, mk, name, act, ok=True, qty=None, px=None, why=None):
    st["log"].append({"at": now.isoformat(), "kind": kind, "mk": mk, "name": name, "act": act, "ok": ok,
                      "qty": qty, "px": px, "why": why})
    touch()


# ---------- 시장 시간 ----------

def session_open(mk, now):
    """정규장 중인지 (주말 · 공휴일은 엔진의 장 시간 판단을 따름)"""
    try:
        import realtime_alert as rt
        return bool(rt.is_open(mk, now))
    except Exception:
        k = now.astimezone(KST if mk == "kr" else NY)
        if k.weekday() >= 5:
            return False
        t = k.hour * 60 + k.minute
        return (540 <= t < 930) if mk == "kr" else (570 <= t < 960)


def open_time(mk, day):
    """그날 정규장 시작 (UTC)"""
    if mk == "kr":
        return datetime(day.year, day.month, day.day, 9, 0, tzinfo=KST).astimezone(timezone.utc)
    return datetime(day.year, day.month, day.day, 9, 30, tzinfo=NY).astimezone(timezone.utc)


def kday(now):
    return now.astimezone(KST).date().isoformat()


# ---------- 토스증권 호출 (고정 IP 중계) ----------

class Api:
    def __init__(self, book, now):
        self.flags = (book or {}).setdefault("flags", {}) if book is not None else {}
        self.now = now
        self.tok = None

    def ready(self):
        return bool(bs.CID and bs.SECRET and bs.PROXY)

    def count(self):
        k = self.now.astimezone(KST).strftime("%Y-%m")
        if self.flags.get("bsync_month") != k:
            self.flags["bsync_month"], self.flags["bsync_n"] = k, 0
        if self.flags.get("bsync_n", 0) >= TRADE_CAP:
            raise TossError("proxy-cap", "이번 달 중계 호출 한도에 닿았어요")
        self.flags["bsync_n"] = self.flags.get("bsync_n", 0) + 1

    def left(self):
        return TRADE_CAP - int(self.flags.get("bsync_n", 0) or 0)

    def token(self):
        if not self.tok:
            try:
                self.tok = bs.toss_token(self.now, self.count)
            except bs.SyncError as e:
                raise TossError("token", str(e)) from None
        return self.tok

    def call(self, method, path, acct=None, body=None, params=None):
        tok = self.token()
        self.count()
        h = {"Authorization": f"Bearer {tok}", "Accept": "application/json"}
        if acct is not None:
            h["X-Tossinvest-Account"] = str(acct)
        try:
            r = requests.request(method, f"{bs.TOSS}{path}", timeout=20, proxies=bs._px(), headers=h,
                                 json=body, params=params)
        except Exception as e:
            raise TossError("network", type(e).__name__) from None
        try:
            j = r.json() if r.content else {}
        except ValueError:
            j = {}
        if r.status_code >= 400:
            code, msg = err_of(j, r.status_code)
            raise TossError(code, msg)
        return j.get("result", j) if isinstance(j, dict) else j

    def acct(self, st):
        if st.get("acct"):
            return st["acct"]
        rows = self.call("GET", "/api/v1/accounts")
        rows = rows if isinstance(rows, list) else (rows.get("accounts") or rows.get("items") or []) if isinstance(rows, dict) else []
        pick = [a for a in rows if isinstance(a, dict) and a.get("accountType", "BROKERAGE") == "BROKERAGE"
                and str(a.get("accountSeq", "")).isdigit()]
        if not pick:
            raise TossError("no-account", "종합매매 계좌를 찾지 못했어요")
        st["acct"] = int(pick[0]["accountSeq"])
        touch()
        return st["acct"]


def err_of(j, status):
    e = j.get("error") if isinstance(j, dict) and isinstance(j.get("error"), dict) else j if isinstance(j, dict) else {}
    code = str(e.get("code") or e.get("type") or status)
    msg = str(e.get("message") or e.get("detail") or "")[:120]
    return code, msg


WHY_KO = {"prerequisite-required": "토스증권에서 Open API 주문 이용 동의(약관·교육·위험 고지)를 먼저 해 주세요",
          "order-hours-closed": "주문 가능한 시간이 아니에요", "ip-not-allowed": "허용 IP가 아니에요 (Fixie IP 확인)",
          "access_denied": "토큰을 받을 수 없어요 (허용 IP · 키 확인)", "proxy-cap": "이번 달 중계 호출 한도에 닿았어요",
          "amount-order-outside-regular-hours": "금액 주문은 정규장에만 돼요", "token": "토스증권 연결 실패",
          "network": "토스증권 연결 실패", "no-account": "종합매매 계좌를 찾지 못했어요"}


def why_ko(e):
    if isinstance(e, TossError):
        for k, v in WHY_KO.items():
            if k in e.code:
                return v
        if "insufficient" in e.code or "buying-power" in e.code:
            return "주문 가능 금액(예수금)이 모자라요"
        return f"토스증권 응답 {e.code}" + (f" · {e.msg}" if e.msg else "")
    return f"처리 중 오류 ({type(e).__name__})"


# ---------- 텔레그램 ----------

def _tg_ok():
    return bool(tg.BOT and tg.chat())


def tg_buttons(text, rows):
    """단추 달린 메시지 → message_id (실패하면 None)"""
    if not _tg_ok():
        return None
    import json as _j
    kb = {"inline_keyboard": [[{"text": t, "callback_data": d} for t, d in row] for row in rows]}
    try:
        r = tg._req("sendMessage", data={"chat_id": tg.chat(), "text": text, "disable_web_page_preview": "true",
                                         "reply_markup": _j.dumps(kb, ensure_ascii=False)})
        if r.ok:
            return ((r.json() or {}).get("result") or {}).get("message_id")
    except Exception as e:
        print(f"자동 매매: 텔레그램 보내기 실패 ({type(e).__name__})")
    return None


def tg_text(text):
    try:
        if _tg_ok():
            tg._send(tg.chat(), text, None, None)
    except Exception as e:
        print(f"자동 매매: 텔레그램 보내기 실패 ({type(e).__name__})")


def tg_edit(mid, text):
    if not mid or not _tg_ok():
        return
    try:
        tg._req("editMessageText", data={"chat_id": tg.chat(), "message_id": mid, "text": text})
    except Exception:
        pass


def tg_answer(cid, text):
    try:
        tg._req("answerCallbackQuery", data={"callback_query_id": cid, "text": text[:180]})
    except Exception:
        pass


def poll_telegram(rt, book, now):
    """단추 · '자동매매 켜기/끄기' 확인 (시안님 대화방만). 다른 기능이 쓰는 메시지 종류도 함께 받도록 해요"""
    if not _tg_ok():
        return
    import json as _j
    st, owner = load(), str(tg.chat())
    try:
        r = tg._req("getUpdates", "get", params={"limit": 100, "timeout": 0, "allowed_updates": _j.dumps(
            ["message", "callback_query", "my_chat_member", "channel_post"])})
        ups = (r.json() or {}).get("result") or [] if r.ok else []
    except Exception:
        return
    for u in ups:
        uid = u.get("update_id")
        if uid in st["seen"]:
            continue
        cq, msg = u.get("callback_query"), u.get("message")
        if cq:
            st["seen"].append(uid)
            touch()
            chat = str(((cq.get("message") or {}).get("chat") or {}).get("id") or "")
            if chat != owner:
                continue
            on_button(rt, book, now, cq)
        elif msg and str((msg.get("chat") or {}).get("id") or "") == owner:
            txt = str(msg.get("text") or "").replace(" ", "")
            if txt in ("자동매매끄기", "자동매매꺼", "/autostop", "자동매매중지"):
                st["seen"].append(uid)
                set_on(False, now)
                tg_text("⏸ 자동 매매를 껐어요. 새 제안은 안 보내요. 이미 걸어 둔 손절·목표 조건주문은 토스증권에 그대로 있어요.")
                note(st, now, "cfg", "", "", "off")
            elif txt in ("자동매매켜기", "자동매매켜", "/autostart"):
                st["seen"].append(uid)
                c = set_on(True, now)
                tg_text(f"▶️ 자동 매매를 켰어요. 1회 {c['amt'] // 10000}만원 · 하루 최대 {c['max_day']}번 · '사기'를 눌러야만 주문해요.")
                note(st, now, "cfg", "", "", "on")


def on_button(rt, book, now, cq):
    st, c = load(), cfg()
    m = re.fullmatch(r"at:([A-Za-z0-9\-]{6,40}):(y|n)", str(cq.get("data") or ""))
    if not m:
        return tg_answer(cq.get("id"), "알 수 없는 단추예요")
    pid, yes = m.group(1), m.group(2) == "y"
    p = next((x for x in st["props"] if x["id"] == pid), None)
    if not p:
        return tg_answer(cq.get("id"), "지난 제안이에요")
    if p["status"] != "wait":
        return tg_answer(cq.get("id"), {"ok": "이미 '사기'로 했어요", "skip": "이미 건너뛰었어요"}.get(p["status"], "이미 끝난 제안이에요"))
    if datetime.fromisoformat(p["exp"]) < now:
        p["status"] = "expired"
        touch()
        tg_edit(p.get("mid"), p["text"] + "\n\n⌛ 시간이 지나서 주문하지 않았어요.")
        return tg_answer(cq.get("id"), "시간이 지났어요")
    if not yes:
        p["status"] = "skip"
        touch()
        tg_edit(p.get("mid"), p["text"] + "\n\n➖ 건너뛰었어요.")
        return tg_answer(cq.get("id"), "건너뛰었어요")
    if p["side"] == "BUY":
        if not c["on"]:
            return tg_answer(cq.get("id"), "자동 매매가 꺼져 있어요 ('자동매매 켜기')")
        used = st["day"].get(kday(now), 0)
        if used >= c["max_day"]:
            return tg_answer(cq.get("id"), f"오늘은 이미 {c['max_day']}번 샀어요 (하루 한도)")
        held = sum(1 for x in st["pos"] if x["status"] in ("ordered", "open", "selling"))
        if held >= c["max_open"]:
            return tg_answer(cq.get("id"), f"자동으로 산 종목이 이미 {c['max_open']}개예요 (한도)")
        st["day"][kday(now)] = used + 1
    p["status"], p["ok_at"] = "ok", now.isoformat()
    touch()
    when = "곧 주문할게요" if p["kind"] != "swing" else f"{p['when_ko']}에 주문할게요"
    tg_edit(p.get("mid"), p["text"] + f"\n\n✅ {'사기' if p['side'] == 'BUY' else '팔기'}로 했어요 · {when}")
    tg_answer(cq.get("id"), "알겠어요 · " + when)
    RUN_NOTE.append("승인")
    execute_due(rt, book, now)


# ---------- 제안 ----------

def _pid(prefix):
    return f"{prefix}-{uuid.uuid4().hex[:12]}"


def _money(mk, x):
    return f"${x:,.2f}" if mk == "us" else f"{x:,.0f}원"


def _qty(mk, amt_krw, px, fx=None):
    """1회 금액 안에서 살 수 있는 정수 주식 수"""
    if not px or px <= 0:
        return 0
    budget = amt_krw if mk == "kr" else amt_krw / (fx or 1400.0)
    return int(math.floor(budget / px))


def keys_ok():
    return bool(bs.CID and bs.SECRET and bs.PROXY)


def propose_kr5(rt, a, now):
    """엔진: 시안님께 국장 매수 타점을 보낸 직후 (점검 '높음'만)"""
    try:
        c = cfg()
        if not keys_ok() or not (c["on"] and c["kr5"]) or a.get("market") != "kr" or a.get("side") != "buy" or a.get("grade") != "높음":
            return
        lv, t = a["lv"], a["ticker"]
        sym = t.split(".")[0]
        if not re.fullmatch(r"[0-9A-Z]{6}", sym):
            return
        st = load()
        if any(p["sym"] == sym and p["status"] in ("wait", "ok") for p in st["props"]) or \
                any(x["sym"] == sym and x["status"] in ("ordered", "open", "selling") for x in st["pos"]):
            return
        buy = rt.tick_round("kr", float(lv["buy"]), down=True)
        stop, tgt = rt.tick_round("kr", float(lv["stop"])), rt.tick_round("kr", float(lv["sell"]))
        qty = _qty("kr", c["amt"], buy)
        p = {"id": _pid("k"), "kind": "kr5", "side": "BUY", "mk": "kr", "yt": t, "sym": sym, "name": a["name"],
             "qty": qty, "buy": buy, "stop": stop, "tgt": tgt, "at": now.isoformat(),
             "exp": (now + KR5_WINDOW).isoformat(), "status": "wait"}
        head = f"🤖 자동 매수 확인 · 국장 5분 타점\n{a['name']} · 점검 높음 · 신호 {a.get('score')}/10\n"
        if qty < 1:
            p["status"] = "nobuy"
            p["text"] = head + f"매수 기준가 {_money('kr', buy)} — 1회 금액({c['amt'] // 10000}만원)으로 1주를 살 수 없어서 주문하지 않아요."
            tg_text(p["text"])
        else:
            p["text"] = (head + f"지정가 {_money('kr', buy)} × {qty}주 (약 {qty * buy / 10000:,.1f}만원 · 오늘 안 닿으면 자동 취소)\n"
                         f"손절 {_money('kr', stop)} · 목표 {_money('kr', tgt)} — 사면 토스증권에 조건주문으로 걸어 둬요\n"
                         f"10분 안에 '사기'를 눌러야 주문해요. 참고용이에요.")
            p["mid"] = tg_buttons(p["text"], [[("✅ 사기", f"at:{p['id']}:y"), ("건너뛰기", f"at:{p['id']}:n")]])
        st["props"].append(p)
        touch()
        RUN_NOTE.append("제안")
    except Exception as e:
        print(f"자동 매매 제안 실패 ({type(e).__name__})")


def propose_swing(rt, mk, items, entry_day, now, fx=None):
    """스윙: 장 마감 뒤 매수 후보가 나왔을 때 (items: swing_alert 대기 포지션들)"""
    try:
        c = cfg()
        if not keys_ok() or not (c["on"] and c["swing"]) or mk not in ("kr", "us") or not items:
            return
        st = load()
        d = date.fromisoformat(entry_day)
        go = open_time(mk, d) + timedelta(minutes=3)
        when_ko = (f"{d.month}/{d.day} 아침 9:03" if mk == "kr" else f"{d.month}/{d.day} 밤 장 시작 3분 뒤")
        for x in items[:c["max_day"]]:
            sym = x["yt"].split(".")[0] if mk == "kr" else x["yt"]
            if any(p["sym"] == sym and p["status"] in ("wait", "ok") for p in st["props"]) or \
                    any(y["sym"] == sym and y["status"] in ("ordered", "open", "selling") for y in st["pos"]):
                continue
            ref = float(x["sig_close"])
            qty = _qty(mk, c["amt"], ref * 1.02, fx)       # 시가가 2% 높게 시작해도 금액 안
            p = {"id": _pid("s"), "kind": "swing", "side": "BUY", "mk": mk, "yt": x["yt"], "sym": sym, "name": x["name"],
                 "qty": qty, "ref": ref, "stop": float(x["stop_est"]), "atr": float(x["atr"]), "swing_id": x["id"],
                 "at": now.isoformat(), "exp": go.isoformat(), "go": go.isoformat(), "when_ko": when_ko, "status": "wait"}
            head = f"🤖 자동 매수 확인 · {MK_KO[mk]} 스윙 ({STRAT_KO.get(x.get('strat'), '')})\n{x['name']} · 종가 {_money(mk, ref)}\n"
            if qty < 1:
                p["status"] = "nobuy"
                p["text"] = head + f"1회 금액({c['amt'] // 10000}만원)으로 1주를 살 수 없어서 자동 주문은 하지 않아요."
                tg_text(p["text"])
            else:
                p["text"] = (head + f"{when_ko}에 시장가로 {qty}주 (1회 금액 안)\n손절가 약 {_money(mk, p['stop'])} — 사면 토스증권에 손절 조건주문을 걸고, "
                             f"손절가가 오르면 새로 걸어요 · 보통 2~4주 보유\n장 시작 전까지 '사기'를 눌러야 주문해요. 참고용이에요."
                             + ("\n(미장은 달러 예수금이 있어야 사져요)" if mk == "us" else ""))
                p["mid"] = tg_buttons(p["text"], [[("✅ 사기", f"at:{p['id']}:y"), ("건너뛰기", f"at:{p['id']}:n")]])
            st["props"].append(p)
            touch()
            RUN_NOTE.append("제안")
    except Exception as e:
        print(f"자동 매매 스윙 제안 실패 ({type(e).__name__})")


def propose_sell(pos, now, why_text, urgent=False):
    """들고 있는 자동 매수 종목 팔기 제안 (단추) — 같은 종목 제안이 이미 있으면 안 보냄"""
    st = load()
    if any(p.get("pos") == pos["id"] and p["side"] == "SELL" and p["status"] in ("wait", "ok") for p in st["props"]):
        return
    p = {"id": _pid("x"), "kind": "sell", "side": "SELL", "mk": pos["mk"], "yt": pos["yt"], "sym": pos["sym"],
         "name": pos["name"], "qty": pos["filled"], "pos": pos["id"], "at": now.isoformat(),
         "exp": (now + timedelta(hours=6)).isoformat(), "status": "wait", "when_ko": "곧"}
    p["text"] = (f"{'🚨' if urgent else '🤖'} 자동 매도 확인 · {MK_KO[pos['mk']]}\n{pos['name']} {pos['filled']}주 · {why_text}\n"
                 f"'팔기'를 누르면 걸어 둔 조건주문을 취소하고 시장가로 팔아요. (6시간 안)")
    p["mid"] = tg_buttons(p["text"], [[("🔵 팔기", f"at:{p['id']}:y"), ("그대로 두기", f"at:{p['id']}:n")]])
    st["props"].append(p)
    touch()


# ---------- 주문 실행 ----------

def execute_due(rt, book, now):
    st = load()
    on = cfg()["on"]
    for p in [x for x in st["props"] if x["status"] == "ok"]:
        if p["side"] == "BUY" and not on:                # 그사이 자동 매매를 껐으면 사지 않아요 (팔기는 그대로)
            p["status"] = "expired"
            refund(st, p)
            touch()
            tg_text(f"⏸ {p['name']}: 자동 매매가 꺼져 있어서 주문하지 않았어요.")
            continue
        if p["side"] == "BUY" and p["kind"] == "swing" and now < datetime.fromisoformat(p["go"]):
            continue
        late = (p["kind"] == "kr5" and not session_open("kr", now)) or \
               (p["kind"] == "swing" and now > datetime.fromisoformat(p["go"]) + timedelta(days=1, hours=8)) or \
               (p["side"] == "SELL" and now > datetime.fromisoformat(p["exp"]) + timedelta(days=1))
        if late:
            p["status"] = "expired"
            refund(st, p)
            touch()
            tg_text(f"⌛ {p['name']}: 장이 열려 있지 않아 주문하지 않았어요.")
            continue
        if not session_open(p["mk"], now):
            continue
        api = Api(book, now)
        p["status"] = "doing"
        touch()
        try:
            if p["side"] == "BUY":
                buy_now(api, st, p, now)
            else:
                sell_now(api, st, p, now)
        except Exception as e:
            p["status"], p["why"] = "fail", why_ko(e)
            refund(st, p)
            note(st, now, p["kind"], p["mk"], p["name"], "buy" if p["side"] == "BUY" else "sell", ok=False, why=p["why"])
            tg_text(f"⚠ 자동 {'매수' if p['side'] == 'BUY' else '매도'} 못 했어요 · {p['name']}\n{p['why']}")
            RUN_NOTE.append("실패")


def refund(st, p):
    """주문이 안 나간 '사기'는 하루 횟수에서 빼요"""
    if p.get("side") == "BUY" and p.get("ok_at"):
        d = kday(datetime.fromisoformat(p["ok_at"]))
        if st["day"].get(d):
            st["day"][d] -= 1


def buy_now(api, st, p, now):
    acct = api.acct(st)
    mk = p["mk"]
    body = {"clientOrderId": f"tn-{p['id']}", "symbol": p["sym"], "side": "BUY", "quantity": str(int(p["qty"]))}
    if p["kind"] == "kr5":
        body.update(orderType="LIMIT", price=str(int(p["buy"])), timeInForce="DAY")
        need, cur = p["qty"] * p["buy"], "KRW"
    else:
        body.update(orderType="MARKET")
        need, cur = p["qty"] * p["ref"] * 1.02, ("KRW" if mk == "kr" else "USD")
    bp = api.call("GET", "/api/v1/buying-power", acct=acct, params={"currency": cur})
    have = float(str((bp or {}).get("cashBuyingPower") or 0).replace(",", "") or 0)
    if have + 1e-9 < need:
        raise TossError("insufficient-buying-power", f"필요 약 {_money(mk, need)} · 가능 {_money(mk, have)}")
    res = api.call("POST", "/api/v1/orders", acct=acct, body=body)
    oid = str((res or {}).get("orderId") or "")
    if not oid:
        raise TossError("no-order-id", "주문 번호를 받지 못했어요")
    pos = {"id": p["id"], "prop": p["id"], "kind": p["kind"], "mk": mk, "yt": p["yt"], "sym": p["sym"], "name": p["name"],
           "order_id": oid, "otype": body["orderType"], "limit": p.get("buy"), "qty": int(p["qty"]), "filled": 0, "avg": None,
           "stop": p["stop"], "tgt": p.get("tgt"), "swing_id": p.get("swing_id"), "status": "ordered",
           "ordered": now.isoformat(), "checked": None}
    st["pos"].append(pos)
    p["status"] = "done"
    note(st, now, p["kind"], mk, p["name"], "order", qty=pos["qty"], px=p.get("buy"))
    tg_text(f"📨 토스증권에 주문 넣었어요 · {p['name']} {pos['qty']}주 · "
            + (f"지정가 {_money(mk, p['buy'])} (오늘 안 닿으면 자동 취소)" if p["kind"] == "kr5" else "시장가"))
    RUN_NOTE.append("주문")


def sell_now(api, st, p, now):
    acct = api.acct(st)
    pos = next((x for x in st["pos"] if x["id"] == p["pos"]), None)
    if not pos:
        raise TossError("no-position", "기록에 없는 종목이에요")
    if pos.get("cond_id"):
        try:
            api.call("DELETE", f"/api/v1/conditional-orders/{pos['cond_id']}", acct=acct)
        except TossError as e:
            if "not-found" not in e.code and "404" not in e.code:
                raise
        pos["cond_id"] = None
    sq = sellable(api, acct, pos)
    if sq <= 0:
        pos["status"], pos["closed"] = "closed", now.isoformat()
        p["status"] = "done"
        note(st, now, pos["kind"], pos["mk"], pos["name"], "sold-already")
        return tg_text(f"ℹ {pos['name']}: 이미 팔렸어요 (조건주문이 먼저 실행됐거나 직접 파셨어요).")
    res = api.call("POST", "/api/v1/orders", acct=acct, body={"clientOrderId": f"tn-{p['id']}", "symbol": pos["sym"],
                                                               "side": "SELL", "orderType": "MARKET", "quantity": str(int(sq))})
    pos["sell_order"], pos["status"] = str((res or {}).get("orderId") or ""), "selling"
    p["status"] = "done"
    note(st, now, pos["kind"], pos["mk"], pos["name"], "sell-order", qty=int(sq))
    tg_text(f"📨 토스증권에 시장가 매도 넣었어요 · {pos['name']} {int(sq)}주")
    RUN_NOTE.append("매도")


def sellable(api, acct, pos):
    j = api.call("GET", "/api/v1/sellable-quantity", acct=acct, params={"symbol": pos["sym"]})
    for k in ("sellableQuantity", "quantity", "orderableQuantity"):
        if isinstance(j, dict) and j.get(k) is not None:
            try:
                return int(float(str(j[k])))
            except ValueError:
                pass
    return int(pos.get("filled") or 0)


# ---------- 체결 확인 · 조건주문 ----------

def last_price(rt, pos, now):
    """엔진이 받는 무료 시세로 최근 가격 (중계 호출 없이) → (최근가, 오늘 저가)"""
    try:
        m = rt.fetch_many([pos["yt"]], "1d", "1m").get(pos["yt"])
        if m is not None and len(m):
            return float(m["Close"].iloc[-1]), float(m["Low"].min()), float(m["High"].max())
    except Exception:
        pass
    return None, None, None


def follow(rt, book, now, fast=False):
    """주문 · 보유 따라가기: 체결되면 조건주문, 손절가를 지났는데 남아 있으면 팔기 제안, 스윙 손절가 올리기"""
    st = load()
    for pos in [x for x in st["pos"] if x["status"] in ("ordered", "open", "selling")]:
        try:
            if pos["status"] == "ordered":
                check_order(rt, book, now, st, pos, fast)
            elif pos["status"] == "selling":
                check_sell(book, now, st, pos)
            elif not fast:
                watch_open(rt, book, now, st, pos)
        except Exception as e:
            print(f"자동 매매 확인 실패 ({type(e).__name__})")


def check_order(rt, book, now, st, pos, fast):
    last = datetime.fromisoformat(pos["checked"]) if pos.get("checked") else None
    closed = not session_open(pos["mk"], now)
    if pos["otype"] == "MARKET":
        due = last is None or now - last >= timedelta(minutes=2)
    elif fast:
        return
    elif closed:
        due = not pos.get("closed_chk")                 # 장이 끝나면 당일 주문은 자동 취소 → 결과 한 번 확인
        pos["closed_chk"] = True
    else:
        px, lo, _ = last_price(rt, pos, now)
        touched = lo is not None and pos.get("limit") and lo <= pos["limit"]
        gap = timedelta(minutes=10) if touched else LIMIT_CHECK
        due = last is None or now - last >= gap
    if not due:
        return
    api = Api(book, now)
    o = api.call("GET", f"/api/v1/orders/{pos['order_id']}", acct=api.acct(st))
    pos["checked"] = now.isoformat()
    touch()
    stt = str((o or {}).get("status") or "")
    ex = (o or {}).get("execution") or {}
    filled = int(float(str(ex.get("filledQuantity") or 0)))
    avg = float(str(ex.get("averageFilledPrice") or 0) or 0) or None
    if stt == "FILLED" or (stt in ("CANCELED", "REJECTED") and filled > 0):
        pos.update(status="open", filled=filled, avg=avg, opened=now.isoformat())
        note(st, now, pos["kind"], pos["mk"], pos["name"], "filled", qty=filled, px=avg)
        tg_text(f"✅ 체결됐어요 · {pos['name']} {filled}주 · 평균 {_money(pos['mk'], avg or 0)}")
        protect(api, st, pos, now)
        RUN_NOTE.append("체결")
    elif stt in ("CANCELED", "REJECTED"):
        pos.update(status="canceled", closed=now.isoformat())
        note(st, now, pos["kind"], pos["mk"], pos["name"], "canceled", ok=stt == "CANCELED")
        tg_text(f"ℹ {pos['name']}: 매수 기준가에 안 닿아 주문이 취소됐어요 (체결 0주)." if stt == "CANCELED"
                else f"⚠ {pos['name']}: 토스증권이 주문을 거절했어요.")


def check_sell(book, now, st, pos):
    last = datetime.fromisoformat(pos["checked"]) if pos.get("checked") else None
    if last and now - last < timedelta(minutes=2):
        return
    api = Api(book, now)
    o = api.call("GET", f"/api/v1/orders/{pos['sell_order']}", acct=api.acct(st))
    pos["checked"] = now.isoformat()
    touch()
    stt = str((o or {}).get("status") or "")
    ex = (o or {}).get("execution") or {}
    if stt == "FILLED":
        px = float(str(ex.get("averageFilledPrice") or 0) or 0)
        r = (px / pos["avg"] - 1) * 100 if pos.get("avg") and px else None
        pos.update(status="closed", closed=now.isoformat(), exit=px, ret=round(r, 2) if r is not None else None)
        note(st, now, pos["kind"], pos["mk"], pos["name"], "sold", qty=pos["filled"], px=px)
        tg_text(f"🔵 팔렸어요 · {pos['name']} · {_money(pos['mk'], px)}" + (f" ({r:+.2f}%, 수수료 전)" if r is not None else ""))
    elif stt in ("CANCELED", "REJECTED"):
        pos["status"] = "open"
        tg_text(f"⚠ {pos['name']}: 매도 주문이 체결되지 않았어요 ({stt}). 토스증권 앱에서 확인해 주세요.")


def protect(api, st, pos, now):
    """체결 직후 토스증권 조건주문: 5분 타점 = 손절·목표 OCO, 스윙 = 손절 하나"""
    import realtime_alert as rt
    mk = pos["mk"]
    stop = float(pos["stop"])
    leg_stop = {"orderSide": "SELL", "triggerPrice": str(rt.tick_round(mk, stop)),
                "orderPrice": str(rt.tick_round(mk, stop * (1 - STOP_SLIP), down=True))}
    if mk == "kr":
        leg_stop = {k: (str(int(float(v))) if k != "orderSide" else v) for k, v in leg_stop.items()}
    body = {"clientOrderId": f"tc-{pos['id']}-{int(stop)}"[:36], "symbol": pos["sym"], "quantity": str(int(pos["filled"])),
            "orderType": "LIMIT", "first": leg_stop}
    if pos["kind"] == "kr5" and pos.get("tgt"):
        tgt = rt.tick_round(mk, float(pos["tgt"]))
        body.update(type="OCO", second={"orderSide": "SELL", "triggerPrice": str(int(tgt)) if mk == "kr" else str(tgt),
                                        "orderPrice": str(int(tgt)) if mk == "kr" else str(tgt)},
                    expireDate=(now.astimezone(KST).date() + timedelta(days=OCO_DAYS)).isoformat())
    else:
        body.update(type="SINGLE", expireDate=(now.astimezone(KST).date() + timedelta(days=STOP_DAYS)).isoformat())
    try:
        res = api.call("POST", "/api/v1/conditional-orders", acct=api.acct(st), body=body)
        cid = next((str(v) for k, v in (res or {}).items() if "id" in k.lower() and "client" not in k.lower() and v), "")
        pos.update(cond_id=cid or None, cond_trigger=stop, cond_type=body["type"], cond_exp=body["expireDate"], cond_fail=None)
        note(st, now, pos["kind"], mk, pos["name"], "protect", px=stop)
        tg_text(f"🛡 토스증권에 조건주문을 걸었어요 · {pos['name']} · 손절 {_money(mk, stop)}"
                + (f" · 목표 {_money(mk, float(pos['tgt']))}" if body["type"] == "OCO" else " (손절가가 오르면 새로 걸어요)"))
    except Exception as e:
        pos.update(cond_id=None, cond_fail=why_ko(e))
        note(st, now, pos["kind"], mk, pos["name"], "protect", ok=False, why=pos["cond_fail"])
        tg_text(f"⚠ 조건주문을 걸지 못했어요 · {pos['name']}\n{pos['cond_fail']}\n토스증권 앱에서 손절가 {_money(mk, stop)} 주문을 직접 걸어 주세요. "
                "엔진도 손절가를 지켜보다가 지나면 '팔기' 단추를 보내요.")


def watch_open(rt, book, now, st, pos):
    """들고 있는 것: 손절가를 지났는데 남아 있는지 · 스윙 손절가 올리기 · 조건주문 만료"""
    mk = pos["mk"]
    if pos["kind"] == "swing" and pos.get("swing_id"):
        sp = swing_pos(pos["swing_id"])
        if sp and sp.get("stop") and pos.get("cond_trigger") and float(sp["stop"]) >= float(pos["cond_trigger"]) * (1 + TRAIL_STEP) \
                and pos.get("trail_day") != kday(now) and session_open(mk, now):
            api = Api(book, now)
            try:
                if pos.get("cond_id"):
                    api.call("DELETE", f"/api/v1/conditional-orders/{pos['cond_id']}", acct=api.acct(st))
                pos["stop"], pos["trail_day"] = float(sp["stop"]), kday(now)
                protect(api, st, pos, now)
            except Exception as e:
                tg_text(f"⚠ {pos['name']}: 손절가 올리기 실패 · {why_ko(e)}")
            touch()
    exp = pos.get("cond_exp")
    if exp and kday(now) > exp:
        propose_sell(pos, now, "조건주문 기간이 끝났어요")
        pos["cond_exp"] = None
        touch()
    if not session_open(mk, now):
        return
    px, lo, hi = last_price(rt, pos, now)
    if px is None:
        return
    stop = float(pos["stop"])
    hit_stop = lo is not None and lo <= stop
    hit_tgt = pos["kind"] == "kr5" and pos.get("tgt") and hi is not None and hi >= float(pos["tgt"])
    if not (hit_stop or hit_tgt):
        return
    last = datetime.fromisoformat(pos["held_chk"]) if pos.get("held_chk") else None
    if last and now - last < timedelta(minutes=30):
        return
    api = Api(book, now)
    sq = sellable(api, api.acct(st), pos)
    pos["held_chk"] = now.isoformat()
    touch()
    if sq <= 0:
        pos.update(status="closed", closed=now.isoformat())
        note(st, now, pos["kind"], mk, pos["name"], "closed-by-broker")
        tg_text(f"🔵 조건주문이 실행돼 팔렸어요 · {pos['name']} ({'목표가' if hit_tgt and not hit_stop else '손절가'})")
    elif hit_stop and (px <= stop * (1 - STOP_SLIP) or pos.get("cond_fail")):
        propose_sell(pos, now, f"손절가 {_money(mk, stop)}를 지났는데 아직 들고 있어요", urgent=True)


def swing_pos(sid):
    try:
        import swing_alert
        return next((p for p in swing_alert.load().get("pos") or [] if p.get("id") == sid), None)
    except Exception:
        return None


def on_swing_close(c, now):
    """swing_alert가 스윙 종목을 정리했을 때: 40거래일이면 팔기 제안 (손절은 조건주문 · watch_open이 맡음)"""
    try:
        st = load()
        pos = next((x for x in st["pos"] if x.get("swing_id") == c.get("id") and x["status"] == "open"), None)
        if pos and c.get("why") == "time":
            propose_sell(pos, now, "스윙 40거래일이 지났어요")
    except Exception as e:
        print(f"자동 매매 스윙 정리 확인 실패 ({type(e).__name__})")


# ---------- 엔진에서 부르는 곳 ----------

def expire(now):
    st = load()
    for p in st["props"]:
        if p["status"] == "wait" and datetime.fromisoformat(p["exp"]) < now:
            p["status"] = "expired"
            touch()
            tg_edit(p.get("mid"), p["text"] + "\n\n⌛ 시간이 지나서 주문하지 않았어요.")


def step(rt, book, now, fast=False):
    """5분 실행 · 30초 빠른 확인마다 → 공개 기록용 짧은 문구 (개수만)"""
    if not ab.enabled() or not tg.BOT:
        return ""
    st = load()
    try:
        poll_telegram(rt, book, now)
        expire(now)
        execute_due(rt, book, now)
        if st["pos"]:
            follow(rt, book, now, fast)
    except Exception as e:
        print(f"자동 매매 실패 ({type(e).__name__})")
    save(now)
    if fast:
        return ""
    held = sum(1 for x in st["pos"] if x["status"] in ("ordered", "open", "selling"))
    c = cfg()
    bits = [("켬" if c["on"] else "꺼짐")] + ([f"보유 {held}"] if held else []) + \
           [f"{k} {RUN_NOTE.count(k)}" for k in ("제안", "승인", "주문", "체결", "매도", "실패") if RUN_NOTE.count(k)]
    quiet = not c["on"] and not held and not RUN_NOTE
    RUN_NOTE.clear()
    return "" if quiet else " · 자동 매매 " + " ".join(bits)
