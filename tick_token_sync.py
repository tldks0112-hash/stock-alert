# 서버 타이머(5분마다 엔진을 깨우는 Supabase) 토큰 맞추기 (2026-12-03)
# GitHub 비밀값 TICK_TOKEN(없으면 GH_PAT)이 실제로 쓸 수 있는 토큰이면 → Supabase 금고(gh_tick_token)에 똑같이 넣어요.
# 그래서 토큰을 바꿀 때는 GitHub 비밀값만 바꾸고 엔진을 한 번 돌리면 돼요.
# 두 토큰이 GitHub에서 받아들여지는지 결과(숫자)만 kv 'token_check' 에 남겨요. 토큰 값은 어디에도 출력하지 않아요.

import os
import sys
from datetime import datetime, timezone

import requests

GH = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "tajeom-sync"}


def gh_code(tok, path):
    try:
        return requests.get(f"https://api.github.com{path}", headers={**GH, "Authorization": f"Bearer {tok}"}, timeout=15).status_code
    except requests.RequestException:
        return 0


def main():
    tick = (os.environ.get("TICK_TOKEN") or "").strip()
    src = "TICK_TOKEN" if tick else "GH_PAT"
    pat = (os.environ.get("GH_PAT") or "").strip()
    tick = tick or pat
    url = (os.environ.get("SUPABASE_URL") or "").rstrip("/")
    key = os.environ.get("SUPABASE_SECRET_KEY") or ""
    repo = os.environ.get("GITHUB_REPOSITORY") or ""
    if not url or not key or not repo:
        print("토큰 맞추기: 건너뜀 (비밀값 없음)")
        return
    sb = {"apikey": key, "Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    out = {"at": datetime.now(timezone.utc).isoformat(), "tick_src": src}
    # 1) 서버 타이머용: 이 저장소의 작업(Actions)을 볼 수 있는지
    out["tick"] = gh_code(tick, f"/repos/{repo}/actions/workflows") if tick else None
    # 2) GH_PAT: 카톡 로그인 정보를 비밀값으로 저장할 수 있는지 (비밀값 권한)
    out["gh_pat"] = gh_code(pat, f"/repos/{repo}/actions/secrets/public-key") if pat else None
    res = "skip"
    if out["tick"] == 200:
        try:
            s = requests.post(f"{url}/rest/v1/rpc/engine_set_tick_token", json={"p_tok": tick}, headers=sb, timeout=15)
            res = s.json() if s.status_code == 200 else f"err{s.status_code}"
        except (requests.RequestException, ValueError) as e:
            res = f"fail:{type(e).__name__}"
    out["set"] = res
    try:
        requests.post(f"{url}/rest/v1/kv?on_conflict=key", timeout=15, json={"key": "token_check", "value": out, "updated_at": out["at"]},
                      headers={**sb, "Prefer": "resolution=merge-duplicates,return=minimal"})
    except requests.RequestException:
        pass
    print(f"토큰 맞추기: 서버 타이머({src}) {out['tick']} → {res} · GH_PAT {out['gh_pat']}")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:                         # 이 단계가 실패해도 엔진은 계속 돌게
        print(f"토큰 맞추기: 실패 ({type(e).__name__})")
    sys.exit(0)
