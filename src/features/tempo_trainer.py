"""The metronome's own trainer (owner, 25 Nov 2026: "the metronome should have its own training option in the
metronome itself ... you can get all the options from songtronome"). Songtronome's Trainer for its Simple tab: start
slow and work up to a target tempo.

Steps: up by a set amount after every few repeats. Tapered: over a set time, big steps early and smaller ones near the
goal (three curves), or equal-effort steps that each close a share of the gap that's left. Frog in the pot: a smooth,
steady climb over a set time or number of repeats. One repeat is a set number of bars. No Qt here."""

MODES = (("steps", "Steps"), ("taper", "Tapered"), ("frog", "Frog in the pot"))
CURVES = (("gentle", "Gentle"), ("medium", "Medium"), ("steep", "Steep start"), ("eq1", "Equal-effort, small steps"),
          ("eq2", "Equal-effort, medium steps"), ("eq3", "Equal-effort, big steps"))
EQ = {"eq1": 0.15, "eq2": 0.25, "eq3": 0.4}  # share of the gap left that each step closes
POW = {"gentle": 1.6, "medium": 2.5, "steep": 4}  # climb so far = 1 - (1 - time share) ** power
MARKS = (("crash", "Crash"), ("cowbell", "Cowbell"), ("off", "Off"))
AT_END = (("keep", "Keep playing"), ("stop", "Stop"))


def default_config():
    return {"on": False, "mode": "steps", "start_by": "pct", "start": 70, "target": 0, "reps": 2, "inc_by": "pct", "inc": 5,
            "minutes": 10, "curve": "medium", "frog_by": "min", "frog_min": 10, "frog_reps": 20, "bars": 4,
            "at_end": "keep", "mark": "crash"}


def clean_config(config):
    c = {**default_config(), **(config or {})}

    def number(key, low, high):
        try:
            c[key] = max(low, min(high, float(c[key])))
        except (TypeError, ValueError):
            c[key] = default_config()[key]
    c["on"] = bool(c["on"])
    c["mode"] = c["mode"] if c["mode"] in dict(MODES) else "steps"
    c["curve"] = c["curve"] if c["curve"] in dict(CURVES) else "medium"
    for key, values in (("start_by", ("pct", "bpm")), ("inc_by", ("pct", "bpm")), ("frog_by", ("min", "reps")),
                        ("at_end", dict(AT_END)), ("mark", dict(MARKS))):
        c[key] = c[key] if c[key] in values else default_config()[key]
    for key, low, high in (("start", 1, 400), ("target", 0, 400), ("inc", 0.5, 100), ("minutes", 1, 120),
                           ("frog_min", 1, 120)):
        number(key, low, high)
    for key, low, high in (("reps", 1, 50), ("frog_reps", 1, 200), ("bars", 1, 64)):
        number(key, low, high)
        c[key] = int(round(c[key]))
    return c


def timed(c):
    return c["mode"] == "taper" and c["curve"] not in EQ


def curve_y(c, share):
    share = max(0.0, min(1.0, share))
    return 1 - (1 - share) ** POW.get(c["curve"], 2.5)


def targets(c, base):
    """(target, start) in BPM; a target of 0 means the metronome's own tempo."""
    target = max(5.0, round((c["target"] or base) * 100) / 100)
    start = target * c["start"] / 100 if c["start_by"] == "pct" else c["start"]
    return target, max(5.0, min(target, start))


def next_tempo(c, bpm, target):
    """The tempo after a step, for Steps and equal-effort."""
    if c["mode"] == "steps":
        up = bpm * c["inc"] / 100 if c["inc_by"] == "pct" else c["inc"]
        return min(target, bpm + max(0.5, up))
    after = bpm + max(1.0, (target - bpm) * EQ.get(c["curve"], 0.25))
    return target if target - after < 0.75 else min(target, after)


def repeat_seconds(c, base, beats_per_bar, unit):
    """One repeat at the metronome's own tempo."""
    return c["bars"] * beats_per_bar * (4.0 / unit) * 60.0 / base


def frog_seconds(c, base, start, target, rep):
    if c["frog_by"] == "min":
        return max(10.0, c["frog_min"] * 60)
    return max(10.0, c["frog_reps"] * rep * base / ((start + target) / 2))


