//! `nest <instance.json> <solution.json> [--time-limit SEC] [--seed N] [--threads T] [--log FILE] [-v]`
//!
//! Maximises the number of complete sets placed on the sheet (see docs/CONTRACTS.md and docs/METHOD.md).
//! The best valid solution found so far is always on disk, and a watchdog thread ends the process just before the
//! time limit, so the program never overruns and always leaves a valid answer.

mod columns;
mod compact;
mod contact;
#[cfg(iu_rust_cuda)]
mod cuda_driver {
    include!(concat!(env!("IU_CUDA_SRC"), "/driver.rs"));
}
mod engine;
mod rows;
mod geom;
mod output;
mod problem;
#[cfg(feature = "replay")]
mod replay;
mod raster;

use anyhow::{bail, Context, Result};
use engine::{Engine, EngineConfig, Found, Shared};
use geom::Placed;
use problem::{Problem, Shape, GAP};
use sparrow::optimizer::separator::FusionMode;
use std::io::Write;
use std::path::PathBuf;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

/// Instances whose area bound implies more placed pieces than this are solved as tiled blocks.
const DIRECT_MAX_ITEMS: usize = 2000;
/// Target number of pieces inside one block in block mode.
const BLOCK_ITEMS: usize = 700;

/// Best number of sets written to disk so far (read by the watchdog).
static BEST_N: AtomicUsize = AtomicUsize::new(0);

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Rotation {
    Free,
    Fixed,
    BySet,
}

struct Args {
    /// experiment: run sparrow's own optimiser on exactly this many sets and report the strip length
    native: usize,
    explore: bool,
    attempt_stall: f64,
    workers: usize,
    fusion: FusionMode,
    pool_fusion: FusionMode,
    append_choice: engine::AppendChoice,
    append_fft: bool,
    columns: bool,
    input: PathBuf,
    output: PathBuf,
    time_limit: f64,
    seed: u64,
    threads: usize,
    log: Option<PathBuf>,
    verbose: bool,
    /// force the number of tiled blocks (0 = automatic)
    blocks: usize,
    /// tile-then-refine: solve 1/`tile` of the sheet first, tile it, then refine on the full sheet (0/1 = off)
    tile: usize,
    /// fraction of the time spent on the block in tile-then-refine
    tile_frac: f64,
    /// rotation step in degrees (0 = continuous)
    rot_step: f32,
    /// with --rot-step: switch to continuous rotation after this fraction of the time, warm-started (0 = never)
    cont_after: f64,
    /// input + minimum-rectangle orientations in 90° steps
    rot_rect: bool,
    rotation: Rotation,
    /// grow by insertion into a gap of this fraction of L (0 = append)
    insert_eps: f32,
    /// independent searches sharing the threads and their best layout (1 = single search)
    portfolio: usize,
    sep_samples: Option<[usize; 3]>,
    sep_iters: Option<[usize; 2]>,
    splits: usize,
    split_free: bool,
    /// internal separation between pieces (mm), must stay a little above the compiled gap
    sep: Option<f32>,
    cap: Option<[f64; 2]>,
    intense: f32,
    simpl: f32,
    lp: Option<bool>,
    lp_stuck: bool,
    lp_prune: bool,
    lp_tau: f64,
    lp_iters: usize,
    lp_secs: f64,
    lp_tau_rel: f64,
    lp_near: Option<f64>,
    lp_solver: compact::LpSolver,
}

