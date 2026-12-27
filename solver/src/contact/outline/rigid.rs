//! Contract a complete strip in the input geometry. In each subproblem the
//! wall, every translation and every angle move together. A short-range
//! contact model only proposes moves. The full outline test decides them.
mod facet;
mod path3;
use path3::proposal;
use super::*;
use jagua_rs::probs::spp::entities::SPSolution;
use std::time::Duration;

const ACTIVE: f64 = 5.;
const RIGHT: Motion = [-1., 0., 0.];

fn active_rows(
    parts: &[Placed],
    pivots: &[Pivot],
    width: f64,
    height: f64,
    deadline: Instant,
) -> Option<Vec<Contact>> {
    let mut order: Vec<_> = (0..parts.len()).collect();
    order.sort_unstable_by(|&i, &j| parts[i].bbox[0].total_cmp(&parts[j].bbox[0]));
    let mut rows = Vec::new();
    for (pos, &i) in order.iter().enumerate() {
        if pos % 16 == 0 && Instant::now() >= deadline {
            return None;
        }
        let [_, bottom, right, top] = parts[i].bbox;
        let (points, radius) = vertices(&parts[i].geom);
        for &p in points {
            let [x, y] = p;
            for (clearance, dir, wall) in [
                (x, [1., 0.], [0.; 3]),
                (width - x, [-1., 0.], RIGHT),
                (y, [0., 1.], [0.; 3]),
                (height - y, [0., -1.], [0.; 3]),
            ] {
                if clearance > radius + ACTIVE {
                    continue;
                }
                let mut r = Contact::new(i, parts.len(), pivots[i].jac(p, dir), wall, 0.);
                r.rhs = radius + GUARD - clearance;
                rows.push(r);
            }
        }
        let pad = GAP + GUARD + ACTIVE;
        for &j in &order[pos + 1..] {
            let [x, y, _, v] = parts[j].bbox;
            if x > right + pad {
                break;
            }
            if y > top + pad || bottom > v + pad {
                continue;
            }
            if matches!(parts[j].geom, PlacedGeom::Circle { .. }) {
                pair_with_band(parts, pivots, j, i, &mut rows, ACTIVE);
            } else {
                pair_with_band(parts, pivots, i, j, &mut rows, ACTIVE);
                if !matches!(parts[i].geom, PlacedGeom::Circle { .. }) {
                    pair_with_band(parts, pivots, j, i, &mut rows, ACTIVE);
                }
            }
        }
    }
    Some(rows)
}

fn displace(p: &Problem, b: &Placed, pivot: Pivot, v: Motion, step: f64) -> Placed {
    let [cx, cy] = pivot.center;
    let [dx, dy, t] = v;
    let (x, y) = (b.t[0] - cx, b.t[1] - cy);
    let angle = t * step * pivot.inv;
    let (s, c) = angle.sin_cos();
    let offset = [cx + step * dx + c * x - s * y, cy + step * dy + s * x + c * y];
    Placed::new(p, b.type_idx, b.theta + angle, offset)
}

fn inventory(problem: &Problem, parts: &[Placed], n: usize) -> bool {
    if n == 0 || parts.is_empty() {
        return false;
    }
    let mut counts = vec![0; problem.types.len()];
    for a in parts {
        if a.type_idx >= counts.len() || !a.theta.is_finite() || !a.bbox.iter().all(|v| v.is_finite()) {
            return false;
        }
        counts[a.type_idx] += 1usize;
    }
    counts
        .iter()
        .zip(&problem.types)
        .all(|(&k, p)| p.quantity.checked_mul(n) == Some(k))
}

fn envelope(parts: &[Placed]) -> [f64; 2] {
    parts
        .iter()
        .fold([f64::INFINITY, f64::NEG_INFINITY], |[l, r], q| {
            [l.min(q.bbox[0]), r.max(q.bbox[2])]
        })
}

fn anchor(problem: &Problem, parts: &mut [Placed]) -> f64 {
    let [l, r] = envelope(parts);
    for p in parts {
        *p = Placed::new(problem, p.type_idx, p.theta, [p.t[0] + GUARD - l, p.t[1]]);
    }
    (r - l + 2. * GUARD).max(problem.length)
}

