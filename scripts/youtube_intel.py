#!/usr/bin/env python3
"""YouTube intelligence: what the videos competing for this audience do.

Format research (``research.research_project``) asks the web what a niche's
videos are like. This module looks at the videos themselves, through the
YouTube Data API's free quota and the public thumbnail images, and keeps
three kinds of statement strictly apart:

- **measured** - counted or computed from data YouTube reports (views, likes,
  comments, runtime, upload date, subscriber counts) or from the pixels of a
  public thumbnail (brightness, saturation, dominant hue). Nobody's opinion.
- **metadata** - what uploaders wrote about their own videos: titles and
  tags. True as a description of what they wrote, not of what the video is.
- **inferred** - this module's own reading across the above: "top performers
  run longer than the rest", "viewers keep asking for no ads". Always cites
  the measured or metadata pattern it reads.

Audience feedback is read from public top-level comments and kept only as
aggregates - recurring terms, request and complaint phrases, viewing
contexts, counts. No comment text, no commenter, no video frames: the
audiovisual inspection this module does is the thumbnail, which YouTube
serves publicly for exactly this kind of display. Watching a competitor's
video would mean downloading it, which YouTube's terms do not allow.

Quota: a run is three searches (relevance, most viewed, recent) at 100 units
each, one ``videos`` and one ``channels`` call, and a few ``commentThreads``
calls - roughly 310 of the 10,000 free daily units. Every API answer is
cached for a day under ``research/cache`` so a second project in the same
niche, or a re-run, costs nothing.

    python3 scripts/youtube_intel.py analyze <video-id>
    python3 scripts/youtube_intel.py url <video-id> https://www.youtube.com/watch?v=...

Standard library plus ffmpeg (thumbnail measurement only).
"""
import argparse
import colorsys
import hashlib
import json
import logging
import os
import re
import shutil
import statistics
import subprocess
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import research as research_mod  # noqa: E402
import youtube_guard  # noqa: E402

logging.basicConfig(level=logging.INFO, format="[%(levelname)s] %(message)s")
log = logging.getLogger("youtube_intel")

INTEL_DIR = research_mod.RESEARCH_DIR / "intelligence"
API_CACHE_DIR = research_mod.SEARCH_CACHE_DIR / "youtube-api"
INTEL_VERSION = 1
API_CACHE_HOURS = 24

BASES = ("measured", "metadata", "inferred")
SEARCH_RESULTS = 20
RECENT_DAYS = 90
COMMENT_VIDEOS = 4
COMMENTS_PER_VIDEO = 50
THUMBNAIL_MAX_BYTES = 2_000_000
# Below this many usable videos nothing here is a pattern.
MIN_VIDEOS = 5
# A Short and a long-form video do not compete for the same viewing; a
# long-form production is compared with long-form videos only.
SHORT_MAX_SECONDS = 60
LONG_FORM_MIN_TARGET = 180

_STOP = frozenset("""
a an the and or but if then so of to in on at for with from by as is are was
were be been being it its this that these those i me my we our you your he she
they them their his her what which who whom how why when where all any both each
few more most other some such no nor not only own same than too very can will
just should now do does did doing have has had having up down out over under
again further once here there about into through during before after above below
off am im ive dont didnt cant wont isnt youre thats its it's i'm don't can't
also really much many one get got like would could make made video videos
channel watch watching thank thanks please pls love lol yes yeah oh
""".split())

_REQUEST = re.compile(
    r"\b(please|pls|can you|could you|would love|i wish|make (?:a|an|one|more)|"
    r"more of|next video|part 2|do one|need (?:a|more))\b", re.I)
_COMPLAINT = re.compile(
    r"\b(too (?:loud|quiet|short|long|fast|slow|bright|dark|repetitive)|annoying|"
    r"ads?\b|adverts?|mid-?roll|cuts? off|abrupt(?:ly)?|stopped|boring|clickbait|"
    r"misleading|disappointed|ruined|distracting|jarring|volume)", re.I)
_CONTEXT = re.compile(
    r"\b(?:while|when|for|during) (?:i'?m |i am |im )?([a-z]+ing)\b", re.I)
_PRAISE = re.compile(r"\b(thank|love|best|amazing|perfect|beautiful|helped|helps)\b", re.I)

_HUES = ((15, "red"), (45, "orange"), (70, "yellow"), (160, "green"),
         (200, "teal"), (255, "blue"), (290, "purple"), (335, "pink"), (360, "red"))


class IntelError(Exception):
    """Intelligence could not be gathered; the message says why."""


def utc_now():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _parse_utc(value):
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None


# --------------------------------------------------------------------------
# API access, cached
# --------------------------------------------------------------------------

def _cached_get(yt, endpoint, params, force=False):
    """One Data API call, reused for a day across every project."""
    key = hashlib.sha256(json.dumps({"e": endpoint, "p": params}, sort_keys=True)
                         .encode()).hexdigest()[:24]
    path = API_CACHE_DIR / f"{key}.json"
    if not force and path.is_file():
        try:
            cached = json.loads(path.read_text())
            when = _parse_utc(cached.get("cached_utc"))
            if when and datetime.now(timezone.utc) - when < timedelta(hours=API_CACHE_HOURS):
                return cached["payload"]
        except (json.JSONDecodeError, OSError, KeyError):
            pass
    payload = yt._get(endpoint, params)
    API_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"endpoint": endpoint, "params": params,
                                "cached_utc": utc_now(), "payload": payload}) + "\n")
    return payload


