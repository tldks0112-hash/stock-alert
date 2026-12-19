# 매매 기준 3가지(기본 · 신중하게 · 기회 많이)를 지표 연구 결과(research_grid)에서 자동으로 골라요.
# research.py가 주 1회 연구를 마친 뒤 불러요. 같은 기준이 여전히 조건을 만족하면 그대로 두고(자주 안 바뀌게),
# 더는 만족하지 않을 때만 새로 골라요. 종목 이름은 다루지 않아요.

from datetime import datetime, timezone

GUARDS = ["시장", "추세", "눌림", "변동성", "실적"]
MK_KO = {"kr": "국장", "us": "미장", "crypto": "코인"}
MK_ORDER = ["kr", "us", "crypto"]
MIN_N = 30          # '기본'·'신중하게' 후보가 되려면 알림이 이 수 이상
SAFE_N = 40         # '신중하게'는 이 수 이상인 것 중에서 먼저 찾음 (너무 적으면 우연일 수 있어서)
WIDE_N = 200        # '기회 많이'는 알림이 이 수 이상인 것 중에서
NB_OK = 0.6         # 비슷한 조합 중 이익이었던 비율이 이 이상이어야 '기본' 후보
IDS = [("추천", "기본"), ("안정", "신중하게"), ("기회", "기회 많이")]


def _gs(need):
    return frozenset(x for x in (need or "").split(",") if x)


def _key(r):
    return (int(r["min_score"]), r["need"] or "", bool(r["card"]))


def _nguards(r):
    return len(_gs(r["need"])) + (1 if r["card"] else 0)


def _neighbor_ratio(r, by_key):
    """신호 점수 ±1, 조건 하나 더하거나 빼기, 성적표 켜고 끄기 — 이런 '비슷한 조합' 중 이익이었던 비율"""
    s, need, card = _key(r)
    g = _gs(need)
    nbs = [by_key.get((s - 1, need, card)), by_key.get((s + 1, need, card)), by_key.get((s, need, not card))]
    for k, x in by_key.items():
        if k[0] == s and k[2] == card and len(_gs(k[1]) ^ g) == 1:
            nbs.append(x)
    nbs = [x for x in nbs if x]
    return (sum(1 for x in nbs if x["total"] > 0) / len(nbs)) if nbs else 0.0


def _rule(r):
    g = _gs(r["need"])
    return {"card": bool(r["card"]), "need": [x for x in GUARDS if x in g], "score": int(r["min_score"])}


def _result(r):
    return {k: (round(float(r[k]), 2) if k not in ("n", "wins") else int(r[k])) for k in ("n", "dd", "h1", "h2", "wins", "total")}


def _rule_key(rule):
    if not isinstance(rule, dict):
        return None
    try:
        need = ",".join(x for x in GUARDS if x in set(rule.get("need") or []))
        return (int(rule.get("score")), need, bool(rule.get("card")))
    except (TypeError, ValueError):
        return None


def _tiers(pid, rows, by_key):
    """기준마다 (후보 목록, 고르는 순서, 단계 이름) 단계들. 앞 단계에 후보가 있으면 그 단계에서 골라요.
    ok: 앞·뒤 절반 모두 이익 + 비슷한 조합도 이익 / strict·best: 이익은 났지만 ok 조건은 못 채움 /
    pos: 합계는 이익이지만 앞·뒤 절반 중 한쪽이 손실 / none: 이익 난 조합이 없음"""
    ok = [r for r in rows if r["h1"] > 0 and r["h2"] > 0 and r["n"] >= MIN_N and _neighbor_ratio(r, by_key) >= NB_OK]
    loose = [r for r in rows if r["total"] > 0 and r["h1"] >= 0 and r["h2"] >= 0]
    strictest = lambda r: (_nguards(r), r["min_score"], r["total"])
    if pid == "추천":
        return [(ok, lambda r: (r["total"],), "ok"),
                (loose, lambda r: (_nguards(r), r["total"]), "strict"),
                (rows, strictest, "none")]
    if pid == "안정":
        return [([r for r in ok if r["n"] >= SAFE_N], lambda r: (r["avg"],), "ok"),
                (ok, lambda r: (r["avg"],), "ok"),
                (loose, lambda r: (_nguards(r), r["min_score"], r["avg"]), "strict"),
                (rows, strictest, "none")]
    return [([r for r in rows if r["total"] > 0 and r["n"] >= WIDE_N], lambda r: (r["total"],), "ok"),
            (loose, lambda r: (r["total"], -_nguards(r)), "best"),
            ([r for r in rows if r["total"] > 0], lambda r: (r["total"],), "pos"),
            (rows, lambda r: (r["total"],), "none")]


