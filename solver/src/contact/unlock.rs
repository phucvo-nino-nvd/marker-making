//! Recover a strip whose last feasible configuration is too long.
//! Keep the wall at its goal and change the contact graph. A relaxed
//! raster proposes pockets that need small compensating displacements.
//! Rebuild all pieces and verify the exact search geometry before return.
use super::*;
use crate::raster::{Grid, Templates};
use jagua_rs::geometry::geo_traits::Transformable;
use jagua_rs::probs::spp::entities::{SPProblem, SPSolution};

fn pose(body: &Body) -> DTransformation {
    let angle = body.angle.rem_euclid(std::f64::consts::TAU);
    DTransformation::new(angle as f32, (body.origin[0] as f32, body.origin[1] as f32))
}

pub(super) fn save(bodies: &[Body]) -> Vec<DTransformation> {
    bodies.iter().map(pose).collect()
}

fn restore(prob: &SPProblem, bodies: &mut [Body], saved: &[DTransformation]) {
    for (b,&dt) in bodies.iter_mut().zip(saved) {
        let item = prob.instance().item(b.item);
        b.move_to(&item.shape_cd().transform_clone(&dt.compose()), dt);
    }
}

fn verify(prob: &SPProblem, bodies: &[Body], deadline: Instant) -> Option<SPSolution> {
    let mut candidate = SPProblem::new(prob.instance().clone()).ok()?;
    candidate.change_strip_width(prob.strip_width()).ok()?;
    for b in bodies {
        if Instant::now() >= deadline { return None; }
        candidate.place_item(SPPlacement { item_idx: b.item, d_transf: pose(b) });
    }
    candidate.layout().is_collision_free().then(|| candidate.save())
}

/// Select loaded pieces while keeping their old cells occupied. Try
/// exact raster holes first and widen only when no such moves exist.
fn release(
    prob: &SPProblem, bodies: &mut [Body], force: &[f64],
    last: &mut [usize], epoch: usize, peak: f64, cache: &[Templates], deadline: Instant,
) -> usize {
    let mut active = Vec::new();
    let max_force = force[..bodies.len()].iter().copied().fold(0.,f64::max);
    for (i, b) in bodies.iter().enumerate() {
        let area = prob.instance().item(b.item).shape_cd().area() as f64;
        if force[i] <= max_force * 0.04 || epoch < last[i] + 3 { continue; }
        let load = force[i]/area.sqrt().max(1.);
        active.push((i,load));
    }
    if active.is_empty() { return 0; }
    active.sort_unstable_by(|a,b| b.1.total_cmp(&a.1));
    let Some(mut grid) = Grid::new(prob) else { return 0 };
    for b in bodies.iter() {
        if Instant::now() >= deadline { return 0; }
        grid.add(&prob.instance().item(b.item).shape_cd().transform_clone(&pose(b).compose()));
    }
    let mut moved = 0;
    let limit = 1 + (peak * 0.7).min(4.) as usize;
    let max_relax = if epoch % 3 == 0 { 4 } else { 2 };
    for depth in 0..=max_relax {
        if depth > 0 { grid.erode(); }
        let mut blocked = vec![false; prob.instance().items.len()];
        for &(i,_) in &active {
            if Instant::now() >= deadline || moved >= limit { break; }
            let b = &mut bodies[i];
            if blocked[b.item] { continue; }
            let item = prob.instance().item(b.item);
            let mut masks = cache[b.item].for_grid(item, &grid);
            let Some(dt) = grid.best(&mut masks, deadline) else {
                blocked[b.item] = true;
                continue;
            };
            let shape = item.shape_cd().transform_clone(&dt.compose());
            grid.add(&shape);
            b.move_to(&shape, dt);
            last[i] = epoch;
            moved += 1;
        }
        if moved > 0 || Instant::now() >= deadline { break; }
    }
    moved
}

