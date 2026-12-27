//! Compress a feasible strip by projecting small rigid motions onto contact constraints.
//! Linearize again after each move. The linear constraints are only a search heuristic:
//! commit a result only after rebuilding and checking the collision tracker.

mod convex;
mod outline;
pub(crate) use outline::gpu::{Device, reserve};
pub(crate) use outline::Outline;
mod unlock;
pub use unlock::{unlock, unlock_with_finish};

// Keep the zero-gap order search on its original CPU schedule. The CPU
// batch proposals complement fixed sheets. Both builds can request CUDA.
pub(crate) const BATCH_PROPOSALS: bool = cfg!(any(iu_cuda, feature = "train-gap-1mm"));

use jagua_rs::entities::PItemKey;
use jagua_rs::geometry::DTransformation;
use jagua_rs::probs::spp::entities::SPPlacement;
use sparrow::optimizer::separator::Separator;
use std::time::Instant;

type Point = [f64; 2];
type Motion = [f64; 3];
const PAD: f64 = 0.04;

struct Body {
    key: PItemKey,
    item: usize,
    center: Point,
    origin: Point,
    angle: f64,
    inv_radius: f64,
    pts: Vec<Point>,
    parts: Vec<convex::Part>,
    bounds: [f64; 4],
}

impl Body {
    fn move_to(&mut self, shape: &jagua_rs::geometry::primitives::SPolygon, dt: DTransformation) {
        let (x, y) = dt.translation();
        let c = shape.centroid();
        let bb = shape.bbox();
        self.angle = dt.rotation() as f64;
        self.origin = [x as f64, y as f64];
        self.center = [c.0 as f64, c.1 as f64];
        self.pts = shape.vertices().iter().map(|p| [p.0 as f64, p.1 as f64]).collect();
        for part in &mut self.parts {
            part.refresh(&self.pts);
        }
        self.bounds = [bb.x_min as f64, bb.y_min as f64, bb.x_max as f64, bb.y_max as f64];
    }

    // Derivative of the motion of point p along normal u with respect to
    // (dx, dy, radius * dtheta). Scaling keeps rotations comparable to translations.
    fn jacobian(&self, p: Point, u: Point) -> Motion {
        let [x,y] = self.center;
        [u[0],u[1],self.inv_radius*((p[0]-x)*u[1] - (p[1]-y)*u[0])]
    }

    fn advance(&mut self, v: Motion) {
        let da = (v[2] * self.inv_radius).clamp(-0.12,0.12);
        let (s,c) = da.sin_cos();
        let [x,y] = self.center;
        let [nx,ny] = [x+v[0],y+v[1]];
        let transform = |[px,py]: Point| [nx+c*(px-x)-s*(py-y), ny+s*(px-x)+c*(py-y)];
        self.origin = transform(self.origin);
        self.center = [nx,ny];
        self.angle += da;
        let mut bb = [f64::INFINITY,f64::INFINITY,f64::NEG_INFINITY,f64::NEG_INFINITY];
        for p in &mut self.pts {
            *p=transform(*p);
            bb[0]=bb[0].min(p[0]);
            bb[1]=bb[1].min(p[1]);
            bb[2]=bb[2].max(p[0]);
            bb[3]=bb[3].max(p[1]);
        }
        self.bounds=bb;
        for part in &mut self.parts {
            part.refresh(&self.pts);
        }
    }
}

fn dot(a: Motion,b: Motion) -> f64 {
    a[0]*b[0]+a[1]*b[1]+a[2]*b[2]
}

/// Constraint ja · v[a] + jb · v[b] >= rhs. Slot n represents the right wall.
/// A fixed wall has a zero Jacobian in that slot.
struct Contact {
    a: usize,
    b: usize,
    ja: Motion,
    jb: Motion,
    rhs: f64,
    step: f64,
    lambda: f64,
}
impl Contact {
    fn new(a:usize,b:usize,ja:Motion,jb:Motion,gap:f64)->Self{
        Self{a,b,ja,jb,rhs:PAD-gap,step:1.55/(dot(ja,ja)+dot(jb,jb)),lambda:0.0}
    }

