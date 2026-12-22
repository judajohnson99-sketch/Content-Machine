#!/usr/bin/env python3
"""Subject research: source-backed facts about one video's topic, cached once.

A small number of concepts are not just staged imagery - they narrate real
claims about the world (``story-sleepy-history-adult``'s "dry factual
material" is the example this module exists for). An LLM asked to write that
narration from nothing but a one-line concept description will confidently
invent history. This module exists to stop that: it never asks a model what
it "knows" about a subject. It asks a search provider, keeps only what the
provider actually returned with a source attached, and refuses outright if
that isn't enough to work with.

Three properties are load-bearing:

**Search-backed, never memory-backed.** ``research_subject`` calls a
``SearchProvider`` and turns its results into facts. There is no code path
here that asks an LLM to supply a "fact" - that would be exactly the
hallucination risk this module is refusing to take on.

**Fail closed.** No configured provider, or too few adequately-sourced
results, raises ``SubjectResearchError`` rather than returning something thin
or falling back to model knowledge. "Nobody could source it" is not "publish
it anyway".

**Research once, cache always.** A video's subject research is written to
``research/subjects/<video-id>.json`` and every later stage (``creative``,
``storyboard``) reads that file rather than searching again. Facts are kept
separate from creative interpretation: this module writes down only what a
source said and where it said it - turning that into a narration script or an
image prompt is ``creative.py``'s job, not this one's.

Search vendors sit behind ``SearchProvider`` so adding one is a new
subclass, not a change to any caller - the same shape as the image
generation providers in ``scripts/generation.py``. They are tried as a
cost-ordered chain (``FallbackSearchProvider``): self-hosted SearXNG, then
the free tiers of Brave and the YouTube Data API, then keyless Wikipedia,
and only then a paid provider - and a paid one only when SEARCH_PROVIDER
names it ("off unless explicitly configured, never on by accident", the rule
already applied to image generation). Providers that just failed cool down
(``provider_health``) instead of being retried on every query.

    python3 scripts/subject_research.py research <video-id> --concept-id ID
    python3 scripts/subject_research.py show <video-id>

Standard library only.
"""
import argparse
import json
import logging
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import youtube_guard  # noqa: E402

logging.basicConfig(level=logging.INFO, format="[%(levelname)s] %(message)s")
log = logging.getLogger("subject_research")

ROOT = Path(__file__).resolve().parent.parent
SUBJECTS_DIR = ROOT / "research" / "subjects"

SUBJECT_RESEARCH_VERSION = 1

# Adequacy floor. Below this, a "researched" video is really an unresearched
# one with two footnotes - fail closed rather than publish it as sourced.
MIN_SOURCES = 2
MIN_SNIPPET_CHARS = 40
DEFAULT_MAX_RESULTS = 5


class SubjectResearchError(Exception):
    """Raised when a subject cannot be adequately, honestly sourced."""


class SearchError(Exception):
    """Raised by a SearchProvider when a search attempt itself fails."""


def _env(name, default=None):
    value = os.environ.get(name)
    return value if value not in (None, "") else default


def utc_now():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


# --------------------------------------------------------------------------
# search providers - vendor specifics stay inside the subclass
# --------------------------------------------------------------------------

class SearchProvider:
    """Common provider interface. Subclasses own all vendor specifics."""

    name = "base"
    paid = False

    def configured(self):
        raise NotImplementedError

    def setup_hint(self):
        """What would make this provider usable, in one line."""
        return "not configured"

    def search(self, query, max_results=DEFAULT_MAX_RESULTS):
        """Return a list of ``{"title", "url", "snippet"}`` dicts.

        Must never raise for "no results" - return ``[]``. Raise
        ``SearchError`` only when the attempt itself failed (network error,
        malformed vendor response).
        """
        raise NotImplementedError


class FixtureSearchProvider(SearchProvider):
    """Local, deterministic stand-in - no network, ever.

    This is the "local stand-in" this project's tests always use in place of
    a real external service. It is also the only provider ``TEST_MODE=1``
    will ever select, so the test suite can exercise the whole
    research-required path without a search vendor existing.
    """

    name = "fixture"

    def configured(self):
        return True

    def search(self, query, max_results=DEFAULT_MAX_RESULTS):
        canned = [
            {
                "title": f"[MOCK SOURCE 1] {query}",
                "url": "https://mock.test/source-1",
                "snippet": f"[MOCK] A sourced-looking sentence about {query}, "
                           "standing in for a real search result in tests.",
            },
            {
                "title": f"[MOCK SOURCE 2] {query}",
                "url": "https://mock.test/source-2",
                "snippet": f"[MOCK] A second sourced-looking sentence about "
                           f"{query}, from a different mock source.",
            },
        ]
        return canned[:max_results]