fn parse_args() -> Result<Args> {
    let mut pos = vec![];
    let mut a = Args {
        input: PathBuf::new(),
        output: PathBuf::new(),
        time_limit: 110.0,
        seed: 1,
        threads: std::thread::available_parallelism().map(|n| n.get()).unwrap_or(4).min(8),
        log: None,
        verbose: false,
        blocks: 0,
        tile: 0,
        tile_frac: 0.35,
        rot_step: 90.0,
        cont_after: 0.0,
        rot_rect: true,
        rotation: Rotation::Free,
        insert_eps: 0.0,
        portfolio: 1,
        native: 0,
        explore: false,
        attempt_stall: 0.0,
        workers: 0,
        fusion: FusionMode::Off,
        pool_fusion: FusionMode::Off,
        append_choice: engine::AppendChoice::Width,
        append_fft: false,
        columns: true,
        sep_samples: None,
        sep_iters: None,
        splits: 1,
        split_free: false,
        sep: None,
        cap: None,
        intense: 0.0,
        simpl: 0.0,
        lp: None,
        lp_stuck: false,
        lp_prune: false,
        lp_tau: 20.0,
        lp_iters: 8,
        lp_secs: 1.5,
        lp_tau_rel: 3.0,
        lp_near: None,
        lp_solver: compact::LpSolver::Clarabel,
    };
    let mut v25_profile = true;
    let mut it = std::env::args().skip(1);
    while let Some(arg) = it.next() {
        match arg.as_str() {
            "--time-limit" | "-t" => a.time_limit = it.next().context("--time-limit needs a value")?.parse()?,
            "--seed" | "-s" => a.seed = it.next().context("--seed needs a value")?.parse()?,
            "--threads" => a.threads = it.next().context("--threads needs a value")?.parse()?,
            "--log" => a.log = Some(it.next().context("--log needs a value")?.into()),
            "-v" | "--verbose" => a.verbose = true,
            "--blocks" => a.blocks = it.next().context("--blocks needs a value")?.parse()?,
            "--tile" => a.tile = it.next().context("--tile needs a value")?.parse()?,
            "--cont-after" => a.cont_after = it.next().context("--cont-after needs a value")?.parse()?,
            "--sep-samples" => {
                let v: Vec<usize> = it.next().context("--sep-samples needs C,F,D")?.split(',').map(str::parse).collect::<Result<_, _>>()?;
                a.sep_samples = Some(v.try_into().map_err(|_| anyhow::anyhow!("--sep-samples needs 3 numbers"))?);
            }
            "--sep-iters" => {
                let v: Vec<usize> = it.next().context("--sep-iters needs I,S")?.split(',').map(str::parse).collect::<Result<_, _>>()?;
                a.sep_iters = Some(v.try_into().map_err(|_| anyhow::anyhow!("--sep-iters needs 2 numbers"))?);
            }
            "--cap" => {
                let v: Vec<f64> = it.next().context("--cap needs MIN,MULT")?.split(',').map(str::parse).collect::<Result<_, _>>()?;
                a.cap = Some(v.try_into().map_err(|_| anyhow::anyhow!("--cap needs 2 numbers"))?);
            }
            "--intense" => a.intense = it.next().context("--intense needs a percentage")?.parse()?,
            "--lp" => a.lp = Some(true),
            "--no-lp" => {
                a.lp = Some(false);
                a.lp_stuck = false;
            }
            "--lp-stuck" => a.lp_stuck = true,
            "--lp-prune" => a.lp_prune = true,
            "--lp-tau" => a.lp_tau = it.next().context("--lp-tau needs a value")?.parse()?,
            "--lp-near" => a.lp_near = Some(it.next().context("--lp-near needs a percentage")?.parse::<f64>()? / 100.0),
            "--lp-solver" => {
                a.lp_solver = match it.next().context("--lp-solver needs microlp or clarabel")?.as_str() {
                    "microlp" => compact::LpSolver::Microlp,
                    "clarabel" => compact::LpSolver::Clarabel,
                    other => anyhow::bail!("unknown LP solver {other}"),
                }
            }
            "--lp-secs" => a.lp_secs = it.next().context("--lp-secs needs a value")?.parse()?,
            "--lp-tau-rel" => a.lp_tau_rel = it.next().context("--lp-tau-rel needs a value")?.parse()?,
            "--lp-iters" => a.lp_iters = it.next().context("--lp-iters needs a value")?.parse()?,
            "--simpl" => a.simpl = it.next().context("--simpl needs a value")?.parse()?,
            "--sep" => a.sep = Some(it.next().context("--sep needs a value")?.parse()?),
            "--splits" => a.splits = it.next().context("--splits needs a value")?.parse()?,
            "--split-free" => a.split_free = true,
            "--explore" => a.explore = true,
            "--append-fft" => a.append_fft = true,
            "--append-choice" => {
                a.append_choice = match it.next().as_deref() {
                    Some("single") => engine::AppendChoice::Single,
                    Some("width") => engine::AppendChoice::Width,
                    _ => bail!("--append-choice expects single or width"),
                };
            }
            "--no-columns" => a.columns = false,
            "--profile" => {
                v25_profile = match it.next().as_deref() {
                    Some("v24") => false,
                    Some("v25") => true,
                    Some("v27") if cfg!(feature = "speed2") => true,
                    Some("v27") => bail!("--profile v27 requires the speed2 build feature"),
                    Some("v26") if cfg!(feature = "loss-cut") => true,
                    Some("v26") => bail!("--profile v26 requires the loss-cut build feature"),
                    _ => bail!("--profile expects v24, v25, v26 or v27"),
                };
            }
            "--fuse-workers" => a.fusion = FusionMode::Apply,
            "--probe-fusion" => a.fusion = FusionMode::Probe,
            "--pool-fuse" => a.pool_fusion = FusionMode::Apply,
            "--probe-pool-fuse" => a.pool_fusion = FusionMode::Probe,
            "--workers" => a.workers = it.next().context("--workers needs a value")?.parse()?,
            "--attempt-stall" => a.attempt_stall = it.next().context("--attempt-stall needs seconds")?.parse()?,
            "--native" => a.native = it.next().context("--native needs a value")?.parse()?,
            "--portfolio" => a.portfolio = it.next().context("--portfolio needs a value")?.parse()?,
            "--insert" => a.insert_eps = it.next().context("--insert needs a value")?.parse()?,
            "--rot-rect" => a.rot_rect = true,
            "--rotation" => a.rotation = match it.next().as_deref() {
                Some("free") => Rotation::Free,
                Some("fixed") => Rotation::Fixed,
                Some("set") => Rotation::BySet,
                _ => bail!("--rotation expects free, fixed or set"),
            },
            "--no-rot-rect" => a.rot_rect = false,
            "--rot-step" => {
                // an explicit step replaces the default input + minimum-rectangle angle set
                a.rot_step = it.next().context("--rot-step needs a value")?.parse()?;
                a.rot_rect = false;
            }
            "--tile-frac" => a.tile_frac = it.next().context("--tile-frac needs a value")?.parse()?,
            s if s.starts_with('-') => bail!("unknown option {s}"),
            _ => pos.push(arg),
        }
    }
    if pos.len() != 2 {
        bail!("usage: nest <instance.json> <solution.json> [--time-limit SEC] [--seed N] [--threads T] [--log FILE] [-v]");
    }
    if v25_profile && a.pool_fusion == FusionMode::Off && a.fusion != FusionMode::Probe {
        a.pool_fusion = FusionMode::Apply;
    }
    if a.pool_fusion != FusionMode::Off {
        a.fusion = FusionMode::Apply;
    }
    a.input = pos[0].clone().into();
    a.output = pos[1].clone().into();
    if a.rotation != Rotation::Free {
        a.rot_rect = false;
        a.rot_step = if a.rotation == Rotation::Fixed { 360.0 } else { 180.0 };
        a.cont_after = 0.0;
    }
    a.threads = a.threads.max(1);
    a.portfolio = a.portfolio.min(a.threads);
    if v25_profile && a.fusion == FusionMode::Off {
        a.fusion = FusionMode::Apply;
    }
    Ok(a)
}

