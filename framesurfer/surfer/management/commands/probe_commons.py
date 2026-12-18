"""Evaluate one fixed Commons file without storing it or contacting a TV."""
from io import BytesIO
from urllib.parse import urlsplit

import requests
from django.core.management.base import BaseCommand, CommandError
from PIL import Image


class Command(BaseCommand):
    help = "Check Commons rights metadata and decode the Earthrise sample in memory."

    def handle(self, **options):
        with requests.Session() as session:
            session.headers["User-Agent"] = "FrameSurfer/0.1 (local integration test)"
            response = session.get("https://commons.wikimedia.org/w/api.php", params={
                "action": "query", "titles": "File:Earthrise.jpg", "prop": "imageinfo",
                "iiprop": "url|extmetadata", "format": "json",
            }, timeout=15)
            response.raise_for_status()
            page, = response.json()["query"]["pages"].values()
            info = page["imageinfo"][0]
            metadata = info["extmetadata"]
            for key, expected in (("LicenseShortName", "Public domain"),
                                  ("Copyrighted", "False"), ("Restrictions", "")):
                if metadata.get(key, {}).get("value") != expected:
                    raise CommandError(f"Review {key} before downloading.")
            url = urlsplit(info["url"])
            if (url.scheme, url.netloc) != ("https", "upload.wikimedia.org"):
                raise CommandError("Unexpected image host.")
            with session.get(info["url"], stream=True, allow_redirects=False,
                             timeout=20) as download:
                if download.status_code != 200:
                    raise CommandError(f"Image response HTTP {download.status_code}")
                buffer = BytesIO()
                for chunk in download.iter_content(65536):
                    if buffer.tell() + len(chunk) > 20_000_000:
                        raise CommandError("Image too large.")
                    buffer.write(chunk)
                with Image.open(buffer, formats=["JPEG"]) as image:
                    if image.width * image.height > 40_000_000:
                        raise CommandError("Too many pixels.")
                    image.load()
                    self.stdout.write(f"{page['title']} public domain JPEG {image.size}")
