# 토스증권 자동 매매 — 시안님 계좌 하나만 · 텔레그램 '사기' 단추를 눌러야 주문해요
#
# 흐름
#   1) 제안: 국장 5분 매수 타점(검증된 조건 통과 + 안전 점검 '높음') · 스윙 매수 후보(국장·미장)가 나오면
#      텔레그램으로 [✅ 사기] [건너뛰기] 단추를 보내요. 5분 타점은 10분 안, 스윙은 다음 장 시작 전까지 눌러야 해요.
#   2) 주문: '사기'를 누르면 1회 금액(기본 10만원) 안에서 정수 주식만 사요. 하루 최대 3번 · 자동 보유 최대 5종목.
#      5분 타점은 알림의 매수 기준가로 지정가(당일 유효), 스윙은 장 시작 3분 뒤 시장가.
#   3) 체결되면 바로 토스증권에 조건주문을 걸어요: 5분 타점은 손절·목표 OCO, 스윙은 손절 하나(손절가가 3% 넘게
#      오르면 새로 걸어요). 서버가 멈춰도 증권사가 지켜요.
#   ★ 직접 산 종목은 사지도 팔지도 않아요
#      - 계좌나 앱 '보유'에 있거나 직접 넣은 매수 주문이 있는 종목은 제안도 주문도 안 해요.
#      - 자동으로 산 뒤 같은 종목을 직접 사거나 파시면(계좌 수량이 자동으로 산 수량과 다르면) 그때부터 손을 떼요:
#        걸어 둔 조건주문을 취소하고, 더는 팔지 않고, 텔레그램으로 알려 드려요.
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
FILL_CHECK = timedelta(minutes=20)               # 지정가가 아직 안 닿았으면 20분마다만 확인 (닿으면 2분마다)
RESEND = timedelta(minutes=8)                    # 결과를 모르는 주문을 같은 번호로 다시 물어볼 수 있는 시간 (토스 기준 10분)
SWING_LATE = timedelta(minutes=30)               # 스윙은 장 시작 뒤 이 시간 안에만 사요
LOSS_N, LOSS_PCT = 2, 0.10                       # 하루 손실 한도: 손실 2번 또는 1회 금액의 10% → 그날은 새로 안 사요
HOLD_CHECK = timedelta(hours=2)                  # 직접 사고파신 것이 섞였는지 장중에 확인하는 간격 (팔기 전에는 항상)
CALL_RESERVE = 60                                # 이번 달 남은 중계 호출이 이보다 적으면 새로 안 사요 (손절 · 매도용으로 남김)
FX = 1400.0                                      # 손실 한도 계산용 원/달러 (대략)
MK_KO = {"kr": "국장", "us": "미장"}
STRAT_KO = {"pull": "상승 추세 속 눌림", "brk": "20일 고점 돌파", "weak": "급락 눌림"}
RUN_NOTE = []                                    # 이번 실행 공개 기록용 (개수만)


class TossError(Exception):
    def __init__(self, code, msg="", status=None):
        super().__init__(f"{code} {msg}".strip())
        self.code, self.msg, self.status = code, msg, status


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
                 "day": s.get("day") or {}, "loss": s.get("loss") or {}, "seen": s.get("seen") or [], "acct": s.get("acct"), "dirty": False}
    return STATE


def touch():
    load()["dirty"] = True


def save(now):
    st = load()
    if not st.get("dirty"):
        return
    cut = (now - timedelta(days=14)).isoformat()
    st["props"] = [p for p in st["props"] if p.get("status") in ("wait", "ok", "sending") or p.get("at", "") >= cut][-80:]
    st["pos"] = [p for p in st["pos"] if p.get("status") in ("ordered", "open", "selling") or p.get("closed", "") >= cut][-60:]
    st["log"] = st["log"][-40:]
    st["seen"] = st["seen"][-300:]
    keep = sorted(st["day"])[-10:]
    st["day"] = {d: st["day"][d] for d in keep}
    st["loss"] = {d: v for d, v in sorted((st.get("loss") or {}).items())[-10:]}
    ab.put_kv(KEY_ST, {**{k: v for k, v in st.items() if k != "dirty"}, "at": now.isoformat()})   # 실패하면 dirty가 남아 다시 저장
    st["dirty"] = False


def note(st, now, kind, mk, name, act, ok=True, qty=None, px=None, why=None):
    st["log"].append({"at": now.isoformat(), "kind": kind, "mk": mk, "name": name, "act": act, "ok": ok,
                      "qty": qty, "px": px, "why": why})
    touch()


# ---------- 시장 시간 ----------

