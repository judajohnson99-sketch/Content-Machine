#!/usr/bin/env python3
"""A production's creative profile: Niche, Format and Creative Style.

Three decisions shape everything a production makes - who it is for (niche),
what kind of video it is (format), and how it looks, sounds and moves
(style). They are inferred from the creator's goal (``goal.derive_plan``) and
are editable from the dashboard afterwards. This module is the one place
that reads and writes them, and it stores them where every stage already
looks: the production's concept.

- **Niche** is ``concept.niche``, mirrored into the research brief, so
  research, competitor intelligence and the creative prompt all use it.
- **Format** is ``concept.content_format`` (plus the read-only structure
  the spec was scaffolded from).
- **Style** is ``concept.visual_concept`` and ``concept.audio_concept`` -
  which visual direction, image prompts and sound design already read - plus
  ``concept.creative_style``: tone for the script, and pacing and editing,
  which ``style_directives`` turns into shot and dissolve lengths.

A production whose concept is shared (a catalogue concept several projects
use) is given its own copy the first time its profile is edited, so changing
one production never changes another. A production with no concept at all -
an import, an early test - gets one *adopted* from what its own metadata
says, labelled ``derived_from_project``; "no concept linked" is no longer a
reason research cannot run.

Standard library only.
"""
import json
import logging
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import goal as goal_mod  # noqa: E402
import research as research_mod  # noqa: E402

log = logging.getLogger("creative_profile")

ROOT = Path(__file__).resolve().parent.parent
CONCEPTS_PATH = ROOT / "experiments" / "concepts.json"
PROJECTS_DIR = ROOT / "projects"

PACING_CHOICES = goal_mod.PACING_CHOICES
EDITING_CHOICES = goal_mod.EDITING_CHOICES
STYLE_TEXT_LIMIT = 600

# Shot length relative to the length-based default, per pacing. "slow" is
# the long hold an ambient piece wants; "brisk" is an explainer's cadence.
PACING_SCALE = {"slow": 1.6, "moderate": 1.0, "brisk": 0.5}
PACING_SECONDS_BOUNDS = (3.0, 45.0)
# Dissolve length per editing choice. "mixed" leaves the storyboard default.
EDITING_TRANSITION_SECONDS = {"dissolves": 1.5, "cuts": 0.2}

_AMBIENT_TEMPLATES = ("long_slow_motion_ambient", "long_static_ambient", "kids_lullaby_hour")


class ProfileError(Exception):
    """The profile cannot be read or written as asked; the message says why."""


def utc_now():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def project_dir(video_id):
    return PROJECTS_DIR / video_id


def _metadata(video_id):
    path = project_dir(video_id) / "metadata.json"
    if not path.is_file():
        raise ProfileError(f"not a project: {video_id}")
    return json.loads(path.read_text())


def _write_metadata(video_id, metadata):
    path = project_dir(video_id) / "metadata.json"
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(metadata, indent=2) + "\n")
    tmp.replace(path)


def load_concept(concept_id):
    """Derived (per-production) concepts first, then the curated catalogue."""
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


# --------------------------------------------------------------------------
# adoption - a concept for a production that has none
# --------------------------------------------------------------------------

def _project_text(metadata):
    """What the production says about itself, as one sentence-ish string."""
    exp = metadata.get("experiment") or {}
    parts = [exp.get("goal_text"), metadata.get("selected_title"),
             metadata.get("concept"), metadata.get("description"),
             metadata.get("visual_style"), metadata.get("audience"),
             " ".join(metadata.get("tags") or [])]
    return " ".join(" ".join(str(p).split()) for p in parts if p and str(p).strip())


def _has_existing_audio(metadata):
    inputs = (metadata.get("ingestion") or {}).get("inputs") or []
    return any((i.get("kind") or i.get("type")) == "audio" or
               str(i.get("selected_path", "")).lower().endswith((".mp3", ".wav", ".flac", ".m4a", ".ogg"))
               for i in inputs)


