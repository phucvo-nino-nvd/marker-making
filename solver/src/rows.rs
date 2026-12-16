//! Seed long strips with rows of identical pieces alternating by a half-turn.
//! For each type choose the angle and relative shifts by minimizing the pitch
//! of a periodic stack. The final finite rows are checked against the entire skyline.
use jagua_rs::geometry::DTransformation;
use jagua_rs::geometry::geo_traits::Transformable;
use jagua_rs::geometry::primitives::{Point, SPolygon};
use jagua_rs::probs::spp::entities::{SPPlacement, SPProblem};
use std::sync::Arc;
use std::time::Instant;

const CELL: f32 = 1.25;
const PAD: f32 = 0.02;

// Compute the min/max of y over each x slab, with the two coordinates
// exchanged in the contour representation.
struct Profile {
    angle: f32,
    origin: [f32; 2],
    lo: Vec<f32>,
    hi: Vec<f32>,
    height: f32,
}

impl Profile {
    fn new(angle: f32, points: &[Point], rows: usize) -> Option<Self> {
        let min_x = points.iter().map(|p| p.0).reduce(f32::min)? - PAD;
        let min_y = points.iter().map(|p| p.1).reduce(f32::min)? - PAD;
        let max_y = points.iter().map(|p| p.1).reduce(f32::max)? + PAD;
        let len = ((max_y - min_y) / CELL).ceil() as usize;
        if len == 0 || len > rows {
            return None;
        }
        let mut lo = vec![f32::INFINITY; len];
        let mut hi = vec![f32::NEG_INFINITY; len];
        let mut prev = *points.last()?;
        for &p in points {
            let (a, b) = if prev.1 <= p.1 { (prev, p) } else { (p, prev) };
            let first = ((a.1 - min_y - PAD) / CELL) as usize;
            let last = ((b.1 - min_y + PAD) / CELL) as usize;
            for r in first..=last.min(len - 1) {
                let y = min_y + r as f32 * CELL;
                let at = |v: f32| {
                    let t = ((v - a.1) / (b.1 - a.1)).clamp(0.0, 1.0);
                    a.0 + (b.0 - a.0) * t
                };
                let (x, z) = if b.1 == a.1 {
                    (a.0, b.0)
                } else {
                    (at(y - PAD), at(y + CELL + PAD))
                };
                lo[r] = lo[r].min(x.min(z) - min_x - PAD);
                hi[r] = hi[r].max(x.max(z) - min_x + PAD);
            }
            prev = p;
        }
        if lo.iter().zip(&hi).any(|(l, h)| l > h) {
            return None;
        }
        let height = hi.iter().copied().reduce(f32::max)?;
        Some(Self { angle, origin: [min_x, min_y], lo, hi, height })
    }


    /// Minimum rise for a periodic row placed at dx relative to this one.
    fn best_step(&self, next: &Self, pitch: usize) -> (usize, f32) {
        let w = self.hi.len();
        let mut best = (0, f32::INFINITY);
        let mut repeated = self.hi[..pitch].to_vec();
        for (j, &h) in self.hi[pitch..].iter().enumerate() {
            repeated[j % pitch] = repeated[j % pitch].max(h);
        }
        for j in 0..w {
            repeated.push(repeated[j]);
        }
        for dx in 0..pitch {
            let mut y = f32::NEG_INFINITY;
            for (&a, &b) in repeated[dx..dx+w].iter().zip(&next.lo) {
                y = y.max(a - b);
                if y >= best.1 {
                    break;
                }
            }
            if y < best.1 {
                best = (dx, y);
            }
        }
        best
    }
}

