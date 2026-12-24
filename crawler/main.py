"""매일 한 번 실행: 기관 사이트에서 공고를 모아 site/data.json을 갱신한다.

    python crawler/main.py            # 갱신 후 저장
    python crawler/main.py --dry-run  # 저장하지 않고 결과만 출력
    python crawler/main.py --only spta  # 일부 기관만 (spta,ksti,kpca,isrc)
"""
from __future__ import annotations

import difflib
import os
import json
import sys
import traceback
from datetime import datetime, timedelta
from pathlib import Path

from common import Blocked, norm_title, now_kst, today_kst
import sources

DATA = Path(__file__).resolve().parent.parent / "site" / "data.json"
KEEP_DAYS = 120  # 끝난 지 이만큼 지난 공고는 목록에서 정리

# 사람이 직접 다듬은 값은 수집 결과로 덮어쓰지 않는다 (비어 있을 때만 채움)
KEEP_IF_SET = {"eligibility", "eligibilityNote", "short", "posted", "location", "cost", "category", "regionPass"}

SOURCE_NAMES = {
    "spta": "SPTA",
    "ksti": "한국반도체교육원",
    "kpca": "KPCA 교육·세미나",
    "isrc": "서울대 ISRC",
}
ORG_OF = {"spta": "SPTA", "ksti": "한국반도체교육원", "kpca": "KPCA", "isrc": "서울대 ISRC"}


def find_existing(new: dict, programs: list[dict]) -> dict | None:
    for p in programs:
        if p.get("id") == new["id"]:
            return p
    nt = norm_title(new["title"])
    for p in programs:
        if p.get("org") != new["org"]:
            continue
        pt = norm_title(p.get("title", ""))
        same_dates = p.get("start") == new.get("start") and p.get("end") == new.get("end") and new.get("start")
        similar = nt == pt or (nt and pt and (nt in pt or pt in nt)) or difflib.SequenceMatcher(None, nt, pt).ratio() >= 0.6
        if same_dates and similar:
            return p
        if same_dates and p.get("org") in ("SPTA",):
            return p
    return None


def merge(programs: list[dict], found: list[dict], stamp: str, today: str) -> tuple[int, int]:
    added = updated = 0
    for new in found:
        old = find_existing(new, programs)
        if new.get("seats") is not None:
            new["seats"]["checkedAt"] = stamp
        if old is None:
            new.setdefault("note", "")
            new.setdefault("seats", None)
            new["posted"] = today
            programs.append(new)
            added += 1
            continue
        before = json.dumps(old, sort_keys=True, ensure_ascii=False)
        for k, v in new.items():
            if k == "id":
                continue
            if k in KEEP_IF_SET and old.get(k) not in (None, ""):
                continue
            if v is None and old.get(k) is not None and k in ("cost", "applyEndTime", "applyStart", "deadline"):
                continue
            old[k] = v
        if json.dumps(old, sort_keys=True, ensure_ascii=False) != before:
            updated += 1
    return added, updated


def close_and_prune(programs: list[dict], today: str) -> list[dict]:
    limit = (today_kst() - timedelta(days=KEEP_DAYS)).isoformat()
    kept = []
    for p in programs:
        if p.get("status") == "open":
            if p.get("deadline") and p["deadline"] < today:
                p["status"] = "closed"
                p["note"] = f"모집 마감일({p['deadline'][5:].replace('-', '/')}) 경과로 종료 처리"
            elif not p.get("deadline") and p.get("start") and p["start"] < today:
                p["status"] = "closed"
                p["note"] = f"교육 시작일({p['start'][5:].replace('-', '/')}) 경과로 종료 처리"
        last = p.get("end") or p.get("start") or p.get("deadline") or today
        if last >= limit:
            kept.append(p)
    return kept


def set_source(data: dict, name: str, state: str, note: str) -> None:
    for s in data.get("sources", []):
        if s.get("name") == name:
            s["state"], s["note"] = state, note
            return


def fingerprint(data: dict) -> str:
    """확인 시각만 바뀐 경우는 '변경 없음'으로 보기 위한 비교용 값."""
    progs = []
    for p in data.get("programs", []):
        q = dict(p)
        if isinstance(q.get("seats"), dict):
            q["seats"] = {k: v for k, v in q["seats"].items() if k != "checkedAt"}
        progs.append(q)
    srcs = [(s.get("name"), s.get("state")) for s in data.get("sources", [])]
    return json.dumps([progs, srcs], sort_keys=True, ensure_ascii=False)


