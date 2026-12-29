//! Compress candidate layouts on CPU and verify them against the original outlines.
use super::{Outline, Placed, Problem, polish};
use crate::problem::Shape;
use jagua_rs::probs::spp::entities::SPSolution;
use std::sync::atomic::{AtomicU32, Ordering::Relaxed};
use std::time::{Duration, Instant};

const CELL: f32 = 0.5;
// Extra motion outside a pure strip contraction, in millimetres.
const TRAVEL: f32 = 24.0;
const GRID_LIMIT: usize = 32_000_000;
const LANES: i32 = 16;
const ITERATIONS: i32 = 2048;

#[derive(Default)]
struct Map {
    first: i32,
    count: i32,
    points: i32,
    samples: i32,
    offset: i32,
    nx: i32,
    ny: i32,
    x0: f32,
    y0: f32,
    inv_radius: f32,
    radius: f32,
}
#[derive(Default, Clone, Copy)]
struct Pose {
    x: f32,
    y: f32,
    angle: f32,
    kind: i32,
}

#[derive(Default, Clone, Copy)]
struct Score {
    energy: f32,
    worst: f32,
}

struct Params {
    steps: i32,
    seed: u32,
    width: f32,
    height: f32,
    excess: f32,
    travel: f32,
}

#[derive(Default)]
struct Batch {
    maps: Vec<Map>,
    vertices: Vec<[f32; 2]>,
    pivots: Vec<[f64; 2]>,
    poses: Vec<Pose>,
    pairs: Vec<[i32; 2]>,
    cells: usize,
}

impl Batch {
    /// Build a type-local map. Boundary samples also cover long, straight
    /// edges whose endpoints alone would miss a narrow overlap.
    fn shape(&mut self, shape: &Shape) -> Option<()> {
        let mut m = Map { first: self.vertices.len() as i32, ..Default::default() };
        let center = match shape {
            Shape::Circle(r) => {
                if !(0.0..10000.0).contains(r) || *r == 0. {
                    return None;
                }
                m.radius = *r as f32;
                m.points = m.first;
                m.samples = (r * std::f64::consts::TAU / 3.).ceil().clamp(24., 512.) as i32;
                for k in 0..m.samples {
                    let (s, c) = (std::f64::consts::TAU * k as f64 / m.samples as f64).sin_cos();
                    self.vertices.push([(r * c) as f32, (r * s) as f32]);
                }
                [0., 0.]
            }
            Shape::Polygon(poly) => {
                if !(3..=2048).contains(&poly.len()) {
                    return None;
                }
                let mut lo = [f64::INFINITY; 2];
                let mut hi = [f64::NEG_INFINITY; 2];
                for v in poly {
                    for k in 0..2 {
                        if !v[k].is_finite() {
                            return None;
                        }
                        lo[k] = lo[k].min(v[k]);
                        hi[k] = hi[k].max(v[k]);
                    }
                }
                let center = [(hi[0] + lo[0]) * 0.5, (hi[1] + lo[1]) * 0.5];
                let dx = (hi[0] - lo[0]) as f32;
                let dy = (hi[1] - lo[1]) as f32;
                if !dx.is_finite() || !dy.is_finite() || dx.max(dy) > 10000. {
                    return None;
                }
                m.inv_radius = 1. / (0.35 * dx.hypot(dy)).max(1.);
                m.x0 = -0.5 * dx - 3.;
                m.y0 = -0.5 * dy - 3.;
                m.nx = ((dx + 6.) / CELL).ceil() as i32 + 1;
                m.ny = ((dy + 6.) / CELL).ceil() as i32 + 1;
                m.offset = self.cells as i32;
                self.cells += (m.nx as usize) * (m.ny as usize);
                if self.cells > GRID_LIMIT {
                    return None;
                }
                m.count = poly.len() as i32;
                let local = |v: [f64; 2]| [(v[0] - center[0]) as f32, (v[1] - center[1]) as f32];
                for &v in poly {
                    self.vertices.push(local(v));
                }
                m.points = self.vertices.len() as i32;
                for (a, b) in poly.iter().zip(poly.iter().cycle().skip(1)) {
                    let x = b[0] - a[0];
                    let y = b[1] - a[1];
                    let steps = (x.hypot(y) / 3.).ceil().max(1.) as usize;
                    if self.vertices.len() + steps > 1_000_000 {
                        return None;
                    }
                    for i in 0..steps {
                        let t = i as f64 / steps as f64;
                        self.vertices.push(local([a[0] + t * x, a[1] + t * y]));
                    }
                }
                m.samples = self.vertices.len() as i32 - m.points;
                center
            }
        };
        if m.samples > 4096 || self.vertices.len() > 1_000_000 {
            return None;
        }
        self.pivots.push(center);
        self.maps.push(m);
        Some(())
    }

