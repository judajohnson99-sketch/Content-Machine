"""Thin adapter for the owner's media library (architecture plan §1).

No business logic: scripts.media owns the catalog, scripts.ownermedia owns
what "selectable" means and scripts.project owns writing a selection onto a
production. This module only calls them.
"""
import os
import tempfile
from pathlib import Path

import scripts.media as media
import scripts.ownermedia as ownermedia
import scripts.project as project
import scripts.media_sync as media_sync
import scripts.discovery as discovery
import scripts.media_intelligence as media_intelligence


def browse(query="", kind=None):
    return ownermedia.browse(query=query, kind=kind)


def describe(identity):
    """One catalog entry, or None if the catalog has no such asset."""
    asset = media.load()["assets"].get(identity)
    return ownermedia.describe(asset) if asset else None


def annotate(identity, *, description, source, tags=(), origin="owner", rights=None):
    return ownermedia.annotate(identity, description=description, source=source,
                               tags=tags, origin=origin, rights=rights)


class UploadError(ValueError):
    """The upload was refused (type, size, unreadable media)."""


def max_upload_bytes():
    """Per-file cap, CM_MAX_UPLOAD_MB (default 1024). A phone clip is large."""
    try:
        return int(float(os.environ.get("CM_MAX_UPLOAD_MB", "1024")) * 1024 * 1024)
    except ValueError:
        return 1024 * 1024 * 1024


def upload(uploaded, actor):
    """Stage an uploaded file next to the library and register it.

    Streams to a temp file inside the library directory (so the final move is
    a same-filesystem rename), enforces the size cap while reading rather than
    trusting the declared size, and always removes whatever is left of the
    staged file. The result carries no rights: see media.register_upload.
    """
    catalog_dir = Path(media.DEFAULT_CATALOG).parent
    staging = catalog_dir / "uploads-tmp"
    staging.mkdir(parents=True, exist_ok=True)
    limit = max_upload_bytes()
    name = Path(getattr(uploaded, "name", "") or "").name
    suffix = Path(name).suffix.lower()
    if suffix not in media.UPLOAD_KINDS:
        raise UploadError(f"Unsupported upload type '{suffix or name}'; "
                          f"send one of: {', '.join(sorted(media.UPLOAD_KINDS))}")
    fd, tmp_name = tempfile.mkstemp(dir=staging, suffix=suffix)
    tmp = Path(tmp_name)
    try:
        written = 0
        with os.fdopen(fd, "wb") as out:
            for chunk in uploaded.chunks():
                written += len(chunk)
                if written > limit:
                    raise UploadError(f"File is larger than the {limit // (1024 * 1024)} MB limit")
                out.write(chunk)
        if written == 0:
            raise UploadError("The uploaded file is empty")
        try:
            asset, created = media.register_upload(tmp, original_name=name, actor=actor,
                                                  catalog=media.DEFAULT_CATALOG)
        except media.MediaError as e:
            raise UploadError(str(e)) from e
        return {"asset": ownermedia.describe(asset), "created": created}
    finally:
        tmp.unlink(missing_ok=True)


def scan(path):
    """Inspect a folder or file of the owner's originals into the catalog."""
    return media.scan(path)


def resolve_file(identity):
    """The local path of an asset's bytes, for previewing it in the browser.

    scripts.media.resolve() is the rule: it serves an intact source whose
    bytes still hash to the asset's identity, and refuses anything missing,
    changed or on another host.
    """
    asset = media.load()["assets"].get(identity)
    if asset is None:
        raise media.MediaError(f"unknown asset: {identity}")
    try:
        return Path(media.resolve(asset))
    except media.MediaError:
        preview = asset.get("preview") or {}
        if isinstance(preview, dict) and preview.get("path"):
            path = Path(preview["path"]).resolve()
            directory = (media.DEFAULT_CATALOG.parent / "previews").resolve()
            if (path.is_relative_to(directory) and path.is_file()
                    and path.stem == identity and media.digest(path) == preview.get("sha256")):
                return path
        raise


def connections():
    return {"sources": media_sync.sources(), "transfers": media_sync.transfers(),
            "visual_analysis_available": media_intelligence.available(),
            "audio_analysis_available": media_intelligence.audio_available()}


def analyze(identity):
    return media_intelligence.analyze(identity)


def retrieve(identity, mode="source"):
    return media_sync.request_transfer(identity, mode)


def discover(query, kind="image"):
    return discovery.search(query, kind)


def import_discovered(identity, kind="image"):
    return ownermedia.describe(discovery.import_asset(identity, kind))


def selection(video_id):
    return project.owner_media_view(video_id)


def suggest(video_id, role):
    try:
        return project.suggest_owner_media(video_id, role)
    except project.ProjectError as exc:
        raise media.MediaError(str(exc)) from exc


def select(video_id, assignments, actor):
    return project.set_owner_media(video_id, assignments, actor)
