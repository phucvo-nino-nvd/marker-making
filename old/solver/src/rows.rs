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
#[derive(Clone)]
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
        debug_assert_eq!(w, next.lo.len());
        let mut repeated = Vec::with_capacity(pitch + w);
        repeated.extend_from_slice(&self.hi[..pitch]);
        for (j, &h) in self.hi[pitch..].iter().enumerate() {
            repeated[j % pitch] = repeated[j % pitch].max(h);
        }

        // The highest slab in one period and the lowest slab above
        // give two lower bounds on the maximum at any relative shift.
        let mut top = 0;
        let mut bottom = 0;
        for j in 1..pitch {
            if repeated[j] > repeated[top] { top = j; }
            if next.lo[j] < next.lo[bottom] { bottom = j; }
        }
        for j in 0..w {
            repeated.push(repeated[j]);
        }

        let mut best = (0, f32::INFINITY);
        for dx in 0..pitch {
            let j = if top >= dx { top - dx } else { top + pitch - dx };
            if repeated[top] - next.lo[j] >= best.1
                || repeated[dx + bottom] - next.lo[bottom] >= best.1
            {
                continue;
            }
            let y = rise(&repeated[dx..dx + w], &next.lo);
            if y < best.1 {
                best = (dx, y);
            }
        }
        best
    }
}

/// Maximum separation required by a pair of aligned profiles. Independent
/// lanes let the compiler vectorize the scan without relaxed floating point.
#[inline]
fn rise(hi: &[f32], lo: &[f32]) -> f32 {
    debug_assert_eq!(hi.len(), lo.len());
    let (high, rem) = hi.as_chunks::<8>();
    let (low, tail) = lo.as_chunks::<8>();
    let mut peaks = [f32::NEG_INFINITY; 8];
    for (a, b) in high.iter().zip(low) {
        for k in 0..8 {
            let d = a[k] - b[k];
            if d > peaks[k] { peaks[k] = d; }
        }
    }
    let mut y = peaks.into_iter().reduce(f32::max).unwrap();
    for (&a, &b) in rem.iter().zip(tail) {
        y = y.max(a - b);
    }
    y
}

/// One period may also contain two opposite pieces *in the same row*.
/// Store the second pose relative to the bottom-left of the cell,
/// independently of the first piece's reference point.
#[derive(Clone, Copy)]
struct Mate {
    idx: usize,
    angle: f32,
    offset: [f32; 2],
}

fn horizontal_pitch(a: &Profile, b: &Profile) -> usize {
    offset_pitch(a, b, 0)
}

/// The second face starts dy slabs above the first. Compare only
/// overlapping slabs. The reverse seam has the opposite displacement.
fn offset_pitch(a: &Profile, b: &Profile, dy: isize) -> usize {
    let first = a.hi.iter().skip(dy.max(0) as usize);
    let second = b.lo.iter().skip((-dy).max(0) as usize);
    let span = first.zip(second)
        .map(|(&hi,&lo)| hi-lo)
        .fold(0.0, f32::max);
    (span / CELL).ceil().max(1.) as usize
}

fn joined_profile(a: &Profile, b: &Profile, shift: usize, u: f32, v: f32) -> Profile {
    let width = a.lo.len().max(shift + b.lo.len());
    let mut lo = vec![f32::INFINITY; width];
    let mut hi = vec![f32::NEG_INFINITY; width];
    for (p, dx, base) in [(a,0,u), (b,shift,v)] {
        for i in 0..p.lo.len() {
            lo[dx+i] = lo[dx+i].min(base + p.lo[i]);
            hi[dx+i] = hi[dx+i].max(base + p.hi[i]);
        }
    }
    Profile {
        angle: a.angle, origin: [a.origin[0]-u, a.origin[1]],
        lo, hi, height: (u + a.height).max(v + b.height),
    }
}

/// Relative offset and minimum rise of B over repeated copies of
/// A, including neighbors on either side. Unlike best_step the two
/// contours need not have equal length or occupy the whole period.
fn interface(a: &Profile, b: &Profile, pitch: usize) -> (usize,f32) {
    let mut edge = vec![f32::NEG_INFINITY; pitch];
    for (j,&h) in a.hi.iter().enumerate() {
        edge[j%pitch] = edge[j%pitch].max(h);
    }
    for j in 0..b.lo.len() { edge.push(edge[j]); }
    let mut best = (0,f32::INFINITY);
    for start in 0..pitch.min(a.hi.len()) {
        let mut y = 0.0f32;
        for (&h,&lo) in edge[start..].iter().zip(&b.lo) {
            y = y.max(h-lo);
            if y >= best.1 { break; }
        }
        if y < best.1 { best = (start,y); }
    }
    best
}

