"""Speculative 1/128 mm contact checks limited to individual marker trials.
Never change the official module, the tolerance or placement coordinates.
"""
from time import monotonic
from pathlib import Path
import sys,importlib.util
import final_checker as original

def attach(session):
    # Create an isolated checker namespace from the unmodified reference file.
    # Reuse only entries whose evaluation used NO translation shortcuts.
    spec=importlib.util.spec_from_file_location('_trial_only',Path(original.__file__))
    trial=importlib.util.module_from_spec(spec)
    sys.modules[spec.name]=trial
    spec.loader.exec_module(trial)
    from ._contact_fast import fast_too_deep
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
