//! Bounded CPU and CUDA proposals. Every proposal comes back in the
//! input coordinate system and must pass the same original-outline checks.
use super::{Outline, Placed, Problem, polish};
use crate::problem::Shape;
use jagua_rs::probs::spp::entities::SPSolution;
#[path = "cpu.rs"]
mod cpu;
#[cfg(iu_cuda)]
use std::sync::atomic::{AtomicBool, Ordering};
use std::time::{Duration, Instant};

const CELL: f32 = 0.5;
// Extra motion outside a pure strip contraction, in millimetres.
const TRAVEL: f32 = 24.0;
const GRID_LIMIT: usize = 32_000_000;
const LANES: i32 = 16;
const ITERATIONS: i32 = 2048;
#[cfg(iu_cuda)]
static DISABLED: AtomicBool = AtomicBool::new(false);

// ABI shared with cuda/model.h. Lengths are checked before the FFI call.
#[repr(C)]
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
#[repr(C)]
#[derive(Default, Clone, Copy)]
struct Pose {
    x: f32,
    y: f32,
    angle: f32,
    kind: i32,
}

#[repr(C)]
#[derive(Default, Clone, Copy)]
struct Score {
    energy: f32,
    worst: f32,
}

#[repr(C)]
#[derive(Default)]
struct Stats {
    workspace: u64,
    steps: i32,
    line: i32,
    setup_ms: f32,
    elapsed_ms: f32,
}

#[repr(C)]
struct Params {
    kinds: i32,
    points: i32,
    pieces: i32,
    pairs: i32,
    cells: i32,
    lanes: i32,
    steps: i32,
    seed: u32,
    width: f32,
    height: f32,
    excess: f32,
    cell: f32,
    travel: f32,
}
const _: () = {
    assert!(size_of::<Map>() == 44 && size_of::<Pose>() == 16);
    assert!(size_of::<Params>() == 52 && size_of::<Stats>() == 24);
    assert!(size_of::<Score>() == 8);
};

#[cfg(iu_rust_cuda)]
mod rust_launch {
    use super::{Map, Params, Pose, Score, Stats};
    include!(concat!(env!("IU_CUDA_SRC"), "/compress.rs"));
}
#[cfg(iu_rust_cuda)]
use rust_launch::iu_compress;
#[cfg(all(iu_cuda, not(iu_rust_cuda)))]
unsafe extern "C" {
    fn iu_compress(
        module: *const u8,
        uuid: *const u8,
        params: *const Params,
        shapes: *const Map,
        vertices: *const [f32; 2],
        poses: *const Pose,
        pairs: *const [i32; 2],
        result: *mut Pose,
        scores: *mut Score,
        budget_ms: f32,
        stats: *mut Stats,
    ) -> i32;
}

#[cfg(iu_cuda)]
#[repr(align(16))]
struct Module<const N: usize>([u8; N]);
#[cfg(iu_cuda)]
const IMAGE: &[u8] = include_bytes!(concat!(env!("OUT_DIR"), "/compress.fatbin"));
#[cfg(iu_cuda)]
static BINARY: Module<{ IMAGE.len() }> =
    Module(*include_bytes!(concat!(env!("OUT_DIR"), "/compress.fatbin")));

/// Refuse ordinals, lists, UUID prefixes and a missing explicit opt-in.
#[cfg(any(test, iu_cuda))]
fn uuid(visible: &str, selected: &str) -> Option<[u8; 16]> {
    if visible != selected {
        return None;
    }
    let bytes = visible.strip_prefix("GPU-")?.as_bytes();
    if bytes.len() != 36 {
        return None;
    }
    let mut value = [0u8; 16];
    let mut j = 0;
    for (i, &ch) in bytes.iter().enumerate() {
        if matches!(i, 8 | 13 | 18 | 23) {
            if ch != b'-' {
                return None;
            }
        } else {
            let digit = (ch as char).to_digit(16)? as u8;
            value[j / 2] = (value[j / 2] << 4) | digit;
            j += 1;
        }
    }
    Some(value)
}

pub(crate) enum Device {
    Cpu(usize),
    #[cfg(iu_cuda)]
    Cuda(std::fs::File, [u8; 16]),
}

pub(crate) fn reserve(threads: usize) -> Option<Device> {
    // A busy shared GPU should not change the established GPU search schedule.
    #[cfg(iu_cuda)]
    if std::env::var_os("IU_CUDA_UUID").is_some() {
        return reserve_gpu();
    }
    Some(Device::Cpu(threads.max(1)))
}

