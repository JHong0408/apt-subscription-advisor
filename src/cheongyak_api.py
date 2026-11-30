"""
한국부동산원 청약홈 분양정보 조회 서비스 클라이언트.

데이터 출처: 공공데이터포털 "한국부동산원_청약홈 분양정보 조회 서비스"
             (odcloud 기반, https://api.odcloud.kr)

이 API는 "공고 개요"와 "주택형별 상세(면적/분양가)"를 서로 다른 엔드포인트로
나눠서 제공한다. 실제 운영 중인 공개 구현체(GitHub: Jung-Yunho/cheongyak-alert)로
교차 확인한 값:
- *Detail 엔드포인트: 공고 개요만 반환 (단지명/주소/공급구분 등). 면적·분양가 없음.
- *Mdl 엔드포인트: PBLANC_NO(공고번호)로 필터링해서 주택형별 상세(면적 포함된
  HOUSE_TY 코드, 분양가 LTTOT_TOP_AMOUNT)를 반환.
따라서 공고 하나당 반드시 Detail → Mdl 두 번 호출해야 면적/분양가를 알 수 있다.
"""
from __future__ import annotations

import os
import re
import requests

BASE_URL = "https://api.odcloud.kr/api/ApplyhomeInfoDetailSvc/v1"

ENDPOINTS = {
    "apt_general": "/getAPTLttotPblancDetail",       # 일반분양 공고 개요
    "apt_remainder": "/getRemndrLttotPblancDetail",  # 무순위/잔여세대(+불법행위 재공급) 공고 개요
    "arbitrary_supply": "/getOPTLttotPblancDetail",  # 임의공급 공고 개요
}

# 공고 개요 엔드포인트 → 그 공고의 주택형별 상세(면적/분양가) 엔드포인트
MDL_ENDPOINTS = {
    "apt_general": "/getAPTLttotPblancMdl",
    "apt_remainder": "/getRemndrLttotPblancMdl",
    "arbitrary_supply": "/getOPTLttotPblancMdl",
}

# HOUSE_TY 코드(예: "084.7402A")에서 앞자리 숫자(전용면적)만 뽑아내는 패턴
_AREA_RE = re.compile(r"^(\d+(?:\.\d+)?)")

# 서울 25개 자치구 이름으로 대략 매칭할 때 쓰는 키워드 (주소 문자열 매칭용)
SEOUL_GU_LIST = [
    "종로구", "중구", "용산구", "성동구", "광진구", "동대문구", "중랑구",
    "성북구", "강북구", "도봉구", "노원구", "은평구", "서대문구", "마포구",
    "양천구", "강서구", "구로구", "금천구", "영등포구", "동작구", "관악구",
    "서초구", "강남구", "송파구", "강동구",
]

# 경기도 31개 시/군 이름 (주소 문자열 매칭용). "경기" 접두가 주소에 있는지 먼저
# 확인한 뒤에만 이 목록으로 매칭한다 (예: "광주시"가 "광주광역시"와 헷갈리지 않도록).
GYEONGGI_CITY_LIST = [
    "수원시", "성남시", "의정부시", "안양시", "부천시", "광명시", "평택시",
    "동두천시", "안산시", "고양시", "과천시", "구리시", "남양주시", "오산시",
    "시흥시", "군포시", "의왕시", "하남시", "용인시", "파주시", "이천시",
    "안성시", "김포시", "화성시", "광주시", "양주시", "포천시", "여주시",
    "연천군", "가평군", "양평군",
]

# 구가 나뉘어 있는 6개 경기도 시. 주소에 구 이름까지 있으면 더 좁은 범위로 매칭.
GYEONGGI_DISTRICT_CITIES = {
    "수원시": ["장안구", "권선구", "팔달구", "영통구"],
    "성남시": ["수정구", "중원구", "분당구"],
    "안양시": ["만안구", "동안구"],
    "안산시": ["상록구", "단원구"],
    "고양시": ["덕양구", "일산동구", "일산서구"],
    "용인시": ["처인구", "기흥구", "수지구"],
}

# 인천 8구 2군 중 2026-07-01 행정구역 개편(중구+동구->제물포구, 서구 일부->검단구,
# 중구 영종도->영종구 분리 신설)의 영향을 안 받은 6구+2군만 우선 지원한다. 신설 3구는
# 법정동코드(LAWD_CD)가 아직 확정 검증이 안 돼서(생긴 지 3개월), 잘못된 코드로 RTMS를
# 조회해 틀린 데이터를 주느니 일단 지역 필터만 통과시키고 실거래가 조회는 건너뛴다
# (rtms_api.extract_region()이 None을 반환하면 analyze_notice()가 자동으로 스킵함).
INCHEON_GU_LIST = [
    "미추홀구", "연수구", "남동구", "부평구", "계양구", "서구",
]
INCHEON_GUN_LIST = ["강화군", "옹진군"]


