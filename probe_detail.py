import sys, re
sys.path.insert(0, ".")
import ipo_channel as ipo
items = ipo.fetch()
s = ipo._session()
for it in items[:3]:
    print("=====", it["name"], it["link"])
    if not it["link"]:
        continue
    r = s.get(it["link"].replace("https://", "http://"), timeout=20, headers={"User-Agent": "Mozilla/5.0"})
    page = r.content.decode("cp949", errors="replace")
    p = ipo._Rows(); p.feed(page)
    for cells, l in p.rows:
        t = " | ".join(c for c in cells if c)
        if re.search(r"(수요예측|경쟁률|확약|상장일|환불일|납입일|확정공모가|공모금액|유통|청약일|배정)", t) and len(t) < 300:
            print(t)