def session_open(mk, now):
    """정규장 중인지 (주말 · 공휴일 · 조기 마감은 엔진 달력을 따름 · 미장 프리/애프터마켓은 아님)"""
    try:
        import realtime_alert as rt
        s = rt.session(mk, now)
        return bool(s) and s[0] <= rt._hm(now, mk)[1] < s[1]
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

    def token(self, force=False):
        if force or not self.tok:
            try:
                self.tok = bs.toss_token(self.now, self.count, force=force)
            except bs.SyncError as e:
                raise TossError("token", str(e)) from None
        return self.tok

    def call(self, method, path, acct=None, body=None, params=None, again=True):
        tok = self.token(force=not again)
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
        if r.status_code == 401 and again:               # 토큰이 바뀌었으면 새로 받아 한 번만 다시 (401은 주문이 안 들어간 것)
            return self.call(method, path, acct, body, params, again=False)
        if r.status_code >= 400:
            code, msg = err_of(j, r.status_code)
            raise TossError(code, msg, r.status_code)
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
        if e.code in ("daily-loss", "below-stop", "gap-up", "already-held", "own-order", "holdings", "no-position"):
            return e.msg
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
    if len(ups) >= 80 and all(u.get("update_id") for u in ups):   # 한 번에 100개까지만 와서, 쌓이면 처리한 것까지 비워요 (단추가 밀리지 않게)
        try:
            tg._req("getUpdates", "get", params={"offset": max(u["update_id"] for u in ups) + 1, "limit": 1, "timeout": 0})
        except Exception:
            pass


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
        return tg_answer(cq.get("id"), {"ok": "이미 눌렀어요", "sending": "주문을 확인하는 중이에요", "skip": "이미 건너뛰었어요"}.get(p["status"], "이미 끝난 제안이에요"))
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
        lost = loss_stop(st, c, now)
        if lost:
            return tg_answer(cq.get("id"), lost)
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


def mine(rt, mk, yt):
    """시안님이 앱 '보유'에 갖고 있는 종목인가 (증권사 자동 반영 포함 · 중계 호출 없음)"""
    return yt in ((getattr(rt, "MY_HOLD", None) or {}).get(mk) or {})


def propose_kr5(rt, a, now):
    """엔진: 시안님께 국장 매수 타점을 보낸 직후 (점검 '높음'만)"""
    try:
        c = cfg()
        if not keys_ok() or not (c["on"] and c["kr5"]) or a.get("market") != "kr" or a.get("side") != "buy" or a.get("grade") != "높음":
            return
        lv, t = a["lv"], a["ticker"]
        sym = t.split(".")[0]
        if not re.fullmatch(r"[0-9A-Z]{6}", sym) or mine(rt, "kr", t):   # 직접 갖고 있는 종목은 제안도 안 해요
            return
        st = load()
        if any(p["sym"] == sym and p["status"] in ("wait", "ok", "sending") for p in st["props"]) or \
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
            if mine(rt, mk, x["yt"]):                     # 직접 갖고 있는 종목은 제안도 안 해요
                continue
            sym = x["yt"].split(".")[0] if mk == "kr" else x["yt"]
            if any(p["sym"] == sym and p["status"] in ("wait", "ok", "sending") for p in st["props"]) or \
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
    if any(p.get("pos") == pos["id"] and p["side"] == "SELL" and
           (p["status"] in ("wait", "ok", "sending") or p["at"] >= (now - timedelta(hours=1)).isoformat()) for p in st["props"]):
        return                                             # 진행 중이거나 1시간 안에 이미 물어봤으면 또 안 보내요
    p = {"id": _pid("x"), "kind": "sell", "side": "SELL", "mk": pos["mk"], "yt": pos["yt"], "sym": pos["sym"],
         "name": pos["name"], "qty": ours(pos), "pos": pos["id"], "at": now.isoformat(),
         "exp": (now + timedelta(hours=6)).isoformat(), "status": "wait", "when_ko": "곧"}
    p["text"] = (f"{'🚨' if urgent else '🤖'} 자동 매도 확인 · {MK_KO[pos['mk']]}\n{pos['name']} {ours(pos)}주 · {why_text}\n"
                 f"'팔기'를 누르면 걸어 둔 조건주문을 취소하고 시장가로 팔아요. (6시간 안)")
    p["mid"] = tg_buttons(p["text"], [[("🔵 팔기", f"at:{p['id']}:y"), ("그대로 두기", f"at:{p['id']}:n")]])
    st["props"].append(p)
    touch()


# ---------- 주문 실행 ----------
#
# 돈이 나가는 요청은 이 순서로만 보내요: ① 보낼 내용을 서버에 먼저 저장(status 'sending') → ② 토스증권에 전송 → ③ 결과 저장.
# 응답을 못 받으면 '실패'로 치지 않아요. 토스증권은 같은 clientOrderId를 10분 안에 다시 보내면 새 주문 대신 처음 결과를
# 돌려주므로 RESEND 안에는 똑같이 다시 묻고, 그 뒤에는 주문 목록에서 찾아요.

class Retry(Exception):
    """아직 끝나지 않음 · 다음 실행에 다시 (실패로 치지 않음)"""


def unsure(e):
    """주문이 들어갔는지 알 수 없는 오류인가 (응답 없음 · 서버 오류 · 처리 중)"""
    return isinstance(e, TossError) and (e.code == "network" or "request-in-progress" in e.code or
                                         e.status is None and e.code not in ("token", "proxy-cap") or (e.status or 0) >= 500)


def ours(pos):
    """이 도구로 산 것 중 아직 안 판 주식 수 — 직접 산 주식은 절대 세지 않아요"""
    return max(0, int(pos.get("filled") or 0) - int(pos.get("sold") or 0))