/// Reinsert a loaded body in a pocket currently occupied by smaller
/// pieces. Only eject fillers whose bounding boxes meet the new pose.
/// Reuse the vacated region for them. No bodies move until all have
/// proposals. The regular contact loop must resolve any penetrations.
fn exchange(
    prob: &SPProblem, bodies: &mut [Body], force: &[f64], cache: &[Templates],
    epoch: usize, deadline: Instant,
) -> Option<usize> {
    let item = |b: &Body| prob.instance().item(b.item);
    let area = |b: &Body| item(b).shape_cd().area() as f64;
    let largest = bodies.iter().map(area).fold(0.,f64::max);
    let mut order: Vec<_> = bodies.iter().enumerate().filter_map(|(i,b)| {
        let a = area(b);
        (a < 0.50 * largest && a > 0.03 * largest && force[i] > 0.01)
            .then_some((i,force[i]/a.sqrt()))
    }).collect();
    order.sort_by(|a,b| b.1.total_cmp(&a.1));
    let mut tried = vec![false;cache.len()];
    let mut attempts = 0;
    for (idx,_) in order {
        let b = &bodies[idx];
        if tried[b.item] { continue; }
        if attempts == 4 || Instant::now() >= deadline { return None; }
        attempts += 1;
        tried[b.item] = true;
        let cutoff = area(b)*if epoch%2==0 { 0.52 } else { 0.80 };
        let mut grid = Grid::new(prob)?;
        for v in bodies.iter() {
            if area(v) < cutoff { continue; }
            grid.add(&item(v).shape_cd().transform_clone(&pose(v).compose()));
        }
        for _ in 0..2 { grid.erode(); }
        let mut masks = cache[b.item].for_grid(item(b), &grid);
        let Some(dt) = grid.best(&mut masks,deadline) else { continue };
        let trial = item(b).shape_cd().transform_clone(&dt.compose());
        let bb = trial.bbox();
        let mut loose = Vec::new();
        let mut grid = Grid::new(prob)?;
        for (i,v) in bodies.iter().enumerate() {
            if i==idx { continue; }
            let [l,d,r,u] = v.bounds;
            if area(v) < cutoff && l < bb.x_max as f64 && r > bb.x_min as f64
                && d < bb.y_max as f64 && u > bb.y_min as f64
            {
                loose.push(i);
            } else {
                grid.add(&item(v).shape_cd().transform_clone(&pose(v).compose()));
            }
        }
        if loose.is_empty() || loose.len()>18 { continue; }
        grid.add(&trial);
        grid.erode();
        grid.erode();
        loose.sort_by(|&i,&j| area(&bodies[j]).total_cmp(&area(&bodies[i])));
        let mut moves = vec![(idx,dt,trial)];
        for &i in &loose {
            let v = &bodies[i];
            let mut masks = cache[v.item].for_grid(item(v), &grid);
            let Some(alt) = grid.best(&mut masks,deadline) else { break };
            let sh = item(v).shape_cd().transform_clone(&alt.compose());
            grid.add(&sh);
            moves.push((i,alt,sh));
        }
        if moves.len() != 1+loose.len() { continue; }
        log::info!("[UNLOCK] exchanged item {} against {} fillers",b.item,loose.len());
        for (i,t,s) in moves {
            bodies[i].move_to(&s,t);
        }
        return Some(1+loose.len());
    }
    None
}

