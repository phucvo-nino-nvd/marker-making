use super::{Layout, Model};
use crate::Request;
use jagua_rs::geometry::{
    DTransformation as Dt, Transformation,
    fail_fast::SPSurrogateConfig,
    geo_traits::TransformableFrom,
    primitives::{Circle, Point, Rect, SPolygon},
};
use jagua_rs::probs::spp::entities::SPProblem;
use sparrow::eval::{
    sample_eval::{SampleEval, SampleEvaluator},
    sep_evaluator::SeparationEvaluator,
};
use sparrow::quantify::tracker::CollisionTracker;
use std::f32::consts::PI;
use std::time::{Duration, Instant};

fn stock(dst: &mut [Point], src: &[Point], t: &Transformation) -> Rect {
    assert_eq!(dst.len(), src.len());
    for (p, q) in dst.iter_mut().zip(src) {
        p.transform_from(q, t);
    }
    SPolygon::generate_bounding_box(dst)
}

fn assert_same(a: &[Point], b: &[Point], aa: Rect, bb: Rect) {
    let bits = |p: &Point| [p.0.to_bits(), p.1.to_bits()];
    assert_eq!(a.len(), b.len());
    for (i, (p, q)) in a.iter().zip(b).enumerate() {
        assert_eq!(bits(p), bits(q), "vertex {i}");
    }
    let bbox = |r: Rect| [r.x_min, r.y_min, r.x_max, r.y_max].map(f32::to_bits);
    assert_eq!(bbox(aa), bbox(bb));
}

fn transforms() -> Vec<Transformation> {
    [0., -0., PI, -PI, 0.7].into_iter().flat_map(|angle| {
        [(0., 0.), (-0., -0.), (4., -10.), (1500_f32.next_down(), 0.002),
         (1500., -0.002), (1500_f32.next_up(), 0.002)]
            .map(|xy| Dt::new(angle, xy).compose())
    }).collect()
}

fn tails() -> Vec<Vec<Point>> {
    (3..=19).map(|n| {
        let mut v = vec![Point(-0., 0.), Point(12., -0.), Point(8., 10.)];
        for i in 3..n {
            v.push(Point(if i % 2 == 0 { 0. } else { -0. }, 10. / i as f32));
        }
        v
    }).collect()
}

fn check_kernel(src: &[Point], kernel: impl Fn(&mut [Point], &[Point], &Transformation) -> Rect) {
    let mut expected = src.to_vec();
    let mut actual = src.to_vec();
    for t in transforms() {
        let a = stock(&mut expected, src, &t);
        let b = kernel(&mut actual, src, &t);
        assert_same(&expected, &actual, a, b);
    }
}

#[test]
fn phase4c_bits_tails_and_signed_zero() {
    for src in tails() {
        check_kernel(&src, SPolygon::transform_vertices_avx);
    }
}

#[test]
fn phase4c_reflection_reuse_and_surrogate() {
    let mut poly = SPolygon::new(vec![
        Point(0., 0.), Point(9., 0.), Point(10., 4.), Point(4., 2.), Point(-0., 4.),
    ]).unwrap();
    poly.generate_surrogate(SPSurrogateConfig {
        n_pole_limits: [(4, 0.), (3, 0.75), (2, 0.85)],
        ff_pole_area_ratio: 0.75,
    }).unwrap();
    let circle = |p: Circle| [p.center.0, p.center.1, p.radius].map(f32::to_bits);
    let (mut a, mut b) = (poly.clone(), poly.clone());
    for reflected in [false, true, true, false] {
        for angle in [0., PI, 0.7] {
            let t = Dt::new(angle, (8., -4.)).with_reflection(reflected).compose();
            a.transform_from(&poly, &t);
            b.transform_from_avx(&poly, &t);
            assert_same(a.vertices(), b.vertices(), a.bbox(), b.bbox());
            assert_eq!(circle(a.poi()), circle(b.poi()));
            let (sa, sb) = (a.surrogate(), b.surrogate());
            assert_eq!(sa.convex_hull_indices, sb.convex_hull_indices);
            assert_eq!(sa.poles.len(), sb.poles.len());
            for (&p, &q) in sa.poles.iter().zip(&sb.poles) {
                assert_eq!(circle(p), circle(q));
            }
        }
    }
}