def execute_due(rt, book, now):
    st = load()
    on = cfg()["on"]
    for p in [x for x in st["props"] if x["status"] in ("ok", "sending")]:
        buy = p["side"] == "BUY"
        api = Api(book, now)
        try:
            if p["status"] == "sending":                 # 지난번에 보냈는데 결과를 모르는 것부터 확인
                settle(api, st, p, now)
                continue
            if buy and not on:                           # 그사이 자동 매매를 껐으면 사지 않아요 (팔기는 그대로)
                drop(st, p, f"⏸ {p['name']}: 자동 매매가 꺼져 있어서 주문하지 않았어요.")
                continue
            if buy and p["kind"] == "swing" and now < datetime.fromisoformat(p["go"]):
                continue
            late = (buy and p["kind"] == "kr5" and (not session_open("kr", now) or
                                                    now > datetime.fromisoformat(p["exp"]) + timedelta(minutes=10))) or \
                   (buy and p["kind"] == "swing" and now > datetime.fromisoformat(p["go"]) + SWING_LATE) or \
                   (not buy and now > datetime.fromisoformat(p["exp"]) + timedelta(days=1))
            if late:
                drop(st, p, f"⌛ {p['name']}: 주문할 시간이 지나서 주문하지 않았어요.")
                continue
            if not session_open(p["mk"], now):
                continue
            (buy_now if buy else sell_now)(rt, api, st, p, now)
        except Retry as e:
            p["tries"] = int(p.get("tries") or 0) + 1
            touch()
            if p["status"] == "ok" and p["tries"] >= 10:
                fail(st, p, now, str(e) or "여러 번 시도했지만 끝내지 못했어요")
        except Exception as e:
            if p["status"] == "sending":                 # 전송 뒤의 오류는 결과를 모르는 것 → 다음 실행에 확인
                touch()
                print(f"자동 매매 주문 결과 확인 대기 ({type(e).__name__})")
            else:
                fail(st, p, now, why_ko(e))


def fail(st, p, now, why):
    p["status"], p["why"] = "fail", why
    refund(st, p)
    note(st, now, p["kind"], p["mk"], p["name"], "buy" if p["side"] == "BUY" else "sell", ok=False, why=why)
    tg_text(f"⚠ 자동 {'매수' if p['side'] == 'BUY' else '매도'} 못 했어요 · {p['name']}\n{why}")
    RUN_NOTE.append("실패")


def drop(st, p, text):
    p["status"] = "expired"
    refund(st, p)
    touch()
    tg_text(text)


def refund(st, p):
    """주문이 안 나간 '사기'는 하루 횟수에서 빼요"""
    if p.get("side") == "BUY" and p.get("ok_at"):
        d = kday(datetime.fromisoformat(p["ok_at"]))
        if st["day"].get(d):
            st["day"][d] -= 1
        p["ok_at"] = None


def loss_stop(st, c, now):
    """오늘 손실 한도에 닿았나 → 이유 또는 None"""
    d = (st.get("loss") or {}).get(kday(now)) or {}
    if int(d.get("n") or 0) >= LOSS_N:
        return f"오늘 자동 매매 손실이 {d['n']}번이라 새로 사지 않아요"
    if float(d.get("krw") or 0) >= c["amt"] * LOSS_PCT:
        return f"오늘 자동 매매 손실이 약 {float(d['krw']):,.0f}원이라 새로 사지 않아요"
    return None


def buy_now(rt, api, st, p, now):
    stop_why = loss_stop(st, cfg(), now)
    if stop_why:
        raise TossError("daily-loss", stop_why)
    if api.left() < CALL_RESERVE:                        # 팔기 · 손절에 쓸 호출은 남겨 둬요
        raise TossError("proxy-cap")
    mk = p["mk"]
    px, _, _ = last_price(rt, p, now, now - timedelta(minutes=30))
    if px is not None and px <= float(p["stop"]):
        raise TossError("below-stop", "가격이 이미 손절가 아래라 사지 않았어요")
    if px is not None and p["kind"] == "swing" and px > float(p["ref"]) * 1.03:
        raise TossError("gap-up", "시작 가격이 어제 종가보다 3% 넘게 높아서 사지 않았어요")
    acct = api.acct(st)
    if mine(rt, mk, p["yt"]) or held_qty(api, acct, p["sym"]) > 0:       # 직접 산 종목은 절대 안 사요
        raise TossError("already-held", "직접 갖고 계신 종목이라 자동으로 사지 않아요")
    j = api.call("GET", "/api/v1/orders", acct=acct, params={"status": "OPEN", "symbol": p["sym"]})
    if not isinstance(j, dict) or not isinstance(j.get("orders"), list):
        raise TossError("holdings", "걸려 있는 주문을 확인하지 못해서 사지 않았어요")
    if j["orders"]:
        raise TossError("own-order", "직접 넣으신 주문이 있는 종목이라 자동으로 사지 않아요")
    body = {"clientOrderId": f"tn-{p['id']}", "symbol": p["sym"], "side": "BUY", "quantity": str(int(p["qty"]))}
    if p["kind"] == "kr5":
        body.update(orderType="LIMIT", price=str(int(p["buy"])), timeInForce="DAY")
        need, cur = p["qty"] * p["buy"], "KRW"
    else:
        body.update(orderType="MARKET")
        need, cur = p["qty"] * p["ref"] * 1.03, ("KRW" if mk == "kr" else "USD")
    bp = api.call("GET", "/api/v1/buying-power", acct=acct, params={"currency": cur})
    have = float(str((bp or {}).get("cashBuyingPower") or 0).replace(",", "") or 0)
    if have + 1e-9 < need:
        raise TossError("insufficient-buying-power", f"필요 약 {_money(mk, need)} · 가능 {_money(mk, have)}")
    submit(api, st, p, body, now)


