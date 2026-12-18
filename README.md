# FrameSurfer

FrameSurfer is a self-hosted Django app for Samsung Frame TVs. The 0.5.0 release candidate supports manual and scheduled transfers from curated museums and Wikimedia Commons, with a persistent queue and authenticated photo history. See the [production plan](PRODUCTION_PLAN.md) and [TV diagnostic](PHASE1.md).

## Upgrade an existing installation

Stop the existing stack with `docker compose down` and back up its named volumes first. Keep the same Compose project name. Build and start as below, skipping account creation if you have an administrator. Migration preserves TV records and labels old photos unverified. It moves legacy credentials to restricted files under /keys/legacy and verifies their contents before removing the database column. Retain protected backups for rollback. For Phase 2 TVs, edit each old TV and select Wikimedia Commons. Legacy services are disabled.

**Before upgrading**, check local retention. The worker starts cleanup on startup even when rotation is off. Defaults are 30 days and 1 GiB for managed JPEGs. Adjust PHOTO_MAX_DAYS and PHOTO_MAX_BYTES in .env before starting if you need longer retention. Keep a backup of photos you want to preserve.

## Start on a Docker host

Install Docker with Compose v2. Run these commands from the repository root.

```sh
docker compose build web proxy
docker compose up -d --no-build --wait
docker compose exec web python manage.py createsuperuser
docker compose cp proxy:/data/caddy/pki/authorities/local/root.crt framesurfer-ca.crt
```

Use a unique password. There is no default account. By default only this host can reach https://localhost:8443. Caddy issues certificates from a private local CA. Trust the exported public certificate on the devices you control before signing in. Verify its fingerprint over a trusted channel before transferring it. Keep the CA private key in the certs volume. The public certificate can also be used for a scoped check without changing system trust.

```sh
curl --cacert framesurfer-ca.crt https://localhost:8443/health/
```

## Access from the home network

Copy .env.example to .env before startup. Set BIND_IP to the Docker host's reserved LAN IPv4 address and FRAME_HOST to the same address or a local DNS name resolving to it. Use the Docker host here, not the TV. Set HTTPS_PORT to an unused TCP port. For example, with both addresses set to 192.168.1.20 and port 8443, visit https://192.168.1.20:8443. Apply changes with the startup commands above. Create the administrator only once.

For example, allow TCP 8443 from 192.168.1.0/24 to 192.168.1.20 and deny other inbound sources at the Docker-aware host firewall or router ACL. Only Caddy should receive inbound connections. Keep its local CA files persistent. Restrict the published port to trusted LAN devices. Do not forward it from the internet. Caddy overwrites the HTTPS and client IP headers. Keep the backend network private and never publish Gunicorn directly. HSTS lasts one hour for this host. Subdomain enforcement and public preload are intentionally excluded from deploy checks for local hosts.

## Send a photo

1. Confirm TV_NETWORKS in .env covers the TV's reserved IPv4 address. The default is 192.168.1.0/24. Use comma-separated private LAN subnets. The network address, first host and broadcast address are reserved. Keep routers and other infrastructure out of the allowed range or restrict worker egress at the host firewall.
2. Sign in, choose **Add a new TV** or **Edit TV**, and select Wikimedia Commons. No API key is needed. Use the TV's LAN IP and start with no matte. Enter up to five comma-separated topics, leave blank for random landscape searches, or enter Earthrise for the tested sample. Search results can include paintings. Search availability and qualifying results vary.
3. Put the TV in Art Mode, click **Send Photo Now** and approve FrameSurfer on the TV if prompted. The worker needs outbound HTTPS and LAN access to the TV on TCP 8002 and its negotiated upload port. Use a trusted LAN because the Samsung SDK skips certificate verification.
4. The TV page refreshes while the transfer runs. New uploads require a new personal artwork ID, matching upload date, and a close visual match between the JPEG and TV preview. Confirmation then requires two consecutive matching selection reports. Each successful upload adds a library item and leaves the selection in place. Photos shows a protected local copy, source, creator and license.