_LAST_CALL = {}


def _user_agent():
    """Public APIs (Wikimedia's in particular) throttle anonymous clients.
    RESEARCH_CONTACT adds the operator's contact the way their policy asks."""
    contact = _env("RESEARCH_CONTACT")
    return f"ContentMachine/1.0 (self-hosted research tool{'; ' + contact if contact else ''}) python-urllib"


def _http_json(url, headers=None, timeout=20, attempts=3):
    """GET a JSON document. The one network step the free providers share,
    so tests replace it in one place. Polite by construction: calls to one
    host are spaced out, and a 429/503 is retried after the delay the server
    asks for (bounded). Raises SearchError on any final failure."""
    import time
    import urllib.error
    import urllib.parse
    import urllib.request
    host = urllib.parse.urlsplit(url).netloc
    request = urllib.request.Request(url, headers=dict(
        {"User-Agent": _user_agent(), "Accept": "application/json"}, **(headers or {})))
    for attempt in range(attempts):
        wait = 0.6 - (time.monotonic() - _LAST_CALL.get(host, 0.0))
        if wait > 0:
            time.sleep(wait)
        _LAST_CALL[host] = time.monotonic()
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return json.loads(response.read().decode("utf-8", "replace"))
        except urllib.error.HTTPError as e:
            if e.code in (429, 503) and attempt + 1 < attempts:
                try:
                    delay = min(8.0, float(e.headers.get("Retry-After") or 0))
                except ValueError:
                    delay = 0.0
                time.sleep(max(delay, 1.5 * (attempt + 1)))
                continue
            raise SearchError(f"HTTP {e.code} from {url.split('?')[0]}") from e
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise SearchError(f"{url.split('?')[0]} is unreachable: {getattr(e, 'reason', e)}") from e
        except ValueError as e:
            raise SearchError(f"malformed JSON from {url.split('?')[0]}: {e}") from e
    raise SearchError(f"no answer from {url.split('?')[0]}")


_TAG = re.compile(r"<[^>]+>")


def _clean(text):
    import html
    return " ".join(html.unescape(_TAG.sub("", text or "")).split())


def _dedupe(items, max_results):
    results, seen = [], set()
    for item in items:
        url = (item.get("url") or "").strip()
        snippet = _clean(item.get("snippet"))
        if not url or not snippet or (url, snippet) in seen:
            continue
        seen.add((url, snippet))
        results.append({"title": _clean(item.get("title")), "url": url, "snippet": snippet})
        if len(results) >= max_results:
            break
    return results


class SearxngSearchProvider(SearchProvider):
    """A self-hosted SearXNG metasearch instance (free, private, no quota).

    ``SEARXNG_URL`` unset means there is no instance - never defaulted to
    localhost. The instance must have the JSON output format enabled
    (``search.formats: [html, json]`` in its settings.yml).
    """

    name = "searxng"

    def configured(self):
        return bool(_env("SEARXNG_URL"))

    def setup_hint(self):
        return "set SEARXNG_URL to a SearXNG instance with JSON output enabled"

    def search(self, query, max_results=DEFAULT_MAX_RESULTS):
        import urllib.parse
        base = _env("SEARXNG_URL", "").rstrip("/")
        payload = _http_json(f"{base}/search?" + urllib.parse.urlencode(
            {"q": query, "format": "json", "safesearch": 1}))
        return _dedupe(({"title": r.get("title"), "url": r.get("url"),
                         "snippet": r.get("content")}
                        for r in payload.get("results") or []), max_results)


