# 구독자 모으기 도우미
#   owner-connect   : 시안님이 봇에게 /start 를 보낸 뒤 실행 → 시안님 텔레그램 대화방 번호를 찾아 파일로 넘겨요 (워크플로가 비밀값으로 저장)
#   weekly-copy     : 매주 월요일, 카페용·네이버 블로그용 복사 글을 시안님 텔레그램으로 보내요
#   threads-connect : 스레드 동의 후 주소창 주소(code)를 60일짜리 토큰으로 바꿔 파일로 넘겨요
#   threads-weekly  : 스레드에 주간 공모주 일정을 올리고 토큰을 새로 고쳐 파일로 넘겨요
#
# 비밀값: TELEGRAM_BOT_TOKEN, TELEGRAM_OWNER_CHAT_ID, THREADS_APP_ID, THREADS_APP_SECRET, THREADS_TOKEN
# 시험: DRY_RUN=1 python social.py weekly-copy

import json
import os
import sys
from datetime import date, datetime, timedelta
from urllib.parse import parse_qs, urlparse

import requests

import ipo_channel as ipo
import listing_result as lr

DRY = os.environ.get("DRY_RUN", "") not in ("", "0", "false")
OWNER = os.environ.get("TELEGRAM_OWNER_CHAT_ID", "").strip()
TH_APP_ID = os.environ.get("THREADS_APP_ID", "").strip()
TH_SECRET = os.environ.get("THREADS_APP_SECRET", "").strip()
TH_TOKEN = os.environ.get("THREADS_TOKEN", "").strip()
TH_REDIRECT = os.environ.get("THREADS_REDIRECT", "https://tldks0112-hash.github.io/")
CHANNEL = "t.me/ipo_alarm_kr"
TG = f"https://api.telegram.org/bot{ipo.BOT}"
TH = "https://graph.threads.net"
OUT = os.environ.get("OUT_FILE", "")


def write_out(v):
    if not OUT:
        sys.exit("OUT_FILE 이 없어요.")
    with open(OUT, "w") as f:
        f.write(v)


# ---------------- 주간 데이터 ----------------
def week_data(today):
    mon = today - timedelta(days=today.weekday())
    if today.weekday() >= 5:
        mon += timedelta(days=7)
    items = ipo.fetch()
    sel = sorted((it for it in items if mon <= date.fromisoformat(it["start"]) <= mon + timedelta(days=6)
                  or date.fromisoformat(it["start"]) < mon <= date.fromisoformat(it["end"])),
                 key=lambda x: (x["start"], x["name"]))
    try:
        rows = lr.fetch()
    except Exception:  # noqa: BLE001
        rows = []
    last = sorted((r for r in rows if r["close1"] is not None and r["offer"]
                   and mon - timedelta(days=7) <= date.fromisoformat(r["date"]) < mon), key=lambda r: r["date"])
    return mon, sel, last


def price(it):
    return f"{it['fixed']}원(확정)" if it["fixed"] else (f"희망 {it['band']}원" if it["band"] else "공모가 미정")


def line(it):
    return f"▪ {it['name']} | {ipo.md(it['start'])}~{ipo.md(it['end'])} | {price(it)} | {it['brokers'] or '주간사 미정'}"


def cafe_text(mon, sel, last):
    t = f"[공모주] {mon.month}/{mon.day} 주 청약 일정 정리 ({len(sel)}건)"
    b = [f"{mon.month}월 {mon.day}일 주 공모주 청약 일정 정리해서 공유해요.", ""]
    b += [line(it) for it in sel] or ["이번 주는 잡힌 청약 일정이 없어요."]
    if last:
        b += ["", "지난주 상장 첫날 결과 (공모가 → 첫날 종가)"]
        b += [f"▪ {r['name']}: {lr.won(r['offer'])} → {lr.won(r['close1'])} ({lr.fp(lr.pct(r['close1'], r['offer']))})" for r in last]
    b += ["", "청약 시작·마감, 공모가 확정, 경쟁률은 텔레그램 채널에서 매일 자동으로 받아 보고 있어요. 필요하신 분은 같이 보세요.",
          CHANNEL, "", "※ 투자 권유 아니에요. 일정은 바뀔 수 있어요."]
    return t, "\n".join(b)


def naver_text(mon, sel, last):
    t = f"{mon.month}월 {mon.day}일 주 공모주 청약 일정 총정리" + (f" ({', '.join(it['name'] for it in sel[:3])}" + (" 외)" if len(sel) > 3 else ")") if sel else "")
    b = [f"이번 주({mon.month}/{mon.day}~) 공모주 청약 일정을 정리했어요. 청약 전 공모가와 주간사를 꼭 확인하세요.", "", "■ 이번 주 청약 일정"]
    b += [line(it) for it in sel] or ["이번 주는 잡힌 청약 일정이 없어요."]
    if last:
        b += ["", "■ 지난주 상장 첫날 결과"]
        b += [f"▪ {r['name']}: 공모가 {lr.won(r['offer'])}, 시초가 {lr.won(r['open'])}, 첫날 종가 {lr.won(r['close1'])} ({lr.fp(lr.pct(r['close1'], r['offer']))})" for r in last]
    b += ["", "■ 매일 자동 알림 받기", f"청약 시작·마감일, 공모가 확정, 경쟁률, 상장 첫날 결과를 텔레그램으로 무료로 받아 보세요: {CHANNEL}",
          "", "※ 투자 권유가 아니며 일정과 가격은 바뀔 수 있어요.", "", "#공모주 #공모주청약 #공모주일정 #청약일정 #IPO #신규상장"]
    return t, "\n".join(b)


