#!/bin/sh
# A new version: refuse while a meeting is listening (02 4.4), pull, rebuild, wait for health.
#   deploy/update.sh            from anywhere
#   deploy/update.sh --force    even with a meeting in progress (it keeps its transcript;
#                               the answer or tracking call in flight is lost)
set -eu
cd "$(dirname "$0")"

busy=$(docker compose exec -T app python -m server.cli live 2>/dev/null || true)
if [ -n "$busy" ] && [ "${1:-}" != "--force" ]; then
	echo "진행 중인 미팅이 있어요. 끝난 뒤에 다시 하거나 --force를 붙이세요:"
	echo "$busy"
	exit 1
fi

git pull --ff-only
docker compose up -d --build

printf '상태 확인'
for _ in $(seq 1 30); do
	if docker compose exec -T app python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/v1/health', timeout=3)" 2>/dev/null; then
		echo " 정상: $(git log -1 --format='%h %s')"
		exit 0
	fi
	printf '.'
	sleep 2
done
echo " 응답 없음. docker compose logs --tail 100 app 을 보세요."
exit 1
