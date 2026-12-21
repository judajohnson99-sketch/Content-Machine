#!/usr/bin/env python3
"""Project lifecycle for the Content Machine.

A project is a self-contained directory of everything one video needs:

    projects/<video-id>/
    ├── video_spec.json   render contract, consumed by scripts/render.py
    ├── metadata.json     editorial/content spec + pipeline status
    ├── images/           still images (hardlinked from source, not copied)
    ├── audio/            audio track
    ├── thumbnail/        thumbnail candidates
    ├── output/           rendered MP4 + publication package
    └── logs/             per-run logs

Commands:

    python3 scripts/project.py init <video-id> --images DIR --audio FILE
    python3 scripts/project.py validate <video-id>
    python3 scripts/project.py run <video-id>

`run` is the single orchestration entry point: validate -> render ->
thumbnails -> QC -> package -> READY_FOR_REVIEW.
"""
import argparse
import fcntl
import hashlib
import json
import logging
import math
import os
import re
import shutil
import subprocess
import sys
import tarfile
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import audio as audio_mod  # noqa: E402
import creative as creative_mod  # noqa: E402
import envfile  # noqa: E402
import generation  # noqa: E402
import goal as goal_mod  # noqa: E402
import kdenlive as kdenlive_mod  # noqa: E402
import make_visuals  # noqa: E402
import media as media_mod  # noqa: E402
import motion as motion_mod  # noqa: E402
import ownermedia as ownermedia_mod  # noqa: E402
import qc  # noqa: E402
import quality  # noqa: E402
import render  # noqa: E402
import research  # noqa: E402
import sound_design  # noqa: E402
import storyboard as storyboard_mod  # noqa: E402
import subject_research  # noqa: E402
import visual_assets as visual_assets_mod  # noqa: E402
import visual_direction  # noqa: E402
import youtube_intel  # noqa: E402
import creative_profile  # noqa: E402

logging.basicConfig(level=logging.INFO, format="[%(levelname)s] %(message)s")
log = logging.getLogger("project")

ROOT = Path(__file__).resolve().parent.parent
PROJECTS_DIR = ROOT / "projects"

SUPPORTED_AUDIO_EXTENSIONS = (".wav", ".mp3", ".m4a", ".aac", ".flac", ".ogg", ".opus")
SUPPORTED_IMAGE_EXTENSIONS = render.SUPPORTED_IMAGE_EXTENSIONS

SUBDIRS = ("images", "audio", "thumbnail", "output", "logs",
           ownermedia_mod.STAGED_DIRNAME)

# Thumbnail candidates are pulled from these points through the video.
THUMBNAIL_POSITIONS = (0.25, 0.5, 0.75)
# Upper bound on candidates when they are taken per distinct picture, so a
# fifty-scene board does not launch fifty ffmpeg seeks for a choice a human
# makes from a handful.
MAX_THUMBNAIL_CANDIDATES = 6

PLACEHOLDER_TITLE = "UNTITLED — set a title before publishing"


class ProjectError(Exception):
    """Raised with a list of human-readable problems.

    A single string is accepted as one problem. Joining it character by
    character - which is what ``"; ".join`` does to a str - produced
    unreadable API details and defeated the callers that route on the
    message ("no such project" became "n; o;  ; s; ..." and a 404 turned
    into a 400).
    """

    def __init__(self, problems):
        if isinstance(problems, str):
            problems = [problems]
        problems = list(problems)
        super().__init__("; ".join(problems))
        self.problems = problems


class ProjectBusyError(ProjectError):
    """Another mutating operation already holds this project's lock."""

    def __init__(self, video_id):
        super().__init__(
            [f"another operation is already in progress for {video_id}"])
        self.video_id = video_id


class ReviewDecisionError(ProjectError):
    """record_review_decision refused: stale digest, an unmet gate, or bad input."""

    def __init__(self, problems):
        if isinstance(problems, str):
            problems = [problems]
        super().__init__(problems)


@contextmanager
def project_lock(video_id):
    """The one concurrency primitive every mutating domain function uses.

    An OS-level file lock (fcntl.flock), not a Django/Postgres-only
    mechanism, so a CLI subprocess, a web request, and a background task all
    get the same protection for free regardless of which one is calling.
    Fails fast (never blocks) - a caller finding the project busy gets a
    clear error immediately rather than a request hanging behind a
    multi-minute render.
    """
    pdir = project_dir(video_id)
    pdir.mkdir(parents=True, exist_ok=True)
    lock_path = pdir / ".lock"
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ProjectBusyError(video_id)
        yield
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


@dataclass
class StageResult:
    """Uniform return value for every typed run_* domain function.

    `exit_code` preserves the CLI's existing 0/1/2 semantics byte-for-byte
    (a `cmd_X` shim just does `return run_X(...).exit_code`); `data` carries
    whatever a caller other than the CLI - a DRF view, a Celery task - needs
    without re-parsing metadata.json itself. This is the one type that
    crosses the CLI/Django/Celery boundary; `argparse.Namespace` never does.
    """
    ok: bool
    exit_code: int
    message: str
    data: dict = field(default_factory=dict)


def utc_now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def project_dir(video_id):
    return PROJECTS_DIR / video_id


def sha256(path, chunk=1 << 20):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while block := f.read(chunk):
            h.update(block)
    return h.hexdigest()


def audio_duration(path):
    """Duration in seconds of a file with a real audio stream, or None."""
    return qc.probe_audio_seconds(path)


def ingest(src, dest_dir, force_copy=False):
    """Place src inside dest_dir without duplicating bytes when possible.

    Hardlink (same filesystem, zero extra bytes) -> symlink -> copy.
    Returns (destination_path, method_used).
    """
    dest = dest_dir / src.name
    if dest.exists():
        return dest, "already-present"
    if not force_copy:
        try:
            os.link(src, dest)
            return dest, "hardlink"
        except OSError:
            pass
        try:
            os.symlink(src.resolve(), dest)
            return dest, "symlink"
        except OSError:
            pass
    shutil.copy2(src, dest)
    return dest, "copy"


def list_assets(directory, extensions):
    if not directory.is_dir():
        return []
    return sorted(
        p for p in directory.iterdir()
        if p.is_file() and p.suffix.lower() in extensions
    )


# --------------------------------------------------------------------------
# init
# --------------------------------------------------------------------------

def build_metadata(video_id, title, concept, audience, duration, resolution, fps,
                   production_grade_visuals=None):
    """The editorial/content spec. Kept separate from video_spec.json so the
    renderer's contract stays untouched while content fields evolve."""
    return {
        "video_id": video_id,
        "created_utc": utc_now(),
        "concept": concept or "",
        "audience": audience or "",
        "hypothesis": "",
        "visual_style": "",
        # Normalised on the way in, not on the way out: a runtime or a pipe
        # chain typed on the command line would otherwise be the one title
        # that never passes through the creative stage's repair.
        "title_candidates": [natural_title(title)] if natural_title(title) else [],
        "selected_title": natural_title(title, fallback=PLACEHOLDER_TITLE),
        "description": "",
        "tags": [],
        "scenes": [],
        "thumbnail_concept": "",
        "target": {
            "duration_seconds": duration,
            "resolution": resolution,
            "fps": fps,
            "aspect_ratio": "16:9",
        },
        "audio_plan": {"mode": "single_track", "narration": None, "music": None},
        "provenance": {
            # production_grade is written explicitly, including as null.
            # An absent field once read as "no objection" and let
            # undeclared visuals reach review; the gate now requires a
            # deliberate true/false.
            "images": {
                "provider": "local", "model": None,
                "production_grade": production_grade_visuals,
                "notes": "manually supplied"
                         + ("" if production_grade_visuals is not None else
                            "; set production_grade to true or false before review"),
            },
            "audio": {"provider": "local", "model": None, "notes": "manually supplied"},
            "text": {"provider": None, "model": None},
        },
        "experiment": {
            "generation_cost_usd": 0.0,
            "generation_seconds": None,
            "variables": {},
        },
        "status": {
            "assets": "PENDING",
            "render": "PENDING",
            "qc": "PENDING",
            "package": "PENDING",
            "overall": "DRAFT",
        },
        "history": [],
    }


def cmd_init(args):
    video_id = args.video_id
    pdir = project_dir(video_id)
    if pdir.exists() and not args.force:
        log.error("Project already exists: %s (use --force to re-initialize)", pdir)
        return 1

    images_src = Path(args.images).expanduser().resolve()
    audio_src = Path(args.audio).expanduser().resolve()

    problems = []
    if not images_src.is_dir():
        problems.append(f"--images is not a directory: {images_src}")
    if not audio_src.is_file():
        problems.append(f"--audio is not a file: {audio_src}")
    if audio_src.is_file() and audio_src.suffix.lower() not in SUPPORTED_AUDIO_EXTENSIONS:
        problems.append(
            f"unsupported audio format '{audio_src.suffix}'; "
            f"supported: {', '.join(SUPPORTED_AUDIO_EXTENSIONS)}"
        )
    if problems:
        for p in problems:
            log.error("  - %s", p)
        return 1

    source_images = list_assets(images_src, SUPPORTED_IMAGE_EXTENSIONS)
    if not source_images:
        log.error("No supported images (%s) found in %s",
                  ", ".join(SUPPORTED_IMAGE_EXTENSIONS), images_src)
        return 1

    for sub in SUBDIRS:
        (pdir / sub).mkdir(parents=True, exist_ok=True)

    methods = set()
    for img in source_images:
        _, method = ingest(img, pdir / "images", force_copy=args.copy)
        methods.add(method)
    audio_dest, audio_method = ingest(audio_src, pdir / "audio", force_copy=args.copy)
    methods.add(audio_method)
    log.info("Ingested %d image(s) + 1 audio file (%s)",
             len(source_images), ", ".join(sorted(methods)))

    audio_seconds = audio_duration(audio_dest)
    if args.duration:
        duration = float(args.duration)
    elif audio_seconds:
        duration = round(audio_seconds, 2)
        log.info("Duration defaulted to audio length: %.2fs", duration)
    else:
        duration = 30.0
        log.warning("Could not read audio duration; defaulting to %.1fs", duration)

    spec = {
        "width": args.width,
        "height": args.height,
        "fps": args.fps,
        "duration_seconds": duration,
        "images": {"source_dir": "images", "seconds_per_image": args.seconds_per_image},
        "audio": {"file": f"audio/{audio_dest.name}"},
        "ken_burns": {"enabled": True, "zoom_start": 1.0, "zoom_end": 1.15},
        "crossfade": {"enabled": True, "duration_seconds": 0.75},
    }
    (pdir / "video_spec.json").write_text(json.dumps(spec, indent=2) + "\n")

    metadata = build_metadata(
        video_id, args.title, args.concept, args.audience,
        duration, f"{args.width}x{args.height}", args.fps,
        production_grade_visuals=args.production_grade_visuals,
    )
    metadata["provenance"]["images"]["notes"] = (
        f"ingested from {images_src}"
        + ("" if args.production_grade_visuals is not None else
           "; set production_grade to true or false before review"))
    metadata["provenance"]["audio"]["notes"] = f"ingested from {audio_src}"
    metadata["status"]["assets"] = "READY"
    (pdir / "metadata.json").write_text(json.dumps(metadata, indent=2) + "\n")

    log.info("Initialized project: %s", pdir)
    log.info("Render it with: python3 scripts/project.py run %s", video_id)
    return 0


# --------------------------------------------------------------------------
# validate
# --------------------------------------------------------------------------

def import_catalog_project(video_id, image_ids, audio_id, *, title, description,
                           catalog=media_mod.DEFAULT_CATALOG, duration=None,
                           width=1920, height=1080, fps=30, transition_seconds=0.75,
                           motion="zoom_in", allow_unverified_audio=False):
    """Bootstrap an existing-media project through the ordinary render/QC gate.

    This is an explicit still-image edit, not a clip editor or semantic planner.
    Inputs remain external references; the metadata snapshots their identities.
    """
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", video_id):
        raise ProjectError("video_id must contain only letters, digits, underscores and hyphens")
    if not image_ids or len(image_ids) > render.MAX_IMAGE_SLOTS:
        raise ProjectError(f"Select between 1 and {render.MAX_IMAGE_SLOTS} images")
    if not isinstance(fps, int) or isinstance(fps, bool) or fps <= 0:
        raise ProjectError("fps must be a positive integer")
    if not isinstance(transition_seconds, (int, float)) or not math.isfinite(transition_seconds) or transition_seconds < 0:
        raise ProjectError("transition_seconds must be finite and nonnegative")
    try:
        visuals = [media_mod.select(i, kind="image", catalog=catalog) for i in image_ids]
        audio_asset, audio_path = media_mod.select(
            audio_id, kind="audio", catalog=catalog,
            require_rights=not allow_unverified_audio)
    except media_mod.MediaError as exc:
        raise ProjectError(str(exc)) from exc
    seconds = audio_duration(audio_path) if duration is None else duration
    if not isinstance(seconds, (int, float)) or not math.isfinite(seconds) or seconds <= 0:
        raise ProjectError("duration must be a finite positive number")
    total_frames = round(seconds * fps)
    if total_frames / fps > (audio_duration(audio_path) or 0) + 1 / fps:
        raise ProjectError("Selected audio is shorter than the edit; compose an intentional loop with the audio stage first")
    overlap = round(transition_seconds * fps) if len(visuals) > 1 else 0
    base, extra = divmod(total_frames + overlap * (len(visuals) - 1), len(visuals))
    if base <= 2 * overlap or base < 1:
        raise ProjectError("Edit is too short for the selected images and transition overlaps")
    scenes = [{"scene_id": f"s{i + 1:02d}", "image": str(path),
               "duration_seconds": (base + (i < extra)) / fps,
               "motion": {"kind": motion, "fit": "cover"},
               "transition": {"kind": "crossfade" if overlap else "cut",
                              "duration_seconds": overlap / fps}}
              for i, (_, path) in enumerate(visuals)]
    raw = {"width": width, "height": height, "fps": fps,
           "duration_seconds": total_frames / fps, "scenes": scenes,
           "audio": {"file": str(audio_path)}}
    try:
        render.validate_and_normalize(raw, base_dir=project_dir(video_id))
    except render.SpecValidationError as exc:
        raise ProjectError(exc.errors) from exc
    metadata = build_metadata(video_id, title, "", "", total_frames / fps,
                              f"{width}x{height}", fps)
    metadata["description"] = description
    metadata["ingestion"] = {
        "catalog": str(Path(catalog).resolve()), "method": "reference",
        "allow_unverified_rights": bool(allow_unverified_audio),
        "inputs": [dict(asset, selected_path=str(path))
                   for asset, path in [*visuals, (audio_asset, audio_path)]],
    }
    metadata["provenance"]["images"].update(
        provider="catalog", notes="Explicit catalog selection; source origin recorded per asset")
    metadata["provenance"]["audio"].update(
        provider="catalog", notes="Existing audio; source and rights in ingestion.inputs")
    metadata["status"]["assets"] = "READY"
    try:
        rights = media_mod.rights_record(audio_asset)
    except media_mod.MediaError:
        if not allow_unverified_audio:
            raise
        source_rights = audio_asset.get("rights") or {}
        rights = {
            "source": source_rights.get("source") or audio_asset.get("source") or "unknown",
            "license": source_rights.get("license") or "unknown",
            "commercial_use": False,
            "attribution_required": source_rights.get("attribution_required"),
            "attribution_text": source_rights.get("attribution_text"),
            "evidence": source_rights.get("evidence") or "Track-level rights record pending",
            "status": "UNVERIFIED",
        }
    manifest = {"status": "OK", "commercial_use_cleared": (
                    rights.get("commercial_use") is True
                    and rights.get("status") != "UNVERIFIED"),
                "layers": [dict(rights, layer_id="existing-audio", provider="file",
                                asset_id=audio_id, parameters={"path": str(audio_path)})],
                "attributions_required": [rights["attribution_text"]]
                if rights.get("attribution_required") else []}
    with project_lock(video_id):
        pdir = project_dir(video_id)
        if (pdir / "metadata.json").exists():
            raise ProjectError(f"Project already exists: {video_id}; import uses a new project id")
        for relative, expected in (("video_spec.json", raw),
                                   ("audio/audio_manifest.json", manifest)):
            path = pdir / relative
            if path.exists():
                try:
                    matches = json.loads(path.read_text()) == expected
                except (ValueError, OSError):
                    matches = False
                if not matches:
                    raise ProjectError(f"Refusing to overwrite existing {path}; choose a new project id")
        for sub in SUBDIRS:
            (pdir / sub).mkdir(parents=True, exist_ok=True)
        media_mod.atomic_json(pdir / "video_spec.json", raw)
        media_mod.atomic_json(pdir / "audio" / "audio_manifest.json", manifest)
        # Metadata is the commit marker; retry an interrupted import with the same id.
        media_mod.atomic_json(pdir / "metadata.json", metadata)
    return StageResult(True, 0, "Catalog assets imported by reference", {
        "video_id": video_id, "duration_seconds": total_frames / fps,
        "scene_count": len(scenes), "editable_kdenlive": False,
        "allow_unverified_audio": bool(allow_unverified_audio),
    })


def _ingestion_problems(metadata):
    problems = []
    for asset in (metadata.get("ingestion") or {}).get("inputs", []):
        try:
            # Validate the actual selected path, not a different intact alias.
            media_mod.resolve(dict(asset, locations=[{
                "host_id": media_mod.host_id(), "path": asset["selected_path"]}]))
            try:
                media_mod.rights_record(asset)
            except media_mod.MediaError:
                # A private bootstrap edit may be rendered for inspection
                # while a YouTube Audio Library track is still being matched
                # to its track-level terms. The manifest remains uncleared,
                # so the publication gate still fails closed.
                allow = (metadata.get("ingestion") or {}).get("allow_unverified_rights")
                if not (allow and asset.get("technical", {}).get("kind") == "audio"
                        and (asset.get("rights") or {}).get("status") == "UNVERIFIED"):
                    raise
        except (media_mod.MediaError, KeyError, TypeError) as exc:
            problems.append(f"Imported source failed verification: {exc}")
    return problems


def cmd_import_media(args):
    try:
        result = import_catalog_project(
            args.video_id, args.image_id, args.audio_id, title=args.title,
            description=args.description, catalog=args.catalog, duration=args.duration,
            width=args.width, height=args.height, fps=args.fps,
            transition_seconds=args.transition_seconds, motion=args.motion,
            allow_unverified_audio=args.allow_unverified_audio)
        print(json.dumps(result.data, indent=2))
        return result.exit_code
    except (ProjectError, OSError) as exc:
        log.error("%s", exc)
        return 1


def suggest_owner_media(video_id, role, catalog=media_mod.DEFAULT_CATALOG):
    """Rank a rights-cleared proposal against this film's brief and research."""
    if role not in ownermedia_mod.ROLES:
        raise ProjectError(["Choose visuals, music, ambience or sound effects"])
    pdir = project_dir(video_id)
    metadata = json.loads((pdir / "metadata.json").read_text())
    brief = research.load_brief(video_id) or {}
    findings = research.load_findings(video_id) or {}
    topic = "visuals" if role == "visuals" else "audio"
    statements = [f.get("statement", "") for f in findings.get("findings", [])
                  if f.get("topic") == topic and f.get("source_url")][:2]
    prompt = (metadata.get("visual_plan") or {}).get("prompt", "") if role == "visuals" else role
    intent = brief.get("creative_intent") or (metadata.get("experiment") or {}).get("goal_text") or metadata.get("selected_title", "")
    query = " ".join([str(prompt)[:180], str(intent)[:180], *statements])[:500].strip()
    entries = ownermedia_mod.browse(query=query, catalog=catalog)
    candidates = [asset for asset in entries if role in asset["roles"] and asset["selectable"]]
    # Hash identities remove duplicate files; low-resolution visuals are not
    # proposed for a full-size production. The owner can still choose them.
    if role == "visuals":
        candidates = [asset for asset in candidates if (asset["technical"].get("width") or 0) >= 256]
    return {"query": query, "assets": candidates[:4 if role == "visuals" else 1],
            "reason": "Matched against the creative brief and sourced findings; only available media with recorded rights is proposed."}


def set_owner_media(video_id, assignments, actor, catalog=media_mod.DEFAULT_CATALOG):
    """Record which of the owner's own library assets this production uses.

    ``assignments`` maps a role (visuals, music, ambience, sfx) to an ordered
    list of catalog asset ids; a role present with an empty list clears it,
    and a role left out keeps whatever was selected before. The bytes are
    staged into the project here, so a later stage never has to reach back
    to the owner's originals - or fail because the source machine is off.

    What this does *not* do: grade anything, or touch a stage's output. The
    next run of `scenes` and `audio` picks the selection up; until then what
    is on disk is still what the last run made, and the dashboard says so.
    """
    with project_lock(video_id):
        pdir = project_dir(video_id)
        metadata_path = pdir / "metadata.json"
        if not metadata_path.is_file():
            raise ProjectError(f"no such project: {video_id}")
        metadata = json.loads(metadata_path.read_text())
        previous = ownermedia_mod.selection_of(metadata)
        assignments = _keep_scene_pins(previous, assignments)
        board = storyboard_mod.load(video_id)
        if board and board.get("scenes"):
            known = {scene["scene_id"] for scene in board["scenes"]}
            for item in assignments.get("visuals") or []:
                scene_id = item.get("scene_id") if isinstance(item, dict) else None
                if scene_id and scene_id not in known:
                    raise ProjectError(f"no such scene in this storyboard: {scene_id}")
        try:
            update = ownermedia_mod.build_selection(
                pdir, assignments, actor=actor, catalog=catalog)
        except ownermedia_mod.OwnerMediaError as exc:
            raise ProjectError(str(exc)) from exc
        selection = ownermedia_mod.merge_selection(previous, update)
        metadata["owner_media"] = selection

        # A stage whose inputs just changed has not run with them yet. Say
        # so rather than leaving a stale "OK" that reads as "this render
        # used your footage" when it did not.
        changed = [role for role in ownermedia_mod.ROLES
                   if _role_asset_ids(previous, role) != _role_asset_ids(selection, role)]
        if "visuals" in changed:
            metadata.setdefault("status", {})[_visual_stage(video_id)] = "PENDING"
        if {"music", "ambience", "sfx"} & set(changed):
            metadata.setdefault("status", {})["audio"] = "PENDING"
        save_metadata(pdir, metadata)
        return {"selection": ownermedia_mod.summary(metadata),
                "changed_roles": changed,
                "stale_stages": _stale_stages(video_id, metadata)}


def _visual_stage(video_id):
    """Which stage puts pictures in this production: scenes, or plates.

    A storyboard means every shot has its own picture and ``scenes`` is what
    assigns them. Without one the project cycles a set of stills, which is
    ``visuals``. Pointing an operator at the stage that will not run for
    their project is worse than saying nothing.
    """
    board = storyboard_mod.load(video_id)
    return "scenes" if board and board.get("scenes") else "visuals"


def _stale_stages(video_id, metadata):
    status = metadata.get("status") or {}
    return sorted(stage for stage in (_visual_stage(video_id), "audio")
                  if status.get(stage) == "PENDING")


def _role_asset_ids(selection, role):
    return [(entry.get("asset_id"), entry.get("scene_id"))
            for entry in (selection.get(role) or [])]


def _keep_scene_pins(previous, assignments):
    """A plain list of visual ids must not silently unpin scenes.

    The panel that picks "these are my visuals" sends ids. An id that was
    already pinned to a scene keeps its scene (and the lineage that explains
    the choice) instead of falling back into the pool that is dealt out in
    order. Pinned objects are passed through untouched.
    """
    if not isinstance(assignments, dict) or not isinstance(assignments.get("visuals"), list):
        return assignments
    pinned = {}
    for entry in previous.get("visuals") or []:
        if entry.get("scene_id"):
            pinned.setdefault(entry["asset_id"], []).append(entry)
    merged, used = [], set()
    for item in assignments["visuals"]:
        if isinstance(item, str) and item in pinned:
            for entry in pinned[item]:
                if (item, entry["scene_id"]) not in used:
                    used.add((item, entry["scene_id"]))
                    merged.append({"asset_id": item, "scene_id": entry["scene_id"],
                                   "lineage": entry.get("lineage")})
            continue
        merged.append(item)
    return {**assignments, "visuals": merged}


def owner_media_view(video_id):
    """This production's owner-media selection, or None if no such project."""
    pdir = project_dir(video_id)
    metadata_path = pdir / "metadata.json"
    if not metadata_path.is_file():
        return None
    metadata = json.loads(metadata_path.read_text())
    view = ownermedia_mod.summary(metadata)
    view["problems"] = ownermedia_mod.verification_problems(metadata, pdir)
    view["stale_stages"] = _stale_stages(video_id, metadata)
    return view


def cmd_owner_media(args):
    assignments = {}
    for role in ownermedia_mod.ROLES:
        if getattr(args, f"clear_{role}"):
            assignments[role] = []
        elif getattr(args, role):
            assignments[role] = getattr(args, role)
    try:
        if assignments:
            result = set_owner_media(args.video_id, assignments, args.actor,
                                     catalog=args.catalog)
        else:
            result = owner_media_view(args.video_id)
            if result is None:
                raise ProjectError(f"no such project: {args.video_id}")
    except (ProjectError, OSError) as exc:
        log.error("%s", exc)
        return 1
    print(json.dumps(result, indent=2))
    return 0


def storyboard_scene_spec(pdir, raw_spec, board):
    """``raw_spec`` with the storyboard's scenes folded in, normalised.

    The storyboard is the editorial plan and video_spec.json is the render
    contract; this is the one place the first becomes the second. Both the
    renderer and the Kdenlive export need it - the export used to look only
    at video_spec.json, so every storyboarded project (which is now almost
    all of them) refused to export an edit it had just rendered.
    """
    # A scene list replaces images/ken_burns/crossfade entirely: it states
    # per scene what each of those decided globally. Keeping `images` here
    # would also demand a non-empty images/ folder, which a production whose
    # pictures are all the owner's own media does not have.
    raw = {k: v for k, v in raw_spec.items() if k != "images"}
    raw["scenes"] = storyboard_raw_scenes(board)
    return render.validate_and_normalize(raw, base_dir=pdir)


def storyboard_raw_scenes(board):
    """The storyboard's scenes as raw render-spec scene objects."""
    return [
        {
            "scene_id": scene["scene_id"],
            "duration_seconds": scene["duration_seconds"],
            "image": scene["image"],
            # Owner footage is a clip, not a still held under a pan/zoom.
            # The renderer needs to be told which it is here, because
            # video_spec.json is the only thing it reads.
            "media_kind": ownermedia_mod.scene_media_kind(scene),
            "motion": scene.get("motion") or {},
            "transition": scene.get("transition") or {},
        }
        for scene in board["scenes"]
    ]