def held_qty(api, acct, sym):
    """토스증권 계좌에 이미 있는 그 종목 수량 (모르면 오류를 내서 사지 않아요)"""
    j = api.holds = getattr(api, "holds", None) or api.call("GET", "/api/v1/holdings", acct=acct)   # 한 번 확인할 때 한 번만 받아요
    if not isinstance(j, dict) or not isinstance(j.get("items"), list):
        raise TossError("holdings", "보유 종목을 확인하지 못해서 사지 않았어요")
    q = 0.0
    for i in j["items"]:
        s = str((i or {}).get("symbol") or "")
        if s == sym or s == "A" + sym:
            q += float(str(i.get("quantity") or 0).replace(",", "") or 0)
    return q


def mixed(api, st, pos, now):
    """직접 사고파신 것이 섞였나 (계좌 수량 ≠ 자동으로 산 수량). 섞였으면 손을 떼고 True"""
    if pos.get("release"):
        return release(api, st, pos, now)
    q = held_qty(api, api.acct(st), pos["sym"])
    pos["hold_seen"] = now.isoformat()
    touch()
    if abs(q - ours(pos)) < 1e-9:
        pos["short"] = 0
        return False
    if q < ours(pos):                                    # 체결 직후 계좌 반영이 늦을 수 있어서 두 번 이어질 때만
        pos["short"] = int(pos.get("short") or 0) + 1
        if pos["short"] < 2:
            pos["hold_seen"] = None
            return False
    pos["release"] = True
    return release(api, st, pos, now)


def release(api, st, pos, now):
    """손 떼기: 걸어 둔 매도를 모두 취소하고 기록에서 '직접 관리'로 (취소가 안 되면 다음 실행에 다시)"""
    acct = api.acct(st)
    if pos.get("cond_id"):
        sync_cond(api, st, pos, now)
        if pos["status"] == "closed":
            return True
        if pos.get("cond_order"):
            cancel_order(api, acct, pos["cond_order"])
            return True
        if pos.get("cond_id"):
            cancel_cond(api, acct, pos)
    pos.update(status="manual", closed=now.isoformat())
    note(st, now, pos["kind"], pos["mk"], pos["name"], "manual")
    tg_text(f"✋ {pos['name']}: 직접 사고파신 것이 있어서 자동 매매가 손을 뗐어요.\n걸어 둔 손절·목표 주문을 취소했고, 앞으로 이 종목은 팔지 않아요. "
            f"자동으로 산 {ours(pos)}주도 손절이 없으니 토스증권 앱에서 직접 관리해 주세요.")
    return True


def submit(api, st, p, body, now):
    """① 먼저 저장 → ② 전송 → ③ 마무리"""
    p.update(status="sending", body=body, sent_at=now.isoformat())
    touch()
    try:
        save(now)
    except Exception:
        p["status"] = "ok"                               # 저장이 안 되면 주문도 안 보내요
        p.pop("sent_at", None)
        raise Retry("기록을 저장하지 못해 주문하지 않았어요") from None
    post(api, st, p, now)


def post(api, st, p, now):
    try:
        res = api.call("POST", "/api/v1/orders", acct=api.acct(st), body=p["body"])
    except TossError as e:
        if unsure(e) or e.code in ("token", "proxy-cap"):
            raise Retry() from None                      # 결과를 모름 → 'sending' 그대로 두고 다음 실행에 확인
        rejected(st, p, now, why_ko(e))
        return
    oid = str((res or {}).get("orderId") or "")
    if not oid:
        raise Retry()
    placed(st, p, oid, now)


def rejected(st, p, now, why):
    """토스증권이 확실히 거절함"""
    pos = next((x for x in st["pos"] if x["id"] == p.get("pos")), None)
    if pos:
        pos["status"] = "open"
    fail(st, p, now, why)


def settle(api, st, p, now):
    """보냈는데 결과를 모르는 주문: 10분 안이면 똑같이 다시 물어보고, 지났으면 주문 목록에서 찾아요"""
    sent = datetime.fromisoformat(p["sent_at"])
    if now - sent < RESEND and session_open(p["mk"], now):
        return post(api, st, p, now)
    b, day = p["body"], sent.astimezone(KST).date()
    found = []
    for s in ("OPEN", "CLOSED"):
        q = {"status": s, "symbol": b["symbol"], "from": day.isoformat(), "to": (day + timedelta(days=1)).isoformat()}
        if s == "CLOSED":
            q["limit"] = 100
        j = api.call("GET", "/api/v1/orders", acct=api.acct(st), params=q)
        if not isinstance(j, dict) or not isinstance(j.get("orders"), list):
            raise Retry()
        found += j["orders"]
    known = {str(x.get("order_id")) for x in st["pos"]} | {str(x.get("sell_order")) for x in st["pos"]}
    for o in found:
        try:
            at = datetime.fromisoformat(str(o.get("orderedAt")))
            at = at if at.tzinfo else at.replace(tzinfo=KST)
            same = o.get("side") == b["side"] and o.get("orderType") == b["orderType"] and \
                float(o.get("quantity") or 0) == float(b["quantity"]) and str(o.get("orderId")) not in known and \
                -timedelta(minutes=1) <= at - sent <= RESEND + timedelta(minutes=2)
        except (TypeError, ValueError):
            continue
        if same:
            return placed(st, p, str(o["orderId"]), now)
    rejected(st, p, now, "토스증권 응답이 없었고 주문 목록에도 없어요. 토스증권 앱에서 한 번 확인해 주세요")


