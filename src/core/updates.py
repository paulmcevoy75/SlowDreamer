"""Is there a newer SlowDreamer? (owner, 30 Dec 2026: "Yes, add it"). Asks GitHub for the newest public release at most
once a day and only reads its number: nothing is downloaded or installed, and nothing about the player is sent. Silent
when offline or when GitHub answers with an error. The Windows and Mac apps only: not the web version, Android, or any
copy sold through an app store. No Qt."""
import json
import re
import ssl
import sys
import urllib.error
import urllib.request
from datetime import date, timedelta

NEWEST = "https://api.github.com/repos/paulmcevoy75/SlowDreamer/releases/latest"  # leaves out pre-releases (mac-test)
PAGE = "https://github.com/paulmcevoy75/SlowDreamer/releases/latest"
FILES = {"win32": "SlowDreamer-Windows-Setup.exe", "darwin": "SlowDreamer-Mac.dmg"}
LATER_DAYS = 7  # after "Not now", or a note left unanswered
ON = "updates/check"  # Settings > Behaviors


def numbers(version):
    """"2.10.91" as (2, 10, 91), so 2.10.9 is older; None for anything else ("mac-test")."""
    found = re.fullmatch(r"v?(\d+(?:\.\d+)*)", (version or "").strip())
    return tuple(int(part) for part in found.group(1).split(".")) if found else None


def newer(version, mine):
    there, here = numbers(version), numbers(mine)
    if there is None or here is None:
        return False
    size = max(len(there), len(here))
    return there + (0,) * (size - len(there)) > here + (0,) * (size - len(here))


def newest(platform=sys.platform, open_url=urllib.request.urlopen):
    """The newest public version with a file for this computer, or None. Raises OSError when GitHub can't be reached."""
    try:
        import certifi
        context = ssl.create_default_context(cafile=certifi.where())  # the built Mac app has no certificates of its own
    except ImportError:
        context = ssl.create_default_context()
    request = urllib.request.Request(NEWEST, headers={"User-Agent": "SlowDreamer", "Accept": "application/vnd.github+json"})
    try:
        with open_url(request, timeout=10, context=context) as answer:
            release = json.loads(answer.read(2_000_000).decode("utf-8"))
        files = [asset.get("name") for asset in release.get("assets") or []]
        if release.get("draft") or release.get("prerelease") or FILES.get(platform) not in files:
            return None
        version = release.get("tag_name")
        return version if numbers(version) else None
    except (urllib.error.HTTPError, ValueError, AttributeError, TypeError):
        return None  # an answer, but not a useful one: asked again tomorrow


class Updates:
    """When to look and when to say so, kept in the settings: updates/check, last_check, later_version, not_before."""

    def __init__(self, settings, mine, today=date.today):
        self.settings, self.mine, self.today = settings, mine, today
        self.found = None  # a newer version, waiting for a quiet moment

    def on(self):
        return self.settings.value(ON, True, type=bool)

    def look_due(self):
        return self.on() and self.settings.value("updates/last_check", "", type=str) != self.today().isoformat()

    def looked(self, version):
        """GitHub answered: ``version`` is the newest there, or None."""
        self.settings.setValue("updates/last_check", self.today().isoformat())
        self.found = version if newer(version, self.mine) else None

    def show_due(self):
        if not self.found or not self.on():
            return False
        if self.settings.value("updates/later_version", "", type=str) != self.found:
            return True
        return self.today().isoformat() >= self.settings.value("updates/not_before", "", type=str)

    def later(self):
        self.settings.setValue("updates/later_version", self.found)
        self.settings.setValue("updates/not_before", (self.today() + timedelta(days=LATER_DAYS)).isoformat())