def build_kdenlive_project(video_id, *, render_output=True):
    """Lower the resolved project edit to an editable Kdenlive project.

    The JSON spec remains the editorial contract. This adapter turns its
    frame-timed scenes into MLT clips.  It creates a project-local editable
    media directory with hardlinks where possible, so the project travels as
    a unit without changing the catalog objects or the owner's originals.
    Crossfade overlaps become alternating editable video tracks; the audio
    source stays on a separate editable track.
    """
    with project_lock(video_id):
        try:
            pdir, spec, raw_spec, metadata = load_project(video_id)
        except ProjectError:
            raise
        if not spec.get("scenes"):
            board = storyboard_mod.load(video_id)
            if board and board.get("scenes"):
                spec = storyboard_scene_spec(pdir, raw_spec, board)
        scenes = spec.get("scenes") or []
        if not scenes:
            raise ProjectError("Kdenlive export requires an explicit scene timeline")
        starts = motion_mod.scene_start_times(scenes)
        board_for_sources = storyboard_mod.load(video_id)
        visual_sources = visual_assets_mod.sources_for_production(metadata, board_for_sources)
        sources_by_scene = {v["scene_id"]: v for v in visual_sources}
        editable_media = pdir / "output" / "editable-media"
        editable_media.mkdir(parents=True, exist_ok=True)
        clips = []
        source_handoffs = []
        for scene, start in zip(scenes, starts):
            frames = max(1, round(float(scene["duration_seconds"]) * spec["fps"]))
            source = Path(scene["image_path"])
            local_source, method = ingest(source, editable_media)
            motion = scene.get("motion") or {}
            amount = float(motion.get("amount") or 0.0)
            zoom_in = motion.get("kind") == "zoom_in"
            media_kind = scene.get("media_kind") or "image"
            start_frame = max(0, round(float(start) * spec["fps"]))
            if media_kind == "video":
                # The renderer loops footage shorter than its shot. An MLT
                # entry cannot loop, so the loop is written out as what it
                # is: the clip laid down end to end until the shot is
                # covered, with the last repeat trimmed. The editor then
                # sees the same picture the MP4 has, as editable cuts.
                for clip_start, clip_frames in _footage_repeats(
                        local_source, start_frame, frames, spec["fps"]):
                    clips.append(kdenlive_mod.Clip(
                        path=local_source, start_frame=clip_start,
                        duration_frames=clip_frames, media_kind="video",
                        label=scene.get("scene_id") or local_source.name,
                        track="video"))
            else:
                clips.append(kdenlive_mod.Clip(
                    path=local_source,
                    start_frame=start_frame,
                    duration_frames=frames,
                    media_kind="image",
                    label=scene.get("scene_id") or Path(scene["image_path"]).name,
                    track="video",
                    zoom_start=1.0 if zoom_in else 1.0 + amount,
                    zoom_end=1.0 + amount if zoom_in else 1.0,
                ))
            handoff = {"source": str(source), "editable_media": str(local_source),
                       "method": method, "sha256": sha256(local_source),
                       "media_kind": media_kind, "scene_id": scene.get("scene_id")}
            visual_source = sources_by_scene.get(scene.get("scene_id"))
            if visual_source:
                # The licence travels with the clip into the editor's handoff.
                handoff["visual_source"] = visual_source
            source_handoffs.append(handoff)
        total_frames = max(1, round(float(spec["duration_seconds"]) * spec["fps"]))
        audio_spec = spec.get("audio") or {}
        audio_source = Path(spec["audio_path"])
        local_audio, audio_method = ingest(audio_source, editable_media)
        audio_clip = kdenlive_mod.Clip(
            path=local_audio, start_frame=0,
            duration_frames=total_frames, track="audio", label="Soundtrack",
            gain_db=float(audio_spec.get("gain_db") or 0.0),
            fade_in_frames=round(float(audio_spec.get("fade_in_seconds") or 0) * spec["fps"]),
            fade_out_frames=round(float(audio_spec.get("fade_out_seconds") or 0) * spec["fps"]),
        )
        source_handoffs.append({"source": str(audio_source), "editable_media": str(local_audio),
                                "method": audio_method, "sha256": sha256(local_audio)})
        project_path = pdir / "output" / f"{video_id}.kdenlive"
        notes = (
            "Content Machine generated editable timeline. Source paths and "
            "sha256 hashes are recorded on each producer. Audio rights remain "
            "subject to the project's provenance gate."
        )
        credits = visual_assets_mod.attributions(visual_sources)
        if credits:
            notes += " Visual credits required: " + "; ".join(credits) + "."
        result = kdenlive_mod.build_project(
            project_path, width=spec["width"], height=spec["height"], fps=spec["fps"],
            clips=clips, audio_clips=[audio_clip],
            title=metadata.get("selected_title") or video_id, notes=notes)
        verification = kdenlive_mod.verify_project(project_path)
        rendered = None
        render_qc = None
        if render_output:
            rendered = kdenlive_mod.render_project(
                project_path, pdir / "output" / f"{video_id}-kdenlive.mp4")
            render_qc = qc.qc_video(
                Path(rendered["output"]),
                expected={"width": spec["width"], "height": spec["height"],
                          "fps": spec["fps"], "duration_seconds": spec["duration_seconds"]},
                source_images=[clip.path for clip in clips],
            )
            (pdir / "output" / "kdenlive_qc_report.json").write_text(
                json.dumps(render_qc, indent=2) + "\n")
            if render_qc["status"] != "PASS":
                raise ProjectError("Kdenlive render did not pass QC: " +
                                   ", ".join(render_qc["failures"]))
            metadata.setdefault("status", {})["render"] = "OK"
            metadata["status"]["qc"] = "PASS"
        else:
            existing_render = pdir / "output" / f"{video_id}-kdenlive.mp4"
            if existing_render.is_file():
                render_qc = qc.qc_video(
                    existing_render,
                    expected={"width": spec["width"], "height": spec["height"],
                              "fps": spec["fps"], "duration_seconds": spec["duration_seconds"]},
                    source_images=[clip.path for clip in clips],
                )
                if render_qc["status"] != "PASS":
                    raise ProjectError("existing Kdenlive render did not pass QC: " +
                                       ", ".join(render_qc["failures"]))
                metadata.setdefault("status", {})["render"] = "OK"
                metadata["status"]["qc"] = "PASS"
        metadata.setdefault("editing", {})["kdenlive"] = {
            "project": "output/" + project_path.name,
            "render": "output/" + Path(rendered["output"]).name if rendered else None,
            "verified": verification,
            "timeline": result,
            "backend": "MLT/melt",
            "source_handoffs": source_handoffs,
            "source_hashes": {str(clip.path): kdenlive_mod._sha256(clip.path)
                              for clip in [*clips, audio_clip]},
            "qc": render_qc,
            "generated_utc": utc_now(),
        }
        save_metadata(pdir, metadata)
        package = package_kdenlive_project(video_id, project_path, source_handoffs)
        metadata["editing"]["kdenlive"]["package"] = package
        metadata.setdefault("status", {})["package"] = "OK"
        save_metadata(pdir, metadata)
        return StageResult(True, 0, "Kdenlive project built", {
            "project": str(project_path), "render": rendered,
            "verification": verification, "timeline": result, "package": package,
        })


def _footage_repeats(source, start_frame, frames, fps):
    """``(start_frame, duration_frames)`` per laid-down repeat of a clip.

    One entry when the footage is at least as long as the shot. Otherwise as
    many whole repeats as fit plus a trimmed remainder, which is exactly
    what ``-stream_loop`` produces in the render.
    """
    seconds = media_seconds(source)
    available = int((seconds or 0) * fps)
    if available <= 0 or available >= frames:
        return [(start_frame, frames)]
    laid, remaining = [], frames
    while remaining > 0:
        length = min(available, remaining)
        laid.append((start_frame + frames - remaining, length))
        remaining -= length
    return laid


def media_seconds(path):
    """Container duration of any media file in seconds, or None."""
    probed = qc.probe(path)
    try:
        seconds = float(probed["format"]["duration"])
    except (KeyError, TypeError, ValueError):
        return None
    return seconds if seconds > 0 else None


def package_kdenlive_project(video_id, project_path, source_handoffs):
    """Create a portable editable-project handoff without changing sources.

    The project references ``editable-media`` relatively.  The archive keeps
    that directory next to the project and contains an integrity/provenance
    manifest; it deliberately carries the audio's unverified-rights state.
    """
    pdir = project_dir(video_id)
    output = pdir / "output"
    media_dir = output / "editable-media"
    if not project_path.is_file() or not media_dir.is_dir():
        raise ProjectError("Kdenlive package requires project-local editable media")
    visual_sources = [h["visual_source"] for h in source_handoffs if h.get("visual_source")]
    credits_path = output / f"{video_id}-visual-credits.txt"
    if any(v["kind"] != "generated" for v in visual_sources):
        credits_path.write_text(visual_assets_mod.credits_text(video_id, visual_sources))
    else:
        credits_path.unlink(missing_ok=True)
    manifest = {
        "video_id": video_id,
        "created_utc": utc_now(),
        "project": project_path.name,
        "media_directory": media_dir.name,
        "source_handoffs": source_handoffs,
        # Read from the audio manifest rather than asserted. Stamping every
        # archive "UNVERIFIED" was wrong in the direction that matters least
        # but is still wrong: it taught a reader to ignore the field, which
        # is exactly what makes a rights warning useless when it is true.
        "audio_rights": _audio_rights_statement(pdir),
        "visual_sources": visual_sources,
        "visual_attributions": visual_assets_mod.attributions(visual_sources),
    }
    manifest_path = output / f"{video_id}-editable-provenance.json"
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n")
    archive = output / f"{video_id}-editable-kdenlive.tar.gz"
    temporary = archive.with_suffix(archive.suffix + ".pending")
    with tarfile.open(temporary, "w:gz") as bundle:
        bundle.add(project_path, arcname=f"{video_id}/{project_path.name}")
        bundle.add(media_dir, arcname=f"{video_id}/{media_dir.name}")
        bundle.add(manifest_path, arcname=f"{video_id}/{manifest_path.name}")
        bundle.add(pdir / "metadata.json", arcname=f"{video_id}/metadata.json")
        if credits_path.is_file():
            bundle.add(credits_path, arcname=f"{video_id}/{credits_path.name}")
    os.replace(temporary, archive)
    return {"archive": "output/" + archive.name,
            "provenance": "output/" + manifest_path.name,
            "bytes": archive.stat().st_size}


def _audio_rights_statement(pdir):
    """What this project's audio manifest actually says about its rights.

    Fail-closed in the absence of a manifest: no manifest is "nobody
    established the rights", which is not "the rights are fine".
    """
    manifest_path = pdir / "audio" / "audio_manifest.json"
    if not manifest_path.is_file():
        return ("UNVERIFIED - no audio manifest; rights were never established, "
                "so publication remains blocked")
    try:
        manifest = json.loads(manifest_path.read_text())
    except (json.JSONDecodeError, OSError):
        return "UNVERIFIED - audio manifest could not be read"
    if manifest.get("commercial_use_cleared") is not True:
        return ("UNVERIFIED - the audio manifest does not clear commercial "
                "use; private review only")
    attributions = manifest.get("attributions_required") or []
    cleared = "CLEARED for commercial use by this project's audio manifest"
    if attributions:
        return cleared + "; attribution required: " + "; ".join(attributions)
    return cleared + "; no attribution required"


def run_editable(video_id, render=False):
    """Build the editable Kdenlive project (and its portable archive).

    A stage like any other so the web layer triggers it the same way, with
    the same run record. ``render`` re-renders the timeline through MLT,
    which is a second full encode - off by default, because the reviewable
    MP4 the pipeline already produced is the same edit.
    """
    try:
        return build_kdenlive_project(video_id, render_output=render)
    except (ProjectError, kdenlive_mod.KdenliveError, OSError) as exc:
        log.error("Kdenlive assembly failed: %s", exc)
        return StageResult(False, 1, f"editable export failed: {exc}")


# Deleting a production removes work that cannot be recovered, so the one
# implementation behind every adapter refuses the cases where "unwanted" is
# unlikely to be what was meant, and writes down what it removed.
DELETION_LEDGER = PROJECTS_DIR / "deleted-projects.log"


def _within(path, root):
    try:
        Path(path).resolve().relative_to(root)
        return True
    except (ValueError, OSError):
        return False


def _library_copies_inside(pdir, catalog=None):
    """Library assets that have a copy on this host inside the project.

    Staged owner media is hardlinked in, so removing the project's link
    leaves the original alone. A catalog *location* inside the project is
    different: it may be the only copy the library has, and deleting the
    production must not quietly take a library asset with it.
    """
    catalog = catalog or media_mod.DEFAULT_CATALOG
    data = media_mod.load(catalog)
    root = Path(pdir).resolve()
    host = media_mod.host_id()
    found = []
    for asset in data["assets"].values():
        here = [loc for loc in asset.get("locations") or [] if loc.get("host_id") == host]
        inside = [loc["path"] for loc in here if _within(loc["path"], root)]
        if not inside:
            continue
        elsewhere = any(Path(loc["path"]).is_file() for loc in here
                        if loc["path"] not in inside)
        found.append({"asset_id": asset["id"],
                      "description": asset.get("description") or "",
                      "paths": inside, "other_copy": elsewhere})
    return found


def _rescue_library_copies(pdir, rescues, catalog=None):
    """Move library assets whose only copy is inside ``pdir`` into the
    library's own object store, and drop locations that are about to vanish."""
    catalog = catalog or media_mod.DEFAULT_CATALOG
    if not rescues:
        return []
    store = Path(catalog).parent / "objects"
    moved = []
    with media_mod.catalog_lock(catalog):
        data = media_mod.load(catalog)
        for item in rescues:
            asset = data["assets"].get(item["asset_id"])
            if asset is None:
                continue
            locations = [loc for loc in asset.get("locations") or []
                         if loc["path"] not in item["paths"]]
            if not item["other_copy"]:
                source = next((Path(p) for p in item["paths"] if Path(p).is_file()), None)
                if source is not None:
                    store.mkdir(parents=True, exist_ok=True)
                    target = store / f"{asset['id']}{source.suffix.lower()}"
                    if not target.exists():
                        shutil.copy2(source, target)
                    if media_mod.digest(target) == asset["id"]:
                        locations.append({"host_id": media_mod.host_id(), "path": str(target)})
                        moved.append(str(target.relative_to(ROOT)) if _within(target, ROOT.resolve())
                                     else str(target))
            asset["locations"] = locations
        media_mod.atomic_json(catalog, data)
    return moved


def deletion_plan(video_id, catalog=None):
    """What deleting this production would remove, keep and cancel.

    The one answer behind both the confirmation dialog and ``delete_project``,
    so what a person agreed to is what happens. ``refusals`` non-empty means
    it cannot be deleted now, and each says why.
    """
    pdir = project_dir(video_id)
    if not (pdir / "metadata.json").is_file() and not pdir.is_dir():
        raise ProjectError([f"no such project: {video_id}"])
    metadata = {}
    metadata_path = pdir / "metadata.json"
    if metadata_path.is_file():
        try:
            metadata = json.loads(metadata_path.read_text())
        except (json.JSONDecodeError, OSError):
            metadata = {}

    refusals = []
    if ((metadata.get("publish") or {}).get("published")
            or (metadata.get("status") or {}).get("overall") == "PUBLISHED"):
        refusals.append(
            f"{video_id} has been published; its record is not deletable from "
            f"here. Unpublish it first if that is really what you mean.")

    remove = [str(pdir.relative_to(ROOT))]
    for path in (research.brief_path(video_id), research.findings_path(video_id),
                 research.directives_path(video_id),
                 ROOT / "research" / "subjects" / f"{video_id}.json"):
        if path.is_file():
            remove.append(str(path.relative_to(ROOT)))

    keep = []
    concept_id = (metadata.get("experiment") or {}).get("concept_id")
    if concept_id and goal_mod.load_derived_concept(concept_id) is not None:
        sharers = sorted(
            other.parent.name for other in PROJECTS_DIR.glob("*/metadata.json")
            if other.parent.name != video_id and _concept_of(other) == concept_id)
        if sharers:
            keep.append({"path": str(goal_mod.derived_path(concept_id).relative_to(ROOT)),
                         "why": f"concept {concept_id} is also used by {', '.join(sharers)}"})
        else:
            remove.append(str(goal_mod.derived_path(concept_id).relative_to(ROOT)))

    selection = ownermedia_mod.selection_of(metadata)
    staged = [e for role in ownermedia_mod.ROLES for e in selection[role]]
    if staged:
        keep.append({"path": "library",
                     "why": f"{len(staged)} item(s) of your own media chosen for this "
                            "production stay in the library; only the production's "
                            "links to them are removed"})
    try:
        rescues = _library_copies_inside(pdir, catalog)
    except media_mod.MediaError as e:
        # Fail closed: without the catalog nothing can say whether a library
        # asset lives only in here.
        rescues = []
        refusals.append(f"the media library could not be read ({e}), so library "
                        "media inside this production cannot be protected")
    for item in rescues:
        keep.append({"path": item["paths"][0],
                     "why": (f"library asset {item['description'] or item['asset_id'][:12]} "
                             + ("has another copy, which the library keeps"
                                if item["other_copy"] else
                                "is moved into the library before the production goes"))})

    import worker
    open_jobs = [j["job_id"] for j in worker.jobs_for_project(video_id)
                 if j.get("state") not in worker.TERMINAL]
    return {
        "video_id": video_id,
        "title": metadata.get("selected_title"),
        "deletable": not refusals,
        "refusals": refusals,
        "remove": remove,
        "keep": keep,
        "cancel_jobs": open_jobs,
        "rescue": rescues,
    }


def _concept_of(metadata_path):
    try:
        return (json.loads(Path(metadata_path).read_text()).get("experiment") or {}).get("concept_id")
    except (json.JSONDecodeError, OSError):
        return None


def delete_project(video_id, actor, reason="", catalog=None):
    """Permanently remove a production and the artefacts that only it owns.

    Refuses a published project outright: an upload that exists in the world
    cannot be made not to have happened by deleting the folder that explains
    it. Shared things are protected rather than swept up: a derived concept
    another production still uses is kept, the owner's library media is
    never touched (staged copies are hardlinks), and a library asset whose
    only copy lives inside the project is moved into the library first.
    Image jobs still queued for the production are cancelled, so a worker
    cannot write into a folder that no longer exists. A line naming what was
    removed and kept, by whom and why, is appended to the ledger.
    """
    if not actor:
        raise ProjectError(["deletion needs a named actor"])
    plan = deletion_plan(video_id, catalog)
    if plan["refusals"]:
        raise ProjectError(plan["refusals"])
    pdir = project_dir(video_id)

    # Under the project lock, so a run still writing into the directory makes
    # this a clear "busy" refusal rather than a half-deleted production.
    with project_lock(video_id):
        import worker
        cancelled = []
        for job_id in plan["cancel_jobs"]:
            try:
                worker.cancel(job_id, actor=actor, reason=f"production {video_id} deleted")
                cancelled.append(job_id)
            except worker.WorkerError as e:
                log.warning("Could not cancel job %s: %s", job_id, e)
        rescued = _rescue_library_copies(pdir, plan["rescue"], catalog)
        shutil.rmtree(pdir)
    removed = [plan["remove"][0]]
    for relative in plan["remove"][1:]:
        path = ROOT / relative
        if path.is_file():
            path.unlink()
            removed.append(relative)

    entry = {
        "utc": utc_now(), "video_id": video_id, "actor": actor,
        "reason": reason, "removed": removed,
        "kept": [k["path"] for k in plan["keep"]],
        "rescued_to_library": rescued, "cancelled_jobs": cancelled,
        "title": plan["title"],
    }
    DELETION_LEDGER.parent.mkdir(parents=True, exist_ok=True)
    with open(DELETION_LEDGER, "a") as ledger:
        ledger.write(json.dumps(entry) + "\n")
    log.info("Deleted %s (%d path(s)) on behalf of %s", video_id, len(removed), actor)
    return {"video_id": video_id, "removed": removed, "kept": plan["keep"],
            "rescued_to_library": rescued, "cancelled_jobs": cancelled,
            "actor": actor, "reason": reason, "deleted_utc": entry["utc"]}


def cmd_kdenlive(args):
    try:
        result = build_kdenlive_project(args.video_id, render_output=not args.no_render)
        print(json.dumps(result.data, indent=2))
        return result.exit_code
    except (ProjectError, kdenlive_mod.KdenliveError, OSError) as exc:
        log.error("Kdenlive assembly failed: %s", exc)
        return 1


def load_project(video_id):
    """Load and validate a project. Returns (pdir, spec, raw_spec, metadata)."""
    pdir = project_dir(video_id)
    problems = []

    if not pdir.is_dir():
        raise ProjectError([f"project directory not found: {pdir}"])

    for sub in SUBDIRS:
        if not (pdir / sub).is_dir():
            (pdir / sub).mkdir(parents=True, exist_ok=True)

    spec_path = pdir / "video_spec.json"
    metadata_path = pdir / "metadata.json"

    if not spec_path.is_file():
        problems.append(f"missing video_spec.json in {pdir}")
    if not metadata_path.is_file():
        problems.append(f"missing metadata.json in {pdir}")
    if problems:
        raise ProjectError(problems)

    try:
        raw_spec = render.load_spec(spec_path)
    except render.SpecValidationError as e:
        raise ProjectError(e.errors)

    try:
        metadata = json.loads(metadata_path.read_text())
    except json.JSONDecodeError as e:
        raise ProjectError([f"metadata.json is not valid JSON: {e}"])

    problems.extend(_ingestion_problems(metadata))
    if problems:
        raise ProjectError(problems)

    # A finished storyboard *is* the edit, so validate the thing that will
    # actually be rendered. This matters as soon as a scene's picture is not
    # a file in images/: a production whose shots are all the owner's own
    # media leaves that folder empty, and judging it by "are there images in
    # images/" would reject an edit whose every scene has a picture.
    # Deliberately only for a complete board - an unresolved scene still
    # reports as the missing-asset it is, where it did before.
    validation_spec = raw_spec
    board = storyboard_mod.load(video_id)
    if not raw_spec.get("scenes") and board and board.get("scenes") and all(
            scene.get("image") for scene in board["scenes"]):
        validation_spec = {k: v for k, v in raw_spec.items() if k != "images"}
        validation_spec["scenes"] = storyboard_raw_scenes(board)

    # Reuse the renderer's own validation so the rules live in exactly one
    # place; paths resolve relative to the project directory.
    try:
        spec = render.validate_and_normalize(validation_spec, base_dir=pdir)
    except render.SpecValidationError as e:
        raise ProjectError(e.errors)

    # Project-level checks the renderer does not make: assets must not just
    # exist, they must actually decode.
    # Whatever the edit is built from, however it got there: the cycled
    # image set, or a scene's own picture (generated or the owner's).
    sources = list(spec["image_paths"])
    stills = list(spec["image_paths"])
    for scene in spec.get("scenes") or []:
        if scene.get("image_path") is None:
            continue
        sources.append(scene["image_path"])
        if scene.get("media_kind", "image") == "image":
            stills.append(scene["image_path"])

    unreadable_images = [str(p) for p in sources if qc.probe_image(p) is None]
    if unreadable_images:
        problems.append(f"unreadable/corrupt image(s): {unreadable_images}")

    # Catch frames QC would reject as black BEFORE paying for a long render.
    # Only stills: one dark frame in a clip is the footage, not a defect.
    too_dark = []
    for image in stills:
        if str(image) in unreadable_images:
            continue
        luma = qc.image_mean_luma(image)
        if luma is not None and luma < qc.BLACK_FLOOR_MEAN_LUMA:
            too_dark.append(f"{image.name} (mean luma {luma:.1f})")
    if too_dark:
        problems.append(
            f"image(s) too dark; QC would reject them as black frames "
            f"(floor {qc.BLACK_FLOOR_MEAN_LUMA:.0f}): {too_dark}"
        )

    if qc.probe_audio_seconds(spec["audio_path"]) is None:
        problems.append(
            f"unreadable audio, or no usable audio stream, in: {spec['audio_path']}")

    if spec["audio_path"].suffix.lower() not in SUPPORTED_AUDIO_EXTENSIONS:
        problems.append(
            f"unsupported audio format '{spec['audio_path'].suffix}'; "
            f"supported: {', '.join(SUPPORTED_AUDIO_EXTENSIONS)}"
        )

    if not isinstance(metadata.get("video_id"), str) or not metadata["video_id"]:
        problems.append("metadata.json is missing a non-empty 'video_id'")

    if problems:
        raise ProjectError(problems)

    return pdir, spec, raw_spec, metadata


def cmd_validate(args):
    try:
        pdir, spec, _, metadata = load_project(args.video_id)
    except ProjectError as e:
        log.error("Project validation failed with %d problem(s):", len(e.problems))
        for p in e.problems:
            log.error("  - %s", p)
        return 1

    audio_seconds = audio_duration(spec["audio_path"])
    log.info("Project:      %s", pdir)
    log.info("Images:       %d supported file(s)", len(spec["image_paths"]))
    log.info("Audio:        %s (%.2fs)", spec["audio_path"].name, audio_seconds or 0.0)
    log.info("Output:       %dx%d @ %sfps, %.2fs",
             spec["width"], spec["height"], spec["fps"], spec["duration_seconds"])
    if audio_seconds and audio_seconds < spec["duration_seconds"]:
        log.info("Audio is shorter than the video; it will be looped by the renderer.")
    log.info("Title:        %s", metadata.get("selected_title"))
    log.info("Validation passed.")
    return 0


# --------------------------------------------------------------------------
# run
# --------------------------------------------------------------------------