/// Link different part types only if the common pitch permits a
/// competitive two-row cell. Penalize the exposed end of finite runs.
fn linked_cell(
    a: &Pattern, b: &Pattern, width: usize, copies: usize,
) -> Option<(f32, Pattern)> {
    let pitch = a.pitch.max(b.pitch);
    if pitch*4 > width || pitch*100 > a.pitch.min(b.pitch)*115
        || copies*pitch*3 < width*2 { return None; }
    let area = a.area + b.area;
    let independent = area / (a.area/a.density+b.area/b.density);
    let mut best: Option<(f32,Pattern)> = None;
    for first in &a.profiles {
        for second in &b.profiles {
            let (dx,base) = interface(first,second,pitch);
            let both = joined_profile(first,second,dx,0.,base);
            if both.hi.len() > width || both.hi.len() < pitch { continue; }
            let (shift,rise) = both.best_step(&both,pitch);
            if rise <= 0. { continue; }
            let density = area / (rise*pitch as f32*CELL);
            if density < 0.80 || density < 0.93*independent { continue; }
            // Count the first interface explicitly. It is the only
            // one paid when each participant has just one complete row.
            let full = 1 + (width-both.hi.len()) / pitch;
            let repeats = (copies as f32 / full as f32).max(1.);
            let cost = rise + (both.height-rise).max(0.)/repeats;
            let end = (both.hi.len()-pitch) as f32 / width as f32;
            let quality = area/(pitch as f32*CELL*cost) - 0.3*end;
            let merit = quality - independent;
            if best.as_ref().is_none_or(|prev| merit > prev.0) {
                let mate = Mate { idx: b.idx, angle:second.angle, offset:[
                    dx as f32 * CELL - second.origin[1], base - second.origin[0],
                ] };
                best = Some((merit,Pattern {
                    idx:a.idx, pitch, area, profiles:[both.clone(),both], density,
                    shifts:[shift;2], mate:Some(mate),
                }));
            }
        }
    }
    best
}

fn coupled_pattern(
    shape: &SPolygon, idx: usize, width: usize, count: usize,
    single: Option<Pattern>, deadline: Instant,
) -> Option<Pattern> {
    let mut best = single;
    let mut staggered = 0_isize;
    let value = |p: &Pattern| {
        let copies = if p.mate.is_some() { count / 2 } else { count };
        let rise = p.area / (p.density * CELL * p.pitch as f32);
        let rows = (copies as f32 * p.pitch as f32 / width as f32).max(1.0);
        let excess = (p.profiles[0].height - rise).max(0.);
        p.density * rise / (rise + 0.75 * excess / rows)
    };
    let mut score = best.as_ref().map_or(0.0, value);
    for base in [0., std::f32::consts::FRAC_PI_2] {
        for i in -30..=30 {
            if Instant::now() >= deadline { return None; }
            let angle = base + (i as f32 * 0.5).to_radians();
            let make = |theta: f32| {
                let shape = shape.transform_clone(&DTransformation::new(theta, (0.,0.)).compose());
                let bb = shape.bbox();
                if bb.width() < bb.height() * 0.65 { return None; }
                let across = Profile::new(theta,shape.vertices(),1600)?;
                let coords: Vec<_> = shape.vertices().iter().map(|p| Point(p.1,p.0)).collect();
                Some((Profile::new(theta,&coords,width.min(1100))?,across))
            };
            let Some((a,aw)) = make(angle) else { continue };
            let Some((b,bw)) = make(angle + std::f32::consts::PI) else { continue };
            if a.lo.len() != b.lo.len() || aw.lo.len() != bw.lo.len() { continue; }
            let ab = horizontal_pitch(&aw, &bw);
            let ba = horizontal_pitch(&bw, &aw);
            let lower = horizontal_pitch(&aw,&aw).max(horizontal_pitch(&bw,&bw));
            // Keep the level pair and at most one staggered pair per
            // angle. A shorter period has to pay for both exposed ends.
            let mut best_dy = (0_isize,ab,ba);
            let mut cost = (ab + ba).max(lower) as f32;
            let h = aw.hi.len() as isize;
            let delta = (h / 32).max(1);
            for r in 1..=6 {
                for d in [r * delta, -r * delta] {
                    if d.abs() * 4 > h { continue; }
                    let f = offset_pitch(&aw,&bw,d);
                    let g = offset_pitch(&bw,&aw,-d);
                    let value = (f + g).max(lower) as f32
                        * (1. + 0.35 * d.unsigned_abs() as f32 / h as f32);
                    if value + 0.5 < cost {
                        best_dy = (d,f,g);
                        cost = value;
                    }
                }
            }
            for (dy,ab,ba) in std::iter::once((0,ab,ba))
                .chain((best_dy.0 != 0).then_some(best_dy))
            {
                let pitch = (ab + ba).max(lower);
                if count/2 * pitch * 3 < width*2 || pitch > width { continue; }
                // End the finite row on the shorter of the two interfaces.
                let ay = (-dy).max(0) as f32 * CELL;
                let by = dy.max(0) as f32 * CELL;
                let (first,second,dx,u,v) = if ab <= ba { (&a,&b,ab,ay,by) } else { (&b,&a,ba,by,ay) };
                let span = dx + second.hi.len();
                if dx > first.hi.len() || pitch > span || span > width { continue; }
                let pair = joined_profile(first, second, dx, u, v);
                let (advance,rise) = pair.best_step(&pair, pitch);
                if rise <= 0. { continue; }
                let area = 2. * shape.area();
                let density = area / (rise * pitch as f32 * CELL);
                let trial = Pattern {
                    idx, pitch, profiles: [pair.clone(), pair], shifts: [advance;2],
                    density, area, mate: Some(Mate { idx, angle: second.angle, offset: [
                        dx as f32 * CELL - second.origin[1], v - second.origin[0],
                    ]}),
                };
                let quality = value(&trial);
                if quality > score * (if dy == 0 { 1. } else { 1.003 }) && density >= 0.8 {
                    score = quality;
                    best = Some(trial);
                    staggered = dy;
                }
            }
        }
    }
    if staggered != 0 {
        log::info!("[ROW] staggered pair offset {staggered} cells");
    }
    best
}