def duration_band(target_seconds):
    """YouTube's own videoDuration filter for a production of this length:
    "short" (< 4 min), "medium" (4-20 min), "long" (> 20 min)."""
    if not target_seconds:
        return None
    seconds = float(target_seconds)
    return "long" if seconds > 1200 else "medium" if seconds >= 240 else None


def _search(yt, query, order, force, published_after=None, channel_id=None, band=None):
    params = {"part": "id", "type": "video", "maxResults": SEARCH_RESULTS, "order": order}
    if band:
        params["videoDuration"] = band
    language = os.environ.get("CM_RESEARCH_LANGUAGE", "en").strip()
    if language:
        params["relevanceLanguage"] = language
    if query:
        params["q"] = query
    if published_after:
        params["publishedAfter"] = published_after
    if channel_id:
        params["channelId"] = channel_id
    payload = _cached_get(yt, "search", params, force)
    return [i["id"]["videoId"] for i in payload.get("items") or []
            if (i.get("id") or {}).get("videoId")]


def _videos(yt, ids, force):
    out = []
    for start in range(0, len(ids), 50):
        chunk = ids[start:start + 50]
        payload = _cached_get(yt, "videos", {
            "part": "snippet,contentDetails,statistics", "id": ",".join(chunk),
            "maxResults": 50}, force)
        out.extend(payload.get("items") or [])
    return out


def _channels(yt, ids, force):
    out = {}
    for start in range(0, len(ids), 50):
        chunk = ids[start:start + 50]
        payload = _cached_get(yt, "channels", {
            "part": "snippet,statistics", "id": ",".join(chunk), "maxResults": 50}, force)
        for item in payload.get("items") or []:
            out[item["id"]] = item
    return out


def _comment_texts(yt, video_id, force):
    """Top-level comment text for one video, or None when comments are off.
    Used for counting only and never stored."""
    try:
        payload = _cached_get(yt, "commentThreads", {
            "part": "snippet", "videoId": video_id, "maxResults": COMMENTS_PER_VIDEO,
            "order": "relevance", "textFormat": "plainText"}, force)
    except research_mod.ResearchError as e:
        log.info("comments unavailable for %s: %s", video_id, e)
        return None
    texts = []
    for item in payload.get("items") or []:
        snippet = (((item.get("snippet") or {}).get("topLevelComment") or {})
                   .get("snippet") or {})
        text = snippet.get("textDisplay") or snippet.get("textOriginal") or ""
        if text.strip():
            texts.append(text)
    return texts


# --------------------------------------------------------------------------
# thumbnails - measured from pixels, never stored
# --------------------------------------------------------------------------