def placed(st, p, oid, now):
    mk = p["mk"]
    if p["side"] == "BUY":
        st["pos"].append({"id": p["id"], "prop": p["id"], "kind": p["kind"], "mk": mk, "yt": p["yt"], "sym": p["sym"], "name": p["name"],
                          "order_id": oid, "otype": p["body"]["orderType"], "limit": p.get("buy"), "qty": int(p["qty"]), "filled": 0,
                          "sold": 0, "avg": None, "stop": p["stop"], "tgt": p.get("tgt"), "swing_id": p.get("swing_id"),
                          "status": "ordered", "ordered": p.get("sent_at") or now.isoformat(), "checked": None})
        note(st, now, p["kind"], mk, p["name"], "order", qty=int(p["qty"]), px=p.get("buy"))
        text = f"📨 토스증권에 주문 넣었어요 · {p['name']} {int(p['qty'])}주 · " + \
               (f"지정가 {_money(mk, p['buy'])} (오늘 안 닿으면 자동 취소)" if p["kind"] == "kr5" else "시장가")
        RUN_NOTE.append("주문")
    else:
        pos = next((x for x in st["pos"] if x["id"] == p["pos"]), None)
        if pos:
            pos.update(sell_order=oid, status="selling", checked=None)
        note(st, now, "sell", mk, p["name"], "sell-order", qty=int(p["body"]["quantity"]))
        text = f"📨 토스증권에 시장가 매도 넣었어요 · {p['name']} {p['body']['quantity']}주"
        RUN_NOTE.append("매도")
    p["status"] = "done"
    touch()
    try:
        save(now)                                        # 실패해도 서버에는 'sending'이 남아 있어서 다음 실행이 이어받아요
    except Exception as e:
        print(f"자동 매매 저장 실패 ({type(e).__name__})")
    tg_text(text)


def sell_now(rt, api, st, p, now):
    pos = next((x for x in st["pos"] if x["id"] == p["pos"]), None)
    if not pos:
        raise TossError("no-position", "기록에 없는 종목이에요")
    acct = api.acct(st)
    if pos.get("cond_id") and pos["status"] == "open":
        sync_cond(api, st, pos, now)                     # 걸어 둔 주문이 이미 팔았는지 먼저 확인
        if pos["status"] == "open" and pos.get("cond_order"):   # 조건이 닿아 나간 지정가가 아직 안 팔림 → 취소하고 다시
            cancel_order(api, acct, pos["cond_order"])
            raise Retry("걸려 있던 매도 주문이 아직 안 풀렸어요. 토스증권 앱에서 확인해 주세요")
    if pos["status"] == "open" and ours(pos) > 0:
        if mixed(api, st, pos, now):                     # 직접 산 것이 섞였으면 팔지 않고 손을 떼요
            if pos["status"] == "open":
                raise Retry("걸려 있던 매도 주문이 아직 안 풀렸어요. 토스증권 앱에서 확인해 주세요")
        elif pos.get("short"):
            raise Retry("계좌 수량이 기록과 달라서 팔지 않았어요. 토스증권 앱에서 확인해 주세요")
        elif pos.get("cond_id"):
            cancel_cond(api, acct, pos)
    if pos["status"] != "open" or ours(pos) <= 0:
        p["status"] = "done"
        return touch()
    j = api.call("GET", "/api/v1/sellable-quantity", acct=acct, params={"symbol": pos["sym"]})
    if not isinstance(j, dict) or j.get("sellableQuantity") is None:
        raise Retry("팔 수 있는 수량을 확인하지 못했어요")
    can = int(float(str(j["sellableQuantity"]).replace(",", "")))
    if can <= 0:
        raise Retry("다른 주문에 묶여 있어서 팔 수 없어요. 토스증권 앱에서 확인해 주세요")
    n = min(ours(pos), can)                              # 이 도구로 산 수량까지만
    submit(api, st, p, {"clientOrderId": f"tn-{p['id']}", "symbol": pos["sym"], "side": "SELL", "orderType": "MARKET",
                        "quantity": str(n)}, now)


def cancel_order(api, acct, oid):
    try:
        api.call("POST", f"/api/v1/orders/{oid}/cancel", acct=acct, body={})
    except TossError as e:
        if unsure(e) or e.status in (409, 422):          # 이미 체결 · 처리 중 → 다음 확인에서 결과를 봐요
            return
        raise


def cancel_cond(api, acct, pos):
    try:
        api.call("DELETE", f"/api/v1/conditional-orders/{pos['cond_id']}", acct=acct)
    except TossError as e:
        if e.status == 409 or unsure(e):
            raise Retry("걸어 둔 조건주문을 취소하지 못했어요. 토스증권 앱에서 확인해 주세요") from None
        if e.status != 404:
            raise
    pos["cond_id"] = None
    touch()


# ---------- 체결 확인 · 조건주문 ----------

def last_price(rt, pos, now, since=None):
    """무료 시세로 → (최근가, since 뒤 저가, since 뒤 고가). 국장은 네이버 실시간, 안 되면 야후 (중계 호출 없음)"""
    m = None
    if pos["mk"] == "kr":
        try:
            import naver_kr
            m = naver_kr.fetch([pos["yt"]], now).get(pos["yt"])
        except Exception:
            m = None
    if m is None or not len(m):
        try:
            m = rt.fetch_many([pos["yt"]], "1d", "1m").get(pos["yt"])
        except Exception:
            m = None
    try:
        m = m.dropna(subset=["Close"])
        if not len(m):
            return None, None, None
        px = float(m["Close"].iloc[-1])
        if since is not None:                            # 사기 전 가격으로 '손절가에 닿았다'고 잘못 보지 않게
            idx = m.index if m.index.tz is not None else m.index.tz_localize("UTC")
            m = m[idx > since]
        return (px, float(m["Low"].min()), float(m["High"].max())) if len(m) else (px, None, None)
    except Exception:
        return None, None, None