def adopt_concept(video_id, niche=None, llm=None):
    """Write and link a concept for a production that has none.

    Built from the production's own words: its title, description, concept
    line, audience and visual style. The niche comes from ``niche`` (the
    creator setting it), else the metadata or research brief, else one model
    call over those words. When none of those can say what the production is
    about this raises - the creator is asked to name the niche rather than
    research being run against a guess nobody made.
    """
    metadata = _metadata(video_id)
    brief = research_mod.load_brief(video_id) or {}
    text = _project_text(metadata)
    niche = (niche or (metadata.get("experiment") or {}).get("niche")
             or brief.get("niche") or "").strip()
    plan = None
    if not niche:
        if len(text) < 8:
            raise ProfileError(
                "this production says nothing about what it is, so there is no "
                "niche to research. Set its Niche in the creative profile.")
        try:
            plan = goal_mod.derive_plan(text, llm=llm)
        except Exception as exc:  # noqa: BLE001 - reported to the creator, never guessed around
            raise ProfileError(
                f"this production has no niche and none could be inferred from "
                f"its title and description ({exc}). Set its Niche in the "
                "creative profile.") from exc
        niche = plan["niche"]
    niche = goal_mod.slugify(niche, "general").replace("-", "_")

    if plan is not None:
        concept = goal_mod.concept_from_plan(plan, video_id, text)
        concept.pop("derived_from_goal", None)
        concept["goal_text"] = None
    else:
        title = metadata.get("selected_title") or video_id
        concept = {
            "id": video_id,
            "niche": niche,
            "kind": "adopted",
            "working_title_pattern": title,
            "tagline": metadata.get("tagline") or "",
            "creative_intent": (brief.get("creative_intent") or metadata.get("hypothesis")
                                or metadata.get("description") or title),
            "target_audience": metadata.get("audience") or "unstated; research should establish it",
            "video_length_minutes": round(float(
                (metadata.get("target") or {}).get("duration_seconds") or 1800) / 60.0, 1),
            "visual_concept": metadata.get("visual_style") or "",
            "audio_concept": "",
            "content_format": metadata.get("concept") or title,
            "narration": "narrated" if (metadata.get("script") or "").strip() else "silent",
            "monetization_hypothesis": "UNVERIFIED - adopted from an existing production.",
            "creative_style": {"tone": "", "pacing": "moderate", "editing": "mixed",
                               "source": "inferred"},
            "assumptions_requiring_research": [
                "That an audience exists for this format at this length."],
            # Fail-closed defaults: nothing here can vouch for abstract plates
            # being the product, or for facts the narration might state.
            "procedural_visuals_acceptable": False,
            "requires_subject_research": False,
        }
    concept["niche"] = niche
    concept["kind"] = "adopted"
    concept["audio_source_requirement"] = (
        "licensed_or_recorded" if _has_existing_audio(metadata)
        else concept.get("audio_source_requirement") or "synthesisable_now")
    concept["derived_from_project"] = True
    concept["derived_utc"] = utc_now()
    goal_mod.save_derived_concept(concept)

    exp = metadata.setdefault("experiment", {})
    exp["concept_id"] = concept["id"]
    exp["niche"] = niche
    exp["adopted_concept"] = True
    _write_metadata(video_id, metadata)
    log.info("Adopted a concept for %s from its own metadata (niche %s)", video_id, niche)
    return concept


def ensure_concept(video_id, niche=None):
    """The production's concept, adopting one first if it has none."""
    metadata = _metadata(video_id)
    concept = load_concept((metadata.get("experiment") or {}).get("concept_id"))
    if concept is not None:
        return concept
    return adopt_concept(video_id, niche=niche)


def own_concept(video_id):
    """The production's concept, forked into its own copy if it is shared.

    Catalogue concepts are curated and shared; editing one production's
    profile must not edit its siblings. The copy keeps every field and
    records where it came from.
    """
    concept = ensure_concept(video_id)
    if concept.get("id") == video_id and (
            concept.get("derived_from_goal") or concept.get("derived_from_project")
            or concept.get("forked_from")):
        return concept
    fork = json.loads(json.dumps(concept))
    fork["forked_from"] = concept.get("id")
    fork["id"] = video_id
    fork["derived_utc"] = utc_now()
    goal_mod.save_derived_concept(fork)
    metadata = _metadata(video_id)
    exp = metadata.setdefault("experiment", {})
    exp["concept_id"] = video_id
    exp["forked_concept_from"] = concept.get("id")
    _write_metadata(video_id, metadata)
    log.info("Gave %s its own copy of concept %s", video_id, concept.get("id"))
    return fork


