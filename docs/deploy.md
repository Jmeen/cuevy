# 큐비 배포 (Lightsail 서울, 02 4.4)

서버 한 대에 앱(uvicorn 1프로세스)과 Caddy(HTTPS)를 Docker Compose로 올린다. 데이터는 추가 디스크 `/data`에 있고, 매일 스냅샷을 7일 보관한다. 파일은 `Dockerfile`, `deploy/compose.yml`, `deploy/Caddyfile`, `deploy/.env.example`, `deploy/update.sh`.

**검증 범위 (11-07):** 앱은 Windows에서 pytest와 브라우저로 확인했다. 이 PC에는 Docker와 리눅스(WSL)가 없어 이미지 빌드, Compose, Caddy 설정은 아직 한 번도 실행하지 않았다. 첫 배포 때 아래 순서대로 하면서 어긋나는 곳을 고친다.

## 1. 콘솔에서 할 일

| 무엇 | 어떻게 | 비용 |
| --- | --- | --- |
| 인스턴스 | Lightsail › 서울(ap-northeast-2) › Linux/Unix › OS 전용 › Ubuntu 24.04 LTS › 2GB | 월 $12 |
| 고정 IP | 네트워킹 › 고정 IP 생성 › 인스턴스에 연결 | 연결 중 무료 |
| 방화벽 | SSH 22(내 IP만), HTTP 80(인증서 발급), HTTPS 443 TCP. 443 UDP는 선택(HTTP/3) | |
| 추가 디스크 | 스토리지 › 디스크 생성(서울, 같은 가용 영역, 20GB) › 인스턴스에 연결. Lightsail 디스크는 저장 시 암호화된다 | 월 약 $2 |
| 자동 스냅샷 | **인스턴스와 디스크 둘 다** 자동 스냅샷을 켠다. 최근 7개를 보관한다. 전사는 디스크 쪽에 있다 | GB당 월 $0.05 |
| 도메인 | 새 주소(예: `next.cuevy.work`)의 A 레코드를 고정 IP로. `app.cuevy.work`는 현행 앱이 전환 때까지 쓴다(02 10절) | |
| Google OAuth | 웹 애플리케이션 클라이언트 1개. 승인된 리디렉션 URI 두 개: `https://주소/v1/auth/google/callback`, `https://주소/v1/calendar/callback`. 동의 화면 범위는 `openid`, `email`, `calendar.readonly` | |
| Gemini 키 | **결제 계정에 연결된 유료 등급 키.** 무료 등급 키에는 고객 미팅을 보내지 않는다(01 A11) | 사용량 |

디스크 자동 스냅샷 메뉴가 콘솔에 보이지 않으면 인스턴스 스냅샷만으로는 디스크가 백업되지 않는다. 그 경우 바로 알려 달라(백업 방법을 바꿔야 한다).

## 2. 서버 설치 (SSH, 처음 한 번)

```bash
sudo apt-get update && sudo apt-get install -y docker.io docker-compose-v2 git
sudo usermod -aG docker $USER && newgrp docker
```

추가 디스크를 `/data`에 붙인다. **`mkfs`는 새 디스크에 처음 한 번만.** 스냅샷에서 만든 디스크에 하면 데이터가 지워진다.

```bash
lsblk                                   # 연결한 20GB 디스크 이름 확인 (예: nvme1n1)
sudo mkfs.ext4 /dev/nvme1n1             # 새 디스크일 때만
sudo mkdir -p /data
echo "UUID=$(sudo blkid -s UUID -o value /dev/nvme1n1) /data ext4 defaults,nofail 0 2" | sudo tee -a /etc/fstab
sudo mount -a && df -h /data
sudo mkdir -p /data/cuevy /data/caddy && sudo chown 1000:1000 /data/cuevy
```

코드를 받고 설정을 넣는다. 저장소는 비공개 GitHub `Jmeen/cuevy`다. 서버에서 SSH 키를 만들어 저장소의 Deploy key(읽기 전용)로 등록하면 서버는 이 저장소만 읽을 수 있다.

```bash
ssh-keygen -t ed25519 -N "" -f ~/.ssh/id_ed25519 && cat ~/.ssh/id_ed25519.pub
# 출력된 한 줄을 GitHub › Jmeen/cuevy › Settings › Deploy keys › Add deploy key에 붙인다 (Allow write access는 끈다)
git clone git@github.com:Jmeen/cuevy.git ~/cuevy && cd ~/cuevy/deploy
cp .env.example .env && chmod 600 .env && nano .env   # 주소, Gemini 키, OAuth 클라이언트
docker compose up -d --build
docker compose logs -f app                              # "Application startup complete"면 정상
```

