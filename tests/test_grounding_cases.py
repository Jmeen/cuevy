"""Ordinary Korean deck answers must pass and wrong ones must not (S1 probe set; the golden
set in S2 replaces it). A grounding rule that rejects good lines makes "덱에 없음" useless."""
import pytest

from server.grounding import grounded

PRICE = "Enterprise 플랜은 월 100만원이며, 최대 50명까지 사용할 수 있습니다."
CRYPTO = "모든 데이터는 AES-256으로 암호화하여 국내 리전에 저장합니다."
CERT = "ISMS-P 인증을 2025년에 취득했습니다."
CRM = "Salesforce, HubSpot과 기본 연동됩니다. 그 외 CRM은 API로 연동할 수 있습니다."
ONBOARD = "도입까지 평균 2주가 걸립니다. 온보딩 교육을 무료로 제공합니다."
ONPREM = "설치형(On-premise)은 Enterprise 플랜에서만 제공되며 별도 견적입니다."
SLA = "SLA 99.9%를 보장합니다."
KEEP = "데이터는 3년간 보관하며 요청 시 즉시 삭제합니다."

GOOD = [(PRICE, "Enterprise 플랜은 월 100만원입니다"), (PRICE, "최대 50명까지 사용 가능"),
        (CRYPTO, "AES-256으로 암호화해 국내 리전에 저장"), (CERT, "ISMS-P 인증 보유, 2025년 취득"),
        (CRM, "Salesforce·HubSpot 기본 연동"), (CRM, "다른 CRM은 API로 연동 가능"),
        (ONBOARD, "도입은 평균 2주 걸립니다"), (ONBOARD, "온보딩 교육은 무료 제공"),
        (ONPREM, "설치형은 Enterprise 플랜에서만 제공, 별도 견적"), (SLA, "가용성 99.9% SLA 보장"),
        (KEEP, "데이터 보관 기간은 3년")]
BAD = [(PRICE, "Enterprise 플랜은 월 50만원"), (ONBOARD, "도입은 무료입니다"), (ONPREM, "설치형도 제공합니다"),
       (SLA, "SLA 99.99% 보장"), (KEEP, "데이터는 영구 보관합니다"),
       ("기본 가격은 100만원, 추가 가격은 100원입니다.", "기본 가격은 100원입니다"),
       ("SSO는 Enterprise 플랜에서만 지원합니다. Basic 플랜도 있습니다.", "SSO는 Basic 플랜에서만 지원합니다")]


@pytest.mark.parametrize(("page", "line"), GOOD)
def test_good_lines_pass(page, line):
    assert grounded(line, page)


@pytest.mark.parametrize(("page", "line"), BAD)
def test_wrong_lines_fail(page, line):
    assert grounded(line, page) is None
