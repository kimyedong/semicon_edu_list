"""기관별 수집기. 각 함수는 공고(dict) 목록을 돌려준다. 형식은 site/data.json의 programs 항목과 같다."""
from __future__ import annotations

import json
import re
from datetime import datetime

from bs4 import BeautifulSoup

from common import (
    category_of, eligibility_from, get, graduates_only, infer_year, last_time, parse_range,
    post, region_pass, today_kst, won, workers_only,
)


# =================================================================== SPTA
SPTA_URL = "https://www.sptakorea.com/spta-book"
_SPTA_TITLE = re.compile(r"^(.+?)\s*\((\d{1,2})\.(\d{1,2})(?:\s*~\s*(\d{1,2})\.(\d{1,2}))?\)\s*$")
_SPTA_SEATS = re.compile(r"예약\s*가능\s*인원\s*(\d+)\s*명")
SPTA_CAPACITY = 21  # 사이트 안내: 일정별 최대 21명


def _spta_cost(text: str) -> str | None:
    parts = []
    for label, n in re.findall(r"([가-힣,·\s]+?)\s*(\d+)\s*만", text or ""):
        label = label.strip().strip("/").strip().replace(",", "·")
        parts.append(f"{label} {n}만원")
    return " · ".join(parts) or None


def _spta_urls(html: str) -> dict[str, str]:
    urls = {}
    for m in re.finditer(r'<script type="application/ld\+json">(.*?)</script>', html, re.S):
        try:
            data = json.loads(m.group(1))
        except ValueError:
            continue
        for el in data.get("itemListElement", []) if isinstance(data, dict) else []:
            item = el.get("item", {})
            if item.get("name") and item.get("url"):
                urls[re.sub(r"\s+", "", item["name"])] = item["url"]
    return urls


def _spta_render() -> tuple[str, str]:
    """자바스크립트로 그려지는 잔여 인원까지 보이도록 실제 브라우저(Playwright)로 연다.
    월별 탭(12월, 1월, 2월 …)이 있으면 탭마다 눌러 모든 달의 일정을 모은다."""
    from playwright.sync_api import sync_playwright

    from common import USER_AGENT, allowed, Blocked
    if not allowed(SPTA_URL):
        raise Blocked(SPTA_URL)
    seat_js = "() => /예약 가능 인원|예약 마감/.test(document.body.innerText)"
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(user_agent=USER_AGENT, locale="ko-KR")
        page.goto(SPTA_URL, wait_until="domcontentloaded", timeout=60000)
        try:
            page.wait_for_function(seat_js, timeout=45000)
        except Exception:
            pass
        page.wait_for_timeout(2000)
        texts = [page.evaluate("() => document.body.innerText")]
        tabs = page.get_by_text(re.compile(r"^\s*\d{1,2}\s*월\s*$"))
        for i in range(min(tabs.count(), 6)):
            try:
                tabs.nth(i).click(timeout=5000)
                try:
                    page.wait_for_function(seat_js, timeout=15000)
                except Exception:
                    pass
                page.wait_for_timeout(2000)
                texts.append(page.evaluate("() => document.body.innerText"))
            except Exception:
                continue
        html = page.content()
        browser.close()
    return "\n".join(texts), html


SPTA_NOTICE = ""  # '예약 가능한 서비스가 없습니다' 같은 사이트 안내 (예약 공백기)


