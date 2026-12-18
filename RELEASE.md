# Release qualification

## Candidate 0.5.0rc1

Use this checklist for a local candidate. Publishing remains a separate step after hardware qualification. Record the source revision and image IDs with each run. Use an isolated Docker host for failure injection.

### Automated checks

- Run `python3 tests/compose_smoke.py` from the root. It creates two disposable Compose projects, tests a clean install and legacy migration, restarts services with an overdue job and restores a snapshot on fresh volumes. It never needs a TV.
- Run `bash tools/scan.sh framesurfer:smoke framesurfer:smoke-proxy`. A nonzero result means scanner failure, a lockfile finding or a fixable high/critical runtime finding. Review the full report before promotion. Rebuild with `docker compose build --pull --no-cache web proxy` to refresh OS package indexes.
- Run `bash tests/rollback.sh PREVIOUS_APP CANDIDATE_APP CANDIDATE_PROXY` with local image tags. The rehearsal starts the previous build with a test account, backs it up, upgrades, changes the database, then restores the original state on empty volumes. It uses the previous worker's Django check in place of the newer heartbeat.
- The CI matrix runs the suite and scanners on both Linux architectures. Record whether local results used emulation. Never infer TV compatibility from mocked transfers.

### 48-hour real-TV gate

1. Record model, firmware, Art API version, initial artwork, library count, available storage, prior schedule, and local backup location. Check consent to change artwork. Use a reserved test address, verify available library slots and keep automatic deletion off.
2. Import the library and make a manual selection. Confirm the physical screen and the TV page agree. Review rotation settings before enabling a two-hour interval. Reserve at least 24 slots plus room for manual tests. Choose several landscape topics.
3. Record start time in UTC and inspect `docker compose ps` and `docker compose logs --since 2h worker` during the run. Confirm normal viewing remains uninterrupted. Check local storage, TV count, successful selections, duplicate avoidance and any pending review messages.
4. During the trial, recreate containers with `docker compose up -d --no-build --force-recreate --wait`. Verify login, pairing and history persist. Temporarily isolate only the test worker from its outbound network at a scheduled deadline, then reconnect it. Verify bounded retries, no duplicate uploads and no backlog burst. Do not disconnect a household router.
5. At 48 hours pause rotation. Record final counts and the last successful selection, review every unexpected outcome, and restore the previous schedule and artwork as agreed. No bulk deletions. A failed or incomplete trial keeps the release pending.

### Promotion

After passing all gates, obtain publication approval and use a clean tagged checkout. Build the app and proxy separately with Docker Buildx for linux/amd64 and linux/arm64. Test and scan the exact artifacts before promotion. Publish the immutable version tags to the approved registry and record manifest digests, supported models, known limitations and rollback instructions in release notes. Do not publish secrets, data volumes, local configuration or test records.

## Local qualification record, 2026-12-18

| Check | Result |
| --- | --- |
| ARM64 Docker Desktop | 52 Django tests passed. Legacy migration, login, worker restart and fresh-volume restore passed. |
| AMD64 on Docker Desktop emulation | 52 Django tests passed. Legacy migration, login, worker restart and fresh-volume restore passed. Native x86 hardware still needs independent qualification. |
| Rollback | Restored the pre-upgrade account data and local app image 508e1e2f in an isolated project. |
| Trivy | No lockfile findings. No fixable high or critical findings in either final app or proxy architecture. |
| Home installation | HTTPS and worker heartbeat verified with the local ARM64 candidate. Rotation remains off. |
| Pending | Real-TV 48-hour trial, independent host recovery and registry publication. |

The local worktree includes uncommitted changes. These are Docker image ID prefixes for the tested artifacts, not registry digests.

| Platform | Application | Caddy |
| --- | --- | --- |
| linux/arm64 | 7118f4a5d1a0 | 7cbc54795a1a |
| linux/amd64 | 2126d3979f8a | 85d0fb47b2aa |