    fn new(problem: &Problem, input: &[Placed], n: usize, excess: f32) -> Option<Self> {
        if n == 0
            || !(1..=4096).contains(&input.len())
            || !(1..=512).contains(&problem.types.len())
            || !(0.0..=500.).contains(&excess)
        {
            return None;
        }
        let mut out = Self::default();
        for t in &problem.types {
            out.shape(&t.shape)?;
        }
        let mut copies = vec![0usize; problem.types.len()];
        // Each body can move by TRAVEL in addition to the common
        // compression. The extra 2 mm cover activation and round-off.
        let pad_y = 2.0 * f64::from(TRAVEL) + 2.0;
        let pad_x = pad_y + f64::from(excess);
        for (i, v) in input.iter().enumerate() {
            let &[cx, cy] = out.pivots.get(v.type_idx)?;
            let (s, c) = v.theta.sin_cos();
            let x = (v.t[0] + c * cx - s * cy) as f32;
            let y = (v.t[1] + s * cx + c * cy) as f32;
            if ![x, y, v.theta as f32].iter().all(|x| x.is_finite()) {
                return None;
            }
            copies[v.type_idx] += 1;
            out.poses.push(Pose { x, y, angle: v.theta as f32, kind: v.type_idx as i32 });
            out.pairs.push([i as i32, i as i32]);
            let [l, b, r, t] = v.bbox;
            for (j, other) in input[..i].iter().enumerate() {
                let [u, a, w, h] = other.bbox;
                if l > w + pad_x || u > r + pad_x || b > h + pad_y || a > t + pad_y {
                    continue;
                }
                out.pairs.extend([[i as i32, j as i32], [j as i32, i as i32]]);
            }
            if out.pairs.len() > 250_000 {
                return None;
            }
        }
        if problem.types.iter().zip(copies).any(|(t, k)| t.quantity.checked_mul(n) != Some(k)) {
            return None;
        }
        Some(out)
    }

    fn decode(&self, problem: &Problem, result: &[Pose]) -> Option<Vec<Placed>> {
        if result.len() != self.poses.len() {
            return None;
        }
        result
            .iter()
            .zip(&self.poses)
            .map(|(p, original)| {
                if p.kind != original.kind || ![p.x, p.y, p.angle].iter().all(|x| x.is_finite()) {
                    return None;
                }
                let i = p.kind as usize;
                let [x, y] = self.pivots[i];
                let theta = p.angle as f64;
                let (s, c) = theta.sin_cos();
                Some(Placed::new(problem, i, theta, [p.x as f64 - c * x + s * y, p.y as f64 - s * x - c * y]))
            })
            .collect()
    }
}