struct Pattern {
    idx: usize,
    profiles: [Profile; 2],
    pitch: usize,
    shifts: [usize; 2],
    density: f32,
    area: f32,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Sampling {
    Standard,
    Tight,
    Fine,
    Finite,
    Aligned,
    Sequence,
    Balanced,
    Layers,
}

fn pattern(
    shape: &SPolygon, idx: usize, width: usize, count: usize, mode: Sampling,
) -> Option<Pattern> {
    let max_width = width.min(1100);
    let tight = mode != Sampling::Standard;
    let refine = !matches!(mode, Sampling::Standard | Sampling::Tight);
    let mut best = None;
    let mut best_score = 0.0;
    for base in [0.0, std::f32::consts::FRAC_PI_2] {
        let (steps, step_deg) = if refine { (60, 0.25) } else { (6, 2.0) };
        for i in -steps..=steps {
            let angle = base + (step_deg * i as f32).to_radians();
            let make = |theta: f32| {
                let dt = DTransformation::new(theta, (0., 0.)).compose();
                let poly = shape.transform_clone(&dt);
                if poly.bbox().width() < poly.bbox().height() * 0.76 {
                    return None;
                }
                let v: Vec<_> = poly.vertices().iter().map(|p| Point(p.1, p.0)).collect();
                // The horizontal span at equal y bounds how closely identical
                // copies can repeat. Inclined ends can share bounding boxes.
                if !tight {
                    let profile = Profile::new(theta, &v, max_width)?;
                    let span = profile.hi.len();
                    return Some((profile, span));
                }
                let across = Profile::new(theta, poly.vertices(), 1600)?;
                let span = across.hi.iter().zip(&across.lo)
                    .map(|(h, l)| h - l).reduce(f32::max)?;
                Some((Profile::new(theta, &v, max_width)?, (span / CELL).ceil() as usize))
            };
            let Some((a, pa)) = make(angle) else { continue };
            let Some((b, pb)) = make(angle + std::f32::consts::PI) else { continue };
            if a.hi.len() != b.hi.len() {
                continue;
            }
            let pitch = pa.max(pb).clamp(1, a.hi.len());
            let (sx, sy) = a.best_step(&b, pitch);
            let (tx, ty) = b.best_step(&a, pitch);
            let d = 2.0 * shape.area() / ((sy + ty) * CELL * pitch as f32);
            // Infinite periodic density ignores the protruding ends of a
            // short stack. Amortize these ends over the expected row count.
            let score = if mode == Sampling::Layers {
                // A finite stack pays for all end clearances. Evaluate the
                // actual number of interfaces needed at this orientation,
                // including the more frequent seam of an even stack.
                let full = 1 + (width - a.hi.len()) / pitch;
                let layers = count.div_ceil(full);
                let pairs = (layers - 1) / 2;
                let odd_seam = if layers % 2 == 0 { sy.min(ty) } else { 0.0 };
                let stack = a.height.max(b.height) + pairs as f32 * (sy + ty) + odd_seam;
                let nominal = count.div_ceil(layers);
                let end = a.hi.len() - pitch;
                let span = (nominal * pitch + end) as f32 * CELL;
                shape.area() * count as f32 / (stack * span)
            } else if matches!(mode, Sampling::Finite | Sampling::Aligned | Sampling::Sequence | Sampling::Balanced) {
                let rows = (count as f32 * pitch as f32 / width as f32).max(1.0);
                let rise = (sy + ty) * 0.5;
                let extra = (a.height.max(b.height) - rise).max(0.0);
                d * rise / (rise + 0.75 * extra / rows)
            } else {
                d
            };
            if score > best_score {
                best_score = score;
                let (profiles, shifts) = if mode == Sampling::Layers && ty < sy {
                    ([b, a], [tx, sx])
                } else {
                    ([a, b], [sx, tx])
                };
                best = Some(Pattern { idx, pitch, profiles, shifts, density: d, area: shape.area() });
            }
        }
    }
    best
}

#[derive(Clone, Copy, PartialEq)]
struct Row {
    kind: usize,
    face: usize,
    x: usize,
    y: f32,
    count: usize,
}

#[derive(Clone)]
struct Stack {
    front: Vec<f32>,
    rows: Vec<Row>,
    area: f32,
    left_loss: f32,
}

impl Stack {
    fn new(width: usize) -> Self {
        Self { front: vec![0.0; width], rows: Vec::new(), area: 0.0, left_loss: 0.0 }
    }

