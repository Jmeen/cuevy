# 큐비 배포 (Google Cloud 서울, 02 4.4)

서버 한 대에 앱(uvicorn 1프로세스)과 Caddy(HTTPS)를 Docker Compose로 올린다. 데이터는 따로 붙인 디스크 `/data`에 있고, 매일 스냅샷을 7일 보관한다. 파일은 `Dockerfile`, `deploy/compose.yml`, `deploy/Caddyfile`, `deploy/.env.example`, `deploy/update.sh`.

처음 설계(02 4.4)는 AWS Lightsail이었는데, Google for Startups 크레딧을 쓰려고 Google Cloud Compute Engine으로 바꿨다(11-07). 서버, Gemini 키, Google 로그인 OAuth 클라이언트가 한 프로젝트와 결제 계정에 모인다. 결제가 연결된 프로젝트의 키는 유료 등급이다. 기존 앱(`app.cuevy.work`)과 소개 사이트는 AWS에 그대로 있다. Cloud Run은 쓰지 않는다: 진행 중 미팅을 메모리에, 데이터를 로컬 디스크의 SQLite에 두기 때문에 계속 켜져 있는 VM 한 대가 맞다.

**첫 배포 (11-07):** `https://next.cuevy.work`에 올렸다. 이미지 빌드, Compose, Caddy 인증서, HTTP→HTTPS 308, 보안 헤더, `/v1/health`, 로그인 방법(Google만, 개발 토큰과 시험 도구 꺼짐)을 확인했다. Google 로그인 화면은 외부·테스트 모드라 [대상](https://console.cloud.google.com/auth/audience?project=cuevy-app)의 테스트 사용자만 로그인한다(최대 100명). 파일럿 참여자는 거기와 `server.cli invite` 둘 다에 넣는다. 서버 `.env`는 이 PC에서 `gcloud compute scp`로 올렸다(Gemini 키는 프로젝트에서 직접 읽어 화면에 내지 않음).

**Gemini 키 (11-09 교체):** 스타트업 크레딧 결제 계정("내 결제 계정")에서는 AI Studio의 Gemini API가 선불 충전을 요구해 402(prepayment credits depleted)로 거절됐다. 그래서 서버 키는 후불로 잘 되는 Durihanalab 프로젝트(`gen-lang-client-0289229182`, 결제 계정 …4B25)의 Gemini 전용 키 "cuevy-1 server (next.cuevy.work)"를 쓴다. VM은 계속 `cuevy-app`(크레딧)에 있다. 키 상태는 컨테이너 안에서 `tokens.issue`와 `llm.complete`를 한 번씩 불러 확인한다.

**Vertex AI (11-09):** 서버가 직접 부르는 호출(답 카드, 목표 판정, 덱 읽기, 브리프, 마무리)은 `cuevy-app`의 Vertex AI(location `global`)로 간다. 스타트업 크레딧이 붙은 결제 계정이다. 키 없이 VM 서비스 계정 `cuevy-runtime`(역할 `roles/aiplatform.user`만, VM 범위 `cloud-platform`)으로 인증한다. 서버 `.env`의 `CUEVY_VERTEX_PROJECT=cuevy-app`가 이것을 켠다. 브라우저의 실시간 전사 토큰은 Developer API에서만 발급되므로 `GEMINI_API_KEY`(Durihanalab 키)가 계속 맡는다. 서비스 계정을 VM에 붙이려면 VM을 한 번 멈췄다 켜야 했다(약 1분).

```bash
gcloud services enable aiplatform.googleapis.com --project cuevy-app
gcloud iam service-accounts create cuevy-runtime --project cuevy-app
gcloud projects add-iam-policy-binding cuevy-app --member serviceAccount:cuevy-runtime@cuevy-app.iam.gserviceaccount.com --role roles/aiplatform.user --condition=None
gcloud compute instances stop cuevy-1 --zone asia-northeast3-a
gcloud compute instances set-service-account cuevy-1 --zone asia-northeast3-a --service-account cuevy-runtime@cuevy-app.iam.gserviceaccount.com --scopes cloud-platform
gcloud compute instances start cuevy-1 --zone asia-northeast3-a
```

## 1. 만들 것 (gcloud, 이 PC에서)

| 무엇 | 이름 | 비용(대략, 크레딧에서 차감) |
| --- | --- | --- |
| VM | `cuevy-1`, e2-small(2GB), 서울 `asia-northeast3-a`, Ubuntu 24.04 LTS, 부팅 디스크 10GB | 월 약 $15 |
| 데이터 디스크 | `cuevy-data`, pd-balanced 20GB, `/data`에 마운트. 저장 시 암호화된다 | 월 약 $2.5 |
| 고정 IP | `cuevy-ip` (서울 리전) | 월 약 $3.5 |
| 스냅샷 일정 | `cuevy-daily`, 매일 1회, 7일 보관. **데이터 디스크와 부팅 디스크 둘 다** 붙인다 | 사용량만큼(수십 센트) |
| 방화벽 | `cuevy-web`: TCP 80(인증서 발급)·443, UDP 443. SSH는 기본 규칙(`default-allow-ssh`) | |
| 도메인 | Cloudflare에서 `next` A 레코드를 고정 IP로, **프록시 끔(DNS only)**. Caddy가 인증서를 직접 받는다 | |
| Google OAuth | 같은 프로젝트의 웹 애플리케이션 클라이언트. 승인된 리디렉션 URI: `https://next.cuevy.work/v1/auth/google/callback`, `https://next.cuevy.work/v1/calendar/callback`. 범위 `openid`, `email`, `calendar.readonly` | |
| Gemini 키 | 같은 프로젝트(결제 연결)에서 만든 키. 무료 등급 키에는 고객 미팅을 보내지 않는다(01 A11) | 사용량 |

```bash
P=프로젝트ID; Z=asia-northeast3-a; R=asia-northeast3
gcloud config set project $P
gcloud services enable compute.googleapis.com
gcloud compute addresses create cuevy-ip --region $R
gcloud compute resource-policies create snapshot-schedule cuevy-daily --region $R \
  --daily-schedule --start-time 18:00 --max-retention-days 7 --on-source-disk-delete keep-auto-snapshots
gcloud compute disks create cuevy-data --zone $Z --size 20GB --type pd-balanced --resource-policies cuevy-daily
gcloud compute instances create cuevy-1 --zone $Z --machine-type e2-small \
  --image-family ubuntu-2404-lts-amd64 --image-project ubuntu-os-cloud --boot-disk-size 10GB \
  --address cuevy-ip --tags cuevy-web --disk name=cuevy-data,device-name=cuevy-data,mode=rw,boot=no
gcloud compute disks add-resource-policies cuevy-1 --zone $Z --resource-policies cuevy-daily
gcloud compute firewall-rules create cuevy-web --target-tags cuevy-web --allow tcp:80,tcp:443,udp:443
gcloud compute addresses describe cuevy-ip --region $R --format 'value(address)'   # DNS에 넣을 주소
```

스냅샷 시각 18:00은 UTC라 한국 시간 새벽 3시다.

**11-07 실제로 만든 것:** 조직 durihanalab.com의 프로젝트 `cuevy-app`(결제 "내 결제 계정", 스타트업 크레딧), VM `cuevy-1` 외부 IP `34.64.221.206`. 조직 정책이 모든 VM의 외부 IP를 막고 있어(`compute.vmExternalIpAccess`), 이 프로젝트에만 `cuevy-1` 하나를 허용하는 예외를 넣었다.

```bash
gcloud resource-manager org-policies allow compute.vmExternalIpAccess   projects/cuevy-app/zones/asia-northeast3-a/instances/cuevy-1 --project cuevy-app
```

기본 네트워크의 `default-allow-rdp`(3389 전체 공개)는 지웠다. SSH는 조직 정책상 OS Login(Google 계정)으로만 들어간다. 결제 계정에 붙일 수 있는 프로젝트는 5개까지다. Windows에서는 gcloud가 설치된 경로의 공백 때문에 `gcloud compute ssh/scp`를 Git Bash가 아니라 PowerShell에서 실행한다. 긴 명령은 파일로 올려(`gcloud compute scp`) 서버에서 실행한다.

## 2. 서버 설치 (`gcloud compute ssh cuevy-1 --zone asia-northeast3-a`, 처음 한 번)

```bash
sudo apt-get update && sudo apt-get install -y docker.io docker-compose-v2 git
sudo usermod -aG docker $USER && newgrp docker
```

데이터 디스크를 `/data`에 붙인다. **`mkfs`는 새 디스크에 처음 한 번만.** 스냅샷에서 만든 디스크에 하면 데이터가 지워진다.

```bash
D=/dev/disk/by-id/google-cuevy-data
sudo mkfs.ext4 -m 0 $D                  # 새 디스크일 때만
sudo mkdir -p /data
echo "UUID=$(sudo blkid -s UUID -o value $D) /data ext4 defaults,nofail,discard 0 2" | sudo tee -a /etc/fstab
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
2. 이 PC에서 데이터 디스크의 수동 스냅샷을 만들고, 그것으로 새 디스크를 만들어 같은 VM에 붙인다.
   ```bash
   gcloud compute snapshots create cuevy-drill --source-disk cuevy-data --source-disk-zone $Z
   gcloud compute disks create cuevy-drill --zone $Z --source-snapshot cuevy-drill --type pd-balanced
   gcloud compute instances attach-disk cuevy-1 --zone $Z --disk cuevy-drill --device-name cuevy-drill
   ```
3. 서버에서 마운트한다. **`mkfs` 하지 않는다.**
   ```bash
   sudo mkdir -p /mnt/restore && sudo mount /dev/disk/by-id/google-cuevy-drill /mnt/restore
   ```
4. 복원된 폴더를 저장한 개수와 비교하고, 그 폴더로 앱이 뜨는지 본다.
   ```bash
   docker run --rm -v /mnt/restore/cuevy:/restore cuevy-app \
     python -m server.cli check /restore --against /restore/drill-counts.json
   docker run --rm -d --name drill -p 127.0.0.1:8800:8000 -v /mnt/restore/cuevy:/data cuevy-app
   sleep 5 && curl -s localhost:8800/v1/health && docker stop drill
   ```
   `문제 없음`과 `{"ok":true}`가 나오면 통과다. 표의 개수(미팅, 턴, 덱 등)를 기록에 옮긴다.
5. 정리: 서버에서 `sudo umount /mnt/restore`와 `rm /data/cuevy/drill-counts.json`, 이 PC에서 `gcloud compute instances detach-disk cuevy-1 --zone $Z --disk cuevy-drill`, `gcloud compute disks delete cuevy-drill --zone $Z`, `gcloud compute snapshots delete cuevy-drill`.

**11-07 로컬 예행:** 개발 데이터(데이터베이스 2개, 미팅 16, 턴 49, 덱 파일 1)를 서버를 끄지 않고 `backup`으로 복사해 `check --against`로 비교했다. 모든 개수가 같았고 무결성 검사도 통과했다. 그 사본으로 띄운 서버에서 홈, 지난 미팅, 결과 화면(5/5 확보 미팅)이 그대로 열렸다. Google Cloud 스냅샷으로 하는 실제 시험은 아직이다.

## 5. 전환

새 주소에서 창업자가 혼자 첫 미팅을 끝까지 해 본 뒤(S4 완료 조건), 파일럿 참여자를 초대한다. `app.cuevy.work`를 새 서버로 옮길지는 그때 정한다. 옮기면 OAuth 리디렉션 URI도 그 주소로 추가한다.
