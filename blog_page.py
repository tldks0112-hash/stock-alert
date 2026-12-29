# 블로그 고정 페이지(계산기 등) 올리기·고치기 — Blogger API pages
# 사용: python blog_page.py calculator.html "공모주 균등 배정 계산기"
import json
import os
import sys

import blog_post as bp

STATE = "blog_pages.json"
path, title = sys.argv[1], sys.argv[2]
body = open(path, encoding="utf-8").read()
tok = bp.access_token()
try:
    st = json.load(open(STATE, encoding="utf-8"))
except (FileNotFoundError, json.JSONDecodeError):
    st = {}
rec = st.get(path)
if rec:
    res = bp.api("PATCH", f"/blogs/{bp.BLOG_ID}/pages/{rec['id']}", tok, json={"title": title, "content": body})
else:
    res = bp.api("POST", f"/blogs/{bp.BLOG_ID}/pages/", tok, json={"title": title, "content": body})
st[path] = {"id": res["id"], "url": res.get("url"), "title": title}
json.dump(st, open(STATE, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print("페이지:", res.get("url"))