# --------------------------------------------------------------------------
# read / write
# --------------------------------------------------------------------------

def _structure(concept, spec):
    template = Path(str(concept.get("spec_template") or "")).stem
    return template or ("narrated" if concept.get("narration") == "narrated" else "ambient")


def creative_style(concept):
    """The concept's style, with defaults for concepts written before it existed."""
    style = dict(concept.get("creative_style") or {})
    template = Path(str(concept.get("spec_template") or "")).stem
    ambient = template in _AMBIENT_TEMPLATES
    style.setdefault("tone", "")
    if style.get("pacing") not in PACING_CHOICES:
        style["pacing"] = "slow" if ambient else "moderate"
    if style.get("editing") not in EDITING_CHOICES:
        style["editing"] = "dissolves" if ambient else "mixed"
    style.setdefault("source", "inferred")
    return style


def profile_from_concept(concept, spec=None):
    style = creative_style(concept)
    if concept.get("derived_from_goal"):
        origin = "goal"
    elif concept.get("derived_from_project"):
        origin = "project"
    elif concept.get("forked_from"):
        origin = "catalogue"
    else:
        origin = "catalogue"
    return {
        "niche": concept.get("niche") or "",
        "format": concept.get("content_format") or "",
        "audience": concept.get("target_audience") or "",
        "search": list(concept.get("search_queries") or []),
        # The real-world subject a narrated script may state facts about;
        # only meaningful when the production states facts at all.
        "factual": bool(concept.get("requires_subject_research")),
        "subject": _subject_query(concept),
        "style": {
            "visual": concept.get("visual_concept") or "",
            "audio": concept.get("audio_concept") or "",
            "tone": style.get("tone") or "",
            "pacing": style["pacing"],
            "editing": style["editing"],
        },
        "structure": _structure(concept, spec),
        "narration": concept.get("narration") or (
            "narrated" if concept.get("audio_source_requirement") == "tts_required" else "silent"),
        "origin": origin,
        "edited_fields": list(concept.get("profile_edited_fields") or []),
        "edited_utc": concept.get("profile_edited_utc"),
        "concept_id": concept.get("id"),
        "shared_concept": not (concept.get("derived_from_goal")
                               or concept.get("derived_from_project")
                               or concept.get("forked_from")),
    }


def get_profile(video_id):
    """The production's creative profile. Raises ProfileError when the
    production has no concept and none can be adopted without the creator."""
    metadata = _metadata(video_id)
    concept = load_concept((metadata.get("experiment") or {}).get("concept_id"))
    if concept is None:
        brief = research_mod.load_brief(video_id) or {}
        niche = (metadata.get("experiment") or {}).get("niche") or brief.get("niche")
        if not niche:
            return {
                "niche": "", "format": metadata.get("concept") or "",
                "audience": metadata.get("audience") or "", "search": [],
                "factual": False, "subject": "",
                "style": {"visual": metadata.get("visual_style") or "", "audio": "",
                          "tone": "", "pacing": "moderate", "editing": "mixed"},
                "structure": None, "narration": None, "origin": "none",
                "edited_fields": [], "edited_utc": None, "concept_id": None,
                "shared_concept": False, "pending": metadata.get("profile_pending"),
            }
        concept = adopt_concept(video_id, niche=niche)
    profile = profile_from_concept(concept)
    profile["pending"] = metadata.get("profile_pending")
    return profile


# Which parts of a production each profile field invalidates.
_RESEARCH_FIELDS = {"niche", "format", "search", "subject"}
_CREATIVE_FIELDS = {"niche", "format", "audience", "visual", "audio", "tone", "subject"}
_VISUAL_FIELDS = {"visual", "format", "niche", "subject"}
# Edits after which the scene plan is rebuilt instead of reused.
VISUAL_REPLAN_FIELDS = _VISUAL_FIELDS
_AUDIO_FIELDS = {"audio", "tone", "format", "niche"}


def _subject_query(concept):
    import subject_research
    return subject_research.topic_query(concept) or ""


def _clean(value, limit=STYLE_TEXT_LIMIT):
    return " ".join(str(value or "").split())[:limit]