**Recovery.** A failed pre-upload check is safe to retry. Resume selection reuses a known TV content ID. When the upload result is unknown, inspect the TV library before acknowledging. Acknowledging clears the block without sending another photo. After a worker interruption allow up to three minutes for the lease to expire. The worker retries transient pre-upload failures up to three times, waiting 30, 60 and 120 seconds plus jitter. A Commons Retry-After deadline can extend these waits for all TVs using that provider.

## Curated museums

On **Edit TV**, choose **Curated museums**, check one or more collections, then save. Existing TVs keep their settings. Browse the 21 works under **Photo services**. Choose Italian Renaissance, Dutch Golden Age, Claude Monet, Vincent van Gogh or Hudson River School. No key is required. Test manually in Art Mode or use the existing schedule.

The worker checks each selected museum record for public-domain or CC0 status and validates the image host. It fits the full composition inside a 3840 × 2160 JPEG with black padding as needed. It favors unseen works, then older selections. Unavailable works never trigger a general search. See the [photo service roadmap](PHOTO_SERVICES.md) for source details and expansion plans.

**Commons source policy.** The worker checks Commons rights metadata for public domain or CC0, a non-copyrighted flag, empty restrictions and creator information. It accepts only bounded JPEG downloads from the Wikimedia upload host. Metadata is supplied by Commons contributors. Review the source page before reuse outside your home.

## Manage photos

Open **Photos** and choose **Import from TV** while the TV is in Art Mode. Repeat after changing the library outside FrameSurfer. Each personal artwork appears once even when Samsung includes it in multiple categories. Imports store previews and metadata, not full-resolution backups. Last selected reflects the latest observation.

- **Set on TV** reuses a verified library item. **Upload and set** checks earlier receipts for the local JPEG and reuses a matching TV preview. While an upload is unconfirmed, clicking the same photo rechecks its existing TV ID without sending bytes. Other uploads wait for review. After acknowledgement, a fresh upload is possible if no receipt matches. Both actions work in the Art menu or while displaying artwork. Verification checks the TV ID, upload timestamp, reported dimensions when available and thumbnail. An upload with no receipt still requires review before retrying. If the TV thumbnail differs from a historical download, they appear separately.
- **Delete…** requires explicit confirmation. Select another artwork first if the target is currently displayed. FrameSurfer verifies the TV identity, upload date and preview, then checks for remote removal before deleting the local file and catalog record. Imported personal photos are permanently removed from the TV too.
- For **Local download**, open **Delete…**, check the confirmation box and choose **Delete local download**. This removes the file and catalog entry without contacting the TV. Finish or resolve any pending transfer for that photo first.
- TV import and delete work in the Art menu or while displaying artwork. An unresolved upload blocks deletion of that specific photo. Other photos can still be imported or deleted. A thumbnail mismatch blocks selection. Automatic rotations can change a manual selection at the next deadline.

## Automatic rotation

Choose **Rotation settings** beside a TV. Enable rotation and set an interval between 5 minutes and 7 days. Saving schedules the first change one interval ahead. Deadlines use elapsed UTC time, so daylight saving changes affect the displayed local hour. Set FRAME_TIME_ZONE to an IANA name such as America/New_York. Missed intervals collapse to one change. Pause cancels queued scheduled work. An upload already underway can finish.

Scheduled transfers run in Art Mode or when the TV explicitly reports standby or power off with its Art API still reachable. In standby, the worker verifies the upload and requests selection with display disabled. **Staged** means the display is unverified. Normal viewing, browsing the Art menu and uncertain states defer rotation. An unreachable TV gets bounded retries and another opportunity at its next interval. FrameSurfer sends no wake command. Manual sends still require Art Mode.

Commons favors sources outside the last ten confirmed photos and skips an immediate scheduled repeat. Use a topic with multiple results for rotation. Earthrise is a fixed test image.

The TV page shows the latest result and next due time. Pairing denial, invalid configuration, or unsafe cleanup pauses automation. Resolve the warning and re-enable rotation. A transfer awaiting review blocks further sends until resolved.

### Storage limits

