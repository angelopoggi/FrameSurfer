# FrameSurfer production plan

The first release should let a household administrator pair a Samsung Frame, choose topics from a free photo service, send one photo now, and enable unattended rotation. Success means the TV displays the selected artwork and rotation survives host reboots without interrupting normal viewing.

## What exists

| Evidence | Consequence |
|---|---|
| README.md and main.py import missing src modules. Django routes live under /surfer/. | Replace the old quickstart and retire the duplicate entry point. |
| surfer/views.py calls UnSplash.fetch_random synchronously. It returns no path. Nothing calls FrameSurfer.send_to_tv or set_picture. | The web action stops at download. There is no scheduler or record of TV content IDs. |
| surfer/api_utils.py ignores configured topics and service URL, lacks timeouts and download status checks, inserts history before finishing the file, and resizes to 3830×2100. | Failed downloads can look successful. The output differs from the intended 3840×2160. |
| surfer/models.py permits missing addresses, stores plaintext credentials and cascades provider deletion to TVs. Display names become directory paths. The gallery uses remote URLs. | Protect existing configuration, isolate files by generated IDs and distinguish historical downloads from confirmed displays. |
| Django settings contain a committed key, debug enabled and project-local SQLite. Views lack login checks. base.html loads CDN scripts. | The current application is unsuitable for unattended LAN deployment. |
| Lockfile pins Django 5.0.4. tests.py is empty. No Docker or CI configuration exists. | Establish a reproducible baseline before extending behavior. |

Paths for Django modules are relative to framesurfer/. This assessment is static. Poetry validated the lock with metadata warnings. The local Python lacked Django, so runtime and hardware behavior remain unverified.

## Proposed deployment

Build one versioned image with two long-running Compose services. Run Gunicorn with Django WSGI and WhiteNoise for collected static assets in web. Run a Django management command in worker for scheduling and transfers. A one-shot init service runs migrations before either starts. This keeps slow network calls outside web requests and avoids duplicate schedulers across web processes.

Target a single Docker host with local persistent storage. Share /data for SQLite, staging and managed photos. Use short transactions, a busy timeout and one worker. Keep network calls outside transactions. Avoid network filesystems for SQLite. Reconsider PostgreSQL if concurrent writes cause sustained contention. No broker is needed for this scale.

Use bridge networking with outbound access to provider HTTPS and the configured TV. Start with reserved TV IPs and verify actual ports and connection direction during pairing. Publish only the web endpoint to a trusted TLS reverse proxy. Document a loopback binding for a host proxy and an internal network for a container proxy. Keep the UI off the public internet.

## Implementation sequence

### 1. Resolve external dependencies first

