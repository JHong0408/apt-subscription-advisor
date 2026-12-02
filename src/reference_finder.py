"""
mhb-blog.com 블로그에서 찾은 참고 자료를 Slack 메시지의 "참고 자료" 링크로
붙이기 위한 모듈.

원래는 여기서 직접 스크래핑했었으나(REST API 검색), mhb-blog.com의 WAF가
GitHub Actions(Azure) IP를 403으로 차단해서(2026-09-18 확인) Claude API의
web_search 툴(Anthropic 인프라에서 나가는 요청이라 이 문제를 우회함)로
찾아오도록 바꿨다. 이 파일은 이제 그 결과를 감싸기만 한다.

(과거에는 homedubu.com도 같이 검색했으나, 거의 항상 타임아웃/실패해서 비용만
소모하고 실제로 찾아지는 경우가 드물어 2026-12-02 제거함.)

⚠️ "찾으면 좋은" 보조 참고자료일 뿐이라, 못 찾아도 main.py 흐름은 그대로
   진행되게 조용히 빈 리스트를 반환한다.
"""
from __future__ import annotations


def find_all_references(mhb_reference: dict | None = None) -> list[dict]:
    """찾은 참고 자료를 반환한다 (있으면)."""
    return [ref for ref in (mhb_reference,) if ref]