class BraveSearchProvider(SearchProvider):
    """Brave Search API web results. A free monthly allowance covers a small
    studio's research; the key is the owner's own (``BRAVE_API_KEY``)."""

    name = "brave"

    def configured(self):
        return bool(_env("BRAVE_API_KEY"))

    def setup_hint(self):
        return "set BRAVE_API_KEY (free tier at api-dashboard.search.brave.com)"

    def search(self, query, max_results=DEFAULT_MAX_RESULTS):
        import urllib.parse
        payload = _http_json(
            "https://api.search.brave.com/res/v1/web/search?" + urllib.parse.urlencode(
                {"q": query, "count": min(20, max(1, max_results * 2))}),
            headers={"X-Subscription-Token": _env("BRAVE_API_KEY", "")})
        items = []
        for r in (payload.get("web") or {}).get("results") or []:
            snippet = " ".join([r.get("description") or ""] + list(r.get("extra_snippets") or [])[:1])
            items.append({"title": r.get("title"), "url": r.get("url"), "snippet": snippet})
        return _dedupe(items, max_results)


class YouTubeSearchProvider(SearchProvider):
    """YouTube Data API search: what competing videos actually call
    themselves and say they are. Free daily quota (a search costs 100 of
    10,000 units). Uses the same ``YOUTUBE_API_KEY`` as seed research."""

    name = "youtube"

    def configured(self):
        return youtube_guard.disabled_reason() is None and bool(_env("YOUTUBE_API_KEY"))

    def setup_hint(self):
        return youtube_guard.disabled_reason() or "set YOUTUBE_API_KEY (Google Cloud console, YouTube Data API v3, free quota)"

    def search(self, query, max_results=DEFAULT_MAX_RESULTS):
        youtube_guard.refuse(SearchError)
        import urllib.parse
        q = re.sub(r"\byoutube\b", "", query, flags=re.I).strip()
        payload = _http_json(
            "https://www.googleapis.com/youtube/v3/search?" + urllib.parse.urlencode(
                {"part": "snippet", "type": "video", "q": q, "maxResults": min(25, max_results * 2),
                 "key": _env("YOUTUBE_API_KEY", "")}))
        items = []
        for r in payload.get("items") or []:
            vid = (r.get("id") or {}).get("videoId")
            sn = r.get("snippet") or {}
            if not vid:
                continue
            title = sn.get("title") or ""
            channel = sn.get("channelTitle") or ""
            description = sn.get("description") or ""
            items.append({
                "title": f"{title} - {channel}".strip(" -"),
                "url": f"https://www.youtube.com/watch?v={vid}",
                "snippet": f'YouTube video "{_clean(title)}" by {channel}: {description}'.strip(),
            })
        return _dedupe(items, max_results)


_QUERY_NOISE = frozenset((
    "what", "they", "their", "that", "with", "about", "work", "works", "and", "usually",
    "conventions", "patterns", "style", "format", "formats", "naming", "design", "perform",
    "performs", "watches", "want", "says", "often", "change", "long", "run", "why",
))


