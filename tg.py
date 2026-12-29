# 텔레그램으로 주인(시안님)에게 알림 보내기
#
# - 봇: GitHub 비밀값 TELEGRAM_BOT_TOKEN (공모주 채널과 같은 봇을 써요)
# - 받는 사람: 비밀값 TELEGRAM_CHAT_ID가 있으면 그것, 없으면 앱 서버 kv 'tg_owner'
#   처음 한 번 봇 대화방에서 '시작'(/start)을 누르거나 '타점노트 연결'이라고 보내면
#   엔진이 5분 안에 그 대화방을 찾아 연결하고 확인 메시지를 보내요.
# - 다른 사람이 같은 때 연결을 시도하면(대화방이 둘 이상) 안전하게 연결하지 않아요.
# - 봇 토큰 · 대화방 번호는 공개 기록에 남기지 않아요 (오류 글에도 주소를 빼요).

import json
import os
import re
import time
from datetime import datetime, timezone

import requests

BOT = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
API = "https://api.telegram.org/bot"
LINK_STRONG = re.compile(r"^/start\s+tajeom\s*$|타점노트\s*연결")   # 앱의 '봇 열기' 단추로 들어오면 /start tajeom
LINK_WEAK = re.compile(r"^/start\s*$")
TOSS_URL = "https://tossinvest.com"

_chat = None            # 이번 실행에서 확인한 대화방 번호 ("" = 아직 연결 전)


def _ab():
    try:
        import app_bridge
        return app_bridge if app_bridge.enabled() else None
    except Exception:
        return None


def _req(method, http="post", **kw):
    """텔레그램 호출. 실패해도 주소(봇 토큰 포함)는 오류 글에 넣지 않아요"""
    try:
        f = requests.post if http == "post" else requests.get
        return f(f"{API}{BOT}/{method}", timeout=20, **kw)
    except Exception as e:
        raise RuntimeError(f"텔레그램 연결 오류 ({type(e).__name__})") from None


def _desc(r):
    try:
        return str(r.json().get("description") or "")[:120]
    except ValueError:
        return ""


def chat():
    """주인 대화방 번호 (없으면 ""). 연결 전이면 봇 대화방에 온 연결 요청을 찾아 연결해요"""
    global _chat
    if _chat is not None:
        return _chat
    _chat = ""
    if not BOT:
        return _chat
    env = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if re.fullmatch(r"-?\d{3,20}", env):
        _chat = env
        return _chat
    ab = _ab()
    if not ab:
        return _chat
    try:
        o = ab.get_kv("tg_owner") or {}
        cid = str(o.get("chat") or "")
        if re.fullmatch(r"-?\d{3,20}", cid):
            _chat = cid
        else:
            _chat = _link(ab) or ""
    except Exception as e:
        print(f"텔레그램 연결 확인 실패 ({type(e).__name__})")
    return _chat


def _link(ab):
    now = datetime.now(timezone.utc).isoformat()
    try:                                          # 봇 아이디는 공개 정보 → 개발자 화면의 '봇 열기' 단추용
        me = (_req("getMe", "get").json() or {}).get("result") or {}
        un = str(me.get("username") or "")
        if un and (ab.get_kv("tg_bot") or {}).get("username") != un:
            ab.put_kv("tg_bot", {"username": un, "at": now})
    except Exception as e:
        print(f"텔레그램 봇 확인 실패 ({type(e).__name__})")
    r = _req("getUpdates", "get", params={"limit": 100, "timeout": 0,
                                         "allowed_updates": json.dumps(["message", "callback_query", "my_chat_member", "channel_post"])})
    if not r.ok:
        print(f"텔레그램 메시지 확인 실패 {r.status_code} {_desc(r)}")
        return None
    strong, weak = {}, {}
    for u in (r.json() or {}).get("result") or []:
        msg = u.get("message") or {}
        c = msg.get("chat") or {}
        txt = str(msg.get("text") or "").strip()
        if c.get("type") != "private":
            continue
        if LINK_STRONG.search(txt):
            strong[str(c.get("id"))] = msg.get("date", 0)
        elif LINK_WEAK.search(txt):
            weak[str(c.get("id"))] = msg.get("date", 0)
    cand = strong or weak                        # 연결 단추로 온 요청을 먼저 믿어요
    if len(cand) != 1:
        if cand:
            print(f"텔레그램 연결 요청이 {len(cand)}곳에서 와서 연결하지 않았어요 (안전을 위해)")
        return None
    cid = next(iter(cand))
    ab.put_kv("tg_owner", {"chat": cid, "at": now})
    try:
        _send(cid, "✅ 타점노트 알림이 텔레그램으로 연결됐어요!\n이제 보유 종목 매수·매도 타점이 여기로 바로 와요.", None, None)
    except Exception as e:
        print(f"연결 확인 메시지 실패 ({e})")
    print("텔레그램 연결 완료")
    return cid


def _send(cid, text, link, button):
    data = {"chat_id": cid, "text": str(text)[:4000], "disable_web_page_preview": "true"}
    if link:
        data["reply_markup"] = json.dumps({"inline_keyboard": [[{"text": button or "열기", "url": link}]]}, ensure_ascii=False)
    for i in range(3):
        r = _req("sendMessage", data=data)
        if r.ok:
            return True
        if r.status_code == 429:                  # 너무 빨리 보냄 → 기다렸다가 다시
            try:
                wait = int((r.json().get("parameters") or {}).get("retry_after", 3))
            except ValueError:
                wait = 3
            time.sleep(min(wait, 30) + 1)
            continue
        if r.status_code == 400 and "reply_markup" in data:   # 단추 주소 문제면 단추 없이 다시
            data.pop("reply_markup")
            continue
        raise RuntimeError(f"텔레그램 보내기 실패 {r.status_code} {_desc(r)}")
    raise RuntimeError("텔레그램 보내기 실패 (여러 번 시도)")


def send(text, link=None, button=None):
    """주인에게 보내기. 연결 전이면 False (부른 쪽에서 카톡으로)"""
    cid = chat()
    if not cid:
        return False
    if link == TOSS_URL and (not button or button == "확인"):
        button = "토스증권 열기"
    return _send(cid, text, link, button)