- Check the [Unsplash API guidelines](https://help.unsplash.com/en/articles/2511245-unsplash-api-guidelines). Hotlinking, attribution, download reporting and restrictions on wallpaper apps make automatic offline TV display uncertain. Obtain confirmation covering this use before enabling it. In parallel evaluate Wikimedia Commons with an initial allowlist of verified public-domain or CC0 photos. Check API usage rules, source metadata and rights per file. Skip uncertain results.
- Build a small management command using the existing Samsung wrapper and an owner-provided JPEG. Test pairing, token reuse after restart, Art Mode detection, upload, returned ID, selection and current artwork readback. Record TV model, firmware, library version, required network rules and supported mattes. Check behavior when watching TV and when unreachable.
- **Exit** — document one viable free service and demonstrate a real display change from a bridged container. Develop against fakes while awaiting hardware. Keep provider and hardware gates open until verified.

### 2. Establish a secure runnable baseline

- Upgrade to a patched supported Django LTS and compatible Python, refresh the lock, remove unused dependencies and test samsungtvws compatibility. Follow the [Django deployment checklist](https://docs.djangoproject.com/en/5.2/howto/deployment/checklist/).
- Rotate the committed key. Load required secrets from mounted files, fail closed on missing configuration, disable debug and set explicit hosts and trusted origins. Use secure cookies and trust forwarded HTTPS headers only from the configured proxy. Bundle UI assets locally.
- Require administrator login for configuration, history, media and actions. Retain CSRF, enforce POST for changes and rate-limit login. Bootstrap the first admin through an interactive Compose command. Never ship default credentials.
- Add a multi-stage Dockerfile, .dockerignore, Compose file and example configuration. Exclude secrets, databases and photos from builds. Run non-root with writable /data and temporary space, drop unnecessary capabilities, set restart policies and handle termination.
- **Exit** — CI builds a clean image, migrates an empty volume, runs Django checks including check --deploy and verifies login, rejected anonymous actions, static assets and restart persistence.

### 3. Build one durable manual transfer

- Migrate UnsplashModel to typed provider configuration. Use fixed service endpoints and secret references. Move existing credentials to protected storage with a verified migration before clearing plaintext. Protect referenced providers from deletion. Store pairing tokens per TV with restricted permissions. Keep secrets out of responses, logs and image layers.
- Require an address within configured household subnets, restrict TV ports and reject loopback, multicast and infrastructure endpoints. Validate topics and matte settings. Flag invalid legacy rows for repair. Preserve existing photos as unverified history.
- Introduce a provider interface returning source ID, image URL, creator, rights, attribution and any reporting hook. Implement the approved provider. Validate HTTPS destinations and redirects, limit bytes and decoded pixels, enforce timeouts and check responses. Normalize EXIF orientation, convert to RGB and crop to 3840×2160 JPEG by default. Write temporary files under generated IDs and rename atomically. Record completed files only after validation.
- Replace the download POST with a queued job. Enforce one active job per TV in the database. Store stage, attempts, lease expiry, timestamps, photo reference, TV content ID and sanitized errors. Show progress on the TV page and expose a protected history view with credits.
- Check readiness before downloading and again before selection. Defer outside Art Mode by default. Persist the upload ID before selecting. Verify displayed artwork where supported and label unconfirmed results accurately. Resume selection with the stored ID. If upload completion is ambiguous, reconcile against TV inventory or require review before retrying.
- **Exit** — one click displays a provider photo on the test TV. Duplicate clicks, corrupt files, pairing denial and worker termination after upload produce recoverable states without blind re-upload.

### 4. Enable unattended rotation

- Add per-TV enable, pause, interval, next run and last result. Default scheduling off. Use UTC deadlines and local display time. Route scheduled and manual requests through the same job logic. Coalesce missed intervals into one run and reclaim expired leases.
- Bound retries with exponential backoff and jitter, honor provider retry headers, pause invalid credentials and surface pairing failures. Defer offline TVs without blocking other devices indefinitely. Avoid recent repeats.
- Cap local storage by age and bytes, clean abandoned staging files and protect in-flight files. Track TV capacity. Offer opt-in pruning only for confirmed app uploads on the same paired device, excluding current artwork. Stop and warn when safe cleanup is impossible.
- **Exit** — test two simulated TVs, outages, quota exhaustion, full storage, daylight saving changes and a reboot. Verify no backlog burst, unexpected power changes or deletion of personal artwork.

### 5. Qualify and release

- Add structured logs by job and TV ID, minimal web health checks, worker heartbeat and visible last success. Provider or TV outages should affect job status without triggering restart loops.
- Run unit tests with fake provider and Samsung clients, migration tests from the existing schema, and Compose integration tests with persistent volumes. Include access control, path traversal, secret redaction and interrupted writes. Scan locked dependencies and images. Build and smoke-test amd64 and arm64 before advertising both.
- Replace README instructions with setup, proxy and firewall examples, pairing, provider credentials, rotation, supported devices and troubleshooting. Document backup of stopped services' /data plus separately secured secrets. Rehearse restore on a fresh host and rollback using the previous image and matching pre-upgrade backup.
- **Release gate** — a fresh install completes setup from the README, passes a 48-hour real-TV rotation test including container recreation and network loss, preserves pairing and history, respects normal viewing and stays within configured storage limits. Publish tagged images with tested compatibility and known limitations.

Defer automatic discovery, additional providers and multi-host deployment until the first end-to-end release is reliable.
