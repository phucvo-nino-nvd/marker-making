"""Wall-clock phases for one order per Python process. No solver file changes.

Exclusive seconds partition instrumented time within each thread, including waits.
Workers may overlap the main thread. Do not sum the two roles for elapsed time.
Snapshots include active calls. Portfolio.batch counts one call per consumed
generator and measures only its running segments, excluding yielded pauses.
"""
from collections.abc import Generator
from functools import wraps
from importlib import import_module
import sys
from threading import Lock, current_thread, local, main_thread
from time import perf_counter_ns


def _record(rows, label, elapsed, children, prior):
    # For a resumed generator, prior includes only already recorded segments.
    row = rows.setdefault(label, [0, 0, 0, 0])
    row[0] += prior is None
    row[1] += elapsed
    row[2] += elapsed - children
    row[3] = max(row[3], elapsed + (prior or 0))


class _Batch(Generator):
    def __init__(self, timers, source):
        self.timers, self.source, self.prior = timers, source, None

    def send(self, value):
        return self.timers._call("Portfolio.batch", self.source.send, (value,), {}, self)

    def throw(self, *args):
        return self.timers._call("Portfolio.batch", self.source.throw, args, {}, self)

    def close(self):
        return self.timers._call("Portfolio.batch", self.source.close, (), {}, self)


class Timings:
    def __init__(self):
        self._rows = {"main": {}, "workers": {}}
        self._local = local()
        self._stacks = []
        self._lock = Lock()

    def current(self):
        """Active phase labels on this thread, outermost first."""
        return [frame[0] for frame in getattr(self._local, "stack", ())]

    def _call(self, label, fn, args, kwargs, batch=None):
        with self._lock:
            stack = getattr(self._local, "stack", None)
            if stack is None:
                role = "main" if current_thread() is main_thread() else "workers"
                stack = self._local.stack = []
                self._local.rows = self._rows[role]
                self._stacks.append((role, stack))
            prior = None if batch is None else batch.prior
            stack.append([label, perf_counter_ns(), 0, prior])
        try:
            return fn(*args, **kwargs)
        finally:
            with self._lock:
                _, start, children, prior = stack.pop()
                elapsed = perf_counter_ns() - start
                if stack:
                    stack[-1][2] += elapsed
                _record(self._local.rows, label, elapsed, children, prior)
                if batch is not None:
                    batch.prior = (prior or 0) + elapsed

    def report(self):
        with self._lock:
            now = perf_counter_ns()
            data = {role: {k: row.copy() for k, row in rows.items()}
                    for role, rows in self._rows.items()}
            for role, stack in self._stacks:
                child = 0
                for label, start, children, prior in reversed(stack):
                    _record(data[role], label, now - start, children + child, prior)
                    child = now - start
        result = {"unit": "s"}
        for role, rows in data.items():
            result[role] = {
                label: dict(count=n, inclusive_s=inc / 1e9, exclusive_s=exc / 1e9,
                            max_s=peak / 1e9)
                for label, (n, inc, exc, peak) in rows.items()
            }
        return result

    def _wrap(self, owner, name, label, split=None):
        fn = getattr(owner, name)

        @wraps(fn)
        def measured(*args, **kwargs):
            key = label
            if split:
                pos, field = split
                value = args[pos] if len(args) > pos else kwargs.get(field, 0)
                key = f"{label}.{value}"
            return self._call(key, fn, args, kwargs)

        setattr(owner, name, measured)
        return measured

    def install(self):
        """Install once in the order process, after importing the solver."""
        package = "cutting" if "cutting.solver" in sys.modules else "solver.cutting"

        def module(name):
            return import_module(f"{package}.{name}")

        solver, planner, explore = map(module, ("solver", "planner", "explore"))
        duet = planner.Duet
        portfolio = explore.Portfolio
        for cls, methods in (
            (solver.Session, "__init__ run accept response"),
            (solver.Checker, "check _geometry _positions"),
            (solver.Order, "placements"),
            (planner.Planner, "run quick geometry update transfer_from refresh emit "
                              "select alternatives collect combine"),
            (planner.Focus, "select propagate track"),
            (duet, "advance play"),
            (module("pricing").Pricing, "__init__ prime offer"),
            (portfolio, "__init__ __exit__ polish"),
        ):
            for name in methods.split():
                self._wrap(cls, name, f"{cls.__name__}.{name}")

        self._wrap(module("checker"), "_check_overlap", "checker.overlap")
        self._wrap(explore.Native, "__init__", "Native.__init__")
        self._wrap(explore.Native, "search", "Native.search", (3, "style"))
        self._wrap(duet, "accept", "Duet.accept", (3, "kind"))
        self._wrap(planner.master, "optimize", "master.optimize")
        self._wrap(module("strip"), "compact", "strip.compact")
        # Patch the copies imported with 'from ... import ...' too.
        module("cooperate").offer_rows = self._wrap(module("offer"), "offer_rows", "offer_rows")
        planner.pack = explore.pack = solver.pack = self._wrap(module("quick"), "pack", "quick.pack")

        batch = portfolio.batch

        @wraps(batch)
        def measured_batch(*args, **kwargs):
            return (yield from _Batch(self, batch(*args, **kwargs)))

        portfolio.batch = measured_batch
        evolve = portfolio.evolve
        ready = False

        @wraps(evolve)
        def lazy_evolve(*args, **kwargs):
            # Keep optional device imports on the solver's first evolution lane.
            nonlocal ready
            if not ready:
                try:
                    population = module("population").Population
                except (ImportError, AttributeError, OSError, ValueError):
                    pass  # Let evolve use its own fallback and failure counters.
                else:
                    self._wrap(population, "search", "Population.search")
                    ready = True
            return evolve(*args, **kwargs)

        portfolio.evolve = lazy_evolve
        self._wrap(portfolio, "evolve", "Portfolio.evolve")