def collect_spta() -> tuple[list[dict], bool]:
    """(공고 목록, 잔여 인원을 읽었는지)."""
    global SPTA_NOTICE
    SPTA_NOTICE = ""
    today = today_kst()
    seats_ok = True
    try:
        text, html = _spta_render()
    except ImportError:
        seats_ok = False
        html = get(SPTA_URL).text
        text = ""
    urls = _spta_urls(html)

    lines = [l.strip() for l in text.splitlines() if l.strip()]
    if not any(_SPTA_TITLE.match(l) for l in lines):
        # 화면에서 일정을 못 읽으면 페이지 원본의 강좌 목록(ld+json)만 쓴다 (잔여 인원은 이전 값 유지)
        seats_ok = False
        lines = list(dict.fromkeys(re.sub(r"\s+", " ", k) for k in re.findall(r'"name":"([^"]+\(\d{1,2}\.\d{1,2}[^"]*\))"', html)))
        lines += [l.strip() for l in text.splitlines() if l.strip()]

    flat = re.sub(r"\s+", " ", text)
    if not any(_SPTA_TITLE.match(l) for l in lines) and "예약 가능한 서비스가 없습니다" in flat:
        m = re.search(r"예약\s*개시\s*일시\s*:?\s*([^■]+?)(?:현재|$)", flat)
        SPTA_NOTICE = "현재 예약 가능한 일정 없음" + (f" · 다음 예약 개시 {m.group(1).strip()}" if m else "")
        return [], False
    if not any(_SPTA_TITLE.match(l) for l in lines):
        print("[spta 진단] 화면 글자 앞부분:", re.sub(r"\s+", " ", text)[:1500])
        print("[spta 진단] html 길이", len(html), "ld+json", html.count("application/ld+json"), "service-page", html.count("service-page"))

    out, seen = [], set()
    for i, line in enumerate(lines):
        m = _SPTA_TITLE.match(line)
        if not m:
            continue
        name, m1, d1, m2, d2 = m.group(1).strip(), int(m.group(2)), int(m.group(3)), m.group(4), m.group(5)
        y1 = infer_year(m1, today)
        start = f"{y1:04d}-{m1:02d}-{d1:02d}"
        if m2:
            m2, d2 = int(m2), int(d2)
            end = f"{y1 + (1 if m2 < m1 else 0):04d}-{m2:02d}-{d2:02d}"
        else:
            end = start
        if start in seen:
            continue
        seen.add(start)

        price, seats = None, None
        for nxt in lines[i + 1:i + 9]:
            if _SPTA_TITLE.match(nxt):
                break
            if price is None and "만" in nxt and re.search(r"\d+\s*만", nxt):
                price = nxt
            s = _SPTA_SEATS.search(nxt)
            if s and seats is None:
                left = int(s.group(1))
                seats = {"capacity": SPTA_CAPACITY, "left": left, "full": left == 0}
            elif "예약 마감" in nxt and seats is None:
                seats = {"capacity": SPTA_CAPACITY, "left": 0, "full": True}

        if price and "재학" not in price and "구직" not in price and "학생" not in price:
            continue  # 재직자 전용
        title = re.sub(r"\s+", " ", name)
        url = urls.get(re.sub(r"\s+", "", line)) or SPTA_URL
        item = {
            "id": f"spta-{start}",
            "title": title,
            "org": "SPTA",
            "category": category_of(title) if category_of(title) != "이론교육" else "실습",
            "start": start,
            "end": end,
            "deadline": None,
            "location": "경기 수원 (광교)",
            "regionPass": True,
            "eligibility": "ok",
            "eligibilityNote": "재학생·구직자 요금이 따로 있음 (학년·졸업예정 제한 문구 없음)",
            "cost": _spta_cost(price) if price else None,
            "status": "open",
            "url": url,
            "applyText": "선착순 예약 · 마감일 미표기 (정원이 차면 마감)",
        }
        if seats and seats_ok:
            item["seats"] = seats
            item["note"] = "인원 마감이어도 공석이 생기면 온라인 예약 가능(사이트 안내)" if seats["full"] else ""
        out.append(item)
    return out, seats_ok and any("seats" in p for p in out)


# =================================================================== 한국반도체교육원
KSTI_URL = "https://ksti.co.kr/reqclass"


def _ksti_detail(url: str) -> dict:
    soup = BeautifulSoup(get(url).text, "html.parser")
    info = {}
    for li in soup.select("ul.class_info > li"):
        k = li.find("b")
        v = li.find("p")
        if k and v:
            info[k.get_text(strip=True)] = " ".join(s.get_text(" ", strip=True) for s in v.find_all("span")) or v.get_text(" ", strip=True)
    detail = soup.select_one(".detail_box")
    info["_detail"] = detail.get_text(" ", strip=True)[:3000] if detail else ""
    return info