`https://주소/`에서 로그인 화면이 나오면 된다. 인증서는 Caddy가 첫 접속 때 받는다(DNS가 먼저 이 서버를 가리켜야 한다). 운영 서버에서는 `CUEVY_DEV_TOKENS`를 넣으면 앱이 시작하지 않고, `?replay` 시험 도구도 숨는다.

처음 들어갈 사람을 초대하고 Google로 로그인한다.

```bash
docker compose exec app python -m server.cli invite 나@회사.com
```

## 3. 운영 (`~/cuevy/deploy`에서)

| 일 | 명령 |
| --- | --- |
| 초대·한도 | `docker compose exec app python -m server.cli invite 이메일 [--minutes 1800]` |
| 계정·사용량 | `docker compose exec app python -m server.cli accounts` / `usage` |
| 사용 정지 | `docker compose exec app python -m server.cli disable 계정ID` |
| 지금 듣는 미팅 | `docker compose exec app python -m server.cli live` (없으면 빈 출력) |
| 새 버전 | `./update.sh`: 듣는 미팅이 있으면 멈추고, 없으면 `git pull`, 다시 빌드, 상태 확인 |
| 로그 | `docker compose logs --tail 200 app` (메서드·경로·상태·시간만. 쿼리와 내용은 남기지 않는다) |
| 업데이트 전 사본 | `docker compose exec app python -m server.cli backup /data/copy-$(date +%m%d)` |
| 감사 기록 | `docker compose exec app python -m server.cli audit` |

- 앱은 프로세스 하나로만 돈다. 진행 중 미팅, SSE 구독, 자동 삭제 작업이 그 메모리에 있다.
- 미팅 중에 재시작해도 전사는 남는다. 그 순간 진행 중이던 답변·판정 호출만 잃는다(02 11절). 그래도 `update.sh`는 듣는 미팅이 없을 때만 진행한다.
- 미팅을 지우면 행을 지우고 그 자리를 0으로 덮고 쓰기 로그를 비운다(`secure_delete`, `wal_checkpoint`). 스냅샷에는 최대 7일 남는다. 설정 화면에 그렇게 적혀 있다.
- `backup`으로 만든 사본도 전사와 캘린더 토큰을 담는다. 쓰고 나면 지운다.

## 4. 복원 시험 (파일럿 전 1회, 02 4.4)

목적은 스냅샷에서 실제로 데이터가 돌아오는지 보는 것이다. 듣는 미팅이 없는 시간에 한다.

1. 지금 개수를 저장한다.
   ```bash
   docker compose exec app python -m server.cli check --save /data/drill-counts.json
   ```
2. 콘솔에서 디스크의 수동 스냅샷을 만든다.
3. 그 스냅샷으로 새 디스크를 만들어 같은 인스턴스에 연결하고 마운트한다. **`mkfs` 하지 않는다.**
   ```bash
   lsblk && sudo mkdir -p /mnt/restore && sudo mount /dev/nvme2n1 /mnt/restore
   ```
4. 복원된 폴더를 저장한 개수와 비교하고, 그 폴더로 앱이 뜨는지 본다.
   ```bash
   docker run --rm -v /mnt/restore/cuevy:/restore cuevy-app \
     python -m server.cli check /restore --against /restore/drill-counts.json
   docker run --rm -d --name drill -p 127.0.0.1:8800:8000 -v /mnt/restore/cuevy:/data cuevy-app
   sleep 5 && curl -s localhost:8800/v1/health && docker stop drill
   ```
   `문제 없음`과 `{"ok":true}`가 나오면 통과다. 표의 개수(미팅, 턴, 덱 등)를 기록에 옮긴다.
5. 정리: `sudo umount /mnt/restore`, 콘솔에서 시험 디스크 분리·삭제, 수동 스냅샷 삭제, `/data/cuevy/drill-counts.json` 삭제.

**11-07 로컬 예행:** 개발 데이터(데이터베이스 2개, 미팅 16, 턴 49, 덱 파일 1)를 서버를 끄지 않고 `backup`으로 복사해 `check --against`로 비교했다. 모든 개수가 같았고 무결성 검사도 통과했다. 그 사본으로 띄운 서버에서 홈, 지난 미팅, 결과 화면(5/5 확보 미팅)이 그대로 열렸다. Lightsail 스냅샷으로 하는 실제 시험은 아직이다.

## 5. 전환

새 주소에서 창업자가 혼자 첫 미팅을 끝까지 해 본 뒤(S4 완료 조건), 파일럿 참여자를 초대한다. `app.cuevy.work`를 새 서버로 옮길지는 그때 정한다. 옮기면 OAuth 리디렉션 URI도 그 주소로 추가한다.