// Two copies separated by 4 mm. Evaluate a fixed list across the neighbour
// and wall, preserving both the search transform and loss bound per sample.
fn fixture(shape: Vec<[f64; 2]>) -> SPProblem {
    let req = Request {
        width: 1500., seconds: 1., threads: 1, seed: 223, shapes: vec![shape],
        items: vec![(0, -1), (0, -1)], initial: None,
    };
    let layout = Layout::new(&req).unwrap();
    let model = Model::new(&layout, Instant::now() + Duration::from_secs(20), true).unwrap();
    model.load(&layout, &[(4., 4., 0), (layout.shape(0).w + 8., 4., 0)], 0.).unwrap()
}

fn samples(prob: &SPProblem) -> Vec<(Dt, Option<SampleEval>)> {
    let item = prob.layout().placed_items().values().next().unwrap();
    let (x, y) = item.d_transf().translation();
    let contact = x + 4.;
    let mut v = Vec::new();
    for angle in [0., PI] {
        for tx in [x - 8., x, contact.next_down(), contact, contact.next_up(), x + 7., x + 32., 2.*x] {
            for bound in [None, Some(SampleEval::Clear { loss: 0. }),
                          Some(SampleEval::Collision { loss: 0.1 })] {
                v.push((Dt::new(angle, (tx, y)), bound));
            }
        }
    }
    v
}

fn evaluators<'a>(prob: &'a SPProblem, tracker: &'a CollisionTracker) -> [SeparationEvaluator<'a>; 2] {
    let layout = prob.layout();
    let (pk, p) = layout.placed_items().iter().next().unwrap();
    [false, true].map(|avx| {
        SeparationEvaluator::new(layout, p.item(), pk, tracker).with_vertex_avx(avx)
    })
}

fn check_samples(prob: &SPProblem) {
    let tracker = CollisionTracker::new(prob.layout());
    let [mut stock, mut simd] = evaluators(prob, &tracker);
    let code = |v: SampleEval| match v {
        SampleEval::Invalid => (0, 0),
        SampleEval::Clear { loss } => (1, loss.to_bits()),
        SampleEval::Collision { loss } => (2, loss.to_bits()),
    };
    let mut seen = [false; 3];
    for (dt, limit) in samples(prob) {
        let expected = code(stock.evaluate_sample(dt, limit));
        assert_eq!(expected, code(simd.evaluate_sample(dt, limit)), "{dt:?} {limit:?}");
        seen[expected.0] = true;
    }
    assert!(seen[1] && seen[2], "fixture must include clear and collision samples");
}

#[test]
fn phase4c_near_contact_and_early_exit() {
    check_samples(&fixture(vec![[0., 0.], [80., 0.], [80., 40.], [0., 40.]]));
}

#[cfg(all(target_os = "linux", target_arch = "x86_64"))]
mod linux {
    use super::*;
    use std::ffi::{CString, c_char, c_int, c_void};
    use std::hint::black_box;
    use std::path::Path;

    // Only the ignored benchmark loads the explicit comparison library. No
    // native dependency is added to strip or to the normal test invocation.
    type Kernel = unsafe extern "C" fn(*const u8, *mut u8, usize, *const f32, *mut f32);
    #[link(name = "dl")]
    unsafe extern "C" {
        fn dlopen(path: *const c_char, flags: c_int) -> *mut c_void;
        fn dlsym(handle: *mut c_void, name: *const c_char) -> *mut c_void;
    }

