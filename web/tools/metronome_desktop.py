import sys, types, json
sys.path.insert(0, sys.argv[1])
class Dummy:
    def __init__(self, *a, **k): pass
    def __getattr__(self, n): return Dummy()
    def __call__(self, *a, **k): return Dummy()
class Stub(types.ModuleType):
    def __getattr__(self, n): return Dummy
for m in ("PySide6", "PySide6.QtCore", "PySide6.QtGui", "PySide6.QtWidgets"):
    sys.modules[m] = Stub(m)
from src.ui import metronome_window as mw
from src.features import tempo_trainer as tt
import numpy as np
out = {}
out["swung"] = [[f, sub, sw, mw.swung(f, sub, sw)] for f in (0, 0.5, 1/3) for sub in (1, 2, 3) for sw in (0, 25, 50, 100, 150)]
out["beat_sounds"] = {o: [mw.beat_sounds({"only": o}, k) for k in range(7)] for o in ("all", "one", "two_four")}
cases = [None, {"n": 3, "d": 8, "bpm": 100.5, "swing": 33, "beats": [{"sub": 2, "marks": {"1": "acc", "2": "crash"}}, {"sub": 12}]},
         {"n": 20, "d": 3, "bpm": 2, "sound": "nope", "top": "x", "only": "two_four", "swing": "abc"},
         {"n": 2, "bpm": 301, "swing": 102.5, "beats": [{"sub": 4, "marks": {"0": "mute", "3": "acc", "5": "acc"}}, {"sub": 3}, {"sub": 2}], "trainer": {"mode": "frog", "reps": 2.5, "target": "x", "bars": 0}}]
out["clean_state"] = [[c, mw.clean_state(c)] for c in cases]
class Key:
    def __init__(self, k): self.k = k
    def __mul__(self, v): return self
def hits(state, k, bar):
    e = object.__new__(mw.MetronomeEngine)
    e.state = state
    e._hit = lambda key: Key(key)
    res = e.hits_for_beat(k, bar)
    return [[f, [l.k if isinstance(l.k, str) else list(l.k) for l in layers], j] for f, layers, j in res]
hs = []
for st in [
    {"n": 4, "sound": "click", "beats": [{"sub": 2, "marks": {"1": "acc"}}, {"sub": 3, "marks": {"0": "crash"}}, {"sub": 1, "marks": {"0": "mute"}}, {"sub": 4}], "swing": 50},
    {"n": 3, "sound": "wood", "top": "crash", "top_every": False, "beats": [{"sub": 2, "marks": {"0": "crash", "1": "mute"}}, {"sub": 1}, {"sub": 2}], "swing": 100},
    {"n": 4, "sound": "beep", "top": "cowbell", "only": "two_four", "beats": [{"sub": 1, "marks": {"0": "acc"}}, {"sub": 2}, {"sub": 1}, {"sub": 1, "marks": {"0": "acc"}}]},
    {"n": 2, "sound": "hat", "top": "cowbell", "only": "one", "beats": [{"sub": 3, "marks": {"0": "acc", "2": "crash"}}, {"sub": 2}]},
]:
    s = mw.clean_state(st)
    for bar in (0, 1):
        for k in range(s["n"]):
            hs.append([st, k, bar, hits(s, k, bar)])
out["hits"] = hs
confs = [{}, {"mode": "steps", "start": 60, "start_by": "bpm", "inc_by": "bpm", "inc": 7, "reps": 3, "bars": 2, "target": 120},
         {"mode": "taper", "curve": "medium", "minutes": 2, "bars": 1},
         {"mode": "taper", "curve": "eq2", "reps": 1, "start": 50},
         {"mode": "taper", "curve": "steep", "minutes": 1, "target": 90.555},
         {"mode": "frog", "frog_by": "min", "frog_min": 1},
         {"mode": "frog", "frog_by": "reps", "frog_reps": 6, "bars": 2}]
plans = []
for c in confs:
    cc = tt.clean_config(c)
    for base, n, d in ((100, 4, 4), (140, 3, 8)):
        p = tt.plan(cc, base, n, d)
        plans.append([c, base, n, d, p, tt.summary(cc, p), tt.explain(cc)])
out["plans"] = plans
runs = []
for c in confs[1:3] + confs[5:6] + [{"mode": "steps", "at_end": "stop", "reps": 1, "inc": 20}, {"mode": "frog", "frog_by": "min", "frog_min": 1, "at_end": "stop", "mark": "off"}]:
    cc = tt.clean_config(c)
    r = tt.Run(cc, 100, 4, 4)
    seq = []
    for i in range(40):
        r.advance(2.4)
        ok = r.repeat_done()
        seq.append([ok, round(r.tempo(), 6), r.marked, r.index, r.status()])
        r.marked = False
        if not ok: break
    runs.append([c, seq])
out["runs"] = runs
out["fmt"] = [[v, tt.fmt(v)] for v in (100, 99.999, 70.125, 5, 87.5, 1/3)]
sounds = {}
for name in ("click", "beep", "clave", "wood", "cowbell"):
    for level in (0, 1, 2, 3):
        a = mw.hit_sound(name, level).astype(float)
        sounds[f"{name}:{level}"] = [len(a), [a[i] for i in (0, 1, 50, 200, 777, len(a) // 2, len(a) - 1)], float(np.abs(a).sum())]
a = mw._cowbell(True).astype(np.float32).astype(float)
sounds["top-cowbell"] = [len(a), [a[i] for i in (0, 1, 50, 200, 777, len(a) // 2, len(a) - 1)], float(np.abs(a).sum())]
for name in ("rim", "hat"):
    for level in (1, 2):
        sounds[f"{name}:{level}"] = [len(mw.hit_sound(name, level))]
sounds["crash"] = [len(mw.crash_sound())]
out["sounds"] = sounds
import threading
class Log(list):
    def __init__(self): super().__init__(); self.all = []
    def append(self, x): self.all.append(list(x)); super().append(x)
renders = []
for st in [{"n": 3, "bpm": 120, "swing": 50, "beats": [{"sub": 1}, {"sub": 2}, {"sub": 3}]},
           {"n": 4, "d": 8, "bpm": 90, "beats": [{"sub": 2}], "trainer": {"on": True, "mode": "steps", "reps": 1, "bars": 1, "inc": 20, "at_end": "stop"}},
           {"n": 2, "bpm": 100, "trainer": {"on": True, "mode": "frog", "frog_by": "reps", "frog_reps": 3, "bars": 1, "start": 50, "at_end": "stop"}}]:
    s2 = mw.clean_state(st)
    e = object.__new__(mw.MetronomeEngine)
    e.state, e.lock, e.cache, e.playing, e.stream = s2, threading.Lock(), {}, True, None
    e.trainer = tt.Run(dict(s2["trainer"]), s2["bpm"], s2["n"], s2["d"]) if s2["trainer"]["on"] else None
    e.reset()
    e.heard = Log()
    e.render(12)
    renders.append([st, [[at / mw.RATE, k, j] for at, k, j in e.heard.all], None if e.done_at is None else e.done_at / mw.RATE])
out["renders"] = renders
print(json.dumps(out))