def run_research(video_id, concept_id=None, force=False, question=None):
    """Subject research and brief-driven audience/format research for one
    video, each cached once. Required for every production.

    Two artifacts, both fail-closed:

    - Audience/format research (what competing videos do: length, pacing,
      sound, presentation) runs for every production. A project with no
      brief gets one written from its concept (``research.brief_from_concept``),
      and a search that cannot be performed - no provider, every provider
      down, too little sourced - fails the stage with that reason. "Nobody
      could research it" is reported, never recorded as "it needed none".
    - Subject research (facts a narration script may state) runs as well for
      concepts flagged ``requires_subject_research``.

    ``question`` is research on demand: after the sweep, one question the
    creator asked is searched and its sourced answers join the findings, and
    the production directives are re-derived so the answer can change the
    build. A YouTube link in place of a question is studied directly
    (``youtube_intel.analyze_reference``). ``creative`` reads whatever exists
    here; it never re-runs this.

    Competitor intelligence (``youtube_intel``) runs beside the sweep
    whenever a YouTube key is configured: measured statistics, thumbnail
    pixels and aggregated audience comments, filed as findings that keep
    their basis. Its outcome is recorded in ``status.youtube_intelligence``
    either way, so "it did not run" is visible rather than silent.

    A production with no concept gets one adopted from its own details
    (``creative_profile.ensure_concept``); only a production that says
    nothing about itself fails, asking the creator to name its niche.
    """
    with project_lock(video_id):
        pdir = project_dir(video_id)
        metadata_path = pdir / "metadata.json"
        if not metadata_path.is_file():
            log.error("Not a project (missing metadata.json): %s", pdir)
            return StageResult(False, 1, f"not a project: {video_id}")

        metadata = json.loads(metadata_path.read_text())
        status = metadata.setdefault("status", {})

        def fail(key, message):
            status[key] = "FAILED"
            status["research_error"] = message
            save_metadata(pdir, metadata)
            log.error("Research failed: %s", message)
            return StageResult(False, 1, f"research failed: {message}")

        notes = []
        concept_id = concept_id or (metadata.get("experiment") or {}).get("concept_id")
        concept = _load_concept(concept_id) if concept_id else None
        if concept is None:
            try:
                concept = creative_profile.ensure_concept(video_id)
            except creative_profile.ProfileError as e:
                return fail("competitor_research", str(e))
            concept_id = concept["id"]
            # Adoption linked the concept in metadata.json; continue from that.
            metadata = json.loads(metadata_path.read_text())
            status = metadata.setdefault("status", {})
            log.info("No concept was linked; adopted one from this production's "
                     "own details (niche %s)", concept["niche"])
            notes.append(f"concept adopted from the production (niche {concept['niche']})")

        pending = metadata.get("profile_pending") or {}
        if pending.get("force_research"):
            log.info("The creative profile changed (%s); researching again",
                     ", ".join(pending.get("changed") or []))
            force = True
        subject_artifact = None
        if concept.get("requires_subject_research"):
            try:
                subject_artifact = subject_research.research_subject(
                    video_id, concept, force=force)
            except subject_research.SubjectResearchError as e:
                return fail("subject_research", str(e))
            status["subject_research"] = "OK"
            log.info("Subject research: %d sourced fact(s) from %d source(s) via %s",
                     len(subject_artifact["facts"]), len(subject_artifact["sources"]),
                     subject_artifact["provider"])
            notes.append(f"{len(subject_artifact['facts'])} sourced fact(s)")

        research_brief = research.load_brief(video_id)
        if research_brief is None:
            try:
                research_brief = research.save_brief(
                    video_id, research.brief_from_concept(concept))
            except research.ResearchError as e:
                return fail("competitor_research", f"no research brief could be written: {e}")
            log.info("No research brief yet; wrote one from concept %s", concept_id)
            notes.append("research brief written from the concept")

        explicit = _explicitly_requested_research(research_brief)
        # The format sharpens the sweep's queries; carried in memory only.
        run_brief = dict(research_brief, content_format=concept.get("content_format"))
        sweep_error = None
        try:
            findings_artifact = research.research_project(
                video_id, run_brief, force=force)
        except research.ResearchError as e:
            if explicit:
                log.error("Named in the brief: %s", "; ".join(explicit))
                return fail("competitor_research", f"{e}. {_research_setup_hint()}")
            sweep_error = str(e)
            findings_artifact = None

        intel = _run_youtube_intelligence(video_id, run_brief, concept, status, force)
        if intel is not None:
            findings_artifact = research.merge_findings(
                video_id, youtube_intel.findings_from(video_id, intel),
                "youtube-intelligence", brief=run_brief,
                extra={"intelligence": {"analyzed_utc": intel.get("analyzed_utc"),
                                        "videos": len(intel.get("videos") or []),
                                        "compared": intel.get("compared")}})
            notes.append(f"competitor intelligence from {len(intel.get('videos') or [])} "
                         "YouTube video(s)")
        if findings_artifact is None:
            reason = sweep_error or "no findings"
            if status.get("youtube_intelligence_error"):
                reason += f"; YouTube intelligence: {status['youtube_intelligence_error']}"
            return fail("competitor_research", f"{reason}. {_research_setup_hint()}")
        if sweep_error:
            log.warning("Web research failed (%s); continuing on competitor "
                        "intelligence alone", sweep_error)
        log.info("Audience/format research: %d finding(s) via %s; topics covered: %s",
                 len(findings_artifact["findings"]), findings_artifact["provider"],
                 ", ".join(findings_artifact.get("topics_covered") or []) or "none")
        for topic in findings_artifact.get("topics_uncovered") or []:
            log.warning("No sourced findings for requested topic %r", topic)
        if findings_artifact.get("reference_only"):
            log.warning("Only background reference answered; nothing here says what "
                        "competing videos do. %s", _research_setup_hint())
        notes.append(f"{len(findings_artifact['findings'])} research finding(s) via "
                     f"{findings_artifact['provider']}")

        if question and youtube_intel.is_youtube_url(question):
            link = question.strip()
            try:
                reference = youtube_intel.analyze_reference(video_id, link, force=force)
            except youtube_intel.IntelError as e:
                return fail("research_question", f"could not study {link}: {e}")
            found = youtube_intel.findings_from(video_id, reference["patterns"], question=link)
            asked = (findings_artifact.get("questions") or []) + [{
                "question": link, "asked_utc": utc_now(),
                "provider": "youtube-intelligence", "findings": len(found)}]
            findings_artifact = research.merge_findings(
                video_id, found, "youtube-intelligence", extra={"questions": asked})
            log.info("Studied %s: %d measured finding(s)", link, len(found))
            notes.append(f"{len(found)} finding(s) from the linked {reference['kind']}")
        elif question:
            try:
                findings_artifact = research.research_question(
                    video_id, question, force=force)
            except research.ResearchError as e:
                return fail("research_question", str(e))
            asked = findings_artifact["questions"][-1]
            log.info("Question %r: %d sourced answer(s) via %s",
                     asked["question"], asked["findings"], asked["provider"])
            notes.append(f"{asked['findings']} answer(s) to your question")

        # What the findings change about the build, derived now so the
        # storyboard and audio stages read a decision rather than
        # re-interpreting prose. Empty is a valid outcome.
        spec_raw = json.loads((pdir / "video_spec.json").read_text())
        directives = research.save_directives(
            video_id, research.production_directives(
                findings_artifact, brief=research_brief,
                target_seconds=spec_raw.get("duration_seconds")))
        if directives["decisions"]:
            log.info("Research changes %d production parameter(s): %s",
                     len(directives["decisions"]),
                     ", ".join(f"{d['parameter']}={d['value']}"
                               for d in directives["decisions"]))
            notes.append(f"{len(directives['decisions'])} production directive(s)")
        else:
            log.info("Findings say nothing that changes a production "
                     "parameter; stage defaults stand.")

        status["competitor_research"] = "OK"
        status.pop("research_question", None)
        status.pop("research_error", None)
        if pending.get("force_research"):
            pending["force_research"] = False
            metadata["profile_pending"] = pending
            if not pending.get("force_creative"):
                metadata.pop("profile_pending", None)
        save_metadata(pdir, metadata)
        log.info("Now run: ./content-machine creative %s", video_id)
        return StageResult(True, 0, "; ".join(notes),
                           {"artifact": subject_artifact, "findings": findings_artifact})


def _run_youtube_intelligence(video_id, brief, concept, status, force):
    """Competitor intelligence, or None - with the reason recorded either way."""
    if not youtube_intel.enabled():
        status["youtube_intelligence"] = "UNAVAILABLE"
        status["youtube_intelligence_error"] = youtube_intel.unavailable_reason()
        log.warning("YouTube intelligence skipped: %s", status["youtube_intelligence_error"])
        return None
    try:
        intel = youtube_intel.analyze(video_id, brief, concept, force=force,
                                      target_seconds=intended_seconds(video_id, concept))
    except youtube_intel.IntelError as e:
        status["youtube_intelligence"] = "FAILED"
        status["youtube_intelligence_error"] = str(e)
        log.warning("YouTube intelligence failed: %s", e)
        return None
    status["youtube_intelligence"] = "OK"
    status.pop("youtube_intelligence_error", None)
    log.info("YouTube intelligence: %d video(s), %d thumbnail(s) measured, %d "
             "opportunit(ies)", len(intel.get("videos") or []),
             intel.get("thumbnails_measured") or 0, len(intel.get("opportunities") or []))
    return intel


def intended_seconds(video_id, concept=None):
    """How long this production is meant to be - the full length an excerpt
    stands in for, else the concept's stated length, else the spec's."""
    pdir = project_dir(video_id)
    try:
        metadata = json.loads((pdir / "metadata.json").read_text())
        full = (metadata.get("experiment") or {}).get("full_length_seconds")
        if full:
            return float(full)
    except (OSError, json.JSONDecodeError, TypeError, ValueError):
        pass
    if concept and concept.get("video_length_minutes"):
        return float(concept["video_length_minutes"]) * 60.0
    try:
        return float(json.loads((pdir / "video_spec.json").read_text())["duration_seconds"])
    except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError):
        return None


def _research_setup_hint():
    """Where research would come from on this host, in one sentence."""
    chain = subject_research.provider_status().get("chain") or []
    ready = [c["name"] for c in chain if c.get("ready")]
    if ready:
        return f"Sources available now: {', '.join(ready)}; retry, or ask a narrower question."
    return ("No research source is available: set SEARCH_PROVIDER=auto with a free "
            "YOUTUBE_API_KEY or BRAVE_API_KEY (or SEARXNG_URL), then run research again.")


def _explicitly_requested_research(brief):
    """What this brief asked for by name, if anything.

    A brief carrying only a niche is a hint: research it if a provider
    exists. A brief that names seed references or specific research topics
    is an instruction, and an instruction that cannot be carried out is a
    stage failure, not a warning.
    """
    named = []
    for ref in brief.get("seed_references") or []:
        value = (ref.get("value") or "").strip()
        if value:
            named.append(f"{ref.get('type') or 'seed'} {value}")
    for topic in brief.get("research_topics") or []:
        named.append(f"topic {topic}")
    return named


def cmd_research(args):
    return run_research(args.video_id, concept_id=args.concept_id, force=args.force,
                        question=args.question).exit_code


def run_creative(video_id, force=False):
    """Fill in title, script, description, image direction and the
    executable audio plan from the project's linked concept.

    Deliberately mirrors run_audio/run_visuals: it edits metadata fields,
    not gate inputs. It never touches provenance.images.production_grade -
    that claim stays a human act, exactly as it does everywhere else in this
    module.
    """
    with project_lock(video_id):
        pdir = project_dir(video_id)
        spec_path = pdir / "video_spec.json"
        metadata_path = pdir / "metadata.json"
        if not spec_path.is_file() or not metadata_path.is_file():
            log.error("Not a project (missing video_spec.json/metadata.json): %s", pdir)
            return StageResult(False, 1, f"not a project: {video_id}")

        spec_raw = json.loads(spec_path.read_text())
        metadata = json.loads(metadata_path.read_text())

        concept_id = (metadata.get("experiment") or {}).get("concept_id")
        concept = _load_concept(concept_id) if concept_id else None
        if concept is None:
            # The creative brief is generated from a concept's own fields,
            # never invented: one is adopted from what this production says
            # about itself, or the creator is asked for its niche.
            try:
                concept = creative_profile.ensure_concept(video_id)
            except creative_profile.ProfileError as e:
                log.error("No concept: %s", e)
                return StageResult(False, 1, f"no concept: {e}")
            concept_id = concept["id"]
            metadata = json.loads(metadata_path.read_text())

        subject = None
        if concept.get("requires_subject_research"):
            subject = subject_research.load_subject_research(video_id)
            if subject is None:
                log.error(
                    "%s requires source-backed subject research, and none is "
                    "cached. Run `./content-machine research %s` first - a "
                    "creative brief must not invent facts from model memory.",
                    concept_id, video_id)
                return StageResult(False, 1, "subject research required first")

        research_brief = _creative_research_brief(video_id, metadata)
        findings = research.load_findings(video_id)

        # Everything this stage writes is already there: reuse it instead of
        # paying for an LLM call whose every answer would be discarded. A
        # revision (or --force) clears exactly the fields it wants redone.
        existing_title = metadata.get("selected_title")
        if (not force and existing_title and existing_title != PLACEHOLDER_TITLE
                and metadata.get("description") and "script" in metadata
                and (metadata.get("visual_plan") or {}).get("prompt")
                and ((metadata.get("audio_plan") or {}).get("composition") or {}).get("layers")):
            log.info("Creative brief already complete; reusing it (no LLM call)")
            return StageResult(True, 0, "creative brief reused",
                               {"selected_title": existing_title, "reused": True})

        target_seconds = spec_raw.get("duration_seconds")
        try:
            brief = creative_mod.generate_brief(
                concept, target_seconds, subject_research=subject,
                research_brief=research_brief, findings=findings,
                intelligence=youtube_intel.load_intel(video_id))
        except creative_mod.CreativeError as e:
            log.error("Creative brief failed: %s", e)
            return StageResult(False, 1, str(e))

        placeholder_title = not metadata.get("selected_title") or metadata["selected_title"] == PLACEHOLDER_TITLE
        brief_title = natural_title(brief["title"], fallback=PLACEHOLDER_TITLE)
        if placeholder_title or force:
            metadata["selected_title"] = brief_title
            metadata.setdefault("title_candidates", [])
            if brief_title not in metadata["title_candidates"]:
                metadata["title_candidates"].append(brief_title)
        else:
            # An older project carrying "Main | Qualifier | 6 Minutes" is
            # repaired in place on the next creative pass rather than left to
            # publish a runtime no render was ever checked against.
            repaired = natural_title(metadata["selected_title"],
                                     fallback=metadata["selected_title"])
            if repaired != metadata["selected_title"]:
                log.info("Title normalised: %r -> %r",
                         metadata["selected_title"], repaired)
                metadata["selected_title"] = repaired
        metadata["title_candidates"] = [
            natural_title(t, fallback=t) for t in (metadata.get("title_candidates") or [])]
        if not metadata.get("description") or force:
            metadata["description"] = brief["description"]
        if not metadata.get("script") or force:
            metadata["script"] = brief["narration_script"]

        visual_plan = metadata.setdefault("visual_plan", {})
        if not visual_plan.get("prompt") or force:
            visual_plan["prompt"] = brief["image_prompt"]
            visual_plan["negative_prompt"] = brief["negative_prompt"]
            visual_plan["style"] = creative_mod.pick_procedural_style(concept)

        audio_plan = metadata.setdefault("audio_plan", {})
        if not (audio_plan.get("composition") or {}).get("layers") or force:
            routed = creative_mod.route_audio(
                concept, target_seconds, brief["narration_script"],
                mood=brief.get("audio_mood"), findings=findings)
            composition = routed["composition"]
            # The decision record is kept whether or not a plan came out of
            # it: "no music source was available" is exactly the case
            # somebody later needs to be able to read.
            audio_plan["direction"] = routed["direction"]
            direction = routed["direction"]
            log.info("Audio direction: this concept needs %s - %s",
                     direction["kind"], direction["kind_reasoning"])
            if composition is None:
                log.warning(
                    "No audio source available for requirement '%s' "
                    "(concept '%s'): %s",
                    concept.get("audio_source_requirement"), concept_id,
                    direction.get("blocked_reason", "nothing applicable"))
            else:
                chosen = direction.get("chosen") or {}
                log.info("Audio source: %s via the %r provider (%s, %s)",
                         chosen.get("source"), chosen.get("provider"),
                         chosen.get("rights"), chosen.get("cost"))
                if chosen.get("production_grade_capable") is False:
                    log.warning(
                        "This source cannot be production-grade %s: %s. "
                        "Review stays blocked until a human listens and "
                        "records a judgement (`audio-grade`).",
                        direction["kind"], chosen.get("detail"))
                design, composition = _design_soundscape(
                    concept, composition, target_seconds, direction,
                    mood=brief.get("audio_mood"),
                    findings=findings, directives=research.load_directives(video_id))
                if design:
                    audio_plan["design"] = design
                audio_plan["composition"] = composition

        save_metadata(pdir, metadata)
        log.info("Creative brief written: title=%r", metadata["selected_title"])
        return StageResult(True, 0, "creative brief written",
                            {"selected_title": metadata["selected_title"]})


def _sound_research_block(findings, directives):
    """What sourced research says about this niche's sound, for the design
    pass. The emphasis line is a directive - layers sources actually named -
    and is stated as such so the model treats it as evidence, not taste."""
    lines = []
    emphasis = ((directives or {}).get("values") or {}).get("audio_emphasis")
    if emphasis:
        lines.append(
            "Sourced research about this niche names these sound layers: "
            + ", ".join(emphasis)
            + ". Build around them where the catalogue above allows it.")
    digest = research.findings_digest(
        {"findings": [f for f in ((findings or {}).get("findings") or [])
                      if f.get("topic") == "audio"]}, max_per_topic=6)
    if digest:
        lines.append("Sourced observations about audio in this niche:\n" + digest)
    if not lines:
        return ""
    return "\n".join(lines) + "\n"


def _design_soundscape(concept, composition, target_seconds, direction, mood=None,
                       findings=None, directives=None):
    """Shape a routed composition into a designed soundscape.

    Fail-soft on purpose, and only in one direction: when the design pass
    cannot run (no LLM configured, the call failed, a reply we could not
    read) the routed composition is used exactly as routed. That is the
    behaviour this pipeline had before sound design existed, so the failure
    mode is "less designed", never "no audio" and never "a layer nobody
    chose". The reason is recorded either way.
    """
    if not composition or not composition.get("layers"):
        return None, composition
    chosen = direction.get("chosen") or {}
    bed_description = (f"{chosen.get('source', 'unknown source')} via the "
                       f"{chosen.get('provider')!r} provider - "
                       f"{chosen.get('detail', '')}")
    try:
        design = sound_design.design_soundscape(
            concept, target_seconds, kind=direction.get("kind"), mood=mood,
            bed_description=bed_description,
            research_block=_sound_research_block(findings, directives))
    except Exception as exc:  # noqa: BLE001 - recorded, never fatal
        log.warning("Sound design pass unavailable (%s); using the routed "
                    "composition unshaped.", exc)
        return {"status": "unavailable", "reason": str(exc),
                "listening_context": sound_design.infer_listening_context(
                    concept, direction.get("kind"))}, composition

    designed = sound_design.compile_soundscape(design, composition, target_seconds)
    if designed is None:
        return design, composition
    design["status"] = "designed"
    log.info("Sound design (%s): %s", design.get("listening_context"),
             design.get("intent") or "no stated intent")
    for entry in design.get("ambience", []):
        log.info("  ambience %-16s %+.0f dB  %s", entry["element"],
                 entry["gain_db"], entry.get("reason", ""))
    for entry in design.get("detail", []):
        log.info("  event    %-16s %+.0f dB every %.0fs  %s", entry["element"],
                 entry["gain_db"], entry["every_seconds"], entry.get("reason", ""))
    for unmet in design.get("wanted_but_unavailable", []):
        log.warning("  sound design wanted something this build has not got: %s", unmet)
    return design, designed


def cmd_creative(args):
    return run_creative(args.video_id, force=args.force).exit_code


def run_audio(video_id, duration=None):
    """Compose this project's audio track from its declared audio plan.

    Deliberately does not use load_project(): the audio file is what we are
    about to create, so full project validation cannot pass yet.
    """
    with project_lock(video_id):
        pdir = project_dir(video_id)
        spec_path = pdir / "video_spec.json"
        metadata_path = pdir / "metadata.json"
        if not spec_path.is_file() or not metadata_path.is_file():
            log.error("Not a project (missing video_spec.json/metadata.json): %s", pdir)
            return StageResult(False, 1, f"not a project: {video_id}")

        spec_raw = json.loads(spec_path.read_text())
        metadata = json.loads(metadata_path.read_text())
        plan = dict((metadata.get("audio_plan") or {}).get("composition") or {})
        if not plan.get("layers"):
            log.error("No audio plan to build. Set metadata.audio_plan.composition.layers")
            log.error("Providers available: %s", ", ".join(sorted(audio_mod.PROVIDERS)))
            return StageResult(False, 1, "no audio plan to build")

        # Audio length follows the video unless the plan overrides it.
        plan.setdefault("target_seconds", spec_raw.get("duration_seconds"))
        if duration:
            plan["target_seconds"] = float(duration)

        # The owner's own music, ambience or effects stand in for the
        # synthesised layers they were chosen instead of. Applied to the
        # plan, not to the composer: the plan is what the digest, the
        # manifest and the production-grade judgement are all about, so an
        # owner track has to be visible in it.
        plan, owner_audio = ownermedia_mod.apply_audio_plan(plan, metadata, pdir)
        if owner_audio:
            for role, record in owner_audio.items():
                log.info("Audio: owner %s (%s) replaces %s", role,
                         ", ".join(record["added"]),
                         ", ".join(record["replaced"]) or "nothing generated")

        (pdir / "audio").mkdir(parents=True, exist_ok=True)
        output_path = pdir / "audio" / "track.wav"
        try:
            manifest = audio_mod.compose(plan, output_path)
        except audio_mod.AudioError as e:
            metadata.setdefault("status", {})["audio"] = "FAILED"
            save_metadata(pdir, metadata)
            log.error("Audio composition failed with %d problem(s):", len(e.problems))
            for p in e.problems:
                log.error("  - %s", p)
            return StageResult(False, 1, "audio composition failed")

        (pdir / "audio" / "audio_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")

        # Point the render contract at the track we just built.
        spec_raw.setdefault("audio", {})["file"] = "audio/track.wav"
        spec_path.write_text(json.dumps(spec_raw, indent=2) + "\n")

        providers = sorted({layer["provider"] for layer in manifest["layers"]})
        direction = (metadata.get("audio_plan") or {}).get("direction") or {}
        chosen = direction.get("chosen") or {}
        previous = (metadata.get("provenance") or {}).get("audio") or {}
        metadata["status"]["audio"] = "OK"
        audio_prov = {
            "provider": "+".join(providers),
            "model": next((l.get("voice") for l in manifest["layers"] if l.get("voice")), None),
            "notes": f"composed locally: {len(manifest['layers'])} layer(s)",
            "commercial_use_cleared": manifest["commercial_use_cleared"],
            "attributions_required": manifest["attributions_required"],
            "quality": manifest.get("quality"),
            # What was measured in the finished file and what that means
            # against this listening context's criteria. Kept in provenance
            # so the review surface can show a reviewer the numbers behind
            # a finding instead of only the finding's wording.
            "measurement": manifest.get("measurement"),
            "assessment": manifest.get("assessment"),
            "listening_context": ((manifest.get("assessment") or {})
                                  .get("criteria", {}).get("listening_context")),
            # Carried from the routing decision so the gate can ask "could
            # this source be production-grade at all" without re-deriving
            # the answer from provider names.
            "kind": direction.get("kind"),
            "source": chosen.get("source"),
            "production_grade_capable": chosen.get("production_grade_capable"),
        }
        if owner_audio:
            # Recorded, not graded. Owner audio removes the reason a track
            # is *known* to be a synthesised stand-in, but whether it is
            # good enough to publish remains a person's verdict - and an
            # absent verdict still blocks review, exactly as before.
            audio_prov["owner_media"] = owner_audio
        # A human's judgement survives a re-render of the same plan and is
        # discarded by a different one - the same rule images follow.
        if previous.get("production_grade") is not None:
            same_plan = previous.get("plan_digest") == _audio_plan_digest(plan)
            audio_prov["production_grade"] = (
                previous["production_grade"] if same_plan else None)
            if same_plan:
                for key in ("graded_by", "graded_utc", "grade_notes"):
                    if previous.get(key) is not None:
                        audio_prov[key] = previous[key]
            else:
                log.info("Audio plan changed since it was graded; the "
                         "previous production-grade judgement no longer applies.")
        audio_prov["plan_digest"] = _audio_plan_digest(plan)
        metadata["provenance"]["audio"] = audio_prov
        save_metadata(pdir, metadata)

        log.info("Audio: %s (%.3fs, mean %.1f dB)",
                 output_path, manifest["actual_seconds"], manifest["mean_volume_db"])
        if not manifest["commercial_use_cleared"]:
            log.warning("Audio is NOT cleared for commercial use.")
        for attribution in manifest["attributions_required"]:
            log.info("Attribution required: %s", attribution)
        quality = manifest.get("quality") or {}
        for warning in quality.get("warnings", []):
            log.warning("Audio quality: %s", warning)
        for advisory in quality.get("advisories", []):
            log.info("Audio advisory: %s", advisory)
        measured = manifest.get("measurement") or {}
        if measured.get("integrated_lufs") is not None:
            log.info("Audio measured: %.1f LUFS, true peak %.1f dBFS, "
                     "range %.1f LU (%s) - assessment %s",
                     measured["integrated_lufs"],
                     measured.get("true_peak_dbfs", float("nan")),
                     measured.get("loudness_range_lu", float("nan")),
                     measured.get("measured_window", "full"),
                     (manifest.get("assessment") or {}).get("verdict", "UNKNOWN"))
        log.info("Now run: ./content-machine run %s", video_id)
        return StageResult(True, 0, "audio composed", {"output_path": str(output_path)})