def pick_market(pid, rows, prev_rule):
    """한 시장에서 기준 하나 고르기 → (줄, 단계, 유지 여부). 고를 게 없으면 (None, None, False)
    이익 난 단계에서는 예전 기준이 그 단계 후보에 있으면 그대로 둬요 (자주 안 바뀌게).
    이익 난 조합이 하나도 없으면(none) 예전 기준이 아니라 가장 조심스러운 조합으로 바꿔요."""
    rows = [r for r in rows if r.get("n") is not None]
    by_key = {_key(r): r for r in rows}
    pk = _rule_key(prev_rule)
    for cands, order, tier in _tiers(pid, rows, by_key):
        if not cands:
            continue
        best = max(cands, key=lambda r: (*order(r), r["min_score"], r["need"], r["card"]))
        if tier != "none" and pk and any(_key(r) == pk for r in cands):
            return by_key[pk], tier, True
        return best, tier, bool(pk) and _key(best) == pk
    return None, None, False


def _names(mks):
    return "·".join(MK_KO[m] for m in MK_ORDER if m in mks)


def _desc(pid, picks, base):
    """picks: {시장: (줄, 단계)} — 실제 숫자에 맞는 말만 넣어요"""
    mks = [m for m in MK_ORDER if m in picks]
    by = lambda *ts: [m for m in mks if picks[m][1] in ts]
    ok = by("ok")
    out = []
    if pid == "추천":
        if ok:
            out.append("시장마다 백테스트 기간의 앞 절반·뒤 절반 모두 이익이었고, 비슷한 조합도 대체로 이익이었던 설정이에요."
                       if len(ok) == len(mks) else f"{_names(ok)}은 백테스트 기간의 앞 절반·뒤 절반 모두 이익이었고, 비슷한 조합도 대체로 이익이었던 설정이에요.")
        if by("strict"):
            out.append(f"{_names(by('strict'))}은 그런 조합이 없어서, 이익이 난 조합 중 가장 엄격한 설정으로 골랐어요.")
        if by("none"):
            out.append(f"{_names(by('none'))}은 이번 백테스트 기간에 앞·뒤 절반 모두 이익이었던 조합이 없어서, 알림이 가장 적은 가장 엄격한 설정으로 골랐어요.")
        return " ".join(out)
    if pid == "안정":
        if ok:
            out.append("한 번 살 때 평균 수익이 가장 높았던 설정이에요." if len(ok) == len(mks)
                       else f"{_names(ok)}은 한 번 살 때 평균 수익이 가장 높았던 설정이에요.")
            if all(m in base and picks[m][0]["n"] < base[m]["n"] for m in ok):
                out.append("알림은 '기본'보다 적어요.")
            if all(m in base and picks[m][0]["dd"] < base[m]["dd"] for m in ok):
                out.append("가장 크게 잃은 구간도 더 작았어요.")
        if by("strict"):
            out.append(f"{_names(by('strict'))}은 확실히 통한 조합이 없어서, 이익이 난 조합 중 가장 엄격하게 골랐어요.")
        if by("none"):
            out.append(f"{_names(by('none'))}은 이번 백테스트 기간에 이익이 확실한 조합이 없어서, 알림이 가장 적은 가장 엄격한 설정으로 골랐어요.")
        return " ".join(out)
    if ok:
        if all(m in base and picks[m][0]["dd"] > base[m]["dd"] for m in ok):
            out.append("알림이 많고 합계 이익도 컸지만, 크게 잃는 구간도 컸어요." if len(ok) == len(mks)
                       else f"{_names(ok)}은 알림이 많고 합계 이익도 컸지만, 크게 잃는 구간도 컸어요.")
        else:
            out.append("알림이 많고 합계 이익도 컸던 설정이에요." if len(ok) == len(mks)
                       else f"{_names(ok)}은 알림이 많고 합계 이익도 컸던 설정이에요.")
    h2neg = [m for m in by("ok", "pos") if picks[m][0]["h2"] < 0]
    h1neg = [m for m in by("ok", "pos") if picks[m][0]["h1"] < 0 and m not in h2neg]
    if by("best"):
        out.append(f"{_names(by('best'))}은 알림이 많은 조합 중 이익 난 게 없어서, 이익이 가장 컸던 조합을 골랐어요.")
    if by("pos"):
        out.append(f"{_names(by('pos'))}은 앞·뒤 절반 모두 이익인 조합이 없어서, 합계 이익이 가장 컸던 조합을 골랐어요.")
    if h2neg:
        out.append(f"{_names(h2neg)}은 뒤 절반이 손실이었어요.")
    if h1neg:
        out.append(f"{_names(h1neg)}은 앞 절반이 손실이었어요.")
    if by("none"):
        out.append(f"{_names(by('none'))}은 이번 백테스트 기간에 이익 난 조합이 없어서, 손실이 가장 작았던 조합을 골랐어요.")
    return " ".join(out)