impl Outline<'_> {
    /// None means that the CPU can try again later. A false result means
    /// this batch was spent and CPU search must continue with its incumbent.
    pub(crate) fn batch_compress(
        &mut self,
        strip: &SPSolution,
        n: usize,
        excess: f32,
        deadline: Instant,
        seed: u64,
    ) -> Option<bool> {
        self.batch("compress", n, excess, deadline, seed, |problem, shift| {
            crate::output::placed_from_solution(problem, shift, strip)
        })
    }

    /// Continue from the best contact configuration reached while changing
    /// neighbours, even if the padded separator never accepted that state.
    pub(in crate::contact) fn batch_repair(
        &mut self,
        prob: &super::SPProblem,
        bodies: &[super::Body],
        poses: &[super::DTransformation],
        excess: f32,
        deadline: Instant,
        seed: u64,
    ) -> Option<bool> {
        if bodies.len() != poses.len() || bodies.is_empty() {
            return None;
        }
        let n = poses.len() / self.problem.pieces_per_set().max(1);
        self.batch("repair", n, excess, deadline, seed, |problem, shift| {
            bodies
                .iter()
                .zip(poses)
                .map(|(body, &pose)| {
                    let item = prob.instance().item(body.item);
                    let (i, theta, t) = super::sheet_transform(shift, item, pose);
                    Placed::new(problem, i, theta, t)
                })
                .collect()
        })
    }

    fn batch(
        &mut self,
        action: &str,
        n: usize,
        excess: f32,
        deadline: Instant,
        seed: u64,
        build: impl FnOnce(&Problem, f64) -> Vec<Placed>,
    ) -> Option<bool> {
        self.checkpoint?;
        if self.best_n >= n || deadline.saturating_duration_since(Instant::now()).as_secs_f64() < 2.5 {
            return None;
        }
        let input = build(&self.problem, self.shift);
        let batch = Batch::new(&self.problem, &input, n, excess)?;
        let size = input.len();
        let p = Params {
            steps: ITERATIONS,
            seed: (seed ^ (seed >> 32)) as u32,
            width: self.problem.length as f32,
            height: self.problem.width as f32,
            excess,
            travel: TRAVEL,
        };
        let mut result = vec![Pose::default(); size * LANES as usize];
        let mut scores = vec![Score::default(); LANES as usize];
        let budget = deadline
            .saturating_duration_since(Instant::now())
            .saturating_sub(Duration::from_secs(1))
            .min(Duration::from_secs(3));
        if budget < Duration::from_millis(500) {
            return None;
        }
        let start = Instant::now();
        let steps = batch.run(&p, self.threads.max(1), start + budget, &mut result, &mut scores);
        if steps == 0 { return None; }
        let mut order: Vec<usize> = (0..scores.len()).collect();
        order.sort_by(|&i, &j| scores[i].energy.total_cmp(&scores[j].energy));
        let lead = scores[order[0]];
        log::info!(
            "[CPU] n={n} over={excess:.3} mm parts={size} pairs={} lanes={LANES} steps={steps} ms={:.2} loss={:.5} peak={:.5} action={action}",
            batch.pairs.len(),
            start.elapsed().as_secs_f32() * 1000.,
            lead.energy,
            lead.worst
        );
        // Reserve the rest of this search window for other CPU moves.
        // Deep penetrations rarely survive the original-outline projection.
        let deadline = deadline.min(Instant::now() + Duration::from_millis(1800));
        let tries = if lead.worst > 1.5 {
            1
        } else if lead.worst > 0.6 {
            2
        } else {
            4
        };
        for i in order.into_iter().take(tries) {
            if Instant::now() >= deadline {
                break;
            }
            if !scores[i].energy.is_finite() || scores[i].energy >= f32::MAX {
                continue;
            }
            let Some(mut candidate) = batch.decode(&self.problem, &result[i * size..(i + 1) * size]) else {
                continue;
            };
            if polish(&self.problem, &mut candidate, deadline) {
                self.best_n = n;
                self.pending = Some(candidate);
                self.flush();
                log::info!("[CPU] verified n={n} lane={i} saved={}", self.saved(n));
                return Some(self.saved(n));
            }
        }
        Some(false)
    }
}

struct Field<'a> {
    batch: &'a Batch,
    cells: Vec<AtomicU32>,
}