    fn library() -> [Kernel; 2] {
        let path = CString::new(std::env::var("IU_C_AVX_LIB").unwrap()).unwrap();
        // SAFETY: the benchmark requires our avx.cpp library with these exact
        // signatures. Keep the handle loaded until the test process exits.
        unsafe {
            let lib = dlopen(path.as_ptr(), 2);
            assert!(!lib.is_null(), "cannot open {path:?}");
            [c"iu_avx", c"iu_empty"].map(|name| {
                let p = dlsym(lib, name.as_ptr());
                assert!(!p.is_null(), "symbol missing: {name:?}");
                std::mem::transmute::<*mut c_void, Kernel>(p)
            })
        }
    }

    fn cpp(k: Kernel, dst: &mut [Point], src: &[Point], t: &Transformation) -> Rect {
        assert_eq!(src.len(), dst.len());
        let m = t.matrix();
        let [a, b, c] = m[0].map(|v| v.into_inner());
        let [d, e, f] = m[1].map(|v| v.into_inner());
        let coefficients = [a, b, c, d, e, f];
        let mut r = [1., 1., 2., 2.]; // valid sentinel for the no-op control
        // SAFETY: disjoint repr(C) point buffers, six matrix coefficients,
        // four outputs. AVX checked by the benchmark before loading the library.
        unsafe {
            k(src.as_ptr().cast(), dst.as_mut_ptr().cast(), src.len(),
              coefficients.as_ptr(), r.as_mut_ptr());
        }
        if r.contains(&0.) {
            return SPolygon::generate_bounding_box(dst);
        }
        Rect::try_new(r[0], r[1], r[2], r[3]).unwrap()
    }

    fn corpus() -> (Vec<Vec<Point>>, Vec<[f64; 2]>) {
        #[derive(serde::Deserialize)]
        struct Piece { vertices: Vec<[f64; 2]> }
        #[derive(serde::Deserialize)]
        struct Order { pieces: Vec<Piece> }
        let dir = Path::new(env!("CARGO_MANIFEST_DIR")).join("../data/orders");
        let mut files: Vec<_> = std::fs::read_dir(dir).unwrap()
            .map(|e| e.unwrap().path())
            .filter(|p| p.extension().is_some_and(|s| s == "json")).collect();
        files.sort();
        assert_eq!(files.len(), 11);
        let mut polygons = Vec::new();
        let mut fixture_shape = None;
        for file in files {
            let order: Order = serde_json::from_slice(&std::fs::read(&file).unwrap()).unwrap();
            if file.ends_with("228.json") {
                fixture_shape = Some(order.pieces[0].vertices.clone());
            }
            for p in order.pieces {
                polygons.push(p.vertices.into_iter().map(|[x, y]| Point(x as f32, y as f32)).collect());
            }
        }
        (polygons, fixture_shape.unwrap())
    }

    const REPS: usize = 160;
    const SAMPLES: usize = 4000;
    fn time_kernel(polys: &[Vec<Point>], kernel: impl Fn(&mut [Point], &[Point], &Transformation) -> Rect) -> f64 {
        let mut dst = vec![Point(0., 0.); polys.iter().map(Vec::len).max().unwrap()];
        let ts = [0., PI].map(|a| Dt::new(a, (1732.52, 827.31)).compose());
        let start = Instant::now();
        for _ in 0..REPS {
            for p in polys {
                for t in &ts {
                    let out = &mut dst[..p.len()];
                    black_box(kernel(out, black_box(p), black_box(t)));
                    black_box(&*out);
                }
            }
        }
        start.elapsed().as_nanos() as f64 / (REPS * polys.len() * ts.len()) as f64
    }