def follow(rt, book, now, fast=False):
    """주문 · 보유 따라가기: 체결되면 조건주문, 손절가를 지났는데 남아 있으면 팔기 제안, 스윙 손절가 올리기"""
    st = load()
    for pos in [x for x in st["pos"] if x["status"] in ("ordered", "open", "selling")]:
        try:
            if pos["status"] == "ordered":
                check_order(rt, book, now, st, pos)
            elif pos["status"] == "selling":
                check_sell(book, now, st, pos)
            elif not fast:
                watch_open(rt, book, now, st, pos)
        except Exception as e:
            print(f"자동 매매 확인 실패 ({type(e).__name__})")


def _since(pos, key):
    return datetime.fromisoformat(pos[key]) if pos.get(key) else None


def exec_of(o):
    ex = (o or {}).get("execution") or {}
    n = int(float(str(ex.get("filledQuantity") or 0).replace(",", "") or 0))
    px = float(str(ex.get("averageFilledPrice") or 0).replace(",", "") or 0) or None
    return str((o or {}).get("status") or ""), n, px


def check_order(rt, book, now, st, pos):
    last = _since(pos, "checked")
    closed = not session_open(pos["mk"], now)
    if closed:                                           # 장이 끝나면 당일 주문은 자동 취소 → 결과가 나올 때까지 확인
        n = int(pos.get("closed_n") or 0)
        gap = timedelta(minutes=10) if n < 6 else timedelta(hours=6)
    elif pos["otype"] == "MARKET":
        gap = timedelta(minutes=1)
    else:
        _, lo, _ = last_price(rt, pos, now, datetime.fromisoformat(pos["ordered"]) - timedelta(minutes=1))
        gap = timedelta(minutes=2) if lo is not None and pos.get("limit") and lo <= pos["limit"] else FILL_CHECK
    if last is not None and now - last < gap:
        return
    api = Api(book, now)
    stt, filled, avg = exec_of(api.call("GET", f"/api/v1/orders/{pos['order_id']}", acct=api.acct(st)))
    pos["checked"] = now.isoformat()
    if closed:
        pos["closed_n"] = int(pos.get("closed_n") or 0) + 1
    touch()
    if stt == "FILLED" or (stt in ("CANCELED", "REJECTED") and filled > 0):
        pos.update(status="open", filled=filled, avg=avg, opened=now.isoformat())
        note(st, now, pos["kind"], pos["mk"], pos["name"], "filled", qty=filled, px=avg)
        tg_text(f"✅ 체결됐어요 · {pos['name']} {filled}주 · 평균 {_money(pos['mk'], avg or 0)}")
        RUN_NOTE.append("체결")
        if held_qty(api, api.acct(st), pos["sym"]) > filled:   # 사는 사이에 직접도 사셨으면 손절도 걸지 않아요
            pos["release"] = True
            release(api, st, pos, now)
        else:
            protect(api, st, pos, now)
    elif stt in ("CANCELED", "REJECTED"):
        pos.update(status="canceled", closed=now.isoformat())
        note(st, now, pos["kind"], pos["mk"], pos["name"], "canceled", ok=stt == "CANCELED")
        tg_text(f"ℹ {pos['name']}: 매수 기준가에 안 닿아 주문이 취소됐어요 (체결 0주)." if stt == "CANCELED"
                else f"⚠ {pos['name']}: 토스증권이 주문을 거절했어요.")
    elif stt == "PARTIAL_FILLED" and filled > 0 and not closed:
        cancel_order(api, api.acct(st), pos["order_id"])  # 일부만 사졌으면 나머지는 취소 → 산 만큼 바로 손절을 걸어요


def check_sell(book, now, st, pos):
    last = _since(pos, "checked")
    if last and now - last < timedelta(minutes=1 if session_open(pos["mk"], now) else 30):
        return
    api = Api(book, now)
    stt, n, px = exec_of(api.call("GET", f"/api/v1/orders/{pos['sell_order']}", acct=api.acct(st)))
    pos["checked"] = now.isoformat()
    touch()
    if stt == "FILLED" or (stt in ("CANCELED", "REJECTED") and n > 0):
        sold(st, pos, now, n, px, "🔵 팔렸어요")
        if pos["status"] != "closed":
            pos["status"] = "open"
    elif stt in ("CANCELED", "REJECTED"):
        pos["status"] = "open"                           # 조건주문은 다음 확인에서 다시 걸어요
        tg_text(f"⚠ {pos['name']}: 매도 주문이 체결되지 않았어요. 손절 조건주문을 다시 걸게요.")


def sold(st, pos, now, n, px, title):
    """n주가 px에 팔림 → 남은 게 없으면 끝"""
    n = min(int(n), ours(pos))
    pos["sold"] = int(pos.get("sold") or 0) + n
    if px:
        pos["got"] = float(pos.get("got") or 0) + n * px
    touch()
    if ours(pos) <= 0:
        avg = pos["got"] / pos["sold"] if pos.get("got") and pos["sold"] else px
        close_pos(st, pos, now, avg, f"{title} · {pos['name']}")