/// A stalled displacement sometimes has several plausible destinations.
/// Rank the induced blocker sets before committing any motion. All other
/// copies remain fixed, including the proposed target during repacking.
fn release_bay(
    prob: &SPProblem, bodies: &mut [Body], force: &[f64], cache: &[Templates],
    epoch: usize, deadline: Instant,
) -> Option<usize> {
    let item = |i: usize| prob.instance().item(bodies[i].item);
    let area = |i| item(i).shape_cd().area();
    let mut order: Vec<_> = (0..bodies.len()).filter(|&i| force[i] > 0.).collect();
    let load = |i: usize| force[i] / f64::from(area(i)).sqrt().max(1.);
    order.sort_by(|&a,&b| load(b).total_cmp(&load(a)));
    let shapes: Vec<_> = bodies.iter().enumerate().map(|(i,b)|
        item(i).shape_cd().transform_clone(&pose(b).compose())
    ).collect();
    let mut used = Vec::new();
    for idx in order {
        let kind = bodies[idx].item;
        if used.contains(&kind) { continue; }
        if used.len() >= 4 || Instant::now()>=deadline { return None; }
        used.push(kind);
        let threshold = area(idx) * 0.81;
        let mut fixed = Grid::new(prob)?;
        let mut soft = Grid::new(prob)?;
        for (i,shape) in shapes.iter().enumerate() {
            if area(i) < threshold { soft.add(shape); } else { fixed.add(shape); }
        }
        fixed.erode();
        let masks = cache[kind].for_grid(item(idx), &fixed);
        let mut proposals = Vec::new();
        for dt in fixed.openings(&soft, &masks, epoch, deadline) {
            if Instant::now()>=deadline { return None; }
            let trial = item(idx).shape_cd().transform_clone(&dt.compose());
            let mut covered = Grid::new(prob)?;
            covered.add(&trial);
            let b = trial.bbox();
            let mut blockers = Vec::new();
            let mut price = 0.;
            for (i,shape) in shapes.iter().enumerate() {
                if area(i) >= threshold { continue; }
                let a = shape.bbox();
                if a.x_min < b.x_max && a.x_max > b.x_min
                    && a.y_min < b.y_max && a.y_max > b.y_min && covered.intersects(shape)
                {
                    blockers.push(i);
                    price += area(i) + 0.06 * area(idx);
                }
            }
            if blockers.len() <= 12 {
                proposals.push((price,blockers,dt,trial));
            }
        }
        proposals.sort_by(|a,b|a.0.total_cmp(&b.0));
        for (_,mut blockers,dt,trial) in proposals.into_iter().take(4) {
            if Instant::now()>=deadline { return None; }
            let mut grid = Grid::new(prob)?;
            for (j,shape) in shapes.iter().enumerate() {
                if j!=idx && !blockers.contains(&j) { grid.add(shape); }
            }
            grid.erode();
            grid.add(&trial);
            blockers.sort_by(|&a,&b| area(b).total_cmp(&area(a)));
            let mut moves = vec![(idx,dt,trial)];
            for &j in &blockers {
                let mut variants = cache[bodies[j].item].for_grid(item(j), &grid);
                let Some(dt) = grid.best(&mut variants,deadline) else { break; };
                let shape = item(j).shape_cd().transform_clone(&dt.compose());
                grid.add(&shape);
                moves.push((j,dt,shape));
            }
            if moves.len()!=1+blockers.len() { continue; }
            for (j,dt,shape) in moves { bodies[j].move_to(&shape,dt); }
            log::info!("[POCKET] changed type {kind}, released {} blockers",blockers.len());
            return Some(blockers.len()+1);
        }
    }
    None
}

pub fn unlock(sep: &Separator, target: f32, deadline: Instant, fine: &mut Outline) -> Option<SPSolution> {
    unlock_with_finish(sep, target, deadline, deadline, fine)
}