    #[test]
    #[ignore = "requires IU_C_AVX_LIB built from phase4c/rust/avx.cpp"]
    fn phase4c_bench() {
        assert!(std::is_x86_feature_detected!("avx"));
        let [avx, empty] = library();
        let (polys, shape) = corpus();
        let edge_cases = tails();
        for src in polys.iter().chain(&edge_cases) {
            check_kernel(src, SPolygon::transform_vertices_avx);
            check_kernel(src, |dst, src, t| cpp(avx, dst, src, t));
        }
        let prob = fixture(shape);
        check_samples(&prob);
        let tracker = CollisionTracker::new(prob.layout());
        let moves = samples(&prob);
        let vertices: usize = polys.iter().map(Vec::len).sum();
        println!("\n4c corpus orders=11 polygons={} vertices={vertices} extra={} transforms={} kernel_calls={} sample_calls={}",
            polys.len(), edge_cases.len(), transforms().len(), REPS * polys.len() * 2, SAMPLES * moves.len());
        for round in 0..=8 {
            let mut ns = [0_f64; 4];
            for i in 0..4 {
                let k = (i + round) % 4;
                ns[k] = match k {
                    0 => time_kernel(&polys, stock),
                    1 => time_kernel(&polys, SPolygon::transform_vertices_avx),
                    2 => time_kernel(&polys, |d, s, t| cpp(avx, d, s, t)),
                    _ => time_kernel(&polys, |d, s, t| cpp(empty, d, s, t)),
                };
            }
            let mut evals = evaluators(&prob, &tracker);
            let mut sep = [0_f64; 2];
            for i in 0..2 {
                let k = (i + round) % 2;
                let start = Instant::now();
                for _ in 0..SAMPLES {
                    for &(dt, bound) in &moves {
                        black_box(evals[k].evaluate_sample(black_box(dt), black_box(bound)));
                    }
                }
                sep[k] = start.elapsed().as_nanos() as f64 / (SAMPLES * moves.len()) as f64;
                assert_eq!(evals[k].n_evals(), SAMPLES * moves.len());
            }
            if round != 0 {
                println!("4c_ns round={round} stock={:.3} rust={:.3} cpp_ffi={:.3} empty_ffi={:.3} eval_stock={:.3} eval_rust={:.3}",
                         ns[0], ns[1], ns[2], ns[3], sep[0], sep[1]);
            }
        }
    }
}

// Compare every search sample in a diagnostic replay. Separately time the
// unmodified production worker, checking its state against that same replay.
#[cfg(target_arch = "x86_64")]
mod trajectory {
    use super::*;
    use rand::{Rng, SeedableRng, prelude::SliceRandom, rngs::Xoshiro256PlusPlus};
    use sparrow::{config::DEFAULT_SPARROW_CONFIG, optimizer::separator::Separator,
                  sample::search::search_placement};
    use std::process::Command;

    const SWEEPS: usize = 16;
    const CHILD: &str = "IU_C_WORKER_CHILD_SEED";

    fn problem() -> SPProblem {
        #[derive(serde::Deserialize)]
        struct Piece { id: String, size: String, vertices: Vec<[f64; 2]> }
        #[derive(serde::Deserialize)]
        struct Order { pieces: Vec<Piece> }
        let file = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("../data/orders/228.json");
        let order: Order = serde_json::from_slice(&std::fs::read(file).unwrap()).unwrap();
        let shapes = ["BK", "BK-DX", "FRP", "FRT"].map(|id| {
            order.pieces.iter().find(|p| p.size == "S" && p.id == id).unwrap().vertices.clone()
        });
        // Dense overlapping starting layout, designed to exercise separation.
        // No claim that this is a feasible garment order or a production trace.
        let mut poses = Vec::new();
        let mut items = Vec::new();
        for col in 0..6 {
            for row in 0..4 {
                items.push(((col + row) % 4, -1));
                poses.push((4. + 600. * col as f64, 4. + 340. * row as f64,
                            if (col + row) % 2 == 0 { 0 } else { 180 }));
            }
        }
        let req = Request {
            width: 1500., seconds: 1., threads: 1, seed: 223,
            shapes: shapes.into(), items, initial: None,
        };
        let layout = Layout::new(&req).unwrap();
        let model = Model::new(&layout, Instant::now() + Duration::from_secs(20), true).unwrap();
        model.load(&layout, &poses, 0.).unwrap()
    }