impl Args {
    fn lp_config(&self) -> Option<compact::LpConfig> {
        // Explicit experiment modes keep their original unrestricted, unpruned settings.
        let automatic = self.lp.is_none() && !self.lp_stuck;
        let after_feasible = self.lp.unwrap_or(automatic);
        (after_feasible || self.lp_stuck).then(|| compact::LpConfig {
            after_feasible,
            when_stuck: self.lp_stuck,
            prune: automatic || self.lp_prune,
            near: self.lp_near.unwrap_or(if automatic { 0.02 } else { f64::INFINITY }),
            tau: self.lp_tau,
            tau_rel: self.lp_tau_rel,
            max_iters: self.lp_iters,
            max_secs: self.lp_secs,
            solver: self.lp_solver,
            ..Default::default()
        })
    }
}

/// Minimal logger: sparrow / jagua-rs log through the `log` crate.
struct Logger {
    start: Instant,
    sink: Mutex<Box<dyn Write + Send>>,
}

impl log::Log for Logger {
    fn enabled(&self, m: &log::Metadata) -> bool {
        m.level() <= log::Level::Info
    }
    fn log(&self, r: &log::Record) {
        if self.enabled(r.metadata()) {
            let mut s = self.sink.lock().unwrap();
            let _ = writeln!(s, "[{:>7.2}s {:<5}] {}", self.start.elapsed().as_secs_f64(), r.level(), r.args());
        }
    }
    fn flush(&self) {
        let _ = self.sink.lock().unwrap().flush();
    }
}