    fn project(&mut self, v: &mut [Motion], compliance: f64) {
        let residual = self.rhs - dot(self.ja, v[self.a]) - dot(self.jb, v[self.b])
            - compliance * self.lambda;
        if residual<=0.0 && self.lambda==0.0{return}
        let delta=(residual*self.step).max(-self.lambda);
        self.lambda+=delta;
        for k in 0..3 {
            v[self.a][k]+=delta*self.ja[k];
            v[self.b][k]+=delta*self.jb[k];
        }
    }
}

/// Revisit all neighbors regularly. Between full passes, spend the sweeps
/// on active and nearly active constraints, in the original traversal order.
fn project_contacts(rows: &mut [Contact], v: &mut [Motion], compliance: f64, sweeps: usize) {
    let mut active = Vec::with_capacity(rows.len() / 2);
    for sweep in 0..sweeps {
        if sweep < 6 || sweep + 3 >= sweeps {
            for r in &mut *rows {
                r.project(v, compliance);
            }
        } else if (sweep - 6) % 10 == 0 {
            active.clear();
            for (i, r) in rows.iter_mut().enumerate() {
                r.project(v, compliance);
                if r.lambda > 0.0 || r.rhs + 0.15 >= dot(r.ja, v[r.a]) + dot(r.jb, v[r.b]) {
                    active.push(i);
                }
            }
        } else {
            for &i in &active {
                rows[i].project(v, compliance);
            }
        }
    }
}

/// Signed distance to a polygon boundary and outward normal. The sign from
/// ray crossing also lets the next projection repair small penetrations.
fn nearest([x,y]: Point, poly:&[Point], range:f64) -> Option<(f64,Point)> {
    let mut d2=range*range;
    let mut diff=[0.0;2];
    let mut inside=false;
    let [mut ax,mut ay]=*poly.last()?;
    let mut fallback=[0.0;2];
    for &[bx,by] in poly {
        let (dx,dy)=(bx-ax,by-ay);
        if (ay>y)!=(by>y) && x<ax+(y-ay)*dx/dy {inside=!inside;}
        let len2=dx*dx+dy*dy;
        if len2>0.0 {
            let t=(((x-ax)*dx+(y-ay)*dy)/len2).clamp(0.0,1.0);
            let (ex,ey)=(x-ax-t*dx,y-ay-t*dy);
            let r2=ex*ex+ey*ey;
            if r2<d2 {
                d2=r2;
                diff=[ex,ey];
                fallback=[dy,-dx];
            }
        }
        ax=bx;
        ay=by;
    }
    if d2>=range*range {return None}
    if d2<1e-16 {
        let norm=fallback[0].hypot(fallback[1]);
        return Some((0.0,[fallback[0]/norm,fallback[1]/norm]))
    }
    let d=if inside {-d2.sqrt()} else {d2.sqrt()};
    Some((d,[diff[0]/d,diff[1]/d]))
}

fn add_contacts(pieces:&[Body],i:usize,j:usize,range:f64,rows:&mut Vec<Contact>) {
    let (a,b)=(&pieces[i],&pieces[j]);
    let [l,t,r,bot]=b.bounds;
    for &p in &a.pts {
        if p[0]<l-range || p[0]>r+range || p[1]<t-range || p[1]>bot+range {continue}
        if let Some((d,u))=nearest(p,&b.pts,range) {
            // The two points differ along u, so they have the same moment arm.
            rows.push(Contact::new(i,j,a.jacobian(p,u),b.jacobian(p,[-u[0],-u[1]]),d));
        }
    }
}

