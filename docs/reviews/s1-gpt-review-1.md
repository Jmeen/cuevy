# S1 GPT 코드 검토 1차

2026-11-06, Codex CLI(`gpt-6-astra`) 읽기 전용 실행. 대상은 S1 첫 커밋 전 작업본이다. 아래는 원문이다.

크게 수정 후 진행

- [높음] `server/deck.py:90`, `server/app.py:139` — 덱 삭제 경로에서 계정 경계를 벗어날 수 있음 — 현재 Windows 환경에서 `deck_id`에 인코딩된 역슬래시로 `..\..\다른계정\files\덱ID`를 전달하면, DB에서 찾지 못해도 다른 계정의 PDF를 삭제함 — ID 형식을 검증하고, 해당 계정의 DB에서 찾은 덱만 경로 범위를 확인한 뒤 삭제.

- [높음] `web/js/transcribe.js:175`, `web/js/transcribe.js:180` — 세션 회전이 턴 경계를 보장하지 않음 — 토큰 요청을 기다리는 동안 새 발화가 시작되면 `activityStart`는 옛 세션으로, 후속 PCM과 `activityEnd`는 새 세션으로 가서 턴이 분리됨 — 새 세션 준비 후 턴 경계를 다시 확인하고, 턴에 소유 세션을 고정.

- [높음] `web/js/transcribe.js:147`, `web/js/transcribe.js:195`, `web/js/transcribe.js:208` — 재연결 중 끝난 턴의 음성을 잃음 — 연결이 끊긴 뒤 재접속 대기 중 발화가 끝나면 닫힌 세션으로 전송을 시도하고 PCM을 지움; 재접속은 아직 열린 턴만 재전송함. 열린 턴에 이미 받은 텍스트도 재전송 전에 초기화하지 않아 중복될 수 있음 — 미확정 턴을 제한된 메모리 버퍼에 유지하고 재전송·중복 제거를 함께 처리.

