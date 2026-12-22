"""The one check in front of every YouTube Data API call.

Use of the API is off in this build, and there is deliberately no switch:
no environment variable, ``CM_YOUTUBE_INTEL`` and ``YOUTUBE_API_KEY``
included, turns it back on. The YouTube Developer Policies (III.E.4) limit
how long API data may be kept and forbid metrics derived from it, and the
pipeline did both. Bringing the API back is a reviewed code change made
together with retention and approval, not a setting on a host.

Every function that would open a connection to YouTube calls ``refuse``
first; every ``configured``/``enabled`` answer comes from ``disabled_reason``.
"""

REASON = ("YouTube Data API use is disabled in this build "
          "(YouTube Developer Policies III.E.4); no setting enables it")


class YouTubeDisabled(RuntimeError):
    """A YouTube call was about to be made."""


def disabled_reason():
    """Why YouTube may not be used, or None if it may. Today: always a reason."""
    return REASON


def refuse(error=YouTubeDisabled):
    """Raise ``error`` while YouTube is disabled. Call before any request."""
    reason = disabled_reason()
    if reason:
        raise error(reason)
