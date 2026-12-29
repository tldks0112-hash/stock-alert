# 공모주 수요예측 결과(기관 경쟁률·의무보유 확약) → 텔레그램 채널
# 출처: 38커뮤니케이션 수요예측결과 (https://www.38.co.kr/html/fund/index.htm?o=r1)
# 새로 발표된 결과만 올리고 demand_state.json 에 기록해요. 첫 실행은 기록만 해요.
# blog_post.py 가 lookup() 으로 같은 자료를 가져가 블로그 글 표에도 넣어요.

import json
import os
import re
import time

import ipo_channel as ipo

URL = "https://www.38.co.kr/html/fund/index.htm?o=r1"
STATE_FILE = os.environ.get("DEMAND_STATE_FILE", "demand_state.json")
DRY = os.environ.get("DRY_RUN", "") not in ("", "0", "false")


def num(s):
    s = re.sub(r"[^\d.]", "", (s or "").split(":")[0])
    try:
        return float(s)
    except ValueError:
        return None


def parse(page):
    p = ipo._Rows(); p.feed(page)
    cols, out = None, []
    for cells, link in p.rows:
        if any("기관경쟁률" in c for c in cells) and any("기업명" in c for c in cells):
            cols = {n: i for i, n in enumerate(cells)}; continue
        if not cols or len(cells) < len(cols):
            continue
        g = lambda k: next((cells[i] for n, i in cols.items() if k in n), "").strip()
        if not re.match(r"\d{4}\.\d{2}\.\d{2}", g("예측일")) or not g("기업명"):
            continue
        band = [num(x) for x in g("공모희망가").split("~")]
        out.append({"name": g("기업명"), "date": g("예측일").replace(".", "-"), "band": g("공모희망가"),
                    "lo": band[0] if band else None, "hi": band[-1] if band else None,
                    "price": num(g("공모가")), "amount": num(g("공모금액")),
                    "ratio": num(g("기관경쟁률")), "lockup": g("의무보유확약"),
                    "brokers": g("주간사"),
                    "link": (ipo.SRC_BASE + "/html/fund/" + link.lstrip("./")) if link else ""})
    return out


def fetch():
    if os.environ.get("DEMAND_FIXTURE"):
        return parse(open(os.environ["DEMAND_FIXTURE"], encoding="utf-8").read())
    s = ipo._session(); last = None
    for i in range(4):
        u = URL if i % 2 == 0 else URL.replace("https://", "http://")
        try:
            r = s.get(u, timeout=20, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/124.0"})
            r.raise_for_status()
            rows = parse(r.content.decode("cp949", errors="replace"))
            if rows:
                return rows
            last = "표를 못 찾았어요"
        except Exception as e:  # noqa: BLE001
            last = repr(e)
        time.sleep(3 * (i + 1))
    raise RuntimeError(f"수요예측결과 페이지 읽기 실패: {last}")


def position(r):
    """확정 공모가가 희망 범위의 어디에 정해졌는지"""
    p, lo, hi = r["price"], r["lo"], r["hi"]
    if not (p and lo and hi):
        return ""
    if lo == hi:
        return "고정가"
    if p > hi:
        return f"희망 상단 초과, +{(p / hi - 1):.0%}"
    if p == hi:
        return "희망 상단"
    if p == lo:
        return "희망 하단"
    if p < lo:
        return f"희망 하단 미만, -{(1 - p / lo):.0%}"
    return "희망 범위 안"


def lookup(names=None):
    """블로그용: 이름 → 수요예측 결과"""
    try:
        rows = fetch()
    except Exception as ex:  # noqa: BLE001
        print("수요예측 결과 읽기 실패:", ex); return {}
    return {r["name"]: r for r in rows if r["ratio"] is not None}


def post_text(r):
    lock = r["lockup"] if r["lockup"] not in ("", "-") else "공시 없음"
    pos = position(r)
    lines = [f"📋 <b>{ipo.esc(r['name'])} 수요예측 결과</b>", "",
             f"기관 경쟁률 <b>{r['ratio']:,.2f} : 1</b>",
             f"의무보유 확약 {ipo.esc(lock)}",
             f"확정 공모가 <b>{r['price']:,.0f}원</b>" + (f" ({pos})" if pos else ""),
             f"희망 범위 {ipo.esc(r['band'])}원 · 주간사 {ipo.esc(r['brokers'])}"]
    if r["price"] and r["amount"]:
        lines.append(f"공모 금액 약 {r['amount'] / 100:,.0f}억 원")
    lines += ["", "<i>경쟁률이 높고 확약 비율이 높을수록, 공모가가 희망 상단 이상으로 정해질수록 기관 수요가 강했다는 뜻이에요.</i>"]
    if r.get("link"):
        lines.append(f'<a href="{r["link"]}">자세히 보기</a>')
    return "\n".join(lines) + ipo.FOOT


def main():
    rows = fetch()
    try:
        state = json.load(open(STATE_FILE, encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        state = {"posted": []}
    first = not state["posted"]
    tg_ok = ipo.BOT and ipo.CHANNEL and not DRY
    new = [r for r in rows if r["ratio"] is not None and f"{r['name']}:{r['date']}" not in state["posted"]]
    for r in sorted(new, key=lambda x: x["date"]):
        key = f"{r['name']}:{r['date']}"
        if first:
            state["posted"].append(key); continue
        if not tg_ok:
            print("----- (보내지 않음) -----\n" + post_text(r) + "\n"); state["posted"].append(key); continue
        if ipo.send(post_text(r)):
            state["posted"].append(key); print("올림:", key)
        time.sleep(1)
    print(f"수요예측 결과 {len(rows)}개 확인, 새 결과 {0 if first else len(new)}개")
    state["posted"] = state["posted"][-300:]
    if not DRY or os.environ.get("SAVE_STATE"):
        json.dump(state, open(STATE_FILE, "w", encoding="utf-8"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()

# ---- 파일 끝 ----