def set_profile(video_id, changes, editor=None):
    """Apply the creator's edits to niche, format, audience and style.

    ``changes`` may hold ``niche``, ``format``, ``audience``, ``search`` (what
    a viewer would type to find videos like this) and ``style``
    (``visual``, ``audio``, ``tone``, ``pacing``, ``editing``); absent keys
    are left alone. Nothing is regenerated here. What the edit makes stale is
    recorded as ``metadata.profile_pending`` and the next Produce redoes
    exactly that - research for a new niche or format, the creative brief,
    visual direction and sound design for the rest - so the change reaches
    the finished video instead of sitting in a form.
    """
    if not isinstance(changes, dict):
        raise ProfileError("profile changes must be an object")
    style_changes = changes.get("style") or {}
    if not isinstance(style_changes, dict):
        raise ProfileError("style must be an object")
    if "pacing" in style_changes and style_changes["pacing"] not in PACING_CHOICES:
        raise ProfileError(f"pacing must be one of {', '.join(PACING_CHOICES)}")
    if "editing" in style_changes and style_changes["editing"] not in EDITING_CHOICES:
        raise ProfileError(f"editing must be one of {', '.join(EDITING_CHOICES)}")
    if "niche" in changes:
        niche = goal_mod.slugify(_clean(changes["niche"], 60), "").replace("-", "_")
        if not niche:
            raise ProfileError("niche cannot be empty")
        changes = dict(changes, niche=niche)

    metadata = _metadata(video_id)
    has_concept = load_concept((metadata.get("experiment") or {}).get("concept_id")) is not None
    if not has_concept:
        adopt_concept(video_id, niche=changes.get("niche"))
    concept = own_concept(video_id)
    before = profile_from_concept(concept)

    changed = []
    mapping = (("niche", "niche"), ("format", "content_format"),
               ("audience", "target_audience"))
    for key, field in mapping:
        if key in changes:
            value = _clean(changes[key])
            if value != (concept.get(field) or ""):
                concept[field] = value
                changed.append(key)
    if "subject" in changes:
        value = _clean(changes["subject"], 120)
        if value != _subject_query(concept):
            concept["research_subject"] = value
            changed.append("subject")
    if "search" in changes:
        raw = changes["search"]
        items = raw.split(",") if isinstance(raw, str) else list(raw or [])
        queries = [q for q in dict.fromkeys(_clean(i, 80) for i in items) if q][:3]
        if queries != list(concept.get("search_queries") or []):
            concept["search_queries"] = queries
            changed.append("search")
    for key, field in (("visual", "visual_concept"), ("audio", "audio_concept")):
        if key in style_changes:
            value = _clean(style_changes[key])
            if value != (concept.get(field) or ""):
                concept[field] = value
                changed.append(key)
    style = creative_style(concept)
    for key in ("tone", "pacing", "editing"):
        if key in style_changes:
            value = _clean(style_changes[key], 120)
            if value != style.get(key):
                style[key] = value
                changed.append(key)
    if not changed:
        return dict(profile_from_concept(concept), pending=metadata.get("profile_pending"))

    if any(k in changed for k in ("tone", "pacing", "editing")):
        style["source"] = "operator"
    concept["creative_style"] = style
    concept["profile_edited_fields"] = sorted(set(concept.get("profile_edited_fields") or [])
                                              | set(changed))
    concept["profile_edited_utc"] = utc_now()
    goal_mod.save_derived_concept(concept)

    if "niche" in changed:
        brief = research_mod.load_brief(video_id)
        if brief is not None:
            raw = {k: v for k, v in brief.items() if k in research_mod.BRIEF_FIELDS}
            raw["niche"] = concept["niche"]
            research_mod.save_brief(video_id, raw)

    metadata = _metadata(video_id)
    exp = metadata.setdefault("experiment", {})
    if "niche" in changed:
        exp["niche"] = concept["niche"]
    if "format" in changed:
        metadata["concept"] = concept["content_format"]
    if "audience" in changed:
        metadata["audience"] = concept["target_audience"]
    if "visual" in changed:
        metadata["visual_style"] = concept["visual_concept"]
    pending = dict(metadata.get("profile_pending") or {})
    pending["changed"] = sorted(set(pending.get("changed") or []) | set(changed))
    pending["force_research"] = bool(pending.get("force_research")) or bool(
        _RESEARCH_FIELDS & set(changed))
    pending["force_creative"] = bool(pending.get("force_creative")) or bool(
        _CREATIVE_FIELDS & set(changed))
    pending["utc"] = utc_now()
    metadata["profile_pending"] = pending
    if _VISUAL_FIELDS & set(changed):
        visual_plan = metadata.setdefault("visual_plan", {})
        for key in ("direction", "scene_motifs"):
            visual_plan.pop(key, None)
    if _AUDIO_FIELDS & set(changed):
        metadata.setdefault("audio_plan", {}).pop("composition", None)
    metadata.setdefault("history", []).append({
        "utc": utc_now(), "action": "profile", "result": "edited",
        "fields": changed, "by": editor or "unknown",
        "from": {k: before.get(k) for k in ("niche", "format", "audience")},
    })
    _write_metadata(video_id, metadata)
    log.info("Profile of %s edited (%s); the next Produce applies it",
             video_id, ", ".join(changed))
    return dict(profile_from_concept(concept), pending=pending)


