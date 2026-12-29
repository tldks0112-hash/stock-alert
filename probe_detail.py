import sys
sys.path.insert(0, ".")
import ipo_channel as ipo
s = ipo._session()
for o in ("r1", "r"):
    u = f"http://www.38.co.kr/html/fund/index.htm?o={o}"
    r = s.get(u, timeout=20, headers={"User-Agent": "Mozilla/5.0"})
    page = r.content.decode("cp949", errors="replace")
    p = ipo._Rows(); p.feed(page)
    print("=====", o, len(page))
    n = 0
    for cells, l in p.rows:
        if len(cells) >= 6 and len(" ".join(cells)) < 300:
            print(" | ".join(cells), "|", l); n += 1
            if n > 14: break
