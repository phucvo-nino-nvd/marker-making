//! Population compression and repair, following cuda/compress.cu.
//! Each CPU worker owns complete candidates. Only the distance field is shared.
use super::{Batch, CELL, Map, Params, Pose, Score};
use std::sync::atomic::{AtomicU32, Ordering::Relaxed};
use std::time::Instant;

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
    pub(super) fn run_cpu(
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
