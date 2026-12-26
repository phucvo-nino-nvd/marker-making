"""Opt-in additions to an existing two-worker search. No new thread pools."""
import time


MODES = {
    "reserve": (),  # Negative control with the same shutdown reserve as 4A.
    "alns": ("alns",),
    "compact": ("compact",),
    "joint": ("joint",),
    "ac": ("alns", "compact"),
    "aj": ("alns", "joint"),
    "cj": ("compact", "joint"),
    "all4": ("alns", "compact", "joint"),
    "duo": ("duo",),
    "refine": ("refine",),
    "dr": ("duo","refine"),
    "cr": ("compact","refine"),
    "dj": ("duo","joint"),
    "finish": ("finish",),
    "pulse": ("pulse",),
}


class Plateau:
    """Use a few existing native slices for a new move on a stalled Duet column."""
    def __init__(self, length, now):
        self.reference = length
        self.next_try = now + .65
        self.trials = 0

    def choose(self, k, length, now, dt):
        # Improvements accumulate against the last reference. Rounding noise
        # alone must not renew the three-attempt allowance.
        if length <= self.reference - .01:
            self.reference = length
            self.next_try = now + .65
            self.trials = 0
        if k % 6 == 0 or self.trials >= 3 or dt < .08 or now < self.next_try:
            return False
        self.next_try = now + 1.25
        self.trials += 1
        return True


class Controller:
    def __init__(self, planner, mode):
        self.p = planner
        self.ops = []
        self.joint = None
        self.finish_window = 0.
        self.finisher = None
        features = MODES[mode]
        self.pulse = "pulse" in features
        if any(k in features for k in ("alns", "compact", "duo", "finish", "pulse")):
            from .native import library, LIB
            version = getattr(library(LIB), "iu_search4_version", None)
            if version is None or version() != 1:
                raise RuntimeError("Rebuild the 4A CPU library with solver/cutting/native/build.sh")
        if "joint" in features:
            from .joint4 import Joint
            self.joint = Joint(planner)
        if "refine" in features:
            from .joint_refine import JointRefine
            self.joint = JointRefine(planner)
        if "alns" in features:
            from .alns import ALNS
            self.ops.append(("alns", ALNS(planner)))
        if "compact" in features:
            from .compact4 import Compact
            self.ops.append(("compact", Compact(planner)))
        if "duo" in features:
            from .duo4 import Duo
            self.ops.append(("duo", Duo(planner)))
        if "finish" in features:
            from .duo4 import Duo
            self.finisher = Duo(planner)
            self.finish_window = min(6., .08*planner.s.duration)
        self.next_try = 3.0
        self.turn = 0

    def plateau(self, mix):
        if self.pulse:
            items = self.p.items[mix]
            if 2 <= len(items) <= 256 and all(it.lock is None for it in items):
                return Plateau(self.p.lengths[mix], time.monotonic())
        return None

    def ready(self):
        p = self.p
        return bool(p.warm and len(p.s.accepted) >= 3 and not p._near_limit(p._tail()+.85))

    def select(self):
        if self.joint is not None and self.ready():
            return self.joint.select()
        return None

    def closing(self, search):
        """Spend only the final slice on Duo. Return to normal search on exhaustion."""
        p = self.p
        if (not self.finish_window or p.s.left() > self.finish_window or not p.warm
                or len(p.s.accepted)<3 or p._near_limit(p._tail()+.10)):
            return False
        prior = p.stats["duo_calls"]
        start = time.monotonic()
        length = p.s.accepted[0][2]["score"]["length_mm"]
        self.finisher.step(search, min(.48, p.s.left()))
        if p.touched and not p._near_limit(p._tail()):
            p.refresh()
        p.stats["extra_finish_s"] += time.monotonic()-start
        p.stats["extra_finish_calls"] += 1
        p.stats["extra_finish_mm"] += max(0.,length - p.s.accepted[0][2]["score"]["length_mm"])
        if p.stats["duo_calls"] == prior:
            self.finish_window = 0.
            return False
        return True

    def after(self, search, mix):
        p = self.p
        if self.joint is not None:
            self.joint.after(mix)
        if not self.ops or not search.workers or p.s.elapsed() < self.next_try or not self.ready():
            return
        # Include validation time in the cadence. A late, expensive batch must
        # not immediately trigger another. Leave room for a last publication.
        name, op = self.ops[self.turn % len(self.ops)]
        self.turn += 1
        length = p.s.accepted[0][2]["score"]["length_mm"]
        start = time.monotonic()
        seconds = min(.48, p.s.left() - p._tail() - .40)
        if seconds < .15:
            return
        op.step(search, seconds)
        used = time.monotonic()-start
        p.stats["extra_"+name+"_s"] += used
        p.stats["extra_"+name+"_calls"] += 1
        p.stats["extra_"+name+"_mm"] += max(0.,length - p.s.accepted[0][2]["score"]["length_mm"])
        self.next_try = p.s.elapsed() + max(1.15, 3.5*used)