    fn extend(&mut self, kinds: &[Pattern], counts: &[usize], height: f32, kind: usize, group: bool, balanced: bool) {
        let width = self.front.len();
        let front = &mut self.front;
        let rows = &mut self.rows;
        let p = &kinds[kind];
        let pitch = p.pitch;
        let span = p.profiles[0].lo.len();
        let mut left = counts[p.idx];
        if span > width || left < width / pitch / 2 { return; }
        let full = 1 + (width - span) / pitch;
        let limit = if balanced {
            // Avoid a short tail of large panels that cannot form another
            // full row. Leave an open lane instead of a jagged right edge.
            if left <= full || left % full == 0 { return; }
            let equal = left.div_ceil(left.div_ceil(full));
            if equal == full || 3 * equal * pitch < 2 * width { return; }
            equal
        } else {
            full
        };
        let capacity = |x: usize| limit.min((width - x).saturating_sub(span - pitch) / pitch);
        let mut best = f32::INFINITY;
        let mut start = (0, 0);
        for face in 0..2 {
            let mask = &p.profiles[face];
            for offset in (0..pitch).step_by((pitch / 16).max(1)) {
                let copies = capacity(offset).min(left);
                if copies == 0 { continue; }
                let mut y = 0.0_f32;
                for col in front[offset..].windows(span).step_by(pitch).take(copies) {
                    for (&h,&lo) in col.iter().zip(&mask.lo) {
                        y = y.max(h-lo);
                    }
                }
                // Consider the empty left margin of ALL rows in the group.
                // Starting flush is not always best when the next stagger
                // leaves almost a whole piece of empty space.
                let mut score = y + 0.04 * offset as f32 * CELL;
                if group {
                    let mut x = offset;
                    let mut f = face;
                    let mut margin = 0;
                    let mut rem = left;
                    let mut n = 0;
                    while rem > 0 {
                        let count = rem.min(capacity(x));
                        if count < 2 || 3 * count * pitch < 2 * width { break; }
                        margin += x;
                        n += count;
                        rem -= count;
                        x = (x + p.shifts[f]) % pitch;
                        f ^= 1;
                    }
                    let gap = margin as f32 * mask.height / width as f32;
                    let benefit = n as f32 * p.area / (width as f32 * CELL);
                    score = y + 0.49 * gap - 0.12 * benefit;
                }
                if score < best {
                    best = score;
                    start = (face,offset);
                }
            }
        }
        let (mut face, mut x) = start;
        while left > 0 {
            let mask = &p.profiles[face];
            let count = capacity(x).min(left);
            if count < 2 || count * pitch * 3 < width * 2 { break; }
            let mut y = 0.0_f32;
            for col in front[x..].windows(span).step_by(pitch).take(count) {
                for (&h, &lo) in col.iter().zip(&mask.lo) {
                    y = y.max(h-lo);
                }
            }
            if y + mask.height > height { break; }
            for j in 0..count {
                let col = &mut front[x+j*pitch..][..span];
                for (h, &hi) in col.iter_mut().zip(&mask.hi) {
                    *h = h.max(y + hi);
                }
            }
            rows.push(Row { kind, face, x, y, count });
            self.area += count as f32 * p.area;
            self.left_loss += x as f32 * CELL * mask.height;
            left -= count;
            x = (x + p.shifts[face]) % pitch;
            face ^= 1;
        }
    }