def close_pos(st, pos, now, px, text):
    r = (px / pos["avg"] - 1) * 100 if pos.get("avg") and px else None
    pos.update(status="closed", closed=now.isoformat(), exit=px, ret=round(r, 2) if r is not None else None, cond_id=None)
    if r is not None and r < 0:
        d = st.setdefault("loss", {}).setdefault(kday(now), {"n": 0, "krw": 0.0})
        d["n"] += 1
        d["krw"] = round(d["krw"] + (pos["avg"] - px) * int(pos["filled"]) * (1 if pos["mk"] == "kr" else FX), 0)
    note(st, now, pos["kind"], pos["mk"], pos["name"], "sold" if px else "sold-already", qty=pos.get("filled"), px=px)
    tg_text(text + (f" · {_money(pos['mk'], px)}" if px else "") + (f" ({r:+.2f}%, 수수료 전)" if r is not None else ""))


def protect(api, st, pos, now):
    """체결 직후 토스증권 조건주문: 5분 타점 = 목표·손절 OCO, 스윙 = 손절 하나"""
    import realtime_alert as rt
    mk, stop, n = pos["mk"], float(pos["stop"]), ours(pos)
    if n <= 0 or pos.get("cond_id"):
        return

    def leg(trigger, limit):
        f = (lambda v: str(int(v))) if mk == "kr" else (lambda v: f"{v:.2f}")
        return {"orderSide": "SELL", "triggerPrice": f(rt.tick_round(mk, trigger)), "orderPrice": f(rt.tick_round(mk, limit, down=True))}

    cut = leg(stop, stop * (1 - STOP_SLIP))
    pos["cond_try"], pos["cond_at"] = int(pos.get("cond_try") or 0) + 1, now.isoformat()
    body = {"clientOrderId": f"tc-{pos['id']}-{pos['cond_try']}"[:36], "symbol": pos["sym"], "quantity": str(n), "orderType": "LIMIT"}
    if pos["kind"] == "kr5" and pos.get("tgt"):          # 토스 규칙: 첫째 감시가(목표) > 현재가 > 둘째 감시가(손절)
        body.update(type="OCO", first=leg(float(pos["tgt"]), float(pos["tgt"])), second=cut,
                    expireDate=(now.astimezone(KST).date() + timedelta(days=OCO_DAYS)).isoformat())
    else:
        body.update(type="SINGLE", first=cut, expireDate=(now.astimezone(KST).date() + timedelta(days=STOP_DAYS)).isoformat())
    touch()
    try:
        res = find_cond(api, st, pos, body) if pos["cond_try"] > 1 else None   # 지난번 것이 실은 걸려 있으면 그걸 이어서 써요
        try:
            res = res or api.call("POST", "/api/v1/conditional-orders", acct=api.acct(st), body=body)
        except TossError as e:
            if not unsure(e):
                raise
            res = api.call("POST", "/api/v1/conditional-orders", acct=api.acct(st), body=body)   # 같은 번호라 두 번 걸리지 않아요
        cid = str((res or {}).get("conditionalOrderId") or "")
        if not cid:
            raise TossError("no-conditional-id", "조건주문 번호를 받지 못했어요")
        pos.update(cond_id=cid, cond_trigger=stop, cond_type=body["type"], cond_exp=body["expireDate"], cond_fail=None,
                   cond_order=None, cond_seen=now.isoformat())
        note(st, now, pos["kind"], mk, pos["name"], "protect", px=stop)
        tg_text(f"🛡 토스증권에 조건주문을 걸었어요 · {pos['name']} {n}주 · 손절 {_money(mk, stop)}"
                + (f" · 목표 {_money(mk, float(pos['tgt']))}" if body["type"] == "OCO" else " (손절가가 오르면 새로 걸어요)"))
    except Exception as e:
        first = not pos.get("cond_fail")
        pos.update(cond_id=None, cond_fail=why_ko(e))
        note(st, now, pos["kind"], mk, pos["name"], "protect", ok=False, why=pos["cond_fail"])
        if first:
            tg_text(f"🚨 손절 조건주문을 걸지 못했어요 · {pos['name']} {n}주\n{pos['cond_fail']}\n"
                    f"지금 토스증권 앱에서 손절가 {_money(mk, stop)} 주문을 직접 걸어 주세요. 엔진도 10분마다 다시 시도해요.")


def find_cond(api, st, pos, body):
    """응답을 못 받았던 조건주문이 이미 걸려 있나 (같은 종목 · 종류 · 수량 · 감시가)"""
    j = api.call("GET", "/api/v1/conditional-orders", acct=api.acct(st), params={"status": "OPEN", "symbol": pos["sym"], "limit": 100})
    if not isinstance(j, dict) or not isinstance(j.get("conditionalOrders"), list):
        raise TossError("conditional-list", "걸려 있는 조건주문을 확인하지 못했어요")
    same = lambda k, c: float((c.get(k) or {}).get("triggerPrice") or 0) == float((body.get(k) or {}).get("triggerPrice") or 0)
    return next((c for c in j["conditionalOrders"] if c.get("type") == body["type"] and same("first", c) and same("second", c)
                 and float(c.get("quantity") or 0) == float(body["quantity"])), None)


