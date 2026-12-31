"""Optional host timing, only in the disposable capture build. No changes to the lock or solver."""
import sys
from pathlib import Path
from instrument import replace_once
d = Path(sys.argv[1]).resolve()
if d == Path(__file__).resolve().parents[1]/"solver":
    raise SystemExit('use a build copy')
fn = d/'src/contact/outline/gpu.rs'
src = fn.read_text()
src = replace_once(src, '        return reserve_gpu();', '''        let r = reserve_gpu();
        log::info!("[LEASE] acquired={}", r.is_some());
        return r;''')
src = replace_once(src, '    gate.try_lock().ok()?;', '''    if gate.try_lock().is_err() {
        log::info!("[LEASE] lock_failed=true");
        return None;
    }''')
src = replace_once(src,'let device = reserve(self.threads)?;', '''let device = reserve(self.threads)?;
        let lease_t0 = Instant::now();''')
src = replace_once(src,'let rc = unsafe {','let call_t0 = Instant::now();\n                let rc = unsafe {')
src = replace_once(src,'drop(gate);','''drop(gate);
                let lease_end = Instant::now();
                log::info!("[LEASE] kind=compress prepare_ms={:.4} held_ms={:.4}",
                    call_t0.duration_since(lease_t0).as_secs_f64()*1000.,
                    lease_end.duration_since(lease_t0).as_secs_f64()*1000.);''')
fn.write_text(src)
fn = d/'src/engine/slices/slots.rs'
src=fn.read_text()
src=replace_once(src,'let mut base = SPProblem::new(self.instance.clone())?;', '''let lease_t0 = Instant::now();
        let mut base = SPProblem::new(self.instance.clone())?;''')
src=replace_once(src,'let Some(rows) = pack.run(until, lease) else {','''let call_t0 = Instant::now();
        let batch_result = pack.run(until, lease);
        let lease_end = Instant::now();
        log::info!("[LEASE] kind=slots prepare_ms={:.4} held_ms={:.4}",
                   call_t0.duration_since(lease_t0).as_secs_f64()*1000.,
                   lease_end.duration_since(lease_t0).as_secs_f64()*1000.);
        let Some(rows) = batch_result else {''')
fn.write_text(src)
