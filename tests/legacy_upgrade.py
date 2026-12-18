"""Run inside an isolated container with a temporary DB and temporary key."""
from pathlib import Path
import os
import secrets
from tempfile import TemporaryDirectory

import django

with TemporaryDirectory() as tmp:
    key = Path(tmp) / "django"
    key.write_text(secrets.token_urlsafe(64))
    os.environ.update(DATA_DIR=tmp, SECRET_KEY_FILE=str(key),
                      DJANGO_SETTINGS_MODULE="framesurfer.settings")
    django.setup()
    from django.db import connection
    from django.db.migrations.executor import MigrationExecutor

    assert Path(connection.settings_dict["NAME"]).parent == Path(tmp)
    initial = [("surfer", "0003_alter_frametv_topics")]
    executor = MigrationExecutor(connection)
    executor.migrate(initial)
    old = executor.loader.project_state(initial).apps
    token = secrets.token_urlsafe()
    source = old.get_model("surfer", "UnsplashModel").objects.create(
        name="Old service", url="https://example.org", oauth_token=token)
    tv = old.get_model("surfer", "FrameTV").objects.create(name="Original TV", api_service=source)
    old.get_model("surfer", "PhotoModel").objects.create(name="Legacy image", tv=tv)
    executor = MigrationExecutor(connection)
    executor.migrate(executor.loader.graph.leaf_nodes())

    from surfer.models import FrameTV, Provider
    upgraded = FrameTV.objects.get(pk=tv.pk)
    assert upgraded.api_service.kind == "legacy"
    assert upgraded.photos.get().name == "Legacy image"
    assert not upgraded.photos.get().image
    assert Provider.objects.filter(kind="commons").count() == 1
    protected = Path(tmp) / "legacy" / upgraded.api_service.secret_ref
    assert protected.read_text() == token and protected.stat().st_mode & 0o077 == 0
    assert "oauth_token" not in [field.name for field in Provider._meta.fields]
    print("Legacy configuration, credentials and history migrated.")