impl Field<'_> {
    // Compute only cells reached by a boundary sample. Racing workers calculate
    // the same value and do not need to synchronize any other data.
    fn distance(&self, shape: &Map, i: usize, j: usize) -> f32 {
        let slot = &self.cells[shape.offset as usize + j * shape.nx as usize + i];
        let cached = f32::from_bits(slot.load(Relaxed));
        if !cached.is_nan() {
            return cached;
        }
        let x = shape.x0 + i as f32 * CELL;
        let y = shape.y0 + j as f32 * CELL;
        let poly = &self.batch.vertices[shape.first as usize..][..shape.count as usize];
        let mut a = poly[poly.len() - 1];
        let mut d = f32::MAX;
        let mut inside = false;
        for &b in poly {
            let (ux, uy) = (b[0] - a[0], b[1] - a[1]);
            let (vx, vy) = (x - a[0], y - a[1]);
            let t = ((ux * vx + uy * vy) / (ux * ux + uy * uy).max(1e-15)).clamp(0., 1.);
            let (dx, dy) = (vx - t * ux, vy - t * uy);
            d = d.min(dx * dx + dy * dy);
            if (a[1] > y) != (b[1] > y) && vx < ux * vy / uy {
                inside = !inside;
            }
            a = b;
        }
        let value = if inside { -d.sqrt() } else { d.sqrt() };
        slot.store(value.to_bits(), Relaxed);
        value
    }

    fn sample(&self, s: &Map, x: f32, y: f32) -> Option<(f32, f32, f32)> {
        if s.radius > 0. {
            let r = (x * x + y * y).sqrt();
            return Some(if r > 1e-7 {
                (r - s.radius, x / r, y / r)
            } else {
                (r - s.radius, 1., 0.)
            });
        }
        let (x, y) = ((x - s.x0) / CELL, (y - s.y0) / CELL);
        if !(x >= 0. && y >= 0. && x < (s.nx - 1) as f32 && y < (s.ny - 1) as f32) {
            return None;
        }
        let (i, j) = (x as usize, y as usize);
        let (x, y) = (x - i as f32, y - j as f32);
        let a = self.distance(s, i, j);
        let b = self.distance(s, i + 1, j);
        let c = self.distance(s, i, j + 1);
        let d = self.distance(s, i + 1, j + 1);
        let gx = b - a + y * ((d - c) - (b - a));
        let gy = c - a + x * ((d - b) - (c - a));
        let norm = (gx * gx + gy * gy).max(1e-12).sqrt();
        let lower = a + x * (b - a);
        Some((lower + y * (c + x * (d - c) - lower), gx / norm, gy / norm))
    }
}

fn noise(mut x: u32) -> f32 {
    x ^= x >> 16;
    x = x.wrapping_mul(0x7feb352d);
    x ^= x >> 15;
    x = x.wrapping_mul(0x846ca68b);
    x ^= x >> 16;
    (x >> 8) as f32 * (2. / 16777216.) - 1.
}

#[derive(Default, Clone, Copy)]
struct Motion {
    x: f32,
    y: f32,
    angle: f32,
}
struct State {
    pose: Pose,
    sin: f32,
    cos: f32,
    velocity: Motion,
    push: Motion,
    weight: f32,
}

impl State {
    fn push(&mut self, x: f32, y: f32, angle: f32, weight: f32) {
        self.push.x += x;
        self.push.y += y;
        self.push.angle += angle;
        self.weight += weight;
    }

    fn advance(&mut self, initial: Pose, shape: &Map, params: &Params, beta: f32, gain: f32) {
        let gain = gain / self.weight.max(1.);
        let v = &mut self.velocity;
        v.x = v.x * beta + gain * self.push.x;
        v.y = v.y * beta + gain * self.push.y;
        v.angle = v.angle * beta + gain * self.push.angle;
        self.push = Motion::default();
        self.weight = 0.;
        let clip = (3.5 / (1e-9 + v.x * v.x + v.y * v.y + v.angle * v.angle).sqrt()).min(1.);
        v.x *= clip;
        v.y *= clip;
        v.angle *= clip;
        let a = &mut self.pose;
        a.x += v.x;
        a.y += v.y;
        a.angle += v.angle * shape.inv_radius;
        // Stay inside the motion envelope used to build the pair list.
        let pivot = a.x.clamp(initial.x - params.excess, initial.x);
        let r = if shape.radius > 0. {
            0.
        } else {
            1.44 / shape.inv_radius
        };
        let change =
            (a.x - pivot).abs().max((a.y - initial.y).abs()) + r * (a.angle - initial.angle).abs();
        if change > params.travel {
            let k = params.travel / change;
            a.x = pivot + k * (a.x - pivot);
            a.y = initial.y + k * (a.y - initial.y);
            a.angle = initial.angle + k * (a.angle - initial.angle);
            *v = Motion::default();
        }
        (self.sin, self.cos) = a.angle.sin_cos();
    }
}