class WikipediaSearchProvider(SearchProvider):
    """Wikipedia's public API: keyless, free and always available - the
    floor of the chain. Strong for subject facts, thin for competitor
    research, which is why it sits after the web providers."""

    name = "wikipedia"

    def configured(self):
        return True

    def setup_hint(self):
        return "always available"

    def _api(self, params):
        import urllib.parse
        lang = _env("WIKIPEDIA_LANG", "en")
        base = {"action": "query", "format": "json", "prop": "extracts|info", "inprop": "url",
                "exintro": 1, "explaintext": 1, "exsentences": 3, "redirects": 1}
        return _http_json(f"https://{lang}.wikipedia.org/w/api.php?"
                          + urllib.parse.urlencode(dict(base, **params)))

    def search(self, query, max_results=DEFAULT_MAX_RESULTS, exact_only=False):
        q = " ".join(re.sub(r"\b(youtube|channel|video|videos)\b", "", query, flags=re.I).split())
        words = [w[:5] for w in re.findall(r"[a-z]{4,}", q.lower()) if w not in _QUERY_NOISE]
        asks_for_work = bool(_MEDIA_WORK.search(q))

        def usable(page):
            extract = page.get("extract") or ""
            return ("missing" not in page and extract.strip()
                    and (asks_for_work or not _MEDIA_WORK.search(extract[:240])))

        # An article titled exactly what was asked (or redirected to from
        # it) is the best answer there is - and the only kind a caller asking
        # for a reference on a phrase (``exact_only``) accepts.
        exact = [dict(page, exact=True) for page in
                 ((self._api({"titles": q}).get("query") or {}).get("pages") or {}).values()
                 if usable(page)]
        pages = list(exact)
        if not exact_only and len(pages) < max_results:
            found = ((self._api({"generator": "search", "gsrsearch": q, "gsrlimit": 6,
                                 "exlimit": 6}).get("query") or {}).get("pages") or {}).values()
            # Full-text search happily returns a sitcom for "sleep
            # experience": a page counts only if its title carries most of
            # the words asked for and it is not an album or series named
            # after them.
            need = max(1, (len(words) + 1) // 2)
            pages += [page for page in sorted(found, key=lambda page: page.get("index", 0))
                      if usable(page)
                      and sum(w in (page.get("title") or "").lower() for w in words) >= need]
        results = _dedupe(({"title": page.get("title"), "url": page.get("fullurl"),
                            "snippet": page.get("extract")} for page in pages), max_results)
        exact_urls = {page.get("fullurl") for page in exact}
        for r in results:
            r["exact"] = r["url"] in exact_urls
        return results


_MEDIA_WORK = re.compile(
    r"\b(album|single|song|band|film|movie|novel|television series|tv series|sitcom|"
    r"episode|video game|anime|manga|soundtrack|record label|musician|rapper|singer)\b", re.I)


class FallbackSearchProvider(SearchProvider):
    """Try each provider in order until one returns results.

    Cost-ordered by ``_chain_names``. A provider is skipped - and the skip is
    logged with its reason - when it is not configured, is cooling down
    after a recent failure, or (for a paid one) would exceed the daily
    spending limit. A provider that answers with nothing is not a failure;
    the next one is simply asked too. Only when every provider has failed
    does this raise, with every reason, so "no research" is never silent.
    """

    name = "auto"

    def __init__(self, providers, exact_only=False):
        self.providers = list(providers)
        self.exact_only = exact_only
        self.last_used = None
        self.skipped = []

    def configured(self):
        return any(p.configured() for p in self.providers)

    def setup_hint(self):
        return "; ".join(f"{p.name}: {p.setup_hint()}" for p in self.providers)

    def subset(self, names, keep=True):
        """A chain of only (``keep``) or all but (``not keep``) ``names``."""
        chain = FallbackSearchProvider([p for p in self.providers if (p.name in names) == keep],
                                       exact_only=keep)
        chain.name = "auto-reference" if keep else "auto-web"
        return chain

    def search(self, query, max_results=DEFAULT_MAX_RESULTS):
        import provider_health
        errors, self.skipped, self.last_used = [], [], None
        answered_empty = False
        for provider in self.providers:
            key = f"search:{provider.name}"
            if not provider.configured():
                continue
            ok, why = provider_health.available(key)
            if not ok:
                self.skipped.append((provider.name, why))
                continue
            if getattr(provider, "paid", False) or provider.name in PAID_PROVIDERS:
                ok, why = provider_health.within_budget(key)
                if not ok:
                    self.skipped.append((provider.name, why))
                    errors.append(f"{provider.name}: {why}")
                    continue
            try:
                if self.exact_only and isinstance(provider, WikipediaSearchProvider):
                    results = provider.search(query, max_results=max_results, exact_only=True)
                else:
                    results = provider.search(query, max_results=max_results)
            except SearchError as e:
                provider_health.record_failure(key, str(e))
                log.warning("search: %s failed (%s); trying the next provider", provider.name, e)
                errors.append(f"{provider.name}: {e}")
                continue
            provider_health.record_spend(key, query)
            provider_health.record_success(key)
            if results:
                self.last_used = provider.name
                for r in results:
                    r.setdefault("provider", provider.name)
                return results
            answered_empty = True
        if answered_empty:
            return []
        if not errors and self.skipped:
            errors = [f"{name}: {why}" for name, why in self.skipped]
        raise SearchError("every search provider failed - " + ("; ".join(errors) or "none configured"))

_GEMINI_SEARCH_SNIPPET = """
import json, os, sys
from dotenv import load_dotenv
load_dotenv()
from google import genai
from google.genai import types
client = genai.Client()
query = sys.stdin.read().strip()
response = client.models.generate_content(
    model=os.environ.get("RESEARCH_MODEL", os.environ.get("CREATIVE_MODEL", "gemini-3.5-flash-lite")),
    contents=(
        "Search the web for: " + query + "\\n"
        "Summarise what the top sources say as short factual sentences. "
        "Every sentence must be grounded in a search result."),
    config=types.GenerateContentConfig(
        tools=[types.Tool(google_search=types.GoogleSearch())], temperature=0.0),
)
out = {"chunks": [], "supports": []}
candidate = (response.candidates or [None])[0]
meta = getattr(candidate, "grounding_metadata", None) if candidate else None
for chunk in (getattr(meta, "grounding_chunks", None) or []):
    web = getattr(chunk, "web", None)
    out["chunks"].append({"uri": getattr(web, "uri", None), "title": getattr(web, "title", None)})
for support in (getattr(meta, "grounding_supports", None) or []):
    segment = getattr(support, "segment", None)
    out["supports"].append({"text": getattr(segment, "text", None),
                            "chunks": list(getattr(support, "grounding_chunk_indices", None) or [])})
sys.stdout.write(json.dumps(out))
"""


class GeminiSearchProvider(SearchProvider):
    """Web search through Gemini's Google Search grounding.

    Each result is one *grounding support*: a sentence the model wrote that
    Google's grounding metadata attributes to a specific retrieved page.
    The page's URI and title are the source; the supported sentence is the
    snippet. Nothing un-attributed is returned, so an observation built
    from this provider is still traceable to one URL, exactly as the
    fixture's are. Uses the same GEMINI_API_KEY and the same
    subprocess-into-the-SDK pattern as ``creative``; a grounded request is
    a paid call, so this provider only runs when ``SEARCH_PROVIDER=gemini``
    is set - never by default.
    """

    name = "gemini"
    paid = True

    def configured(self):
        return bool(_env("GEMINI_API_KEY"))

    def setup_hint(self):
        return "set GEMINI_API_KEY and name gemini in SEARCH_PROVIDER (paid)"

    def _run(self, query):
        """The one network-touching step, isolated so tests replace it."""
        import subprocess
        import creative  # local: creative already knows where the SDK lives
        python = creative._sdk_python("gemini")
        if not python:
            raise SearchError("no Python interpreter has the google-genai SDK installed")
        try:
            result = subprocess.run(
                [python, "-c", _GEMINI_SEARCH_SNIPPET], input=query,
                capture_output=True, text=True, cwd=str(ROOT), timeout=120)
        except subprocess.TimeoutExpired as e:
            raise SearchError("gemini grounded search timed out") from e
        if result.returncode != 0:
            lines = [l for l in result.stderr.strip().splitlines() if l.strip()]
            raise SearchError(f"gemini grounded search failed: "
                              f"{lines[-1][-300:] if lines else result.returncode}")
        return result.stdout

    def search(self, query, max_results=DEFAULT_MAX_RESULTS):
        if not self.configured():
            raise SearchError("gemini search provider is not configured (GEMINI_API_KEY unset)")
        try:
            payload = json.loads(self._run(query) or "{}")
        except ValueError as e:
            raise SearchError(f"gemini grounded search returned malformed JSON: {e}") from e
        chunks = payload.get("chunks") or []
        results, seen = [], set()
        for support in payload.get("supports") or []:
            text = (support.get("text") or "").strip()
            if not text:
                continue
            for index in support.get("chunks") or []:
                if not isinstance(index, int) or index < 0 or index >= len(chunks):
                    continue
                chunk = chunks[index]
                url = (chunk.get("uri") or "").strip()
                if not url or (url, text) in seen:
                    continue
                seen.add((url, text))
                results.append({"title": (chunk.get("title") or "").strip(),
                                "url": url, "snippet": text})
                break   # one source per supported sentence keeps provenance one-to-one
            if len(results) >= max_results:
                break
        return results


_ANTHROPIC_SEARCH_SNIPPET = """
import json, os, sys
from dotenv import load_dotenv
load_dotenv()
from anthropic import Anthropic
client = Anthropic()
query = sys.stdin.read().strip()
message = client.messages.create(
    model=os.environ.get("RESEARCH_MODEL", "claude-sonnet-4-5"),
    max_tokens=2048,
    tools=[{"type": "web_search_20250305", "name": "web_search", "max_uses": 4}],
    messages=[{"role": "user", "content": (
        "Search the web for: " + query + "\\n"
        "Then write short factual sentences summarising what the sources say. "
        "Every sentence must be supported by a search result you actually "
        "retrieved. Do not add anything you did not find.")}],
)
out = []
for block in message.content:
    if getattr(block, "type", None) != "text":
        continue
    for citation in (getattr(block, "citations", None) or []):
        url = getattr(citation, "url", None)
        if not url:
            continue
        out.append({"title": getattr(citation, "title", None) or "",
                    "url": url,
                    "snippet": getattr(citation, "cited_text", None) or block.text})
sys.stdout.write(json.dumps(out))
"""


class AnthropicSearchProvider(SearchProvider):
    """Web search through Claude's server-side ``web_search`` tool.

    Each result is one *citation*: a passage the model retrieved, with the
    page it came from. Same contract as the Gemini provider - nothing
    un-attributed is returned, so an observation built from this is
    traceable to one URL - and the same opt-in rule: a search is a paid
    call, so this provider only runs when ``SEARCH_PROVIDER=anthropic`` is
    set. It exists alongside the Gemini one because a single vendor's
    grounding quota must not be the only thing standing between this build
    and sourced research.
    """

    name = "anthropic"
    paid = True

    def configured(self):
        return bool(_env("ANTHROPIC_API_KEY"))

    def setup_hint(self):
        return "set ANTHROPIC_API_KEY and name anthropic in SEARCH_PROVIDER (paid)"

    def _run(self, query):
        """The one network-touching step, isolated so tests replace it."""
        import subprocess
        import creative

        python = creative._sdk_python("anthropic")
        if not python:
            raise SearchError("no Python interpreter has the anthropic SDK installed")
        try:
            result = subprocess.run(
                [python, "-c", _ANTHROPIC_SEARCH_SNIPPET], input=query,
                capture_output=True, text=True, cwd=str(ROOT), timeout=180)
        except subprocess.TimeoutExpired as e:
            raise SearchError("anthropic web search timed out") from e
        if result.returncode != 0:
            lines = [l for l in result.stderr.strip().splitlines() if l.strip()]
            raise SearchError(f"anthropic web search failed: "
                              f"{lines[-1][-300:] if lines else result.returncode}")
        return result.stdout

    def search(self, query, max_results=DEFAULT_MAX_RESULTS):
        if not self.configured():
            raise SearchError(
                "anthropic search provider is not configured (ANTHROPIC_API_KEY unset)")
        try:
            payload = json.loads(self._run(query) or "[]")
        except ValueError as e:
            raise SearchError(f"anthropic web search returned malformed JSON: {e}") from e
        results, seen = [], set()
        for item in payload if isinstance(payload, list) else []:
            url = (item.get("url") or "").strip()
            snippet = " ".join((item.get("snippet") or "").split())
            if not url or not snippet or (url, snippet) in seen:
                continue
            seen.add((url, snippet))
            results.append({"title": (item.get("title") or "").strip(),
                            "url": url, "snippet": snippet})
            if len(results) >= max_results:
                break
        return results


def build_search_providers():
    """Every search provider this build knows how to construct.

    Adding one is a new ``SearchProvider`` subclass registered here; no
    caller changes. ``SEARCH_PROVIDER`` pointing at an unknown name resolves
    to nothing, and research fails closed.
    """
    return {"fixture": FixtureSearchProvider(),
            "searxng": SearxngSearchProvider(),
            "brave": BraveSearchProvider(),
            "youtube": YouTubeSearchProvider(),
            "wikipedia": WikipediaSearchProvider(),
            "gemini": GeminiSearchProvider(),
            "anthropic": AnthropicSearchProvider()}


# Cheapest first. Paid providers are never part of the automatic chain: they
# join it only when SEARCH_PROVIDER names them, and then always last.
FREE_CHAIN = ("searxng", "brave", "youtube", "wikipedia")
PAID_PROVIDERS = ("gemini", "anthropic")


def _chain_names(providers=None):
    """The provider order SEARCH_PROVIDER asks for, or None.

    Unset means research is off - nothing on this path contacts an outside
    service unless the owner said so. ``auto`` is every configured free
    provider, cheapest first. A name - or a comma-separated list - is
    honoured in that order, with the free providers still tried first and
    any named paid one kept last, so a host with a paid key spends money only
    when every free source has failed or come back empty. A name this build
    does not know makes the whole setting invalid: research fails closed
    rather than guessing what was meant.
    """
    raw = (_env("SEARCH_PROVIDER") or "").lower()
    if not raw:
        return None
    known = providers if providers is not None else build_search_providers()
    named = [n.strip() for n in raw.split(",") if n.strip()]
    if any(n != "auto" and n not in known for n in named):
        return None
    free = [n for n in named if n not in PAID_PROVIDERS and n != "auto"]
    paid = [n for n in named if n in PAID_PROVIDERS]
    order = free + [n for n in FREE_CHAIN if n not in free] + paid
    return list(dict.fromkeys(order))


def _select_provider(providers=None):
    providers = providers if providers is not None else build_search_providers()
    if os.environ.get("TEST_MODE") == "1":
        return providers.get("fixture")
    names = _chain_names(providers)
    chain = [providers[n] for n in names or [] if n in providers]
    if not chain:
        return None
    return FallbackSearchProvider(chain)


def provider_status(providers=None):
    """Whether sourced research can run here, from configuration alone.

    ``configured`` is what SEARCH_PROVIDER says (or "fixture" under
    TEST_MODE); ``available`` is whether at least one provider in the chain
    is configured and not cooling down after a failure; ``chain`` lists each
    one with whether it costs money and why it would be skipped. Read by the
    concept catalogue and the dashboard so the UI can say, before a run,
    whether research would fail closed - never a reason to fall back to
    model memory.
    """
    import provider_health
    providers = providers if providers is not None else build_search_providers()
    if os.environ.get("TEST_MODE") == "1":
        return {"configured": "fixture", "available": True, "known": sorted(providers),
                "chain": [{"name": "fixture", "configured": True, "paid": False,
                           "ready": True, "detail": None}],
                "active": "fixture"}
    chain = []
    for name in _chain_names(providers) or []:
        provider = providers.get(name)
        if provider is None:
            chain.append({"name": name, "configured": False, "paid": name in PAID_PROVIDERS,
                          "ready": False, "detail": "unknown provider"})
            continue
        configured = provider.configured()
        healthy, why = provider_health.available(f"search:{name}")
        chain.append({
            "name": name, "configured": configured, "paid": name in PAID_PROVIDERS,
            "ready": configured and healthy,
            "detail": None if (configured and healthy) else (why or provider.setup_hint()),
        })
    ready = [c["name"] for c in chain if c["ready"]]
    return {
        "configured": _env("SEARCH_PROVIDER") or "auto",
        "available": bool(ready),
        "known": sorted(providers),
        "chain": chain,
        "active": ready[0] if ready else None,
    }


# --------------------------------------------------------------------------
# topic derivation - deterministic, no LLM
# --------------------------------------------------------------------------

_PATTERN_SEP = re.compile(r"\s*\|\s*")


def topic_query(concept):
    """The search query for a concept's subject.

    ``research_subject`` (a plain phrase written when a goal is derived)
    wins. Otherwise ``working_title_pattern`` carries the concrete topic
    before its first ``|`` (e.g. "The History of the Suez Canal | Boring
    Story for Sleep | 60 Minutes" -> "The History of the Suez Canal");
    ``content_format`` is the fallback for a concept with no title pattern.
    """
    explicit = " ".join(str(concept.get("research_subject") or "").split())
    if explicit:
        return explicit
    pattern = (concept.get("working_title_pattern") or "").strip()
    query = (_PATTERN_SEP.split(pattern)[0].strip() if pattern
             else (concept.get("content_format") or "").strip()) or None
    # A catchy title ("The Science of Roast") can name the subject without
    # the word that disambiguates it; the niche supplies it ("... coffee").
    niche_words = [w for w in re.split(r"[_\s]+", str(concept.get("niche") or "").lower())
                   if len(w) >= 4]
    if query and niche_words and not any(w in query.lower() for w in niche_words):
        query = f"{query} {' '.join(niche_words)}"
    return query


# --------------------------------------------------------------------------
# research, cache, load
# --------------------------------------------------------------------------

def subject_path(video_id):
    return SUBJECTS_DIR / f"{video_id}.json"


def load_subject_research(video_id):
    """Cached research for a video, or None if none exists yet."""
    path = subject_path(video_id)
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def _save(video_id, artifact):
    path = subject_path(video_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(artifact, indent=2) + "\n")
    tmp.replace(path)
    return path


def research_subject(video_id, concept, provider=None, force=False):
    """Source-backed facts for one video's subject, cached to disk.

    Returns the cached artifact unchanged if one already exists and
    ``force`` is not set - downstream stages call this and get the cache,
    never a repeat search. Raises ``SubjectResearchError`` if no provider is
    selected/configured, or if what came back cannot be adequately sourced;
    it never substitutes model knowledge for either.
    """
    if not force:
        cached = load_subject_research(video_id)
        if cached is not None:
            return cached

    provider = provider if provider is not None else _select_provider()
    if provider is None:
        raise SubjectResearchError(
            "no search provider selected. Set SEARCH_PROVIDER to a "
            "configured provider, or TEST_MODE=1 for the fixture stand-in. "
            "Refusing to write subject facts from model memory alone.")
    if not provider.configured():
        raise SubjectResearchError(f"search provider {provider.name!r} is not configured")

    query = topic_query(concept)
    if not query:
        raise SubjectResearchError(
            f"concept {concept.get('id')!r} has no working_title_pattern or "
            "content_format to derive a research topic from")

    try:
        results = provider.search(query, max_results=DEFAULT_MAX_RESULTS)
    except SearchError as e:
        raise SubjectResearchError(f"search failed for {query!r}: {e}") from e

    adequate = [
        r for r in (results or [])
        if r.get("url") and len((r.get("snippet") or "").strip()) >= MIN_SNIPPET_CHARS
    ]
    if len(adequate) < MIN_SOURCES:
        raise SubjectResearchError(
            f"only {len(adequate)} adequately-sourced result(s) for {query!r} "
            f"(need >= {MIN_SOURCES}); refusing to research this subject from "
            "thin or absent sources rather than fall back to model memory")

    facts = [
        {
            "statement": r["snippet"].strip(),
            "source_url": r["url"],
            "source_title": (r.get("title") or "").strip(),
        }
        for r in adequate
    ]
    artifact = {
        "subject_research_version": SUBJECT_RESEARCH_VERSION,
        "video_id": video_id,
        "concept_id": concept.get("id"),
        "query": query,
        # The provider(s) that actually answered - with a chain, not "auto".
        "provider": "+".join(sorted({r.get("provider") or provider.name for r in adequate})),
        "researched_utc": utc_now(),
        # Sourced facts only - no creative interpretation. creative.py turns
        # these into narration/prompts; this module never does that itself.
        "facts": facts,
        "sources": [{"url": f["source_url"], "title": f["source_title"]} for f in facts],
    }
    _save(video_id, artifact)
    return artifact


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def cmd_research(args):
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from experiment import load_concepts

    _, concepts = load_concepts()
    concept = next((c for c in concepts if c["id"] == args.concept_id), None)
    if concept is None:
        log.error("No such concept: %s", args.concept_id)
        return 1
    try:
        artifact = research_subject(args.video_id, concept, force=args.force)
    except SubjectResearchError as e:
        log.error("Subject research failed closed: %s", e)
        return 1
    log.info("Subject research: %d sourced fact(s) for %r via %s",
              len(artifact["facts"]), artifact["query"], artifact["provider"])
    print(json.dumps(artifact, indent=2))
    return 0


def cmd_show(args):
    artifact = load_subject_research(args.video_id)
    if artifact is None:
        log.error("No cached subject research for %s", args.video_id)
        return 1
    print(json.dumps(artifact, indent=2))
    return 0


def main():
    parser = argparse.ArgumentParser(description="Source-backed subject research for a video.")
    sub = parser.add_subparsers(dest="command", required=True)

    p_research = sub.add_parser("research", help="research and cache one video's subject")
    p_research.add_argument("video_id")
    p_research.add_argument("--concept-id", dest="concept_id", required=True)
    p_research.add_argument("--force", action="store_true",
                            help="re-research even if a cached artifact exists")
    p_research.set_defaults(func=cmd_research)

    p_show = sub.add_parser("show", help="print a video's cached subject research")
    p_show.add_argument("video_id")
    p_show.set_defaults(func=cmd_show)

    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