def threads_text(mon, sel, last):
    head = f"📅 {mon.month}/{mon.day} 주 공모주 청약 일정\n\n"
    tail = f"\n\n매일 자동 알림(무료): {CHANNEL}\n#공모주 #청약일정"
    body = []
    for it in sel:
        s = f"▪ {it['name']} {ipo.md(it['start'])}~ {it['fixed'] + '원' if it['fixed'] else (it['band'] + '원' if it['band'] else '')}".rstrip()
        if len(head) + len("\n".join(body + [s])) + len(tail) > 480:
            body.append(f"…외 {len(sel) - len(body)}건"); break
        body.append(s)
    if not body:
        body = ["이번 주는 잡힌 청약 일정이 없어요."]
    if last and len(head) + len("\n".join(body)) + len(tail) < 400:
        best = max(last, key=lambda r: lr.pct(r["close1"], r["offer"]) or -9)
        body.append(f"\n지난주 상장: {best['name']} 첫날 {lr.fp(lr.pct(best['close1'], best['offer']))}")
    return (head + "\n".join(body) + tail)[:500]


# ---------------- 텔레그램 ----------------
def owner_connect():
    ups = requests.get(f"{TG}/getUpdates", timeout=20).json().get("result", [])
    chats = [u["message"]["chat"] for u in ups if u.get("message", {}).get("chat", {}).get("type") == "private"]
    if not chats:
        sys.exit("봇에게 온 메시지가 없어요. 텔레그램에서 봇을 열고 /start 를 보낸 뒤 다시 실행해 주세요.")
    cid = str(chats[-1]["id"])
    requests.post(f"{TG}/sendMessage", timeout=20, data={"chat_id": cid, "text": "✅ 연결됐어요! 매주 월요일 아침에 카페·블로그용 복사 글을 여기로 보내 드릴게요."})
    write_out(cid)
    print("연결 완료 (대화방 번호는 비밀값으로만 저장해요)")


def dm(text):
    if DRY or not OWNER:
        print("----- (보내지 않음) -----\n" + text + "\n"); return
    r = requests.post(f"{TG}/sendMessage", timeout=20, data={"chat_id": OWNER, "text": text[:4000], "disable_web_page_preview": "true"})
    if not r.ok:
        sys.exit(f"텔레그램 오류 {r.status_code}: {r.text[:200]}")


def weekly_copy():
    mon, sel, last = week_data(datetime.now(ipo.KST).date())
    ct, cb = cafe_text(mon, sel, last); nt, nb = naver_text(mon, sel, last)
    dm("📋 이번 주 복사용 글이 왔어요. 아래 두 메시지를 길게 눌러 복사해서 쓰세요.\n① 공모주 카페용  ② 네이버 블로그용")
    dm(f"① 카페용\n\n제목: {ct}\n\n{cb}")
    dm(f"② 네이버 블로그용\n\n제목: {nt}\n\n{nb}")
    print("복사용 글 보냄")


# ---------------- 스레드 ----------------
def threads_connect(v):
    code = parse_qs(urlparse(v).query).get("code", [v])[0] if "code=" in v else v
    code = code.split("#")[0].strip()
    r = requests.post(f"{TH}/oauth/access_token", timeout=20, data={
        "client_id": TH_APP_ID, "client_secret": TH_SECRET, "grant_type": "authorization_code",
        "redirect_uri": TH_REDIRECT, "code": code})
    if not r.ok:
        sys.exit(f"스레드 코드 교환 실패 {r.status_code}: {r.text[:300]}\n코드는 1시간 안에 써야 해요. 동의 주소를 다시 열어 주세요.")
    short = r.json()["access_token"]
    r = requests.get(f"{TH}/access_token", timeout=20, params={"grant_type": "th_exchange_token", "client_secret": TH_SECRET, "access_token": short})
    if not r.ok:
        sys.exit(f"60일 토큰 받기 실패 {r.status_code}: {r.text[:300]}")
    me = requests.get(f"{TH}/v1.0/me", timeout=20, params={"fields": "username", "access_token": r.json()["access_token"]}).json()
    print("스레드 연결 완료:", "@" + str(me.get("username")))
    write_out(r.json()["access_token"])


def threads_weekly():
    mon, sel, last = week_data(datetime.now(ipo.KST).date())
    text = threads_text(mon, sel, last)
    if DRY or not TH_TOKEN:
        print("----- (스레드에 안 올림) -----\n" + text); return
    r = requests.post(f"{TH}/v1.0/me/threads", timeout=30, data={"media_type": "TEXT", "text": text, "access_token": TH_TOKEN})
    if not r.ok:
        sys.exit(f"스레드 글 만들기 실패 {r.status_code}: {r.text[:300]}")
    cid = r.json()["id"]
    import time; time.sleep(5)
    r = requests.post(f"{TH}/v1.0/me/threads_publish", timeout=30, data={"creation_id": cid, "access_token": TH_TOKEN})
    if not r.ok:
        sys.exit(f"스레드 게시 실패 {r.status_code}: {r.text[:300]}")
    print("스레드 게시 완료")
    r = requests.get(f"{TH}/refresh_access_token", timeout=20, params={"grant_type": "th_refresh_token", "access_token": TH_TOKEN})
    if r.ok and OUT:
        write_out(r.json()["access_token"]); print("스레드 토큰 새로 고침 (60일 연장)")
    else:
        print("토큰 새로 고침 실패:", r.status_code, r.text[:200])


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "owner-connect": owner_connect()
    elif cmd == "weekly-copy": weekly_copy()
    elif cmd == "threads-connect": threads_connect(os.environ.get("CODE", ""))
    elif cmd == "threads-weekly": threads_weekly()
    else: sys.exit("사용법: python social.py [owner-connect|weekly-copy|threads-connect|threads-weekly]")

# ---- 파일 끝 ----