- [높음] `web/js/transcribe.js:80`, `web/js/transcribe.js:84`, `web/js/transcribe.js:166` — 전사 결과와 로컬 턴의 대응을 FIFO·타이머로 추정함 — `turnComplete`가 먼저 오면 텍스트 없는 턴을 제거하고, 늦은 전사를 다음 턴에 붙임. `turnComplete`가 없는 경로에서도 2.5초 안에 두 턴의 확정 전사가 오면 모두 첫 턴으로 합침 — 전사 확정과 모델 턴 완료를 분리하고, 미확정 턴 대응 규칙을 모델 계약에 맞춰 구현. 공식 API도 전사와 모델 턴 사이의 순서를 보장하지 않음. [공식 타입 설명](https://firebase.google.com/docs/reference/android/com/google/firebase/ai/type/LiveServerContent)

- [높음] `web/js/live.js:53`, `web/js/live.js:118`, `web/js/live.js:60` — 종료가 실제 전송 완료를 기다리지 않음 — 이미 `flush()`가 실행 중이면 종료 쪽의 `await flush()`는 즉시 반환함. 이어서 미팅을 종료하면 남은 턴이 404를 받아 조용히 삭제됨 — 실행 중인 전송 Promise를 공유하고 모든 턴의 접수 완료 후 종료 API 호출.

- [높음] `web/js/transcribe.js:228`, `web/js/transcribe.js:234`, `web/js/transcribe.js:194` — 종료 시 마지막 미확정 턴을 알림 없이 버림 — 전사가 4초보다 늦으면 세션을 닫고, 종료 중 `onclose`도 pending 턴을 처리하지 않아 `onFinal`·`gap` 모두 발생하지 않음 — 종료 전에 모든 pending 턴을 확정하거나 명시적 유실 상태로 정리.

- [높음] `server/rag.py:28`, `server/rag.py:34` — 근거 검증이 수치 변조와 부정 반전을 통과시킴 — 원문 `100명`에 답 `10명`이 부분 문자열로 통과하고, 원문 `SSO 미지원`에 답 `SSO 지원`도 통과함. 한국어로만 만든 근거 없는 긍정문 역시 검사 대상이 아님 — 숫자를 단위 포함 토큰으로 비교하고, 답과 직접 연결된 근거 구절의 부정·조건을 검증. 현재 검사는 프롬프트 주입으로 생성된 거짓 답을 차단하는 경계로도 부족함.

- [중간] `web/js/live.js:44`, `web/js/captions.js:48` — SSE 재접속 시 번역을 원문으로 덮어씀 — snapshot의 턴 객체를 `captions.translation(turn)`으로 전달하지만 해당 함수는 `translation` 대신 `text`를 읽음 — `{seq, text: turn.translation}`으로 변환해 전달.

- [중간] `server/conversation_pipeline.py:35`, `server/app.py:222`, `web/js/live.js:41` — SSE 누락 복구가 불완전함 — 큐가 차면 이벤트를 버리면서 연결은 유지하므로 복구가 시작되지 않음. 실제 재접속 때도 카드 상태는 복구하지 않아 끊긴 동안의 `card_start`·`card_end`를 영구히 놓침 — 넘침을 감지하면 재동기화를 요구하고, 이벤트 ID 또는 일관된 snapshot으로 자막·카드 상태를 복구.

- [중간] `web/js/live.js:16`, `web/js/live.js:33`, `web/js/live.js:42` — 최초 snapshot과 SSE 구독 사이에 빈틈이 있음 — 다른 탭에서 전사가 들어오는 동안 화면을 열면 snapshot 이후·구독 이전의 턴을 놓치고, 첫 `open`에서는 재조회도 하지 않음 — 먼저 구독한 뒤 snapshot과 병합하거나 최초 연결에서도 누락분을 동기화.

- [중간] `server/conversation_pipeline.py:85`, `server/conversation_pipeline.py:151`, `web/js/card.js:35` — 신호 S가 실제 표시 문구가 아니라 생성 완료된 카드를 기준으로 함 — 칩에만 대기하는 답도 S 근거에 포함돼 고객 질문을 내 발화로 제외함. 반대로 스트리밍 중 읽은 답은 저장 전이라 S로 잡지 못함 — 실제 표시된 줄과 표시 시각을 기록해 최근 120초 기준으로 판정.

- [중간] `server/rag.py:126`, `web/js/card.js:56` — 8초 폐기 규칙을 화면에서 지키지 않음 — 답 한 줄을 받은 뒤 생성이 멈추면 서버는 timeout으로 폐기하지만 브라우저는 줄이 있다는 이유로 카드를 계속 표시함. 제한 시간도 질문 종료가 아닌 LLM 호출부터 셈 — 폐기 이벤트에서 현재 카드도 제거하고, 질문 종료 기준 남은 시간을 적용.

- [중간] `web/js/card.js:36`, `web/js/card.js:62` — 20초 유지 시간을 답을 읽기 전부터 계산함 — `card_start` 뒤 첫 답이 7초 후 도착하면 실제 답은 약 13초 만에 다른 카드로 교체될 수 있음 — 첫 답변 줄이 실제로 표시된 시각부터 유지 시간을 계산.

- [중간] `server/conversation_pipeline.py:118`, `server/conversation_pipeline.py:127`, `web/js/captions.js:38` — 수동 답 찾기가 라이트 모드를 우회함 — 코칭을 꺼도 자막의 ‘답 찾기’ 버튼이 남고, `ask()`는 `meeting.coaching`을 검사하지 않아 보이지 않는 답변 생성 비용이 발생함 — 서버에서 코칭 상태를 확인하고 라이트 모드에서는 해당 버튼도 비활성화.

- [중간] `server/app.py:128`, `server/deck.py:50` — 업로드 크기 제한이 전체 수신 후에 적용됨 — 인증된 사용자가 50MB를 크게 넘는 요청을 보내도 먼저 전체 본문을 메모리에 적재함 — 요청 스트림을 누적하면서 제한 초과 즉시 중단.

- [중간] `server/app.py:87`, `server/app.py:117` — 로그인 세션의 서버 측 만료가 없음 — 쿠키의 30일 유효기간이 지나도 복사해 둔 세션 값을 직접 보내면 DB 조회가 계속 성공함 — 인증 조회에서 생성 시각 또는 만료 시각을 검사하고 만료 세션을 제거.

- [중간] `web/js/transcribe.js:74`, `web/js/transcribe.js:172` — `goAway.timeLeft`를 무시함 — 남은 시간보다 긴 발화가 이어지면 턴 경계만 기다리다가 강제 단절을 맞고 위 재연결 유실 경로로 들어감 — 종료 예정 시각을 저장하고 그 전에 준비된 세션으로 안전하게 전환. [공식 GoAway 정의](https://ai.google.dev/api/live?hl=en)

- [중간] `web/js/live.js:95`, `web/js/live.js:101`, `web/js/capture.js:30` — 시작 실패 시 확보한 자원을 정리하지 않음 — 마이크 권한 거절 시 먼저 연 Live 세션·타이머가 남고, Worklet 로딩 실패 시 이미 확보한 마이크 트랙도 남음 — 실패 경로에서 세션·타이머·트랙·AudioContext를 모두 정리한 뒤 재시도 허용.

- [낮음] `web/js/card.js:92`, `server/rag.py:76` — 근거 칩으로 원문을 확인할 수 없음 — 가격·인증 답변도 쪽 이름만 표시되고 클릭 동작이나 원문 근거 문장이 없어 01의 확인 규칙을 충족하지 못함 — 계정 인증을 거치는 PDF 쪽 열기와 해당 근거 구절 표시 추가.

- [낮음] `server/search.py:77`, `server/search.py:82` — 매 턴마다 같은 덱의 검색 인덱스를 재생성함 — 덱이 바뀌지 않아도 질문 판정 전에 전체 페이지를 토큰화하고 통계를 다시 계산함 — 미팅의 페이지 상태와 함께 인덱스를 한 번 만들고 재사용. 파일 400줄·직접 런타임 의존성 5개 상한 자체는 넘지 않음.

확인하지 못한 것: 실제 Gemini 연결·장시간 회전·Safari 마이크 동작은 시험하지 않았습니다. 파일 변경을 피하기 위해 임시 DB를 만드는 기존 테스트도 실행하지 않았습니다. `setup`의 TEXT·언어 설정, 수동 `activityStart/activityEnd`, 두 전사 필드 이름은 [공식 전사 문서](https://ai.google.dev/gemini-api/docs/live-api/live-transcribe?authuser=8)와 일치합니다. `server/tokens.py:23`의 1회 사용·12분 만료·제약 설정과 `server/llm.py:43`의 요청별 HTTP 옵션은 설치된 SDK 2.25 형식에 맞습니다. 다만 SDK 2.25는 `v1alpha`, [현재 공식 토큰 문서](https://ai.google.dev/gemini-api/docs/live-api/ephemeral-tokens?authuser=31&hl=en)는 `v1beta`를 안내하므로 **실제 지원 버전은 확인 필요**입니다. 음성 파일 저장과 서버가 자동으로 전사 내용을 로그·측정 이벤트에 넣는 경로는 발견하지 못했습니다.