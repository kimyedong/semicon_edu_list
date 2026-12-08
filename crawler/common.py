"""공통 도구: 시간, 요청, robots.txt 확인, 날짜·금액 해석, 분류 규칙."""
from __future__ import annotations

import re
import time
from datetime import date, datetime, timedelta, timezone
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

import requests

KST = timezone(timedelta(hours=9))
USER_AGENT = "semi-edu-list-bot/1.0 (+https://github.com/kimyedong/semicon_edu_list; once a day)"
TIMEOUT = 30
DELAY = 1.0  # 같은 사이트에 연달아 요청할 때 쉬는 시간(초)


def now_kst() -> datetime:
    return datetime.now(KST).replace(microsecond=0)


def today_kst() -> date:
    return now_kst().date()


# ---------------------------------------------------------------- 요청
_session = requests.Session()
_session.headers.update({"User-Agent": USER_AGENT, "Accept-Language": "ko-KR,ko;q=0.9"})
_robots: dict[str, RobotFileParser] = {}


class Blocked(Exception):
    """robots.txt가 수집을 허용하지 않음."""


def allowed(url: str) -> bool:
    parts = urlsplit(url)
    base = f"{parts.scheme}://{parts.netloc}"
    rp = _robots.get(base)
    if rp is None:
        rp = RobotFileParser()
        try:
            r = _session.get(base + "/robots.txt", timeout=TIMEOUT)
            rp.parse(r.text.splitlines() if r.status_code == 200 else [])
        except requests.RequestException:
            rp.parse([])
        _robots[base] = rp
    return rp.can_fetch(USER_AGENT, url)


def get(url: str, **kw) -> requests.Response:
    if not allowed(url):
        raise Blocked(url)
    time.sleep(DELAY)
    r = _session.get(url, timeout=TIMEOUT, **kw)
    r.raise_for_status()
    return r


def post(url: str, data: dict, **kw) -> requests.Response:
    if not allowed(url):
        raise Blocked(url)
    time.sleep(DELAY)
    r = _session.post(url, data=data, timeout=TIMEOUT, **kw)
    r.raise_for_status()
    return r


# ---------------------------------------------------------------- 날짜
def iso(y: int, m: int, d: int) -> str | None:
    try:
        return date(y, m, d).isoformat()
    except ValueError:
        return None


def full_year(y: str | int | None, default: int) -> int:
    if y is None or y == "":
        return default
    y = int(y)
    return y + 2000 if y < 100 else y


_DATE = re.compile(r"(?:(\d{2,4})\s*년\s*)?(\d{1,2})\s*월\s*(\d{1,2})\s*일?")
_TIME = re.compile(r"(\d{1,2}):(\d{2})")


def parse_range(text: str, default_year: int) -> tuple[str | None, str | None]:
    """'2026년 4월 22일(목) ~ 24(금)', '26년 10월 28일(수)~26년 11월 18일(수)' 같은 문구에서 시작·끝 날짜."""
    if not text:
        return None, None
    found = list(_DATE.finditer(text))
    if not found:
        return None, None
    y = full_year(found[0].group(1), default_year)
    start = iso(y, int(found[0].group(2)), int(found[0].group(3)))
    end = start
    if len(found) > 1:
        g = found[1]
        end = iso(full_year(g.group(1), y), int(g.group(2)), int(g.group(3)))
    else:
        # '~ 24(금)', '~ 11일(금)' 처럼 끝 날짜에 달이 빠진 경우
        tail = text[found[0].end():]
        m = re.search(r"~\s*(\d{1,2})\s*일?\s*\(", tail)
        if m:
            end = iso(y, int(found[0].group(2)), int(m.group(1)))
    if start and end and end < start:  # 해를 넘기는 일정
        g = found[-1]
        end = iso(full_year(g.group(1), y + 1), int(g.group(2)), int(g.group(3)))
    return start, end


def last_time(text: str) -> str | None:
    found = _TIME.findall(text or "")
    if not found:
        m = re.findall(r"(오후\s*)?(\d{1,2})\s*시", text or "")
        if not m:
            return None
        pm, h = m[-1]
        h = int(h) + (12 if pm and int(h) < 12 else 0)
        return f"{h:02d}:00"
    h, m = found[-1]
    return f"{int(h):02d}:{m}"


def infer_year(month: int, ref: date) -> int:
    """연도 없이 '12.20'처럼 적힌 날짜: 기준일보다 3달 넘게 과거면 다음 해로 본다."""
    y = ref.year
    if month < ref.month - 3:
        y += 1
    elif month > ref.month + 8:
        y -= 1
    return y


# ---------------------------------------------------------------- 분류 규칙 (키워드)
REGION_OK = ("서울", "경기", "인천", "수원", "광교", "송도", "관악", "판교", "성남", "용인", "화성", "안산", "시흥", "고양", "부천")
REGION_NO = ("부산", "대구", "광주", "대전", "울산", "세종", "강원", "충북", "충남", "충청", "전북", "전남", "전라", "경북", "경남", "경상", "제주",
             "괴산", "포항", "구미", "춘천", "원주", "천안", "청주", "아산")


def region_pass(location: str) -> bool:
    loc = location or ""
    if any(k in loc for k in REGION_NO):
        return False
    return any(k in loc for k in REGION_OK) or not loc


def category_of(title: str) -> str:
    t = title or ""
    if re.search(r"세미나|심포지엄|설명회|포럼|컨퍼런스|콘퍼런스|워크숍|워크샵", t):
        return "세미나"
    if re.search(r"실습|Lab|LAB|랩", t):
        return "실습"
    return "이론교육"


def workers_only(text: str) -> bool:
    """재직자 전용 공고인지(학생 언급 없이 재직자만)."""
    t = text or ""
    return "재직자" in t and not re.search(r"학생|재학|학부|대학생|구직", t)


def graduates_only(text: str) -> bool:
    t = text or ""
    return bool(re.search(r"졸업예정자\s*(대상|전용|만)", t)) and "3학년" not in t


def eligibility_from(text: str) -> str:
    t = text or ""
    if re.search(r"3학년|학년\s*제한\s*없|재학생|대학생|학부생|학생", t):
        return "ok"
    return "check"


# ---------------------------------------------------------------- 금액
def won(n: int) -> str:
    if n == 0:
        return "무료"
    if n % 10000 == 0:
        return f"{n // 10000}만원"
    return f"{n:,}원"


def norm_title(t: str) -> str:
    t = re.sub(r"^\(\d{4}년\s*\d{1,2}월\)\s*", "", t or "")
    return re.sub(r"[^0-9A-Za-z가-힣]", "", t).lower()
