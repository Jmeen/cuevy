from server.grounding import grounded

PAGE = "SSO: SAML 2.0 지원. Enterprise 플랜에 포함. 설치형은 별도 협의"


def test_lines_that_keep_the_page_pass():
    assert grounded("SAML 2.0 지원, Enterprise 플랜 포함", PAGE)
    assert grounded("설치형은 별도 협의", PAGE)
    assert grounded("동시 사용자 100명까지", "동시 사용자 100명까지 지원합니다.")
    assert grounded("SSO는 미지원", "SSO 미지원. 감사 로그 1년 보관.")
    assert grounded("가격은 100만원입니다", "가격은 100만원입니다.")
    assert grounded("SSO는 Enterprise 플랜에서만 지원", "SSO는 Enterprise 플랜에서만 지원합니다.")


def test_numbers_names_and_negation():
    assert not grounded("SAML 3.0 지원", PAGE)
    assert not grounded("OIDC 지원", PAGE)
    assert not grounded("SSO는 지원하지 않습니다", PAGE)
    assert not grounded("동시 사용자 10명까지", "동시 사용자 100명까지 지원합니다.")
    assert not grounded("SSO 지원", "SSO 미지원. 감사 로그 1년 보관.")
    assert not grounded("무료 체험을 제공해 드립니다", "감사 로그는 1년 동안 보관합니다.")
    assert not grounded("SSO is supported", "SSO is not supported. Audit logs are kept for 1 year.")


def test_units_and_restrictions():
    assert not grounded("가격은 100원입니다", "가격은 100만원입니다.")
    assert not grounded("SSO 지원", "SSO는 Enterprise 플랜에서만 지원합니다.")


def test_values_and_conditions_stay_with_their_own_sentence():
    # Review 3, finding 2: a value or a condition taken from another sentence.
    assert not grounded("가격은 100원입니다.", "가격은 100만원입니다. 저장 용량 추가 요금은 100원입니다.")
    assert grounded("저장 용량 추가 요금은 100원입니다.", "가격은 100만원입니다. 저장 용량 추가 요금은 100원입니다.")
    assert not grounded("SSO는 Basic 플랜에서만 지원합니다.", "SSO는 Enterprise 플랜에서만 지원합니다. Basic 플랜도 있습니다.")


def test_across_languages_a_line_needs_two_anchors():
    english = "SSO supports SAML 2.0 on the Enterprise plan."
    assert grounded("SAML 2.0 지원", english)
    assert not grounded("SSO는 무료입니다", english)
    assert not grounded("가격은 무료입니다", english)
    assert grounded("감사 로그 1년 보관", "Audit logs are kept for 1 year.")
    assert not grounded("감사 로그 1개월 보관", "Audit logs are kept for 1 year.")
    # Review 3, finding 7: "1 month" is not "1m".
    assert grounded("감사 로그 1개월 보관", "Audit logs are kept for 1 month.")


def test_values_stay_with_their_own_clause():
    # Review 4 (partial log): two prices in one sentence.
    page = "기본 가격은 100만원, 추가 가격은 100원입니다."
    assert not grounded("기본 가격은 100원입니다.", page)
    assert grounded("기본 가격은 100만원입니다.", page)
    assert grounded("추가 가격은 100원입니다.", page)


def test_korean_words_on_a_foreign_page_must_be_backed():
    english = "SSO supports SAML 2.0 on the Enterprise plan."
    assert not grounded("SAML 2.0은 무료입니다.", english)
    assert grounded("SAML 2.0 지원, Enterprise 플랜", english)
    assert grounded("SAML 2.0은 무료", "SAML 2.0 is free on every plan.")