/// Allow a nearly feasible cut its own brief outline pass even if
/// the moving-wall search reached its local cap. Both are bounded by
/// the parent search deadline.
pub fn unlock_with_finish(
    sep: &Separator, target: f32, deadline: Instant, finish: Instant, fine: &mut Outline,
) -> Option<SPSolution> {
    let t = Instant::now();
    let mut prob = SPProblem::new(sep.prob.instance().clone()).ok()?;
    prob.change_strip_width(target).ok()?;
    let cb = prob.layout().container().outer_cd().bbox();
    let goal = cb.x_max as f64 - 0.02;
    let mut bounds = [cb.x_min as f64, cb.y_min as f64,
        sep.prob.layout().container().outer_cd().bbox().x_max as f64, cb.y_max as f64];
    let mut bodies = strip_bodies(sep);
    let n = bodies.len();
    let mut rows = Vec::new();
    let mut tail = Vec::new();
    let mut motions = vec![[0.;3]; n+1];
    let mut force = vec![0.; n+1];
    let mut last = vec![0; n];
    let cache: Vec<Templates> = prob.instance().items.iter().map(|_| Templates::default()).collect();
    let mut best = f64::INFINITY;
    let mut peak = f64::INFINITY;
    let mut previous = f64::INFINITY;
    let mut checkpoint = Vec::new();
    let mut moved = 0;
    let mut stall = 0;
    let mut steps = 0;
    let mut epoch = 3;
    let mut answer = None;
    let mut checked = false;
    // Allow pressure to settle before transferring it down the next
    // contact chain. Retire a jammed stage only after real relocations.
    let mut progress = true;
    let mut generation = 0;
    let mut exchanges = 0;
    let mut misses = 0;
    let mut reference = f64::INFINITY;
    let mut interval = 0;
    while Instant::now() < deadline && epoch <= 60 {
        if bounds[2] <= goal + 1e-5 && !checkpoint.is_empty() && peak < 0.65
            && deadline.saturating_duration_since(Instant::now()).as_secs_f64() < 0.22
        { break; }
        let cut = if progress {
            progress = false;
            best = f64::INFINITY;
            previous = f64::INFINITY;
            checkpoint.clear();
            stall = 0;
            misses = 0;
            reference = f64::INFINITY;
            interval = 0;
            generation += 1;
            (bounds[2]-goal).clamp(0.,16.)
        } else { 0. };
        bounds[2] -= cut;
        contacts(sep,&bodies,bounds,0.,if cut > 0. { 12. } else { 4.5 },&mut rows,&mut tail);
        let worst = rows.iter().map(|r| r.rhs).fold(0.,f64::max);
        if cut == 0. && bounds[2] > goal + 1e-5 && worst < 0.30 {
            log::info!("[UNLOCK] stage {generation} at {:.1} remaining {:.1} worst={worst:.3}",bounds[2],bounds[2]-goal);
            progress = true;
            continue;
        }
        if !worst.is_finite() || worst > 60. { break; }
        // A residual measured from the positive contact buffer can
        // already be feasible in the inflated model. Rebuild and check
        // all rigid poses at the actual target before another sweep.
        if cut == 0. && worst < PAD && bounds[2] <= goal + 1e-5 {
            answer = verify(&prob,&bodies,deadline);
            if answer.is_some() || worst < 0.031 { break; }
        }
        if cut == 0. && steps % 10 == 0 {
            let energy: f64 = rows.iter().map(|r| r.rhs.max(0.).powi(2)).sum();
            if energy < best {
                best = energy;
                peak = worst;
                checkpoint = save(&bodies);
                stall = 0;
            } else { stall += 1; }
            // A fixed-wall jam remains expensive even after several
            // transfers. Compare the best residual over whole intervals:
            // moving one piece can temporarily raise the current energy.
            interval += 1;
            if interval == 10 {
                if best > 0.8 * reference && peak > 0.30 {
                    log::info!("[UNLOCK] persistent contacts at {peak:.3}, energy {reference:.3} -> {best:.3}");
                    break;
                }
                interval = 0;
                reference = best;
            }
            // Near the last wall, test the original input before
            // another relocation disrupts an already adequate pose.
            if !checked && bounds[2] <= goal+1e-5 && peak <= 0.26 && energy >= previous * 0.88 {
                checked = true;
                let end = deadline.min(Instant::now()+std::time::Duration::from_millis(180));
                fine.retry(&prob,&bodies,&checkpoint,peak,end);
                if fine.best_piece_count() >= n { break; }
            }
            if energy >= previous * 0.88 {
                if let Some(r) = rows.iter().max_by(|a,b| a.rhs.total_cmp(&b.rhs)) {
                    let item = |i| bodies.get(i).map_or(999, |x: &Body| x.item);
                    log::info!("[LOAD] gap {:.1} loss {energy:.2} depth {worst:.3} pair {} {}",
                        bounds[2]-goal,item(r.a),item(r.b));
                }
                if stall > 1 && energy > best * 1.12 {
                    restore(&prob,&mut bodies,&checkpoint);
                }
                let mut count = 0;
                // When simple transfers no longer lower the pressure,
                // an ejection can free a piece too large for any hole.
                if exchanges < 3 && (misses >= 2 || stall >= 5
                    || interval >= 5 && peak > 0.30 && best > 0.82*reference)
                {
                    exchanges += 1;
                    // Repeating the leftmost opening can evict the
                    // same set. Compare induced release sets across
                    // the strip before exhausting the last exchange.
                    let reroute = if exchanges == 3 {
                        release_bay(&prob, &mut bodies, &force, &cache, epoch, deadline)
                    } else { None };
                    if let Some(changed) = reroute.or_else(||
                        exchange(&prob,&mut bodies,&force,&cache,epoch,deadline))
                    {
                        count = changed;
                        stall = 0;
                        interval = 0;
                        reference = f64::INFINITY;
                    }
                }
                if count == 0 {
                    count = release(&prob,&mut bodies,&force,&mut last,epoch,worst,&cache,deadline);
                }
                epoch += 1;
                moved += count;
                if epoch <= 6 || epoch % 8 == 0 {
                    log::info!("[UNLOCK] epoch {epoch} E={energy:.2} peak={worst:.3} best={best:.2} moved={count}");
                }
                if count > 0 { misses = 0; } else { misses += 1; }
                if stall >= 12 || misses >= 5 { break; }
                if stall > 1 && energy > best * 1.12 && count == 0 {
                    previous = best;
                    steps += 1;
                    continue;
                }
                if count > 0 {
                    previous = f64::INFINITY;
                    steps += 1;
                    continue;
                }
            }
            previous = energy;
        }
        let push = |b: &Body| -cut * (b.center[0]-bounds[0]) / (bounds[2]+cut-bounds[0]);
        for (v,b) in motions.iter_mut().zip(&bodies) {
            *v = [push(b),0.,0.];
        }
        let soft = if cut > 0. { 0. } else { (0.045*worst).min(0.078) };
        project_contacts(&mut rows,&mut motions,soft,if worst < 0.4 { 100 } else { 52 });
        force.fill(0.);
        for r in &rows {
            force[r.a] += r.lambda * r.rhs.max(0.);
            force[r.b] += r.lambda * r.rhs.max(0.);
        }
        for (b, &[dx,dy,turn]) in bodies.iter_mut().zip(&motions) {
            let x = push(b);
            let dist = (dx-x).abs().max(dy.abs()) + 1.6*turn.abs();
            if !dist.is_finite() { return None; }
            let rate = (5.0/dist.max(1e-12)).min(1.);
            b.advance([x+rate*(dx-x),rate*dy,rate*turn]);
        }
        steps += 1;
    }
    if answer.is_none() && bounds[2] <= goal + 1e-5 && !checkpoint.is_empty() && peak < 0.65 {
        let until = finish.min(deadline + std::time::Duration::from_millis(480));
        fine.retry(&prob,&bodies,&checkpoint,peak,until);
    }
    if super::BATCH_PROPOSALS && answer.is_none() && fine.best_piece_count() < n && !checkpoint.is_empty()
        && peak <= 2.5 && bounds[2] - goal <= 20.
        && deadline.saturating_duration_since(Instant::now()).as_secs_f64() > 4.
        && crate::BEST_N.load(std::sync::atomic::Ordering::SeqCst) > 0
    {
        use rand::RngExt;
        let excess = (bounds[2] - goal).max(0.) as f32;
        // Preserve the CPU stream if the device is busy or the attempt fails.
        let seed = sep.rng.clone().random();
        fine.batch_repair(&prob, &bodies, &checkpoint, excess, deadline, seed);
    }
    log::info!("[UNLOCK] {:.1} -> {target:.1} ok={} moved={moved} steps={steps} E={best:.3} peak={peak:.4} {:.3}s",
        sep.prob.strip_width(), answer.is_some(), t.elapsed().as_secs_f64());
    answer
}