def build(grids, prev, run, now=None):
    """grids: {시장: [research_grid 줄 (half=True, pause=False)]}, prev: 지금 kv 'presets' → (새 presets, 바뀐 것 목록)"""
    now = now or datetime.now(timezone.utc)
    prev_list = {p.get("id"): p for p in ((prev or {}).get("list") or []) if isinstance(p, dict)}
    out, changed, base_rows = [], [], {}
    # 어떤 조합도 앞·뒤 절반 모두 이익이 아니면 그 시장 매수 알림은 쉬어요 (매주 다시 확인해서 검증되면 다시 켜요)
    off = {m for m in MK_ORDER if grids.get(m) and not any(r.get("h1", 0) > 0 and r.get("h2", 0) > 0 for r in grids[m])}
    for pid, label in IDS:
        old = prev_list.get(pid) or {}
        old_rules = old.get("rules") if isinstance(old.get("rules"), dict) else {}
        picks, rules, result = {}, {}, {}
        for m in MK_ORDER:
            rows = grids.get(m)
            if not rows:
                if m in old_rules:                 # 이번에 연구가 안 된 시장은 예전 기준 그대로
                    rules[m] = old_rules[m]
                    if isinstance(old.get("result"), dict) and m in old["result"]:
                        result[m] = old["result"][m]
                continue
            row, tier, kept = pick_market(pid, rows, old_rules.get(m))
            if row is None:
                if m in old_rules:
                    rules[m] = old_rules[m]
                continue
            rules[m] = _rule(row)
            result[m] = _result(row)
            if m in off:
                rules[m]["off"] = True
                if (old_rules.get(m) or {}).get("off") is not True:
                    changed.append(f"{label} {MK_KO[m]} 쉼")
                continue
            picks[m] = (row, tier)
            if not kept or (old_rules.get(m) or {}).get("off"):
                changed.append(f"{label} {MK_KO[m]}")
        if pid == "추천":
            base_rows = {m: picks[m][0] for m in picks}
        desc = _desc(pid, picks, base_rows)
        offs = [m for m in MK_ORDER if m in off and m in rules]
        if offs:
            desc = (desc + " " if desc else "") + (f"{_names(offs)}은 지난 백테스트에서 앞·뒤 절반 모두 이익인 조합이 하나도 없어서 "
                                                   "매수 알림을 쉬어요. 매주 다시 확인해서 검증된 조합이 생기면 다시 켜요.")
        out.append({"id": pid, "label": label, "desc": desc, "rules": rules, "result": result})
    return {"run": run, "half": True, "list": out, "made": now.isoformat(),
            "prev_run": (prev or {}).get("run"), "changed": changed}, changed