- Local cleanup runs hourly and before saving new photos. It removes expired copies first, then the oldest copies until the byte limit is met. It retains source credits and protects active and unresolved transfers. Abandoned staging files are removed after an hour. Monitor disk space separately for SQLite, logs and backups.
- Saving rotation settings also applies a personal library item limit to manual sends. This counts Samsung MY_ entries, including personal photos, rather than measuring physical free space. The default is 50.
- TV deletion is off by default. If enabled, reaching the limit allows permanent removal of one older verified FrameSurfer upload (including staged uploads) before sending. It must have matching hardware identity, TV content ID and upload date. The current artwork is excluded. Scheduled cleanup waits for Art Mode. Only uploads recorded with cleanup enabled carry the required identity. If the TV omits required metadata or exceeds the limit, manage its storage manually. Avoid changing the TV library during cleanup.

## Operations

- The one-shot init service creates a random Django key on a fresh install, checks settings and migrates SQLite. The web service mounts the key read-only and runs Gunicorn as UID 10001. Only Caddy publishes a port. One worker shares the SQLite volume and stores private TV tokens under /data/tokens. Run one worker on one host.
- Inspect startup with `docker compose ps -a` and `docker compose logs --tail 100 init web worker proxy`. An exited init with status 0 is expected.
- Five failed attempts trigger a one-hour lockout by username or client IP. An operator can clear the counters with `docker compose exec web python manage.py axes_reset`.
- Stop with `docker compose down`. Preserve the data, keys, certs and config volumes. Back them up together while stopped and protect the backups. Keep SQLite on local storage. Existing source-tree databases and pairing tokens are not imported automatically. Legacy records may contain plaintext secrets.
- Before upgrades, back up the volumes and record the current revision. Stop services, rebuild and repeat startup. To roll back, restore the previous revision and matching volume backups before starting.
- Run `python3 tests/compose_smoke.py` on a Docker host for a disposable clean install, migrations, tests, HTTPS login and session persistence check. It uses localhost port 18443 by default and removes its own test volumes. Override TEST_PORT if needed.

## Health and troubleshooting

- `GET /health/` checks database access. A 503 indicates a database problem. The TV and Commons are intentionally excluded. Compose also checks the worker heartbeat. A missing or more than three-minute-old marker indicates a stalled worker.
- The TV page shows the last successful artwork selection separately from later imports and failures. Job logs are JSON lines with UTC timestamps, job ID, TV ID, action, stage and attempt. Use `docker compose logs --no-log-prefix --since 1h worker` to inspect them.
- If pairing is denied, check the TV's device permissions, return to Art Mode, and allow FrameSurfer. Keep the reserved address stable. Do not share pairing tokens or the private backup.
- For a stale catalog, import from the TV again. When the current artwork is protected, select another photo before deleting it. If the selection changed outside FrameSurfer, refresh the catalog first.
- The tested physical model is Samsung QN65LS03AAFXZA with Art API 2.03. The owner confirmed manual upload, selection and deletion. Firmware version and other TV models remain unverified. TLS certificate verification for Samsung is disabled by the SDK. Keep the worker on a trusted network.

## Backup, restore and rollback

Run these commands from the checkout with the same Compose project and image tags as the running installation. The backup directory must be new. Stop services and ensure there are no pending transfers first.

```sh
docker compose down
python3 tools/recovery.py backup "$HOME/framesurfer-before-upgrade"
docker compose up -d --no-build --wait
```

Store data.tar.gz and private.tar.gz separately on encrypted storage. The private archive contains Django keys, TV tokens and Caddy's CA material. The data archive includes SQLite, session records and photos. Neither archive is encrypted by the script. Protect sha256.json and keep the matching .env, source revision and app/proxy image digests separately. Verify the backups came from a trusted source.

Restore into a **new project** with empty volumes. Keep the old installation stopped. Ensure the image tags and .env match the backup. Review scheduled jobs before allowing the restored worker to reach real devices.

```sh
export COMPOSE_PROJECT_NAME=framesurfer-restored
docker compose create --no-build
python3 tools/recovery.py restore "$HOME/framesurfer-before-upgrade"
docker compose up -d --no-build --wait
```

The script checks both digests and refuses existing files. For rollback use the pre-upgrade snapshot with the corresponding previous images and Compose configuration. Verify TLS trust, login, history and pairing before retiring the previous volumes. See [release qualification](RELEASE.md) for the rehearsal and real-TV gate.