    fn pose(dt: Dt) -> [u32; 4] {
        let (x, y) = dt.translation();
        [x.to_bits(), y.to_bits(), dt.rotation().to_bits(), dt.reflected as u32]
    }

    fn outcome(value: Option<SampleEval>) -> [u32; 2] {
        match value {
            None => [0, 0],
            Some(SampleEval::Invalid) => [1, 0],
            Some(SampleEval::Clear { loss }) => [2, loss.to_bits()],
            Some(SampleEval::Collision { loss }) => [3, loss.to_bits()],
        }
    }

    struct Recorded<'a, 'b>(SeparationEvaluator<'a>, &'b mut Vec<u32>);
    impl SampleEvaluator for Recorded<'_, '_> {
        fn evaluate_sample(&mut self, dt: Dt, bound: Option<SampleEval>) -> SampleEval {
            let result = self.0.evaluate_sample(dt, bound);
            self.1.extend(pose(dt));
            self.1.extend(outcome(bound));
            self.1.extend(outcome(Some(result)));
            result
        }
        fn n_evals(&self) -> usize { self.0.n_evals() }
    }

    #[derive(Default, serde::Serialize, serde::Deserialize)]
    struct Run {
        evals: usize,
        moves: usize,
        sweeps: usize,
        solved: bool,
        ns: u64,
        state: Vec<u32>,
        samples: Vec<u32>,
    }

    // Some(mode) records the production search and move_item calls under an
    // explicit mode. None calls move_items itself with the process environment.
    fn run(prob: &SPProblem, seed: u64, mode: Option<bool>) -> Run {
        let mut config = DEFAULT_SPARROW_CONFIG.expl_cfg.separator_config;
        config.n_workers = 1;
        config.max_threads = 1;
        let mut sep = Separator::new(prob.clone(), Xoshiro256PlusPlus::seed_from_u64(seed), config);
        let mut worker = sep.workers.pop().unwrap();
        let mut run = Run::default();
        assert!(worker.ct.get_total_loss() > 0.);
        for _ in 0..SWEEPS {
            let (moves, evals) = if let Some(avx) = mode {
                // Mirror worker.move_items only to inject the recording wrapper.
                let mut keys: Vec<_> = worker.prob.layout().placed_items().keys()
                    .filter(|&key| worker.ct.get_loss(key) > 0.).collect();
                keys.shuffle(&mut worker.rng);
                let (mut moves, mut evals) = (0, 0);
                for pk in keys {
                    if worker.ct.get_loss(pk) <= 0. { continue; }
                    let layout = worker.prob.layout();
                    let item = layout.placed_items()[pk].item();
                    let evaluator = SeparationEvaluator::new(layout, item, pk, &worker.ct)
                        .with_vertex_avx(avx);
                    let (best, count) = search_placement(layout, item, Some(pk),
                        Recorded(evaluator, &mut run.samples), worker.sample_config, &mut worker.rng);
                    let (dt, score) = best.unwrap();
                    run.samples.extend([worker.ct.pk_idx_map[pk] as u32, count as u32]);
                    run.samples.extend(pose(dt));
                    run.samples.extend(outcome(Some(score)));
                    let new_key = worker.move_item(pk, dt);
                    run.samples.extend([worker.ct.get_loss(new_key).to_bits(),
                                        worker.ct.get_weighted_loss(new_key).to_bits()]);
                    moves += 1;
                    evals += count;
                }
                (moves, evals)
            } else {
                let start = Instant::now();
                let stats = worker.move_items();
                run.ns += start.elapsed().as_nanos() as u64;
                (stats.total_moves, stats.total_evals)
            };
            run.moves += moves;
            run.evals += evals;
            run.sweeps += 1;
            let ct = &mut worker.ct;
            run.solved = ct.get_total_loss() == 0.;
            if !run.solved { ct.update_weights(); }
            let dst = &mut run.state;
            dst.extend([moves as u32, evals as u32, run.solved as u32, ct.get_total_loss().to_bits(),
                        ct.get_total_weighted_loss().to_bits()]);
            let mut rng = worker.rng.clone();
            for _ in 0..4 {
                let x = rng.next_u64();
                dst.extend([x as u32, (x >> 32) as u32]);
            }
            let placed = worker.prob.layout().placed_items();
            for (pk, piece) in placed.iter() {
                dst.extend([ct.pk_idx_map[pk] as u32, piece.item().idx() as u32]);
                dst.extend(pose(piece.d_transf()));
                dst.extend([ct.get_container_loss(pk).to_bits(), ct.get_container_weight(pk).to_bits()]);
                for other in placed.keys() {
                    dst.extend([ct.get_pair_loss(pk, other).to_bits(), ct.get_pair_weight(pk, other).to_bits()]);
                }
            }
            if run.solved { break; }
        }
        run
    }