/// Keeps the best validated answer on disk.
struct Writer<'a> {
    problem: &'a Problem,
    args: &'a Args,
    start: Instant,
    /// serialises writes from portfolio threads (same output and temp file)
    // A later method can start from the last complete checkpoint.
    lock: Mutex<Option<Arc<[Placed]>>>,
}

impl Writer<'_> {
    fn meta(&self, n: usize, mode: &str) -> String {
        format!(
            "{{\"solver\": \"nest-sparrow\", \"mode\": \"{mode}\", \"n\": {n}, \"time_s\": {:.3}, \"seed\": {}}}",
            self.start.elapsed().as_secs_f64(),
            self.args.seed
        )
    }

    /// Validates `placed` in f64 and writes it when it beats the best answer so far.
    /// Returns true when the layout was written and every one of its `n_internal` sets passed validation.
    fn offer(&self, placed: &[Placed], n_internal: usize, mode: &str) -> bool {
        if n_internal <= BEST_N.load(Ordering::SeqCst) {
            return false;
        }
        let ex = output::export(self.problem, placed, n_internal, self.args.rotation, |n| self.meta(n, mode));
        if ex.dropped > 0 {
            log::warn!("[MAIN] exact validation dropped {} set(s) (min clearance {:.6})", ex.dropped, ex.min_clearance);
        }
        let mut warm = self.lock.lock().unwrap();
        if ex.n <= BEST_N.load(Ordering::SeqCst) {
            return false;
        }
        if let Err(e) = output::write_atomic(&self.args.output, &ex.json) {
            log::warn!("[MAIN] could not write n={}: {e}", ex.n);
            return false;
        }
        BEST_N.store(ex.n, Ordering::SeqCst);
        // A reduced export does not necessarily correspond to the
        // original slice. Rebuild from scratch in that case.
        *warm = (ex.dropped == 0).then(|| Arc::from(placed));
        log::info!("[MAIN] wrote n={} (min clearance {:.4} mm)", ex.n, ex.min_clearance);
        ex.dropped == 0
    }
}

fn max_piece_diameter(problem: &Problem) -> f64 {
    problem
        .types
        .iter()
        .map(|t| match &t.shape {
            Shape::Circle(r) => 2.0 * r,
            Shape::Polygon(v) => {
                let mut d2: f64 = 0.0;
                for a in v {
                    for b in v {
                        d2 = d2.max((a[0] - b[0]).powi(2) + (a[1] - b[1]).powi(2));
                    }
                }
                d2.sqrt()
            }
        })
        .fold(0.0, f64::max)
}