fn contacts(
    sep: &Separator, pieces: &[Body], bounds: [f64; 4], wall_scale: f64, range: f64,
    rows: &mut Vec<Contact>, tail: &mut Vec<Contact>,
) {
    rows.clear();
    let n = pieces.len();
    let mut order: Vec<_> = (0..n).collect();
    order.sort_unstable_by(|&a, &b| pieces[a].bounds[0].total_cmp(&pieces[b].bounds[0]));
    let scan = |indices: std::ops::Range<usize>, rows: &mut Vec<Contact>| {
        for k in indices {
            let i = order[k];
            let a = &pieces[i];
            let [left, bottom, right, top] = bounds;
            for &p in &a.pts {
                for (d, u, w) in [
                    (p[0] - left, [1., 0.], 0.),
                    (p[1] - bottom, [0., 1.], 0.),
                    (right - p[0], [-1., 0.], wall_scale),
                    (top - p[1], [0., -1.], 0.),
                ] {
                    if d < range {
                        rows.push(Contact::new(i, n, a.jacobian(p, u), [w, 0., 0.], d));
                    }
                }
            }
            for &j in &order[k + 1..] {
                let bb = pieces[j].bounds;
                if bb[0] > a.bounds[2] + range { break; }
                if bb[1] > a.bounds[3] + range || bb[3] < a.bounds[1] - range { continue; }
                if !a.parts.is_empty() && !pieces[j].parts.is_empty() {
                    convex::add(pieces, i, j, range, rows);
                } else {
                    add_contacts(pieces, i, j, range, rows);
                    add_contacts(pieces, j, i, range, rows);
                }
            }
        }
    };
    // Both halves read a single frozen layout. Concatenate in sweep order
    // so that the linearized solver receives the same constraints serially.
    if let Some(pool) = &sep.thread_pool
        && pool.current_num_threads() > 1 && n >= 128
    {
        tail.clear();
        pool.scope(|scope| {
            scope.spawn(|_| scan(n / 2..n, tail));
            scan(0..n / 2, rows);
        });
        rows.append(tail);
    } else {
        scan(0..n, rows);
    }
}

/// The largest loaded contacts often run through a small piece wedged
/// between two long seams. Try relocating such pieces to unused holes.
/// Keep their old footprints occupied in the grid to prevent a trivial return.
fn relieve(
    sep: &Separator, bodies: &mut [Body], rows: &[Contact], target: f32, deadline: Instant,
) -> usize {
    use crate::raster::{Grid, Mask};
    use jagua_rs::geometry::geo_traits::Transformable;
    use jagua_rs::probs::spp::entities::SPProblem;

    let Ok(mut prob) = SPProblem::new(sep.prob.instance().clone()) else { return 0 };
    if prob.change_strip_width(target).is_err() {
        return 0;
    }
    // Fill the occupancy grid directly, keeping the actual
    // layout and its collision index intact during relocation.
    let Some(mut grid) = Grid::new(&prob) else { return 0 };
    for b in bodies.iter() {
        let dt = DTransformation::new(b.angle as f32, (b.origin[0] as f32, b.origin[1] as f32));
        grid.add(&prob.instance().item(b.item).shape_cd().transform_clone(&dt.compose()));
    }
    let mut force = vec![0.0; bodies.len() + 1];
    for r in rows {
        force[r.a] += r.lambda;
        force[r.b] += r.lambda;
    }
    let mut order = Vec::new();
    for (i, b) in bodies.iter().enumerate() {
        let area = prob.instance().item(b.item).shape_cd().area() as f64;
        if force[i] > 0.1 && area < 7000.0 {
            order.push((i, force[i] / area.sqrt()));
        }
    }
    order.sort_unstable_by(|a, b| b.1.total_cmp(&a.1));
    let mut blocked = vec![false; prob.instance().items.len()];
    let mut moved = 0;
    for (i, _) in order {
        let b = &mut bodies[i];
        if Instant::now() >= deadline || moved == 10 {
            break;
        }
        if blocked[b.item] {
            continue;
        }
        let item = prob.instance().item(b.item);
        let mut masks = Mask::rotations(item, &grid);
        let Some(dt) = grid.best(&mut masks, deadline) else {
            blocked[b.item] = true;
            continue;
        };
        let shape = item.shape_cd().transform_clone(&dt.compose());
        grid.add(&shape);
        b.move_to(&shape,dt);
        moved += 1;
    }
    moved
}

