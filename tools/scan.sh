#!/usr/bin/env bash
# Scan the lock and local image exports without exposing the Docker socket.
set -euo pipefail
scanner=aquasec/trivy@sha256:6c905f47039ccead7e05e9c452b9a880e02d5a410d7eb6b70fa71fd9f7f54a36
cache=framesurfer-scan-cache:/root/.cache
status=0
docker run --rm -v "$cache" -v "$PWD/poetry.lock:/scan/poetry.lock:ro" \
    -v "$PWD/pyproject.toml:/scan/pyproject.toml:ro" "$scanner" fs \
    --no-progress --scanners vuln --exit-code 1 /scan || status=1
for image in "$@"; do
    echo "Checking $image"
    docker image save "$image" | docker run --rm -i -v "$cache" --entrypoint sh "$scanner" -ec '
        cat > /tmp/image.tar
        trivy image --no-progress --scanners vuln --input /tmp/image.tar \
          --severity HIGH,CRITICAL --ignore-unfixed --exit-code 1
    ' || status=1
done
exit "$status"
