"""Exercise the real HTTPS boundary in a disposable Compose project."""
import http.cookiejar
import os
import secrets
import ssl
import subprocess
import time
import tempfile
import urllib.parse
import urllib.request

project = "framesurfer-check-" + secrets.token_hex(5)
port = os.environ.get("TEST_PORT", "18443")
env = dict(os.environ, FRAMESURFER_IMAGE=os.environ.get("TEST_IMAGE", "framesurfer:smoke"),
           FRAMESURFER_PROXY_IMAGE=os.environ.get("TEST_IMAGE", "framesurfer:smoke") + "-proxy",
           FRAME_HOST="localhost", BIND_IP="127.0.0.1", HTTPS_PORT=port)
base = f"https://localhost:{port}"


def compose(*args: str, **kwargs: object) -> subprocess.CompletedProcess:
    """Run Compose against this isolated test project."""
    return subprocess.run(["docker", "compose", "-p", project, *args],
                          env=env, check=True, text=True, **kwargs)


def web(*args: str, **kwargs: object) -> subprocess.CompletedProcess:
    """Run a Django command inside the test web container."""
    return compose("exec", "-T", "web", "python", "manage.py", *args, **kwargs)


def wait_for_proxy() -> str:
    """Wait for the local certificate authority to become available."""
    with tempfile.TemporaryDirectory() as folder:
        filename = os.path.join(folder, "root.crt")
        for _ in range(30):
            result = subprocess.run(["docker", "compose", "-p", project, "cp",
                                     "proxy:/data/caddy/pki/authorities/local/root.crt", filename],
                                    env=env, capture_output=True)
            if result.returncode == 0:
                with open(filename) as cert:
                    return cert.read()
            time.sleep(1)
    raise RuntimeError("Caddy CA unavailable")


try:
    compose("build", "web", "proxy")
    compose("up", "-d", "--no-build", "--wait", "--wait-timeout", "90")
    with open("tests/legacy_upgrade.py") as migration:
        compose("exec", "-T", "web", "python", "-", input=migration.read())
    web("makemigrations", "--dry-run", "--check")
    web("test", "surfer.test_probe", "surfer.test_security", "surfer.test_transfers", "surfer.test_rotation", "surfer.test_museums", "surfer.test_catalog", "surfer.test_operations")
    password = secrets.token_urlsafe(32)
    web("shell", "-c", "import sys; from django.contrib.auth import get_user_model; "
        "get_user_model().objects.create_superuser('smoke', password=sys.stdin.read())",
        input=password)
    context = ssl.create_default_context(cadata=wait_for_proxy())
    cookies = http.cookiejar.CookieJar()
    browser = urllib.request.build_opener(urllib.request.HTTPSHandler(context=context),
                                         urllib.request.HTTPCookieProcessor(cookies))

    def get(path: str) -> object:
        """Request an HTTPS path with the test session."""
        return browser.open(base + path, timeout=10)

    assert b"body" in get("/static/surfer/app.css").read()
    login = get("/surfer/tv/")
    assert login.url.startswith(base + "/login/")
    assert b"Administrator sign in" in login.read()
    csrf = next(c.value for c in cookies if c.name == "csrftoken")
    form = urllib.parse.urlencode(dict(username="smoke", password=password,
                                      csrfmiddlewaretoken=csrf)).encode()
    request = urllib.request.Request(base + "/login/", form, {"Origin": base})
    assert b"TV List" in browser.open(request, timeout=10).read()
    # A missing address fails form validation before any LAN connection.
    compose("stop", "worker")
    web("shell", "-c", """
from datetime import timedelta
from django.utils.timezone import now
from surfer.models import FrameTV, Provider, Rotation
tv = FrameTV.objects.create(name="Offline fixture", api_service=Provider.objects.get(kind="commons"))
Rotation.objects.create(tv=tv, enabled=True, next_run=now() - timedelta(days=7))
""")
    compose("up", "-d", "--force-recreate", "--no-build", "--wait", "--wait-timeout", "90")
    assert b"TV List" in get("/surfer/tv/").read()
    web("shell", "-c", """
import time
from surfer.models import Transfer
for attempt in range(15):
    if Transfer.objects.filter(stage="failed", scheduled=True).exists():
        break
    time.sleep(1)
assert Transfer.objects.count() == 1
assert not Transfer.objects.get().tv.rotation.enabled
""")
    assert b"Worker online" in get("/surfer/tv/").read()
    assert b"ok" == get("/health/").read()
    logs = compose("logs", "--no-log-prefix", "worker", capture_output=True).stdout
    assert '"event": "transfer_stage"' in logs and '"tv_id":' in logs
    print("HTTPS, session persistence and worker restart passed.")
    web("shell", "-c", """
from pathlib import Path
folder = Path("/data/tokens")
folder.mkdir(exist_ok=True)
(folder / "test.token").write_text("fixture")
""")
    with tempfile.TemporaryDirectory() as directory:
        snapshot = directory + "/snapshot"
        compose("down")
        subprocess.run(["python3", "tools/recovery.py", "backup", snapshot],
                       env=dict(env, COMPOSE_PROJECT_NAME=project), check=True)
        compose("down", "--volumes")
        project += "-restore"
        compose("create", "--no-build")
        subprocess.run(["python3", "tools/recovery.py", "restore", snapshot],
                       env=dict(env, COMPOSE_PROJECT_NAME=project), check=True)
        compose("up", "-d", "--no-build", "--wait", "--wait-timeout", "90")
        assert b"Offline fixture" in get("/surfer/tv/").read()
        web("shell", "-c", "from pathlib import Path; assert Path('/data/tokens/test.token').read_text() == 'fixture'")
        print("Fresh-volume restore with TLS, login, database and pairing fixture passed.")
finally:
    compose("down", "--volumes")