#[derive(Clone)]
struct Pattern {
    mate: Option<Mate>,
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
    Coupled,
    Linked,
    Diagonal,
    Layers,
}

/// Strongly sloping panel edges can produce dense staggered contacts
/// outside the axial sweep. Include both orientations of long edges and
/// the oblique sectors between them. Only widen the finite calculation
/// for compact panels: a long thin shape pays a large end cost on edge.
fn oblique_directions(shape: &SPolygon) -> Vec<f32> {
    let bb = shape.bbox();
    let span = bb.width().max(bb.height());
    if bb.width().min(bb.height()) < 0.47*span
        || shape.area() >= 0.92*bb.width()*bb.height()
    { return Vec::new(); }
    let points = shape.vertices();
    let mut bins = [false;720];
    for i in (0..720).step_by(4) {
        if (61..300).contains(&(i%360)) { bins[i]=true; }
    }
    let mut a = points[points.len()-1];
    for &b in points {
        let (dx,dy) = (b.0-a.0,b.1-a.1);
        if dx*dx + dy*dy >= (0.08*span).powi(2) {
            let dir = (-dy.atan2(dx)).to_degrees();
            let j = ((4.*dir).round() as i32).rem_euclid(360) as usize;
            for shift in [0,360] {
                for d in [719,0,1] {
                    bins[(j+shift+d)%720]=true;
                }
            }
        }
        a=b;
    }
    bins.into_iter().enumerate().filter_map(|(i,t)|
        t.then_some((0.25*i as f32).to_radians())).collect()
}