def _fetch(url, limit=THUMBNAIL_MAX_BYTES, timeout=10):
    youtube_guard.refuse(IntelError)
    import urllib.request
    request = urllib.request.Request(url, headers={"User-Agent": "content-machine/1.0"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read(limit + 1)[:limit]


def _hue_name(degrees):
    for bound, name in _HUES:
        if degrees < bound:
            return name
    return "red"


def measure_image_bytes(data):
    """Brightness, contrast, saturation and dominant hue of an image.

    Decoded by ffmpeg to a 32x18 RGB grid; everything else is arithmetic on
    those 576 pixels. Returns None when ffmpeg is missing or cannot decode.
    """
    if not data or not shutil.which("ffmpeg"):
        return None
    try:
        proc = subprocess.run(
            ["ffmpeg", "-v", "error", "-i", "pipe:0", "-vf", "scale=32:18",
             "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"],
            input=data, capture_output=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return None
    raw = proc.stdout
    if proc.returncode != 0 or len(raw) < 32 * 18 * 3:
        return None
    pixels = [tuple(raw[i:i + 3]) for i in range(0, 32 * 18 * 3, 3)]
    lumas, sats, hues = [], [], Counter()
    centre = []
    for index, (r, g, b) in enumerate(pixels):
        luma = (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255.0
        h, s, v = colorsys.rgb_to_hsv(r / 255.0, g / 255.0, b / 255.0)
        lumas.append(luma)
        sats.append(s)
        if s > 0.25 and v > 0.2:
            hues[_hue_name(h * 360.0)] += 1
        x, y = index % 32, index // 32
        if 8 <= x < 24 and 4 <= y < 14:
            centre.append(luma)
    mean = statistics.fmean(lumas)
    avg = [round(statistics.fmean(p[c] for p in pixels)) for c in range(3)]
    warm = sum(hues[n] for n in ("red", "orange", "yellow", "pink"))
    cool = sum(hues[n] for n in ("green", "teal", "blue", "purple"))
    return {
        "brightness": round(mean, 3),
        "contrast": round(statistics.pstdev(lumas), 3),
        "saturation": round(statistics.fmean(sats), 3),
        "centre_emphasis": round(statistics.fmean(centre) - mean, 3) if centre else 0.0,
        "dominant_hues": [name for name, _ in hues.most_common(2)],
        "temperature": ("warm" if warm > cool * 1.3 else "cool" if cool > warm * 1.3
                        else "neutral"),
        "average_colour": "#%02x%02x%02x" % tuple(avg),
    }


def measure_thumbnail(url):
    try:
        return measure_image_bytes(_fetch(url))
    except Exception as e:  # noqa: BLE001 - one unreadable thumbnail is not a failed run
        log.info("thumbnail %s not measured: %s", url, e)
        return None


def measure_image_file(path):
    try:
        return measure_image_bytes(Path(path).read_bytes()[:THUMBNAIL_MAX_BYTES * 4])
    except OSError:
        return None


# --------------------------------------------------------------------------
# the sample
# --------------------------------------------------------------------------

def _video_record(item, channels, found_by, now):
    snippet = item.get("snippet") or {}
    stats = item.get("statistics") or {}
    seconds = research_mod._iso8601_seconds((item.get("contentDetails") or {}).get("duration"))
    published = _parse_utc(snippet.get("publishedAt"))
    age_days = max((now - published).total_seconds() / 86400.0, 1.0) if published else None

    def num(key, source=stats):
        try:
            return int(source.get(key))
        except (TypeError, ValueError):
            return None

    views, likes, comments = num("viewCount"), num("likeCount"), num("commentCount")
    channel = channels.get(snippet.get("channelId")) or {}
    cstats = channel.get("statistics") or {}
    subs = None if cstats.get("hiddenSubscriberCount") else num("subscriberCount", cstats)
    thumbs = snippet.get("thumbnails") or {}
    thumb = (thumbs.get("medium") or thumbs.get("high") or thumbs.get("default") or {}).get("url")
    return {
        "video_id": item.get("id"),
        "url": f"https://www.youtube.com/watch?v={item.get('id')}",
        "title": snippet.get("title") or "",
        "channel_title": snippet.get("channelTitle") or "",
        "channel_id": snippet.get("channelId"),
        "published_utc": snippet.get("publishedAt"),
        "age_days": round(age_days, 1) if age_days else None,
        "duration_seconds": seconds,
        "views": views,
        "likes": likes,
        "comments": comments,
        "views_per_day": round(views / age_days, 1) if views is not None and age_days else None,
        "engagement_rate": (round(((likes or 0) + (comments or 0)) / views, 4)
                            if views else None),
        "channel_subscribers": subs,
        "outlier_ratio": round(views / subs, 2) if views is not None and subs else None,
        "tags": [t.strip().lower() for t in snippet.get("tags") or []
                 if isinstance(t, str) and t.strip()][:20],
        "thumbnail_url": thumb,
        "thumbnail": None,
        "found_by": sorted(found_by),
        "live": snippet.get("liveBroadcastContent") not in (None, "none"),
    }


def search_terms(brief, concept=None):
    """``(broad, specific)`` queries for the competitor search.

    The concept's ``search_queries`` - what a viewer would type, inferred
    from the goal and editable in the creative profile - come first. Without
    them, the niche sharpened by a couple of words from the format.
    """
    queries = [q.strip() for q in (concept or {}).get("search_queries") or [] if q.strip()]
    if queries:
        return queries[0], (queries[1] if len(queries) > 1 else queries[0])
    niche = (brief.get("niche") or (concept or {}).get("niche") or "").replace("_", " ").strip()
    if not niche:
        raise IntelError("no niche to search for")
    fmt = " ".join(((concept or {}).get("content_format") or "").split()[:6])
    words = [w for w in re.findall(r"[a-z0-9']+", fmt.lower())
             if w not in _STOP and w not in niche.split() and len(w) > 2][:2]
    return niche, (f"{niche} {' '.join(words)}".strip() if words else niche)


def gather(yt, niche_query, format_query, force=False, extra_ids=(), band=None):
    """Video and channel records for a niche: relevant, most viewed, recent.
    ``band`` restricts every search to videos of a comparable length."""
    now = datetime.now(timezone.utc)
    after = (now - timedelta(days=RECENT_DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ")
    found = {}
    for label, query, order, published_after in (
            ("relevant", format_query, "relevance", None),
            ("most_viewed", niche_query, "viewCount", None),
            ("recent", niche_query, "viewCount", after)):
        for vid in _search(yt, query, order, force, published_after=published_after,
                           band=band):
            found.setdefault(vid, set()).add(label)
    for vid in extra_ids:
        found.setdefault(vid, set()).add("reference")
    if not found:
        raise IntelError(f"youtube returned no videos for {niche_query!r}")
    items = _videos(yt, list(found), force)
    channel_ids = sorted({(i.get("snippet") or {}).get("channelId") for i in items} - {None})
    channels = _channels(yt, channel_ids, force)
    records = [_video_record(i, channels, found.get(i.get("id"), set()), now) for i in items]
    records = [r for r in records if r["duration_seconds"] and not r["live"]
               and r["views"] is not None]
    channel_records = []
    for cid, item in channels.items():
        cstats = item.get("statistics") or {}
        sampled = [r for r in records if r["channel_id"] == cid]
        channel_records.append({
            "channel_id": cid,
            "title": (item.get("snippet") or {}).get("title") or "",
            "url": f"https://www.youtube.com/channel/{cid}",
            "subscribers": None if cstats.get("hiddenSubscriberCount")
            else int(cstats.get("subscriberCount") or 0),
            "video_count": int(cstats.get("videoCount") or 0),
            "videos_in_sample": len(sampled),
            "median_views_in_sample": (int(statistics.median(r["views"] for r in sampled))
                                       if sampled else None),
        })
    channel_records.sort(key=lambda c: -(c["median_views_in_sample"] or 0))
    return records, channel_records


# --------------------------------------------------------------------------
# analysis
# --------------------------------------------------------------------------

def _pattern(topic, basis, statement, evidence, value=None):
    assert basis in BASES
    return {"topic": topic, "basis": basis, "statement": statement,
            "evidence_urls": list(dict.fromkeys(evidence))[:8], "value": value}


def _top_quartile(records):
    ranked = sorted(records, key=lambda r: -(r["views_per_day"] or 0))
    return ranked[:max(len(ranked) // 4, 3)], ranked[max(len(ranked) // 4, 3):]


def _fmt_minutes(seconds):
    minutes = seconds / 60.0
    if minutes >= 90:
        return f"{minutes / 60:.1f} h"
    return f"{minutes:.0f} min" if minutes >= 2 else f"{seconds:.0f} s"


def _fmt_count(value):
    if value is None:
        return "?"
    for size, suffix in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if value >= size:
            return f"{value / size:.1f}{suffix}"
    return str(int(value))


def _words(text):
    return [w for w in re.findall(r"[a-z][a-z0-9']{2,}", text.lower())
            if w not in _STOP]


def title_structure(titles):
    n = len(titles)
    if not n:
        return {}
    share = lambda pred: round(sum(1 for t in titles if pred(t)) / n, 2)  # noqa: E731
    words = Counter(w for t in titles for w in set(_words(t)))
    return {
        "median_length": int(statistics.median(len(t) for t in titles)),
        "separator_share": share(lambda t: bool(re.search(r"\s[|•–—-]\s", t))),
        "number_share": share(lambda t: bool(re.search(r"\d", t))),
        "states_length_share": share(lambda t: bool(re.search(
            r"\d+\s*(?:hours?|hrs?|h\b|minutes?|mins?)", t, re.I))),
        "caps_word_share": share(lambda t: bool(re.search(r"\b[A-Z]{3,}\b", t))),
        "emoji_share": share(lambda t: bool(re.search(r"[\U0001F300-\U0001FAFF☀-➿]", t))),
        "bracket_share": share(lambda t: bool(re.search(r"[\[\(]", t))),
        "question_share": share(lambda t: "?" in t),
        "recurring_words": [w for w, c in words.most_common(10) if c >= max(3, n // 6)],
    }


def audience_signals(texts):
    """Aggregates over comment text. Nothing verbatim leaves this function."""
    terms, pairs, requests, complaints, contexts = Counter(), Counter(), Counter(), Counter(), Counter()
    praise = 0
    for text in texts:
        words = _words(text)
        terms.update(set(words))
        pairs.update(set(zip(words, words[1:])))
        if _REQUEST.search(text):
            requests.update(set(words))
        for match in _COMPLAINT.findall(text):
            complaints[match.lower()] += 1
        for match in _CONTEXT.findall(text):
            word = match.lower()
            if word not in ("nothing", "something", "everything", "thing", "morning", "evening"):
                contexts[word] += 1
        if _PRAISE.search(text):
            praise += 1
    floor = max(2, len(texts) // 25)
    return {
        "comments_read": len(texts),
        "praise_share": round(praise / len(texts), 2) if texts else None,
        "recurring_terms": [w for w, c in terms.most_common(12) if c >= floor],
        "recurring_phrases": [" ".join(p) for p, c in pairs.most_common(8) if c >= floor],
        "request_terms": [w for w, c in requests.most_common(8) if c >= floor],
        "requests": sum(1 for t in texts if _REQUEST.search(t)),
        "complaints": dict((k, c) for k, c in complaints.most_common(8) if c >= floor),
        "viewing_contexts": dict((w, c) for w, c in contexts.most_common(6) if c >= floor),
    }


def _mean(values):
    values = [v for v in values if v is not None]
    return statistics.fmean(values) if values else None


def analyze_sample(records, channels, audience=None, target_seconds=None):
    """Patterns and opportunities from a sample. Pure: no network."""
    patterns, opportunities = [], []
    if len(records) < MIN_VIDEOS:
        raise IntelError(f"only {len(records)} usable video(s) in the sample "
                         f"(need >= {MIN_VIDEOS}); nothing here is a pattern")
    top, rest = _top_quartile(records)
    urls = lambda rs: [r["url"] for r in rs]  # noqa: E731

    durations = [r["duration_seconds"] for r in records]
    top_durations = [r["duration_seconds"] for r in top]
    median_all = statistics.median(durations)
    median_top = statistics.median(top_durations)
    patterns.append(_pattern(
        "duration", "measured",
        f"Across {len(records)} competing videos the median runtime is "
        f"{_fmt_minutes(median_all)} (range {_fmt_minutes(min(durations))}-"
        f"{_fmt_minutes(max(durations))}); the {len(top)} gaining views fastest run "
        f"a median {_fmt_minutes(median_top)}.",
        urls(top), {"median_seconds": median_all, "top_median_seconds": median_top}))

    vpd = [r["views_per_day"] for r in records if r["views_per_day"] is not None]
    eng = [r["engagement_rate"] for r in records if r["engagement_rate"] is not None]
    patterns.append(_pattern(
        "business", "measured",
        f"Median {_fmt_count(statistics.median(vpd))} views/day per video; top performers "
        f"{_fmt_count(statistics.median(r['views_per_day'] for r in top))}/day. Median "
        f"engagement (likes+comments per view) {statistics.median(eng) * 100:.1f}%."
        if eng else
        f"Median {_fmt_count(statistics.median(vpd))} views/day per video.",
        urls(top), {"median_views_per_day": statistics.median(vpd)}))

    breakouts = [r for r in records if (r["outlier_ratio"] or 0) >= 3
                 and (r["channel_subscribers"] or 0) < 100_000]
    if breakouts:
        best = max(breakouts, key=lambda r: r["outlier_ratio"])
        patterns.append(_pattern(
            "concept", "measured",
            f"{len(breakouts)} video(s) from channels under 100K subscribers drew 3x or more "
            f"their subscriber count in views (best: {best['outlier_ratio']:.0f}x, "
            f"{_fmt_count(best['views'])} views on {_fmt_count(best['channel_subscribers'])} "
            f"subscribers).", urls(breakouts), {"breakouts": len(breakouts)}))
        opportunities.append(_pattern(
            "concept", "inferred",
            "Small channels break out in this niche, so a new channel can compete on "
            "the video itself rather than on an existing audience.",
            urls(breakouts)))
    channel_ids = Counter(r["channel_id"] for r in records)
    lead_share = channel_ids.most_common(1)[0][1] / len(records)
    if lead_share >= 0.3:
        lead = next(c for c in channels if c["channel_id"] == channel_ids.most_common(1)[0][0])
        patterns.append(_pattern(
            "concept", "measured",
            f"One channel ({lead['title']}) holds {lead_share * 100:.0f}% of the sample.",
            [lead["url"]], {"lead_share": round(lead_share, 2)}))
        opportunities.append(_pattern(
            "concept", "inferred",
            "Results are concentrated in one channel; a distinct look or angle matters "
            "more than matching the leader.", [lead["url"]]))

    recent = [r for r in records if "recent" in r["found_by"]]
    if len(recent) >= 3:
        recent_vpd = statistics.median(r["views_per_day"] or 0 for r in recent)
        patterns.append(_pattern(
            "audience", "measured",
            f"{len(recent)} video(s) uploaded in the last {RECENT_DAYS} days are drawing a "
            f"median {_fmt_count(recent_vpd)} views/day (whole sample "
            f"{_fmt_count(statistics.median(vpd))}).", urls(recent),
            {"recent_videos": len(recent), "recent_median_views_per_day": recent_vpd}))
        if recent_vpd >= statistics.median(vpd):
            opportunities.append(_pattern(
                "audience", "inferred",
                "Recent uploads are pulling at least the sample's typical daily views: "
                "demand is current, not only in an old back catalogue.", urls(recent)))

    titles = title_structure([r["title"] for r in records])
    top_titles = title_structure([r["title"] for r in top])
    if titles:
        bits = [f"median {titles['median_length']} characters"]
        for key, label in (("separator_share", "use a separator ( | or - )"),
                           ("states_length_share", "state the runtime"),
                           ("number_share", "contain a number"),
                           ("caps_word_share", "use an ALL-CAPS word"),
                           ("emoji_share", "use emoji"),
                           ("question_share", "ask a question")):
            if titles[key] >= 0.25:
                bits.append(f"{titles[key] * 100:.0f}% {label}")
        if titles["recurring_words"]:
            bits.append("recurring words: " + ", ".join(titles["recurring_words"][:8]))
        patterns.append(_pattern("titles", "metadata",
                                 "Competitor titles: " + "; ".join(bits) + ".",
                                 urls(top), {"all": titles, "top": top_titles}))
        conventions = [label for key, label in (
            ("states_length_share", "state the runtime"),
            ("separator_share", "split subject and qualifier with a separator"),
            ("number_share", "contain a number")) if top_titles.get(key, 0) >= 0.5]
        if conventions:
            opportunities.append(_pattern(
                "titles", "inferred",
                "Most top-performing titles " + " and ".join(conventions)
                + f"; about {top_titles['median_length']} characters.", urls(top)))

    tags = Counter(t for r in records for t in set(r["tags"]))
    recurring_tags = [t for t, c in tags.most_common(10) if c >= 3]
    if recurring_tags:
        patterns.append(_pattern("titles", "metadata",
                                 "Tags uploaders reuse: " + ", ".join(recurring_tags) + ".",
                                 urls(records), {"tags": recurring_tags}))

    measured_top = [r["thumbnail"] for r in top if r["thumbnail"]]
    measured_rest = [r["thumbnail"] for r in rest if r["thumbnail"]]
    if len(measured_top) >= 3:
        hues = Counter(h for t in measured_top for h in t["dominant_hues"])
        temp = Counter(t["temperature"] for t in measured_top).most_common(1)[0][0]
        top_b, top_s = _mean(t["brightness"] for t in measured_top), _mean(
            t["saturation"] for t in measured_top)
        statement = (f"Top-performer thumbnails (pixels of {len(measured_top)}): brightness "
                     f"{top_b:.2f}, saturation {top_s:.2f}, mostly {temp}"
                     + (f", dominant hues {', '.join(h for h, _ in hues.most_common(3))}"
                        if hues else ""))
        value = {"top_brightness": round(top_b, 3), "top_saturation": round(top_s, 3),
                 "top_temperature": temp, "top_hues": [h for h, _ in hues.most_common(3)],
                 "top_centre_emphasis": round(_mean(t["centre_emphasis"] for t in measured_top), 3)}
        if len(measured_rest) >= 3:
            rest_b = _mean(t["brightness"] for t in measured_rest)
            rest_s = _mean(t["saturation"] for t in measured_rest)
            statement += f" (the rest: brightness {rest_b:.2f}, saturation {rest_s:.2f})"
            value.update(rest_brightness=round(rest_b, 3), rest_saturation=round(rest_s, 3))
            diffs = []
            if abs(top_b - rest_b) >= 0.06:
                diffs.append("brighter" if top_b > rest_b else "darker")
            if abs(top_s - rest_s) >= 0.06:
                diffs.append("more saturated" if top_s > rest_s else "more muted")
            if diffs:
                opportunities.append(_pattern(
                    "thumbnails", "inferred",
                    f"Thumbnails of the fastest-growing videos are {' and '.join(diffs)} than "
                    f"the rest, leaning {temp}"
                    + (f" with {hues.most_common(1)[0][0]}" if hues else "") + ".",
                    urls(top)))
        if value["top_centre_emphasis"] >= 0.05:
            opportunities.append(_pattern(
                "thumbnails", "inferred",
                "Top thumbnails put their brightest area in the centre: one lit focal "
                "subject against a darker surround.", urls(top)))
        patterns.append(_pattern("thumbnails", "measured", statement + ".",
                                 urls(top), value))

    if audience and audience.get("comments_read"):
        a = audience
        bits = [f"{a['comments_read']} top comments read on {a.get('videos', '?')} video(s)"]
        if a.get("praise_share") is not None:
            bits.append(f"{a['praise_share'] * 100:.0f}% express thanks or praise")
        if a.get("recurring_terms"):
            bits.append("recurring terms: " + ", ".join(a["recurring_terms"][:8]))
        patterns.append(_pattern("audience", "measured", "; ".join(bits) + ".",
                                 a.get("evidence_urls") or [], {"praise_share": a.get("praise_share")}))
        if a.get("viewing_contexts"):
            ctx = ", ".join(f"{w} ({c})" for w, c in a["viewing_contexts"].items())
            patterns.append(_pattern("audience", "measured",
                                     f"Viewers say they watch while: {ctx}.",
                                     a.get("evidence_urls") or [], a["viewing_contexts"]))
            opportunities.append(_pattern(
                "audience", "inferred",
                f"Design for how it is used - viewers mention {ctx.split(' (')[0]} most; "
                "say so in the title or description and keep the video compatible with it.",
                a.get("evidence_urls") or []))
        if a.get("requests") and a.get("request_terms"):
            patterns.append(_pattern(
                "audience", "measured",
                f"{a['requests']} comment(s) ask for something; their recurring words: "
                f"{', '.join(a['request_terms'][:6])}.",
                a.get("evidence_urls") or [], {"requests": a["requests"]}))
            opportunities.append(_pattern(
                "audience", "inferred",
                "Viewers are asking for more around: " + ", ".join(a["request_terms"][:5])
                + " - an unmet request is a ready angle.", a.get("evidence_urls") or []))
        if a.get("complaints"):
            listed = ", ".join(f"{k} ({v})" for k, v in a["complaints"].items())
            patterns.append(_pattern("audience", "measured",
                                     f"Complaint phrases in comments: {listed}.",
                                     a.get("evidence_urls") or [], a["complaints"]))
            opportunities.append(_pattern(
                "audience", "inferred",
                "Avoid what viewers complain about here: "
                + ", ".join(list(a["complaints"])[:4]) + ".", a.get("evidence_urls") or []))

    if target_seconds and median_top:
        ratio = float(target_seconds) / median_top
        if ratio < 0.5 or ratio > 2.0:
            opportunities.append(_pattern(
                "duration", "inferred",
                f"The planned length ({_fmt_minutes(float(target_seconds))}) is far from what "
                f"top performers run ({_fmt_minutes(median_top)}); either match it or make "
                "the difference the point.", urls(top)))
    return patterns, opportunities


# --------------------------------------------------------------------------
# entry points
# --------------------------------------------------------------------------

def intel_path(video_id):
    return INTEL_DIR / f"{video_id}.json"


def load_intel(video_id):
    path = intel_path(video_id)
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text())
    except (json.JSONDecodeError, OSError):
        return None


def _save(video_id, artifact):
    INTEL_DIR.mkdir(parents=True, exist_ok=True)
    intel_path(video_id).write_text(json.dumps(artifact, indent=2) + "\n")
    return artifact


def _read_audience(yt, records, force):
    """Comments from the fastest-growing videos with comments enabled."""
    texts, read_from = [], []
    for record in sorted(records, key=lambda r: -(r["views_per_day"] or 0)):
        if len(read_from) >= COMMENT_VIDEOS:
            break
        if not record["comments"]:
            continue
        got = _comment_texts(yt, record["video_id"], force)
        if got:
            texts.extend(got)
            read_from.append(record["url"])
    if not texts:
        return None
    signals = audience_signals(texts)
    signals["videos"] = len(read_from)
    signals["evidence_urls"] = read_from
    return signals


def analyze(video_id, brief, concept=None, yt=None, force=False, target_seconds=None,
            measure_thumbnails=True):
    """Competitor intelligence for one production, cached once per project.

    Raises IntelError when YouTube is not configured or the sample is too
    small to say anything; the caller records that visibly.
    """
    if yt is None:
        youtube_guard.refuse(IntelError)
    if not force:
        cached = load_intel(video_id)
        if (cached is not None and cached.get("niche") == (brief or {}).get("niche")
                and cached.get("videos")
                and (cached.get("queries") or {}).get("relevant") == search_terms(
                    brief or {}, concept)[1]):
            return cached
    yt = yt if yt is not None else research_mod.YouTubeProvider()
    if not yt.configured():
        raise IntelError("YOUTUBE_API_KEY is not set; competitor intelligence needs the "
                         "free YouTube Data API key")
    niche_query, format_query = search_terms(brief or {}, concept)
    try:
        records, channels = gather(yt, niche_query, format_query, force=force,
                                   band=duration_band(target_seconds))
    except research_mod.ResearchError as e:
        raise IntelError(str(e)) from e
    shorts = [r for r in records if is_short(r)]
    long_form = not target_seconds or float(target_seconds) >= LONG_FORM_MIN_TARGET
    if long_form and len(records) - len(shorts) >= MIN_VIDEOS:
        records = [r for r in records if not is_short(r)]
        compared = "long-form"
    elif not long_form and len(shorts) >= MIN_VIDEOS:
        records = shorts
        compared = "shorts"
    else:
        compared = "all"
    if measure_thumbnails:
        for record in sorted(records, key=lambda r: -(r["views_per_day"] or 0))[:24]:
            if record["thumbnail_url"]:
                record["thumbnail"] = measure_thumbnail(record["thumbnail_url"])
    audience = _read_audience(yt, records, force)
    patterns, opportunities = analyze_sample(records, channels, audience, target_seconds)
    records.sort(key=lambda r: -(r["views_per_day"] or 0))
    artifact = {
        "intel_version": INTEL_VERSION,
        "video_id": video_id,
        "niche": (brief or {}).get("niche"),
        "queries": {"relevant": format_query, "most_viewed": niche_query,
                    "recent": f"{niche_query} (last {RECENT_DAYS} days)"},
        "duration_band": duration_band(target_seconds),
        "target_seconds": target_seconds,
        "analyzed_utc": utc_now(),
        "provider": "youtube-data-api",
        "videos": records,
        "channels": channels,
        "audience": audience,
        "patterns": patterns,
        "opportunities": opportunities,
        "references": (load_intel(video_id) or {}).get("references", []),
        "thumbnails_measured": sum(1 for r in records if r["thumbnail"]),
        "compared": compared,
        "shorts_in_results": len(shorts),
    }
    if shorts and compared == "long-form":
        artifact["patterns"].append(_pattern(
            "concept", "measured",
            f"{len(shorts)} of the search results were Shorts (60 s or less); they are "
            "left out of this comparison because a long-form video does not compete "
            "with them for the same viewing.", [r["url"] for r in shorts]))
    return _save(video_id, artifact)


def is_short(record):
    return (record["duration_seconds"] or 0) <= SHORT_MAX_SECONDS or "#short" in (
        record["title"] or "").lower()


def analyze_reference(video_id, url, yt=None, force=False):
    """Study one YouTube video or channel the creator pasted.

    A video is measured with its thumbnail and comments; a channel by its
    most viewed uploads. Added to the production's intelligence under
    ``references`` and returned on its own.
    """
    if yt is None:
        youtube_guard.refuse(IntelError)
    yt = yt if yt is not None else research_mod.YouTubeProvider()
    if not yt.configured():
        raise IntelError("YOUTUBE_API_KEY is not set; a YouTube link cannot be studied")
    now = datetime.now(timezone.utc)
    vid = research_mod._youtube_video_id(url)
    try:
        if vid and ("watch" in url or "youtu.be" in url or "shorts/" in url
                    or re.fullmatch(r"[A-Za-z0-9_-]{11}", url.strip())):
            items = _videos(yt, [vid], force)
            kind = "video"
        else:
            channel_id = yt._resolve_channel(url)
            items = _videos(yt, _search(yt, None, "viewCount", force,
                                        channel_id=channel_id), force)
            kind = "channel"
        channel_ids = sorted({(i.get("snippet") or {}).get("channelId") for i in items} - {None})
        channels = _channels(yt, channel_ids, force)
    except research_mod.ResearchError as e:
        raise IntelError(str(e)) from e
    records = [_video_record(i, channels, {"reference"}, now) for i in items]
    records = [r for r in records if r["duration_seconds"] and r["views"] is not None]
    if not records:
        raise IntelError(f"youtube returned nothing usable for {url!r}")
    for record in records[:12]:
        if record["thumbnail_url"]:
            record["thumbnail"] = measure_thumbnail(record["thumbnail_url"])
    audience = _read_audience(yt, records[:3], force) if kind == "video" or records else None
    lead = records[0]
    statements = []
    if kind == "video":
        statements.append(_pattern(
            "concept", "measured",
            f"{lead['title']!s} ({lead['channel_title']}): {_fmt_count(lead['views'])} views, "
            f"{_fmt_count(lead['views_per_day'])}/day over {lead['age_days']:.0f} days, runtime "
            f"{_fmt_minutes(lead['duration_seconds'])}, engagement "
            f"{(lead['engagement_rate'] or 0) * 100:.1f}%"
            + (f", {lead['outlier_ratio']:.1f}x its channel's subscribers"
               if lead["outlier_ratio"] else "") + ".", [lead["url"]]))
    else:
        durations = [r["duration_seconds"] for r in records]
        statements.append(_pattern(
            "concept", "measured",
            f"Channel {lead['channel_title']}: its {len(records)} most viewed uploads run a "
            f"median {_fmt_minutes(statistics.median(durations))} and draw a median "
            f"{_fmt_count(statistics.median(r['views'] for r in records))} views.",
            [r["url"] for r in records[:5]]))
        titles = title_structure([r["title"] for r in records])
        if titles.get("recurring_words"):
            statements.append(_pattern(
                "titles", "metadata",
                f"Channel {lead['channel_title']} titles reuse: "
                + ", ".join(titles["recurring_words"][:8]) + ".",
                [r["url"] for r in records[:5]]))
    thumbs = [r["thumbnail"] for r in records if r["thumbnail"]]
    if thumbs:
        statements.append(_pattern(
            "thumbnails", "measured",
            f"Thumbnail pixels: brightness {_mean(t['brightness'] for t in thumbs):.2f}, "
            f"saturation {_mean(t['saturation'] for t in thumbs):.2f}, "
            f"mostly {Counter(t['temperature'] for t in thumbs).most_common(1)[0][0]}.",
            [r["url"] for r in records if r["thumbnail"]][:5]))
    if audience:
        bits = [f"{audience['comments_read']} comments read"]
        if audience.get("recurring_terms"):
            bits.append("recurring terms: " + ", ".join(audience["recurring_terms"][:6]))
        if audience.get("complaints"):
            bits.append("complaints: " + ", ".join(audience["complaints"]))
        statements.append(_pattern("audience", "measured", "; ".join(bits) + ".",
                                   audience["evidence_urls"]))
    reference = {"url": url, "kind": kind, "analyzed_utc": utc_now(),
                 "videos": records[:12], "audience": audience, "patterns": statements}
    artifact = load_intel(video_id) or {"intel_version": INTEL_VERSION, "video_id": video_id,
                                        "videos": [], "channels": [], "patterns": [],
                                        "opportunities": [], "references": []}
    artifact["references"] = [r for r in artifact.get("references") or []
                              if r.get("url") != url] + [reference]
    _save(video_id, artifact)
    return reference


def enabled():
    """Whether a pipeline run should gather intelligence on this host."""
    return unavailable_reason() is None


def unavailable_reason():
    if os.environ.get("TEST_MODE") == "1":
        return "TEST_MODE: no live YouTube calls"
    if youtube_guard.disabled_reason():
        return youtube_guard.disabled_reason()
    if not research_mod.YouTubeProvider().configured():
        return "YOUTUBE_API_KEY is not set; add the free YouTube Data API key"
    return None


def is_youtube_url(text):
    return bool(re.match(r"\s*(https?://)?(www\.|m\.)?(youtube\.com|youtu\.be)/", text or "", re.I))


# --------------------------------------------------------------------------
# into the findings and the prompt
# --------------------------------------------------------------------------

_BASIS_CONFIDENCE = {"measured": "VERIFIED", "metadata": "VERIFIED", "inferred": "INFERRED"}


def findings_from(video_id, intel_or_patterns, question=None):
    """Findings, in research's own shape, for patterns and opportunities.

    Measured and metadata patterns become observations (cited by the videos
    they were computed from); inferred ones become interpretations. Each
    keeps its ``basis`` so nothing downstream mistakes one for another.
    """
    if isinstance(intel_or_patterns, dict):
        items = (intel_or_patterns.get("patterns") or []) + (
            intel_or_patterns.get("opportunities") or [])
    else:
        items = intel_or_patterns
    out = []
    for item in items:
        kind = "interpretation" if item["basis"] == "inferred" else "observation"
        evidence = item.get("evidence_urls") or []
        finding = research_mod._make_finding(
            video_id, kind, item["topic"], item["statement"],
            source_url=evidence[0] if evidence else None,
            source_title="YouTube Data API" + (
                f" ({len(evidence)} videos)" if len(evidence) > 1 else ""),
            confidence=_BASIS_CONFIDENCE[item["basis"]])
        finding["basis"] = item["basis"]
        finding["provider"] = "youtube-intelligence"
        finding["evidence_urls"] = evidence
        if question:
            finding["question"] = question
        out.append(finding)
    return out


def prompt_block(intel, limit=6):
    """What competitor intelligence asks of the creative brief, compactly.

    Opportunities first (they are the actionable reading), then the measured
    patterns they rest on. Titles and channel names never appear.
    """
    if not intel:
        return ""
    lines = []
    for item in (intel.get("opportunities") or [])[:limit]:
        lines.append(f"- [inferred/{item['topic']}] {item['statement']}")
    for item in intel.get("patterns") or []:
        if "tags" in (item.get("value") or {}):
            continue   # uploaders' tags name creators; not something to echo
        if item["topic"] in ("duration", "thumbnails", "titles", "audience") and len(lines) < limit * 2:
            lines.append(f"- [{item['basis']}/{item['topic']}] {item['statement']}")
    if not lines:
        return ""
    return ("\nCompetitor intelligence from the YouTube videos this one will compete with "
            "(measured = counted from YouTube's own data or thumbnail pixels; metadata = "
            "what uploaders wrote; inferred = this studio's reading of those). Let it shape "
            "the title, description and imagery; do not copy any competitor:\n"
            + "\n".join(lines) + "\n")


def thumbnail_target(intel):
    """The measured look of top-performer thumbnails, or None."""
    for item in (intel or {}).get("patterns") or []:
        if item["topic"] == "thumbnails" and item["basis"] == "measured" and item.get("value"):
            value = item["value"]
            if "top_brightness" in value:
                return value
    return None


def rank_thumbnail_candidates(paths, intel):
    """Order candidate thumbnails by closeness to the top performers' look.

    A suggestion for the person choosing, never a choice: every candidate is
    returned with its measurement and distance.
    """
    target = thumbnail_target(intel)
    if not target:
        return None
    ranked = []
    for path in paths:
        measured = measure_image_file(path)
        if not measured:
            continue
        distance = (abs(measured["brightness"] - target["top_brightness"])
                    + abs(measured["saturation"] - target["top_saturation"])
                    + (0 if measured["temperature"] == target["top_temperature"] else 0.15))
        ranked.append({"path": str(path), "distance": round(distance, 3), "measured": measured})
    ranked.sort(key=lambda r: r["distance"])
    return {"target": target, "candidates": ranked}


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    a = sub.add_parser("analyze", help="competitor intelligence for one production")
    a.add_argument("video_id")
    a.add_argument("--force", action="store_true")
    u = sub.add_parser("url", help="study one YouTube video or channel link")
    u.add_argument("video_id")
    u.add_argument("url")
    args = parser.parse_args()
    try:
        import envfile
        envfile.load_env_file()
    except Exception:  # noqa: BLE001 - optional convenience
        pass
    try:
        if args.command == "analyze":
            brief = research_mod.load_brief(args.video_id) or {}
            import creative_profile
            concept = creative_profile.ensure_concept(args.video_id)
            brief = dict(brief, niche=brief.get("niche") or concept.get("niche"))
            result = analyze(args.video_id, brief, concept, force=args.force)
            for item in result["patterns"] + result["opportunities"]:
                print(f"[{item['basis']}/{item['topic']}] {item['statement']}")
        else:
            result = analyze_reference(args.video_id, args.url)
            for item in result["patterns"]:
                print(f"[{item['basis']}/{item['topic']}] {item['statement']}")
    except IntelError as e:
        log.error("%s", e)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