class CheongyakAPIError(RuntimeError):
    pass


def _get_service_key() -> str:
    key = os.environ.get("CHEONGYAK_SERVICE_KEY")
    if not key:
        raise CheongyakAPIError("환경변수 CHEONGYAK_SERVICE_KEY가 설정되지 않았습니다.")
    return key


def fetch_notices(endpoint_key: str, page: int = 1, per_page: int = 100) -> list[dict]:
    """지정한 유형(endpoint_key)의 공고 목록을 가져온다.

    odcloud 계열 API의 공통 파라미터 규칙(page/perPage/serviceKey/returnType)을
    사용합니다. 실제 응답 필드명은 Swagger로 검증 후 parse_notice()에서
    맞춰 파싱하세요.
    """
    if endpoint_key not in ENDPOINTS:
        raise CheongyakAPIError(f"알 수 없는 endpoint_key: {endpoint_key}")

    url = BASE_URL + ENDPOINTS[endpoint_key]
    params = {
        "page": page,
        "perPage": per_page,
        "serviceKey": _get_service_key(),
        "returnType": "JSON",
    }

    resp = requests.get(url, params=params, timeout=15)
    resp.raise_for_status()
    data = resp.json()

    # odcloud 표준 응답은 보통 {"data": [...], "currentCount": N, "matchCount": N, "page": N, ...}
    return data.get("data", [])


def fetch_all_notices(endpoint_key: str, per_page: int = 100, max_pages: int = 50) -> list[dict]:
    """이 엔드포인트의 공고를 첫 페이지부터 끝까지 전부 순회해서 가져온다.

    apt_remainder/arbitrary_supply는 계속 누적되는 아카이브라 전체 건수가
    수백~수천 건까지 늘어난다(실측: apt_remainder 1691건, arbitrary_supply 658건,
    2026-09-18 기준). page=1(기본 100건)만 보면 최신 공고가 뒷페이지에 밀려나
    누락될 수 있어서, 이 함수로 전체를 다 받아온 뒤 main.py에서 지역/마감일로
    걸러내야 한다. max_pages는 API가 이상한 값을 줘서 무한루프 도는 걸 막는
    안전장치일 뿐, 정상 상황에서는 걸릴 일이 없다.
    """
    all_items: list[dict] = []
    for page in range(1, max_pages + 1):
        page_items = fetch_notices(endpoint_key, page=page, per_page=per_page)
        if not page_items:
            break
        all_items.extend(page_items)
        if len(page_items) < per_page:
            break  # 마지막 페이지

    return all_items


def fetch_models(endpoint_key: str, pblanc_no: str, page: int = 1, per_page: int = 100) -> list[dict]:
    """해당 공고(PBLANC_NO)의 주택형별 상세(면적/공급세대수/분양가) 목록을 가져온다.

    odcloud API의 필터 문법 cond[FIELD::EQ]=값 을 사용해 PBLANC_NO로 좁힌다.
    """
    if endpoint_key not in MDL_ENDPOINTS:
        raise CheongyakAPIError(f"알 수 없는 endpoint_key: {endpoint_key}")

    url = BASE_URL + MDL_ENDPOINTS[endpoint_key]
    params = {
        "page": page,
        "perPage": per_page,
        "serviceKey": _get_service_key(),
        "returnType": "JSON",
        "cond[PBLANC_NO::EQ]": pblanc_no,
    }

    resp = requests.get(url, params=params, timeout=15)
    resp.raise_for_status()
    data = resp.json()
    return data.get("data", [])


def is_seoul(address: str) -> bool:
    return "서울" in (address or "")


def is_gyeonggi(address: str) -> bool:
    return "경기" in (address or "")


def is_incheon(address: str) -> bool:
    return "인천" in (address or "")


def extract_gu(address: str) -> str | None:
    """주소 문자열에서 서울 자치구 이름을 추출. 매칭 실패 시 None."""
    if not address:
        return None
    for gu in SEOUL_GU_LIST:
        if gu in address:
            return gu
    return None


def extract_gyeonggi_region(address: str) -> str | None:
    """주소 문자열에서 경기도 시/군(+구) 이름을 추출.

    구가 있는 시는 "수원시 영통구"처럼 시+구를 합쳐서 반환하고(rtms_api의
    GYEONGGI_LAWD_CD 키와 맞춤), 구가 없으면 시/군 이름만 반환한다.
    매칭 실패 시 None.
    """
    if not address:
        return None
    for city in GYEONGGI_CITY_LIST:
        if city in address:
            districts = GYEONGGI_DISTRICT_CITIES.get(city)
            if districts:
                for d in districts:
                    if d in address:
                        return f"{city} {d}"
            return city
    return None


