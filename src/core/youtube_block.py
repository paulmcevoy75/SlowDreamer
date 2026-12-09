"""Self-imposed blocks (streaming, note finder, rhythm finder) with no early exit.

End times live in the per-user SlowDreamer settings (the Windows registry), so
they survive reinstalling or updating the app. Winding the clock back does not
shorten a block: the latest time ever seen is used.
"""

import time

SEEN_KEY = "youtube/last_seen"
FEATURES = {"youtube": "youtube/block_until", "notes": "blocks/notes_until", "rhythm": "blocks/rhythm_until"}


def _now(settings):
    seen = settings.value(SEEN_KEY, 0.0, type=float)
    now = max(time.time(), seen)
    if now > seen + 60:
        settings.setValue(SEEN_KEY, now)
    return now


def block_until(settings, feature="youtube"):
    """Return the block's end as a UNIX time, or None when the feature is allowed."""
    until = settings.value(FEATURES[feature], 0.0, type=float)
    if until and _now(settings) < until:
        return until
    return None


def start_block(settings, seconds, feature="youtube"):
    """Block for ``seconds``; an existing longer block is kept."""
    current = block_until(settings, feature) or 0.0
    until = max(current, _now(settings) + seconds)
    settings.setValue(FEATURES[feature], until)
    settings.setValue(SEEN_KEY, _now(settings))
    settings.sync()
    return until
