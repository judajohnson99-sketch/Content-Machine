"""Provider health and spend: which external services to skip, and how much
the paid ones have cost today.

Two small, file-backed ledgers shared by every provider chain (search,
LLM). Standard library only.

- **Health.** A provider that just failed is put on a cooldown sized to the
  failure: an exhausted quota or an empty credit balance will not fix itself
  in a minute, so retrying it on every query only burns time (and, for a
  paid provider, sometimes money). A chain skips a provider in cooldown and
  says so; a success clears it. Nothing here decides a provider is "good",
  only that it recently was not.
- **Spend.** Every paid call records an *estimate* of what it cost.
  ``within_budget`` refuses a paid call that would take today's estimated
  total past ``DAILY_SPEND_LIMIT_USD`` (default 1.00). A refused call is a
  loud failure of that provider, never a silent skip of the stage.

The estimates are deliberately conservative list-price figures, labelled as
estimates wherever they are shown. They exist so the owner can see spend
and cap it, not to reconcile an invoice.
"""
import json
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATE_DIR = ROOT / ".runtime"
HEALTH_PATH = STATE_DIR / "provider_health.json"
SPEND_PATH = STATE_DIR / "provider_spend.jsonl"

DEFAULT_DAILY_LIMIT_USD = 1.00

# Estimated USD per call, at list price. Free and self-hosted providers are 0.
ESTIMATED_COST_USD = {
    "search:anthropic": 0.03,   # web_search tool ($10/1k) + a short completion
    "search:gemini": 0.04,      # grounding ($35/1k) + a short completion
    "llm:anthropic": 0.03,
    "llm:gemini": 0.002,
}

# A failure that will not clear by itself soon: back off for hours.
_LONG = re.compile(
    r"credit balance|insufficient|billing|quota|exhausted|RESOURCE_EXHAUSTED|"
    r"\b402\b|payment|daily spending limit|invalid.*key|unauthori[sz]ed|\b401\b|\b403\b",
    re.I)
# Throttling: back off for minutes.
_SHORT = re.compile(r"\b429\b|rate.?limit|too many requests|overloaded|\b529\b|\b503\b", re.I)

LONG_COOLDOWN_SECONDS = 6 * 3600
SHORT_COOLDOWN_SECONDS = 10 * 60
DEFAULT_COOLDOWN_SECONDS = 2 * 60


def _now():
    return time.time()


def _utc(ts=None):
    return (datetime.fromtimestamp(ts if ts is not None else _now(), timezone.utc)
            .replace(microsecond=0).isoformat().replace("+00:00", "Z"))


def _load():
    try:
        return json.loads(HEALTH_PATH.read_text())
    except (OSError, ValueError):
        return {}


def _save(state):
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = HEALTH_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n")
    tmp.replace(HEALTH_PATH)


def cooldown_for(reason):
    reason = reason or ""
    if _LONG.search(reason):
        return LONG_COOLDOWN_SECONDS
    if _SHORT.search(reason):
        return SHORT_COOLDOWN_SECONDS
    return DEFAULT_COOLDOWN_SECONDS


def record_failure(key, reason):
    """``key`` is ``"<kind>:<name>"``, e.g. ``"search:anthropic"``."""
    state = _load()
    entry = state.get(key) or {}
    seconds = cooldown_for(reason)
    entry.update({
        "last_error": (reason or "")[:300],
        "last_failure_utc": _utc(),
        "failures": int(entry.get("failures") or 0) + 1,
        "cooldown_until": _now() + seconds,
        "cooldown_until_utc": _utc(_now() + seconds),
    })
    state[key] = entry
    _save(state)
    return entry


def record_success(key):
    state = _load()
    entry = state.get(key) or {}
    entry.update({"last_success_utc": _utc(), "failures": 0,
                  "cooldown_until": 0, "cooldown_until_utc": None})
    state[key] = entry
    _save(state)


def available(key):
    """``(True, None)`` or ``(False, why)`` for a provider in cooldown."""
    entry = _load().get(key) or {}
    until = float(entry.get("cooldown_until") or 0)
    if until > _now():
        return False, (f"cooling down until {entry.get('cooldown_until_utc')} after: "
                       f"{entry.get('last_error') or 'a failure'}")
    return True, None


def reset(key=None):
    state = _load()
    if key is None:
        state = {}
    else:
        state.pop(key, None)
    _save(state)


def snapshot():
    """Every provider's recorded health, for the dashboard."""
    now = _now()
    out = {}
    for key, entry in sorted(_load().items()):
        until = float(entry.get("cooldown_until") or 0)
        out[key] = {
            "cooling_down": until > now,
            "cooldown_until_utc": entry.get("cooldown_until_utc") if until > now else None,
            "last_error": entry.get("last_error"),
            "last_failure_utc": entry.get("last_failure_utc"),
            "last_success_utc": entry.get("last_success_utc"),
        }
    return out


# --------------------------------------------------------------------------
# spend
# --------------------------------------------------------------------------

def daily_limit_usd():
    raw = os.environ.get("DAILY_SPEND_LIMIT_USD")
    try:
        return max(0.0, float(raw)) if raw not in (None, "") else DEFAULT_DAILY_LIMIT_USD
    except ValueError:
        return DEFAULT_DAILY_LIMIT_USD


def estimated_cost(key):
    return ESTIMATED_COST_USD.get(key, 0.0)


def _today():
    return _utc()[:10]


def spent_today():
    total = 0.0
    try:
        lines = SPEND_PATH.read_text().splitlines()
    except OSError:
        return 0.0
    today = _today()
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if str(row.get("utc", "")).startswith(today):
            total += float(row.get("estimated_usd") or 0)
    return round(total, 4)


def within_budget(key):
    """``(True, None)`` or ``(False, why)`` before a paid call."""
    cost = estimated_cost(key)
    if cost <= 0:
        return True, None
    limit = daily_limit_usd()
    spent = spent_today()
    if spent + cost > limit:
        return False, (f"daily spending limit reached: ~${spent:.2f} of ${limit:.2f} "
                       f"estimated today (DAILY_SPEND_LIMIT_USD)")
    return True, None


def record_spend(key, detail=""):
    cost = estimated_cost(key)
    if cost <= 0:
        return 0.0
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    with open(SPEND_PATH, "a") as ledger:
        ledger.write(json.dumps({"utc": _utc(), "provider": key, "estimated_usd": cost,
                                 "detail": (detail or "")[:200]}) + "\n")
    return cost


def spend_summary():
    return {"today_estimated_usd": spent_today(), "daily_limit_usd": daily_limit_usd(),
            "estimates": dict(ESTIMATED_COST_USD)}