def run(dry: bool = False, only: list[str] | None = None) -> int:
    data = json.loads(DATA.read_text(encoding="utf-8"))
    before = fingerprint(data)
    last_saved = data.get("meta", {}).get("updated", "")
    programs: list[dict] = data["programs"]
    now = now_kst()
    stamp = now.isoformat()
    today = now.date().isoformat()
    hhmm = now.strftime("%m/%d %H:%M")
    known = {p["id"] for p in programs}
    ok_count = 0

    jobs = {
        "spta": sources.collect_spta,
        "ksti": lambda: sources.collect_ksti(known),
        "kpca": sources.collect_kpca,
        "isrc": sources.collect_isrc,
    }
    if only:
        jobs = {k: v for k, v in jobs.items() if k in only}
    for key, job in jobs.items():
        name = SOURCE_NAMES[key]
        try:
            result = job()
            seats_ok = False
            if key == "spta":
                result, seats_ok = result
                if not result and sources.SPTA_NOTICE:
                    # 예약 공백기: 기존 일정은 그대로 두고 안내만 남긴다
                    set_source(data, name, "ok", f"자동 수집 ({hhmm}) · {sources.SPTA_NOTICE}")
                    ok_count += 1
                    print(f"[{key}] {sources.SPTA_NOTICE}")
                    continue
                if not result:
                    raise RuntimeError("예약 목록을 읽지 못함 (페이지 구조 변경 가능성)")
            added, updated = merge(programs, result, stamp, today)
            if key == "spta":
                # 예약 페이지는 열려 있는 일정만 보여 주므로, 목록에서 빠진 일정은 종료로 본다
                live = {p["start"] for p in result}
                open_before = [p for p in programs if p.get("org") == "SPTA" and p.get("status") == "open"]
                if len(live) < len(open_before) / 2:
                    raise RuntimeError(f"예약 목록이 평소보다 짧음({len(live)}건) · 종료 처리하지 않음")
                for p in programs:
                    if p.get("org") == "SPTA" and p.get("status") == "open" and p.get("start") not in live:
                        p["status"] = "closed"
                        p["note"] = "예약 페이지 목록에서 사라져 종료 처리"
                if seats_ok:
                    data["meta"]["seatsCheckedAt"] = stamp
            note = f"자동 수집 ({hhmm}) · {len(result)}건 확인 · 새 공고 {added}건 · 변경 {updated}건"
            if key == "spta" and not seats_ok:
                note += " · 잔여 인원은 읽지 못해 이전 값 유지"
            set_source(data, name, "ok", note)
            ok_count += 1
            print(f"[{key}] {note}")
        except Blocked as e:
            set_source(data, name, "blocked", f"robots.txt가 자동 수집을 허용하지 않음 ({hhmm})")
            print(f"[{key}] robots.txt 차단: {e}")
        except Exception as e:  # 한 기관이 실패해도 나머지는 계속
            set_source(data, name, "check", f"자동 수집 실패 ({hhmm}): {type(e).__name__}")
            print(f"[{key}] 실패: {e}")
            print(f"::warning title={name} 수집 실패::{type(e).__name__}: {e}")
            traceback.print_exc()

    data["programs"] = close_and_prune(programs, today)
    data["meta"]["updated"] = stamp
    data["meta"]["schedule"] = "SPTA 잔여 인원은 9~23시 15분마다, 전체 공고는 매일 오전 9시·오후 6시에 확인"

    # 내용이 바뀌었을 때만 저장소에 기록(커밋)하고, 확인 시각은 매번 사이트에 반영한다.
    stale = (now - datetime.fromisoformat(last_saved)).total_seconds() > 6 * 3600 if last_saved else True
    changed = fingerprint(data) != before or stale
    print("내용 변경 있음" if fingerprint(data) != before else "내용 변경 없음 (확인 시각만 갱신)")
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a", encoding="utf-8") as f:
            f.write(f"changed={'true' if changed else 'false'}\n")

    if dry:
        print(json.dumps(data["programs"][-5:], ensure_ascii=False, indent=1))
    else:
        DATA.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        print(f"저장: {DATA} (공고 {len(data['programs'])}건)")
    # 일부 기관만 실패하면 경고만 남기고 정상 종료(실패 메일이 가지 않게). 전체 실행에서 모두 실패했을 때만 실패로 처리.
    return 0 if ok_count or only else 1


if __name__ == "__main__":
    only = None
    if "--only" in sys.argv:
        only = sys.argv[sys.argv.index("--only") + 1].split(",")
    sys.exit(run(dry="--dry-run" in sys.argv, only=only))