def extract_incheon_region(address: str) -> str | None:
    """주소 문자열에서 인천 구/군 이름을 추출. 신설 3구(제물포/영종/검단)나 미지원
    옛 구(중구/동구)는 매칭되지 않아 None -> RTMS 조회는 건너뛰고 지역필터만 통과."""
    if not address:
        return None
    for name in INCHEON_GU_LIST + INCHEON_GUN_LIST:
        if name in address:
            return name
    return None


def extract_region(address: str) -> str | None:
    """서울/경기/인천 구분 없이, rtms_api.ALL_LAWD_CD에 바로 쓸 수 있는 지역 키를 추출."""
    if is_seoul(address):
        return extract_gu(address)
    if is_gyeonggi(address):
        return extract_gyeonggi_region(address)
    if is_incheon(address):
        return extract_incheon_region(address)
    return None


# 2026-09-28 기준 10.15 부동산 대책의 투기과열지구/조정대상지역(=규제지역) 지정 현황
# (서울 25개구 전역 + 경기 12곳). 정부가 수시로 재지정하는 목록이라 시간이 지나면
# 다시 확인이 필요하다 - analyzer.py의 LTV/대출한도 계산에서 지역별 규제 강도를
# 판정하는 데 쓰인다 (한국부동산원 청약홈 SUBSCRPT_AREA_CODE_NM과는 별개 분류).
#
# 성남시/수원시는 지정된 3개 구(분당·수정·중원 / 영통·장안·팔달)가 전부 규제지역이라,
# 주소에 구까지 안 나오고 시 이름만 잡혀도 안전하게 규제지역으로 분류한다. 반면
# 안양시(동안구만 규제, 만안구는 아님)·용인시(수지구만 규제, 처인·기흥구는 아님)는
# 구가 섞여 있어서 시 이름만으로는 판정할 수 없다 - extract_gyeonggi_region()이 구까지
# 못 찾으면(주소에 구 표기가 없으면) 이 목록에 안 걸려서 수도권 비규제로 판정된다.
REGULATED_GYEONGGI_REGIONS = {
    "과천시", "광명시", "의왕시", "하남시",
    "성남시", "성남시 분당구", "성남시 수정구", "성남시 중원구",
    "수원시", "수원시 영통구", "수원시 장안구", "수원시 팔달구",
    "안양시 동안구",
    "용인시 수지구",
}


def classify_region_type(address: str) -> str:
    """analyzer.py의 estimate_loan_capacity(region=...)에 넘길 3단계 분류.

    반환값: "regulated"(규제지역) | "capital_nonregulated"(수도권 비규제) | "local"(지방)
    """
    if is_seoul(address):
        return "regulated"  # 서울은 25개구 전역이 규제지역

    if is_gyeonggi(address):
        region = extract_gyeonggi_region(address)
        return "regulated" if region in REGULATED_GYEONGGI_REGIONS else "capital_nonregulated"

    if is_incheon(address):
        return "capital_nonregulated"  # 10.15 대책 규제지역 목록에 인천은 없음

    return "local"


def is_target_region(address: str, prefer_regions: list[str] | None = None) -> bool:
    """profile["preferences"]["prefer_regions"]에 맞춰 주소가 관심 지역인지 판단.

    prefer_regions에 "서울"/"서울특별시"가 있으면 서울 주소를, "경기"/"경기도"가
    있으면 경기 주소를, "인천"/"인천광역시"가 있으면 인천 주소를 허용. 값이 없거나
    인식 못하는 값만 있으면 서울+경기 전체를 기본값으로 허용한다(인천은 명시적으로
    넣어야만 포함됨).
    """
    if not address:
        return False

    prefer_regions = prefer_regions or []
    checks = []
    for region in prefer_regions:
        if region in ("서울", "서울특별시"):
            checks.append(is_seoul(address))
        elif region in ("경기", "경기도"):
            checks.append(is_gyeonggi(address))
        elif region in ("인천", "인천광역시"):
            checks.append(is_incheon(address))

    if checks:
        return any(checks)

    # prefer_regions가 비어있거나 인식 불가한 값만 있으면 서울+경기 전체 허용
    return is_seoul(address) or is_gyeonggi(address)


# 접수 시작/종료일 필드명이 엔드포인트마다 다르다 - apt_general(일반분양, 1·2순위/특공)은
# RCEPT_BGNDE/RCEPT_ENDDE를, 나머지(무순위/임의공급)는 SUBSCRPT_RCEPT_BGNDE/ENDDE를 쓴다
# (home-main의 apt_listings/remndr_listings 스키마 차이와 동일하게 실제 API 응답으로 확인됨).
RECEPTION_DATE_FIELDS = {
    "apt_general": ("RCEPT_BGNDE", "RCEPT_ENDDE"),
}
DEFAULT_RECEPTION_DATE_FIELDS = ("SUBSCRPT_RCEPT_BGNDE", "SUBSCRPT_RCEPT_ENDDE")