/// Number of blocks to tile along the sheet length (1 = solve the whole sheet directly).
fn choose_blocks(problem: &Problem) -> usize {
    let items = problem.area_upper_bound() * problem.pieces_per_set();
    if items <= DIRECT_MAX_ITEMS {
        return 1;
    }
    let wanted = items.div_ceil(BLOCK_ITEMS);
    // a block must stay several pieces long, or the block edges waste too much
    let min_block_len = 3.0 * max_piece_diameter(problem);
    let max_blocks = ((problem.length + GAP) / (min_block_len + GAP)).floor().max(1.0) as usize;
    wanted.min(max_blocks).max(1)
}

/// Greedy fill then grow; every improved layout is passed to `on_found` as f64 pieces in sheet coordinates.
/// `warm` is an optional feasible layout (sheet coordinates, number of sets) to start from if it beats the greedy.
/// Experiment: sparrow's own strip-packing optimiser (LBF construction, exploration 80 %, compression 20 %) on
/// exactly `sets` complete sets. Logs the final strip length against the sheet; writes the layout if it fits.
fn run_native(problem: &Problem, cfg: EngineConfig, sets: usize, start: Instant, deadline: Instant, writer: &Writer<'_>) -> Result<()> {
    use sparrow::config::DEFAULT_SPARROW_CONFIG;
    use sparrow::util::listener::DummySolListener;
    use sparrow::util::terminator::BasicTerminator;
    let engine = Engine::new(problem, EngineConfig { demand_sets: sets, ..cfg })?;
    let total = deadline.saturating_duration_since(Instant::now());
    let mut expl = DEFAULT_SPARROW_CONFIG.expl_cfg;
    let mut cmpr = DEFAULT_SPARROW_CONFIG.cmpr_cfg;
    expl.time_limit = total.mul_f64(0.8);
    cmpr.time_limit = total.mul_f64(0.2);
    cfg.configure_workers(&mut expl.separator_config);
    cfg.configure_workers(&mut cmpr.separator_config);
    let rng = <rand::rngs::Xoshiro256PlusPlus as rand::SeedableRng>::seed_from_u64(cfg.seed);
    let mut term = BasicTerminator::new();
    let sol = sparrow::optimizer::optimize(engine.instance.clone(), rng, &mut DummySolListener, &mut term, &expl, &cmpr, None)?;
    let (w, t) = (sol.strip_width(), engine.target_width);
    println!("NATIVE sets={sets} width={w:.1} target={t:.1} gap={:.3}% time={:.1}", 100.0 * (w / t - 1.0), start.elapsed().as_secs_f64());
    if w <= t {
        let placed = output::placed_from_solution(problem, engine.shift, &sol);
        writer.offer(&placed, sets, "native");
    }
    Ok(())
}

/// A later search update may still trail a solution saved by Outline.
fn remember_best(slot: &Mutex<Option<(Vec<Placed>, usize)>>, n: usize, layout: impl FnOnce() -> Vec<Placed>) {
    let mut best = slot.lock().unwrap();
    if best.as_ref().is_none_or(|x| x.1 < n) {
        *best = Some((layout(), n));
    }
}

#[test]
fn later_equal_or_smaller_layout_does_not_replace_a_warm_start() {
    let slot = Mutex::new(None);
    remember_best(&slot, 2, Vec::new);
    remember_best(&slot, 1, || panic!("regressed"));
    remember_best(&slot, 2, || panic!("duplicate"));
    remember_best(&slot, 3, Vec::new);
    assert_eq!(slot.into_inner().unwrap().unwrap().1, 3);
}