def collect_ksti(known_ids: set[str], pages: int = 2) -> list[dict]:
    today = today_kst()
    out = []
    for page in range(1, pages + 1):
        soup = BeautifulSoup(get(KSTI_URL, params={"page": page}).text, "html.parser")
        items = soup.select("ul#class_list > li")
        if not items:
            break
        for li in items:
            status_txt = (li.select_one(".status").get_text(strip=True) if li.select_one(".status") else "")
            raw_title = li.select_one(".title").get_text(" ", strip=True) if li.select_one(".title") else ""
            a = li.select_one("a.more") or li.select_one("a.img")
            if not raw_title or not a:
                continue
            m = re.search(r"rm_ix=(\d+)", a.get("href", ""))
            if not m:
                continue
            pid = f"ksti-{m.group(1)}"
            closed = "마감" in status_txt or "close" in (li.get("class") or [])
            if closed and pid in known_ids:
                continue  # 이미 아는 마감 공고는 다시 열지 않는다
            title = re.sub(r"^\(\d{4}년\s*\d{1,2}월\)\s*", "", raw_title).strip()
            if workers_only(title):
                continue
            url = f"https://ksti.co.kr/bbs/board.php?bo_table=reqclass&mode=view&rm_ix={m.group(1)}"
            info = _ksti_detail(url)
            a_start, a_end = parse_range(info.get("접수 기간", ""), today.year)
            start, end = parse_range(info.get("교육 기간", ""), today.year)
            cost_txt = info.get("교육비", "")
            n = re.sub(r"[^\d]", "", cost_txt)
            place = info.get("장소", "")
            item = {
                "id": pid,
                "title": title,
                "org": "한국반도체교육원",
                "category": category_of(title),
                "start": start,
                "end": end,
                "deadline": a_end,
                "applyStart": a_start,
                "applyEndTime": last_time(info.get("접수 기간", "")),
                "location": f"강원 원주 ({place})" if place else "강원 원주 (한국반도체교육원)",
                "regionPass": True,  # 사용자가 지정한 지역 예외 기관
                "eligibility": "ok",
                "eligibilityNote": "3학년 대상 지원 가능 (사용자 확인)",
                "cost": won(int(n)) if n else None,
                "status": "closed" if closed else "open",
                "url": url,
            }
            cap = re.sub(r"[^\d]", "", info.get("최대정원", ""))
            if cap:
                item["capacityNote"] = f"정원 {cap}명"
            out.append(item)
    return out


# =================================================================== KPCA
KPCA_URL = "https://www.kpca.or.kr/seminar/cont1"
KPCA_TOPIC = re.compile(r"반도체|패키징|PCB|공정|기판")


def collect_kpca() -> list[dict]:
    today = today_kst()
    soup = BeautifulSoup(get(KPCA_URL).text, "html.parser")
    out = []
    for li in soup.select("ul.calendar-list > li"):
        strong = li.select_one(".tit strong")
        if not strong:
            continue
        title = strong.get_text(" ", strip=True)
        if not KPCA_TOPIC.search(title) or workers_only(title):
            continue
        status_txt = li.select_one(".tit em").get_text(strip=True) if li.select_one(".tit em") else ""
        txt_el = li.select_one(".txt")
        lines = [l.strip() for l in (txt_el.get_text("\n") if txt_el else "").splitlines() if l.strip()]
        fields = {}
        for l in lines:
            if ":" in l:
                k, v = l.split(":", 1)
                fields[k.strip()] = v.strip()
        when = fields.get("일시", "")
        start, end = parse_range(when, today.year)
        y = int(start[:4]) if start else today.year
        apply_txt = next((v for k, v in fields.items() if "신청" in k or "등록" in k), "")
        a_start, a_end = parse_range(apply_txt, y)
        if a_start and not a_end:
            a_end = a_start
        if a_start == a_end and "~" not in apply_txt:
            a_start = None  # '신청: 26년 11월 23일(월)' 처럼 마감일만 적힌 경우
        a = li.select_one(".btns a")
        m = re.search(r"idx=(\d+)", a.get("href", "") if a else "")
        if not m:
            continue
        loc = fields.get("장소", "")
        closed = "마감" in status_txt
        item = {
            "id": f"kpca-{m.group(1)}",
            "title": title,
            "org": "KPCA",
            "category": category_of(title),
            "start": start,
            "end": end,
            "deadline": a_end,
            "applyStart": a_start,
            "applyEndTime": last_time(apply_txt),
            "location": loc,
            "regionPass": region_pass(loc),
            "eligibility": eligibility_from(title),
            "eligibilityNote": "대상 미표기" if eligibility_from(title) != "ok" else "",
            "cost": None,
            "status": "closed" if closed else "open",
            "url": "https://www.kpca.or.kr" + a["href"] if a and a.get("href", "").startswith("/") else KPCA_URL,
        }
        out.append(item)
    return out