impl Outline<'_> {
    /// The return value is the best independently checked set of poses on
    /// the longer strip. Only a true sheet fit ever reaches the writer.
    pub(crate) fn contract_rigid(
        &mut self,
        strip: &SPSolution,
        n: usize,
        until: Instant,
    ) -> Option<Vec<Placed>> {
        if self.best_n >= n || Instant::now() >= until {
            return None;
        }
        let parts = crate::output::placed_from_solution(&self.problem, self.shift, strip);
        self.contract_parts(parts, n, until)
    }

    // The physical extent can fit before the optimization wall does.
    // Account for any unused space at the left border, then recheck the
    // precise transform and jitter used by the normal output function.
    fn capture_fit(&mut self, parts: &[Placed], n: usize) -> Option<Vec<Placed>> {
        let [l, r] = envelope(parts);
        let free = self.problem.length - (r - l);
        if free < 0. {
            return None;
        }
        let offset = if l >= 0. && r <= self.problem.length {
            0.
        } else {
            0.5 * free - l
        };
        let shifted = parts
            .iter()
            .map(|p| Placed::new(&self.problem, p.type_idx, p.theta, [p.t[0] + offset, p.t[1]]))
            .collect::<Vec<_>>();
        let output = jitter(&self.problem, &shifted);
        if !validate(&self.problem, &output).ok.iter().all(|&v| v) {
            return None;
        }
        self.best_n = n;
        self.pending = Some(shifted);
        self.flush();
        Some(output)
    }

    fn contract_parts(&mut self, mut current: Vec<Placed>, n: usize, until: Instant) -> Option<Vec<Placed>> {
        let start = Instant::now();
        if start >= until || self.best_n >= n || !inventory(&self.problem, &current, n) {
            return None;
        }
        let mut work = self.problem.clone();
        work.length = anchor(&self.problem, &mut current);
        let target = self.problem.length;
        let before = work.length;
        let mut saved = None;
        let (mut steps, mut accepts, mut constraints, mut solve) = (0, 0, 0, 0.);
        let mut radius = 4.;
        if let Some(fit) = self.capture_fit(&current, n) {
            return Some(fit);
        }
        let mut best_length = f64::INFINITY;
        for _ in 0..48 {
            if work.length <= target
                || until.saturating_duration_since(Instant::now()) < Duration::from_millis(25)
            {
                break;
            }
            let pivots = current.iter().map(Pivot::at).collect::<Vec<_>>();
            let Some(mut rows) = active_rows(&current, &pivots, work.length, work.width, until) else {
                break;
            };
            facet::retain(&mut rows, &pivots, work.length, work.length - target, radius);
            constraints += rows.len();
            let tic = Instant::now();
            let opt = proposal(&pivots, &rows, work.length, work.length - target, radius, until);
            solve += tic.elapsed().as_secs_f64();
            steps += 1;
            let Some((d, motion)) = opt else {
                break;
            };
            if d < 0.01 && work.length - target > 0.01 {
                break;
            }
            let previous = work.length;
            let mut moved = false;
            for scale in [1., 0.5, 0.25] {
                if Instant::now() >= until {
                    break;
                }
                let mut trial = current
                    .iter()
                    .zip(&pivots)
                    .zip(&motion)
                    .map(|((p, &pivot), &v)| displace(&work, p, pivot, v, scale))
                    .collect::<Vec<_>>();
                work.length = (previous - scale * d).max(target);
                if work.length - target < 0.001 {
                    work.length = target;
                }
                let limit = until.min(Instant::now() + Duration::from_millis(95));
                if !project_outlines(&work, &mut trial, limit, true) {
                    continue;
                }
                // project_outlines checked all the jittered originals on
                // precisely work.length. Never import these into jagua.
                accepts += 1;
                moved = true;
                if let Some(fit) = self.capture_fit(&trial, n) {
                    saved = Some(fit);
                    break;
                }
                let output = jitter(&work, &trial);
                let [l, r] = envelope(&output);
                if r - l < best_length {
                    best_length = r - l;
                    saved = Some(output);
                }
                current = trial;
                radius = if scale >= 1. {
                    (1.2 * radius).min(6.)
                } else {
                    (0.65 * radius).max(0.25)
                };
                break;
            }
            if self.best_n >= n {
                break;
            }
            if !moved {
                work.length = previous;
                radius *= 0.45;
                if radius < 0.2 {
                    break;
                }
            } else if previous - work.length < 0.005 {
                break;
            }
        }
        let cost = start.elapsed().as_secs_f64();
        log::info!(
            "[RIGID] n={n} {before:.3} -> {:.3} accepted={accepts}/{steps} rows={constraints} solve={solve:.4} total={cost:.4}",
            work.length
        );
        saved
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::problem::{PieceType, Shape};
    use std::sync::Mutex;

    fn sheet(length: f64) -> Problem {
        Problem {
            length,
            width: 10.05,
            types: vec![
                PieceType {
                    id: "bar".into(),
                    quantity: 2,
                    area: 150.,
                    shape: Shape::Polygon(vec![[0., 0.], [15., 0.], [15., 10.], [0., 10.]]),
                },
                PieceType {
                    id: "button".into(),
                    quantity: 1,
                    area: 25. * std::f64::consts::PI,
                    shape: Shape::Circle(5.),
                },
            ],
        }
    }
    fn parts(p: &Problem) -> Vec<Placed> {
        vec![
            Placed::new(p, 0, 0., [0.05, 0.02]),
            Placed::new(p, 1, 0., [22.2, 5.02]),
            Placed::new(p, 0, 0., [29.15, 0.02]),
        ]
    }
    #[test]
    fn only_publish_a_complete_verified_fit_once() {
        let p = sheet(42.1);
        let input = parts(&p);
        let published = Mutex::new(0usize);
        let writer = |q: &[Placed], n: usize| {
            assert_eq!(n, 1);
            assert!(inventory(&p, q, n));
            let v = validate(&p, &jitter(&p, q));
            assert!(v.min_clearance >= GAP && v.ok.iter().all(|&x| x));
            *published.lock().unwrap() += 1;
            true
        };
        let mut step = Outline::new(&p, 0., 1);
        step.checkpoint = Some(&writer);
        let end = Instant::now() + Duration::from_secs(1);
        assert!(step.contract_parts(input[..2].to_vec(), 1, end).is_none());
        assert!(step.contract_parts(input.clone(), 1, Instant::now()).is_none());
        assert!(step.contract_parts(input.clone(), 1, end).is_some());
        assert!(step.saved(1));
        assert!(step.contract_parts(input, 1, end).is_none());
        assert_eq!(*published.lock().unwrap(), 1);
    }
    #[test]
    fn keep_a_longer_valid_strip_out_of_the_writer() {
        // Two 15 mm bars, one 10 mm button and two inter-piece gaps.
        let minimum = 40. + 2. * GAP;
        let p = sheet(minimum - 0.1);
        let mut step = Outline::new(&p, 0., 1);
        step.checkpoint = Some(&|_, _| panic!("published an overlong strip"));
        let result = step
            .contract_parts(parts(&p), 1, Instant::now() + Duration::from_secs(1))
            .unwrap();
        let [l, r] = envelope(&result);
        assert!(r - l > p.length && r - l < minimum + 0.1);
        assert!(!step.saved(1));
        let check = validate(&sheet(r + 0.01), &result);
        assert!(check.ok.iter().all(|&ok| ok));
    }
    #[test]
    fn motion_is_rotation_about_the_bounding_box_center() {
        let p = sheet(45.);
        let x = parts(&p);
        let a = &x[0];
        let v = Pivot::at(a);
        let b = displace(&p, a, v, [2., -1., std::f64::consts::FRAC_PI_2 / v.inv], 1.);
        let h = Pivot::at(&b);
        assert!((h.center[0] - v.center[0] - 2.).abs() < 1e-9);
        assert!((h.center[1] - v.center[1] + 1.).abs() < 1e-9);
        assert!((b.bbox[2] - b.bbox[0] - 10.).abs() < 1e-9);
        assert!((b.bbox[3] - b.bbox[1] - 15.).abs() < 1e-9);
    }

    #[test]
    fn moving_wall_and_contact_linearizations_hold_for_mixed_shapes() {
        let p = sheet(42.1);
        let q = parts(&p);
        let views = q.iter().map(Pivot::at).collect::<Vec<_>>();
        let end = Instant::now() + Duration::from_secs(1);
        let w = envelope(&q)[1] + 0.01;
        let rows = active_rows(&q, &views, w, p.width, end).unwrap();
        let (step, dir) = proposal(&views, &rows, w, w - p.length, 4., end).unwrap();
        assert!(step > 2. && step <= w - p.length);
        assert!(dir[2][0] < -1.9);
        let mut right = false;
        for r in &rows {
            let b = if r.b == q.len() {
                right |= r.jb == RIGHT;
                [step, 0., 0.]
            } else {
                dir[r.b]
            };
            let achieved = super::super::super::dot(r.ja, dir[r.a]) + super::super::super::dot(r.jb, b);
            assert!(achieved + 1e-4 >= r.rhs, "predicted {achieved} below {}", r.rhs);
        }
        assert!(right);
    }
    #[test]
    fn reducing_length_does_not_change_the_requested_inventory() {
        let p = sheet(46.);
        let mut x = parts(&p);
        let mut step = Outline::new(&p, 0., 1);
        let end = Instant::now() + Duration::from_secs(1);
        // Same total number of parts but a different mix.
        x[1] = Placed::new(&p, 0, 0., [16.1, 0.02]);
        assert!(step.contract_parts(x, 1, end).is_none());
        assert!(!step.saved(1));
    }
}