fn run_engine(
    problem: &Problem,
    cfg: EngineConfig,
    deadline: Instant,
    warm: Option<(Vec<Placed>, usize)>,
    shared: Option<Shared>,
    on_found: impl Fn(&[Placed], usize) -> bool + Sync,
) -> Result<Option<engine::Approach>> {
    let mut engine = Engine::new(problem, cfg)?;
    engine.shared = shared;
    // Both paths must use the same sheet mapping and atomic writer.
    engine.fine.checkpoint = Some(&on_found);
    let shift = engine.shift;
    let emit = |f: &Found| {
        on_found(&output::placed_from_solution(problem, shift, &f.sol), f.n);
    };
    // The first stack and incremental fill are independent. The
    // writer keeps the larger count when the two routes differ.
    if let Some(first) = engine.first_rows(deadline)? {
        emit(&first);
    }
    let greedy = engine.greedy_fill(deadline, emit)?;
    let mut start = if greedy.n > 0 { engine.greedy_global(greedy, deadline, emit)? } else { greedy };
    if let Some((placed, n)) = warm {
        if n > start.n {
            match engine.from_placed(&placed, n, deadline)? {
                Some(found) => {
                    log::info!("[MAIN] warm start from tiled layout with {n} sets");
                    start = found;
                }
                None => log::warn!("[MAIN] tiled warm start could not be loaded collision free"),
            }
        }
    }
    // grow also from n = 0: the greedy sampler can miss the few rotations at which a large set fits
    let result = engine.grow(start, deadline, emit);
    engine.fine.flush();
    result?;
    Ok(engine.close)
}

/// Sub-sheet of length L_b such that `k` of them, GAP (+ margin) apart, fill the sheet; and the tiling function.
fn block_layout(problem: &Problem, k: usize) -> (Problem, f64) {
    let pitch_gap = GAP + 0.02;
    let lb = ((problem.length - (k - 1) as f64 * pitch_gap) / k as f64).floor();
    (Problem { length: lb, width: problem.width, types: problem.types.clone() }, lb + pitch_gap)
}

fn tile(problem: &Problem, block: &[Placed], k: usize, pitch: f64) -> Vec<Placed> {
    let mut all = Vec::with_capacity(block.len() * k);
    for j in 0..k {
        let dx = j as f64 * pitch;
        all.extend(block.iter().map(|p| Placed::new(problem, p.type_idx, p.theta, [p.t[0] + dx, p.t[1]])));
    }
    all
}

