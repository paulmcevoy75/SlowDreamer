"""The Split window's helper (owner, 17 Dec 2026): the player says what they want to hear, an AI of their choosing
(Claude, ChatGPT or DeepSeek, with their own key) turns it into the Split window's settings. The AI only chooses
settings: splitting runs on this computer, and no sound is sent anywhere, only the request and a few facts about the
track (its name, length, tempo, section labels and times, the selection).

No Qt here. Keys are kept in the system's own password store (Windows Credential Manager, the Mac Keychain) through
``keyring``; never in the settings file.
"""
import json
import re

from src.features.leads import recipes

# provider: (name shown, default model, where to get a key). The default is the cheaper model: plenty for choosing
# settings (owner, 17 Dec 2026: options for both, cheaper and best).
PROVIDERS = {
    "claude": ("Claude (Anthropic)", "claude-haiku-5-5", "https://console.anthropic.com/settings/keys"),
    "openai": ("ChatGPT (OpenAI)", "gpt-5-mini", "https://platform.openai.com/api-keys"),
    "deepseek": ("DeepSeek", "deepseek-chat", "https://platform.deepseek.com/api_keys"),
}
# Each provider's choices in Set up: (label, model). Another model name can be typed in.
MODELS = {
    "claude": [("Cheaper and quick (Haiku 5.5)", "claude-haiku-5-5"), ("Middle (Sonnet 5.5)", "claude-sonnet-5-5"),
               ("Best, costs more (Opus 5.5)", "claude-opus-5-5")],
    "openai": [("Cheaper and quick (GPT-5 mini)", "gpt-5-mini"), ("Best, costs more (GPT-5)", "gpt-5")],
    "deepseek": [("Cheaper and quick (DeepSeek chat)", "deepseek-chat"), ("Thinks longer (DeepSeek reasoner)", "deepseek-reasoner")],
}
DEEPSEEK_URL = "https://api.deepseek.com"
KEY_SERVICE = "SlowDreamer split helper"
CHOICES = ("separate", "backing", "rhythm")
MAX_TOKENS = 1500
TIMEOUT = 60.0


# ----- keys ----------------------------------------------------------------------------------------------------------
def get_key(provider):
    try:
        import keyring
        return keyring.get_password(KEY_SERVICE, provider) or ""
    except Exception:  # no password store on this system
        return ""


def set_key(provider, key):
    """Stores (or with an empty key, forgets) a provider's key. Returns False if the system has no password store."""
    try:
        import keyring
        if key:
            keyring.set_password(KEY_SERVICE, provider, key.strip())
        else:
            try:
                keyring.delete_password(KEY_SERVICE, provider)
            except Exception:
                pass
        return True
    except Exception:
        return False


# ----- what the AI is told ---------------------------------------------------------------------------------------------
def clock(seconds):
    seconds = max(0, int(round(seconds)))
    return f"{seconds // 60}:{seconds % 60:02d}"


def track_facts(track):
    """A short plain description of the track for the AI: [str]. ``track`` is a dict: name, length, bpm, sections
    [(start, end, label)], selection (start, end) or None, split (bool), parts [names], instruments (typed list)."""
    lines = [f"Track: {track.get('name') or 'untitled'}, {clock(track.get('length') or 0)} long."]
    if track.get("bpm"):
        lines.append(f"Tempo: about {round(track['bpm'])} BPM.")
    sections = track.get("sections") or []
    if sections:
        lines.append("Sections marked by the player: " + "; ".join(
            f"{clock(a)}-{clock(b)}" + (f" {label}" if label else "") for a, b, label in sections))
    if track.get("selection"):
        a, b = track["selection"]
        lines.append(f"Selected now: {clock(a)}-{clock(b)}.")
    if track.get("instruments"):
        lines.append(f"The player said the instruments are: {track['instruments']}.")
    if track.get("split"):
        lines.append("Already split into: " + ", ".join(track.get("parts") or []) + ".")
    return lines


SYSTEM = """You set up the Split window of SlowDreamer, a desktop app musicians use to practise with recordings.
The player tells you what they want to hear. You choose the window's settings; you never process audio yourself.

The window has three choices:
- "separate": split into parts the player can mute, solo and fade: vocals, bass, drums, other (everything else).
  quality "quick" (about 2 minutes for a 3-minute track) or "best" (about 4 times slower, cleaner).
  "instruments": optional typed list of what plays (like "trumpet piano bass drums"), which names the parts.
  "selection_first": split the selected stretch first when there is a selection.
  "then": "play" (in the app, the usual) or "save" (save the parts as files).
- "backing": take the soloists out to make a play-along backing track. Two kinds of band:
  band "hotclub" (Django-style: rhythm guitars, lead guitar, violin, bass): needs "guitar" and "violin", where the
  lead guitar and the violin solo, as times like "0:18-1:40, 2:55-3:16".
  band "horns" (horns with piano, bass and drums): needs "piano" (where the piano solos) and "horns": one or two
  [horn, times] pairs; horn is one of HORN_NAMES. About 20-30 minutes for a 3-minute tune.
  The leads start muted. "keep_original": stretches (times) where the untouched recording should play instead
  (to keep a soloist or the tune in).
- "rhythm": pulls out sharp sounds (tap, steps, hand drums) from everything with a pitch. Instant, rough.

After a split, "mute" lists parts to start muted (vocals, bass, drums, other) and "keep_original" works for any choice.
Use the player's section names and times when they refer to them. Never invent solo times: if they are needed and
you don't know them, ask (set ready false). Keep replies short and plain: the player is a musician, not a developer.

Answer ONLY with one JSON object, no other text:
{"reply": "what you tell the player, one to three sentences; say what will happen and roughly how long",
 "ready": true or false (false while you need an answer from the player),
 "settings": {"choice": ..., "quality": ..., "selection_first": ..., "instruments": ..., "then": ...,
              "band": ..., "guitar": ..., "violin": ..., "piano": ..., "horns": [[horn, times], ...],
              "keep_original": ..., "mute": [...]}}
Leave out settings that don't apply."""