    fn same(label: &str, expected: &[u32], actual: &[u32]) {
        for (i, (a, b)) in expected.iter().zip(actual).enumerate() {
            assert_eq!(a, b, "{label} word {i}");
        }
        assert_eq!(expected.len(), actual.len(), "{label} length");
    }

    fn checksum(words: &[u32]) -> u64 {
        words.iter().flat_map(|x| x.to_le_bytes()).fold(0xcbf29ce484222325_u64,
            |h, byte| (h ^ byte as u64).wrapping_mul(0x100000001b3))
    }

    fn timed(seed: u64, avx: usize, reference: &Run) -> u64 {
        // A fresh test process is required for each value of the LazyLock.
        let child = Command::new(std::env::current_exe().unwrap())
            .args(["phase4c_worker_trajectory", "--ignored", "--nocapture", "--test-threads=1"])
            .env(CHILD, seed.to_string()).env("IU_C_RUST", avx.to_string()).output().unwrap();
        assert!(child.status.success(), "worker seed {seed} avx {avx}: {}",
                String::from_utf8_lossy(&child.stderr));
        let output = String::from_utf8(child.stdout).unwrap();
        let line = output.lines().find_map(|s| s.strip_prefix("4C_CHILD ")).unwrap();
        let result: Run = serde_json::from_str(line).unwrap();
        same("production sweep", &reference.state, &result.state);
        assert_eq!((reference.sweeps, reference.solved, reference.moves, reference.evals),
                   (result.sweeps, result.solved, result.moves, result.evals));
        assert!(result.ns > 0);
        result.ns
    }

    #[test]
    #[ignore = "paired, fixed-work Sparrow worker replay on an AVX CPU"]
    fn phase4c_worker_trajectory() {
        assert!(std::is_x86_feature_detected!("avx"));
        let prob = problem();
        if let Ok(s) = std::env::var(CHILD) {
            let result = run(&prob, s.parse().unwrap(), None);
            println!("\n4C_CHILD {}", serde_json::to_string(&result).unwrap());
            return;
        }
        for seed in [223, 317] {
            let reference = run(&prob, seed, Some(false));
            let simd = run(&prob, seed, Some(true));
            same("sample", &reference.samples, &simd.samples);
            same("sweep", &reference.state, &simd.state);
            assert!(reference.moves >= 24 && reference.evals > 1000);
            assert_eq!(reference.samples.len(), 8 * reference.evals + 10 * reference.moves);
            println!("\n4c_worker seed={seed} sweeps={} solved={} moves={} evals={} samples={:016x} states={:016x}",
                     reference.sweeps, reference.solved, reference.moves, reference.evals,
                     checksum(&reference.samples), checksum(&reference.state));
            for round in 0..=6 {
                let mut ns = [0; 2];
                for k in [round % 2, 1 - round % 2] {
                    ns[k] = timed(seed, k, &reference);
                }
                if round != 0 {
                    println!("4c_worker_ns seed={seed} round={round} stock={} rust={}", ns[0], ns[1]);
                }
            }
        }
    }
}