def _normalize_date(value: str | None) -> str | None:
    """청약홈 API가 엔드포인트마다 날짜를 다른 형식으로 준다 - apt_general은
    "2026-08-03"(하이픈 있음), 무순위/임의공급은 "20260928"(하이픈 없음). apt-advisor
    (Cloudflare Worker)는 이 값을 SQLite에서 문자열로 그대로 비교해서 마감 여부를
    판정하는데, 하이픈 없는 날짜는 5번째 글자('0')가 하이픈 있는 날짜의 5번째 글자('-')
    보다 ASCII상 항상 커서 "더 미래"로 잘못 판정되고, 그 결과 접수 마감된 공고가 영원히
    안 지워지는 버그로 실제 확인됨(2026-09-30). 그래서 원본 단계에서 ISO(YYYY-MM-DD)로
    통일한다."""
    if not value or "-" in value:
        return value
    if len(value) == 8 and value.isdigit():
        return f"{value[0:4]}-{value[4:6]}-{value[6:8]}"
    return value

# 사이트에서 "일반분양(1·2순위·특공)"과 "무순위/임의공급"을 탭으로 나눠 보여주기 위한 분류.
SUPPLY_CATEGORIES = {
    "apt_general": "general",
    "apt_remainder": "remainder",
    "arbitrary_supply": "remainder",
}


def parse_notice(raw: dict, endpoint_key: str = "apt_remainder") -> dict:
    """공고 개요(*Detail) API 응답 1건을 파이프라인 공통 포맷으로 변환.

    실제 응답으로 확인된 필드명 기준(2026-09-17 실제 API 호출로 검증):
    HOUSE_NM, HSSPLY_ADRES, HOUSE_SECD_NM(공급구분: 무순위/불법행위 재공급/1순위/2순위/특별공급 등),
    RCRIT_PBLANC_DE, PBLANC_NO, PBLANC_URL 등.

    ⚠️ 이 엔드포인트는 면적/분양가를 포함하지 않는다 — 그건 fetch_models()로
    PBLANC_NO를 넘겨 별도 조회해야 한다 (main.py의 expand_with_house_types 참고).
    """
    start_field, end_field = RECEPTION_DATE_FIELDS.get(endpoint_key, DEFAULT_RECEPTION_DATE_FIELDS)
    return {
        "raw": raw,
        "house_name": raw.get("HOUSE_NM"),
        "address": raw.get("HSSPLY_ADRES"),
        "supply_type": raw.get("HOUSE_SECD_NM"),
        "supply_category": SUPPLY_CATEGORIES.get(endpoint_key, "remainder"),
        "recruit_date": raw.get("RCRIT_PBLANC_DE"),
        "notice_url": raw.get("PBLANC_URL"),
        # 신청 접수 시작/종료일. 종료일은 main.py에서 이미 마감된 공고를 걸러낼 때도,
        # apt-advisor(Cloudflare Worker)가 문자열 비교로 마감 판정할 때도 쓰이므로
        # 여기서 ISO(YYYY-MM-DD)로 통일해서 내려보낸다(_normalize_date 주석 참고).
        "reception_start_date": _normalize_date(raw.get(start_field)),
        "reception_end_date": _normalize_date(raw.get(end_field)),
        # 아래 둘은 이 엔드포인트에 없음 - fetch_models()로 채워지기 전까지는 None
        "area_sqm": None,
        "price_manwon": None,
        "notice_id": raw.get("PBLANC_NO"),
    }


def parse_area_from_house_ty(house_ty: str | None) -> float | None:
    """HOUSE_TY 코드(예: "084.7402A")에서 전용면적(㎡)만 추출."""
    if not house_ty:
        return None
    m = _AREA_RE.match(house_ty.strip())
    return float(m.group(1)) if m else None


def parse_house_type(raw: dict) -> dict:
    """주택형별 상세(*Mdl) API 응답 1건을 파이프라인 공통 포맷으로 변환."""
    house_ty = raw.get("HOUSE_TY")
    return {
        "raw": raw,
        "house_ty": house_ty,
        "area_sqm": parse_area_from_house_ty(house_ty),
        # LTTOT_TOP_AMOUNT는 만원 단위 문자열(콤마 포함 가능) - main.py의 _to_int()에서 정수 변환
        "price_manwon": raw.get("LTTOT_TOP_AMOUNT"),
        # SUPLY_HSHLDCO(공급세대수) - 2026-11-30 실제 응답으로 확인. 일반분양/무순위/
        # 임의공급 전부 공통으로 있는 필드(일반분양은 특공 유형별 세부 필드도 더 있지만
        # 여기선 전체 공급세대수만 씀).
        "supply_count": raw.get("SUPLY_HSHLDCO"),
    }