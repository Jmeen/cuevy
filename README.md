# 큐비 (재구축)

대면 미팅에서 켜 두는 웹 코파일럿. 실시간 전사·번역, 덱 기반 답변, 다음 질문 추천, 목표 답변 달성률.
설계는 [`docs/01-product.md`](docs/01-product.md), [`docs/02-architecture.md`](docs/02-architecture.md)이고 원본은 이전 저장소 `SSG/docs/rebuild/`에 있다.

## 지금 단계: 배포 준비

서버 전에 이 PC에서 써 보려면 `run-local.cmd`를 더블클릭한다. `http://localhost:8790`이 Chrome에서 열리고, 토큰 `local-dev-token`으로 들어간다. 데이터는 `data/local`에 쌓이고 Gemini 키는 `.env`의 것을 쓴다.

배포 방법과 복원 시험은 [`docs/deploy.md`](docs/deploy.md). Google Cloud 서울 VM 1대에 앱과 Caddy를 Docker Compose로 올린다(`Dockerfile`, `deploy/`). 운영 서버는 개발 토큰을 거부하고 시험 도구를 숨긴다. 모든 응답에 보안 헤더(CSP 등)를 붙이고, 요청 로그에는 메서드·경로·상태만 남긴다. 지운 미팅은 파일에서도 0으로 덮는다. 상태 확인은 `/v1/health`, 운영자 CLI에 `live`, `backup`, `check`(복원 시험)가 붙었다. 11-07 첫 배포: `https://next.cuevy.work` (Google Cloud `cuevy-app`, VM `cuevy-1`).

화면은 소개 사이트(cuevy.work)의 색을 따른다. 기본(자동)은 홈과 결과가 시스템 설정을 따르고 미팅 화면은 어둡게 두며, 답 카드를 가장 크고 밝게 띄운다. 위쪽 ◐ 버튼이나 설정의 "화면"에서 밝게·어둡게를 고르면 계정에 저장돼 모든 화면에 적용된다. 노트북에서는 왼쪽에 답 카드와 자막, 오른쪽에 목표 보드가 있고, 휴대폰과 iPad 세로에서는 목표가 위쪽 한 줄 칩으로 접힌다(누르면 펼침). 글꼴은 Pretendard(OFL, `web/fonts/`)를 서버에 직접 둔다. CSP가 외부 글꼴을 막기 때문이다.

## 이전 단계: S4 결과·제품화

S4에서 붙은 것: 결과 화면(종료 후 전체 전사로 최종 판정한 요약표, 다음에 물을 것, 키포인트, 답 못 찾은 질문, 전사 검색, 마크다운 복사, 미팅 삭제), 라이트 미팅의 [결과 만들기], 지난 미팅 목록, Google 로그인(운영자가 초대한 이메일만), 로그아웃·계정 삭제, 보관 기간(직접 지울 때까지 / 30·90·365일 자동 삭제), 월 사용 시간 한도와 계정당 동시 미팅 1개, 3시간 조용한 미팅 자동 종료, 참석자 안내 문구, 시작 전 마이크 소리 확인, 설정 대화상자, 휴대폰에서 새 미팅이 먼저 보이는 반응형.

운영자 CLI(감사 기록이 남는다):

```bash
.venv/Scripts/python.exe -m server.cli invite person@company.com --minutes 1800
.venv/Scripts/python.exe -m server.cli accounts
.venv/Scripts/python.exe -m server.cli usage
.venv/Scripts/python.exe -m server.cli audit
```

Google 로그인은 캘린더와 같은 웹 OAuth 클라이언트를 쓰고 리디렉션 URI `{CUEVY_PUBLIC_URL}/v1/auth/google/callback`을 추가로 등록한다.

## 이전 단계: S3 홈·워밍업

S3에서 붙은 것: 덱을 올리면 뒤에서 글 없는 쪽을 Gemini가 읽고(`page_read`, 쪽 상태 본문·AI가 읽음·읽지 못함·빈 쪽) 브리프(키포인트 3~5개와 원문 인용 검증, 예상 질문, 이 제품 특유의 목표 제안)를 만든다. 예상 질문은 덱 검색의 다리로도 쓴다. 목표 항목은 같은 고객사 지난 미팅의 미달성 → 브리프 제안 → 기본 세트 순으로 채워진다. 미팅 보드에 키포인트 전달 칩. Google 캘린더(읽기 전용)에서 일정을 고르면 고객사·시간이 채워진다.

캘린더를 켜려면 Google Cloud의 "웹 애플리케이션" OAuth 클라이언트가 필요하다. 승인된 리디렉션 URI에 `{CUEVY_PUBLIC_URL}/v1/calendar/callback`(개발: `http://localhost:8791/v1/calendar/callback`)을 넣고 `.env`에 `GOOGLE_OAUTH_CLIENT_ID`, `GOOGLE_OAUTH_CLIENT_SECRET`, `CUEVY_PUBLIC_URL`을 둔다. 없으면 캘린더 칸이 "설정되지 않음"으로 남고 나머지는 그대로 돈다.

덱 준비 실측: `python eval/measure/brief_check.py 덱.pdf …`

## 이전 단계: S2 달성률·추천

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