fn main() -> Result<()> {
    if std::env::args().nth(1).as_deref() == Some("--print-gap-mm") {
        println!("{GAP}");
        return Ok(());
    }
    #[cfg(feature = "replay")]
    if std::env::args().nth(1).as_deref() == Some("--replay") {
        return replay::run();
    }
    let start = Instant::now();
    let args = parse_args()?;
    if args.verbose || args.log.is_some() {
        let sink: Box<dyn Write + Send> = match &args.log {
            Some(p) => Box::new(std::fs::File::create(p)?),
            None => Box::new(std::io::stderr()),
        };
        log::set_logger(Box::leak(Box::new(Logger { start, sink: Mutex::new(sink) }))).ok();
        log::set_max_level(log::LevelFilter::Info);
    }

    // Hard stop: the best answer is already on disk (atomic writes), so leaving abruptly is safe.
    let hard_stop = Duration::from_secs_f64((args.time_limit - 0.3).max(0.2));
    std::thread::spawn(move || {
        std::thread::sleep(hard_stop.saturating_sub(start.elapsed()));
        println!("RESULT n={} time={:.3} watchdog=1", BEST_N.load(Ordering::SeqCst), start.elapsed().as_secs_f64());
        let _ = std::io::stdout().flush();
        std::process::exit(0);
    });
    // Soft deadline for the search loops.
    let deadline = start + Duration::from_secs_f64((args.time_limit - 1.5).max(0.1));

    let problem = Problem::load(&args.input)?;
    let writer = Writer { problem: &problem, args: &args, start, lock: Mutex::new(None) };
    output::write_atomic(&args.output, &output::empty_solution(&writer.meta(0, "empty")))?;
    let directional = args.rotation != Rotation::Free;
    if let Some((_, t)) = problem.types.iter().enumerate().find(|&(i, t)| {
        if directional {
            // A half turn preserves both extents. Exact edge contact is legal.
            let [x0, y0, x1, y1] = Placed::new(&problem, i, 0.0, [0.0; 2]).bbox;
            x1 - x0 > problem.length + 1e-9 || y1 - y0 > problem.width + 1e-9
        } else {
            !t.fits_sheet(problem.length, problem.width)
        }
    }) {
        log::info!("[MAIN] piece {} cannot fit at any allowed angle: the only valid answer is n = 0", t.id);
        println!("RESULT n=0 time={:.3}", start.elapsed().as_secs_f64());
        return Ok(());
    }
    if problem.types.is_empty() || problem.area_upper_bound() == 0 {
        println!("RESULT n=0 time={:.3}", start.elapsed().as_secs_f64());
        return Ok(());
    }
    let cfg = EngineConfig { threads: args.threads, seed: args.seed, rot_step: args.rot_step, rot_rect: args.rot_rect, insert_eps: args.insert_eps, sep_samples: args.sep_samples, sep_iters: args.sep_iters, splits: args.splits, split_free: args.split_free, ..EngineConfig::default() };
    let cfg = EngineConfig {
        rotation: args.rotation,
        sep: args.sep.unwrap_or(cfg.sep).max(GAP as f32 + 0.002),
        intense_frac: args.intense / 100.0,
        explore: args.explore,
        attempt_stall: args.attempt_stall,
        workers: args.workers,
        fusion: args.fusion,
        pool_fusion: args.pool_fusion,
        append_choice: args.append_choice,
        append_fft: args.append_fft,
        simpl_tol: args.simpl,
        lp: args.lp_config(),
        ..cfg
    };
    let cfg = match args.cap {
        Some([min, mult]) => EngineConfig { sep_cap_min: min, sep_cap_mult: mult, ..cfg },
        None => cfg,
    };
    if args.native > 0 {
        run_native(&problem, cfg, args.native, start, deadline, &writer)?;
        return engine::continue_search(&writer, cfg, deadline, None);
    }
    let blocks = if args.blocks > 0 { args.blocks } else { choose_blocks(&problem) };
    log::info!(
        "[MAIN] {} types, {} pieces/set, A_set={:.0}, area bound n<={}, blocks={}",
        problem.types.len(),
        problem.pieces_per_set(),
        problem.set_area(),
        problem.area_upper_bound(),
        blocks
    );

    // This construction covers the whole sheet even when the search below uses tiled blocks.
    let column_rotations_allowed = directional || args.rot_rect || args.rot_step == 0.0;
    if args.columns && column_rotations_allowed && args.sep.is_none()
        && (blocks > 1 || args.portfolio <= 1) && (directional || columns::applicable(&problem, blocks))
    {
        if let Some((layout, sets)) = columns::construct(&problem, deadline, directional) {
            if writer.offer(&layout, sets, "columns")
                && columns::rectangle_set_bound(&problem) == Some(sets as u128)
            {
                log::info!("[COLUMNS] {sets} complete sets meet the clearance upper bound");
                println!("RESULT n={sets} time={:.3}", start.elapsed().as_secs_f64());
                return Ok(());
            }
        }
    }

    let mut close = None;
    if blocks <= 1 && args.tile > 1 {
        // Tile-then-refine: a dense block of 1/k of the sheet converges much faster than the whole sheet.
        let k = args.tile;
        let (sub, pitch) = block_layout(&problem, k);
        let block_deadline = start + (deadline - start).mul_f64(args.tile_frac.clamp(0.05, 0.95));
        let warm = Mutex::new(None);
        let block_cfg = EngineConfig { stall_secs: 0.08 * (deadline - start).as_secs_f64(), ..cfg };
        run_engine(&sub, block_cfg, block_deadline, None, None, |placed, n| {
            let all = tile(&problem, placed, k, pitch);
            let written = writer.offer(&all, n * k, "tile");
            remember_best(&warm, n * k, || all);
            written
        })?;
        run_engine(&problem, cfg, deadline, warm.into_inner().unwrap(), None, |placed, n| {
            writer.offer(placed, n, "refine")
        })?;
    } else if blocks <= 1 && (args.rot_step > 0.0 || args.rot_rect) && args.cont_after > 0.0 {
        // Discrete angles first (fast, aligned layouts), then free rotation from the best layout found.
        let switch = start + (deadline - start).mul_f64(args.cont_after.clamp(0.05, 0.95));
        let warm = Mutex::new(None);
        run_engine(&problem, cfg, switch, None, None, |placed, n| {
            let written = writer.offer(placed, n, "discrete");
            remember_best(&warm, n, || placed.to_vec());
            written
        })?;
        let cont = EngineConfig { rot_step: 0.0, rot_rect: false, ..cfg };
        run_engine(&problem, cont, deadline, warm.into_inner().unwrap(), None, |placed, n| {
            writer.offer(placed, n, "continuous")
        })?;
    } else if blocks <= 1 && args.portfolio > 1 {
        // Portfolio: k searches with different seeds split the threads; a search that falls behind adopts the best layout.
        let k = args.portfolio;
        let shared: Shared = Arc::new(Mutex::new(None));
        let per = (args.threads / k).max(1);
        std::thread::scope(|sc| {
            for j in 0..k {
                let cfg_j = EngineConfig { threads: per, seed: args.seed.wrapping_add(7919 * j as u64), ..cfg };
                let (problem, writer, shared) = (&problem, &writer, shared.clone());
                sc.spawn(move || {
                    let sh = shared.clone();
                    let r = run_engine(problem, cfg_j, deadline, None, Some(shared), |placed, n| {
                        let written = writer.offer(placed, n, "portfolio");
                        if written {
                            remember_best(&sh, n, || placed.to_vec());
                        }
                        written
                    });
                    if let Err(e) = r {
                        log::warn!("[MAIN] search {j} failed: {e:#}");
                    }
                });
            }
        });
    } else if blocks <= 1 {
        close = run_engine(&problem, cfg, deadline, None, None, |placed, n| {
            writer.offer(placed, n, "direct")
        })?;
    } else {
        // Block mode: solve a sheet of length L_b, then repeat it `blocks` times along x, GAP (+ margin) apart.
        let (sub, pitch) = block_layout(&problem, blocks);
        run_engine(&sub, cfg, deadline, None, None, |placed, n| {
            writer.offer(&tile(&problem, placed, blocks, pitch), n * blocks, "blocks")
        })?;
    }
    // All first-pass workers have joined, including any tile or
    // portfolio workers. Reuse the same two-thread allocation sequentially.
    engine::continue_search(&writer, cfg, deadline, close)?;
    println!("RESULT n={} time={:.3}", BEST_N.load(Ordering::SeqCst), start.elapsed().as_secs_f64());
    Ok(())
}

/// One independent group per worker, including the calling thread.
pub(crate) fn cpu_trials<T: Send>(jobs: &mut [T], threads: usize, run: impl Fn(usize, &mut T) + Sync) {
    let chunk = jobs.len().div_ceil(threads.max(1)).max(1);
    std::thread::scope(|scope| {
        let work = |(j, group): (usize, &mut [T])| {
            for (i, job) in group.iter_mut().enumerate() {
                run(j * chunk + i, job);
            }
        };
        let mut groups = jobs.chunks_mut(chunk).enumerate();
        let first = groups.next();
        for group in groups {
            scope.spawn(move || work(group));
        }
        if let Some(group) = first { work(group); }
    });
}
