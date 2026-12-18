#!/usr/bin/env bash
# Exercise an upgrade and rollback in a unique project with no TV configured.
set -euo pipefail
previous=${1:?Specify the previous local app image}
candidate=${2:?Specify the candidate local app image}
export FRAMESURFER_PROXY_IMAGE=${3:?Specify the local proxy image}
export COMPOSE_PROJECT_NAME="framesurfer-rollback-$(openssl rand -hex 6)"
export BIND_IP=127.0.0.1 FRAME_HOST=localhost HTTPS_PORT=${TEST_PORT:-18449}
export FRAMESURFER_IMAGE=$previous
snapshot=$(mktemp -d)
# Match the pre-heartbeat Compose configuration for the older worker.
printf 'services:\n  worker:\n    healthcheck:\n      test: ["CMD", "python", "manage.py", "check"]\n' > "$snapshot/previous.yml"
export COMPOSE_FILE="compose.yaml:$snapshot/previous.yml"
trap 'docker compose down --volumes' EXIT
docker compose up --no-build -d --wait
docker compose exec -T web python manage.py shell -c \
  "from django.contrib.auth import get_user_model; get_user_model().objects.create_user('before')"
docker compose down
python3 tools/recovery.py backup "$snapshot/pre-upgrade"
export FRAMESURFER_IMAGE=$candidate
unset COMPOSE_FILE
docker compose up --no-build -d --wait
docker compose exec -T web python manage.py shell -c \
  "from django.contrib.auth import get_user_model; users=get_user_model().objects; assert users.get(username='before'); users.create_user('after')"
docker compose down --volumes
export FRAMESURFER_IMAGE=$previous
export COMPOSE_FILE="compose.yaml:$snapshot/previous.yml"
docker compose create --no-build
python3 tools/recovery.py restore "$snapshot/pre-upgrade"
docker compose up --no-build -d --wait
docker compose exec -T web python manage.py shell -c \
  "from django.contrib.auth import get_user_model; assert list(get_user_model().objects.values_list('username',flat=True)) == ['before']"
unset COMPOSE_FILE
python3 -c 'import sys,shutil; shutil.rmtree(sys.argv[1])' "$snapshot"
echo "Pre-upgrade image and database rollback passed."