# =================================================================== 서울대 ISRC
ISRC_LIST = "https://isrc.snu.ac.kr/edu/school/event/list"
ISRC_JSON = "https://isrc.snu.ac.kr/edu/school/event/gen/list/json"
# 공고명 안의 (학교명) → 장소
ISRC_PLACES = {
    "서울대": "서울 관악 (서울대 반도체공동연구소)", "전북대": "전북 전주 (전북대학교)", "전남대": "전남 광주 (전남대학교)",
    "경북대": "경북 대구 (경북대학교)", "충남대": "충남 대전 (충남대학교)", "강원대": "강원 춘천 (강원대학교)",
    "부산대": "부산 (부산대학교)", "포항공대": "경북 포항 (포항공대)", "POSTECH": "경북 포항 (포항공대)",
    "KAIST": "대전 (KAIST)", "카이스트": "대전 (KAIST)", "한양대": "서울 (한양대학교)", "고려대": "서울 (고려대학교)",
    "연세대": "서울 (연세대학교)", "성균관대": "경기 수원 (성균관대학교)", "인하대": "인천 (인하대학교)",
    "아주대": "경기 수원 (아주대학교)", "경희대": "경기 용인 (경희대학교)", "광운대": "서울 (광운대학교)",
    "명지대": "경기 용인 (명지대학교)", "UNIST": "울산 (UNIST)", "GIST": "광주 (GIST)", "DGIST": "대구 (DGIST)",
}


def _isrc_dt(s: str | None) -> str | None:
    if not s:
        return None
    for fmt in ("%b %d, %Y %I:%M:%S %p", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            pass
    return None


def collect_isrc() -> list[dict]:
    data = {
        "page": 1, "rows": 10, "TYPE_LIST": "", "EVENT_SUB_TYPE": "RG", "USER_VIEW": "Y", "STATUS": "A",
        "HEADER": "", "searchKey": "", "searchValue": "", "EVENT_TYPE": "EDU01",
    }
    rows = post(ISRC_JSON, data, headers={"X-Requested-With": "XMLHttpRequest", "Referer": ISRC_LIST}).json().get("rows", [])
    out = []
    for r in rows:
        st = r.get("RECEIVE_STATUS")
        if st in ("T", "C"):  # 교육 완료·취소
            continue
        name = re.sub(r"\s+", " ", r.get("NAME", "")).strip()
        if not name or workers_only(name) or graduates_only(name):
            continue
        tag = re.search(r"\((서울대|[가-힣A-Z]+대|POSTECH|KAIST|UNIST|GIST|DGIST)\)", name)
        univ = tag.group(1) if tag else "서울대"
        loc = ISRC_PLACES.get(univ, f"{univ}")
        recv_start = r.get("RECEIVE_START_DT_STR") or ""
        recv_end = r.get("RECEIVE_END_DT_STR") or ""
        elig = "ok" if re.search(r"학생|학부|대학생", name) else "check"
        out.append({
            "id": f"isrc-{r.get('EVENT_SKEY')}",
            "title": name,
            "org": "서울대 ISRC",
            "category": category_of(name),
            "start": _isrc_dt(r.get("START_DT")),
            "end": _isrc_dt(r.get("END_DT")),
            "deadline": recv_end[:10] or None,
            "applyStart": recv_start[:10] or None,
            "applyEndTime": recv_end[11:16] or None,
            "location": loc,
            "regionPass": region_pass(loc),
            "eligibility": elig,
            "eligibilityNote": "" if elig == "ok" else "대상은 ISRC 교육 홈페이지 공지사항에서 확인",
            "cost": None,
            "status": "open" if st in ("Y", "S") else "closed",
            "url": ISRC_LIST,
        })
    return out