def plan(c, base, beats_per_bar=4, unit=4):
    """Each repeat's start time and tempo (``steps``), the smooth line for the graph, the climb's length ``T`` (frog and
    timed tapers) and the time in all."""
    target, start = targets(c, base)
    rep0 = repeat_seconds(c, base, beats_per_bar, unit)
    rep_at = lambda bpm: rep0 * base / bpm
    steps, line = [], []
    t, bpm, k, at_target, T = 0.0, start, 0, 0, 0.0
    if c["mode"] == "frog":
        T = frog_seconds(c, base, start, target, rep0)
        line = [(0.0, start), (T, target), (T * 1.15, target)]
        while t < T * 1.15 and k < 400:
            b = start + (target - start) * min(1.0, t / T)
            steps.append((t, b))
            t += rep_at(b)
            k += 1
        return {"target": target, "start": start, "steps": steps, "line": line, "T": T, "total": T}
    if timed(c):
        T = max(30.0, c["minutes"] * 60)
        line = [(i / 60 * T, start + (target - start) * curve_y(c, i / 60)) for i in range(61)]
    while k < 400:
        steps.append((t, bpm))
        if bpm >= target:
            at_target += 1
        if at_target > max(1, c["reps"]):
            break
        t += rep_at(bpm)
        k += 1
        if timed(c):
            bpm = target if t >= T else start + (target - start) * curve_y(c, t / T)
        elif k % max(1, c["reps"]) == 0:
            bpm = next_tempo(c, bpm, target)
    return {"target": target, "start": start, "steps": steps, "line": line, "T": T, "total": t}


def summary(c, p):
    if c["mode"] == "frog":
        return f"From {fmt(p['start'])} to {fmt(p['target'])} BPM over {p['T'] / 60:.1f} minutes."
    minutes = p["total"] / 60
    length = f"{round(minutes * 60)} seconds" if minutes < 1 else f"{minutes:.1f} minutes"
    return f"{len(p['steps'])} repeats, from {fmt(p['start'])} to {fmt(p['target'])} BPM, about {length} in all."


def explain(c):
    if c["mode"] == "steps":
        text = "Speeds up by the same amount after every few repeats."
    elif c["mode"] == "taper":
        text = ("Each step closes the same share of the gap that's left, so the jumps get smaller as you near the target."
                if c["curve"] in EQ else "Big jumps while the tempo is low, smaller and smaller ones as you near the target. "
                "The tempo changes at the end of each repeat.")
    else:
        text = "The tempo climbs smoothly and steadily, without waiting for the repeats: a straight line on the graph."
    return f"{text} One repeat here is {c['bars']} bar{'s' if c['bars'] > 1 else ''}."


def fmt(value):
    r = round(value * 100) / 100
    return str(int(r)) if r == int(r) else f"{r:.2f}"


class Run:
    """A training run as the metronome plays: the tempo for each bar (or each beat, climbing like a frog)."""

    def __init__(self, c, base, beats_per_bar, unit):
        self.c = c
        self.plan = plan(c, base, beats_per_bar, unit)
        self.index = 0
        self.held = False
        self.finished = False
        self.elapsed = 0.0  # seconds of training heard (frog: where on the climb)
        self.marked = False  # a new tempo started on this bar: its own sound on beat 1

    @property
    def frog(self):
        return self.c["mode"] == "frog"

    def tempo(self):
        p = self.plan
        if self.frog:
            return p["start"] + (p["target"] - p["start"]) * min(1.0, self.elapsed / p["T"])
        return p["steps"][min(self.index, len(p["steps"]) - 1)][1]

    def repeat_done(self):
        """The end of a repeat: the next step of the plan, unless held. Returns False when the training should stop."""
        if self.held:
            return True
        p = self.plan
        if self.frog:
            self.index += 1
            if self.c["at_end"] == "stop" and self.elapsed >= p["T"] * 1.15 - 1e-3:
                self.finished = True
            return not self.finished
        if self.index + 1 < len(p["steps"]):
            was = self.tempo()
            self.index += 1
            self.marked = abs(self.tempo() - was) > 1e-6 and self.c["mark"] != "off"
        elif self.c["at_end"] == "stop":
            self.finished = True
        return not self.finished

    def advance(self, seconds):
        if not self.held:
            self.elapsed += seconds

    def status(self):
        p = self.plan
        now = self.tempo()
        text = f"{fmt(now)} → {fmt(p['target'])} BPM · repeat {self.index + 1}"
        if now >= p["target"] - 0.005:
            text += " · at target"
        if self.held:
            text += " · holding"
        return text