impl Field<'_> {
    fn relax(
        &self,
        p: &Params,
        lane: usize,
        until: Instant,
        out: &mut [Pose],
        score: &mut Score,
    ) -> i32 {
        let batch = self.batch;
        let gradual = matches!(lane % 4, 1 | 2);
        let guided = lane >= 8;
        let pad = 0.0125 + 0.015 * (lane % 3) as f32;
        let jitter = if lane & 7 >= 4 {
            2f32.min(0.25 + 0.14 * p.excess)
        } else {
            0.
        };
        let mut state: Vec<_> = batch
            .poses
            .iter()
            .enumerate()
            .map(|(i, &a)| {
                let shape = &batch.maps[a.kind as usize];
                let key = p
                    .seed
                    .wrapping_add(16127 * lane as u32)
                    .wrapping_add(2654435761u32.wrapping_mul(i as u32));
                let amount = if gradual { 0.65 } else { 1. };
                let mut pose = a;
                pose.x -= amount * p.excess * (a.x / (p.width + p.excess)).clamp(0., 1.);
                pose.x += jitter * noise(key);
                pose.y += jitter * noise(key.wrapping_add(1));
                pose.angle += jitter * shape.inv_radius * noise(key.wrapping_add(2));
                let (sin, cos) = pose.angle.sin_cos();
                State {
                    pose,
                    sin,
                    cos,
                    velocity: Motion::default(),
                    push: Motion::default(),
                    weight: 0.,
                }
            })
            .collect();
        let mut pressure = vec![0f32; batch.pairs.len()];
        let rate = if lane % 4 < 2 { 0.04 } else { 0.095 };
        let decay = if lane % 2 == 1 { 0.9925 } else { 0.976 };
        let rot = match lane % 4 {
            3 => 0.22,
            1 => 1.7,
            _ => 0.8,
        };
        let start = Instant::now();
        let seconds = until.saturating_duration_since(start).as_secs_f32();
        if seconds <= 0. {
            return 0;
        }
        for step in 0..p.steps {
            // Reach the physical width even if the wall clock cuts a lane short.
            let fraction =
                (step as f32 / p.steps as f32).max(start.elapsed().as_secs_f32() / seconds);
            let width = p.width
                + if gradual {
                    0.35 * p.excess * (1. - 3. * fraction).max(0.)
                } else {
                    0.
                };
            let (mut energy, mut peak) = (0f32, 0f32);
            for (k, &[i, j]) in batch.pairs.iter().enumerate() {
                if k % 32 == 0 && Instant::now() >= until {
                    return step;
                }
                let (i, j) = (i as usize, j as usize);
                let (a, b) = (&state[i], &state[j]);
                let (u, v) = (
                    &batch.maps[a.pose.kind as usize],
                    &batch.maps[b.pose.kind as usize],
                );
                let mut worst = if guided { -0.6 } else { 0. };
                let (mut nx, mut ny, mut ra, mut rb) = (0., 0., 0., 0.);
                let points = &batch.vertices[u.points as usize..][..u.samples as usize];
                for &[px, py] in points {
                    let ax = a.cos * px - a.sin * py;
                    let ay = a.sin * px + a.cos * py;
                    let (x, y) = (a.pose.x + ax, a.pose.y + ay);
                    let (dx, dy) = (x - b.pose.x, y - b.pose.y);
                    let (error, gx, gy) = if i == j {
                        let mut hit = (pad - x, 1., 0.);
                        if x + pad - width > hit.0 {
                            hit = (x + pad - width, -1., 0.);
                        }
                        if pad - y > hit.0 {
                            hit = (pad - y, 0., 1.);
                        }
                        if y + pad - p.height > hit.0 {
                            hit = (y + pad - p.height, 0., -1.);
                        }
                        hit
                    } else {
                        let Some((sdf, sx, sy)) =
                            self.sample(v, b.cos * dx + b.sin * dy, b.cos * dy - b.sin * dx)
                        else {
                            continue;
                        };
                        (
                            1. + pad - sdf,
                            b.cos * sx - b.sin * sy,
                            b.sin * sx + b.cos * sy,
                        )
                    };
                    if error > worst {
                        worst = error;
                        nx = gx;
                        ny = gy;
                        ra = (ax * gy - ay * gx) * u.inv_radius;
                        rb = if i == j {
                            0.
                        } else {
                            (dy * gx - dx * gy) * v.inv_radius
                        };
                    }
                }
                if guided {
                    pressure[k] = (decay * pressure[k] + rate * worst).clamp(0., 4.);
                    if worst <= -0.6 {
                        continue;
                    }
                }
                let correction = worst + pressure[k];
                if correction <= 0. {
                    continue;
                }
                let load = if i == j { 1. } else { 0.55 };
                let movement = load * correction
                    / ((if i == j { 1. } else { 2. }) + rot * (ra * ra + rb * rb));
                state[i].push(movement * nx, movement * ny, movement * rot * ra, load);
                if i != j {
                    state[j].push(-movement * nx, -movement * ny, movement * rot * rb, load);
                }
                energy += worst.max(0.).powi(2);
                peak = peak.max(worst);
            }
            energy += 4. * peak * peak;
            if width == p.width && energy < score.energy {
                *score = Score {
                    energy,
                    worst: peak,
                };
                for (o, s) in out.iter_mut().zip(&state) {
                    *o = s.pose;
                }
                if peak == 0. {
                    return step + 1;
                }
            }
            let mode = (lane / 2 % 4) as f32;
            let beta = if guided {
                0.52 + 0.064 * mode
            } else {
                (0.95 + 0.009 * mode) * (1. - 0.24 * (6. * fraction - 5.).clamp(0., 1.))
            };
            let gain = (if lane % 2 == 1 { 0.66 } else { 0.92 }) * (if guided { 1. } else { 0.74 });
            for (s, &a) in state.iter_mut().zip(&batch.poses) {
                s.advance(a, &batch.maps[a.kind as usize], p, beta, gain);
            }
        }
        p.steps
    }
}

