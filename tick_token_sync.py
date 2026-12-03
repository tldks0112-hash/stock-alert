# 서버 타이머(5분마다 엔진을 깨우는 Supabase) 토큰 맞추기 (2026-12-03)
# GitHub 비밀값 GH_PAT 이 실제로 쓸 수 있는 토큰이면 → Supabase 금고(gh_tick_token)에 똑같이 넣어요.
# 그래서 토큰을 바꿀 때는 GitHub 비밀값 GH_PAT 한 곳만 바꾸면 돼요.
# 토큰 값은 어디에도 출력하지 않아요 (결과 낱말만).

import os
import sys

import requests


def main():
    tok = (os.environ.get("GH_PAT") or "").strip()
    url = (os.environ.get("SUPABASE_URL") or "").rstrip("/")
    key = os.environ.get("SUPABASE_SECRET_KEY") or ""
    repo = os.environ.get("GITHUB_REPOSITORY") or ""
    if not tok or not url or not key or not repo:
        print("토큰 맞추기: 건너뜀 (비밀값 없음)")
        return
    try:                                           # 1) 이 토큰으로 이 저장소의 작업 목록을 볼 수 있는지 (= 엔진을 깨울 수 있는지)
        r = requests.get(f"https://api.github.com/repos/{repo}/actions/workflows",
                         headers={"Authorization": f"Bearer {tok}", "Accept": "application/vnd.github+json",
                                  "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "tajeom-sync"}, timeout=15)
    except requests.RequestException as e:
        print(f"토큰 맞추기: GitHub 확인 실패 ({type(e).__name__})")
        return
    if r.status_code != 200:
        print(f"토큰 맞추기: GH_PAT 를 GitHub가 거절했어요 ({r.status_code}) — 토큰을 새로 만들어 GH_PAT 에 넣어 주세요")
        return
    try:                                           # 2) Supabase 금고에 같은 값 넣기 (같으면 그대로)
        s = requests.post(f"{url}/rest/v1/rpc/engine_set_tick_token", json={"p_tok": tok}, timeout=15,
                          headers={"apikey": key, "Authorization": f"Bearer {key}", "Content-Type": "application/json"})
        res = s.json() if s.status_code == 200 else f"오류 {s.status_code}"
    except (requests.RequestException, ValueError) as e:
        res = f"실패 ({type(e).__name__})"
    print({"same": "토큰 맞추기: 이미 같아요",
           "updated": "토큰 맞추기: 서버 타이머 토큰을 새 값으로 바꿨어요",
           "created": "토큰 맞추기: 서버 타이머 토큰을 넣었어요",
           "bad": "토큰 맞추기: 토큰 모양이 이상해요 (github_pat_ 또는 ghp_ 로 시작해야 해요)"}.get(res, f"토큰 맞추기: {res}"))


if __name__ == "__main__":
    try:
        main()
    except Exception as e:                         # 이 단계가 실패해도 엔진은 계속 돌게
        print(f"토큰 맞추기: 실패 ({type(e).__name__})")
    sys.exit(0)