/// A stalled cut identifies a blocking pair. Expand only along loaded
/// contacts, leaving the rest fixed during this repacking attempt.
/// Inspired by the failure-localized neighborhoods of GeoNest
/// (arXiv:2609.38863). The regular projections still verify the fit.
fn release_group(
    sep: &Separator, bodies: &mut [Body], rows: &[Contact], target: f32, deadline: Instant,
) -> Option<usize> {
    use crate::raster::{Grid, Mask};
    use jagua_rs::geometry::geo_traits::Transformable;
    use jagua_rs::probs::spp::entities::SPProblem;

    let n = bodies.len();
    let seed = rows.iter().filter(|r| r.rhs > 0.03)
        .max_by(|a,b| a.rhs.total_cmp(&b.rhs))?;
    let mut hops = vec![usize::MAX; n+1];
    hops[seed.a] = 0;
    if seed.b < n { hops[seed.b] = 0; }
    let mut force = vec![0.; n+1];
    for r in rows {
        force[r.a] += r.lambda;
        force[r.b] += r.lambda;
    }
    for depth in 0..3 {
        for r in rows.iter().filter(|r| r.b < n && r.lambda > 0.05) {
            if hops[r.a] == depth { hops[r.b] = hops[r.b].min(depth+1); }
            if hops[r.b] == depth { hops[r.a] = hops[r.a].min(depth+1); }
        }
    }
    let instance = sep.prob.instance();
    let mut chosen: Vec<_> = (0..n).filter_map(|i| {
        let area = instance.item(bodies[i].item).shape_cd().area();
        (hops[i] <= 3 && area < 14000. && force[i] > 0.1).then_some((i, area))
    }).collect();
    chosen.sort_by(|a,b| hops[a.0].cmp(&hops[b.0]).then_with(|| force[b.0].total_cmp(&force[a.0])));
    chosen.truncate(7);
    if chosen.is_empty() || Instant::now() >= deadline { return None; }
    let mut free = vec![false;n];
    for &(i,_) in &chosen { free[i] = true; }
    let mut prob = SPProblem::new(instance.clone()).ok()?;
    prob.change_strip_width(target).ok()?;
    let mut grid = Grid::new(&prob)?;
    for (i,b) in bodies.iter().enumerate() {
        if free[i] { continue; }
        let dt = DTransformation::new(b.angle as f32, (b.origin[0] as f32, b.origin[1] as f32));
        grid.add(&instance.item(b.item).shape_cd().transform_clone(&dt.compose()));
    }
    chosen.sort_by(|a,b| b.1.total_cmp(&a.1));
    let mut moves = Vec::with_capacity(chosen.len());
    for (i,_) in chosen {
        if Instant::now() >= deadline { return None; }
        let item = instance.item(bodies[i].item);
        let mut masks = Mask::rotations(item, &grid);
        let dt = grid.best_fitted(&mut masks, deadline, 0.02, 0.75)?;
        let shape = item.shape_cd().transform_clone(&dt.compose());
        grid.add(&shape);
        moves.push((i,dt,shape));
    }
    // The group commits as a unit so no quantity can disappear
    // when a later member has no insertion or the budget runs out.
    let count = moves.len();
    for (i,dt,shape) in moves {
        bodies[i].move_to(&shape,dt);
    }
    log::info!("[CONTACT] released {count} blockers");
    Some(count)
}

pub fn squeeze(sep: &mut Separator, target: f32, deadline: Instant) -> bool {
    project_strip(sep, target, deadline, Pass::Direct, None)
}

/// Relocation is more useful on the new seam after a successful cut.
pub fn settle_seam(sep: &mut Separator, target: f32, deadline: Instant, fine: &mut Outline) -> bool {
    project_strip(sep, target, deadline, Pass::Seam, Some(fine))
}

/// Use only for standalone candidates that will be discarded on failure.
/// Keep every projection step when separation may continue from this state.
pub fn probe(sep: &mut Separator, target: f32, deadline: Instant) -> bool {
    project_strip(sep, target, deadline, Pass::Probe, None)
}