impl Batch {
    fn run(
        &self,
        p: &Params,
        threads: usize,
        until: Instant,
        result: &mut [Pose],
        scores: &mut [Score],
    ) -> i32 {
        let field = Field {
            batch: self,
            cells: (0..self.cells)
                .map(|_| AtomicU32::new(f32::NAN.to_bits()))
                .collect(),
        };
        let mut jobs: Vec<_> = result
            .chunks_mut(self.poses.len())
            .zip(scores)
            .map(|(poses, s)| {
                s.energy = f32::MAX;
                (poses, s, 0)
            })
            .collect();
        let chunk = jobs.len().div_ceil(threads);
        let count = jobs.len();
        crate::cpu_trials(&mut jobs, threads, |lane, (out, score, steps)| {
            let left = (chunk - lane % chunk).min(count - lane);
            let now = Instant::now();
            let stop = now + until.saturating_duration_since(now) / left as u32;
            *steps = field.relax(p, lane, stop, out, score);
        });
        jobs.iter().map(|j| j.2).sum()
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::problem::PieceType;
    use std::sync::atomic::Ordering;
    #[test]
    fn batch_result_passes_exact_validation_and_publishes_once() {
        use crate::engine::{Engine, EngineConfig};
        use jagua_rs::geometry::DTransformation;
        use jagua_rs::probs::spp::entities::{SPPlacement, SPProblem};
        use std::sync::atomic::AtomicUsize;

        let sheet = Problem {
            length: 87.,
            width: 26.,
            types: vec![PieceType {
                id: "square".into(),
                quantity: 2,
                area: 400.,
                shape: Shape::Polygon(vec![[0., 0.], [20., 0.], [20., 20.], [0., 20.]]),
            }],
        };
        let calls = AtomicUsize::new(0);
        let write = |placed: &[Placed], n| {
            let solution = crate::output::export(&sheet, placed, n, crate::Rotation::Free, |_| "{}".into());
            assert_eq!(solution.n, 2);
            assert_eq!(solution.dropped, 0);
            assert!(solution.min_clearance >= crate::problem::GAP);
            calls.fetch_add(1, Ordering::SeqCst);
            true
        };
        let mut engine = Engine::new(&sheet, EngineConfig::default()).unwrap();
        let mut strip = SPProblem::new(engine.instance.clone()).unwrap();
        strip.change_strip_width(engine.target_width + 8.).unwrap();
        let bb = strip.instance().item(0).shape_cd().bbox();
        for i in 0..4 {
            strip.place_item(SPPlacement {
                item_idx: 0,
                d_transf: DTransformation::new(0., (2. + 23.5 * i as f32 - bb.x_min, 3. - bb.y_min)),
            });
        }
        assert!(strip.layout().is_collision_free());
        let layout = strip.save();
        let start = crate::output::placed_from_solution(&sheet, engine.shift, &layout);
        assert!(start.iter().any(|p| p.bbox[2] > sheet.length));
        let fine = &mut engine.fine;
        fine.checkpoint = Some(&write);
        let until = Instant::now() + Duration::from_secs(10);
        assert_eq!(fine.batch_compress(&layout, 2, 8., until, 19), Some(true));
        assert!(fine.saved(2));
        assert!(fine.batch_compress(&layout, 2, 8., until, 19).is_none());
        assert_eq!(calls.load(Ordering::SeqCst), 1);
    }

    #[test]
    fn both_motion_envelopes_contribute_to_the_neighbour_list() {
        let p = Problem {
            length: 350.,
            width: 120.,
            types: vec![PieceType {
                id: "small".into(),
                quantity: 4,
                area: 100.,
                shape: Shape::Polygon(vec![[0., 0.], [10., 0.], [10., 10.], [0., 10.]]),
            }],
        };
        let at = |x, y| Placed::new(&p, 0, 0., [x, y]);
        let poses = [at(0., 0.), at(70., 0.), at(170., 0.), at(0., 67.)];
        let batch = Batch::new(&p, &poses, 1, 12.).unwrap();
        assert!(batch.pairs.contains(&[0, 1]));
        assert!(batch.pairs.contains(&[1, 0]));
        assert!(!batch.pairs.contains(&[1, 2]));
        assert!(!batch.pairs.contains(&[0, 3]));
        assert_eq!(batch.pairs.len(), 6);
    }

    #[test]
    fn reimport_uses_original_vertices_counts_and_radii() {
        let p = Problem {
            length: 240.,
            width: 120.,
            types: vec![
                PieceType {
                    id: "p".into(),
                    quantity: 1,
                    area: 50.,
                    shape: Shape::Polygon(vec![[40., 6.], [45., 6.], [45., 16.], [40., 16.]]),
                },
                PieceType {
                    id: "c".into(),
                    quantity: 1,
                    area: std::f64::consts::PI * 16.,
                    shape: Shape::Circle(4.),
                },
            ],
        };
        let a = [Placed::new(&p, 0, 0.43, [4., 3.]), Placed::new(&p, 1, 0., [90., 45.])];
        assert!(Batch::new(&p, &a[..1], 1, 2.).is_none());
        let batch = Batch::new(&p, &a, 1, 2.).unwrap();
        // A gap of about 44 mm fits the combined envelopes. Check
        // both directions and also a circle beyond the broad phase.
        assert_eq!(batch.pairs.len(), 4);
        assert!(batch.pairs.contains(&[0, 1]) && batch.pairs.contains(&[1, 0]));
        let far = [a[0].clone(), Placed::new(&p, 1, 0., [140., 45.])];
        let separate = Batch::new(&p, &far, 1, 2.).unwrap();
        assert_eq!(separate.pairs, [[0, 0], [1, 1]]);
        let end = batch.decode(&p, &batch.poses).unwrap();
        for (x, y) in a.iter().zip(&end) {
            assert_eq!(x.type_idx, y.type_idx);
            assert!((x.theta - y.theta).abs() < 1.0e-6);
            assert!(x.t.iter().zip(y.t).all(|(&a, b)| (a - b).abs() < 1.0e-4));
        }
        let mut bad = batch.poses.clone();
        bad[0].kind = 1;
        assert!(batch.decode(&p, &bad).is_none());
        bad[0] = batch.poses[0];
        bad[0].x = f32::NAN;
        assert!(batch.decode(&p, &bad).is_none());
    }
}