#[cfg(iu_cuda)]
fn reserve_gpu() -> Option<Device> {
    if DISABLED.load(Ordering::Relaxed) {
        return None;
    }
    let id = uuid(&std::env::var("CUDA_VISIBLE_DEVICES").ok()?, &std::env::var("IU_CUDA_UUID").ok()?)?;
    // The runner supplies one shared, empty file. This lease covers driver
    // initialization, all allocations, kernel work and private context teardown.
    // No other job waits here or exchanges any instance or solution data.
    let path = std::path::PathBuf::from(std::env::var_os("IU_CUDA_GATES")?).join("0");
    let gate = std::fs::File::options().read(true).write(true).open(path).ok()?;
    gate.try_lock().ok()?;
    Some(Device::Cuda(gate, id))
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
        let device = reserve(self.threads)?;
        let input = build(&self.problem, self.shift);
        let batch = Batch::new(&self.problem, &input, n, excess)?;
        let size = input.len();
        let p = Params {
            kinds: batch.maps.len() as i32,
            points: batch.vertices.len() as i32,
            pieces: size as i32,
            pairs: batch.pairs.len() as i32,
            cells: batch.cells as i32,
            lanes: LANES,
            steps: ITERATIONS,
            seed: (seed ^ (seed >> 32)) as u32,
            width: self.problem.length as f32,
            height: self.problem.width as f32,
            excess,
            cell: CELL,
            travel: TRAVEL,
        };
        let mut result = vec![Pose::default(); size * LANES as usize];
        let mut scores = vec![Score::default(); LANES as usize];
        let mut stats = Stats::default();
        let budget = deadline
            .saturating_duration_since(Instant::now())
            .saturating_sub(Duration::from_secs(1))
            .min(Duration::from_secs(3));
        if budget < Duration::from_millis(500) {
            return None;
        }
        let backend = match device {
            Device::Cpu(threads) => {
                let start = Instant::now();
                stats.steps = batch.run_cpu(&p, threads, start + budget, &mut result, &mut scores);
                if stats.steps == 0 { return None; }
                stats.elapsed_ms = start.elapsed().as_secs_f32() * 1000.;
                "CPU"
            }
            #[cfg(iu_cuda)]
            Device::Cuda(gate, id) => {
                // SAFETY: every length in Params comes from its corresponding
                // slice. The blocking driver call retains no Rust pointer and
                // destroys its private context before releasing the gate.
                let rc = unsafe {
                    iu_compress(
                        BINARY.0.as_ptr(),
                        id.as_ptr(),
                        &p,
                        batch.maps.as_ptr(),
                        batch.vertices.as_ptr(),
                        batch.poses.as_ptr(),
                        batch.pairs.as_ptr(),
                        result.as_mut_ptr(),
                        scores.as_mut_ptr(),
                        budget.as_secs_f32() * 1000.,
                        &mut stats,
                    )
                };
                drop(gate);
                if rc != 0 {
                    log::warn!(
                        "[CUDA] CPU fallback rc={rc} line={} steps={} ms={:.2}",
                        stats.line,
                        stats.steps,
                        stats.elapsed_ms
                    );
                    if rc != -4 {
                        DISABLED.store(true, Ordering::Relaxed);
                    }
                    return Some(false);
                }
                "CUDA"
            }
        };
        let mut order: Vec<usize> = (0..scores.len()).collect();
        order.sort_by(|&i, &j| scores[i].energy.total_cmp(&scores[j].energy));
        let lead = scores[order[0]];
        log::info!(
            "[{backend}] n={n} over={excess:.3} mm parts={size} pairs={} lanes={} steps={} bytes={} setup_ms={:.2} ms={:.2} loss={:.5} peak={:.5} action={action}",
            p.pairs,
            p.lanes,
            stats.steps,
            stats.workspace,
            stats.setup_ms,
            stats.elapsed_ms,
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
                log::info!("[{backend}] verified n={n} lane={i} saved={}", self.saved(n));
                return Some(self.saved(n));
            }
        }
        Some(false)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::problem::PieceType;
    use std::sync::atomic::Ordering;
    #[test]
    fn only_one_explicit_full_uuid_is_eligible() {
        let id = "GPU-01234567-89ab-cdef-0123-456789abcdef";
        assert_eq!(uuid(id, id).unwrap()[0], 1);
        for bad in ["", "0", "1,2", "GPU-012345", "GPU-01234567-89ab-0000-0123-456789abcdef"] {
            assert!(uuid(id, bad).is_none());
            assert!(uuid(bad, id).is_none());
        }
        assert!(uuid(&format!("{id},{id}"), &format!("{id},{id}")).is_none());
    }
    #[test]
    #[cfg_attr(iu_cuda, ignore = "requires the selected CUDA device and an uncontested gate")]
    fn device_result_passes_exact_validation_and_publishes_once() {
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
        #[cfg(iu_cuda)]
        {
            let _lease = reserve_gpu().expect("CUDA acceptance test needs a free lease");
            assert!(fine.batch_compress(&layout, 2, 8., until, 19).is_none());
        }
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