    // Prefer dense starts, allowing the sampler to fill incomplete rows.
    fn score(&self) -> f32 {
        self.area - 0.64 * self.front.iter().sum::<f32>() * CELL - 0.30 * self.left_loss
    }
}

fn plan(kinds: &[Pattern], counts: &[usize], width: usize, height: f32, order: &[usize], group: bool) -> (f32, Vec<Row>) {
    let mut stack = Stack::new(width);
    for &kind in order {
        stack.extend(kinds, counts, height, kind, group, false);
    }
    (stack.score(), stack.rows)
}

/// Search group order from the skyline left by each partial stack.
/// Keep competing continuations with different upper seams.
fn sequences(
    kinds: &[Pattern], counts: &[usize], width: usize, height: f32, deadline: Instant,
    options: &mut Vec<(f32, Vec<Row>)>, allow_balanced: bool,
) {
    let mut beam = vec![Stack::new(width)];
    for _ in 0..kinds.len() {
        let mut next = Vec::new();
        for stack in &beam {
            if Instant::now() >= deadline { return; }
            for kind in 0..kinds.len() {
                if stack.rows.iter().any(|r| r.kind == kind) { continue; }
                for balanced in [false, true] {
                    if balanced && !allow_balanced { break; }
                    let mut grown = stack.clone();
                    grown.extend(kinds, counts, height, kind, true, balanced);
                    if grown.rows.len() == stack.rows.len() { continue; }
                    next.push((grown.score(), kind, grown));
                }
            }
        }
        if next.is_empty() { break; }
        next.sort_by(|a, b| b.0.total_cmp(&a.0));
        beam.clear();
        let mut per_top = vec![0; kinds.len()];
        for (score, kind, stack) in next {
            if per_top[kind] >= 3 { continue; }
            per_top[kind] += 1;
            if score > 0.0 && !options.iter().any(|(_, r)| *r == stack.rows) {
                options.push((score, stack.rows.clone()));
            }
            beam.push(stack);
            if beam.len() == 8 { break; }
        }
    }
}

/// Precompute the periodic packings once for all candidate lengths.
pub struct Catalog {
    geometry: Arc<Geometry>,
    options: Vec<(f32, Vec<Row>)>,
}

struct Geometry {
    kinds: Vec<Pattern>,
    counts: Vec<usize>,
    width: usize,
    height: f32,
    ideal: f32,
}

#[derive(Default)]
pub struct Tried(Vec<Vec<Row>>);

impl Catalog {
    pub fn len(&self) -> usize {
        self.options.len()
    }

    pub fn record(&self, rank: usize, tried: &mut Tried) {
        tried.0.push(self.options[rank - 1].1.clone());
    }

    /// Reshape an already competitive stack. Each group is periodic
    /// internally. Its shoulder can move, flip or exchange order with
    /// another group. Recompute every affected height against the skyline.
    pub fn reshape(&self, rank: usize, rng: &mut impl rand::Rng) -> Option<Self> {
        use rand::RngExt;
        let Geometry { kinds, counts, width, height, .. } = self.geometry.as_ref();
        let source = &self.options.get(rank.saturating_sub(1))?.1;
        let mut groups: Vec<_> = source.chunk_by(|a,b| a.kind == b.kind).collect();
        if groups.is_empty() { return None; }
        let group = rng.random_range(0..groups.len());
        let mode = rng.random_range(0..5);
        let pitch = kinds[groups[group][0].kind].pitch;
        let step = pitch as i32;
        let end = source.iter().map(|r| {
            let p = &kinds[r.kind];
            r.x + (r.count - 1) * p.pitch + p.profiles[r.face].lo.len()
        }).max()?;
        let span = if mode < 2 {
            end.saturating_add_signed(rng.random_range(-step..=step) as isize)
                .clamp(1, *width)
        } else { *width };
        if mode == 4 {
            let other = rng.random_range(0..groups.len());
            groups.swap(group, other);
        }
        let mut left = counts.clone();
        let mut stack = Stack::new(span);
        for (g, rows) in groups.into_iter().enumerate() {
            let r0 = rows[0];
            let p = &kinds[r0.kind];
            let mut face = r0.face;
            let mut x = r0.x;
            if g == group && mode != 0 {
                if mode == 3 { face ^= 1; }
                x = rng.random_range(0..p.pitch);
            }
            for row in rows {
                let mask = &p.profiles[face];
                let w = mask.lo.len();
                if x + w > span { break; }
                let capacity = 1 + (span - x - w) / p.pitch;
                let limit = if mode < 2 { capacity } else { row.count.min(capacity) };
                let count = limit.min(left[p.idx]);
                if count == 0 { break; }
                let mut y = 0.0_f32;
                for col in stack.front[x..].windows(w).step_by(p.pitch).take(count) {
                    for (&h, &lo) in col.iter().zip(&mask.lo) {
                        y = y.max(h - lo);
                    }
                }
                if y + mask.height > *height { break; }
                for j in 0..count {
                    let col = &mut stack.front[x + j * p.pitch..][..w];
                    for (h, &hi) in col.iter_mut().zip(&mask.hi) {
                        *h = h.max(y + hi);
                    }
                }
                stack.rows.push(Row { kind: r0.kind, face, x, y, count });
                left[p.idx] -= count;
                x = (x + p.shifts[face]) % p.pitch;
                face ^= 1;
            }
        }
        if stack.rows == *source || stack.rows.is_empty() { return None; }
        Some(Self { geometry: self.geometry.clone(), options: vec![(0.0, stack.rows)] })
    }

