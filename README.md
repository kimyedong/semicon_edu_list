# 반도체 공정교육 리스트

SPTA, 서울대 ISRC, 한국반도체교육원, KPCA의 반도체 공정 실습·이론교육·세미나 공고를 모아 마감일 순으로 보여 주는 사이트입니다.
GitHub Actions가 SPTA 잔여 인원은 9~23시에 15분마다, 전체 공고는 매일 오전 9시·오후 6시에 확인해 `site/data.json`을 갱신하고, 바뀐 내용이 있을 때만 GitHub Pages로 배포합니다.

## 구조

```
site/index.html        화면 (data.json을 읽어 목록·달력·수집 현황을 그림)
site/data.json         공고 데이터 (크롤러가 매일 갱신)
crawler/main.py        실행 진입점: 수집 → 기존 데이터와 병합 → 종료 처리 → 저장
crawler/sources.py     기관별 수집기
crawler/common.py      요청(robots.txt 확인), 날짜 해석, 지역·자격·유형 키워드 규칙
.github/workflows/     매일 실행 + 배포 설정
```

## 수집 방식

| 기관 | 방식 |
|---|---|
| SPTA | Playwright(헤드리스 크롬)로 예약 페이지를 열어 일정·요금·잔여 인원을 읽음 |
| 한국반도체교육원 | 목록 페이지 + 공고 상세 페이지(접수 기간, 교육 기간, 교육비, 장소) |
| KPCA | 교육 안내 목록(일시, 장소, 신청 기간) |
| 서울대 ISRC | 교육 신청 목록이 쓰는 JSON 응답 |
| 반도체 인프라(KSIA) | robots.txt가 자동 수집을 막아 수집하지 않음. 직접 추가한 공고만 유지 |

- 모든 요청 전에 robots.txt를 확인하고, 같은 사이트에는 1초 간격으로 요청합니다.
- `eligibility`, `eligibilityNote`, `location`, `cost` 등 직접 다듬은 값은 크롤러가 덮어쓰지 않습니다.
- 모집 마감일이 지나면 자동으로 종료 처리하고, 끝난 지 120일이 지난 공고는 정리합니다.

## 직접 실행

```bash
pip install -r requirements.txt
python -m playwright install chromium
python crawler/main.py            # site/data.json 갱신
python crawler/main.py --dry-run  # 저장하지 않고 확인만
python -m http.server -d site     # http://localhost:8000 에서 화면 확인
```

## 공고를 직접 추가하거나 고치기

`site/data.json`의 `programs` 배열에 항목을 추가하거나 고쳐서 커밋하면 됩니다. 주요 필드:
`id`, `title`, `org`, `category`(실습/이론교육/세미나), `start`, `end`, `deadline`(모집 마감일), `location`, `regionPass`(수도권 여부),
`eligibility`(ok/check), `eligibilityNote`, `cost`, `status`(open/closed), `url`.