def _audio_plan_digest(plan):
    """Fingerprint of the audio plan a judgement was made about.

    A human listened to a specific track. Re-rendering the same plan
    reproduces it; changing the plan does not, and silently keeping the old
    verdict would be claiming somebody approved audio they never heard.
    """
    blob = json.dumps(plan, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(blob).hexdigest()


def cmd_audio(args):
    return run_audio(args.video_id, duration=args.duration).exit_code


def _use_owner_plates(pdir, metadata, entries):
    """The owner's own stills as this project's image set, nothing generated.

    The plate path cycles whatever is in ``images/``, so the selection is
    linked in there under its content-addressed name. Footage is refused
    rather than quietly dropped: a clip needs a scene timeline to live in,
    which this path does not have, and silently using only the stills would
    produce a video missing shots the owner chose.
    """
    footage = [entry for entry in entries if entry["kind"] != "image"]
    if footage:
        log.error("This production cycles a set of stills and has no scene "
                  "timeline, so %d selected clip(s) cannot be used. Build a "
                  "storyboard for it, or select stills only.", len(footage))
        return StageResult(False, 1, "footage needs a scene timeline",
                           {"footage": [e["asset_id"] for e in footage]})
    images_dir = pdir / "images"
    images_dir.mkdir(parents=True, exist_ok=True)
    used = []
    for entry in entries:
        staged = pdir / entry["staged_path"]
        if not staged.is_file():
            log.error("Selected media is missing from the project: %s", entry["staged_path"])
            return StageResult(False, 1, "selected media is missing")
        destination, _ = ingest(staged, images_dir)
        used.append(str(destination.relative_to(pdir)))
    images_prov = metadata.setdefault("provenance", {}).setdefault("images", {})
    previous = sorted(images_prov.get("scene_images") or [])
    images_prov.update({
        "provider": OWNER_MEDIA_PROVIDER,
        "model": None,
        "notes": f"{len(used)} image(s) chosen by the owner from their own library",
        "scene_images": sorted(used),
        "owner_asset_ids": [entry["asset_id"] for entry in entries],
    })
    # The pictures changed, so an earlier judgement about different ones no
    # longer applies. Never set to true here - that stays a person's claim.
    if previous != sorted(used):
        images_prov["production_grade"] = None
    metadata.setdefault("status", {})["visuals"] = "OK"
    save_metadata(pdir, metadata)
    log.info("Visuals: %d image(s) from your own library; nothing generated", len(used))
    return StageResult(True, 0, "owner media used for the visuals",
                       {"images": used, "generated": 0})


def run_visuals(video_id, prompt=None, negative=None, count=None, width=None,
                 height=None, seed=None, model=None, style=None, depicted=False):
    """Generate this project's images through the provider router.

    Deliberately mirrors run_audio: the assets are what we are about to
    create, so full project validation cannot pass yet.

    The provider actually used is recorded in provenance, and
    ``production_grade`` is never set to true here. A machine can establish
    that an image is procedural (and therefore not production-grade); it
    cannot establish the opposite. Affirming a real asset stays a human act,
    which is what keeps READY_FOR_REVIEW a meaningful boundary.
    """
    with project_lock(video_id):
        pdir = project_dir(video_id)
        spec_path = pdir / "video_spec.json"
        metadata_path = pdir / "metadata.json"
        if not spec_path.is_file() or not metadata_path.is_file():
            log.error("Not a project (missing video_spec.json/metadata.json): %s", pdir)
            return StageResult(False, 1, f"not a project: {video_id}")

        spec_raw = json.loads(spec_path.read_text())
        metadata = json.loads(metadata_path.read_text())
        plan = (metadata.get("visual_plan") or {})

        # A production whose pictures the owner chose has nothing to
        # generate. This is the plate path's counterpart to run_scenes: the
        # chosen stills become the image set the renderer cycles.
        owner_visuals = ownermedia_mod.visuals(metadata)
        if owner_visuals:
            return _use_owner_plates(pdir, metadata, owner_visuals)

        prompt = prompt or plan.get("prompt")
        if not prompt:
            log.error("No prompt. Pass --prompt or set metadata.visual_plan.prompt")
            return StageResult(False, 1, "no prompt")

        # Whether depicted imagery is mandatory is a property of the concept, not
        # a flag the caller guesses at. If the concept says procedural plates are
        # unacceptable, abstract-only providers are not candidates - otherwise we
        # would generate assets the publication gate is guaranteed to reject.
        concept_id = (metadata.get("experiment") or {}).get("concept_id")
        concept = _load_concept(concept_id) if concept_id else None
        if depicted:
            require_depicted = True
        elif concept is not None:
            require_depicted = not concept.get("procedural_visuals_acceptable", False)
        else:
            require_depicted = False

        request = generation.GenerationRequest(
            prompt=prompt,
            negative_prompt=negative or plan.get("negative_prompt"),
            width=width or spec_raw.get("width", 1920),
            height=height or spec_raw.get("height", 1080),
            count=count or plan.get("count", 1),
            seed=seed if seed is not None else plan.get("seed", 20260827),
            model=model or plan.get("model"),
            style=style or plan.get("style", "deep-night"),
            require_depicted=require_depicted,
        )

        if require_depicted:
            log.info("concept requires depicted imagery; abstract-only providers excluded")
        router = generation.Router()
        try:
            job = router.generate(request, pdir / "images")
        except generation.GenerationError as e:
            for attempt in e.attempts:
                log.info("  - %s: %s - %s", attempt["provider"], attempt["outcome"],
                         attempt.get("detail", ""))
            if require_depicted:
                queued = _defer_to_gpu_worker(request, pdir / "images", video_id,
                                              label=prompt[:80])
                blocked = _remote_job_blocked(queued)
                if queued and not blocked:
                    metadata.setdefault("status", {})["visuals"] = VISUALS_WAITING_FOR_GPU
                    save_metadata(pdir, metadata)
                    return _waiting_for_gpu_result([queued], "visuals")
                if blocked:
                    log.error(blocked)
            metadata.setdefault("status", {})["visuals"] = "FAILED"
            save_metadata(pdir, metadata)
            log.error("Visual generation failed: %s", e)
            if require_depicted:
                log.error("Bring ComfyUI online (COMFYUI_URL), enroll a GPU worker "
                          "(./content-machine worker enroll), or configure an image API.")
            return StageResult(False, 1, "visual generation failed")

        provider = job["provider"]
        depicted = job.get("produces_depicted", False)
        metadata.setdefault("status", {})["visuals"] = "OK"
        images_prov = metadata.setdefault("provenance", {}).setdefault("images", {})
        # A production-grade claim is about specific assets. If this run produced
        # different ones, any earlier claim no longer describes what is on disk,
        # so it is cleared rather than inherited. A reused job means the assets
        # are unchanged, and an existing claim still stands.
        new_assets = images_prov.get("job_id") != job["job_id"]
        images_prov.update({
            "provider": provider,
            "model": job.get("model"),
            "job_id": job["job_id"],
            "provider_job_id": job.get("provider_job_id"),
            "generated_at": job.get("completed_at"),
            "cost_usd": job.get("cost_usd"),
            "notes": job.get("notes") or f"generated via {provider}",
        })
        if not depicted:
            # An abstract-only provider is decisive evidence AGAINST production
            # grade, so record it. The reverse is not inferable: a machine cannot
            # certify that an image is a good asset, so a depicted provider leaves
            # the claim for a human and review stays blocked until they make it.
            images_prov["production_grade"] = False
        elif new_assets:
            images_prov["production_grade"] = None
        save_metadata(pdir, metadata)

        log.info("Visuals: %d asset(s) via %s (job %s)",
                 len(job["assets"]), provider, job["job_id"])
        for asset in job["assets"]:
            log.info("  %s", asset)
        if not depicted:
            log.warning("%s produces abstract plates, not depicted imagery; "
                        "production_grade recorded as false.", provider)
        elif images_prov.get("production_grade") is not True:
            log.info("Set provenance.images.production_grade once you have "
                     "reviewed these assets; review is blocked until you do.")
        log.info("Now run: ./content-machine run %s", video_id)
        return StageResult(True, 0, "visuals generated", {"job_id": job["job_id"]})


def cmd_visuals(args):
    return run_visuals(
        args.video_id, prompt=args.prompt, negative=args.negative, count=args.count,
        width=args.width, height=args.height, seed=args.seed, model=args.model,
        style=args.style, depicted=args.depicted).exit_code


def run_storyboard(video_id, niche=None, scene_count=None, source_width=None,
                    source_height=None, force=False):
    """Derive this project's scene plan from its script and format profile.

    Editorial planning only, exactly like run_creative: it writes the plan
    and a summary into metadata, and touches no gate input. In particular it
    never sets provenance.images.production_grade.
    """
    with project_lock(video_id):
        pdir = project_dir(video_id)
        spec_path = pdir / "video_spec.json"
        metadata_path = pdir / "metadata.json"
        if not spec_path.is_file() or not metadata_path.is_file():
            log.error("Not a project (missing video_spec.json/metadata.json): %s", pdir)
            return StageResult(False, 1, f"not a project: {video_id}")

        spec_raw = json.loads(spec_path.read_text())
        metadata = json.loads(metadata_path.read_text())
        concept_id = (metadata.get("experiment") or {}).get("concept_id")
        concept = _load_concept(concept_id) if concept_id else None

        profile = None
        if niche:
            profile = research.load_profile(niche)
            if profile is None:
                log.warning("No format profile for niche %r; using defaults. "
                            "Build one with: ./content-machine research profile "
                            "--niche %s", niche, niche)

        directives = research.load_directives(video_id) or {}
        # The creative style's pacing and editing join research's directives:
        # a style the creator chose overrides research, an inferred one only
        # fills what research left unsaid (creative_profile.merge_directives).
        values, style_applied = creative_profile.merge_directives(
            directives.get("values"), concept, spec_raw.get("duration_seconds"),
            storyboard_mod.default_seconds_per_scene(
                float(spec_raw.get("duration_seconds") or 60)))
        if style_applied:
            directives = dict(directives, decisions=list(directives.get("decisions") or [])
                              + style_applied)
            log.info("Creative style sets %s", ", ".join(
                f"{d['parameter']}={d['value']}" for d in style_applied))
        try:
            board = storyboard_mod.build_storyboard(
                video_id, metadata, spec_raw, profile=profile,
                scene_count=scene_count,
                source_width=source_width, source_height=source_height,
                directives=values)
        except storyboard_mod.StoryboardError as e:
            log.error("Storyboard could not be built:")
            for problem in e.problems:
                log.error("  - %s", problem)
            return StageResult(False, 1, "storyboard could not be built")

        # Carry forward images already generated for an identical request. The
        # request digest is the same key the generation job store uses, so a
        # rebuild that does not change a scene keeps its GPU work.
        existing = storyboard_mod.load(video_id)

        # Which scenes depict what, and the identity every scene shares.
        # The gating is unchanged: a concept whose product *is* an abstract
        # plate (procedural_visuals_acceptable) deliberately holds one
        # picture, and nothing here second-guesses that. What changed is
        # what the other two branches produce - a compiled prompt carrying
        # the video's palette, light, materials, camera and framing, rather
        # than a free-text base prompt with a fragment stapled on.
        environments = None
        motifs = None
        if concept and concept.get("requires_subject_research"):
            subject = subject_research.load_subject_research(video_id)
            if subject is None:
                log.error(
                    "%s requires source-backed subject research, and none is "
                    "cached. Run `./content-machine research %s` first - a "
                    "storyboard must not invent scene visuals from model memory.",
                    concept_id, video_id)
                return StageResult(False, 1, "subject research required first")
            if existing and existing.get("scene_motifs") and not force:
                motifs = existing["scene_motifs"]
                log.info("Reusing %d cached scene motif(s)", len(motifs))
            else:
                try:
                    motifs = creative_mod.generate_scene_motifs(
                        concept, subject, board["scenes"],
                        base_prompt=board.get("visual_plan_prompt", ""))
                except creative_mod.CreativeError as e:
                    log.error("Scene motif generation failed: %s", e)
                    return StageResult(False, 1, "scene motif generation failed")
            # Facts-grounded: what each scene depicts was decided by sourced
            # research, so those motifs *are* the environments, one per
            # scene. The direction contributes only the identity around them.
            environments = [{"slug": scene["scene_id"],
                             "description": motifs[scene["scene_id"]]}
                            for scene in board["scenes"]
                            if motifs.get(scene["scene_id"])]
        elif concept and not concept.get("procedural_visuals_acceptable", False):
            # No sourced facts to depict, but the concept still needs real
            # imagery: reusing one fixed base prompt across every scene is
            # exactly the generic/repetitive-visuals failure this branch
            # exists to avoid.
            pass

        # A direction is compiled whenever this video has more than one shot,
        # including for procedural plates: the plate generator varies what it
        # draws per distinct prompt, so one prompt repeated across two hundred
        # scenes is two hundred copies of the same picture. The single-shot
        # case - the deliberately held frame - still gets no direction.
        if concept and (environments is not None
                        or not concept.get("procedural_visuals_acceptable", False)
                        or (len(board["scenes"]) > 1 and not holds_one_frame(concept))):
            direction = _visual_direction(
                video_id, metadata, concept, board, spec_raw,
                environments=environments, force=force)
            if direction and visual_direction.is_usable(direction):
                style = generation.Router().prompt_style(
                    generation.GenerationRequest(prompt="", require_depicted=True))
                prompts, negative, plan = visual_direction.compile_scene_prompts(
                    direction, board["scenes"], style=style,
                    base_negative=(metadata.get("visual_plan") or {}).get("negative_prompt"),
                    max_distinct=distinct_image_budget())
                by_slug = {env["slug"]: env for env in direction["environments"]}
                intents = {entry["scene_id"]: by_slug[entry["environment"]]["description"]
                           for entry in plan}
                storyboard_mod.apply_scene_prompts(board, prompts, negative, intents)
                board["visual_direction"] = direction
                board["shot_plan"] = plan
                board["prompt_style"] = style
                board["scene_motifs"] = intents
                log.info("Visual direction: %d environment(s), %d distinct "
                         "picture(s) across %d scene(s), %r prompt dialect",
                         len(direction["environments"]),
                         visual_direction.distinct_prompt_count(prompts),
                         len(board["scenes"]), style)
                if direction.get("slop_removed"):
                    log.info("  stripped generic prompt vocabulary: %s",
                             ", ".join(direction["slop_removed"]))
            elif motifs:
                # No usable direction, but facts-grounded motifs still beat
                # one prompt repeated for every scene.
                storyboard_mod.apply_scene_motifs(board, motifs)
                board["scene_motifs"] = motifs
            else:
                log.warning("No visual direction and no motifs: every scene "
                            "will reuse this project's base prompt.")

        if existing and not force:
            by_digest = {
                (scene.get("generation") or {}).get("request_digest"): scene
                for scene in existing.get("scenes", []) if scene.get("image")
            }
            reused = 0
            for scene in board["scenes"]:
                prior = by_digest.get(scene["generation"]["request_digest"])
                if prior:
                    scene["image"] = prior["image"]
                    scene["generation"]["job_id"] = (prior.get("generation") or {}).get("job_id")
                    scene["generation"]["provider"] = (prior.get("generation") or {}).get("provider")
                    reused += 1
            if reused:
                log.info("Reused %d already-generated scene image(s)", reused)

        path = storyboard_mod.save(video_id, board)
        metadata["scenes"] = storyboard_mod.scene_summary(board)
        metadata.setdefault("status", {})["storyboard"] = "OK"
        save_metadata(pdir, metadata)
        write_research_influence(video_id, pdir, directives, board)
        _withdraw_stale_gpu_jobs(video_id, board)

        log.info("Storyboard: %d scene(s), %.2fs timeline (target %.2fs)",
                 len(board["scenes"]), board["timeline_seconds"],
                 board["target"]["duration_seconds"])
        log.info("Sources generated at %dx%d, output %dx%d (scaled at render time, "
                 "not generated at output size)",
                 board["source_generation"]["width"], board["source_generation"]["height"],
                 board["target"]["width"], board["target"]["height"])
        log.info("Written: %s", path)
        log.info("Now run: ./content-machine scenes %s", video_id)
        return StageResult(True, 0, "storyboard written", {"path": str(path)})


def _withdraw_stale_gpu_jobs(video_id, board):
    """Cancel this project's GPU jobs that no scene asks for any more.

    A re-planned storyboard (a new look, a corrected subject) leaves the old
    plan's images queued; generating them would spend the creator computer's
    time on pictures nothing will use. Only jobs still waiting in the queue
    are withdrawn - one a worker already claimed finishes, and its image
    stays reusable if a later plan asks for it again.
    """
    import worker
    wanted = {(s.get("generation") or {}).get("request_digest") for s in board.get("scenes") or []}
    withdrawn = 0
    for job in worker.load_jobs():
        if job.get("project_id") != video_id or job.get("state") != worker.QUEUED:
            continue
        if job["job_id"] in wanted:
            continue
        try:
            worker.cancel(job["job_id"], actor="pipeline",
                          reason="the storyboard was re-planned; no scene uses this image")
            withdrawn += 1
        except worker.WorkerError as e:
            log.warning("Could not withdraw job %s: %s", job["job_id"], e)
    if withdrawn:
        log.info("Withdrew %d queued GPU job(s) the new plan no longer uses", withdrawn)
    return withdrawn


# How many genuinely different pictures one video pays for, however many
# shots it is cut into. Tunable because the right number depends on what is
# generating them: a GPU making 200 distinct plates is an afternoon, the
# procedural generator making 40 is a minute.
DEFAULT_DISTINCT_IMAGE_BUDGET = 40


def distinct_image_budget():
    raw = os.environ.get("CM_DISTINCT_IMAGE_BUDGET", "").strip()
    try:
        value = int(raw)
    except ValueError:
        return DEFAULT_DISTINCT_IMAGE_BUDGET
    return max(value, 1)


def _unapplied_reason(parameter, value, metadata, board, applied):
    """Why the build did not take this research directive.

    One honest sentence per parameter, derived from the artefacts rather than
    written in advance: a reason that cannot be checked against the plan is
    not better than no reason. The final fallback names the real situation -
    no stage reads this parameter yet - because "unimplemented" is a reason a
    person can act on, and silence is not.
    """
    board = board or {}
    scenes = board.get("scenes") or []

    if parameter == "typical_duration_seconds":
        planned = board.get("timeline_seconds") or (
            (metadata.get("target") or {}).get("duration_seconds"))
        if planned:
            return (f"this production is planned at {float(planned):.0f}s; research "
                    f"describes how long videos in the niche run and does not "
                    f"retarget a video that already has a length - change it "
                    f"deliberately with produce --duration {int(float(value))}")
        return (f"research suggests {int(float(value))}s for the niche; this "
                f"production has no length set yet, so nothing was overridden")

    if parameter == "audio_emphasis":
        layers = ((metadata.get("audio_plan") or {}).get("composition") or {}).get("layers") or []
        providers = sorted({str(layer.get("provider")) for layer in layers if layer.get("provider")})
        named = [str(v) for v in (value if isinstance(value, list) else [value])]
        missing = [n for n in named if n not in providers]
        if not layers:
            return ("no audio plan has been composed yet, so these layers have "
                    "not been offered to the design pass")
        if missing:
            return (f"named by sources but absent from the composition: "
                    f"{', '.join(missing)}; the design pass built "
                    f"{', '.join(providers)} instead")
        return ("the layers are present in the composition; this directive "
                "shapes the design pass rather than a single parameter")

    if parameter == "scene_count":
        if scenes:
            return (f"the plan holds {len(scenes)} shot(s): how many pictures a "
                    f"video needs is a visual decision, not a function of its "
                    f"length, so a count derived from shot length does not "
                    f"override it")
        return "no shot plan has been built yet"

    if parameter == "seconds_per_scene":
        if scenes:
            held = scenes[0].get("duration_seconds")
            return (f"each shot is held {float(held):.1f}s instead: the plan's "
                    f"{len(scenes)} shot(s) over its runtime decide the hold, and "
                    f"a hold below {storyboard_mod.MIN_SCENE_SECONDS:.0f}s is refused")
        return "no shot plan has been built yet"

    if parameter == "transition_seconds":
        if scenes:
            held = float(scenes[0].get("duration_seconds") or 0)
            return (f"bounded by the shot it leaves: a dissolve cannot exceed "
                    f"40% of a {held:.1f}s hold, whatever research says")
        return "no shot plan has been built yet"

    if parameter == "motion_style":
        known = ", ".join(sorted(storyboard_mod.MOTION_STYLE_CYCLES))
        return (f"{value!r} is not a movement style this renderer implements "
                f"(it has {known}), so the default cycle was kept")

    return ("no stage reads this parameter yet, so research can suggest it but "
            "nothing in the build can act on it")


def write_research_influence(video_id, pdir, directives, board=None):
    """Record what sourced research actually changed about this production.

    Three separate things, deliberately not collapsed: what research
    *suggested* (every directive, with its evidence), what the build
    *applied* (which is smaller - a directive can be bounded or overridden),
    and what it could not reach. The dashboard shows this so "research-driven"
    is a claim a person can check rather than one the pipeline makes about
    itself.
    """
    applied = dict((board or {}).get("research_applied") or {})
    values = (directives or {}).get("values") or {}
    metadata = {}
    meta_path = pdir / "metadata.json"
    if meta_path.is_file():
        try:
            metadata = json.loads(meta_path.read_text())
        except (OSError, ValueError):
            metadata = {}
    not_applied = [
        {"parameter": name, "value": values[name],
         "reason": _unapplied_reason(name, values[name], metadata, board, applied)}
        for name in sorted(set(values) - set(applied))
    ]
    record = {
        "video_id": video_id,
        "recorded_utc": utc_now(),
        # Whether research ran at all. "Research found nothing that changes a
        # parameter" and "research never ran" are different states, and a
        # reader who cannot tell them apart will believe the first when the
        # second is true.
        "researched": research.load_findings(video_id) is not None,
        "findings_researched_utc": (directives or {}).get("findings_researched_utc"),
        "decisions": (directives or {}).get("decisions", []),
        "applied": applied,
        # Every directive the build did not take, each with the reason it did
        # not. Two parameters used to be filtered out of this list entirely,
        # which made "research-driven" unfalsifiable: a finding that was
        # silently dropped looked exactly like a finding that was never made.
        # A reason is now mandatory - the resolver below has a fallback for
        # every parameter rather than an omission.
        "suggested_not_applied": not_applied,
        "scene_count": len((board or {}).get("scenes") or []) or None,
        "timeline_seconds": (board or {}).get("timeline_seconds"),
    }
    (pdir / "research_influence.json").write_text(json.dumps(record, indent=2) + "\n")
    return record

def _visual_direction(video_id, metadata, concept, board, spec_raw,
                      direction=None, environments=None, force=False):
    """This project's visual direction document, cached in its metadata.

    One LLM call per video, reused on every later storyboard rebuild unless
    forced. Fail-soft in one direction only: with no direction the caller
    still has the old motif path, so the failure mode is "less directed",
    never "no storyboard" and never an invented environment.

    ``environments`` overrides the document's own settings when the concept
    is fact-grounded: what those scenes depict was decided by sourced
    research, and the direction supplies only the identity around them.
    """
    visual_plan = metadata.setdefault("visual_plan", {})
    if direction is None and not force:
        direction = visual_plan.get("direction")
    if direction is None:
        try:
            direction = creative_mod.generate_visual_direction(
                concept, len(board["scenes"]),
                brief={"image_prompt": visual_plan.get("prompt")},
                research_brief=_creative_research_brief(video_id, metadata),
                findings=research.load_findings(video_id),
                target_seconds=spec_raw.get("duration_seconds"))
        except Exception as e:  # noqa: BLE001 - recorded, never fatal
            log.warning("Visual direction pass unavailable (%s); falling back "
                        "to the project's base prompt.", e)
            return None
        visual_plan["direction"] = direction
    if environments:
        direction = dict(direction, environments=[
            visual_direction.sanitize_direction({"environments": environments})
            ["environments"]][0])
    return direction


def cmd_storyboard(args):
    return run_storyboard(
        args.video_id, niche=args.niche, scene_count=args.scenes,
        source_width=args.source_width, source_height=args.source_height,
        force=args.force).exit_code


OWNER_MEDIA_PROVIDER = "owner-media"


def _apply_owner_visuals(scenes, assignment):
    """Point each assigned scene at the owner's media. Returns their ids.

    The scene keeps the storyboard's intent - its section, its prompt, its
    dissolve - and only changes what the picture *is*. ``generation`` records
    the selection instead of a provider job, so the scene's provenance still
    names exactly where its image came from, and ``produces_depicted`` is
    left unsaid: a machine cannot tell whether what the owner chose depicts
    anything, and guessing would be the one claim this project never makes.
    """
    applied = []
    for scene in scenes:
        entry = assignment.get(scene["scene_id"])
        if entry is None:
            if ownermedia_mod.is_owner_scene(scene):
                # Deselected since the last run: drop the stale picture so
                # this scene is generated again rather than quietly keeping
                # media the owner removed.
                scene.pop("source", None)
                scene["image"] = None
                scene["generation"] = {
                    k: v for k, v in (scene.get("generation") or {}).items()
                    if k in ("request_digest", "prompt", "negative_prompt", "seed",
                             "width", "height", "model", "style")}
            continue
        scene["image"] = entry["staged_path"]
        scene["source"] = ownermedia_mod.scene_source(entry)
        if (scene.get("motion") or {}).get("kind") and entry["kind"] == "video":
            scene["motion"] = {**(scene.get("motion") or {}), "kind": "static"}
        scene.setdefault("generation", {}).update({
            # Traceable without pretending to be a generation: the id names
            # the asset, and storyboard.validate only asks that a scene with
            # an image can say where it came from.
            "job_id": f"{OWNER_MEDIA_PROVIDER}:{entry['asset_id'][:16]}",
            "provider": OWNER_MEDIA_PROVIDER,
            "provider_job_id": None,
            "generated_utc": entry.get("selected_utc"),
            "owner_asset_id": entry["asset_id"],
            "quality": None,
        })
        scene["generation"].pop("remote_state", None)
        applied.append(scene["scene_id"])
    return applied


def run_scenes(video_id, force=False, depicted=False):
    """Generate (or reuse) one image per storyboard scene.

    Every image goes through the same generation.Router as `visuals`, at the
    scene's own source resolution, so the digest, the job store, the reuse
    seam and the provenance rules are the ones already in place. This adds a
    plan for *which* images to make; it does not add a second way to make one.
    """
    with project_lock(video_id):
        pdir = project_dir(video_id)
        board = storyboard_mod.load(video_id)
        if board is None:
            log.error("No storyboard for %s. Build one first: "
                      "./content-machine storyboard %s", video_id, video_id)
            return StageResult(False, 1, "no storyboard")

        metadata_path = pdir / "metadata.json"
        metadata = json.loads(metadata_path.read_text())
        concept_id = (metadata.get("experiment") or {}).get("concept_id")
        concept = _load_concept(concept_id) if concept_id else None
        if depicted:
            require_depicted = True
        elif concept is not None:
            require_depicted = not concept.get("procedural_visuals_acceptable", False)
        else:
            require_depicted = False
        if require_depicted:
            log.info("concept requires depicted imagery; abstract-only providers excluded")

        router = generation.Router()
        scene_dir = pdir / "images"
        scene_dir.mkdir(parents=True, exist_ok=True)
        quality_attempts = _scene_quality_attempts()

        # What the owner chose from their own library comes first: a scene
        # with footage or a photograph of theirs assigned to it is not a
        # scene anything needs to generate. Scenes they left alone are
        # generated exactly as before, so the two kinds mix in one edit.
        owner_assignment = ownermedia_mod.assignment_for_scenes(metadata, board["scenes"])
        owner_scenes = _apply_owner_visuals(board["scenes"], owner_assignment)

        generated, reused, failed, queued = 0, 0, [], []
        providers_used = set()
        any_abstract = False
        if owner_scenes:
            log.info("%d scene(s) use the owner's own media; %d to generate",
                     len(owner_scenes), len(board["scenes"]) - len(owner_scenes))
            providers_used.add(OWNER_MEDIA_PROVIDER)
        # Two scenes deliberately assigned the same environment share a
        # request digest, so the first render satisfies both. Serving the
        # second from this map (rather than from the job store a moment
        # later) keeps the "reused" count honest: it was one generation.
        generated_by_digest = {}
        for scene in board["scenes"]:
            if ownermedia_mod.is_owner_scene(scene):
                # A human put this picture here. `force` re-rolls what a
                # provider made, never what the owner chose.
                continue
            if scene.get("image") and not force:
                reused += 1
                continue
            # A scene a person chose to have *generated* (not merely left
            # without media) must be a depicted picture even when its
            # concept would accept a procedural plate.
            scene_depicted = require_depicted or bool(scene["generation"].get("require_depicted"))
            request = storyboard_mod.scene_request(scene, require_depicted=scene_depicted)
            shared = generated_by_digest.get(scene["generation"]["request_digest"])
            if shared:
                scene["image"] = shared["image"]
                scene["generation"].update(shared["generation"])
                reused += 1
                continue
            try:
                job = router.generate(request, scene_dir)
            except generation.GenerationError as e:
                remote = None
                if scene_depicted:
                    remote = _defer_to_gpu_worker(
                        request, scene_dir, video_id,
                        label=f"{scene['scene_id']}: {request.prompt[:60]}")
                if remote:
                    scene.setdefault("generation", {}).update({
                        "job_id": remote["job_id"], "remote_state": remote["state"]})
                    blocked = _remote_job_blocked(remote)
                    if blocked:
                        failed.append((scene["scene_id"], blocked))
                    else:
                        queued.append(remote)
                else:
                    failed.append((scene["scene_id"], str(e)))
                continue
            assets = job.get("assets") or []
            if not assets:
                failed.append((scene["scene_id"], "provider returned no assets"))
                continue
            asset = Path(assets[0])

            # Look at what came back before accepting it. A flat fill or a
            # black frame is not a picture, and an unattended run that keeps
            # the first asset regardless is the reason "the pipeline
            # succeeded" and "the video is watchable" drifted apart. A
            # re-roll is a new seed, so it is a genuinely different image
            # rather than the same request repeated.
            assessment = qc.assess_image(asset)
            attempt = 1
            while assessment["verdict"] == "BLOCKED" and attempt < quality_attempts:
                log.warning("%s attempt %d rejected: %s", scene["scene_id"], attempt,
                            "; ".join(f["detail"] for f in assessment["findings"]
                                      if f["severity"] == "block"))
                request.seed = request.seed + _SCENE_RESEED_STEP * attempt
                try:
                    job = router.generate(request, scene_dir)
                except generation.GenerationError as e:
                    log.warning("%s re-roll could not be generated: %s",
                                scene["scene_id"], e)
                    break
                retry_assets = job.get("assets") or []
                if not retry_assets:
                    break
                asset = Path(retry_assets[0])
                assessment = qc.assess_image(asset)
                attempt += 1
            assessment["attempts"] = attempt
            if assessment["verdict"] == "BLOCKED":
                failed.append((scene["scene_id"],
                               "; ".join(f["detail"] for f in assessment["findings"]
                                         if f["severity"] == "block")
                               + f" (after {attempt} attempt(s))"))
                continue
            if attempt > 1:
                log.info("%s accepted on attempt %d", scene["scene_id"], attempt)

            try:
                relative = asset.relative_to(pdir)
            except ValueError:
                relative = asset
            scene["image"] = str(relative)
            scene["generation"].update({
                "job_id": job["job_id"],
                "provider": job["provider"],
                "provider_job_id": job.get("provider_job_id"),
                "generated_utc": job.get("completed_at"),
                "produces_depicted": job.get("produces_depicted", False),
                "seed": request.seed,
                "quality": assessment,
            })
            generated_by_digest[scene["generation"]["request_digest"]] = {
                "image": scene["image"], "generation": dict(scene["generation"])}
            providers_used.add(job["provider"])
            if not job.get("produces_depicted", False):
                any_abstract = True
            generated += 1

        # Two scenes that asked for different pictures and got the same
        # one is a variation failure the reviewer would otherwise only find
        # by looking. Advisory, not fatal: it is a matter of degree, and
        # the deliberate-reuse case is excluded by request digest.
        duplicates = qc.duplicate_scene_findings(board["scenes"], pdir)
        board["image_quality"] = {
            "checked_utc": utc_now(),
            "attempts_allowed": quality_attempts,
            "duplicate_findings": duplicates,
        }
        for finding in duplicates:
            log.warning("Scene variation: %s", finding["detail"])

        storyboard_mod.save(video_id, board)
        metadata["scenes"] = storyboard_mod.scene_summary(board)

        if providers_used:
            images_prov = metadata.setdefault("provenance", {}).setdefault("images", {})
            previous_scene_jobs = images_prov.get("scene_job_ids")
            scene_jobs = sorted(
                (s.get("generation") or {}).get("job_id")
                for s in board["scenes"] if (s.get("generation") or {}).get("job_id"))
            images_prov.update({
                "provider": ", ".join(sorted(providers_used)),
                "scene_job_ids": scene_jobs,
                # The assets the deliverable is built from, named
                # explicitly so a retry or an abandoned earlier render
                # sitting in images/ is never mistaken for one of them.
                "scene_images": sorted(
                    {s["image"] for s in board["scenes"] if s.get("image")}),
                "notes": f"{len(scene_jobs)} scene image(s) via "
                         f"{', '.join(sorted(providers_used))}",
                "source_generation": {
                    "width": board["source_generation"]["width"],
                    "height": board["source_generation"]["height"],
                },
            })
            if any_abstract:
                # Decisive evidence against production grade, same rule as
                # run_visuals. The positive is never inferable by a machine.
                images_prov["production_grade"] = False
            elif previous_scene_jobs != scene_jobs:
                images_prov["production_grade"] = None
        save_metadata(pdir, metadata)

        log.info("Scenes: %d generated, %d reused, %d queued for the GPU worker, %d failed",
                 generated, reused, len(queued), len(failed))
        for scene_id, detail in failed:
            log.error("  %s: %s", scene_id, detail)
        if failed:
            log.error("Unresolved scenes block the render. A queued GPU job is "
                      "not a failure - it simply has not landed yet.")
            return StageResult(False, 1, "unresolved scenes",
                                {"generated": generated, "reused": reused,
                                 "failed": len(failed), "queued": len(queued)})
        if queued:
            metadata.setdefault("status", {})["scenes"] = VISUALS_WAITING_FOR_GPU
            save_metadata(pdir, metadata)
            return _waiting_for_gpu_result(queued, "scenes",
                                           {"generated": generated, "reused": reused})
        if any_abstract:
            log.warning("Some scenes came from an abstract-only provider; "
                        "production_grade recorded as false.")
        log.info("Now run: ./content-machine run %s", video_id)
        return StageResult(True, 0, "scenes generated",
                            {"generated": generated, "reused": reused})


VISUALS_WAITING_FOR_GPU = "WAITING_FOR_GPU_WORKER"
WAITING_FOR_GPU_EXIT_CODE = 2   # NEEDS_ATTENTION in the web layer, never FAILED


def _defer_to_gpu_worker(request, out_dir, video_id, label=None):
    """Queue a depicted-imagery request for the remote GPU, or None.

    Only reached once every synchronous provider has declined the request.
    The remote worker is a queue, not a provider (knowledge: Remote GPU Work
    Is a Queue Not a Provider): the PC being off is normal, so the job waits
    there at no cost and the next run of this stage finds the completed job
    through the ordinary digest seam and reuses it. Nothing is queued when
    no worker was ever enrolled - then the failure stays a failure.
    """
    import worker  # local import: worker imports this module's siblings, not vice versa

    try:
        if not worker.remote_capable(("comfyui",)):
            return None
        job = worker.enqueue(request, out_dir, capabilities=("comfyui",),
                             project_id=video_id, prompt_label=label)
    except worker.WorkerError as e:
        log.warning("could not queue for the GPU worker: %s", e)
        return None
    view = worker.job_view(job)
    if view["state"] in worker.REQUEUABLE:
        log.warning("GPU job %s already exists and is %s - not re-queued: %s",
                    view["job_id"], view["state"], _remote_job_blocked(view))
    else:
        log.info("queued for the GPU worker: job %s (%s)", view["job_id"],
                 view.get("wait_reason") or view["state"])
    return view


def _remote_job_blocked(view):
    """Why an existing remote job cannot deliver, or None while it still can.

    ``worker.enqueue`` is idempotent on the digest, so a stage that asks
    again for a render whose job already FAILED (or was CANCELLED) gets that
    record back. Treating it as "queued" would report a scene as on its way
    when nothing will ever move it; treating it as a stage failure that
    names the requeue action keeps the decision to try again explicit - an
    operator's, in the CLI or the Control Center - rather than a silent
    retry every time Produce runs.
    """
    import worker

    if not view or view["state"] not in worker.REQUEUABLE:
        return None
    category = view.get("failure_category")
    why = view.get("error") or view["state"].lower()
    tag = f" [{category}]" if category else ""
    return (f"GPU job {view['job_id']} is {view['state']}{tag}: {why} - "
            f"requeue it (./content-machine worker requeue {view['job_id']}, "
            "or Retry in the Control Center) and re-run")


def _waiting_for_gpu_result(jobs, stage, extra=None):
    """The StageResult for 'the images are on their way, not here yet'.

    Exit code 2 so the web layer records NEEDS_ATTENTION rather than FAILED:
    nothing went wrong, and re-running the stage (or Produce) once the jobs
    land resumes from the completed jobs without regenerating anything.
    """
    import worker

    readiness = worker.depicted_readiness()
    reasons = sorted({j.get("wait_reason") or j["state"] for j in jobs})
    message = (f"waiting for GPU worker: {len(jobs)} {stage} job(s) queued "
               f"({', '.join(reasons)}); {readiness['detail']}. Re-run Produce "
               "once the images land.")
    log.warning(message)
    data = {"waiting_for_gpu": True, "remote_jobs": [j["job_id"] for j in jobs],
            "gpu_state": readiness["state"], "gpu_detail": readiness["detail"]}
    data.update(extra or {})
    return StageResult(False, WAITING_FOR_GPU_EXIT_CODE, message, data)


def record_visual_grade(video_id, reviewer, production_grade, notes=""):
    """A human's explicit claim about the project's visuals.

    The ONLY writer of ``provenance.images.production_grade`` outside the
    machine-established negative in run_visuals/run_scenes and the CLI's
    explicit flags. ``reviewer`` must be a human identity (the web layer
    sources it from the session, the CLI from a required flag); an
    automated caller cannot grant it. ``True`` is a claim, not a proof: the
    gate still re-inspects the artefacts (a procedural plate stays a
    blocker whatever this says), so the strongest thing a wrong claim can
    do is nothing.
    """
    if production_grade not in (True, False):
        raise ReviewDecisionError("production_grade must be true or false")
    if not reviewer or not reviewer.strip():
        raise ReviewDecisionError("reviewer is required and must be a human identity")
    with project_lock(video_id):
        pdir = project_dir(video_id)
        meta_path = pdir / "metadata.json"
        if not meta_path.is_file():
            raise ReviewDecisionError(f"not a project: {video_id}")
        metadata = json.loads(meta_path.read_text())
        images = list_assets(pdir / "images", SUPPORTED_IMAGE_EXTENSIONS)
        if production_grade and not images:
            raise ReviewDecisionError(
                "cannot claim production-grade visuals: the project has no images")
        prov = metadata.setdefault("provenance", {}).setdefault("images", {})
        prov["production_grade"] = production_grade
        prov["production_grade_claim"] = {
            "utc": utc_now(), "reviewer": reviewer, "notes": notes or "",
            "asset_count": len(images),
        }
        save_metadata(pdir, metadata)
        # The claim is a gate input: re-derive the verdict now so the next
        # review decision is not refused against a digest this just moved.
        _reevaluate_gate_locked(video_id, pdir)
        return dict(prov["production_grade_claim"], production_grade=production_grade)


def record_audio_grade(video_id, reviewer, production_grade, notes=""):
    """A human's explicit claim about the project's audio.

    The counterpart to ``record_visual_grade``, and the only way a track
    whose source cannot be production-grade (see ``route_audio``) reaches
    review. It is deliberately not required for every project: where a
    synthesised texture *is* the product, the artefact is exactly what was
    specified and measurable, so demanding a ceremonial claim would teach
    people to click through one. It is required precisely where a machine
    cannot answer the question - whether synthesised music is music anyone
    would want to listen to.

    The claim is bound to the audio plan that was rendered
    (``plan_digest``), so re-rendering the same plan keeps it and changing
    the plan drops it: nobody is recorded as having approved audio they
    never heard.
    """
    if production_grade not in (True, False):
        raise ReviewDecisionError("production_grade must be true or false")
    if not reviewer or not reviewer.strip():
        raise ReviewDecisionError("reviewer is required and must be a human identity")
    with project_lock(video_id):
        pdir = project_dir(video_id)
        meta_path = pdir / "metadata.json"
        if not meta_path.is_file():
            raise ReviewDecisionError(f"not a project: {video_id}")
        metadata = json.loads(meta_path.read_text())
        tracks = list_assets(pdir / "audio", SUPPORTED_AUDIO_EXTENSIONS)
        if production_grade and not tracks:
            raise ReviewDecisionError(
                "cannot claim production-grade audio: the project has no audio track")
        prov = metadata.setdefault("provenance", {}).setdefault("audio", {})
        prov["production_grade"] = production_grade
        prov["graded_by"] = reviewer
        prov["graded_utc"] = utc_now()
        prov["grade_notes"] = notes or ""
        save_metadata(pdir, metadata)
        _reevaluate_gate_locked(video_id, pdir)
        return {"production_grade": production_grade, "reviewer": reviewer,
                "utc": prov["graded_utc"], "notes": prov["grade_notes"]}


def cmd_audio_grade(args):
    try:
        entry = record_audio_grade(args.video_id, args.reviewer,
                                   args.grade == "true", notes=args.notes or "")
    except ReviewDecisionError as e:
        log.error("%s", e)
        return 1
    log.info("provenance.audio.production_grade=%s recorded by %s",
             entry["production_grade"], entry["reviewer"])
    return 0


def cmd_visual_grade(args):
    try:
        entry = record_visual_grade(args.video_id, args.reviewer,
                                    args.grade == "true", notes=args.notes or "")
    except ReviewDecisionError as e:
        log.error("%s", e)
        return 1
    log.info("provenance.images.production_grade=%s recorded by %s",
             entry["production_grade"], entry["reviewer"])
    return 0


# A re-roll must land somewhere genuinely different in the model's latent
# space, not one seed over, and must stay deterministic so a rerun of the
# same project reproduces the same images. A large fixed prime step does
# both.
_SCENE_RESEED_STEP = 7919


def _scene_quality_attempts():
    """How many times a scene may be generated before giving up on it.

    One by default plus one re-roll: enough to shake off a genuinely bad
    draw, few enough that a systematically broken prompt fails fast instead
    of burning GPU time proving the same point ten times.
    """
    try:
        return max(1, int(os.environ.get("SCENE_QUALITY_ATTEMPTS", "2")))
    except ValueError:
        return 2


def cmd_scenes(args):
    return run_scenes(args.video_id, force=args.force, depicted=args.depicted).exit_code


def cmd_providers(args):
    """Report which generation providers are reachable right now."""
    router = generation.Router()
    request = generation.GenerationRequest(prompt="", require_depicted=args.depicted)
    log.info("routing order: %s", " -> ".join(router.order))
    for entry in router.status(request):
        flags = []
        if not entry["configured"]:
            flags.append("unconfigured")
        if entry["costs_money"]:
            flags.append("COSTS MONEY")
        if not entry["produces_depicted"]:
            flags.append("abstract only")
        if entry["in_cooldown"]:
            flags.append(f"cooldown {entry['cooldown_remaining_seconds']:.0f}s")
        suffix = f"  [{', '.join(flags)}]" if flags else ""
        print(f"{'OK  ' if entry['healthy'] else 'DOWN'}  "
              f"{entry['provider']:<12} {entry['detail']}{suffix}")
    search = subject_research.provider_status()
    for entry in search.get("chain", []):
        state = "OK  " if entry["ready"] else "DOWN"
        cost = "COSTS MONEY" if entry["paid"] else "free"
        print(f"{state}  {'search:' + entry['name']:<18} {entry['detail'] or 'ready'}  [{cost}]")
    if not search["available"]:
        print(f"DOWN  {'search':<18} no research provider can answer  "
              f"[research fails closed; known: {', '.join(search['known'])}]")


def attach_log_file(pdir):
    log_path = pdir / "logs" / f"run_{datetime.now().strftime('%Y%m%d_%H%M%S')}.log"
    handler = logging.FileHandler(log_path)
    handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s"))
    logging.getLogger().addHandler(handler)
    return log_path, handler


def thumbnail_timestamps(board, duration):
    """Where to grab thumbnail candidates from.

    Fixed fractions of the runtime are only a proxy for "a different
    picture". Now that a deliberately repeated environment is one render
    reused across several scenes, 0.25/0.5/0.75 can land on the same image
    three times and hand the reviewer three copies of one thumbnail. Where a
    storyboard exists, sample the middle of the first scene showing each
    distinct image instead, so every candidate is a genuinely different
    frame; fall back to the fractions when there is no storyboard to read.
    """
    scenes = (board or {}).get("scenes") or []
    stamps = []
    seen = set()
    for scene, start in zip(scenes, motion_mod.scene_start_times(scenes)):
        image = scene.get("image")
        if not image or image in seen:
            continue
        seen.add(image)
        middle = start + float(scene.get("duration_seconds") or 0.0) / 2.0
        if 0.0 <= middle < duration:
            stamps.append(round(middle, 3))
        if len(stamps) >= MAX_THUMBNAIL_CANDIDATES:
            break
    return stamps or [max(duration * p, 0.0) for p in THUMBNAIL_POSITIONS]


def extract_thumbnails(video_path, thumb_dir, duration, board=None):
    """Pull candidate thumbnails from the finished video (local, no AI)."""
    candidates = []
    for index, timestamp in enumerate(thumbnail_timestamps(board, duration), start=1):
        out = thumb_dir / f"candidate_{index}.jpg"
        result = subprocess.run([
            "ffmpeg", "-y", "-v", "error", "-ss", f"{timestamp:.3f}",
            "-i", str(video_path), "-frames:v", "1",
            "-vf", "scale=1280:-2", "-q:v", "2", str(out),
        ], capture_output=True, text=True)
        if result.returncode == 0 and out.is_file():
            candidates.append(out)
        else:
            log.warning("Thumbnail extraction failed at %.2fs: %s",
                        timestamp, result.stderr.strip()[-200:])
    return candidates


CONCEPTS_PATH = ROOT / "experiments" / "concepts.json"


def _load_concept(concept_id):
    """Return the concept dict from concepts.json, or None if absent.

    Intentionally forgiving: concepts.json is optional context, and a
    project without a linked concept skips the drift check entirely.
    Concepts derived from an operator goal live in experiments/derived/ and
    are looked up there first - they are per-production, so they would only
    pollute the curated catalogue.
    """
    if not concept_id:
        return None
    derived = goal_mod.load_derived_concept(concept_id)
    if derived is not None:
        return derived
    if not CONCEPTS_PATH.is_file():
        return None
    try:
        data = json.loads(CONCEPTS_PATH.read_text())
    except (json.JSONDecodeError, OSError):
        return None
    return next((c for c in data.get("concepts", []) if c.get("id") == concept_id), None)


def scene_referenced_images(pdir):
    """The image files this project's storyboard actually uses, or ``None``
    when there is no storyboard to say.

    ``images/`` accumulates more than the deliverable: a failed attempt that
    still wrote a file, an image from an earlier `visuals` run, a scene
    regenerated under a new prompt. Those are working residue, not assets
    anyone chose to publish, and treating them as part of the deliverable
    both misreports what was made and lets an abandoned placeholder block a
    project whose real scenes are fine.
    """
    board = storyboard_mod.load(pdir.name)
    if not board or not board.get("scenes"):
        # A catalog import already carries an explicit edit in the render spec.
        # The gate must inspect those sources even without a generated storyboard.
        spec_path = pdir / "video_spec.json"
        board = json.loads(spec_path.read_text()) if spec_path.is_file() else {}
        if not board.get("scenes"):
            return None
    referenced = []
    for scene in board["scenes"]:
        rel = scene.get("image")
        if not rel:
            continue
        path = (pdir / rel) if not Path(rel).is_absolute() else Path(rel)
        if path.is_file() and path not in referenced:
            referenced.append(path)
    return referenced


def unreferenced_images(pdir):
    """Image files on disk that no storyboard scene points at."""
    referenced = scene_referenced_images(pdir)
    if referenced is None:
        return []
    chosen = {p.resolve() for p in referenced}
    return sorted(p for p in list_assets(pdir / "images", SUPPORTED_IMAGE_EXTENSIONS)
                  if p.resolve() not in chosen)


def _visual_blockers(pdir, metadata, images_provenance):
    """Gate placeholder imagery out of READY_FOR_REVIEW.

    Two independent rules, because self-report alone proved insufficient:

    1. **Fail closed on the claim.** ``production_grade`` must be explicitly
       ``True``. An absent claim is not a passing claim - previously
       ``is False`` let a project that never made the claim sail through.
    2. **Trust the artefact over the metadata.** When the linked concept
       demands depicted imagery, the images themselves are inspected. A
       procedural plate is stamped at generation and a flat fill is
       measurable, so neither can be relabelled into a production asset by
       editing ``provenance``.
    """
    blocking = []
    claimed = images_provenance.get("production_grade")
    if claimed is not True:
        if claimed is False:
            blocking.append(
                "visuals are not production-grade: "
                f"{images_provenance.get('notes', 'placeholder assets in use')}")
        else:
            blocking.append(
                "provenance.images.production_grade is not set: a project "
                "cannot reach review without an explicit production-grade "
                "claim for its visuals (set it to true or false)")

    concept_id = (metadata.get("experiment") or {}).get("concept_id")
    if not concept_id:
        return blocking
    concept = _load_concept(concept_id)
    if concept is None:
        # Linked concept has disappeared from concepts.json - fail loudly
        # so it cannot silently be treated as "no concept linked".
        blocking.append(
            f"concept_id '{concept_id}' referenced by metadata.experiment "
            f"is not present in experiments/concepts.json")
        return blocking
    if concept.get("procedural_visuals_acceptable", False):
        return blocking

    # The concept demands depicted imagery. Inspect the assets themselves -
    # the ones the deliverable is actually built from, not every file that
    # has ever landed in images/.
    offenders = []
    candidates = scene_referenced_images(pdir)
    if candidates is None:
        candidates = list_assets(pdir / "images", SUPPORTED_IMAGE_EXTENSIONS)
    for image in sorted(candidates):
        if image.suffix.lower() not in SUPPORTED_IMAGE_EXTENSIONS:
            # Owner footage, not a still: the procedural stamp and the
            # flat-fill measurement are both tests of a generated plate and
            # say nothing about a clip. The production-grade claim above is
            # what this scene still has to pass.
            continue
        kind, detail = make_visuals.classify(image)
        if kind in ("procedural", "flat"):
            offenders.append(f"{image.name} ({kind}: {detail})")
    if offenders:
        blocking.append(
            f"concept '{concept_id}' requires depicted imagery "
            f"(procedural_visuals_acceptable=false), but these assets are "
            f"not depicted imagery: {'; '.join(offenders)}")
    return blocking


def _creative_quality_blockers(pdir, storyboard, audio_manifest):
    """Detected creative-quality defects that must gate review, kept
    distinguishable from technical validity (``qc_status`` above).

    A technically valid render (correct codec, duration, decodable assets)
    can still be an obviously unfinished product - one fixed image prompt
    reused for every scene, or a single flat unfaded audio layer. Neither is
    a QC/codec failure, so neither belongs in ``qc_status``, but both must
    still block READY_FOR_REVIEW rather than sit unread in a nested report
    while an unrelated, easily-missed administrative blocker (no
    production-grade claim yet) is the only thing standing in the way.
    Only signals with no plausible legitimate reading are used here (see
    ``qc.visual_diversity_warnings``'s docstring on trusting a deliberate,
    reasoned low environment count) - this must not veto a genuinely
    excellent minimal design, only catch the case nothing designed it at all.
    """
    blocking = []
    if storyboard is None:
        storyboard_path = pdir / "storyboard.json"
        if storyboard_path.is_file():
            storyboard = json.loads(storyboard_path.read_text())
    if storyboard:
        scenes = storyboard.get("scenes") or []
        motifs_recorded = bool(storyboard.get("scene_motifs"))
        blocking.extend(qc.visual_diversity_warnings(scenes, motifs_recorded))

    if audio_manifest:
        blocking.extend(audio_manifest.get("quality", {}).get("warnings", []))
    return blocking


def _audio_blockers(pdir, metadata, audio_manifest):
    """Gate audio that a machine cannot vouch for out of READY_FOR_REVIEW.

    Two questions, and only the second one needs a person:

    1. **Rights** - answerable from the manifest, and already fatal
       elsewhere in this gate.
    2. **Is it actually good?** - not answerable here at all. Where the
       routing chose a source that cannot be production-grade (synthesised
       music standing in for music), an explicit human judgement is
       required and its absence blocks, exactly as an absent
       production-grade claim blocks the visuals. Where the synthesised
       signal *is* the product - the brown-noise bed a sleep video ships -
       no such stand-in exists, so nothing is demanded.
    """
    audio_prov = (metadata.get("provenance") or {}).get("audio") or {}
    claimed = audio_prov.get("production_grade")
    if claimed is False:
        return [f"audio is not production-grade: "
                f"{audio_prov.get('grade_notes') or 'a human listened and said so'}"]
    if claimed is True:
        return []
    owner_audio = audio_prov.get("owner_media") or {}
    if owner_audio:
        # The track is the owner's own, not a synthesised stand-in, so the
        # wording below would misdescribe the file. A person still has to
        # say whether it is good enough - that judgement is never inferred.
        return [
            f"the audio uses your own {', '.join(sorted(owner_audio))} and nobody has "
            "said yet whether it is good enough to publish: a human has to listen "
            "and record the verdict"]
    if audio_prov.get("production_grade_capable") is False:
        direction = (metadata.get("audio_plan") or {}).get("direction") or {}
        chosen = direction.get("chosen") or {}
        return [
            f"audio is {chosen.get('source', 'a synthesised stand-in')} standing in "
            f"for {direction.get('kind', 'music')}, which no check here can judge: "
            "a human has to listen and record the verdict "
            "(./content-machine audio-grade <id> --reviewer <you> --grade true|false)"]
    return []


def gate_blockers(pdir, metadata, qc_status, qc_failures, has_thumbnail,
                  audio_manifest, storyboard=None, storyboard_report=None):
    """Every rule standing between a rendered project and READY_FOR_REVIEW.

    Single source of truth, shared by ``run`` and ``status``. Keeping one
    implementation is the point: a second copy would drift from this one,
    which is precisely the failure this module now guards against.
    """
    blocking = _ingestion_problems(metadata)
    blocking.extend(ownermedia_mod.verification_problems(metadata, pdir))
    # Credits the licences require must be satisfiable, or the video is not
    # ready: they are added to the published description automatically, so
    # the only failure left is one that cannot be satisfied at all.
    board = storyboard if storyboard is not None else storyboard_mod.load(pdir.name)
    blocking.extend(visual_assets_mod.attribution_problems(
        visual_assets_mod.sources_for_production(metadata, board),
        metadata.get("description") or ""))
    if qc_status != "PASS":
        blocking.append(f"QC failed: {', '.join(qc_failures)}")
    title = metadata.get("selected_title") or ""
    if not title or title == PLACEHOLDER_TITLE:
        blocking.append("no title set (metadata.selected_title)")
    if not metadata.get("description"):
        blocking.append("no description set (metadata.description)")
    if not has_thumbnail:
        blocking.append("no thumbnail available")

    images_provenance = metadata.get("provenance", {}).get("images", {})
    blocking.extend(_visual_blockers(pdir, metadata, images_provenance))
    blocking.extend(_audio_blockers(pdir, metadata, audio_manifest))
    blocking.extend(_creative_quality_blockers(pdir, storyboard, audio_manifest))
    blocking.extend(quality.blockers(pdir, pdir / "output" / f"{pdir.name}.mp4"))

    blocking.extend(_research_blockers(pdir))

    # Audio rights gate: an unclearable track must never reach review.
    if audio_manifest and not audio_manifest.get("commercial_use_cleared", False):
        unclear = [l.get("layer_id") for l in audio_manifest.get("layers", [])
                   if not l.get("commercial_use")]
        blocking.append(f"audio not cleared for commercial use: {unclear}")
    return blocking


def _research_blockers(pdir):
    """A production that was meant to be researched and was not.

    Scoped to projects that carry a research brief, which is every
    production started from a goal. "Nobody could research it" is not "it
    needed no research": the video can be produced and previewed, but it
    cannot pass a gate that says this is a researched production until the
    research actually ran. Running it is always available from the
    dashboard; this is what makes not running it visible.
    """
    video_id = pdir.name
    if research.load_brief(video_id) is None:
        return []
    if research.load_findings(video_id) is not None:
        return []
    return ["research has not run for this production (it carries a research "
            "brief but no findings). Run research - every production is "
            "researched before it can be reviewed."]


def gate_digest(pdir, metadata, video_path):
    """Fingerprint every input a gate verdict depends on.

    A verdict is only meaningful for the state it was computed from. Storing
    this alongside the verdict makes a later edit to the spec, the assets or
    the provenance detectable as staleness instead of silently leaving a
    READY_FOR_REVIEW that no longer holds.
    """
    concept_id = (metadata.get("experiment") or {}).get("concept_id")
    concept = _load_concept(concept_id) if concept_id else None
    manifest_path = pdir / "audio" / "audio_manifest.json"
    audio_manifest = (json.loads(manifest_path.read_text())
                      if manifest_path.is_file() else {})
    spec_path = pdir / "video_spec.json"
    inputs = {
        "provenance_images": metadata.get("provenance", {}).get("images", {}),
        "selected_title": metadata.get("selected_title"),
        "description": metadata.get("description"),
        "visual_credits": visual_assets_mod.credits_block(
            visual_assets_mod.sources_for_production(metadata, storyboard_mod.load(pdir.name))),
        "concept_id": concept_id,
        "concept_procedural_ok": (concept or {}).get("procedural_visuals_acceptable"),
        "audio_cleared": audio_manifest.get("commercial_use_cleared"),
        "provenance_audio": {k: v for k, v in
                             (metadata.get("provenance", {}).get("audio", {}) or {}).items()
                             if k in ("production_grade", "production_grade_capable",
                                      "source", "plan_digest")},
        "spec": json.loads(spec_path.read_text()) if spec_path.is_file() else None,
        "images": sorted(
            (p.name, sha256(p))
            for p in list_assets(pdir / "images", SUPPORTED_IMAGE_EXTENSIONS)),
        "audio": sorted(
            (p.name, sha256(p))
            for p in list_assets(pdir / "audio", SUPPORTED_AUDIO_EXTENSIONS)),
        "video": sha256(video_path) if video_path.is_file() else None,
    }
    if metadata.get("ingestion"):
        inputs["ingestion"] = metadata["ingestion"]
        inputs["imported_bytes"] = [
            (asset["selected_path"], sha256(Path(asset["selected_path"]))
             if Path(asset["selected_path"]).is_file() else None)
            for asset in metadata["ingestion"].get("inputs", [])]
    blob = json.dumps(inputs, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(blob).hexdigest()


def project_is_busy(video_id):
    """Whether a mutating stage holds this project's lock right now.

    A non-blocking probe of the same fcntl lock every mutating domain
    function takes, so it is true for a CLI run, a web request and a Celery
    task alike, and it is never stored: an interrupted process releases the
    lock with its file descriptor, which is exactly why a crash cannot leave
    a project stuck looking busy.
    """
    lock_path = project_dir(video_id) / ".lock"
    if not lock_path.is_file():
        return False
    try:
        fd = os.open(lock_path, os.O_CREAT | os.O_RDWR)
    except OSError:
        return False
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return True
    else:
        fcntl.flock(fd, fcntl.LOCK_UN)
        return False
    finally:
        os.close(fd)


# --------------------------------------------------------------------------
# one state machine
# --------------------------------------------------------------------------

# A production used to describe itself in nine or ten labels at once:
# status.assets, status.render, status.qc, status.package, status.scenes,
# status.storyboard, three research labels, plus the recomputed verdict, plus
# a PipelineRun status per stage. Every surface then picked whichever subset
# it trusted, and no two picked the same one. These are the states - the one
# closed set - and PRODUCTION_STATES is their order of precedence, which is
# the machine: the first condition that holds is the state.
#
# Derived on every read from artefacts and the gate, never stored, so it
# cannot go stale and cannot be set by anything that merely wants it to be
# true. The per-stage labels stay on disk as the detail behind it.
PRODUCTION_STATES = (
    "WORKING",             # a mutating stage holds the lock right now
    "APPROVED",            # the latest human decision was approval
    "REVISING",            # a rejection asked for specific work; it is pending
    "NEEDS_ATTENTION",     # rendered, and the gate is holding something back
    "READY_FOR_REVIEW",    # rendered, gate clean, waiting on a person
    "WAITING_FOR_WORKER",  # image jobs are queued for a machine that is away
    "FAILED",              # a stage failed closed and recorded why
    "DRAFT",               # exists, nothing built yet
)


def _queued_image_jobs(video_id):
    """This project's generation jobs still waiting to be claimed."""
    try:
        import worker
        return [j for j in worker.load_jobs()
                if j.get("project_id") == video_id and j.get("state") == worker.QUEUED]
    except Exception:  # noqa: BLE001 - a read model must not fail on the queue
        return []


_STAGE_LABELS = ("subject_research", "competitor_research", "youtube_intelligence",
                 "storyboard", "scenes", "assets", "render", "qc", "package")


def production_state(video_id, metadata=None, verdict=None, blocking=None):
    """The one state a production is in, and one line saying why.

    ``{"state", "reason"}`` with ``state`` from PRODUCTION_STATES. Callers
    that already computed the gate pass ``verdict``/``blocking`` so the gate
    is not evaluated twice for one page; everything else is read here.
    """
    pdir = project_dir(video_id)
    if metadata is None:
        meta_path = pdir / "metadata.json"
        if not meta_path.is_file():
            return {"state": "DRAFT", "reason": "no such production"}
        try:
            metadata = json.loads(meta_path.read_text())
        except (OSError, ValueError):
            return {"state": "FAILED", "reason": "this project's metadata.json cannot be read"}

    if project_is_busy(video_id):
        return {"state": "WORKING", "reason": "a stage is running on this production now"}

    publish = metadata.get("publish") or {}
    if publish.get("approved_by_human") is True:
        return {"state": "APPROVED", "reason": "a person approved this cut"}

    pending = metadata.get("revision_pending") or {}
    if pending:
        number = pending.get("number")
        return {"state": "REVISING",
                "reason": f"revision {number} was asked for and has not been built yet"
                          if number else "a revision was asked for and has not been built yet"}

    rendered = (pdir / "output" / f"{video_id}.mp4").is_file()
    if rendered:
        if blocking is None or verdict is None:
            report = status_report(video_id)
            blocking = (report or {}).get("blocking") or []
        if blocking:
            first = blocking[0]
            more = f" (+{len(blocking) - 1} more)" if len(blocking) > 1 else ""
            return {"state": "NEEDS_ATTENTION", "reason": f"{first}{more}"}
        return {"state": "READY_FOR_REVIEW",
                "reason": "everything the studio can check has passed; the decision is a person's"}

    queued = _queued_image_jobs(video_id)
    if queued:
        try:
            import worker
            detail = worker.depicted_readiness()["detail"]
        except Exception:  # noqa: BLE001
            detail = "no capable worker has reported in"
        return {"state": "WAITING_FOR_WORKER",
                "reason": f"{len(queued)} image job(s) queued; {detail}"}

    status = metadata.get("status") or {}
    failed = [name for name in _STAGE_LABELS if status.get(name) == "FAILED"]
    if failed:
        reason = status.get("research_error") or f"{failed[0]} failed"
        return {"state": "FAILED", "reason": reason}

    return {"state": "DRAFT", "reason": "nothing has been built for this production yet"}


def status_report(video_id):
    """The pure verdict computation behind `status` - JSON-serializable.

    Answers the questions an autonomous system (or a web API) has to be able
    to answer: what is the state, was it computed from what is on disk right
    now, and what would block it if it were re-evaluated. Returns None if
    there is no such project. This is the one implementation; `cmd_status`
    and any future caller (e.g. a web API) both read it rather than
    recomputing the verdict themselves.
    """
    pdir = project_dir(video_id)
    meta_path = pdir / "metadata.json"
    if not meta_path.is_file():
        return None
    metadata = json.loads(meta_path.read_text())
    status = metadata.get("status", {})
    recorded = status.get("overall", "UNKNOWN")
    video_path = pdir / "output" / f"{video_id}.mp4"

    length = runtime(video_id, metadata=metadata)
    if not video_path.is_file():
        state = production_state(video_id, metadata=metadata,
                                 verdict="NOT_RENDERED", blocking=[])
        return {
            "video_id": video_id,
            "recorded": recorded,
            "verdict": "NOT_RENDERED",
            "blocking": [],
            "stale": None,
            "digest_state": None,
            "quality": quality.summary(pdir, video_path),
            "state": state["state"],
            "state_reason": state["reason"],
            "runtime_seconds": length["seconds"],
            "runtime_source": length["source"],
        }

    qc_path = pdir / "output" / "qc_report.json"
    qc_report = json.loads(qc_path.read_text()) if qc_path.is_file() else {}
    manifest_path = pdir / "audio" / "audio_manifest.json"
    audio_manifest = (json.loads(manifest_path.read_text())
                      if manifest_path.is_file() else {})

    # The verdict is recomputed from what is on disk right now, so it is
    # always current regardless of what metadata records.
    blocking = gate_blockers(
        pdir, metadata,
        qc_report.get("status", "MISSING"), qc_report.get("failures", []),
        bool(list_assets(pdir / "thumbnail", (".jpg", ".jpeg"))),
        audio_manifest)
    verdict = "READY_FOR_REVIEW" if not blocking else "NEEDS_ATTENTION"

    # Staleness answers a different question than the verdict: the verdict
    # is what holds now, staleness is whether the stored artefacts still
    # describe it.
    stored = status.get("gate_digest")
    if stored is None:
        digest_state = "ABSENT"
    elif stored != gate_digest(pdir, metadata, video_path):
        digest_state = "CHANGED"
    else:
        digest_state = "MATCHES"

    state = production_state(video_id, metadata=metadata,
                             verdict=verdict, blocking=blocking)
    return {
        "video_id": video_id,
        "recorded": recorded,
        "verdict": verdict,
        "blocking": blocking,
        "stale": recorded != verdict,
        "digest_state": digest_state,
        "quality": quality.summary(pdir, video_path),
        # The one state every surface shows, and the one line explaining it.
        # `verdict` stays as the gate's own narrower answer for the CLI and
        # the contract; it is an input to this, not a second headline.
        "state": state["state"],
        "state_reason": state["reason"],
        "runtime_seconds": length["seconds"],
        "runtime_source": length["source"],
    }


def list_projects():
    """Summaries of every project on disk, for a dashboard/listing view.

    A pure filesystem read. One unreadable/corrupt project must not break
    the ability to list the rest of them, so a bad metadata.json is skipped
    rather than raised.
    """
    if not PROJECTS_DIR.is_dir():
        return []
    summaries = []
    for pdir in sorted(PROJECTS_DIR.iterdir()):
        summary = project_summary(pdir.name)
        if summary is not None:
            summaries.append(summary)
    return summaries


def project_summary(video_id):
    """One project's dashboard summary, or None if it is not a readable
    project. The single shape list_projects() and a freshly created
    project both report in."""
    pdir = project_dir(video_id)
    meta_path = pdir / "metadata.json"
    if not pdir.is_dir() or not meta_path.is_file():
        return None
    try:
        metadata = json.loads(meta_path.read_text())
    except (OSError, ValueError):
        return None
    status = metadata.get("status", {})
    experiment = metadata.get("experiment") or {}
    length = runtime(pdir.name, metadata=metadata)
    return {
        "video_id": metadata.get("video_id", pdir.name),
        "selected_title": metadata.get("selected_title"),
        "concept_id": experiment.get("concept_id"),
        "niche": experiment.get("niche"),
        "overall_status": status.get("overall", "UNKNOWN"),
        # One runtime, and where it came from, so no surface has to pick
        # between four numbers that disagree (see runtime()).
        "runtime_seconds": length["seconds"],
        "runtime_source": length["source"],
        "created_utc": metadata.get("created_utc"),
        # Archived projects stay on disk, in every read model and in the
        # Review Center's history; they only leave the active views. Nothing
        # here deletes - permanent deletion is the operator's own act.
        "archived": bool(metadata.get("archived")),
        # The latest human decision was approval - the dashboard's "approved"
        # shelf, read from the one field record_review_decision writes.
        "approved": bool((metadata.get("publish") or {}).get("approved_by_human")),
        "revision": len(metadata.get("revisions") or []),
        # One servable image so a library of productions can be browsed by
        # eye rather than by id. A thumbnail if the render produced one,
        # else the first scene image, else nothing - no placeholder is
        # invented, because "no picture yet" is a true and useful answer.
        "preview_image": _preview_image(pdir),
    }


def _preview_image(pdir):
    """A project-relative path to the best single still, or None.

    Deliberately prefers the extracted thumbnail: it comes from the finished
    render, so it shows what the video actually looks like rather than one
    source asset.
    """
    # output/editable-media is where an owner-media assembly stages its
    # project-local copies, so a catalog-imported production has a picture
    # too rather than looking empty.
    for directory in ("thumbnail", "images", "output/editable-media"):
        found = list_assets(pdir / directory, SUPPORTED_IMAGE_EXTENSIONS)
        if found:
            return f"{directory}/{found[0].name}"
    return None


def set_archived(video_id, archived, actor, reason=""):
    """Mark a project archived (or restore it). Never deletes anything.

    Archiving is how development residue - test projects, abandoned
    experiments, demos - leaves the active product experience without any
    file being removed: ``metadata.archived`` records who did it, when and
    why, and every list that serves an operator's active view filters on
    it. Restoring is the same act in reverse. Like a review decision it
    needs a human-attributable actor; a system default is refused.
    """
    actor = (actor or "").strip()
    if not actor:
        raise ProjectError(["archiving needs a human-attributable actor"])
    with project_lock(video_id):
        pdir = project_dir(video_id)
        meta_path = pdir / "metadata.json"
        if not meta_path.is_file():
            raise ProjectError([f"no such project: {video_id}"])
        metadata = json.loads(meta_path.read_text())
        if archived:
            metadata["archived"] = {"at": utc_now(), "by": actor,
                                    "reason": (reason or "").strip()}
        else:
            metadata.pop("archived", None)
        metadata.setdefault("history", []).append({
            "utc": utc_now(), "event": "archived" if archived else "restored",
            "by": actor, "reason": (reason or "").strip()})
        save_metadata(pdir, metadata)
    return project_summary(video_id)


# The only project subdirectories any adapter may hand a file out of. Root
# files (metadata.json, video_spec.json, storyboard.json) are deliberately
# excluded: those are read models with their own endpoints, never raw
# downloads, and nothing outside these five is a deliverable or evidence.
ASSET_DIRS = ("output", "thumbnail", "images", "audio", "logs",
              ownermedia_mod.STAGED_DIRNAME, "revisions")


def project_file_path(video_id, relative):
    """Resolve a project-relative asset path that is safe to serve.

    The one place the "which files may leave the project directory" rule
    lives, so the web API, a future MCP adapter and the CLI all refuse the
    same things: absolute paths, `..` traversal, anything outside ASSET_DIRS,
    and symlinks that resolve out of the project. Raises ProjectError with a
    single problem string; returns the resolved Path of an existing file.
    """
    raw = str(relative or "")
    if not raw or raw.startswith(("/", "\\")) or "\\" in raw:
        raise ProjectError([f"not a servable asset path: {raw!r}"])
    parts = raw.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise ProjectError([f"not a servable asset path: {raw!r}"])
    if parts[0] not in ASSET_DIRS:
        raise ProjectError([f"{parts[0]!r} is not a servable asset directory"])
    if len(parts) < 2:
        raise ProjectError([f"no such asset: {raw}"])

    pdir = project_dir(video_id)
    if not (pdir / "metadata.json").is_file():
        raise ProjectError([f"not a project: {video_id}"])
    # resolve() follows symlinks, so a link planted inside images/ that points
    # at /etc/passwd lands outside the allowed directory and is refused here.
    allowed_root = pdir.resolve() / parts[0]
    candidate = (pdir / raw).resolve()
    if allowed_root not in candidate.parents:
        raise ProjectError([f"{raw!r} resolves outside the project"])
    if not candidate.is_file():
        raise ProjectError([f"no such asset: {raw}"])
    return candidate


def _file_entry(pdir, path):
    stat = path.stat()
    return {
        "path": str(path.relative_to(pdir)),
        "bytes": stat.st_size,
        "modified_utc": datetime.fromtimestamp(stat.st_mtime, timezone.utc)
        .replace(microsecond=0).isoformat().replace("+00:00", "Z"),
    }


def _read_json(path):
    try:
        return json.loads(path.read_text()) if path.is_file() else None
    except (OSError, ValueError):
        return None


def project_assets(video_id):
    """Everything on disk a reviewer can look at, as one read model.

    A pure filesystem read, like status_report(): it lists what exists and
    summarises the artefacts' own JSON (QC report, audio manifest,
    storyboard, publication package). It computes no verdict - status_report
    stays the only place that does - and every path it returns is relative
    and serveable through project_file_path(). None if there is no project.
    """
    pdir = project_dir(video_id)
    metadata = _read_json(pdir / "metadata.json")
    if metadata is None:
        return None

    video_path = pdir / "output" / f"{video_id}.mp4"
    video = _file_entry(pdir, video_path) if video_path.is_file() else None

    thumbnails = [_file_entry(pdir, p)
                  for p in list_assets(pdir / "thumbnail", (".jpg", ".jpeg", ".png"))]

    board = storyboard_mod.load(video_id)
    scene_by_image = {}
    job_ids = set()
    images_prov = (metadata.get("provenance") or {}).get("images") or {}
    if images_prov.get("job_id"):
        job_ids.add(images_prov["job_id"])
    job_ids.update(images_prov.get("scene_job_ids") or [])
    if board:
        for scene in board.get("scenes", []):
            if scene.get("image"):
                scene_by_image[scene["image"]] = scene["scene_id"]
            if (scene.get("generation") or {}).get("job_id"):
                job_ids.add(scene["generation"]["job_id"])
    lineage = _image_lineage(pdir, job_ids)
    images = []
    for p in list_assets(pdir / "images", SUPPORTED_IMAGE_EXTENSIONS):
        entry = _file_entry(pdir, p)
        entry["scene_id"] = scene_by_image.get(entry["path"])
        entry["generation"] = lineage.get(entry["path"])
        images.append(entry)

    audio = None
    audio_files = list_assets(pdir / "audio", SUPPORTED_AUDIO_EXTENSIONS)
    if audio_files:
        audio = _file_entry(pdir, audio_files[0])
        manifest = _read_json(pdir / "audio" / "audio_manifest.json") or {}
        audio.update({
            "seconds": manifest.get("actual_seconds"),
            "mean_volume_db": manifest.get("mean_volume_db"),
            "layers": [
                {"id": layer.get("layer_id"), "provider": layer.get("provider"),
                 "license": layer.get("license"), "voice": layer.get("voice")}
                for layer in manifest.get("layers", [])
            ],
            "commercial_use_cleared": manifest.get("commercial_use_cleared"),
            "attributions_required": manifest.get("attributions_required", []),
        })

    qc_report = _read_json(pdir / "output" / "qc_report.json")
    qc = None
    if qc_report:
        qc = {
            "status": qc_report.get("status"),
            "checks_run": qc_report.get("checks_run"),
            "checks_failed": qc_report.get("checks_failed"),
            "failures": qc_report.get("failures", []),
            "checks": [
                {"check": c.get("check"), "passed": c.get("passed"), "detail": c.get("detail")}
                for c in qc_report.get("checks", [])
            ],
        }

    storyboard = None
    if board:
        storyboard = {
            "scene_count": len(board.get("scenes", [])),
            "timeline_seconds": board.get("timeline_seconds"),
            "scenes": storyboard_mod.scene_summary(board),
        }

    package_json = _read_json(pdir / "output" / "publication_package.json")
    package = None
    if package_json:
        package = {
            "status": package_json.get("status"),
            "blocking_issues": package_json.get("blocking_issues", []),
            "generated_utc": package_json.get("generated_utc"),
            "path": "output/publication_package.json",
        }

    logs = sorted(
        (_file_entry(pdir, p) for p in (pdir / "logs").glob("*.log")
         if p.is_file()),
        key=lambda e: e["modified_utc"], reverse=True)[:10]

    visual_plan = metadata.get("visual_plan") or {}
    audio_prov = (metadata.get("provenance") or {}).get("audio") or {}
    audio_direction = (metadata.get("audio_plan") or {}).get("direction") or {}
    editing = None
    kdenlive_record = (metadata.get("editing") or {}).get("kdenlive")
    if kdenlive_record:
        project_file = pdir / kdenlive_record.get("project", "")
        render_file = pdir / kdenlive_record.get("render", "") if kdenlive_record.get("render") else None
        package_record = kdenlive_record.get("package") or {}
        archive_file = pdir / package_record["archive"] if package_record.get("archive") else None
        editing = {
            "kdenlive": dict(kdenlive_record),
            "project": _file_entry(pdir, project_file) if project_file.is_file() else None,
            "render": _file_entry(pdir, render_file) if render_file and render_file.is_file() else None,
            # The portable handoff: the project, its project-local media and
            # the provenance manifest in one file. Listed as an asset so the
            # person reviewing the video can actually take the edit away.
            "archive": (_file_entry(pdir, archive_file)
                        if archive_file and archive_file.is_file() else None),
        }
    # The owner's own media, as files a reviewer can open: what was chosen,
    # for which stage, and whether the staged bytes are still the ones that
    # were chosen. Served from owner-media/ like any other project asset.
    owner_media = ownermedia_mod.summary(metadata)
    for role in owner_media["roles"].values():
        for entry in role["entries"]:
            staged = pdir / entry["staged_path"]
            entry["file"] = _file_entry(pdir, staged) if staged.is_file() else None
    owner_media["problems"] = ownermedia_mod.verification_problems(metadata, pdir)
    visual_sources = visual_assets_mod.sources_for_production(metadata, board)

    return {
        "video_id": video_id,
        "video": video,
        "thumbnails": thumbnails,
        "images": images,
        "owner_media": owner_media,
        "visual_sources": visual_sources,
        "visual_attributions": visual_assets_mod.attributions(visual_sources),
        "images_provenance": {
            "provider": images_prov.get("provider"),
            "model": images_prov.get("model"),
            "production_grade": images_prov.get("production_grade"),
            "production_grade_claim": images_prov.get("production_grade_claim"),
            "notes": images_prov.get("notes"),
            # The deliverable set, not everything in images/: a retry that
            # wrote a file is residue, and a reviewer should see which
            # pictures the video actually uses.
            "scene_images": images_prov.get("scene_images") or [],
            "unreferenced_count": len(unreferenced_images(pdir)),
        },
        "visual_plan": {
            "prompt": visual_plan.get("prompt"),
            "negative_prompt": visual_plan.get("negative_prompt"),
            "style": visual_plan.get("style"),
        },
        "audio": audio,
        "audio_provenance": {
            "kind": audio_prov.get("kind"),
            "source": audio_prov.get("source"),
            "production_grade_capable": audio_prov.get("production_grade_capable"),
            "production_grade": audio_prov.get("production_grade"),
            "graded_by": audio_prov.get("graded_by"),
            "graded_utc": audio_prov.get("graded_utc"),
            "grade_notes": audio_prov.get("grade_notes"),
            "kind_reasoning": audio_direction.get("kind_reasoning"),
            "chosen_detail": (audio_direction.get("chosen") or {}).get("detail"),
            "considered": [
                {"source": c.get("source"), "available": c.get("available"),
                 "production_grade_capable": c.get("production_grade_capable"),
                 "rights": c.get("rights"), "cost": c.get("cost"),
                 "detail": c.get("detail")}
                for c in audio_direction.get("considered") or []
            ],
        },
        "qc": qc,
        "storyboard": storyboard,
        "package": package,
        "editing": editing,
        "logs": logs,
    }


def _image_lineage(pdir, job_ids):
    """path -> how that image was made, from the generation job store.

    Read-only over jobs/<id>.json: provider, model, prompt, seed, the
    request's size, and the worker that rendered it when it was remote.
    A job whose record is gone simply has no lineage; nothing is invented.
    """
    lineage = {}
    for job_id in sorted(job_ids):
        job = generation.load_job(job_id)
        if not job:
            continue
        request = job.get("request") or {}
        summary = {
            "job_id": job_id,
            "provider": job.get("provider"),
            "model": job.get("model"),
            "worker_id": job.get("worker_id"),
            "produces_depicted": job.get("produces_depicted"),
            "prompt": request.get("prompt"),
            "negative_prompt": request.get("negative_prompt"),
            "seed": request.get("seed"),
            "width": request.get("width"),
            "height": request.get("height"),
            "completed_at": job.get("completed_at"),
            "notes": job.get("notes"),
        }
        for asset in job.get("assets") or []:
            try:
                relative = str(Path(asset).resolve().relative_to(pdir.resolve()))
            except ValueError:
                continue
            lineage[relative] = summary
    return lineage


def cmd_status(args):
    """Report a project's verdict and whether it still applies.

    Thin formatter over `status_report` - see that function for the actual
    computation.
    """
    report = status_report(args.video_id)
    if report is None:
        log.error("No such project: %s", args.video_id)
        return 1

    print(f"project:  {report['video_id']}")
    print(f"recorded: {report['recorded']}")

    if report["verdict"] == "NOT_RENDERED":
        print("verdict:  NOT_RENDERED - no output video; run './content-machine "
              f"run {args.video_id}'")
        return 2

    print(f"verdict:  {report['verdict']}")
    if report["blocking"]:
        print("blocking:")
        for issue in report["blocking"]:
            print(f"  - {issue}")

    if report["stale"]:
        print(f"WARNING:  recorded status '{report['recorded']}' is STALE - a re-run "
              f"would produce '{report['verdict']}'")

    if report["digest_state"] == "ABSENT":
        print("digest:   absent (verdict predates digest tracking); "
              "re-run to establish it")
    elif report["digest_state"] == "CHANGED":
        print("digest:   CHANGED - project inputs differ from those the "
              "recorded verdict was computed from")
    else:
        print("digest:   matches the recorded verdict's inputs")

    return 0 if report["verdict"] == "READY_FOR_REVIEW" else 2


def run_pipeline(video_id):
    with project_lock(video_id):
        started = datetime.now(timezone.utc)
        try:
            pdir, spec, raw_spec, metadata = load_project(video_id)
        except ProjectError as e:
            log.error("Project validation failed with %d problem(s):", len(e.problems))
            for p in e.problems:
                log.error("  - %s", p)
            return StageResult(False, 1, "project validation failed", {"problems": e.problems})

        log_path, handler = attach_log_file(pdir)
        try:
            log.info("=== Stage 1/5: validate === OK")

            # A project with a storyboard renders its explicit scene plan; one
            # without keeps the original image-cycling contract untouched.
            board = storyboard_mod.load(video_id)
            storyboard_report = None
            if board is not None:
                problems = storyboard_mod.validate(board, pdir)
                if problems:
                    metadata["status"]["render"] = "FAILED"
                    metadata["status"]["overall"] = "FAILED"
                    save_metadata(pdir, metadata)
                    log.error("Storyboard is not renderable (%d problem(s)):",
                              len(problems))
                    for problem in problems:
                        log.error("  - %s", problem)
                    return StageResult(False, 1, "storyboard is not renderable", {"problems": problems})
                # The track the spec declares (already validated by
                # load_project) - not "the first file in audio/", which is
                # the wrong one whenever a hand-supplied source sits next
                # to the composed track.wav.
                audio_seconds = audio_duration(spec["audio_path"])
                storyboard_report = qc.qc_storyboard(board, pdir, audio_seconds=audio_seconds)
                qc.log_report(storyboard_report)
                (pdir / "output").mkdir(parents=True, exist_ok=True)
                (pdir / "output" / "storyboard_qc.json").write_text(
                    json.dumps(storyboard_report, indent=2) + "\n")
                if storyboard_report["status"] != "PASS":
                    metadata["status"]["render"] = "FAILED"
                    metadata["status"]["overall"] = "FAILED"
                    metadata["status"]["storyboard_qc"] = storyboard_report["status"]
                    save_metadata(pdir, metadata)
                    log.error("Storyboard QC failed: %s",
                              ", ".join(storyboard_report["failures"]))
                    return StageResult(False, 1, "storyboard QC failed", {"failures": storyboard_report["failures"]})
                metadata["status"]["storyboard_qc"] = storyboard_report["status"]
                try:
                    spec = storyboard_scene_spec(
                        pdir, json.loads((pdir / "video_spec.json").read_text()), board)
                except render.SpecValidationError as e:
                    metadata["status"]["render"] = "FAILED"
                    metadata["status"]["overall"] = "FAILED"
                    save_metadata(pdir, metadata)
                    log.error("Scene spec invalid (%d error(s)):", len(e.errors))
                    for err in e.errors:
                        log.error("  - %s", err)
                    return StageResult(False, 1, "scene spec invalid", {"errors": e.errors})
                log.info("Rendering %d storyboard scene(s)", len(board["scenes"]))

            # --- Stage 2: render -------------------------------------------------
            output_path = pdir / "output" / f"{video_id}.mp4"
            output_path.parent.mkdir(parents=True, exist_ok=True)
            log.info("=== Stage 2/5: render ===")
            try:
                render.render(spec, output_path)
            except SystemExit:
                metadata["status"]["render"] = "FAILED"
                metadata["status"]["overall"] = "FAILED"
                save_metadata(pdir, metadata)
                log.error("Render failed. Stage: render. Log: %s", log_path)
                log.error("Retry is safe: fix the reported ffmpeg error and re-run.")
                return StageResult(False, 1, "render failed")
            if not output_path.is_file():
                metadata["status"]["render"] = "FAILED"
                metadata["status"]["overall"] = "FAILED"
                save_metadata(pdir, metadata)
                log.error("ffmpeg reported success but no output file at %s", output_path)
                return StageResult(False, 1, "ffmpeg reported success but produced no output file")
            metadata["status"]["render"] = "OK"
            log.info("Rendered: %s (%.2f MB)", output_path,
                     output_path.stat().st_size / (1024 * 1024))

            # --- Stage 3: thumbnails ---------------------------------------------
            log.info("=== Stage 3/5: thumbnails ===")
            # The finished runtime, not the requested one: a crossfade overlaps
            # two scenes, so a scene render is shorter than the sum of its parts.
            finished_seconds = spec.get("timeline_seconds") or spec["duration_seconds"]
            candidates = extract_thumbnails(
                output_path, pdir / "thumbnail", finished_seconds, board=board)
            log.info("Extracted %d thumbnail candidate(s)", len(candidates))

            # --- Stage 4: QC ------------------------------------------------------
            log.info("=== Stage 4/5: quality control ===")
            report = qc.qc_video(
                output_path,
                expected={
                    "width": spec["width"], "height": spec["height"],
                    "fps": spec["fps"], "duration_seconds": finished_seconds,
                },
                source_images=(
                    [scene["image_path"] for scene in spec["scenes"]]
                    if spec.get("scenes") else spec["image_paths"]),
            )
            qc.log_report(report)
            (pdir / "output" / "qc_report.json").write_text(json.dumps(report, indent=2) + "\n")
            metadata["status"]["qc"] = report["status"]

            # --- Stage 4b: perceptual quality -------------------------------------
            # Technical validity above; whether it looks and sounds right for
            # its intent here. Informs review - only objective defects reach
            # the gate (quality.blockers) - and never fails the render.
            log.info("=== Stage 4b: perceptual quality ===")
            quality_report = assess_quality(pdir, metadata, board, raw_spec, output_path)
            metadata["status"]["quality"] = (quality_report or {}).get("verdict", "UNAVAILABLE")

            # --- Stage 5: package --------------------------------------------------
            log.info("=== Stage 5/5: publication package ===")
            audio_manifest = {}
            manifest_path = pdir / "audio" / "audio_manifest.json"
            if manifest_path.is_file():
                audio_manifest = json.loads(manifest_path.read_text())

            blocking = gate_blockers(
                pdir, metadata, report["status"], report["failures"],
                bool(candidates), audio_manifest, storyboard=board,
                storyboard_report=storyboard_report)
            digest = gate_digest(pdir, metadata, output_path)
            title = metadata.get("selected_title") or ""

            elapsed = (datetime.now(timezone.utc) - started).total_seconds()
            metadata["experiment"]["generation_seconds"] = round(elapsed, 2)

            # Where every picture came from and on what terms, read from the
            # production itself so it cannot drift from what was rendered.
            visual_sources = visual_assets_mod.sources_for_production(metadata, board)
            visual_credits = visual_assets_mod.attributions(visual_sources)
            if any(v["kind"] != "generated" for v in visual_sources):
                (pdir / "output" / "visual_credits.txt").write_text(
                    visual_assets_mod.credits_text(video_id, visual_sources))

            package = {
                "video_id": video_id,
                "generated_utc": utc_now(),
                "status": "READY_FOR_REVIEW" if not blocking else "NEEDS_ATTENTION",
                "blocking_issues": blocking,
                # Fingerprint of the inputs this verdict was computed from.
                # "content-machine status" compares it against the project on
                # disk, so an edit after the fact shows up as STALE.
                "gate_digest": digest,
                "video": {
                    "path": str(output_path.relative_to(ROOT)),
                    "sha256": sha256(output_path),
                    "size_bytes": output_path.stat().st_size,
                    "width": spec["width"],
                    "height": spec["height"],
                    "fps": spec["fps"],
                    "duration_seconds": finished_seconds,
                    "requested_duration_seconds": spec["duration_seconds"],
                    "video_codec": "h264",
                    "audio_codec": "aac",
                    "pixel_format": "yuv420p",
                    "container": "mp4",
                    "faststart": True,
                },
                "thumbnail": {
                    "primary": str(candidates[0].relative_to(ROOT)) if candidates else None,
                    "candidates": [str(c.relative_to(ROOT)) for c in candidates],
                    # The concept's own thumbnail direction, carried through so
                    # the person choosing a candidate can see what it was meant
                    # to say. Nothing here picks for them.
                    "concept": metadata.get("thumbnail_concept", ""),
                },
                "title": title,
                # The editorial description plus the credits the licences
                # require, appended automatically. gate_blockers has already
                # refused a production whose credits cannot be satisfied.
                "description": visual_assets_mod.description_with_credits(
                    metadata.get("description", ""), visual_sources),
                "description_credits": visual_assets_mod.credits_block(visual_sources),
                "tags": metadata.get("tags", []),
                "concept": metadata.get("concept", ""),
                "audience": metadata.get("audience", ""),
                "source_assets": (metadata.get("ingestion") or {}).get("inputs", []),
                "source_attributions_required": sorted({
                    asset["rights"]["attribution_text"]
                    for asset in (metadata.get("ingestion") or {}).get("inputs", [])
                    if (asset.get("rights") or {}).get("attribution_required")
                    and (asset.get("rights") or {}).get("attribution_text")} | set(visual_credits)),
                # Per scene: provider, creator, licence and terms reference,
                # retrieval date, who approved first use, and the ranking that
                # led to the choice. Generated scenes carry provider and seed.
                "visual_sources": visual_sources,
                "storyboard": {
                    "scenes": len(board["scenes"]),
                    "timeline_seconds": board["timeline_seconds"],
                    # Stated so a reviewer can see that a 1080p master was
                    # assembled from smaller sources, rather than inferring it.
                    "source_generation": board["source_generation"],
                    "motions": sorted({(s.get("motion") or {}).get("kind")
                                       for s in board["scenes"]}),
                    "qc": {"status": storyboard_report["status"],
                           "failures": storyboard_report["failures"]}
                    if storyboard_report else None,
                } if board else None,
                "generation": {
                    "renderer": "scripts/render.py (ffmpeg)",
                    "image_provider": metadata["provenance"]["images"]["provider"],
                    "image_production_grade": metadata["provenance"]["images"].get("production_grade"),
                    "image_notes": metadata["provenance"]["images"].get("notes"),
                    "audio_provider": metadata["provenance"]["audio"]["provider"],
                    "text_provider": metadata["provenance"]["text"]["provider"],
                    "generation_seconds": round(elapsed, 2),
                    "generation_cost_usd": metadata["experiment"]["generation_cost_usd"],
                },
                "audio": {
                    "commercial_use_cleared": audio_manifest.get("commercial_use_cleared"),
                    "attributions_required": audio_manifest.get("attributions_required", []),
                    "layers": [
                        {k: l.get(k) for k in ("layer_id", "provider", "license", "commercial_use")}
                        for l in audio_manifest.get("layers", [])
                    ],
                } if audio_manifest else None,
                "qc": {"status": report["status"], "failures": report["failures"]},
                # Perceptual findings inform the reviewer; the full report
                # sits next to this package.
                "perceptual_quality": {
                    "verdict": quality_report.get("verdict"),
                    "counts": quality_report.get("counts"),
                    "unavailable": [u["id"] for u in quality_report["coverage"]["unavailable"]],
                    "report": str(quality.report_path(pdir).relative_to(ROOT)),
                } if quality_report else None,
                # Things a human must confirm during review. Not blockers -
                # READY_FOR_REVIEW means assembled and ready to be checked, not
                # cleared to publish.
                "review_checklist": metadata.get("review_checklist", []),
                "publish": {
                    "approved_by_human": False,
                    "published": False,
                    "publication_id": None,
                    "published_utc": None,
                },
            }
            package_path = pdir / "output" / "publication_package.json"
            package_path.write_text(json.dumps(package, indent=2) + "\n")

            metadata["status"]["package"] = "OK"
            metadata["status"]["overall"] = package["status"]
            metadata["status"]["gate_digest"] = digest
            metadata["history"].append({
                "utc": utc_now(), "action": "run",
                "result": package["status"], "log": str(log_path.relative_to(ROOT)),
            })
            save_metadata(pdir, metadata)

            if blocking:
                log.warning("Status: NEEDS_ATTENTION")
                for issue in blocking:
                    log.warning("  - %s", issue)
            else:
                log.info("Status: READY_FOR_REVIEW")
            log.info("Package: %s", package_path)
            log.info("Log:     %s", log_path)
            return StageResult(
                not blocking, 0 if not blocking else 2, package["status"],
                {"blocking_issues": blocking, "gate_digest": digest,
                 "package_path": str(package_path)})
        finally:
            logging.getLogger().removeHandler(handler)
            handler.close()


def cmd_run(args):
    return run_pipeline(args.video_id).exit_code


def assess_quality(pdir, metadata, board, raw_spec, video_path):
    """Run every perceptual evaluation and write output/quality_report.json.

    Returns the report, or None if the assessment itself could not be set
    up. Never raises: a render that cannot be assessed is reported as
    unassessed, which the review surfaces as "not evaluated", never a pass.
    """
    try:
        concept = _load_concept((metadata.get("experiment") or {}).get("concept_id"))
        manifest_path = pdir / "audio" / "audio_manifest.json"
        audio_manifest = (json.loads(manifest_path.read_text())
                          if manifest_path.is_file() else {})
        report = quality.assess(
            pdir, video_path=video_path, metadata=metadata, storyboard=board,
            audio_manifest=audio_manifest, concept=concept, spec=raw_spec,
            holds_one_frame=holds_one_frame(concept))
        quality.write_report(pdir, report)
    except Exception:  # noqa: BLE001 - assessment must never fail a render
        log.exception("perceptual quality assessment could not run")
        return None
    log.info("Perceptual quality: %s (%d to review, %d defect(s), %d note(s))",
             report["verdict"], report["counts"]["warn"], report["counts"]["block"],
             report["counts"]["info"])
    for evaluation in report["evaluations"]:
        log.info("  %-22s %-14s %s", evaluation["id"], evaluation["status"], evaluation["summary"])
    return report


def run_quality(video_id):
    """Re-assess perceptual quality of the current render without re-rendering.

    Useful after a vision model is configured, or to refresh a stale report.
    The verdict is evidence for the reviewer: exit 2 only for an objective
    defect, which the review gate also holds on.
    """
    with project_lock(video_id):
        pdir = project_dir(video_id)
        meta_path = pdir / "metadata.json"
        if not meta_path.is_file():
            return StageResult(False, 1, f"not a project: {video_id}")
        video_path = pdir / "output" / f"{video_id}.mp4"
        if not video_path.is_file():
            log.error("Nothing to assess: %s has not been rendered", video_id)
            return StageResult(False, 1, "not rendered")
        metadata = json.loads(meta_path.read_text())
        spec_path = pdir / "video_spec.json"
        raw_spec = json.loads(spec_path.read_text()) if spec_path.is_file() else {}
        report = assess_quality(pdir, metadata, storyboard_mod.load(video_id),
                                raw_spec, video_path)
        if report is None:
            return StageResult(False, 1, "perceptual quality assessment could not run")
        metadata.setdefault("status", {})["quality"] = report["verdict"]
        save_metadata(pdir, metadata)
        defect = report["verdict"] == quality.DEFECT
        return StageResult(not defect, 2 if defect else 0, report["verdict"],
                           {"verdict": report["verdict"], "counts": report["counts"],
                            "report_path": str(quality.report_path(pdir))})


def cmd_quality(args):
    return run_quality(args.video_id).exit_code


def quality_report(video_id):
    """The perceptual quality report plus whether it is ``current`` for the
    render on disk, or None when this project's render was never assessed."""
    pdir = project_dir(video_id)
    report = quality.load_report(pdir)
    if report is None:
        return None
    report["current"] = quality.is_current(report, pdir / "output" / f"{video_id}.mp4")
    return report


def set_project_duration(video_id, seconds):
    """Re-target an existing project at a new length. Returns whether it moved.

    The storyboard is dropped when the length changes: it is a plan for a
    particular runtime, and keeping it would either stretch every shot or
    leave the video short. The generated images stay - they are reused by
    request digest, so re-planning costs nothing already paid for.
    """
    pdir = project_dir(video_id)
    spec_path = pdir / "video_spec.json"
    if not spec_path.is_file():
        raise ProjectError([f"not a project: {video_id}"])
    with project_lock(video_id):
        spec = json.loads(spec_path.read_text())
        if abs(float(spec.get("duration_seconds") or 0) - float(seconds)) < 0.01:
            return False
        spec["duration_seconds"] = float(seconds)
        spec_path.write_text(json.dumps(spec, indent=2) + "\n")
        metadata = json.loads((pdir / "metadata.json").read_text())
        metadata["duration_seconds"] = float(seconds)
        metadata.setdefault("status", {}).pop("storyboard", None)
        save_metadata(pdir, metadata)
        board_path = storyboard_mod.storyboard_path(video_id)
        if board_path.is_file():
            board_path.unlink()
    return True


# --------------------------------------------------------------------------
# runtime: one number, and one artefact entitled to state it
# --------------------------------------------------------------------------

# How long the video is was previously answerable from four places that
# disagreed: video_spec.duration_seconds (what was asked for),
# metadata.target.duration_seconds (a copy of the same), the storyboard's
# timeline_seconds (what was actually planned) and whatever a title template
# had typed into it. The title claimed six minutes over a ninety-second
# render, which is the failure this exists to make impossible.
#
# The rule: the timeline states the runtime. Everything that displays or
# claims a length reads it from here, and a target is only an answer while no
# timeline exists yet.
RUNTIME_FROM_TIMELINE = "timeline"
RUNTIME_FROM_TARGET = "target"
RUNTIME_UNKNOWN = "unknown"


def runtime(video_id, metadata=None, board=None):
    """This video's runtime and where the number came from.

    ``{"seconds": float|None, "source": "timeline"|"target"|"unknown"}``.

    ``timeline`` is the shot plan's own total - the sum of its shots less one
    overlap per dissolve, computed by storyboard.build_storyboard and
    therefore the only number that matches what ffmpeg will emit.
    ``target`` is what the project was asked for and is reported only until a
    plan exists. The two are normally equal because the plan is solved to hit
    the target; when they differ the plan wins, because the plan is what gets
    rendered.

    Takes already-loaded ``metadata``/``board`` when the caller has them, so
    a read model does not re-open the same files per field.
    """
    if board is None:
        board = storyboard_mod.load(video_id)
    timeline = (board or {}).get("timeline_seconds")
    if isinstance(timeline, (int, float)) and not isinstance(timeline, bool) and timeline > 0:
        return {"seconds": round(float(timeline), 3), "source": RUNTIME_FROM_TIMELINE}

    pdir = project_dir(video_id)
    if metadata is None:
        meta_path = pdir / "metadata.json"
        if meta_path.is_file():
            try:
                metadata = json.loads(meta_path.read_text())
            except (OSError, ValueError):
                metadata = {}
        else:
            metadata = {}
    candidates = [
        ((metadata.get("target") or {}).get("duration_seconds")),
        metadata.get("duration_seconds"),
    ]
    spec_path = pdir / "video_spec.json"
    if spec_path.is_file():
        try:
            candidates.append(json.loads(spec_path.read_text()).get("duration_seconds"))
        except (OSError, ValueError):
            pass
    for value in candidates:
        if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
            return {"seconds": round(float(value), 3), "source": RUNTIME_FROM_TARGET}
    return {"seconds": None, "source": RUNTIME_UNKNOWN}


# --------------------------------------------------------------------------
# titles: a headline, not a spec sheet
# --------------------------------------------------------------------------

# "The Science of Roast | How Coffee Beans Change | 6 Minutes" was the house
# style, and it is three separate mistakes: a runtime typed into text that no
# render is checked against, pipes that read as a filename, and a qualifier
# nobody searches for. A title is a headline. The runtime is already known -
# see runtime() - and does not need restating in prose where it can rot.
_RUNTIME_UNITS = (r"h|hr|hrs|hour|hours|m|min|mins|minute|minutes"
                  r"|s|sec|secs|second|seconds")
_RUNTIME_CLAIM = re.compile(rf"\b\d+(?:\.\d+)?\s*\+?\s*(?:{_RUNTIME_UNITS})\b\.?",
                            re.IGNORECASE)
# A runtime in brackets is always an annotation, wherever it sits.
_RUNTIME_BRACKETED = re.compile(
    rf"[([{{]\s*\d+(?:\.\d+)?\s*\+?\s*(?:{_RUNTIME_UNITS})\b\.?\s*[)\]}}]",
    re.IGNORECASE)
# A tail or head that is nothing but a runtime, with its separator.
_RUNTIME_TAIL = re.compile(
    rf"[\s,:;\-–—]+\d+(?:\.\d+)?\s*\+?\s*(?:{_RUNTIME_UNITS})\b\.?\s*$",
    re.IGNORECASE)
_LEADS_WITH_CONNECTIVE = re.compile(
    r"^(?:of|and|or|for|to|in|on|with|the|a|an)\b", re.IGNORECASE)


def natural_title(text, fallback=""):
    """A human headline: no pipe-separated segments, no runtime claim.

    Applied wherever a title is written rather than only where it is shown,
    so the claim never reaches metadata, a package or YouTube in the first
    place. Three passes, narrowest first:

    1. Keep the leading pipe segment. A title arriving as
       "Main | Qualifier | Length" from an older project or a model that
       ignored its instructions has its headline in that first segment; the
       rest is padding.
    2. Drop a bracketed runtime anywhere - "(10 Hours)" is an annotation
       whatever it is attached to.
    3. Drop a runtime that is the whole head or the whole tail.

    Deliberately conservative about embedded runtimes: "10 Hours of Brown
    Noise" *is* the headline for an ambient video, and cutting the number out
    of the middle of a sentence leaves "of Brown Noise". A title whose
    grammar depends on its number keeps it; what is forbidden is a runtime
    bolted on as a separate claim. Returns ``fallback`` if nothing survives.
    """
    raw = " ".join(str(text or "").split())
    if not raw:
        return fallback
    segments = [s.strip() for s in re.split(r"\s*[|·•]\s*", raw) if s.strip()]
    # A segment that is only a runtime carries nothing else: dropped whole
    # rather than left as an empty fragment.
    segments = [s for s in segments if _RUNTIME_CLAIM.sub("", s).strip(" ,.-–—")]
    head = segments[0] if segments else ""
    head = _RUNTIME_BRACKETED.sub(" ", head)
    head = _RUNTIME_TAIL.sub("", head)
    stripped = _RUNTIME_CLAIM.sub("", head, count=1).strip(" ,.-–—:")
    # Only take the leading-runtime cut when a real headline is left behind,
    # not a dangling preposition.
    if stripped and not _LEADS_WITH_CONNECTIVE.match(stripped):
        head = stripped
    head = " ".join(head.split()).strip(" ,.-–—:")
    return head or fallback


def produce_uses_scenes(video_id, metadata):
    """Whether one-click produce should build a storyboard for this project.

    The auto rule, kept deliberately small and inspectable: a storyboard,
    unless the project is the one shape that genuinely wants a held frame.

    This used to be the other way round - scenes only for narrated projects,
    image-cycling for everything else - because a scene was a concurrent
    ffmpeg input and a long video therefore could not have many of them. The
    piecewise renderer removed that limit, and with it the reason: cycling a
    handful of plates on a global Ken Burns move is a slideshow, and a
    half-hour slideshow is not what anyone meant by an ambient video. A
    storyboard gives every shot its own image, its own move and its own
    dissolve, which is the difference between an edit and a loop.

    The exception is a concept whose product *is* one held frame - a dark
    screen behind brown noise. It says so in its own visual direction and in
    the single-image template it is built from, and nothing here overrides
    that.
    """
    if storyboard_mod.load(video_id) is not None:
        return True
    if (metadata.get("script") or "").strip():
        return True
    return not holds_one_frame(
        _load_concept((metadata.get("experiment") or {}).get("concept_id")))


# What a deliberately-held frame looks like from the outside: a concept that
# says in words that nothing moves, or one built from the single-image
# template. Narrow and inspectable on purpose - inferring it from the niche
# instead would quietly turn real ambient videos back into slideshows.
_HELD_FRAME_PHRASES = ("no motion", "dark screen", "static frame",
                       "unchanging", "single static")
_HELD_FRAME_TEMPLATE = "long_static_ambient"


def holds_one_frame(concept):
    """Whether this concept's product is one unchanging picture."""
    if not concept:
        return False
    if _HELD_FRAME_TEMPLATE in (concept.get("spec_template") or ""):
        return True
    text = " ".join(str(concept.get(k) or "") for k in
                    ("visual_concept", "content_format")).lower()
    return any(phrase in text for phrase in _HELD_FRAME_PHRASES)


# How a production's pictures are sourced. "automatic" lets the studio
# decide (picture_source_decision); the rest are the creator's override.
PICTURE_SOURCE_MODES = ("automatic", "generated", "library", "procedural")


def _local_depicted_providers():
    """Configured providers that produce depicted imagery on this host
    (a directly reachable ComfyUI, an opted-in image API) - configuration
    only, never a network probe."""
    try:
        return [p.name for p in generation.Router().candidates()
                if p.produces_depicted and p.configured()]
    except Exception:  # noqa: BLE001 - a broken router config is "none", reported elsewhere
        return []


def picture_source_decision(metadata, concept, mode=None):
    """Where this production's pictures will come from on the next produce.

    ``{"source", "require_depicted", "reason"}``. ``source`` is one of
    ``library`` (the owner's chosen media, which always comes first),
    ``comfyui`` (generated on the creator computer or a configured depicted
    provider), ``comfyui_queued`` (generated, but no capable machine is
    online yet, so the jobs wait for it rather than failing), ``abstract``
    (procedural plates) or ``blocked`` (the override cannot be honoured, and
    produce stops with the reason). Never a quality claim.
    """
    import worker
    mode = mode or (metadata.get("visual_plan") or {}).get("source_mode") or "automatic"
    owner = ownermedia_mod.visuals(metadata)
    # No linked concept asks for nothing in particular, exactly as the image
    # stages read it.
    procedural_ok = concept is None or bool(concept.get("procedural_visuals_acceptable"))
    local = _local_depicted_providers()
    readiness = worker.depicted_readiness()
    starts_now = bool(local) or readiness["state"] in (worker.GPU_READY, worker.GPU_BUSY)
    enrolled = bool(local) or worker.remote_capable()

    if owner:
        return {"source": "library", "require_depicted": False,
                "reason": f"{len(owner)} picture(s) you chose from your library are "
                          "used for every scene; nothing is generated."}
    if mode == "library":
        return {"source": "blocked", "require_depicted": False,
                "reason": "You chose to use only your own media, and no pictures are "
                          "selected yet. Pick some under Assets, or switch to Automatic."}
    if mode == "procedural":
        return {"source": "abstract", "require_depicted": False,
                "reason": "Abstract test plates, as you chose. They are never "
                          "production-grade" + ("." if procedural_ok else
                          ", and this film needs depicted imagery to pass review.")}
    if mode == "generated" or (mode == "automatic" and (enrolled or not procedural_ok)):
        if starts_now:
            via = local[0] if local else (readiness.get("worker_id") or "the creator computer")
            return {"source": "comfyui", "require_depicted": True,
                    "reason": f"Generated with ComfyUI via {via}, one image per scene."}
        if enrolled:
            return {"source": "comfyui_queued", "require_depicted": True,
                    "reason": "Generated with ComfyUI. " + readiness["detail"]
                              + " - the image jobs wait for it, and production "
                              "continues when they land."}
        return {"source": "blocked", "require_depicted": True,
                "reason": "This film needs depicted imagery, and no ComfyUI or creator "
                          "computer is set up. Enroll the PC worker, set COMFYUI_URL, or "
                          "choose your own or licensed media."}
    return {"source": "abstract", "require_depicted": False,
            "reason": "No creator computer is set up, and abstract plates suit this "
                      "film; choose your own or licensed media for something specific."}


def asset_sourcing(video_id):
    """Everything the Assets step needs to offer a choice honestly: the
    stored preference, what the next produce would do with it, and which
    sources exist on this host right now."""
    import worker
    pdir = project_dir(video_id)
    meta_path = pdir / "metadata.json"
    if not meta_path.is_file():
        return None
    metadata = json.loads(meta_path.read_text())
    concept_id = (metadata.get("experiment") or {}).get("concept_id")
    concept = _load_concept(concept_id) if concept_id else None
    mode = (metadata.get("visual_plan") or {}).get("source_mode") or "automatic"
    readiness = worker.depicted_readiness()
    local = _local_depicted_providers()
    try:
        catalog = media_mod.load()["assets"].values()
    except media_mod.MediaError:
        catalog = []
    kinds = [((a.get("technical") or {}).get("kind")) for a in catalog]
    roles = ownermedia_mod.audio_roles(metadata)
    return {
        "video_id": video_id,
        "mode": mode,
        "modes": list(PICTURE_SOURCE_MODES),
        "pictures": picture_source_decision(metadata, concept, mode),
        "last_decision": (metadata.get("visual_plan") or {}).get("source_decision"),
        "procedural_acceptable": concept is None or bool(concept.get("procedural_visuals_acceptable")),
        "sound": {role: ("library" if role in roles else "generated")
                  for role in ("music", "ambience", "sfx")},
        "providers": {
            "comfyui": {
                "available": bool(local) or readiness["state"] in (worker.GPU_READY, worker.GPU_BUSY),
                "enrolled": bool(local) or worker.remote_capable(),
                "state": "provider_configured" if local else readiness["state"],
                "detail": (f"depicted-image provider configured: {', '.join(local)}"
                           if local else readiness["detail"]),
            },
            "licensed": {
                "available": True, "provider": "Openverse",
                "detail": "Free CC0, public-domain and CC BY media. You confirm each "
                          "licence at its source before it can be used.",
            },
            "library": {
                "available": bool(kinds),
                "images": sum(k in ("image", "video") for k in kinds),
                "audio": sum(k == "audio" for k in kinds),
            },
        },
    }


def set_picture_source(video_id, mode, actor):
    """Store how this production's pictures should be sourced."""
    if mode not in PICTURE_SOURCE_MODES:
        raise ProjectError([f"unknown picture source {mode!r}; expected one of "
                            f"{', '.join(PICTURE_SOURCE_MODES)}"])
    if not (actor or "").strip():
        raise ProjectError(["choosing a picture source needs a named actor"])
    with project_lock(video_id):
        pdir = project_dir(video_id)
        meta_path = pdir / "metadata.json"
        if not meta_path.is_file():
            raise ProjectError([f"no such project: {video_id}"])
        metadata = json.loads(meta_path.read_text())
        metadata.setdefault("visual_plan", {})["source_mode"] = mode
        metadata.setdefault("history", []).append(
            {"utc": utc_now(), "action": "picture_source", "result": mode, "by": actor})
        save_metadata(pdir, metadata)
    return asset_sourcing(video_id)


def run_produce(video_id, concept_id=None, duration=None, production_grade_visuals=None,
                scenes=None, image_source=None):
    """CONCEPT -> research -> creative -> images -> audio -> render -> QC -> package.

    Orchestration only: every stage below is the existing, independently
    tested typed domain function, called the same way its own cmd_* shim
    calls it. Scaffolding a new project shells out to experiment.py rather
    than importing it, since experiment.py already imports this module -
    importing it back would be circular for no benefit over the same CLI
    boundary every other stage already crosses.

    ``scenes`` picks the image stage: True forces storyboard -> scenes,
    False forces the single-plate ``visuals`` path, None (the default) lets
    produce_uses_scenes() decide from the project itself. Research always
    runs first and fails closed: a production that could not be researched
    stops there with the reason, rather than being built unresearched.

    Deliberately does not hold project_lock itself: each stage below
    acquires and releases its own lock, exactly as it does when the CLI
    calls them one at a time. An outer lock here would deadlock against
    them - fcntl locks are not reentrant within one process.
    """
    if image_source is not None and image_source not in PICTURE_SOURCE_MODES:
        return StageResult(False, 1, "Choose automatic, generated, library or procedural imagery")
    pdir = project_dir(video_id)
    if not pdir.exists():
        if not concept_id:
            log.error(
                "Project %s does not exist and no --concept-id was given "
                "to scaffold one from.", video_id)
            return StageResult(False, 1, "no project and no concept_id to scaffold from")
        log.info("=== Stage 1/6: concept -> scaffold ===")
        scaffold_cmd = [sys.executable, str(ROOT / "scripts" / "experiment.py"), "scaffold",
                        concept_id, video_id]
        if duration:
            scaffold_cmd += ["--duration", str(duration)]
        rc = subprocess.run(scaffold_cmd, cwd=str(ROOT)).returncode
        if rc != 0:
            log.error("Scaffold failed (exit %d)", rc)
            return StageResult(False, rc, "scaffold failed")
    else:
        log.info("=== Stage 1/6: concept === reusing existing project %s", video_id)
        if duration:
            # Explicitly asked for at a length: this is how an excerpt
            # becomes the full video. Changing the spec invalidates the
            # storyboard built for the old length, so it is rebuilt rather
            # than stretched - a 90-second scene plan is not a 30-minute one
            # with longer shots.
            changed = set_project_duration(video_id, float(duration))
            if changed:
                log.info("Length set to %.0fs; the scene plan will be rebuilt "
                         "for it.", float(duration))

    if image_source is not None:
        with project_lock(video_id):
            metadata = json.loads((pdir / "metadata.json").read_text())
            metadata.setdefault("visual_plan", {})["source_mode"] = image_source
            save_metadata(pdir, metadata)

    pending = (json.loads((pdir / "metadata.json").read_text())
               .get("revision_pending") or {})
    if pending:
        log.info("Revision %s: redoing what the reviewer asked for, reusing the rest",
                 pending.get("number"))

    log.info("=== Stage 2/6: research (audience and format, plus subject facts "
             "where the concept needs them) ===")
    result = run_research(video_id, force=bool(pending.get("force_research")))
    if not result.ok:
        return result
    if pending.get("force_research"):
        # Done once; resuming this revision must not pay for it again.
        with project_lock(video_id):
            metadata = json.loads((pdir / "metadata.json").read_text())
            if metadata.get("revision_pending"):
                metadata["revision_pending"]["force_research"] = False
                save_metadata(pdir, metadata)

    log.info("=== Stage 3/6: creative (title, script, description, image direction, audio plan) ===")
    profile_pending = (json.loads((pdir / "metadata.json").read_text())
                       .get("profile_pending") or {})
    if profile_pending.get("force_creative"):
        log.info("The creative profile changed (%s); writing the brief again",
                 ", ".join(profile_pending.get("changed") or []))
    result = run_creative(video_id, force=bool(profile_pending.get("force_creative")))
    if not result.ok:
        return result
    if profile_pending.get("force_creative"):
        with project_lock(video_id):
            creative_profile.clear_pending(video_id, "force_creative")
    # A new look, subject, niche or format means new pictures: the scene plan
    # is rebuilt rather than reused. A pacing-only change keeps its images.
    replan_visuals = bool(set(profile_pending.get("changed") or [])
                          & creative_profile.VISUAL_REPLAN_FIELDS)

    metadata = json.loads((pdir / "metadata.json").read_text())
    use_scenes = scenes if scenes is not None else produce_uses_scenes(video_id, metadata)
    concept = _load_concept((metadata.get("experiment") or {}).get("concept_id"))
    decision = picture_source_decision(metadata, concept, image_source)
    with project_lock(video_id):
        metadata = json.loads((pdir / "metadata.json").read_text())
        metadata.setdefault("visual_plan", {})["source_decision"] = dict(decision, utc=utc_now())
        save_metadata(pdir, metadata)
    log.info("Pictures: %s - %s", decision["source"], decision["reason"])
    if decision["source"] == "blocked":
        return StageResult(False, 1, decision["reason"])
    require_depicted = decision["require_depicted"]
    if use_scenes:
        log.info("=== Stage 4/6: images (storyboard -> one image per scene) ===")
        result = run_storyboard(video_id, force=replan_visuals)
        if not result.ok:
            return result
        result = run_scenes(video_id, depicted=True) if require_depicted else run_scenes(video_id)
    else:
        log.info("=== Stage 4/6: images (single plate set) ===")
        result = run_visuals(video_id, depicted=True) if require_depicted else run_visuals(video_id)
    if not result.ok:
        return result

    if production_grade_visuals is not None:
        # A human passed this explicitly on the command line - recorded
        # exactly as `init` records it, and applied AFTER run_visuals:
        # run_visuals unconditionally records what the provider actually
        # produced (False for procedural), so setting this claim any
        # earlier would just be overwritten by that.
        with project_lock(video_id):
            metadata = json.loads((pdir / "metadata.json").read_text())
            metadata.setdefault("provenance", {}).setdefault("images", {})[
                "production_grade"] = production_grade_visuals
            save_metadata(pdir, metadata)

    log.info("=== Stage 5/6: audio ===")
    result = run_audio(video_id)
    if not result.ok:
        return result

    log.info("=== Stage 6/6: render -> QC -> package ===")
    result = run_pipeline(video_id)
    if pending:
        _finish_revision(video_id, result)
    return result


def cmd_produce(args):
    return run_produce(
        args.video_id, concept_id=args.concept_id, duration=args.duration,
        production_grade_visuals=args.production_grade_visuals,
        scenes=args.scenes).exit_code


REVIEW_DECISIONS = ("approved", "rejected")


def record_review_decision(video_id, reviewer, decision, notes="", expected_digest=None):
    """A human's review verdict on a project, recorded once, atomically.

    This is the *only* place ``metadata.json.publish.approved_by_human`` is
    written - it does not "publish" anything (``publish.published`` /
    ``publication_id`` in ``output/publication_package.json`` stay
    untouched; publishing is a separate, unbuilt capability).

    ``decision`` is ``"approved"`` or ``"rejected"``. ``reviewer`` must be a
    non-empty human-attributable identity - the CLI sources it from a
    required ``--reviewer`` flag (never a default) and the DRF view sources
    it from ``request.user``; this function itself refuses an empty one so
    no automated caller can slip a system identity through either surface.

    The gate is re-checked from scratch here, not trusted from the caller:
    ``expected_digest`` must match a freshly computed ``gate_digest()`` (a
    stale snapshot is refused rather than silently accepted), and approval
    is refused outright whenever a fresh ``gate_blockers()`` call is
    non-empty - rejection carries no such requirement, since flagging a
    broken project is always allowed.
    """
    if decision not in REVIEW_DECISIONS:
        raise ReviewDecisionError(
            f"invalid decision: {decision!r} (expected 'approved' or 'rejected')")
    if not reviewer or not reviewer.strip():
        raise ReviewDecisionError("reviewer is required and must be a human identity")

    with project_lock(video_id):
        pdir = project_dir(video_id)
        meta_path = pdir / "metadata.json"
        if not meta_path.is_file():
            raise ReviewDecisionError(f"not a project: {video_id}")
        metadata = json.loads(meta_path.read_text())

        video_path = pdir / "output" / f"{video_id}.mp4"
        if not video_path.is_file():
            raise ReviewDecisionError(f"{video_id} has not been rendered yet")

        qc_path = pdir / "output" / "qc_report.json"
        qc_report = json.loads(qc_path.read_text()) if qc_path.is_file() else {}
        manifest_path = pdir / "audio" / "audio_manifest.json"
        audio_manifest = (json.loads(manifest_path.read_text())
                          if manifest_path.is_file() else {})

        current_digest = gate_digest(pdir, metadata, video_path)
        if expected_digest != current_digest:
            raise ReviewDecisionError(
                "expected_digest is stale: the project's current gate_digest "
                "does not match what this review decision was based on - "
                "re-fetch the project's status and retry")

        blocking = gate_blockers(
            pdir, metadata,
            qc_report.get("status", "MISSING"), qc_report.get("failures", []),
            bool(list_assets(pdir / "thumbnail", (".jpg", ".jpeg"))),
            audio_manifest)
        if decision == "approved" and blocking:
            raise ReviewDecisionError([f"cannot approve: {b}" for b in blocking])

        entry = {
            "utc": utc_now(),
            "reviewer": reviewer,
            "decision": decision,
            "notes": notes or "",
            "gate_digest": current_digest,
        }
        metadata.setdefault("review_history", []).append(entry)
        # A rejection revokes any prior approval - "approved" only ever
        # means "the most recent human decision was approval".
        metadata.setdefault("publish", {})["approved_by_human"] = decision == "approved"
        save_metadata(pdir, metadata)
        return entry


def reevaluate_gate(video_id):
    """Recompute and record the gate verdict for a rendered project, now.

    A human claim (a visual or audio grade) is a gate input, so recording one
    changes ``gate_digest``. Before this existed the stored digest then no
    longer matched, and every review decision was refused as "stale" until a
    full re-render - which is what made Reject look frozen. This re-derives
    the verdict from the artefacts on disk exactly as the package stage does
    (``gate_blockers`` + ``gate_digest``; nothing is trusted from metadata),
    and records it with the package and the project status. It renders
    nothing and grants nothing: a blocker stays a blocker.

    Returns the fresh ``status_report()``; None when there is no render yet.
    """
    with project_lock(video_id):
        pdir = project_dir(video_id)
        if not (pdir / "metadata.json").is_file():
            raise ProjectError([f"no such project: {video_id}"])
        _reevaluate_gate_locked(video_id, pdir)
    return status_report(video_id)


def _reevaluate_gate_locked(video_id, pdir):
    video_path = pdir / "output" / f"{video_id}.mp4"
    if not video_path.is_file():
        return None
    metadata = json.loads((pdir / "metadata.json").read_text())
    qc_path = pdir / "output" / "qc_report.json"
    qc_report = json.loads(qc_path.read_text()) if qc_path.is_file() else {}
    manifest_path = pdir / "audio" / "audio_manifest.json"
    audio_manifest = (json.loads(manifest_path.read_text())
                      if manifest_path.is_file() else {})
    blocking = gate_blockers(
        pdir, metadata,
        qc_report.get("status", "MISSING"), qc_report.get("failures", []),
        bool(list_assets(pdir / "thumbnail", (".jpg", ".jpeg"))),
        audio_manifest)
    digest = gate_digest(pdir, metadata, video_path)
    verdict = "READY_FOR_REVIEW" if not blocking else "NEEDS_ATTENTION"
    package_path = pdir / "output" / "publication_package.json"
    if package_path.is_file():
        package = json.loads(package_path.read_text())
        package.update({"status": verdict, "blocking_issues": blocking,
                        "gate_digest": digest, "reevaluated_utc": utc_now()})
        package_path.write_text(json.dumps(package, indent=2) + "\n")
    status = metadata.setdefault("status", {})
    status["overall"] = verdict
    status["gate_digest"] = digest
    metadata.setdefault("history", []).append(
        {"utc": utc_now(), "action": "reevaluate", "result": verdict})
    save_metadata(pdir, metadata)
    return verdict


# What a reviewer can send back, and what each one makes the next pass redo.
# Anything not named is reused: research stays cached, images stay on disk,
# the mix stays rendered, unless the feedback is about them.
REVISION_AREAS = {
    "research": "re-research the subject and the competition",
    "direction": "re-develop the creative direction and the shot plan",
    "visuals": "make new pictures",
    "audio": "re-compose the sound",
    "edit": "re-cut: new shot plan, pacing and transitions",
}


# How plain feedback maps onto what to redo when the reviewer did not say.
# Deterministic and inspectable on purpose: the inferred areas are recorded
# as inferred on the revision, so history shows what the studio chose.
_REVISION_SIGNALS = {
    "research": ("research", "competitor", "accurate", "inaccurate", "fact",
                 "evidence", "other channels", "what works"),
    "direction": ("concept", "mood", "feel", "tone", "direction", "style", "vibe",
                  "theme", "overall", "atmosphere", "cozier", "cosier", "calmer"),
    "visuals": ("picture", "image", "imagery", "visual", "colour", "color", "palette",
                "lighting", "bright", "dark", "blurry", "saturat", "contrast",
                "photo", "artifact", "artefact", "ugly", "window", "lamp"),
    "audio": ("sound", "audio", "music", "loud", "quiet", "volume", "ambience",
              "ambient noise", "noise", "mix", "piano", "melody", "pad", "thunder",
              "birds", "hiss", "voice", "narration", "rain sound", "drone"),
    "edit": ("pace", "pacing", "slow", "fast", "cut", "transition", "dissolve",
             "movement", "motion", "zoom", "pan", "shot", "repetitive", "boring",
             "loop", "jarring"),
}


def infer_revision_areas(feedback):
    """The areas plain feedback is about, in REVISION_AREAS order.

    Feedback that names nothing recognisable redoes the creative direction,
    which re-plans the shots and re-makes the pictures - the broadest change
    short of starting over - and leaves the sound alone.
    """
    text = (feedback or "").lower()
    found = [area for area in REVISION_AREAS
             if any(signal in text for signal in _REVISION_SIGNALS.get(area, ()))]
    return found or ["direction"]


def start_revision(video_id, reviewer, feedback, areas, expected_digest=None):
    """Reject the current cut with notes, and set up the next one.

    What makes rejection a step forward instead of a dead end:

    - the rejection is recorded through ``record_review_decision`` (same
      reviewer rule, same digest check), so history reads the same either way;
    - the cut that was rejected - render, thumbnails, QC report, package -
      moves to ``revisions/<n>/`` together with whatever the feedback asks to
      redo, so nothing is lost and nothing stale can be approved by accident;
    - the feedback, verbatim, is kept on ``metadata.revisions`` and is handed
      to the creative stages as reviewer notes they must address;
    - only the named ``areas`` are invalidated. Everything else is reused by
      the next ``produce``, which the caller starts. No areas means "decide
      from my notes": ``infer_revision_areas`` reads the feedback and the
      revision records that the areas were inferred.

    It never sets a production-grade claim. Clearing the claims about media
    that is being replaced is a negative, and an absent claim blocks review.
    """
    feedback = (feedback or "").strip()
    if not feedback:
        raise ReviewDecisionError("say what should change - a revision needs feedback")
    areas = list(dict.fromkeys(areas or []))
    unknown = [a for a in areas if a not in REVISION_AREAS]
    if unknown:
        raise ReviewDecisionError(
            f"unknown revision area(s): {', '.join(unknown)} "
            f"(expected some of {', '.join(REVISION_AREAS)})")
    inferred = not areas
    if inferred:
        areas = infer_revision_areas(feedback)

    record_review_decision(video_id, reviewer, "rejected", notes=feedback,
                           expected_digest=expected_digest)

    with project_lock(video_id):
        pdir = project_dir(video_id)
        metadata = json.loads((pdir / "metadata.json").read_text())
        revisions = metadata.setdefault("revisions", [])
        number = len(revisions) + 1
        archive = pdir / "revisions" / f"{number:02d}"
        archive.mkdir(parents=True, exist_ok=True)
        moved = []

        def stash(relative):
            src = pdir / relative
            if src.exists():
                dest = archive / relative
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(src), str(dest))
                moved.append(relative)

        # The cut itself, always: what was rejected must not stay reviewable.
        stash(f"output/{video_id}.mp4")
        for name in ("qc_report.json", "publication_package.json", "storyboard_qc.json"):
            stash(f"output/{name}")
        stash("thumbnail")

        visuals = "visuals" in areas or "direction" in areas
        replan = visuals or "edit" in areas
        recreate = visuals or "audio" in areas or "research" in areas
        if visuals:
            stash("images")
            images_prov = metadata.setdefault("provenance", {}).setdefault("images", {})
            images_prov.pop("production_grade", None)
            images_prov.pop("production_grade_claim", None)
        if "audio" in areas:
            stash("audio")
            audio_prov = metadata.setdefault("provenance", {}).setdefault("audio", {})
            for key in ("production_grade", "graded_by", "graded_utc", "grade_notes"):
                audio_prov.pop(key, None)
        if replan:
            stash("storyboard.json")
            metadata.setdefault("status", {}).pop("storyboard", None)
        visual_plan = metadata.setdefault("visual_plan", {})
        if visuals:
            # Regenerated from the brief + reviewer notes on the next pass.
            for key in ("prompt", "direction", "scene_motifs"):
                visual_plan.pop(key, None)
        if "audio" in areas or "research" in areas:
            (metadata.setdefault("audio_plan", {})).pop("composition", None)

        status = metadata.setdefault("status", {})
        for key in ("render", "qc", "package", "gate_digest"):
            status.pop(key, None)
        status["overall"] = "REVISING"
        entry = {
            "number": number,
            "utc": utc_now(),
            "reviewer": reviewer,
            "feedback": feedback,
            "areas": areas,
            "areas_inferred": inferred,
            "invalidated": moved,
            "archived_to": str(archive.relative_to(pdir)),
            "state": "PENDING",
        }
        revisions.append(entry)
        metadata["revision_pending"] = {
            "number": number,
            "force_research": "research" in areas,
            "recreate": recreate,
        }
        metadata.setdefault("history", []).append(
            {"utc": utc_now(), "action": "revision", "result": f"revision {number}",
             "areas": areas})
        save_metadata(pdir, metadata)
        (archive / "revision.json").write_text(json.dumps(entry, indent=2) + "\n")
    log.info("Revision %d of %s started by %s: %s", number, video_id, reviewer, ", ".join(areas))
    return entry


def _finish_revision(video_id, result):
    """Record how the pass that a pending revision started ended."""
    pdir = project_dir(video_id)
    meta_path = pdir / "metadata.json"
    if not meta_path.is_file():
        return
    with project_lock(video_id):
        metadata = json.loads(meta_path.read_text())
        pending = metadata.get("revision_pending")
        if not pending:
            return
        for entry in metadata.get("revisions", []):
            if entry.get("number") == pending.get("number"):
                entry["state"] = "RENDERED" if result.exit_code in (0, 2) else "FAILED"
                entry["finished_utc"] = utc_now()
        if result.exit_code in (0, 2):
            metadata.pop("revision_pending", None)
        save_metadata(pdir, metadata)


def revision_feedback(metadata):
    """Every revision's feedback, oldest first - all of it still applies."""
    return [r["feedback"] for r in (metadata.get("revisions") or []) if r.get("feedback")]


def _creative_research_brief(video_id, metadata):
    """The research brief the creative stages see: the operator's brief plus
    the reviewer's revision notes, which the prompt marks as must-address."""
    brief = research.load_brief(video_id)
    notes = revision_feedback(metadata)
    if notes:
        brief = dict(brief or {}, revision_feedback=notes)
    return brief


def cmd_archive(args):
    try:
        summary = set_archived(args.video_id, not args.restore, args.by, reason=args.reason)
    except ProjectError as e:
        log.error(str(e))
        return 1
    log.info("%s is now %s (nothing was deleted)", summary["video_id"],
             "archived" if summary["archived"] else "active")
    return 0


def cmd_approve(args):
    try:
        entry = record_review_decision(
            args.video_id, args.reviewer, "approved",
            notes=args.notes, expected_digest=args.expected_digest)
    except ProjectError as e:
        log.error(str(e))
        return 1
    log.info("Approved by %s at %s", entry["reviewer"], entry["utc"])
    return 0


def cmd_reject(args):
    try:
        entry = record_review_decision(
            args.video_id, args.reviewer, "rejected",
            notes=args.notes, expected_digest=args.expected_digest)
    except ProjectError as e:
        log.error(str(e))
        return 1
    log.info("Rejected by %s at %s", entry["reviewer"], entry["utc"])
    return 0


def save_metadata(pdir, metadata):
    (pdir / "metadata.json").write_text(json.dumps(metadata, indent=2) + "\n")


def main():
    # The same .env the web/Celery processes load (cmweb/settings/base.py),
    # so a stage behaves identically whichever entry point started it.
    # Values already in the shell environment win over the file.
    envfile.load_env_file()
    parser = argparse.ArgumentParser(
        description="Content Machine project lifecycle.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_import = sub.add_parser("import-media", help="new project from cataloged still images and audio")
    p_import.add_argument("video_id")
    p_import.add_argument("--catalog", type=Path, default=media_mod.DEFAULT_CATALOG)
    p_import.add_argument("--image-id", action="append", required=True, help="repeat in desired sequence order")
    p_import.add_argument("--audio-id", required=True)
    p_import.add_argument("--title", required=True)
    p_import.add_argument("--description", required=True)
    p_import.add_argument("--duration", type=float)
    p_import.add_argument("--width", type=int, default=1920)
    p_import.add_argument("--height", type=int, default=1080)
    p_import.add_argument("--fps", type=int, default=30)
    p_import.add_argument("--transition-seconds", type=float, default=0.75)
    p_import.add_argument("--motion", choices=motion_mod.MOTIONS, default="zoom_in")
    p_import.add_argument(
        "--allow-unverified-audio", action="store_true",
        help="private review bootstrap only; keep the rights gate blocked until the track is verified")
    p_import.set_defaults(func=cmd_import_media)

    p_owner = sub.add_parser(
        "owner-media",
        help="use your own cataloged media for a production's visuals or audio")
    p_owner.add_argument("video_id")
    p_owner.add_argument("--catalog", type=Path, default=media_mod.DEFAULT_CATALOG)
    for role in ownermedia_mod.ROLES:
        p_owner.add_argument(f"--{role}", action="append", metavar="ASSET_ID",
                             help=f"catalog asset for {ownermedia_mod.ROLE_LABELS[role]}; "
                                  f"repeat in the order it should be used")
        p_owner.add_argument(f"--clear-{role}", action="store_true",
                             help=f"stop using owner media for {ownermedia_mod.ROLE_LABELS[role]}")
    p_owner.add_argument("--actor", required=True,
                         help="who is choosing this media (a selection is attributable)")
    p_owner.set_defaults(func=cmd_owner_media)

    p_init = sub.add_parser("init", help="create a project from a folder of images + an audio file")
    p_init.add_argument("video_id")
    p_init.add_argument("--images", required=True, help="directory of source images")
    p_init.add_argument("--audio", required=True, help="audio file")
    p_init.add_argument("--title", default=None)
    p_init.add_argument("--concept", default=None)
    p_init.add_argument("--audience", default=None)
    p_init.add_argument("--width", type=int, default=1920)
    p_init.add_argument("--height", type=int, default=1080)
    p_init.add_argument("--fps", type=int, default=30)
    p_init.add_argument("--duration", type=float, default=None,
                        help="seconds; defaults to the audio track's length")
    p_init.add_argument("--seconds-per-image", type=float, default=4.0)
    p_init.add_argument("--copy", action="store_true",
                        help="copy assets instead of hardlinking them")
    p_init.add_argument("--force", action="store_true", help="re-initialize an existing project")
    p_init.add_argument(
        "--production-grade-visuals", dest="production_grade_visuals",
        action="store_const", const=True, default=None,
        help="declare the supplied images as production-grade. Without this "
             "the claim is undeclared and review is blocked until it is set.")
    p_init.set_defaults(func=cmd_init)

    p_val = sub.add_parser("validate", help="check a project's assets and spec")
    p_val.add_argument("video_id")
    p_val.set_defaults(func=cmd_validate)

    p_research = sub.add_parser(
        "research", help="audience/format research (and subject facts where the concept "
                         "needs them), cached once; required for every production")
    p_research.add_argument("video_id")
    p_research.add_argument("--concept-id", dest="concept_id", default=None,
                            help="defaults to metadata.experiment.concept_id")
    p_research.add_argument("--force", action="store_true",
                            help="re-research even if a cached artifact exists")
    p_research.add_argument("--question", default=None,
                            help="also research this question and add its sourced answers")
    p_research.set_defaults(func=cmd_research)

    p_creative = sub.add_parser(
        "creative", help="generate title, script, description, image direction and audio plan")
    p_creative.add_argument("video_id")
    p_creative.add_argument("--force", action="store_true",
                            help="overwrite fields already set, instead of filling in only what is missing")
    p_creative.set_defaults(func=cmd_creative)

    p_audio = sub.add_parser("audio", help="compose the project's audio track from its audio plan")
    p_audio.add_argument("video_id")
    p_audio.add_argument("--duration", type=float, default=None,
                         help="override target seconds (defaults to the video duration)")
    p_audio.set_defaults(func=cmd_audio)

    p_vis = sub.add_parser("visuals", help="generate the project's images via the provider router")
    p_vis.add_argument("video_id")
    p_vis.add_argument("--prompt", default=None, help="defaults to metadata.visual_plan.prompt")
    p_vis.add_argument("--negative", default=None)
    p_vis.add_argument("--count", type=int, default=None)
    p_vis.add_argument("--width", type=int, default=None)
    p_vis.add_argument("--height", type=int, default=None)
    p_vis.add_argument("--seed", type=int, default=None)
    p_vis.add_argument("--model", default=None)
    p_vis.add_argument("--style", default=None, help="procedural fallback style")
    p_vis.add_argument("--depicted", action="store_true",
                       help="require depicted imagery even if the concept allows plates")
    p_vis.set_defaults(func=cmd_visuals)

    p_grade = sub.add_parser("visual-grade",
                             help="record a human's production-grade claim for the visuals")
    p_grade.add_argument("video_id")
    p_grade.add_argument("grade", choices=("true", "false"))
    p_grade.add_argument("--reviewer", required=True, help="a human identity, never a default")
    p_grade.add_argument("--notes", default="")
    p_grade.set_defaults(func=cmd_visual_grade)

    p_agrade = sub.add_parser(
        "audio-grade",
        help="record a human's production-grade claim for the audio (listen first)")
    p_agrade.add_argument("video_id")
    p_agrade.add_argument("grade", choices=("true", "false"))
    p_agrade.add_argument("--reviewer", required=True, help="a human identity, never a default")
    p_agrade.add_argument("--notes", default="")
    p_agrade.set_defaults(func=cmd_audio_grade)

    p_story = sub.add_parser(
        "storyboard", help="derive this project's scene plan from its script and format profile")
    p_story.add_argument("video_id")
    p_story.add_argument("--niche", default=None, help="format profile to shape it")
    p_story.add_argument("--scenes", type=int, default=None)
    p_story.add_argument("--source-width", type=int, default=None)
    p_story.add_argument("--source-height", type=int, default=None)
    p_story.add_argument("--force", action="store_true",
                         help="discard already-assigned scene images/motifs")
    p_story.set_defaults(func=cmd_storyboard)

    p_scenes = sub.add_parser("scenes", help="generate (or reuse) one image per storyboard scene")
    p_scenes.add_argument("video_id")
    p_scenes.add_argument("--force", action="store_true",
                          help="regenerate every scene, even ones with an image already")
    p_scenes.add_argument("--depicted", action="store_true",
                          help="require depicted imagery even if the concept allows plates")
    p_scenes.set_defaults(func=cmd_scenes)

    p_prov = sub.add_parser("providers", help="show generation provider health")
    p_prov.add_argument("--depicted", action="store_true",
                        help="only providers that can produce depicted imagery")
    p_prov.set_defaults(func=cmd_providers)

    p_run = sub.add_parser("run", help="validate -> render -> thumbnails -> QC -> package")
    p_run.add_argument("video_id")
    p_run.set_defaults(func=cmd_run)

    p_quality = sub.add_parser(
        "quality", help="re-assess the current render's perceptual quality (no re-render)")
    p_quality.add_argument("video_id")
    p_quality.set_defaults(func=cmd_quality)

    p_kdenlive = sub.add_parser(
        "kdenlive", help="build, verify and optionally render an editable Kdenlive project")
    p_kdenlive.add_argument("video_id")
    p_kdenlive.add_argument(
        "--no-render", action="store_true",
        help="write and verify the editable project without producing a second MP4")
    p_kdenlive.set_defaults(func=cmd_kdenlive)

    p_status = sub.add_parser(
        "status", help="report a project's verdict and whether it still applies")
    p_status.add_argument("video_id")

    p_produce = sub.add_parser(
        "produce", help="concept -> creative -> images -> audio -> render -> QC -> package")
    p_produce.add_argument("video_id")
    p_produce.add_argument("--concept-id", dest="concept_id", default=None,
                           help="scaffold a new project from this concept if video_id doesn't exist yet")
    p_produce.add_argument("--duration", type=float, default=None,
                           help="override the concept template's duration, in seconds")
    p_produce.add_argument(
        "--production-grade-visuals", dest="production_grade_visuals",
        action="store_const", const=True, default=None,
        help="declare the generated visuals as production-grade (a human decision - see init)")
    p_produce.add_argument(
        "--scenes", dest="scenes", action="store_const", const=True, default=None,
        help="build a storyboard and one image per scene (default: automatic - "
             "projects with narration or an existing storyboard use scenes)")
    p_produce.add_argument(
        "--no-scenes", dest="scenes", action="store_const", const=False,
        help="force the single-plate image path even if the project has narration")
    p_produce.set_defaults(func=cmd_produce)
    p_status.set_defaults(func=cmd_status)

    p_approve = sub.add_parser(
        "approve", help="record a human's approval (requires a fresh, matching gate digest)")
    p_approve.add_argument("video_id")
    p_approve.add_argument("--reviewer", required=True,
                           help="a human-attributable identity - never a service/system default")
    p_approve.add_argument("--notes", default="")
    p_approve.add_argument(
        "--expected-digest", dest="expected_digest", required=True,
        help="gate_digest this approval was based on (see 'status'); a mismatch is refused")
    p_approve.set_defaults(func=cmd_approve)

    p_reject = sub.add_parser("reject", help="record a human's rejection")
    p_reject.add_argument("video_id")
    p_reject.add_argument("--reviewer", required=True,
                          help="a human-attributable identity - never a service/system default")
    p_reject.add_argument("--notes", default="")
    p_reject.add_argument(
        "--expected-digest", dest="expected_digest", required=True,
        help="gate_digest this rejection was based on (see 'status'); a mismatch is refused")
    p_reject.set_defaults(func=cmd_reject)

    p_archive = sub.add_parser(
        "archive", help="hide a project from active views without deleting anything")
    p_archive.add_argument("video_id")
    p_archive.add_argument("--by", required=True,
                           help="a human-attributable identity - never a service/system default")
    p_archive.add_argument("--reason", default="")
    p_archive.add_argument("--restore", action="store_true",
                           help="put an archived project back in the active views")
    p_archive.set_defaults(func=cmd_archive)

    args = parser.parse_args()

    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        log.error("ffmpeg and ffprobe must be installed and on PATH.")
        return 1
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