def clear_pending(video_id, part):
    """Mark one part of a pending profile change as applied."""
    metadata = _metadata(video_id)
    pending = metadata.get("profile_pending")
    if not pending:
        return
    pending[part] = False
    if not pending.get("force_research") and not pending.get("force_creative"):
        metadata.pop("profile_pending", None)
    _write_metadata(video_id, metadata)


# --------------------------------------------------------------------------
# what the style changes about the build
# --------------------------------------------------------------------------

def style_directives(concept, target_seconds, default_seconds_per_scene):
    """Shot length and dissolve length implied by the style's pacing/editing.

    Returns ``(values, decisions)`` in the same shape research directives
    use, so the storyboard applies them through one path and the dashboard
    shows them beside research's. A style the creator chose is an
    instruction and overrides research; an inferred one is a default that
    sourced research is allowed to override.
    """
    if not concept or not concept.get("creative_style"):
        # A concept written before styles existed keeps the edit it always
        # had; its template-derived style is shown, not applied, until the
        # creator saves one.
        return {}, []
    style = creative_style(concept)
    values, decisions = {}, []
    scale = PACING_SCALE.get(style["pacing"], 1.0)
    if scale != 1.0:
        low, high = PACING_SECONDS_BOUNDS
        seconds = round(max(low, min(high, float(default_seconds_per_scene) * scale)), 1)
        values["seconds_per_scene"] = seconds
        decisions.append({
            "parameter": "seconds_per_scene", "value": seconds,
            "rationale": f"creative style: {style['pacing']} pacing",
            "evidence_finding_ids": [], "source_urls": [],
            "confidence": "OPERATOR" if style.get("source") == "operator" else "INFERRED",
            "origin": "style",
        })
    transition = EDITING_TRANSITION_SECONDS.get(style["editing"])
    if transition is not None:
        values["transition_seconds"] = transition
        decisions.append({
            "parameter": "transition_seconds", "value": transition,
            "rationale": f"creative style: {style['editing']}",
            "evidence_finding_ids": [], "source_urls": [],
            "confidence": "OPERATOR" if style.get("source") == "operator" else "INFERRED",
            "origin": "style",
        })
    return values, decisions


def merge_directives(research_values, concept, target_seconds, default_seconds_per_scene):
    """Research directives and style directives, with the precedence rule
    applied: an operator-chosen style beats research, research beats an
    inferred style."""
    research_values = dict(research_values or {})
    style_values, decisions = style_directives(
        concept, target_seconds, default_seconds_per_scene)
    operator = creative_style(concept or {}).get("source") == "operator"
    merged = dict(research_values)
    for key, value in style_values.items():
        if operator or key not in research_values:
            merged[key] = value
    if "seconds_per_scene" in merged and "scene_count" in research_values and (
            merged["seconds_per_scene"] != research_values.get("seconds_per_scene")):
        merged.pop("scene_count", None)
    applied_from_style = [d for d in decisions
                          if merged.get(d["parameter"]) == d["value"]]
    return merged, applied_from_style


def style_prompt_lines(concept):
    """Format/tone/pacing lines for a creative prompt, or ""."""
    if not concept:
        return ""
    style = creative_style(concept)
    lines = []
    if style.get("tone"):
        lines.append(f"Tone: {style['tone']}")
    lines.append(f"Pacing: {style['pacing']}; editing: {style['editing']}")
    return "\n".join(lines)
