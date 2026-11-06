# 큐비 (재구축)

대면 미팅에서 켜 두는 웹 코파일럿. 실시간 전사·번역, 덱 기반 답변, 다음 질문 추천, 목표 답변 달성률.
설계는 [`docs/01-product.md`](docs/01-product.md), [`docs/02-architecture.md`](docs/02-architecture.md)이고 원본은 이전 저장소 `SSG/docs/rebuild/`에 있다.

## 지금 단계: S2 달성률·추천 (코드 완료, 측정 전)

| 된 것 | 아직 |
| --- | --- |
| S1: 마이크(24kHz, 음성 판정) → 브라우저에서 Gemini Live 직접 연결, 세션 회전·재연결, 자막·번역, 덱 답변 카드(줄 검증, 8초 폐기), 라이트 모드 | 실제 키로 Gemini Live 연결과 지연 실측(S1 완료 조건) |
| S2: 목표 항목 입력(비우면 기본 5개), 내 발화 신호 S·G·D·N, `track`(45초 또는 8초 잦아듦)과 코드 검증(02 6.3), 달성률 보드·사용자 수정·"질문함", 다음 질문 카드(3분 재표시 금지, 말하는 중 교체 안 함, 종료 10분 전 강조), 종료 시 `wrapup` | 골든 세트(역할극 녹음 + 사람 정답)로 6.5절 지표 첫 측정. `N`은 S0 T2 결과 전까지 꺼 둠 |
| 평가: `python -m server.eval 팩.json [--without D,N]` | 캘린더·브리프·그림 쪽 판독(S3), 결과 화면·Google 로그인·보관 기간(S4) |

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