def system_prompt(track):
    return SYSTEM.replace("HORN_NAMES", ", ".join(recipes.HORNS)) + "\n\n" + "\n".join(track_facts(track))


# ----- the answer -----------------------------------------------------------------------------------------------------
def parse_answer(text):
    """The AI's answer -> {"reply": str, "ready": bool, "settings": dict}, checked: unknown values are dropped, times
    must read. A reply that isn't JSON is passed on as words, with nothing to set."""
    match = re.search(r"\{.*\}", text or "", re.S)
    data = None
    if match:
        try:
            data = json.loads(match.group(0))
        except ValueError:
            data = None
    if not isinstance(data, dict):
        return {"reply": (text or "").strip() or "Sorry, no answer came back.", "ready": False, "settings": {}}
    raw = data.get("settings") if isinstance(data.get("settings"), dict) else {}
    settings = {}
    if raw.get("choice") in CHOICES:
        settings["choice"] = raw["choice"]
    if raw.get("quality") in ("quick", "best"):
        settings["quality"] = raw["quality"]
    if raw.get("then") in ("play", "save"):
        settings["then"] = raw["then"]
    if isinstance(raw.get("selection_first"), bool):
        settings["selection_first"] = raw["selection_first"]
    if isinstance(raw.get("instruments"), str):
        settings["instruments"] = raw["instruments"].strip()
    if raw.get("band") in ("hotclub", "horns"):
        settings["band"] = raw["band"]
    for name in ("guitar", "violin", "piano", "keep_original"):
        times = _times(raw.get(name))
        if times is not None:
            settings[name] = times
    horns = []
    for pair in raw.get("horns") or []:
        if isinstance(pair, (list, tuple)) and len(pair) == 2:
            horn = next((h for h in recipes.HORNS if h.lower() == str(pair[0]).strip().lower()), None)
            times = _times(pair[1])
            if horn and times is not None:
                horns.append([horn, times])
    if horns:
        settings["horns"] = horns[:2]
    mute = [p for p in raw.get("mute") or [] if p in ("vocals", "bass", "drums", "other")]
    if mute:
        settings["mute"] = mute
    reply = str(data.get("reply") or "").strip() or "Here are the settings."
    return {"reply": reply, "ready": bool(data.get("ready")) and "choice" in settings, "settings": settings}


def _times(value):
    """Times as the window shows them ("0:18-1:40, 2:55-3:16"), or None if missing or unreadable."""
    if isinstance(value, list):
        value = ", ".join(str(v) for v in value)
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        sections = recipes.parse_sections(value)
    except ValueError:
        return None
    return recipes.show_sections(sections) if sections else None


# ----- asking ----------------------------------------------------------------------------------------------------------
class HelperError(Exception):
    """Something the player should read: no key, a refused key, no internet."""


def ask(provider, key, model, history, track):
    """One answer from the chosen AI. ``history``: [{"role": "user"|"assistant", "content": str}], ending with the
    player's latest words. Returns the raw text. Raises HelperError with a plain explanation."""
    if provider not in PROVIDERS:
        raise HelperError("Choose which AI to use first.")
    if not key:
        raise HelperError(f"Add your {PROVIDERS[provider][0]} key first (Set up).")
    model = model or PROVIDERS[provider][1]
    system = system_prompt(track)
    try:
        if provider == "claude":
            return _ask_claude(key, model, system, history)
        return _ask_openai_style(provider, key, model, system, history)
    except HelperError:
        raise
    except Exception as error:  # the SDKs' own errors: say what they mean in plain words
        raise HelperError(_plain(error)) from error


def _ask_claude(key, model, system, history):
    import anthropic
    client = anthropic.Anthropic(api_key=key, timeout=TIMEOUT, max_retries=1)
    response = client.messages.create(model=model, max_tokens=MAX_TOKENS, system=system, messages=history)
    if response.stop_reason == "refusal":
        raise HelperError("Claude wouldn't answer that one. Try saying it another way.")
    return "".join(block.text for block in response.content if block.type == "text")


def _ask_openai_style(provider, key, model, system, history):
    import openai
    client = openai.OpenAI(api_key=key, base_url=DEEPSEEK_URL if provider == "deepseek" else None,
                           timeout=TIMEOUT, max_retries=1)
    response = client.chat.completions.create(model=model, messages=[{"role": "system", "content": system}] + history)
    return response.choices[0].message.content or ""


def _plain(error):
    name = type(error).__name__
    text = str(error)
    if "Authentication" in name or "401" in text:
        return "The key was refused. Check it in Set up (copy the whole key)."
    if "PermissionDenied" in name or "403" in text:
        return "That key isn't allowed to use this model."
    if "RateLimit" in name or "429" in text:
        return "The AI is busy or the account's limit or credit has run out. Try again in a minute, or check the account."
    if "NotFound" in name or "404" in text:
        return "That model name wasn't found. Check the model in Set up."
    if "Connection" in name or "Timeout" in name:
        return "Couldn't reach the AI. Check the internet connection."
    return f"The AI didn't answer ({name}). Try again."
