"""The Beat window's ½× and 2× (owner, 18 Nov): the found beat halved or doubled. No Qt here.

The beat finder sometimes hears a tune at half or double its real tempo (Black Thought's Flex came out at half).
The choice is kept per track (``Project.tempo_scale``) and applied to every beat the finder gives from then on, so
dragging a beat, setting a beat 1 or finding the beat again keeps it.
"""
import bisect
import math


def _nearest(beats, seconds):
    index = bisect.bisect_left(beats, seconds)
    return min((i for i in (index - 1, index) if 0 <= i < len(beats)), key=lambda i: abs(beats[i] - seconds))


def _double(beats, downbeat):
    out = []
    for a, b in zip(beats, beats[1:]):
        out += [a, (a + b) / 2.0]
    out.append(beats[-1])
    return out, downbeat * 2


def _halve(beats, downbeat, keep=()):
    """Every other beat: the half holding beat 1 and most of the times in ``keep`` (beat 1s, the player's beats)."""
    votes = [0, 0]
    for seconds in keep:
        votes[_nearest(beats, seconds) % 2] += 1
    votes[downbeat % 2] += 0.5  # on a tie, the half with the beat finder's beat 1
    parity = 0 if votes[0] >= votes[1] else 1
    return beats[parity::2], (downbeat - parity) // 2 if downbeat >= parity else 0


def scale_result(result, scale, keep=()):
    """A beat finder result ({"beats", "bpm", "downbeat", ...}) at ``scale`` times its tempo (½, 2, ¼, 4 ...)."""
    beats = list(result.get("beats") or [])
    steps = round(math.log2(scale)) if scale and scale > 0 else 0
    if not steps or len(beats) < 4:
        return result
    downbeat = int(result.get("downbeat", 0) or 0)
    keep = list(keep) + list(result.get("restarts") or [])
    for _ in range(abs(steps)):
        if len(beats) < 4:
            break
        beats, downbeat = _double(beats, downbeat) if steps > 0 else _halve(beats, downbeat, keep)
    scaled = dict(result)
    scaled["beats"] = beats
    scaled["downbeat"] = downbeat
    scaled["bpm"] = float(result.get("bpm") or 0) * 2.0 ** steps
    return scaled
