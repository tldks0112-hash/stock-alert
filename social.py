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
    b += ["", "■ 균등 배정 계산기", "내 청약 주수로 몇 주 받을지 미리 계산해 보세요: https://ipo-alarm-kr.blogspot.com/p/blog-page.html"]
    b += ["", "■ 청약 기록 관리", "청약할 때마다 증거금·환불금·손익을 자동으로 계산해 주는 엑셀 템플릿: https://kmong.com/gig/882628"]
    b += ["", "■ 매일 자동 알림 받기", f"청약 시작·마감일, 공모가 확정, 경쟁률, 상장 첫날 결과를 텔레그램으로 무료로 받아 보세요: {CHANNEL}",
          "", "※ 투자 권유가 아니며 일정과 가격은 바뀔 수 있어요.", "", "#공모주 #공모주청약 #공모주일정 #청약일정 #IPO #신규상장"]
    return t, "\n".join(b)


def threads_text(mon, sel, last):
    head = f"📅 {mon.month}/{mon.day} 주 공모주 청약 일정\n\n"
    tail = f"\n\n매일 자동 알림(무료): {CHANNEL}\n자세한 정리: blog.naver.com/tajeomnote\n#공모주 #청약일정"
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


def week_image(mon, sel, last, path="week.png"):
    """네이버 블로그에 넣을 주간 일정 표 이미지 (가로 1080)"""
    from PIL import Image, ImageDraw, ImageFont
    fp = next((f for f in ("/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc", "/usr/share/fonts/truetype/noto/NotoSansCJK-Bold.ttc") if os.path.exists(f)), None)
    def F(sz):
        if not fp: return ImageFont.load_default()
        for i in range(10):
            f = ImageFont.truetype(fp, sz, index=i)
            if "KR" in f.getname()[0]: return f
        return ImageFont.truetype(fp, sz)
    rows = [(it["name"], f"{ipo.md(it['start'])}~{ipo.md(it['end'])}", price(it).replace("희망 ", ""), (it["brokers"] or "미정").split(",")[0]) for it in sel]
    res = [(r["name"], lr.won(r["offer"]), lr.won(r["close1"]), lr.fp(lr.pct(r["close1"], r["offer"]))) for r in last]
    W, rh = 1080, 74
    H = 230 + max(1, len(rows)) * rh + (130 + len(res) * rh if res else 0) + 120
    im = Image.new("RGB", (W, H), (246, 248, 251)); d = ImageDraw.Draw(im)
    d.rectangle([0, 0, W, 150], fill=(24, 46, 79))
    d.text((50, 38), f"{mon.month}/{mon.day} 주 공모주 청약 일정", font=F(50), fill="white")
    y = 180
    def table(head, data, widths, y, colors=None):
        x = 40
        for h, w in zip(head, widths):
            d.text((x + 10, y), h, font=F(26), fill=(105, 115, 130)); x += w
        y += 46
        for k, row in enumerate(data):
            d.rounded_rectangle([40, y, W - 40, y + rh - 10], 12, fill="white")
            x = 40
            for j, (c, w) in enumerate(zip(row, widths)):
                col = (30, 40, 55)
                if colors and j == len(row) - 1: col = (192, 0, 0) if c.startswith("-") else (0, 132, 61)
                d.text((x + 16, y + 14), c, font=F(30 if j == 0 else 27), fill=col); x += w
            y += rh
        return y
    if rows:
        y = table(["종목", "청약일", "공모가", "주간사"], rows, [320, 265, 240, 175], y)
    else:
        d.text((60, y + 20), "이번 주는 청약 일정이 없어요.", font=F(32), fill=(105, 115, 130)); y += rh + 40
    if res:
        y += 30; d.text((50, y), "지난주 상장 첫날 결과", font=F(36), fill=(24, 46, 79)); y += 64
        y = table(["종목", "공모가", "첫날 종가", "수익률"], res, [330, 250, 250, 170], y, colors=True)
    d.text((50, H - 80), f"매일 자동 알림: {CHANNEL}   ※ 투자 권유 아님", font=F(26), fill=(105, 115, 130))
    im.save(path); return path