fn pattern(
    shape: &SPolygon, idx: usize, width: usize, count: usize, mode: Sampling,
) -> Option<Pattern> {
    let max_width = width.min(1100);
    let tight = mode != Sampling::Standard;
    let refine = !matches!(mode, Sampling::Standard | Sampling::Tight);
    let mut best = None;
    let mut best_score = 0.0;
    let (steps, step_deg) = if refine { (60, 0.25) } else { (6, 2.0) };
    let axial = [0.0, std::f32::consts::FRAC_PI_2].into_iter()
        .flat_map(|base| (-steps..=steps).map(move |i| base + (step_deg * i as f32).to_radians()));
    let extra = if mode==Sampling::Diagonal { oblique_directions(shape) } else { Vec::new() };
    for (angle,oblique) in axial.map(|a| (a,false)).chain(extra.into_iter().map(|a| (a,true))) {
        let make = |theta: f32| {
            let dt = DTransformation::new(theta, (0., 0.)).compose();
            let poly = shape.transform_clone(&dt);
            if !oblique && poly.bbox().width() < poly.bbox().height() * 0.76 {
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
            let span = rise(&across.hi, &across.lo);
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
        } else if matches!(mode, Sampling::Finite | Sampling::Aligned | Sampling::Sequence | Sampling::Balanced | Sampling::Diagonal) {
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
            best = Some(Pattern { idx, pitch, profiles, shifts, density: d, area: shape.area(), mate: None });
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
        // All offsets have the same first height on an empty floor.
        // A band can already have a nonzero frontier before its first
        // row, so the absence of rows alone is not sufficient.
        let empty = rows.is_empty() && front.iter().all(|&h| h == 0.);
        // In a paired pattern each face already contains both pieces.
        // Both copies of the profile and their phase advances coincide.
        let faces = if p.mate.is_some() { 1 } else { 2 };
        for face in 0..faces {
            let mask = &p.profiles[face];
            let floor = if empty {
                mask.lo.iter().fold(0.0_f32, |y, &lo| y.max(-lo))
            } else { 0. };
            for offset in (0..pitch).step_by((pitch / 16).max(1)) {
                let copies = capacity(offset).min(left);
                if copies == 0 { continue; }
                let mut y = floor;
                if !empty {
                    for col in front[offset..].windows(span).step_by(pitch).take(copies) {
                        y = y.max(rise(col, &mask.lo));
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
                y = y.max(rise(col, &mask.lo));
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
    /// Retain the best group orders while the main stack is reshaped.
    /// The shared profile geometry is immutable.
    pub fn shortlist(&self, limit: usize) -> Self {
        Self {
            geometry: self.geometry.clone(),
            options: self.options.iter().take(limit).cloned().collect(),
        }
    }

    pub fn len(&self) -> usize {
        self.options.len()
    }

    pub fn concentrated(&self, rank: usize, total: usize, area: f32) -> bool {
        let Some((_,rows)) = self.options.get(rank.saturating_sub(1)) else { return false; };
        let mut fixed = 0;
        let mut used = 0.;
        for r in rows {
            let pattern = &self.geometry.kinds[r.kind];
            fixed += r.count * (1 + usize::from(pattern.mate.is_some()));
            used += pattern.area * r.count as f32;
        }
        let loose = total.saturating_sub(fixed);
        let free = (area - used).max(0.);
        // At least two times the typical linear dimension, by area.
        loose > fixed && used > free && used * loose as f32 > 4. * free * fixed as f32
    }

    pub fn record(&self, rank: usize, tried: &mut Tried) {
        tried.0.push(self.options[rank - 1].1.clone());
    }

    /// Combine a prefix of the best fitted order with a competing
    /// order from this instance. Recompute every position against
    /// the new skyline, then let the ordinary filler handle leftovers.
    pub fn crossover(
        &self, rank: usize, pool: &Self, rng: &mut impl rand::Rng, tried: &mut Tried,
    ) -> Option<Self> {
        use rand::RngExt;
        if !Arc::ptr_eq(&self.geometry, &pool.geometry) || pool.options.len() < 2 {
            return None;
        }
        let Geometry { kinds, counts, width, height, .. } = self.geometry.as_ref();
        let source = &self.options.get(rank.saturating_sub(1))?.1;
        let groups: Vec<_> = source.chunk_by(|a,b| a.kind == b.kind).map(|r| r[0].kind).collect();
        if groups.len() < 2 { return None; }
        for _ in 0..4 {
            let mate = &pool.options[rng.random_range(0..pool.options.len())].1;
            let keep = rng.random_range(1..groups.len());
            let mut order = groups[..keep].to_vec();
            for i in mate.iter().map(|r| r.kind).chain(groups.iter().copied()) {
                if !order.contains(&i) { order.push(i); }
            }
            if order == groups { continue; }
            let mut stack = Stack::new(*width);
            for kind in order {
                let start = stack.rows.len();
                if rng.random_range(0..2) == 0 {
                    stack.extend(kinds, counts, *height, kind, true, true);
                }
                if stack.rows.len() == start {
                    stack.extend(kinds, counts, *height, kind, true, false);
                }
            }
            if !stack.rows.is_empty() && stack.rows != *source
                && !tried.0.contains(&stack.rows)
                && !pool.options.iter().any(|(_,r)| r == &stack.rows)
            {
                tried.0.push(stack.rows.clone());
                return Some(Self { geometry: self.geometry.clone(), options: vec![(stack.score(),stack.rows)] });
            }
        }
        None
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
                    y = y.max(rise(col, &mask.lo));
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

    /// Greedy disjoint grouping, reserving min(available A, available B)
    /// cells per pair. The original inventory still drives the final fill.
    pub fn linked(&self, deadline: Instant) -> Option<Self> {
        let Geometry { kinds, counts, width, height, ideal } = self.geometry.as_ref();
        let mut competing = Vec::new();
        for (i,a) in kinds.iter().enumerate() {
            for (j,b) in kinds.iter().enumerate() {
                if i == j || b.mate.is_some() || a.mate.is_some() { continue; }
                if Instant::now() >= deadline { return None; }
                let n = counts[a.idx].min(counts[b.idx]);
                if n*2 < counts[a.idx].max(counts[b.idx]) { continue; }
                if let Some((value,cell)) = linked_cell(a,b,*width,n) {
                    competing.push((value,i,j,n,cell));
                }
            }
        }
        competing.sort_by(|a,b| b.0.total_cmp(&a.0));
        let mut taken = vec![false; kinds.len()];
        let mut remaining = counts.clone();
        let mut mixed = Vec::new();
        for (_,i,j,n,cell) in competing {
            if taken[i] || taken[j] { continue; }
            taken[i]=true;
            taken[j]=true;
            remaining[kinds[i].idx]=n;
            remaining[kinds[j].idx]=0;
            mixed.push(cell);
        }
        if mixed.is_empty() { return None; }
        let num_pairs = mixed.len();
        for (i,p) in kinds.iter().enumerate() {
            if !taken[i] { mixed.push(p.clone()); }
        }
        mixed.sort_unstable_by(|a,b| b.area.total_cmp(&a.area));
        let mut plans = enumerate(Arc::new(Geometry {
            kinds:mixed, counts:remaining, width:*width, height:*height, ideal:*ideal,
        }), Sampling::Balanced, deadline)?;
        plans.options.retain(|(_,rows)| rows.iter().any(|r|
            plans.geometry.kinds[r.kind].mate.is_some()));
        log::info!("[ROW] mixed periodic cells {num_pairs}, {} options", plans.len());
        (!plans.options.is_empty()).then_some(plans)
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
        let repeated = matches!(mode, Sampling::Finite | Sampling::Coupled | Sampling::Diagonal)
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
            let selected = if mode == Sampling::Coupled {
                let single = pattern(shape, idx, width, count, Sampling::Finite);
                coupled_pattern(shape, idx, width, count, single, deadline)
            } else {
                pattern(shape, idx, width, count, mode)
            };
            if let Some(p) = selected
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
    let mut counts = counts.to_vec();
    if mode == Sampling::Coupled {
        let mut pairs = 0;
        for k in &kinds {
            if k.mate.is_some() {
                counts[k.idx] /= 2;
                pairs += 1;
            }
        }
        if pairs == 0 { return None; }
        log::info!("[ROW] paired templates {pairs}");
    }
    if mode == Sampling::Diagonal && !kinds.iter().any(|p| {
        let angle = p.profiles[0].angle.to_degrees().rem_euclid(90.);
        (15.01..74.99).contains(&angle)
    }) { return None; }
    let total: f32 = kinds.iter().map(|p| counts[p.idx] as f32 * p.area / p.density).sum();
    kinds.sort_unstable_by(|a,b| b.area.total_cmp(&a.area));
    let ideal = total / (cb.height() * CELL);
    enumerate(Arc::new(Geometry {
        kinds, counts, width, height: cb.height() - 2.0 * PAD, ideal,
    }), if mode==Sampling::Diagonal { Sampling::Balanced } else { mode }, deadline)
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
        if matches!(mode, Sampling::Sequence | Sampling::Balanced | Sampling::Layers | Sampling::Coupled) {
            sequences(kinds, counts, w, height, deadline, &mut options, matches!(mode, Sampling::Balanced | Sampling::Coupled));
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
            if let Some(mate) = p.mate {
                let tx = x + mask.origin[1] + mate.offset[0];
                let ty = y + mask.origin[0] + mate.offset[1];
                prob.place_item(SPPlacement {
                    item_idx: mate.idx, d_transf: DTransformation::new(mate.angle,(tx,ty)),
                });
            }
        }
        counts[p.idx] = counts[p.idx].checked_sub(r.count)?;
        if let Some(mate) = p.mate {
            counts[mate.idx] = counts[mate.idx].checked_sub(r.count)?;
        }
        used += p.area * r.count as f32;
    }
    let valid = prob.layout().is_collision_free();
    log::info!("[ROW] {} rows, area={used:.0} valid={valid}", rows.len());
    valid.then_some(())
}

/// Rotate the complete row stack by a half turn before adding
/// any loose pieces. This exposes its other edge for band placement
/// and changes which pockets a leftward fill can reach first.
pub fn turn_stack(prob: &mut SPProblem) -> Option<()> {
    let bounds = prob.layout().container().outer_cd().bbox();
    let items = prob.layout().placed_items();
    let right = items.values().map(|pi| pi.shape().bbox().x_max).reduce(f32::max)?;
    let keys: Vec<_> = items.keys().collect();
    let xsum = right + bounds.x_min + PAD;
    let ysum = bounds.y_max + bounds.y_min;
    for key in keys {
        let mut placement = prob.remove_item(key);
        let d = placement.d_transf;
        let (x, y) = d.translation();
        let a = (d.rotation() + std::f32::consts::PI).rem_euclid(std::f32::consts::TAU);
        placement.d_transf = DTransformation::new(a, (xsum - x, ysum - y));
        prob.place_item(placement);
    }
    prob.layout().is_collision_free().then_some(())
}

/// A thin bent strip can repeat by translation much more tightly than
/// by half turns. The maximum occupied thickness over the x slabs is a
/// safe repeat distance for a stack of copies at the same abscissa.
fn translated_lane(
    prob: &mut SPProblem, counts: &mut [usize], bound: f32, upper: bool, deadline: Instant,
) -> Option<()> {
    let cb = prob.layout().container().outer_cd().bbox();
    let height = cb.height() - 2.*PAD;
    let mut chosen = None;
    let mut mass = 0.;
    for (i,&n) in counts.iter().enumerate() {
        if n<6 { continue; }
        let shape = prob.instance().item(i).shape_cd();
        let b = shape.bbox();
        let share = shape.area()*n as f32;
        if shape.area() < b.width()*b.height()*0.52
            && b.width().max(b.height()) > 2.2*b.width().min(b.height())
            && share > mass && share > 0.010*bound*height {
            mass = share;
            chosen = Some(i);
        }
    }
    let idx = chosen?;
    let shape = prob.instance().item(idx).shape_cd();
    let bb = shape.bbox();
    let base = if bb.width() > bb.height() { 0. } else { std::f32::consts::FRAC_PI_2 };
    let mut best = None;
    let mut score = 0.;
    for k in -20..=20 {
        if Instant::now() >= deadline { return None; }
        let angle = base + (0.5*k as f32).to_radians();
        let rotated = shape.transform_clone(&DTransformation::new(angle,(0.,0.)).compose());
        let points: Vec<_> = rotated.vertices().iter().map(|p| Point(p.1,p.0)).collect();
        let Some(face) = Profile::new(angle,&points,1600) else { continue; };
        if face.height > height { continue; }
        let pitch = face.lo.iter().zip(&face.hi).map(|(l,h)| h-l).fold(0.,f32::max) + PAD;
        let n = counts[idx].min(1+((height-face.height)/pitch) as usize);
        if n<6 { continue; }
        let h = (n-1) as f32*pitch+face.height;
        let gain = shape.area()*n as f32 / (h*face.hi.len() as f32*CELL);
        let value = gain * (n as f32/counts[idx] as f32).sqrt();
        if gain >= 0.68 && value > score {
            score=value;
            best=Some((angle,pitch,n,h,rotated));
        }
    }
    let (angle,pitch,n,h,rotated) = best?;
    let dy = if upper { height-h } else { 0. };
    let side = Profile::new(angle,rotated.vertices(),1600)?;
    if !(1.0..=12000.).contains(&height) { return None; }
    let mut wall = vec![cb.x_min; (height/CELL).ceil() as usize+3];
    let bottom = cb.y_min+PAD;
    for other in prob.layout().placed_items().values() {
        if Instant::now() >= deadline { return None; }
        let src = Profile::new(0.,other.shape().vertices(),wall.len())?;
        let j0 = ((src.origin[1]-bottom)/CELL).floor() as isize;
        for (k,&x) in src.hi.iter().enumerate() {
            let j = j0 + k as isize;
            for t in [j,j+1] {
                if let Some(v) = wall.get_mut(t as usize) {
                    *v = v.max(src.origin[0]+x);
                }
            }
        }
    }
    let edge_at = |y: f32| -> Option<f32> {
        let j = (y / CELL) as usize;
        let mut edge = cb.x_min+PAD;
        for (k,&x) in side.lo.iter().enumerate() {
            edge = edge.max(wall.get(j+k)?.max(*wall.get(j+k+1)?) - x + PAD);
        }
        Some(edge)
    };
    let mut edge = cb.x_min+PAD;
    for i in 0..n {
        edge = edge.max(edge_at(dy + i as f32*pitch)?);
    }
    // A single overhanging panel may prevent the entire curved lane.
    // Find the longest uninterrupted pocket on either side of it.
    // Copies outside the run return to the normal gap search.
    let (n,edge,dy) = if edge + side.height <= bound { (n,edge,dy) }
    else {
        let room = (height - side.lo.len() as f32*CELL).max(0.);
        let slots = 1 + (room/pitch) as usize;
        let phase = if upper { room - (slots-1) as f32*pitch } else { 0. };
        let mut run = 0;
        let mut start = 0.;
        let mut border = cb.x_min+PAD;
        let mut best = (0, f32::INFINITY, 0.);
        for i in 0..slots {
            if Instant::now() >= deadline { return None; }
            let y = phase + i as f32*pitch;
            let at = edge_at(y)?;
            if at+side.height > bound { run=0; continue; }
            if run == 0 { start=y; border=at; }
            border = border.max(at);
            run += 1;
            if run > best.0 || (run == best.0 && border < best.1) {
                best = (run,border,start);
            }
            if run == n { break; }
        }
        if best.0 < 6 || 4*best.0 < n { return None; }
        log::info!("[ROW] partial lane {}/{n}, y={:.1}", best.0, best.2);
        best
    };
    let x = edge - side.origin[0];
    let y = bottom + dy - side.origin[1];
    for i in 0..n {
        prob.place_item(SPPlacement {
            item_idx:idx,
            d_transf:DTransformation::new(angle,(x,y+i as f32*pitch)),
        });
    }
    counts[idx] -= n;
    let valid=prob.layout().is_collision_free();
    log::info!("[ROW] translated lane {n} at pitch {pitch:.2}, valid={valid}");
    valid.then_some(())
}

/// Some panel types have enough copies for a vertical band, but
/// too few for a horizontal row. Follow the right edge of the first
/// stack and fill such a band with a quarter-turn of the same profiles.
pub fn band(
    prob: &mut SPProblem, counts: &mut [usize], bound: f32, rank: usize, deadline: Instant,
) -> Option<()> {
    if rank >= 9 { return translated_lane(prob,counts,bound,rank==10,deadline); }
    let cb = prob.layout().container().outer_cd().bbox();
    let width = ((cb.height() - 2. * PAD) / CELL) as usize;
    if !(10..=2400).contains(&width) { return None; }
    let mut kinds = Vec::new();
    for (i, &n) in counts.iter().enumerate() {
        if n < 5 { continue; }
        let panel = prob.instance().item(i).shape_cd();
        let area = panel.area() * n as f32;
        if area > 0.018 * bound * cb.height() && panel.area() >= 2400. {
            kinds.push((i, area));
        }
    }
    kinds.sort_unstable_by(|a,b| b.1.total_cmp(&a.1));
    let &(idx, _) = kinds.get(rank % 3)?;
    if Instant::now() >= deadline { return None; }
    let shape = prob.instance().item(idx).shape_cd();
    let mode = if rank < 3 { Sampling::Finite } else { Sampling::Layers };
    let mut available = counts.to_vec();
    let p = if rank >= 6 {
        // A column often has just a few complete repeats. Only spend
        // time filling pockets when a pair actually fits in the band.
        let p = coupled_pattern(shape, idx, width, counts[idx], None, deadline)?;
        available[idx] /= 2;
        p
    } else {
        pattern(shape, idx, width, counts[idx], mode)?
    };
    let patterns = [p];
    let mut stack = Stack::new(width);
    for pi in prob.layout().placed_items().values() {
        // The row direction points down. Cover all cells touching
        // a profile slab even when the two origins differ in phase.
        let shape = pi.shape();
        let src = Profile::new(0., shape.vertices(), width + 2)?;
        for (r, &x) in src.hi.iter().enumerate() {
            let y = src.origin[1] + r as f32 * CELL;
            let index = ((cb.y_max - PAD - y) / CELL).floor() as isize;
            for k in [index - 1, index] {
                if let Some(h) = stack.front.get_mut(k as usize) {
                    *h = h.max(src.origin[0] + x - cb.x_min);
                }
            }
        }
        if Instant::now() >= deadline { return None; }
    }
    stack.extend(&patterns, &available, bound - cb.x_min - 0.1, 0, true, false);
    if stack.rows.is_empty() { return None; }
    let mut used = 0;
    for row in stack.rows {
        let p = &patterns[row.kind];
        let profile = &p.profiles[row.face];
        let x = cb.x_min + PAD + row.y - profile.origin[0];
        for j in 0..row.count {
            let y = cb.y_max - PAD - (row.x + j * p.pitch) as f32 * CELL + profile.origin[1];
            let theta = profile.angle - std::f32::consts::FRAC_PI_2;
            prob.place_item(SPPlacement {
                item_idx: idx,
                d_transf: DTransformation::new(theta, (x,y)),
            });
            if let Some(mate) = p.mate {
                // In the column the second offset is rotated clockwise.
                let tx = x + profile.origin[0] + mate.offset[1];
                let ty = y - profile.origin[1] - mate.offset[0];
                let angle = mate.angle - std::f32::consts::FRAC_PI_2;
                prob.place_item(SPPlacement {
                    item_idx: mate.idx, d_transf: DTransformation::new(angle,(tx,ty)),
                });
            }
        }
        let n = row.count * (1 + usize::from(p.mate.is_some()));
        counts[idx] = counts[idx].checked_sub(n)?;
        used += n;
    }
    let valid = prob.layout().is_collision_free();
    if rank >= 6 { log::info!("[ROW] paired column used {used}, valid={valid}"); }
    log::info!("[ROW] vertical band used {used}, valid={valid}");
    valid.then_some(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn unequal_contours_check_the_neighboring_period() {
        let profile = |lo,hi| Profile { angle:0., origin:[0.;2], lo, hi, height:4. };
        let a = profile(vec![0.,0.,0.],vec![3.,1.,2.]);
        let b = profile(vec![0.,1.,2.,1.],vec![4.;4]);
        let (offset,rise) = interface(&a,&b,3);
        assert_eq!((offset,rise),(1,1.));
        for (x,&lo) in b.lo.iter().enumerate() {
            assert!(rise+lo >= a.hi[(x+offset)%3]);
        }
    }

    #[test]
    fn opposed_pair_bounds_repeat_and_bridge_overlap() {
        let face = |lo, hi| Profile { angle: 0., origin: [0.;2], lo, hi, height: 3. };
        let a = face(vec![0.,0.,0.], vec![3.,2.,1.]);
        let b = face(vec![2.,1.,0.], vec![3.,3.,3.]);
        assert_eq!(horizontal_pitch(&a,&b), 1);
        assert_eq!(horizontal_pitch(&b,&a), 3);
        assert_eq!(offset_pitch(&a,&b,1), 1);
        assert_eq!(offset_pitch(&a,&b,-1), 2);
        let shifted = joined_profile(&a,&b,1,CELL,0.);
        assert_eq!(shifted.height, 3. + CELL);
        assert_eq!(shifted.origin[0], -CELL);
        assert_eq!(shifted.lo[0], CELL);
        let joined = joined_profile(&a,&b,1,0.,0.);
        assert_eq!(joined.lo, vec![0.,0.,0.,0.]);
        assert_eq!(joined.hi, vec![3.,3.,3.,3.]);
        assert_eq!(joined.best_step(&joined,4), (0,3.));
    }

    #[test]
    fn paired_row_respects_an_existing_frontier_before_the_first_row() {
        let face = Profile {
            angle: 0., origin: [0.; 2], lo: vec![0.; 2], hi: vec![3.; 2], height: 3.,
        };
        let kinds = [Pattern {
            idx: 0, profiles: [face.clone(), face], pitch: 2, shifts: [0, 0],
            density: 1., area: 6. * CELL, mate: Some(Mate { idx:0, angle: std::f32::consts::PI, offset: [0.;2] })
        }];
        for base in [0., 5.] {
            let mut stack = Stack::new(8);
            stack.front.fill(base);
            stack.extend(&kinds, &[4], base + 3., 0, true, false);
            assert_eq!(stack.rows.len(), 1);
            let row = &stack.rows[0];
            assert_eq!((row.face, row.x, row.y, row.count), (0,0,base,4));
            assert!(stack.front.iter().all(|&h| h == base + 3.));
        }
    }

    #[test]
    fn sequence_keeps_distinct_seams_and_respects_height() {
        let panel = |idx| {
            let face = || Profile {
                angle: 0., origin: [0.; 2], lo: vec![0.; 2], hi: vec![3.; 2], height: 3.,
            };
            Pattern {
                idx, profiles: [face(), face()], pitch: 2, shifts: [0, 0],
                density: 1., area: 6. * CELL, mate: None,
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

    #[test]
    fn periodic_rise_agrees_with_every_translation() {
        let profile = |v: Vec<f32>| Profile {
            angle: 0., origin: [0.; 2], lo: v.clone(), hi: v, height: 0.,
        };
        for w in 1..=57 {
            let a = profile((0..w).map(|j| ((j * j + w) % 17) as f32).collect());
            let b = profile((0..w).map(|j| ((j * 23 + 7) % 29) as f32).collect());
            for pitch in 1..=w {
                let mut envelope = vec![f32::NEG_INFINITY; pitch];
                for (i, &h) in a.hi.iter().enumerate() {
                    envelope[i % pitch] = envelope[i % pitch].max(h);
                }
                let mut expected = (0, f32::INFINITY);
                for dx in 0..pitch {
                    let y = (0..w).map(|j| envelope[(j + dx) % pitch] - b.lo[j])
                        .fold(f32::NEG_INFINITY, f32::max);
                    if y < expected.1 { expected = (dx, y); }
                }
                assert_eq!(a.best_step(&b, pitch), expected, "w={w}, pitch={pitch}");
            }
        }
    }
}