    /// Finite, aligned and sequence passes use identical rotated profiles.
    /// Only the choice of starting phase and group order changes.
    pub fn reorder(&self, mode: Sampling, deadline: Instant, tried: &Tried, limit: usize) -> Option<Self> {
        debug_assert!(matches!(mode, Sampling::Aligned | Sampling::Sequence | Sampling::Balanced));
        let mut catalog = enumerate(self.geometry.clone(), mode, deadline)?;
        // Each fill starts from the same random stream. Identical rows
        // with these same profiles have already produced the same layout.
        catalog.options.truncate(limit);
        catalog.options.retain(|(_, rows)| !tried.0.contains(rows));
        Some(catalog)
    }
}

pub fn catalog(
    prob: &SPProblem, counts: &[usize], goal: f32, mode: Sampling, deadline: Instant, parallel: bool,
) -> Option<Catalog> {
    let cb = prob.layout().container().outer_cd().bbox();
    let width = (goal / CELL) as usize;
    if !(10..=12000).contains(&width) {
        return None;
    }
    let area = |i| prob.instance().item(i).shape_cd().area();
    let biggest = (0..counts.len()).map(area).reduce(f32::max)?;
    let mut jobs = Vec::new();
    for (i, &count) in counts.iter().enumerate() {
        if Instant::now() >= deadline { return None; }
        // The repeated copies of a medium panel can fill an entire
        // band. Include them in the finite and balanced rows instead
        // of leaving that band to independent bottom-left placements.
        let repeated = mode == Sampling::Finite
            && area(i) * count as f32 > 0.065 * goal * cb.height()
            // Keep small shapes available to fill pockets between
            // the rows of larger panels.
            && area(i) >= 0.18 * biggest;
        if (area(i) >= 0.24 * biggest || repeated) && count >= 5 {
            jobs.push((i, prob.instance().item(i).shape_cd().as_ref(), count));
        }
    }
    // Each type has its own angular sweep. Combine both halves in the
    // original item order so accumulation and ranking are unchanged.
    let compute = |tasks: &[(usize, &SPolygon, usize)]| {
        let mut ready = Vec::new();
        for &(idx, shape, count) in tasks {
            if Instant::now() >= deadline { return None; }
            if let Some(p) = pattern(shape, idx, width, count, mode)
                && p.density >= 0.80
            {
                ready.push(p);
            }
        }
        Some(ready)
    };
    let mut kinds = if parallel && jobs.len() > 1 {
        let (a, b) = jobs.split_at(jobs.len() / 2);
        std::thread::scope(|scope| {
            let worker = std::thread::Builder::new().spawn_scoped(scope, || compute(b));
            let mut head = compute(a)?;
            let tail = match worker {
                Ok(w) => w.join().expect("row profile computation failed")?,
                Err(_) => compute(b)?,
            };
            head.extend(tail);
            Some(head)
        })?
    } else { compute(&jobs)? };
    let total: f32 = kinds.iter().map(|p| counts[p.idx] as f32 * p.area / p.density).sum();
    kinds.sort_unstable_by(|a,b| b.area.total_cmp(&a.area));
    let ideal = total / (cb.height() * CELL);
    enumerate(Arc::new(Geometry {
        kinds, counts: counts.to_vec(), width, height: cb.height() - 2.0 * PAD, ideal,
    }), mode, deadline)
}

fn enumerate(geometry: Arc<Geometry>, mode: Sampling, deadline: Instant) -> Option<Catalog> {
    let Geometry { kinds, counts, width, height, ideal } = geometry.as_ref();
    let (width, height, ideal) = (*width, *height, *ideal);
    let mut options: Vec<(f32, Vec<Row>)> = Vec::new();
    let mut orders = vec![(0..kinds.len()).collect::<Vec<_>>(), (0..kinds.len()).rev().collect()];
    if mode == Sampling::Aligned {
        // Quantities and repeat widths also affect how two groups meet.
        for metric in 0..3 {
            let mut order = orders[0].clone();
            let value = |i: usize| match metric {
                0 => kinds[i].area * counts[kinds[i].idx] as f32,
                1 => kinds[i].pitch as f32,
                _ => kinds[i].density,
            };
            order.sort_by(|&i,&j| value(j).total_cmp(&value(i)));
            for _ in 0..2 {
                if !orders.contains(&order) { orders.push(order.clone()); }
                order.reverse();
            }
        }
    }
    for step in 0..12 {
        if Instant::now() >= deadline { return None; }
        let w = ((ideal * (0.85 + 0.04 * step as f32)) as usize).min(width);
        if matches!(mode, Sampling::Sequence | Sampling::Balanced | Sampling::Layers) {
            sequences(kinds, counts, w, height, deadline, &mut options, mode == Sampling::Balanced);
            if w == width { break; }
            continue;
        }
        for order in &orders {
            let (score, plan) = plan(kinds, counts, w, height, order, mode == Sampling::Aligned);
            if score > 0.0 && !options.iter().any(|(_, r)| *r == plan) {
                options.push((score, plan));
            }
        }
    }
    options.sort_by(|a, b| b.0.total_cmp(&a.0));
    log::info!("[ROW] {mode:?} catalog, {} kinds, {} plans", kinds.len(), options.len());
    Some(Catalog { geometry, options })
}

pub fn build(
    prob: &mut SPProblem, counts: &mut [usize], catalog: &Catalog, rank: usize,
) -> Option<()> {
    let cb = prob.layout().container().outer_cd().bbox();
    let (_, rows) = catalog.options.get(rank)?;
    let mut used = 0.0;
    for r in rows {
        let p = &catalog.geometry.kinds[r.kind];
        let mask = &p.profiles[r.face];
        let y = cb.y_min + PAD + r.y - mask.origin[0];
        for j in 0..r.count {
            let x = cb.x_min + PAD + (r.x + j * p.pitch) as f32 * CELL - mask.origin[1];
            prob.place_item(SPPlacement {
                item_idx: p.idx,
                d_transf: DTransformation::new(mask.angle, (x,y)),
            });
        }
        counts[p.idx] -= r.count;
        used += p.area * r.count as f32;
    }
    let valid = prob.layout().is_collision_free();
    log::info!("[ROW] {} rows, area={used:.0} valid={valid}", rows.len());
    valid.then_some(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn sequence_keeps_distinct_seams_and_respects_height() {
        let panel = |idx| {
            let face = || Profile {
                angle: 0., origin: [0.; 2], lo: vec![0.; 2], hi: vec![3.; 2], height: 3.,
            };
            Pattern {
                idx, profiles: [face(), face()], pitch: 2, shifts: [0, 0],
                density: 1., area: 6. * CELL,
            }
        };
        let kinds = [panel(0), panel(1), panel(2)];
        let mut options = Vec::new();
        let deadline = Instant::now() + std::time::Duration::from_secs(1);
        sequences(&kinds, &[4; 3], 8, 6., deadline, &mut options, true);
        let pairs: Vec<_> = options.iter().filter(|(_, rows)| rows.len() == 2).collect();
        assert_eq!(pairs.len(), 6);
        assert!(options.iter().all(|(_, rows)| {
            rows.len() <= 2 && rows.iter().all(|row| row.count == 4 && row.y <= 3.)
        }));
        assert!(pairs.iter().all(|(_, rows)| rows[0].kind != rows[1].kind));

        let mut even = Stack::new(10);
        even.extend(&kinds, &[8; 3], 6., 0, true, true);
        assert_eq!(even.rows.iter().map(|r| r.count).collect::<Vec<_>>(), [4, 4]);
    }

    #[test]
    fn periodic_step_matches_opposite_slopes() {
        let a = Profile { angle: 0., origin: [0.;2], lo: vec![0.,0.,0.], hi: vec![4.,3.,2.], height: 4. };
        let b = Profile { angle: 0., origin: [0.;2], lo: vec![1.,0.,2.], hi: vec![5.,5.,5.], height: 5. };
        assert_eq!(a.best_step(&b, 3), (1, 2.));
    }
}
