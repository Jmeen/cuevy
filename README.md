# 큐비 (재구축)

대면 미팅에서 켜 두는 웹 코파일럿. 실시간 전사·번역, 덱 기반 답변, 다음 질문 추천, 목표 답변 달성률.
설계는 [`docs/01-product.md`](docs/01-product.md), [`docs/02-architecture.md`](docs/02-architecture.md)이고 원본은 이전 저장소 `SSG/docs/rebuild/`에 있다.

## 지금 단계: S1 라이브 기반

| 된 것 | 아직 |
| --- | --- |
| 마이크(24kHz, 음성 판정) → 브라우저에서 Gemini Live 직접 연결, 세션 회전·재연결 | 실제 키로 Gemini Live 연결 확인 |
| 확정 문장 → 서버 저장 → SSE 자막, 번역 토글 | 목표 답변 추적·다음 질문(S2) |
| 덱 PDF 텍스트층, 쪽 검색, 덱 답변 카드(판정 → 근거 → 답 2줄 → 이어서, 줄 검증, 8초 폐기) | 캘린더·브리프·그림 쪽 판독(S3) |
| 내 발화 신호 S(화면 문구를 읽은 말은 질문으로 안 침), 라이트 모드 | 결과 화면·Google 로그인·보관 기간(S4) |

## 실행

```bash
python -m venv .venv
.venv/Scripts/python.exe -m pip install -e ".[test]"
.venv/Scripts/python.exe -m pytest -q
node --test tests/js/transcribe.test.mjs
```

개발 서버(토큰은 `토큰=계정` 쌍, 쉼표로 여러 개):

```bash
CUEVY_DEV_TOKENS="local-dev-token=dev" GEMINI_API_KEY=... .venv/Scripts/python.exe -m uvicorn server.app:app --port 8791
```

`GEMINI_API_KEY`가 없으면 화면·덱·자막 경로는 돌지만 전사·번역·답변은 "전사를 시작할 수 없어요"로 멈춘다. `?replay`를 붙여 홈을 열면 시험용 오디오 파일로 마이크 대신 같은 경로를 탈 수 있다.

## 규칙 (02 1절)

- 상태는 서버 한 곳. 브라우저는 쿠키와 전송 대기 문장만.
- 계정 데이터는 `server/db.py`의 `account()`로만 연다. 공급자 SDK는 `server/llm.py`에서만 import한다.
- 런타임 의존성 5개, 파일당 400줄, 제품 코드 상한 6,800줄.
- 음성은 어디에도 저장하지 않는다.
