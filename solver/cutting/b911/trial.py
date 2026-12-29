"""Fast checks for speculative candidates, isolated from final validation."""
import importlib.util
import math
from pathlib import Path
import sys
from time import monotonic

import shapely

import checker as original


def fast_too_deep(a, b, stats):
    x, y, X, Y = a.bounds
    u, v, U, V = b.bounds
    if min(X - u, U - x, Y - v, V - y) <= original._TOL:
        return False
    shift = 1 / 128
    guard = 32 * math.ulp(max(1, abs(x), abs(X), abs(y), abs(Y),
                             abs(u), abs(v), abs(U), abs(V)))
    if guard < shift:
        coords = shapely.get_coordinates(b)
        for delta in ((shift, 0), (-shift, 0), (0, shift), (0, -shift)):
            moved = shapely.Polygon(coords + delta)
            if moved.is_valid and a.distance(moved) > guard:
                stats["shortcut"]+=1
                return False
    return original._too_deep(a, b)


def attach(session):
    # Create an isolated checker namespace from the unmodified reference file.
    # Reuse only entries whose evaluation used NO translation shortcuts.
    spec=importlib.util.spec_from_file_location('_trial_only',Path(original.__file__))
    trial=importlib.util.module_from_spec(spec)
    sys.modules[spec.name]=trial
    spec.loader.exec_module(trial)
    state=session.stats
    def quick(a,b):
        state['probes']+=1
        start=monotonic()
        try:return fast_too_deep(a,b,state)
        finally:state['probe_s']+=monotonic()-start
    trial._too_deep=quick
    aux=trial.Checker(session.order.inp,cache=True)
    main=session.checker
    assert main._cache is not None and original._too_deep is not quick
    def speculative(result,**kw):
        if kw.get('mix') is None:raise AssertionError('marker checks only')
        hits=state['shortcut']
        aux._cache=main._cache.copy()
        t=monotonic()
        answer=aux.check(result,**kw)
        state['trial_s']+=monotonic()-t
        state['trial_calls']+=1
        if state['shortcut']==hits:
            main._cache=aux._cache
        else:
            # The original checker must revisit any such geometry on the
            # unmodified order before Session.accept can publish it.
            state['recheck_marker']+=1
        return answer
    session.try_marker=speculative
