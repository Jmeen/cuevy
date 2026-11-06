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

# Review 4: a flipped price, period, negation, restriction or dropped condition passes no more,
# and ordinary Korean conjugations, 1,000 and two-sentence lines are not refused.
TIERS = "Basic 플랜은 무료이며 Pro 플랜은 월 5만원입니다."
SSO_ONLY = "SSO는 Enterprise 플랜에서만 지원합니다."
SSO_SCIM = "SSO는 지원하며 SCIM은 지원하지 않습니다."
ANNUAL = "연간 계약 시 SSO를 무료로 제공합니다."
LOGS = "감사 로그는 1년간 보관되며, 요청 시 연장할 수 있습니다."
GOOD += [(SSO_SCIM, "SSO를 지원합니다."), ("데이터는 암호화하여 저장합니다.", "데이터를 암호화해서 저장할 수 있습니다."),
         ("무료 체험을 제공합니다.", "무료로 체험할 수 있습니다."),
         ("기술 지원은 평일에 제공합니다.", "평일에 기술 지원을 받을 수 있습니다."),
         ("가격은 1,000원입니다.", "가격은 1,000원입니다."), ("SSO 지원. 감사 로그 1년 보관.", "SSO 지원. 감사 로그 1년 보관."),
         (TIERS, "Basic 플랜은 무료"), (TIERS, "Pro 플랜은 월 5만원"), ("SCIM은 지원하지 않습니다.", "SCIM은 지원하지 않습니다"),
         (ANNUAL, "연간 계약 시 SSO 무료 제공"), (LOGS, "감사 로그 1년 보관"), (LOGS, "요청 시 연장 가능"),
         (SSO_ONLY, "SSO는 Enterprise 플랜에서만 지원"), ("SSO is available on the Enterprise plan only.", "SSO는 Enterprise 플랜에서만 가능"),
         ("도입 기간은 보통 2주이며, 대규모 고객은 4주까지 걸릴 수 있습니다.", "대규모 고객은 최대 4주")]
BAD += [("SSO는 유료로 지원합니다.", "SSO는 무료로 지원합니다."), (PRICE, "Enterprise 플랜은 연 100만원입니다."),
        (PRICE, "Enterprise 플랜 100만원"), (SSO_SCIM, "SSO는 지원하지 않습니다."),
        (SSO_ONLY, "SSO는 Enterprise 플랜을 제외하고 지원합니다."), (SSO_ONLY, "SSO 지원"),
        ("연간 계약 시 SSO를 지원합니다.", "SSO를 지원합니다."), (ANNUAL, "월간 계약 시 SSO 무료 제공"),
        (TIERS, "Pro 플랜은 무료"), (TIERS, "Basic 플랜은 월 5만원"), ("SCIM은 지원하지 않습니다.", "SCIM 지원"),
        (LOGS, "감사 로그 1년 보관, 연장 가능"), ("SSO is available on the Enterprise plan only.", "SSO는 모든 플랜에서 가능")]


@pytest.mark.parametrize(("page", "line"), GOOD)
def test_good_lines_pass(page, line):
    assert grounded(line, page)


@pytest.mark.parametrize(("page", "line"), BAD)
def test_wrong_lines_fail(page, line):
    assert grounded(line, page) is None