/// Continue a blocked row with a sequence of small contractions.
/// Keep the original feasible layout unless the entire row fits.
pub fn advance_wall(sep: &mut Separator, target: f32, deadline: Instant) -> bool {
    project_strip(sep, target, deadline, Pass::Gradual, None)
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum Pass { Direct, Seam, Probe, Gradual }

fn strip_bodies(sep: &Separator) -> Vec<Body> {
    let partitions: Vec<_> = sep.prob.instance().items.iter().map(|(item, _)| {
        let p: Vec<_> = item.shape_cd().vertices().iter().map(|p| [p.0 as f64, p.1 as f64]).collect();
        convex::partition(&p)
    }).collect();
    sep.prob.layout().placed_items().iter().map(|(key,pi)|{
        let shape=pi.shape();
        let c=shape.centroid();
        let dt=pi.d_transf();
        let p=dt.translation();
        let bb=shape.bbox();
        let pts: Vec<_> = shape.vertices().iter().map(|v|[v.0 as f64,v.1 as f64]).collect();
        let parts = partitions[pi.item().idx()].iter().map(|ids| convex::Part::new(ids, &pts)).collect();
        Body{key,item:pi.item().idx(),center:[c.0 as f64,c.1 as f64],origin:[p.0 as f64,p.1 as f64],angle:dt.rotation() as f64,
        inv_radius:1.0/(0.35*shape.diameter() as f64).max(1.0),
        pts, parts,
        bounds:[bb.x_min as f64,bb.y_min as f64,bb.x_max as f64,bb.y_max as f64]}
    }).collect()
}

fn project_strip(
    sep: &mut Separator, target: f32, deadline: Instant, pass: Pass, fine: Option<&mut Outline>,
) -> bool {
    let seam = pass == Pass::Seam;
    let probe = pass == Pass::Probe;
    let gradual = pass == Pass::Gradual;
    let t0=Instant::now();
    let before=sep.prob.strip_width();
    let cb=sep.prob.layout().container().outer_cd().bbox();
    let offset=before as f64-cb.x_max as f64;
    let mut right=cb.x_max as f64;
    let goal = target as f64 - offset - 0.02;
    let mut bodies = strip_bodies(sep);
    let n=bodies.len();
    // An unfinished separator cut can already be at the requested
    // width. In that case just resolve the residual contacts.
    if n == 0 || before < target { return false; }
    let mut rows=Vec::new();
    let mut tail = Vec::new();
    let mut v=vec![[0.;3];n+1];
    // Drive every center towards the target with an affine contraction.
    // Keep the new boundary fixed during each projection. Accepting a strip
    // just short of the goal leaves very little room for later rearrangements.
    let mut steps = 0;
    let mut residual = 0.0;
    let mut moved = 0;
    let mut last_load = f64::INFINITY;
    let mut window_best = f64::INFINITY;
    // A seam that has nearly settled can still have a long chain
    // of submillimeter penetrations. Keep projecting as long as
    // the peak residual falls across each additional block.
    let max_steps = if gradual { 680 } else if seam { 640 } else { 208 };
    let mut local_attempt = false;
    let mut last_clear = 0;
    for step in 0..max_steps {
        if gradual {
            if Instant::now() >= deadline || step - last_clear >= 150 { break; }
            if step > last_clear + 15 && (step - last_clear) % 20 == 0 {
                let intermediate = target + (right - goal) as f32;
                let changed = relieve(sep, &mut bodies, &rows, intermediate, deadline);
                let changed = if changed == 0 && step - last_clear == 40 && residual > 0.10 {
                    release_group(sep, &mut bodies, &rows, intermediate, deadline).unwrap_or(0)
                } else { changed };
                if changed == 0 && step - last_clear > 60 && residual > 1.0 { break; }
                moved += changed;
            }
        } else if step == 352 && residual > 0.18 {
            break;
        } else if step >= 208 && (step - 208) % 32 == 0 {
            if residual > 0.5 || residual > 0.96 * last_load { break; }
            last_load = residual;
        }
        // Removing one obstruction can transfer the load to a different
        // chain. Recompute forces before choosing another set to relocate.
        if !gradual && matches!(step, 48 | 86 | 114 | 144 | 176) {
            // A short contraction can leave one highly loaded obstruction.
            // Give it a chance to move, then demand progressively smaller
            // residuals before another expensive search for empty pockets.
            let limit = match step {
                48 if before < 1.017 * target => 5.0,
                48 => 4.0,
                86 if seam && before < 1.02 * target => 3.6,
                114 if seam && before < 1.02 * target => 2.9,
                144 if seam && before < 1.02 * target => 2.1,
                176 if seam && before < 1.02 * target => 1.4,
                86 | 114 if before < 1.017 * target => 2.5,
                86 | 114 => 1.25,
                _ => 0.8,
            };
            if !(0.03..=limit).contains(&residual) || Instant::now() >= deadline
                || (step > 48 && residual > last_load * 0.97)
            {
                break;
            }
            last_load = residual;
            let changed = relieve(sep, &mut bodies, &rows, target, deadline);
            let tail_limit = if seam { 1.1 } else { 0.65 };
            let changed = if changed == 0 && (moved == 0 || residual > tail_limit) {
                if !seam || local_attempt || before > 1.01 * target { break; }
                local_attempt = true;
                let Some(count) = release_group(sep, &mut bodies, &rows, target, deadline)
                    else { break };
                count
            } else { changed };
            moved += changed;
        }
        if Instant::now() >= deadline {
            if gradual { break; }
            return false;
        }
        // Fix the wall while the contact chain settles. As a result a
        // short local squeeze cannot turn into a deep affine overlap.
        let stride = if !gradual { 30.0 } else if step == last_clear { 10.0 } else { 0.0 };
        let shrink = (right - goal).clamp(0.0, stride);
        right = (right - shrink).max(goal);
        let range = if shrink > 0.0 { 14.0 } else { 5.0 };
        contacts(sep, &bodies, [cb.x_min as f64, cb.y_min as f64, right, cb.y_max as f64],
            0.0, range, &mut rows, &mut tail);
        residual = rows.iter().map(|r| r.rhs).fold(0.0, f64::max);
        if shrink == 0.0 && residual < 0.03 {
            if !gradual { break; }
            if right <= goal { break; }
            last_clear = step + 1;
            continue;
        }
        // Once the wall is stationary, a deep penetration that barely
        // changes over a block of sweeps is unlikely to reach the first
        // relocation threshold. Abandon just this trial layout.
        if shrink == 0.0 && (12..48).contains(&step) && step % 6 == 0 {
            if probe && residual > 8.0 && residual >= window_best * 0.89 {
                log::info!("[CONTACT] stalled probe at step {step}, error={residual:.3}");
                return false;
            }
            // Direct fits still pass through the normal tracker and
            // rollback. A deep plateau halfway to the first relocation
            // rarely reaches its clearance threshold in the next block.
            let deep = if step < 24 { 12.0 } else { 8.0 };
            if !gradual && !probe && step >= 18 && residual > deep && residual >= window_best * 0.92 {
                break;
            }
            window_best = window_best.min(residual);
        }
        for (b, m) in bodies.iter().zip(&mut v) {
            *m = [-shrink * b.center[0] / (right + shrink), 0., 0.];
        }
        // A compressed cluster can have incompatible linearized constraints.
        // Limit contact forces while the residual is large and return to hard
        // projections once the pressure has been redistributed.
        let compliance = if gradual && shrink == 0.0 {
            (residual * 0.045_f64).min(0.085)
        } else if shrink == 0.0 && residual > 1.8 { 0.085 } else { 0.0 };
        project_contacts(&mut rows, &mut v, compliance, if shrink == 0.0 { 120 } else { 65 });
        // A wedged piece cannot follow an arbitrarily large linearized step.
        // Limit its correction locally, while still applying the affine motion.
        let limit = if shrink > 0.0 { 7.5 } else { 2.5 };
        if residual > 50.0 {
            return false;
        }
        for (body, &[dx, dy, turn]) in bodies.iter_mut().zip(&v) {
            let affine = -shrink * body.center[0] / (right + shrink);
            let rel = dx - affine;
            let excursion = rel.abs().max(dy.abs()) + 1.5 * turn.abs();
            if !excursion.is_finite() {
                return false;
            }
            let alpha = (limit / excursion.max(1e-12)).min(1.0);
            let omega = 0.055 / body.inv_radius;
            body.advance([affine + alpha * rel, alpha * dy, (turn * alpha).clamp(-omega, omega)]);
        }
        steps += 1;
    }
    let width = target;
    if gradual {
        log::info!("[CONTACT] gradual {before:.1} gap={:.2} steps={steps} moved={moved}", right - goal);
    }
    if right > goal + 1e-6 || Instant::now() >= deadline { return false; }
    let saved=sep.prob.save();
    for b in &bodies {
        sep.prob.remove_item(b.key);
        let d_transf=DTransformation::new(b.angle.rem_euclid(std::f64::consts::TAU) as f32,(b.origin[0] as f32,b.origin[1] as f32));
        sep.prob.place_item(SPPlacement{item_idx:b.item,d_transf});
    }
    let resized = sep.change_strip_width(width, Some(f32::MAX)).is_ok();
    // At the end of a rebuilt seam, clear any remaining tracker
    // conflicts before giving up a converged rigid projection. A short
    // local search suffices for isolated edge crossings and thin pieces.
    let converged = ((gradual || seam) && residual < 0.40)
        || (probe && before == target && residual < 0.031);
    if converged && resized && sep.ct.get_total_loss() > 0.0
        && Instant::now() < deadline
    {
        use sparrow::util::{listener::DummySolListener, terminator::BasicTerminator};
        let count = sep.prob.layout().placed_items().keys()
            .filter(|&k| sep.ct.get_loss(k) > 0.0)
            .take(13).count();
        if count <= 12 {
            let initial = sep.ct.get_total_loss();
            let end = deadline.min(Instant::now() + std::time::Duration::from_millis(540));
            let term = BasicTerminator { timeout: Some(end.into()) };
            sep.separate(&term, &mut DummySolListener);
            log::info!("[CONTACT] seam repair {count} conflicts {initial:.2} -> {:.2}",
                sep.ct.get_total_loss());
        }
    }
    let ok = resized && sep.ct.get_total_loss() == 0.0;
    log::info!("[CONTACT] {before:.1} -> {width:.1} ok={ok} steps={steps} moved={moved} error={residual:.4} {:.3}s",t0.elapsed().as_secs_f64());
    if !ok {
        if residual < 0.65 && Instant::now() < deadline && let Some(fine) = fine {
            fine.retry(&sep.prob,&bodies,&unlock::save(&bodies),residual,deadline);
        }
        let _=sep.change_strip_width(before,Some(f32::MAX));
        sep.rollback(&saved,None);
    }
    ok
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn signed_vertex_distance() {
        let p=[[0.,0.],[5.,0.],[5.,3.],[0.,3.]];
        assert_eq!(nearest([1.,-0.25],&p,2.),Some((0.25,[0.,-1.])));
        assert_eq!(nearest([1.,0.25],&p,2.),Some((-0.25,[0.,-1.])));
        assert_eq!(nearest([0.,1.],&p,2.),Some((0.,[-1.,0.])));
        assert_eq!(nearest([12.,1.],&p,2.),None);
    }

    #[test]
    fn translation_projection_shares_motion() {
        let mut contact=Contact::new(0,1,[1.,0.,0.],[-1.,0.,0.],PAD-2.);
        let mut v=[[0.;3];2];
        for _ in 0..50 {contact.project(&mut v, 0.)}
        assert!((v[0][0]-1.).abs()<1e-9 && (v[1][0]+1.).abs()<1e-9)
    }
}
