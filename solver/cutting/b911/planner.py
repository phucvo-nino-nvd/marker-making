"""Select B911's parallel or single-order search and finish with a checked plan."""
import os
from pathlib import Path

from ..planner import BasePlanner
from .fast import Sprint
from .shadow import Shadow


class Planner(BasePlanner):
    def __init__(self, session):
        super().__init__(session)
        self.duet = Sprint(self)
        self.used_columns = set()
        self.shadow = Shadow(self)

    def run(self):
        cpus = sorted(os.sched_getaffinity(0))
        topology = Path("/sys/devices/system/cpu")
        cores = {(topology / f"cpu{c}/topology/thread_siblings_list").read_text() for c in cpus}
        if (len(cpus) == len(cores) == 16 and self.order.rotation == 'free'
                and not self.s.initial and not self.s.constraints and not self.order.limits
                and self.s.duration>=6):
            from .pool100 import Search
            return Search(self, cpus).run()
        from .relay import Relay
        self.relay = Relay(self, "focus")
        super().run()


def plan(session):
    from .close import solve_with_close
    solve_with_close(Planner(session))