def sync_cond(api, st, pos, now):
    """걸어 둔 조건주문이 팔았는지 토스증권에서 확인 (계좌 전체 수량이 아니라 이 주문만 봐요)"""
    try:
        c = api.call("GET", f"/api/v1/conditional-orders/{pos['cond_id']}", acct=api.acct(st))
    except TossError as e:
        if e.status != 404:
            raise
        pos.update(cond_id=None, cond_order=None)        # 앱에서 직접 지우신 경우 → 다시 걸어요
        return touch()
    pos["cond_seen"] = now.isoformat()
    touch()
    if not isinstance(c, dict):
        return
    done = str(c.get("status") or "") in ("COMPLETED", "EXPIRED")
    pos["cond_order"] = None
    n, got, alive = 0, 0.0, False
    for k in ("first", "second"):
        oid = (c.get(k) or {}).get("triggeredOrderId")
        if not oid:
            continue
        stt, q, px = exec_of(api.call("GET", f"/api/v1/orders/{oid}", acct=api.acct(st)))
        n, got = n + q, got + q * (px or 0)
        if stt not in ("FILLED", "CANCELED", "REJECTED"):
            pos["cond_order"], alive = str(oid), True
        else:
            done = True                                  # 나간 주문이 끝났으면 이 조건주문의 할 일은 끝
    if alive or not done:
        return
    pos["cond_id"] = None
    if n > 0:
        sold(st, pos, now, n, got / n if got else None, "🔵 조건주문이 실행돼 팔렸어요")


def watch_open(rt, book, now, st, pos):
    """들고 있는 것: 손절이 걸려 있는지 · 팔렸는지 · 스윙 손절가 올리기"""
    mk, api = pos["mk"], Api(book, now)
    if ours(pos) <= 0:
        return close_pos(st, pos, now, None, f"ℹ {pos['name']}: 남은 수량이 없어요")
    if not session_open(mk, now):
        return
    chk = _since(pos, "hold_seen")
    if pos.get("release") or chk is None or now - chk >= HOLD_CHECK:     # 직접 사고파신 것이 섞였으면 손 떼기
        if pos.get("cond_id") and not pos.get("release"):
            sync_cond(api, st, pos, now)                 # 조건주문이 판 것을 '직접 파신 것'으로 잘못 보지 않게 먼저
            if pos["status"] == "closed":
                return
        # 조건주문이 팔고 있는 중이면 수량이 잠깐 달라서, 끝난 뒤에 확인해요
        if (pos.get("release") or not pos.get("cond_order")) and mixed(api, st, pos, now):
            return
    px, lo, hi = last_price(rt, pos, now, datetime.fromisoformat(pos["opened"]))
    seen, stop = _since(pos, "cond_seen"), float(pos["stop"])
    hit = (lo is not None and lo <= stop) or (pos["kind"] == "kr5" and pos.get("tgt") and hi is not None and hi >= float(pos["tgt"]))
    if pos.get("cond_id") and (seen is None or now - seen >= (timedelta(minutes=10) if hit or pos.get("cond_order") else timedelta(hours=20))):
        sync_cond(api, st, pos, now)
        if pos["status"] == "closed":
            return
    if pos["kind"] == "swing" and pos.get("swing_id") and pos.get("trail_day") != kday(now) and not pos.get("cond_order"):
        sp = swing_pos(pos["swing_id"])
        new = float((sp or {}).get("stop") or 0)
        base = float(pos.get("cond_trigger") or stop)
        if new >= base * (1 + TRAIL_STEP) and (px is None or px > new):
            if pos.get("cond_id"):
                sync_cond(api, st, pos, now)
                if pos["status"] == "closed" or pos.get("cond_order"):
                    return
                if pos.get("cond_id"):
                    cancel_cond(api, api.acct(st), pos)
            pos["stop"], pos["trail_day"], stop = new, kday(now), new
            touch()
    if px is not None and px <= stop * (1 - STOP_SLIP):   # 손절 지정가보다 더 빠졌는데 아직 있음
        return propose_sell(pos, now, f"손절가 {_money(mk, stop)}보다 많이 내렸는데 아직 들고 있어요", urgent=True)
    if pos.get("cond_id"):
        return
    if px is not None and px <= stop:
        return propose_sell(pos, now, f"손절가 {_money(mk, stop)}에 닿았는데 조건주문이 없어요", urgent=True)
    at = _since(pos, "cond_at")
    if at is None or now - at >= timedelta(minutes=10) or not pos.get("cond_fail"):
        protect(api, st, pos, now)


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
    st = load()                                          # 기록을 못 읽으면 여기서 멈춰요 (모르는 상태로 주문하지 않게)
    for job in (lambda: poll_telegram(rt, book, now), lambda: expire(now), lambda: execute_due(rt, book, now),
                lambda: follow(rt, book, now, fast) if st["pos"] else None):
        try:
            job()
        except Exception as e:
            print(f"자동 매매 실패 ({type(e).__name__})")
    bad = False
    try:
        save(now)
    except Exception as e:                               # 바뀐 표시가 남아 있어서 다음 확인 때 다시 저장해요
        bad = True
        print(f"자동 매매 저장 실패 ({type(e).__name__})")
    if fast:
        return ""
    held = sum(1 for x in st["pos"] if x["status"] in ("ordered", "open", "selling"))
    c = cfg()
    bits = [("켬" if c["on"] else "꺼짐")] + ([f"보유 {held}"] if held else []) + (["저장 실패"] if bad else []) + \
           [f"{k} {RUN_NOTE.count(k)}" for k in ("제안", "승인", "주문", "체결", "매도", "실패") if RUN_NOTE.count(k)]
    quiet = not c["on"] and not held and not RUN_NOTE and not bad
    RUN_NOTE.clear()
    return "" if quiet else " · 자동 매매 " + " ".join(bits)

# ---- 파일 끝 ----
