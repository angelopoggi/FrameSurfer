"""Reviewed works with per-object rights and image origin checks."""
from dataclasses import dataclass
import json
from urllib.parse import urlsplit

import requests
from PIL import UnidentifiedImageError

from .commons import Busy, TransferError, fetch, store_image
from .models import FrameTV, PhotoModel


@dataclass(frozen=True)
class Work:
    """Bind a reviewed catalog entry to its institutional identifier."""

    museum: str
    number: int
    artist: str
    title: str
    accession: str = ""

    @property
    def source_id(self) -> str:
        """Namespace identifiers across institutions."""
        return f"{self.museum}:{self.number}"

    @property
    def url(self) -> str:
        """Link to the collection page for attribution."""
        return {
            "met": f"https://www.metmuseum.org/art/collection/search/{self.number}",
            "cma": f"https://www.clevelandart.org/art/{self.accession}",
            "rijks": f"https://www.rijksmuseum.nl/en/collection/{self.accession}",
        }[self.museum]


NAMES = {"met": "The Metropolitan Museum of Art", "cma": "Cleveland Museum of Art",
         "rijks": "Rijksmuseum"}
COLLECTIONS = {
    "renaissance": ("Italian Renaissance", (
        Work("met", 435729, "Sandro Botticelli", "Three Miracles of Saint Zenobius"),
        Work("cma", 144966, "Sandro Botticelli", "Virgin and Child with the Young Saint John the Baptist", "1970.160"),
        Work("met", 435641, "Giovanni Bellini", "Madonna and Child"),
        Work("met", 435705, "Bonifacio de’ Pitati", "The Legend of the Infant Servius"),
        Work("met", 435728, "Sandro Botticelli", "The Last Communion of Saint Jerome"),
    )),
    "dutch": ("Dutch Golden Age", (
        Work("rijks", 200107928, "Rembrandt", "The Night Watch", "SK-C-5"),
        Work("rijks", 200108369, "Johannes Vermeer", "The Milkmaid", "SK-A-2344"),
        Work("rijks", 200107952, "Rembrandt", "Self-Portrait as the Apostle Paul", "SK-A-4050"),
        Work("rijks", 200108371, "Johannes Vermeer", "The Little Street", "SK-A-2860"),
    )),
    "monet": ("Claude Monet", (
        Work("cma", 136510, "Claude Monet", "Water Lilies (Agapanthus)", "1960.81"),
        Work("cma", 125234, "Claude Monet", "Low Tide at Pourville, near Dieppe", "1947.196"),
        Work("cma", 95272, "Claude Monet", "Gardener’s House at Antibes", "1916.1044"),
    )),
    "vangogh": ("Vincent van Gogh", (
        Work("met", 436535, "Vincent van Gogh", "Wheat Field with Cypresses"),
        Work("cma", 125249, "Vincent van Gogh", "The Large Plane Trees", "1947.209"),
        Work("rijks", 200109794, "Vincent van Gogh", "Self-Portrait", "SK-A-3262"),
        Work("met", 436536, "Vincent van Gogh", "Women Picking Olives"),
        Work("cma", 135299, "Vincent van Gogh", "Adeline Ravoux", "1958.31"),
        Work("met", 436528, "Vincent van Gogh", "Irises"),
    )),
    "hudson": ("Hudson River School", (
        Work("met", 10497, "Thomas Cole", "View from Mount Holyoke (The Oxbow)"),
        Work("met", 10786, "Asher Brown Durand", "The Beeches"),
        Work("cma", 136911, "Thomas Cole", "View of Florence", "1961.39"),
    )),
}


def image_source(session: requests.Session, work: Work) -> tuple[str, str]:
    """Check identity, rights and exact image host before downloading."""
    number = work.number
    if work.museum == "met":
        endpoint = f"https://collectionapi.metmuseum.org/public/collection/v1/objects/{number}"
        data = json.load(fetch(session, endpoint, 2_000_000))
        allowed = data["objectID"] == number and data["isPublicDomain"] is True
        url = data["primaryImage"]
        host = "images.metmuseum.org"
    elif work.museum == "cma":
        endpoint = f"https://openaccess-api.clevelandart.org/api/artworks/{number}"
        data = json.load(fetch(session, endpoint, 2_000_000))["data"]
        allowed = data["id"] == number and data["share_license_status"] == "CC0"
        url = data["images"]["print"]["url"]
        host = "openaccess-cdn.clevelandart.org"
    else:
        endpoint = f"https://id.rijksmuseum.nl/{number}"
        data = json.load(fetch(session, endpoint, 2_000_000,
                               headers={"Accept": "application/ld+json"}))
        image = data["subject_of"][0]["digitally_carried_by"][0]
        allowed = data["id"] == endpoint and any(
            ref.get("content") == "https://creativecommons.org/publicdomain/mark/1.0/"
            for ref in image["referred_to_by"])
        url = image["access_point"][0]["id"].replace("/full/max/", "/full/2400,/")
        host = "iiif.micr.io"
    if not allowed or not isinstance(url, str) or (urlsplit(url).scheme, urlsplit(url).netloc) != ("https", host):
        raise TransferError("Museum image or rights could not be verified.")
    return url, "CC0" if work.museum == "cma" else "Public domain"


def download(tv: FrameTV) -> PhotoModel:
    """Try selected works in least recently used order, respecting provider backoff."""
    works = [work for key, (_, group) in COLLECTIONS.items() if key in tv.collections
             for work in group]
    recent = list(tv.photos.filter(transfer__stage__in=["confirmed", "staged"]).order_by(
        "-downloaded_at").values_list("source_id", flat=True)[:50])
    works.sort(key=lambda w: recent.index(w.source_id) if w.source_id in recent else len(recent),
               reverse=True)
    unavailable = set()
    with requests.Session() as session:
        session.headers["User-Agent"] = "FrameSurfer/0.5 (https://github.com/angelopoggi/FrameSurfer)"
        for work in works:
            if work.source_id in recent[:1] or work.museum in unavailable:
                continue
            try:
                url, license_name = image_source(session, work)
                stream = fetch(session, url, 20_000_000)
            except Busy:
                raise
            except requests.RequestException:
                unavailable.add(work.museum)
                continue
            except (TransferError, KeyError, IndexError, TypeError, ValueError, AttributeError):
                continue
            metadata = dict(source_id=work.source_id, name=work.title, url=work.url,
                            creator=f"{work.artist} · {NAMES[work.museum]}", license=license_name)
            try:
                return store_image(stream, tv, metadata, preserve=True)
            except (UnidentifiedImageError, TransferError):
                continue
    if unavailable:
        raise requests.ConnectionError()
    raise TransferError("No other verified work available. Try another museum collection.")
