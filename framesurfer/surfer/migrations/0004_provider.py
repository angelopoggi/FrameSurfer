import os
from pathlib import Path

from django.db import migrations, models


def protect_credentials(apps, schema_editor):
    Provider = apps.get_model("surfer", "Provider")
    for source in Provider.objects.exclude(oauth_token=""):
        folder = Path(os.environ["SECRET_KEY_FILE"]).parent / "legacy"
        folder.mkdir(mode=0o700, exist_ok=True)
        path = folder / f"provider-{source.pk}"
        if not path.exists():
            with path.open("xb") as stream:
                path.chmod(0o600)
                stream.write(source.oauth_token.encode())
                stream.flush()
                os.fsync(stream.fileno())
        if path.read_bytes() != source.oauth_token.encode():
            raise RuntimeError("Legacy secret verification failed. Restore backup.")
        source.secret_ref = path.name
        source.save(update_fields=["secret_ref"])
    Provider.objects.create(name="Wikimedia Commons", kind="commons",
                            url="https://commons.wikimedia.org/")


class Migration(migrations.Migration):
    dependencies = [("surfer", "0003_alter_frametv_topics")]
    operations = [
        migrations.RenameModel("UnsplashModel", "Provider"),
        migrations.AddField("provider", "kind", models.CharField(default="legacy", max_length=16)),
        migrations.AddField("provider", "secret_ref", models.CharField(blank=True, max_length=64)),
        migrations.RunPython(protect_credentials),
        migrations.RemoveField("provider", "oauth_token"),
    ]