def photo(path, caption=""):
    if DRY or not OWNER:
        print("(사진 안 보냄)", path); return
    import time
    for i in range(3):
        try:
            with open(path, "rb") as f:
                r = requests.post(f"{TG}/sendPhoto", timeout=60, data={"chat_id": OWNER, "caption": caption[:1000]},
                                  files={"photo": ("week.png", f, "image/png")})
            if r.ok:
                print("사진 보냄"); return
            print("사진 보내기 실패:", r.status_code, r.text[:200])
        except requests.RequestException as ex:
            print("사진 보내기 재시도:", ex)
        time.sleep(5 * (i + 1))


def weekly_copy():
    mon, sel, last = week_data(datetime.now(ipo.KST).date())
    nt, nb = naver_text(mon, sel, last)
    dm("📋 이번 주 네이버 블로그용 글이 왔어요. 사진은 저장해서 글 맨 위에 넣고, 아래 글은 길게 눌러 복사해서 쓰세요.")
    try:
        photo(week_image(mon, sel, last), "글 맨 위에 넣을 일정 표 이미지")
    except Exception as ex:  # noqa: BLE001
        print("이미지 만들기 실패:", ex)
    dm(f"제목: {nt}\n\n{nb}")
    print("복사용 글 보냄")


def naver_post_text(title, html_body):
    """Blogger 글(HTML)을 네이버에 붙여 넣기 좋은 글로 바꿔요"""
    import re, html as h
    t = re.sub(r"</(p|h3|li|tr)>", "\n", html_body)
    t = re.sub(r"<h3>", "\n■ ", t); t = re.sub(r"<li>", "▪ ", t)
    t = re.sub(r"</t[hd]>", " | ", t); t = re.sub(r"<[^>]+>", "", t)
    t = h.unescape(t)
    t = "\n".join(x.strip().rstrip("|").strip() for x in t.splitlines())
    t = re.sub(r"\n{3,}", "\n\n", t).strip()
    return f"제목: {title}\n\n{t}\n\n#공모주 #공모주청약 #청약일정 #신규상장"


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


NAVER = "blog.naver.com/tajeomnote"


def channel_info():
    ch = os.environ.get("TELEGRAM_CHANNEL", "").strip()
    desc = ("공모주 청약 시작·마감, 공모가 확정, 경쟁률, 상장 첫날 결과를 매일 자동으로 알려드려요. 광고 없음.\n"
            f"📝 종목별 자세한 정리: {NAVER}")
    r = requests.post(f"{TG}/setChatDescription", timeout=20, data={"chat_id": ch, "description": desc})
    print("채널 소개:", "바꿈" if r.ok else f"실패 {r.status_code} {r.text[:200]}")
    text = ("📝 <b>네이버 블로그를 열었어요</b>\n\n"
            "종목별 청약 정리, 주간 일정 표, 상장 첫날 수익률을 블로그에서 더 자세히 볼 수 있어요.\n\n"
            f"👉 https://{NAVER}\n\n"
            "청약 알림은 지금처럼 이 채널에서 매일 자동으로 받으시면 돼요.")
    r = requests.post(f"{TG}/sendMessage", timeout=20, data={"chat_id": ch, "text": text, "parse_mode": "HTML", "disable_web_page_preview": "false"})
    if not r.ok:
        sys.exit(f"안내 글 실패 {r.status_code} {r.text[:200]}")
    mid = r.json()["result"]["message_id"]
    r = requests.post(f"{TG}/pinChatMessage", timeout=20, data={"chat_id": ch, "message_id": mid, "disable_notification": "true"})
    print("안내 글 올림, 고정:", "됨" if r.ok else f"실패 {r.status_code} {r.text[:200]}")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "owner-connect": owner_connect()
    elif cmd == "weekly-copy": weekly_copy()
    elif cmd == "threads-connect": threads_connect(os.environ.get("CODE", ""))
    elif cmd == "threads-weekly": threads_weekly()
    elif cmd == "channel-info": channel_info()
    else: sys.exit("사용법: python social.py [owner-connect|weekly-copy|threads-connect|threads-weekly]")

# ---- 파일 끝 ----
