//! Set-aware search on top of sparrow / jagua-rs.
//!
//! Internal model: a strip of fixed height `H` and variable width, holding the pieces of `n` complete sets.
//! jagua-rs enforces the cutting gap by inflating every piece by `sep/2` and *deflating the container* by `sep/2`.
//! The sheet edge needs no gap, so the internal strip is made larger than the sheet by `sep - margin` on every side
//! and the final layout is shifted back. A layout of n sets is feasible for the sheet when it is collision free in
//! a strip of width `target_width`.
//!
//! Search (see docs/METHOD.md):
//!   1. Greedy fill: add complete sets one at a time with sparrow's left-bottom-fill sampler until a set no longer
//!      fits. Gives a feasible start with n0 sets.
//!   2. Grow: append one more set at the right end of the strip (the strip widens), then compress the strip back
//!      to the sheet length with sparrow's separator (guided local search on an overlap proxy), shrinking in
//!      adaptive steps. Reaching the sheet length proves n + 1 sets fit; repeat until the time runs out.

mod seam;

use crate::problem::{circumscribed_polygon, Problem, Shape};
use anyhow::Result;
use float_cmp::approx_eq;
use itertools::Itertools;
use jagua_rs::entities::{Item, PItemKey};
use jagua_rs::geometry::geo_enums::RotationRange;
use jagua_rs::geometry::geo_traits::Transformable;
use jagua_rs::geometry::DTransformation;
use jagua_rs::io::ext_repr::{ExtItem as BaseItem, ExtOrientation, ExtRotation, ExtSPolygon, ExtShape};
use jagua_rs::io::import::Importer;
use jagua_rs::probs::spp::entities::{SPInstance, SPPlacement, SPProblem, SPSolution};
use jagua_rs::probs::spp::io::ext_repr::{ExtItem, ExtSPInstance};
use jagua_rs::probs::spp::io::import_instance;
use log::info;
use ordered_float::OrderedFloat;
use rand::prelude::{Distribution, IteratorRandom};
use rand::rngs::Xoshiro256PlusPlus;
use rand::{RngExt, SeedableRng};
use rand_distr::Normal;
use sparrow::config::DEFAULT_SPARROW_CONFIG;
use sparrow::eval::lbf_evaluator::LBFEvaluator;
use sparrow::eval::sample_eval::SampleEval;
use sparrow::optimizer::explore::practically_contained_items;
use sparrow::optimizer::separator::{FusionMode, Separator, SeparatorConfig};
use sparrow::sample::search::{search_placement, SampleConfig};
use sparrow::sample::uniform_sampler::convert_sample_to_closest_feasible;
use sparrow::util::listener::DummySolListener;
use sparrow::util::terminator::BasicTerminator;
use std::cmp::Reverse;
use std::sync::{Arc, OnceLock};
use std::time::Instant;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum AppendChoice {
    Single,
    Width,
}

#[derive(Debug, Clone, Copy)]
pub struct EngineConfig {
    /// internal separation between inflated shapes (mm); a little more than the 1 mm gap to absorb f32 error
    pub sep: f32,
    /// distance kept from the sheet edges (mm), absorbs f32 error at the container
    pub margin: f32,
    pub threads: usize,
    pub seed: u64,
    /// samples per item for the left-bottom-fill constructor
    pub lbf_samples: usize,
    /// initial / max / min relative shrink step of the strip during compression
    pub step_init: f32,
    pub step_max: f32,
    pub step_min: f32,
    /// give up growing when no new set was added for this many seconds (0 = never)
    pub stall_secs: f64,
    /// a successful separation faster than this grows the shrink step, slower than `slow_secs` shrinks it
    pub fast_secs: f64,
    pub slow_secs: f64,
    /// one separation may take at most max(sep_cap_min, sep_cap_mult x recent successful separation time)
    pub sep_cap_min: f64,
    pub sep_cap_mult: f64,
    /// allowed rotations: multiples of this many degrees (0 = continuous rotation)
    pub rot_step: f32,
    /// allowed rotations: input and minimum-rectangle orientations in 90° steps (overrides rot_step)
    pub rot_rect: bool,
    /// grow by inserting the next set into a gap of this fraction of the sheet length (0 = append at the end)
    pub insert_eps: f32,
    /// separator sampling: container samples, focussed samples, coordinate descents (None = sparrow default 50/25/3)
    pub sep_samples: Option<[usize; 3]>,
    /// separator iterations without improvement per strike and strike limit (None = sparrow default 200/3)
    pub sep_iters: Option<[usize; 2]>,
    /// number of cuts per shrink step
    pub splits: usize,
    /// place the cuts at the bands with the most free area (instead of at random)
    pub split_free: bool,
    /// within this fraction above the target width, switch the separator to `intense_cfg` (0 = never)
    pub intense_frac: f32,
    /// intense separator: container samples, focussed samples, coordinate descents, iterations per strike, strikes
    pub intense_cfg: [usize; 5],
    /// polygon simplification tolerance (max relative area increase; 0 = sparrow default 0.001)
    pub simpl_tol: f32,
    /// sequential-LP compaction after every feasible layout during compression (None = off)
    pub lp: Option<crate::compact::LpConfig>,
    /// demand of the internal instance in complete sets (0 = the area bound)
    pub demand_sets: usize,
    /// compress an appended layout with sparrow's exploration phase (fixed 0.1 % steps, uncapped separation)
    pub explore: bool,
    /// abandon an n+1 attempt whose feasible width has not shrunk for this many seconds and append the set
    /// again from the best layout (0 = never)
    pub attempt_stall: f64,
    /// separator workers per iteration, the best of which is kept (0 = select by thread count)
    pub workers: usize,
    pub fusion: FusionMode,
    pub pool_fusion: FusionMode,
    /// Select the default append or compare its fitted strip width with a second order.
    pub append_choice: AppendChoice,
    /// Also try a complete set constructed by exhaustive raster translation search.
    pub append_fft: bool,
}

impl EngineConfig {
    pub fn configure_workers(&self, sep: &mut SeparatorConfig) {
        sep.fusion = self.fusion;
        sep.max_threads = self.threads.max(1);
        sep.n_workers = match (self.workers, sep.max_threads) {
            (0, 1) => 3,
            (0, 2) => 4,
            (0, threads) => threads,
            (workers, _) => workers,
        };
    }
}

impl Default for EngineConfig {
    fn default() -> Self {
        EngineConfig {
            sep: 1.03,
            margin: 0.01,
            threads: 4,
            seed: 0,
            lbf_samples: 400,
            step_init: 0.01,
            step_max: 0.03,
            step_min: 0.001,
            stall_secs: 0.0,
            fast_secs: 0.6,
            slow_secs: 2.5,
            sep_cap_min: 2.0,
            sep_cap_mult: 4.0,
            rot_step: 0.0,
            rot_rect: false,
            insert_eps: 0.0,
            sep_samples: None,
            sep_iters: None,
            splits: 1,
            split_free: false,
            intense_frac: 0.0,
            intense_cfg: [100, 50, 4, 200, 5],
            simpl_tol: 0.0,
            lp: None,
            demand_sets: 0,
            explore: false,
            attempt_stall: 0.0,
            workers: 0,
            fusion: FusionMode::Off,
            pool_fusion: FusionMode::Off,
            append_choice: AppendChoice::Single,
            append_fft: false,
        }
    }
}

pub struct Engine {
    pub cfg: EngineConfig,
    pub instance: SPInstance,
    /// width of the internal strip that corresponds to the sheet length L
    pub target_width: f32,
    /// internal strip height (sheet width + 2 (sep - margin))
    pub height: f32,
    /// offset to subtract from internal coordinates to get sheet coordinates
    pub shift: f64,
    /// item indices of one set, largest first (each type repeated `quantity` times)
    pub set_items: Vec<usize>,
    /// maximum number of sets the instance can hold (demand = quantity * n_cap)
    pub n_cap: usize,
    /// Exact fraction of the sheet occupied by one complete set.
    set_fraction: f64,
    fill_masks: Vec<crate::raster::Templates>,
    rng: Xoshiro256PlusPlus,
    /// portfolio mode: best layout found by any search (None = single search)
    pub shared: Option<Shared>,
}

/// A feasible layout with the number of complete sets it holds.
/// Best layout shared between portfolio searches: (pieces in sheet coordinates, number of sets).
pub type Shared = Arc<std::sync::Mutex<Option<(Vec<crate::geom::Placed>, usize)>>>;

pub struct Found {
    pub n: usize,
    pub sol: SPSolution,
}

impl Engine {
    pub fn new(problem: &Problem, cfg: EngineConfig) -> Result<Engine> {
        let n_cap = problem.area_upper_bound().max(1);
        let sep = cfg.sep;
        let height = problem.width as f32 + 2.0 * sep - 2.0 * cfg.margin;
        let target_width = problem.length as f32 + 2.0 * sep - 2.0 * cfg.margin;
        let items = problem
            .types
            .iter()
            .enumerate()
            .map(|(i, t)| {
                let search_polygon = |v: &[[f64; 2]]| ExtShape::SimplePolygon(ExtSPolygon(
                    v.iter().map(|p| (p[0] as f32, p[1] as f32)).collect()
                ));
                let shape = match &t.shape {
                    Shape::Polygon(v) if unresolved_interior(v, t.area) => {
                        log::warn!("[ENGINE] enclosing sub-resolution interior {}", t.id);
                        contour_enclosure(v, t.min_rect_rotation_deg())
                    }
                    Shape::Polygon(v) => search_polygon(v),
                    Shape::Circle(r) => search_polygon(&circumscribed_polygon(*r)),
                };
                ExtItem {
                    base: BaseItem {
                        id: i as u64,
                        orientation: ExtOrientation {
                            rotation: rotation_for(t, problem, &cfg),
                            reflection_axes: vec![],
                        },
                        shape,
                        min_quality: None,
                    },
                    demand: (t.quantity * if cfg.demand_sets > 0 { cfg.demand_sets } else { n_cap }) as u64,
                }
            })
            .collect_vec();
        let mut ext = ExtSPInstance { name: "iu".into(), min_item_separation: sep, items, strip_height: height };
        let base = DEFAULT_SPARROW_CONFIG;
        let simpl = if cfg.simpl_tol > 0.0 { Some(cfg.simpl_tol) } else { base.poly_simpl_tolerance };
        let importer = Importer::new(base.cde_config, simpl, base.narrow_concavity_cutoff_ratio);
        let instance = import_instance(&importer, &ext).or_else(|error| {
            // On a failed import only, identify contours the f32 engine could not build.
            // Keep every other item, rotation and internal index unchanged.
            let probe = importer.with_min_item_separation(sep)?;
            let mut replaced = false;
            for (idx, (item, piece)) in ext.items.iter_mut().zip(&problem.types).enumerate() {
                if let Shape::Polygon(vertices) = &piece.shape
                    && let Err(reason) = probe.import_item(&item.base, idx)
                {
                    log::warn!("[ENGINE] enclosing rejected contour {}: {reason}", piece.id);
                    item.base.shape = contour_enclosure(vertices, piece.min_rect_rotation_deg());
                    replaced = true;
                }
            }
            if !replaced {
                return Err(error);
            }
            import_instance(&importer, &ext)
        })?;
        for (idx, (item, _)) in instance.items.iter().enumerate() {
            anyhow::ensure!(item.external_id() == idx as u64, "item order changed during import");
        }
        // one set, largest pieces first (the order matters for the greedy constructor)
        let set_items = (0..problem.types.len())
            .sorted_by_cached_key(|&i| {
                let s = instance.item(i).shape_cd();
                Reverse(OrderedFloat(s.surrogate().convex_hull_area * s.diameter()))
            })
            .flat_map(|i| std::iter::repeat_n(i, problem.types[i].quantity))
            .collect_vec();
        Ok(Engine {
            cfg,
            instance,
            target_width,
            height,
            shift: (sep - cfg.margin) as f64,
            set_items,
            n_cap,
            set_fraction: problem.set_area() / (problem.length * problem.width),
            fill_masks: (0..problem.types.len()).map(|_| Default::default()).collect(),
            rng: Xoshiro256PlusPlus::seed_from_u64(cfg.seed),
            shared: None,
        })
    }

    pub(crate) fn sep_config(&self) -> SeparatorConfig {
        let mut c = DEFAULT_SPARROW_CONFIG.expl_cfg.separator_config;
        self.cfg.configure_workers(&mut c);
        if let Some([cs, fs, cd]) = self.cfg.sep_samples {
            c.sample_config.n_container_samples = cs;
            c.sample_config.n_focussed_samples = fs;
            c.sample_config.n_coord_descents = cd;
        }
        if let Some([it, st]) = self.cfg.sep_iters {
            c.iter_no_imprv_limit = it;
            c.strike_limit = st;
        }
        c.log_level = log::Level::Debug;
        c
    }

    fn lbf_config(&self) -> SampleConfig {
        SampleConfig { n_container_samples: self.cfg.lbf_samples, n_focussed_samples: 0, n_coord_descents: 3 }
    }

    /// Place one item at the best collision-free left-bottom position, if any.
    fn lbf_place(&mut self, prob: &mut SPProblem, item_idx: usize) -> Option<PItemKey> {
        let item: Arc<Item> = prob.instance().item(item_idx).clone();
        let cfg = self.lbf_config();
        let dt = {
            let layout = prob.layout();
            let evaluator = LBFEvaluator::new(layout, &item);
            match search_placement(layout, &item, None, evaluator, cfg, &mut self.rng).0 {
                Some((dt, SampleEval::Clear { .. })) => dt,
                _ => return None,
            }
        };
        Some(prob.place_item(SPPlacement { item_idx, d_transf: dt }))
    }

    /// Stage 1: add complete sets greedily at the sheet length until one does not fit.
    pub fn greedy_fill(&mut self, deadline: Instant) -> Result<Found> {
        let mut prob = SPProblem::new(self.instance.clone())?;
        prob.change_strip_width(self.target_width)?;
        let mut n = 0;
        let set_items = self.set_items.clone();
        'sets: while n < self.n_cap && Instant::now() < deadline {
            let mut keys = Vec::with_capacity(set_items.len());
            for &item_idx in &set_items {
                match self.lbf_place(&mut prob, item_idx) {
                    Some(pk) => keys.push(pk),
                    None => {
                        for pk in keys {
                            prob.remove_item(pk);
                        }
                        break 'sets;
                    }
                }
            }
            n += 1;
        }
        info!("[GREEDY] {n} sets placed by left-bottom fill");
        Ok(Found { n, sol: prob.save() })
    }

    /// Left-bottom fill of `n` complete sets at once, all pieces sorted largest first (better than set by set,
    /// because big pieces of every set go down before the small ones fill the holes). None if a piece does not fit.
    fn lbf_all(&mut self, n: usize, deadline: Instant) -> Result<Option<SPSolution>> {
        let mut prob = SPProblem::new(self.instance.clone())?;
        prob.change_strip_width(self.target_width)?;
        let mut order: Vec<usize> = Vec::with_capacity(n * self.set_items.len());
        // set_items is already sorted largest first; repeat every piece n times keeping that order
        let mut last = usize::MAX;
        for &i in &self.set_items {
            if i != last {
                let q = self.set_items.iter().filter(|&&j| j == i).count();
                order.extend(std::iter::repeat_n(i, q * n));
                last = i;
            }
        }
        for item_idx in order {
            if Instant::now() >= deadline || self.lbf_place(&mut prob, item_idx).is_none() {
                return Ok(None);
            }
        }
        Ok(Some(prob.save()))
    }

    fn row_counts(&self, n: usize) -> Vec<usize> {
        let mut counts = vec![0; self.instance.items.len()];
        for &i in &self.set_items { counts[i] += n; }
        counts
    }

    fn row_candidate(
        &self, n: usize, rank: usize, mode: crate::rows::Sampling, weight: f64,
        cache: &OnceLock<Option<crate::rows::Catalog>>, deadline: Instant, bound: f32,
    ) -> Result<Option<SPProblem>> {
        self.row_variant(n, (rank, mode), weight, cache, deadline, bound, None)
    }

    fn row_variant(
        &self, n: usize, plan: (usize, crate::rows::Sampling), weight: f64,
        cache: &OnceLock<Option<crate::rows::Catalog>>, deadline: Instant, bound: f32,
        priorities: Option<&[f32]>,
    ) -> Result<Option<SPProblem>> {
        let (rank, mode) = plan;
        let mut prob = SPProblem::new(self.instance.clone())?;
        prob.change_strip_width(1.22 * self.target_width)?;
        let mut counts = self.row_counts(n);
        let Some(catalog) = cache.get_or_init(|| {
            crate::rows::catalog(&prob, &counts, self.target_width, mode, deadline, false)
        }) else { return Ok(None) };
        if crate::rows::build(&mut prob, &mut counts, catalog, rank.saturating_sub(1)).is_none() {
            return Ok(None);
        }
        let mut remaining = Vec::new();
        for &i in &self.set_items {
            remaining.extend(std::iter::repeat_n(i, std::mem::take(&mut counts[i])));
        }
        if let Some(priority) = priorities {
            remaining.sort_by(|&a,&b| priority[b].total_cmp(&priority[a]));
        }
        if self.raster_fill(&mut prob, &remaining, deadline, weight, bound).is_none() {
            return Ok(None);
        }
        prob.fit_strip()?;
        info!("[ROW] {n} sets at {:.1}, rank {rank}", prob.strip_width());
        Ok(Some(prob))
    }

    fn refill_rows(
        &self, n: usize, prob: &mut SPProblem, plan: (usize, crate::rows::Sampling),
        cache: &OnceLock<Option<crate::rows::Catalog>>, until: Instant,
    ) -> Result<Option<(Vec<f32>, f64)>> {
        let before = prob.strip_width();
        let mut rng = self.rng.clone();
        let area: Vec<_> = self.instance.items.iter().map(|(item, _)| item.shape_cd().area()).collect();
        let mut best = area.clone();
        let mut weight = 0.06;
        let short = before <= self.target_width * 1.03;
        let mut original = None;
        let mut attempts = 0;
        for i in 0..36 {
            if Instant::now() >= until || prob.strip_width() <= self.target_width * 1.012 {
                break;
            }
            let mut perturb = |trial: usize| {
                let mut priority = if trial % 4 == 0 { area.clone() } else { best.clone() };
                let pressure = match trial % 4 {
                    0 => [0.0, 0.025, 0.10, 0.16, 0.04][(trial / 4) % 5],
                    1 => rng.random_range(0.0..0.14),
                    _ => weight,
                };
                if trial % 4 != 0 {
                    let amount = if trial % 4 == 1 { 0.65 } else { 0.30 };
                    for w in &mut priority {
                        *w *= 1.0 + amount * rng.random_range(-1.0_f32..1.0);
                    }
                }
                (priority, pressure)
            };
            let a = perturb(i * 2);
            let b = perturb(i * 2 + 1);
            let bound = prob.strip_width();
            let build = |v: &(Vec<f32>, f64)| {
                self.row_variant(n, plan, v.1, cache, until, bound, Some(&v.0))
            };
            let (first, second) = if self.cfg.threads >= 2 {
                std::thread::scope(|scope| {
                    let worker = std::thread::Builder::new().spawn_scoped(scope, || build(&b));
                    let first = build(&a);
                    let second = worker.ok().map(|w| w.join().expect("gap search failed"));
                    (first, second)
                })
            } else {
                (build(&a), Some(build(&b)))
            };
            for ((priority, pressure), candidate) in [(a, Some(first)), (b, second)] {
                attempts += 1;
                if let Some(Some(candidate)) = candidate.transpose()?
                    && candidate.strip_width() < prob.strip_width()
                {
                    best = priority;
                    weight = pressure;
                    let previous = std::mem::replace(prob, candidate);
                    if short && original.is_none() { original = Some(previous); }
                }
            }
        }
        // Small length wins alone may not compensate for a tighter
        // contact chain in an already short stack. Require a gain of
        // one and a half nominal fine cuts before switching the layout.
        if before - prob.strip_width() < 1.5 * self.cfg.step_min * before
            && let Some(previous) = original
        {
            info!("[ROW] retain original after {:.1}mm gain", before - prob.strip_width());
            *prob = previous;
        }
        info!("[ROW] refill {attempts} attempts {before:.1} -> {:.1}", prob.strip_width());
        Ok((prob.strip_width() < before).then_some((best, weight)))
    }

    fn tune_rows(
        &self, n: usize, prob: &mut SPProblem, plan: &mut (usize, crate::rows::Sampling),
        cache: &mut OnceLock<Option<crate::rows::Catalog>>, until: Instant,
        priorities: Option<(Vec<f32>, f64)>,
    ) -> Result<()> {
        let before = prob.strip_width();
        let mut parent = (priorities.is_some(), priorities.as_ref().map_or(0.06, |v| v.1));
        let mut rng = self.rng.clone();
        let mut attempts = 0;
        let mut accepted = 0;
        for _ in 0..96 {
            if Instant::now() >= until || prob.strip_width() <= self.target_width * 1.018 {
                break;
            }
            let Some(Some(basis)) = cache.get() else { break };
            let mut sample = || {
                // Inherit the order that filled the parent well.
                // Occasionally resample ordinary order or edge preference.
                let settings = match rng.random_range(0..5) {
                    0 => (false, 0.06),
                    1 => (parent.0, rng.random_range(0.0..0.14)),
                    _ => parent,
                };
                (OnceLock::from(basis.reshape(plan.0, &mut rng)), settings)
            };
            let a = sample();
            let b = sample();
            let mode = plan.1;
            let bound = prob.strip_width();
            let build = |v: &(OnceLock<Option<crate::rows::Catalog>>, (bool, f64))| {
                let (reuse, weight) = v.1;
                let order = priorities.as_ref().filter(|_| reuse).map(|x| x.0.as_slice());
                self.row_variant(n, (1, mode), weight, &v.0, until, bound, order)
            };
            let (first, second) = if self.cfg.threads >= 2 {
                std::thread::scope(|scope| {
                    let worker = std::thread::Builder::new().spawn_scoped(scope, || build(&b));
                    let first = build(&a);
                    let second = worker.ok().map(|w| w.join().expect("stack adjustment failed"));
                    (first, second)
                })
            } else {
                (build(&a), Some(build(&b)))
            };
            for ((next, settings), result) in [(a, Some(first)), (b, second)] {
                attempts += 1;
                if let Some(Some(candidate)) = result.transpose()?
                    && candidate.strip_width() < prob.strip_width()
                {
                    *prob = candidate;
                    *cache = next;
                    parent = settings;
                    plan.0 = 1;
                    accepted += 1;
                }
            }
        }
        info!("[ROW] adjusted {accepted}/{attempts} stacks {before:.1} -> {:.1}", prob.strip_width());
        Ok(())
    }

    fn rows_fill(&mut self, mut n: usize, deadline: Instant, diversify: bool, incumbent: usize) -> Result<Option<Found>> {
        let now = Instant::now();
        let sample_until = now + deadline.saturating_duration_since(now).mul_f64(0.52);
        use crate::rows::Sampling;
        let mut chosen = OnceLock::new();
        let mut alternate: Option<SPSolution> = None;
        let Some(mut prob) = self.row_candidate(n, 0, Sampling::Standard, 0.06, &chosen, deadline, f32::INFINITY)? else { return Ok(None) };
        if !diversify && prob.strip_width() > self.target_width * 1.03 {
            // A slow initial compression leaves little time to add sets.
            // Check the strongest fine-angle pattern before committing.
            let until = now + deadline.saturating_duration_since(now).mul_f64(0.32);
            if Instant::now() < until
                && let Some(alt) = self.row_candidate(n, 1, Sampling::Fine, 0.06, &OnceLock::new(), until, f32::INFINITY)?
                && alt.strip_width() < self.target_width * 1.015
            {
                info!("[ROW] early fine-angle replacement at {:.1}", alt.strip_width());
                prob = alt;
            }
        }
        // On a very long first jump, one fewer set can still improve
        // the incumbent and leave most of the budget for the last set.
        if !diversify && n > incumbent + 1 && prob.strip_width() > self.target_width * 1.05
            && deadline.saturating_duration_since(Instant::now()).as_secs_f64() < self.cfg.sep_cap_min
            && let Some(lower) = self.row_candidate(n - 1, 0, Sampling::Standard,
                0.06, &OnceLock::new(), deadline, f32::INFINITY)?
            && lower.strip_width() < self.target_width * 1.025
        {
            info!("[ROW] smaller initial jump at {:.1}", lower.strip_width());
            n -= 1;
            prob = lower;
        }
        if diversify {
            // The plan score estimates the quality of the large rows alone.
            // Compare fitted lengths after placing all remaining copies.
            // First test ordinary tilts. If we still need substantial
            // compression, use the remaining time for finer rotations.
            let coarse_until = now + deadline.saturating_duration_since(now).mul_f64(0.28);
            let mut preferred = (0, Sampling::Standard);
            let mut tried = crate::rows::Tried::default();
            let mut finite: Option<crate::rows::Catalog> = None;
            for mode in [Sampling::Tight, Sampling::Fine, Sampling::Finite, Sampling::Aligned, Sampling::Sequence, Sampling::Balanced, Sampling::Layers] {
                // When the strip is still long, compare discrete layer
                // counts before committing to another large contraction.
                if mode == Sampling::Layers && prob.strip_width() < self.target_width * 1.04 {
                    break;
                }
                let refine = mode != Sampling::Tight;
                // A marginal reduction in length can destroy the slack
                // needed to slide a finite stack. Try compressing it first.
                let threshold = if preferred.1 == Sampling::Finite { 1.022 } else { 1.016 };
                if refine && prob.strip_width() < self.target_width * threshold {
                    break;
                }
                let cache = OnceLock::new();
                let until = if refine { sample_until } else { coarse_until };
                // On short searches, rank the first few skeletons of each
                // pitch family before spending the rest on group order.
                let preview = sample_until.saturating_duration_since(now).as_secs_f64() < 1.75;
                let candidates = match mode {
                    Sampling::Tight | Sampling::Fine | Sampling::Finite if preview => 4,
                    // Distribute a short preview across both groupings.
                    Sampling::Aligned if preview => 6,
                    Sampling::Sequence if preview => 16,
                    Sampling::Balanced if preview => 10,
                    Sampling::Aligned => 16,
                    Sampling::Sequence => 24,
                    Sampling::Balanced => 34,
                    Sampling::Layers => 24,
                    _ => 11,
                };
                if mode != Sampling::Layers && let Some(basis) = &finite {
                    let _ = cache.set(basis.reorder(mode, until, &tried, candidates));
                }
                // No separator is running here. Use at most one extra CPU
                // from this engine's allocation to fill a second layout.
                // Read the pair in rank order, independent of finish order.
                let mut pending = None;
                for rank in 1..=candidates {
                    let bound = prob.strip_width();
                    let build = |rank| self.row_candidate(n, rank, mode, 0.06, &cache, until, bound);
                    let time_to_rank = until.saturating_duration_since(Instant::now());
                    let close = match mode {
                        // Stop the initial sweep within one percent of the
                        // target and spend the balance on fitting the gaps.
                        Sampling::Tight => 1.01,
                        Sampling::Finite if preferred.1 == mode
                            && time_to_rank.as_secs_f64() < 0.65 => 1.022,
                        _ => 1.014,
                    };
                    if prob.strip_width() < self.target_width * close || Instant::now() >= until {
                        break;
                    }
                    if rank == 1 && self.cfg.threads >= 2 && cache.get().is_none() {
                        // Finish generating the shared profiles before
                        // either worker starts on the pair of layouts.
                        let _ = cache.set(crate::rows::catalog(
                            &prob, &self.row_counts(n), self.target_width, mode, until, true,
                        ));
                    }
                    let result = if let Some(next) = pending.take() {
                        next
                    } else if self.cfg.threads >= 2 && rank < candidates {
                        std::thread::scope(|scope| {
                            let worker = std::thread::Builder::new().spawn_scoped(scope, || build(rank + 1));
                            let here = build(rank);
                            if let Ok(worker) = worker {
                                pending = Some(worker.join().expect("row evaluation failed"));
                            }
                            here
                        })
                    } else {
                        build(rank)
                    };
                    let result = result?;
                    let Some(Some(catalog)) = cache.get() else { break };
                    if rank > catalog.len() { break; }
                    // Remember even the pruned ranks. They cannot become
                    // competitive as the bound only decreases.
                    if matches!(mode, Sampling::Finite | Sampling::Aligned | Sampling::Sequence) {
                        catalog.record(rank, &mut tried);
                    }
                    let Some(candidate) = result else { continue };
                    if candidate.strip_width() < prob.strip_width() {
                        // A slightly longer plan can have a different
                        // contact network. Keep one complete runner-up.
                        if prob.strip_width() <= self.target_width * 1.04
                            && prob.strip_width() > candidate.strip_width() + 0.5
                        {
                            alternate = Some(prob.save());
                        }
                        preferred = (rank, mode);
                        prob = candidate;
                    }
                }
                if mode == Sampling::Finite {
                    finite = cache.into_inner().flatten();
                } else if mode == preferred.1 {
                    chosen = cache;
                }
            }
            if preferred.1 == Sampling::Finite {
                chosen = OnceLock::from(finite);
            }
            // Long contractions are sensitive to the shape of the gaps
            // between rows. Keep the best skeleton and change the order
            // in which remaining kinds compete for its free pockets.
            let left = sample_until.saturating_duration_since(Instant::now());
            let mut fill_settings = None;
            // Also try changing the fill order on medium strips when
            // we can afford to compress a second arrangement. Start
            // from the same catalog and keep the old layout on ties.
            // If the medium fill saves too little length, a full
            // contraction will still take several fine separator windows.
            // Account for that cost before displacing the primary layout.
            let strides = (prob.strip_width() / self.target_width - 1.0) / self.cfg.step_init;
            let allowance = (5.0 * self.cfg.sep_cap_min * f64::from(strides)).max(5.0 * self.cfg.sep_cap_min);
            let medium = prob.strip_width() > self.target_width * 1.021
                && left.as_secs_f64() > allowance;
            if medium || (prob.strip_width() > self.target_width * 1.03
                && left.as_secs_f64() > 3.0 * self.cfg.sep_cap_min)
            {
                let until = Instant::now() + left.mul_f64(0.45);
                let prior = (prob.strip_width() <= self.target_width * 1.04).then(|| prob.save());
                fill_settings = self.refill_rows(n, &mut prob, preferred, &chosen, until)?;
                if fill_settings.is_some() && prior.is_some() {
                    alternate = prior;
                }
            }
            // Keep a wide window to compress the new stack. A shorter
            // candidate can still need several failed cuts at its seams.
            let left = sample_until.saturating_duration_since(Instant::now());
            // Reordering the free pieces can still leave a steep
            // shoulder on one of the occupied rows. Explore that phase
            // too when the fit needs more than two nominal shifts.
            let adjust = fill_settings.is_some() && prob.strip_width() > self.target_width * 1.02
                && left.as_secs_f64() > 5.0 * self.cfg.sep_cap_min;
            if adjust || (prob.strip_width() > self.target_width * 1.03
                && left.as_secs_f64() > 3.0 * self.cfg.sep_cap_min)
            {
                let until = Instant::now() + left.mul_f64(0.55);
                let prior = (prob.strip_width() <= self.target_width * 1.04).then(|| prob.save());
                self.tune_rows(n, &mut prob, &mut preferred, &mut chosen, until, fill_settings)?;
                if let Some(before) = prior
                    && before.strip_width() > prob.strip_width() + 0.5
                    && alternate.as_ref().is_none_or(|alt| alt.strip_width() > self.target_width * 1.03)
                {
                    alternate = Some(before);
                }
            }
            // Layouts with similar lengths can have very different blocking
            // chains. Use spare construction time for alternative gap fills
            // while retaining the incumbent for full compression.
            if prob.strip_width() > self.target_width && prob.strip_width() < self.target_width * 1.025 {
                let (rank, mode) = preferred;
                // Paired evaluations can finish well before the sampling
                // cutoff. Leave time to settle a longer contact chain on
                // the primary candidate before trying other gap weights.
                let reserve = if prob.strip_width() > self.target_width * 1.01 { 1.35 } else { 0.7 };
                for weight in [0.025, 0.10, 0.0] {
                    if sample_until.saturating_duration_since(Instant::now()).as_secs_f64() < reserve {
                        break;
                    }
                    // When only a short probe remains, spend it on the
                    // leading fill unless a variant saves a sizable part
                    // of its contraction. A partial fill can already
                    // rule out such a reduction by its rightmost edge.
                    let bound = if prob.strip_width() > self.target_width * 1.01
                        && sample_until.saturating_duration_since(Instant::now()).as_secs_f64()
                            < 3.0 * self.cfg.sep_cap_min
                    {
                        prob.strip_width() - 0.10 * (prob.strip_width() - self.target_width)
                    } else { f32::INFINITY };
                    let Some(mut alt) = self.row_candidate(n, rank, mode, weight, &chosen, sample_until, bound)? else { continue };
                    if alt.strip_width() <= self.target_width {
                        alt.change_strip_width(self.target_width)?;
                        return Ok(Some(Found { n, sol: alt.save() }));
                    }
                    if alt.strip_width() > self.target_width * 1.025 { continue; }
                    if (alt.strip_width() - prob.strip_width()).abs() > 0.5
                        && alternate.as_ref().is_none_or(|old| old.strip_width() > self.target_width * 1.03)
                    {
                        alternate = Some(alt.save());
                    }
                    let mut sep = Separator::new(alt, self.rng.clone(), self.sep_config());
                    if crate::contact::probe(&mut sep, self.target_width, sample_until) {
                        info!("[ROW] alternate gap fill at weight {weight} reached {n}");
                        return Ok(Some(Found { n, sol: sep.prob.save() }));
                    }
                }
            }
            info!("[ROW] best complete width {:.1}", prob.strip_width());
        }
        if prob.strip_width() <= self.target_width {
            prob.change_strip_width(self.target_width)?;
            return Ok(Some(Found { n, sol: prob.save() }));
        }
        let stream = Xoshiro256PlusPlus::seed_from_u64(self.rng.random());
        let mut sep = Separator::new(prob, stream.clone(), self.sep_config());
        let width = sep.prob.strip_width();
        // A long strip normally needs multiple cuts. If there is less
        // than one separator window left after the initial rigid fit,
        // allow one quick cut when it would put the strip within the
        // short-contraction range of contact projection.
        // A stalled fit can exit early but still costs several sweeps.
        let projection_time = (0.0006 * sep.prob.layout().placed_items().len() as f64).min(0.6);
        if diversify && width > self.target_width * (1.0 + 2.5 * self.cfg.step_init)
            && deadline.saturating_duration_since(Instant::now()).as_secs_f64() < self.cfg.sep_cap_min + projection_time
        {
            let fits = crate::contact::probe(&mut sep, self.target_width, deadline);
            return Ok(fits.then(|| Found { n, sol: sep.prob.save() }));
        }
        // A large one-shot contraction can jam long rows before the gaps
        // redistribute. Start from a verified intermediate width if possible.
        if diversify && width > self.target_width * 1.03 && width < self.target_width * 1.06 {
            let now = Instant::now();
            let first = now + deadline.saturating_duration_since(now).mul_f64(0.30);
            let halfway = (width + self.target_width) * 0.5;
            if crate::contact::squeeze(&mut sep, halfway, first) {
                info!("[ROW] intermediate width {halfway:.1}");
            }
        }
        let primary = self.compress_with_rebuild(&mut sep, deadline, None, diversify, alternate.is_some());
        if primary.is_some() || Instant::now() >= deadline || self.shared_n() >= n {
            return Ok(primary.map(|sol| Found { n, sol }));
        }
        let Some(next) = alternate else { return Ok(None) };
        // Both fits use the same thread allowance, sequentially. Build
        // a fresh tracker for the independent, complete row arrangement.
        drop(sep);
        let mut prob = SPProblem::new(self.instance.clone())?;
        prob.restore(&next);
        info!("[ROW] backup complete width {:.1} after {width:.1}", next.strip_width());
        let mut sep = Separator::new(prob, stream, self.sep_config());
        Ok(self.compress_with_rebuild(&mut sep, deadline, None, true, false).map(|sol| Found { n, sol }))
    }

    /// Stage 1b: starting above the set-by-set result, try global largest-first fills with one more set each time.
    pub fn greedy_global(&mut self, start: Found, deadline: Instant, mut report: impl FnMut(&Found)) -> Result<Found> {
        let mut best = start;
        // a global fill costs about as much as the set-by-set one; stop on the first failure (it rarely recovers)
        while best.n < self.n_cap && Instant::now() < deadline {
            match self.lbf_all(best.n + 1, deadline)? {
                Some(sol) => {
                    best = Found { n: best.n + 1, sol };
                    report(&best);
                }
                None => break,
            }
        }
        if self.cfg.rot_rect && best.n > 0 && self.n_cap > best.n {
            let now = Instant::now();
            let until = now + deadline.saturating_duration_since(now).mul_f64(0.12);
            let saved = self.rng.clone();
            let n = ((0.84 * self.n_cap as f64).round() as usize).max(best.n + 1);
            if let Some(found) = self.rows_fill(n, until, false, best.n)? {
                info!("[ROW] reached {} sets", found.n);
                best = found;
                report(&best);
            } else {
                self.rng = saved;
            }
        }
        info!("[GREEDY] global left-bottom fill reaches {} sets", best.n);
        Ok(best)
    }

    /// Loads a layout given in sheet coordinates (e.g. tiled blocks) as an internal solution at the sheet length.
    /// Inverse of [`sheet_transform`]: internal = R(theta) (p + tp) + t_int, sheet = R(theta) p + T, so
    /// t_int = T + shift - R(theta) tp. Tiny f32 collisions are cleaned by one separation; None if that fails.
    pub fn from_placed(&mut self, placed: &[crate::geom::Placed], n: usize, deadline: Instant) -> Result<Option<Found>> {
        let mut prob = SPProblem::new(self.instance.clone())?;
        prob.change_strip_width(self.target_width)?;
        for p in placed {
            let item = prob.instance().item(p.type_idx).clone();
            let tp = item.shape_orig().pre_transform.translation();
            let (s, c) = p.theta.sin_cos();
            let tx = p.t[0] + self.shift - (c * tp.0 as f64 - s * tp.1 as f64);
            let ty = p.t[1] + self.shift - (s * tp.0 as f64 + c * tp.1 as f64);
            let theta = p.theta.rem_euclid(2.0 * std::f64::consts::PI) as f32;
            prob.place_item(SPPlacement { item_idx: p.type_idx, d_transf: jagua_rs::geometry::DTransformation::new(theta, (tx as f32, ty as f32)) });
        }
        let mut sep = Separator::new(prob, Xoshiro256PlusPlus::seed_from_u64(self.rng.random()), self.sep_config());
        if sep.ct.get_total_loss() == 0.0 {
            return Ok(Some(Found { n, sol: sep.prob.save() }));
        }
        let mut term = BasicTerminator::new();
        term.timeout = Some(deadline.into());
        let (sol, ct) = sep.separate(&term, &mut DummySolListener);
        Ok((ct.get_total_loss() == 0.0).then_some(Found { n, sol }))
    }

    /// Stage 2: repeatedly add a set and compress the strip back to the sheet length.
    /// Number of sets of the best layout shared by the portfolio (0 without a portfolio).
    fn shared_n(&self) -> usize {
        self.shared.as_ref().and_then(|s| s.lock().unwrap().as_ref().map(|x| x.1)).unwrap_or(0)
    }

    /// Adopt the portfolio's best layout when it has more sets than `best`.
    fn adopt_shared(&mut self, best: &mut Found, deadline: Instant) -> Result<()> {
        if self.shared_n() <= best.n {
            return Ok(());
        }
        let Some((placed, n)) = self.shared.as_ref().and_then(|s| s.lock().unwrap().clone()) else { return Ok(()) };
        if let Some(found) = self.from_placed(&placed, n, deadline)? {
            info!("[GROW] adopting the portfolio's layout with {n} sets");
            *best = found;
        }
        Ok(())
    }

    /// Insertion move (Santa 2025 pattern): open a gap of `eps` x sheet length at a random x, drop the next set into
    /// it (clear spots first, overlapping otherwise) and separate in a strip `1 + eps` times the sheet length.
    /// Returns a separator holding the feasible layout of `n + 1` sets, or None if the separation fails.
    fn insert_set(&mut self, best: &Found, eps: f32, deadline: Instant) -> Result<Option<Separator>> {
        let mut prob = SPProblem::new(self.instance.clone())?;
        prob.restore(&best.sol);
        let w0 = self.target_width;
        let delta = eps * w0;
        let split: f32 = self.rng.random_range(0.0..w0);
        prob.change_strip_width(w0 + delta)?;
        let to_shift = prob
            .layout()
            .placed_items()
            .iter()
            .filter(|(_, pi)| pi.shape().centroid().0 > split)
            .map(|(k, pi)| (k, pi.d_transf()))
            .collect_vec();
        for (pk, dt) in to_shift {
            let p = prob.remove_item(pk);
            let t = dt.compose().translate((delta, 0.0));
            prob.place_item(SPPlacement { item_idx: p.item_idx, d_transf: t.decompose() });
        }
        for item_idx in self.set_items.clone() {
            if self.lbf_place(&mut prob, item_idx).is_some() {
                continue;
            }
            let item = prob.instance().item(item_idx).clone();
            let rot = match item.allowed_orientations().rotations() {
                RotationRange::Discrete(a) if !a.is_empty() => *a.iter().choose(&mut self.rng).unwrap(),
                RotationRange::Continuous => self.rng.random_range(0.0..std::f32::consts::TAU),
                _ => 0.0,
            };
            let bb = item.shape_cd().transform_clone(&DTransformation::new(rot, (0.0, 0.0)).compose()).bbox();
            let (wx, wy) = (bb.x_max - bb.x_min, bb.y_max - bb.y_min);
            let (lo, hi) = (split - bb.x_min, split + delta - wx - bb.x_min);
            let tx = if hi > lo { self.rng.random_range(lo..hi) } else { split + 0.5 * (delta - wx) - bb.x_min };
            let tx = tx.clamp(-bb.x_min, w0 + delta - bb.x_max);
            let ty = if self.height > wy { self.rng.random_range(-bb.y_min..self.height - bb.y_max) } else { -bb.y_min };
            prob.place_item(SPPlacement { item_idx, d_transf: DTransformation::new(rot, (tx, ty)) });
        }
        let mut sep = Separator::new(prob, Xoshiro256PlusPlus::seed_from_u64(self.rng.random()), self.sep_config());
        let mut capped = BasicTerminator::new();
        let cap = std::time::Duration::from_secs_f64(2.0 * self.cfg.sep_cap_min);
        capped.timeout = Some(deadline.min(Instant::now() + cap).into());
        let (sol, ct) = sep.separate(&capped, &mut DummySolListener);
        if ct.get_total_loss() == 0.0 {
            sep.rollback(&sol, None);
            info!("[GROW] inserted set {} into a {:.1} mm gap", best.n + 1, delta);
            return Ok(Some(sep));
        }
        Ok(None)
    }

    /// Append one complete set to the same feasible incumbent. A partial construction is discarded.
    fn append_one(&mut self, incumbent: &SPSolution, order: &[usize], deadline: Instant) -> Result<Option<SPProblem>> {
        let mut prob = SPProblem::new(self.instance.clone())?;
        prob.restore(incumbent);
        let mut width = self.target_width;
        prob.change_strip_width(width)?;
        for &item in order {
            if Instant::now() >= deadline {
                return Ok(None);
            }
            while self.lbf_place(&mut prob, item).is_none() {
                let diameter = prob.instance().item(item).shape_cd().diameter();
                width += diameter.max(0.02 * width);
                if width > 4.0 * self.target_width + 10.0 * diameter || Instant::now() >= deadline {
                    return Ok(None);
                }
                prob.change_strip_width(width)?;
            }
        }
        prob.fit_strip()?;
        Ok(Some(prob))
    }

    fn choose_append(&mut self, incumbent: &SPSolution, order: &[usize], deadline: Instant) -> Result<Option<SPProblem>> {
        let Some(first) = self.append_one(incumbent, order, deadline)? else { return Ok(None) };
        if self.cfg.append_choice == AppendChoice::Single || first.strip_width() <= self.target_width
            || !order.windows(2).any(|pair| pair[0] != pair[1]) {
            return Ok(Some(first));
        }

        // The retained layout continues with its own generator, including when the alternative times out.
        let first_rng = self.rng.clone();
        self.rng = Xoshiro256PlusPlus::seed_from_u64(self.rng.random());
        let alternative_order = varied_append_order(order, &mut self.rng);
        let Some(second) = self.append_one(incumbent, &alternative_order, deadline)? else {
            self.rng = first_rng;
            return Ok(Some(first));
        };
        let (first_width, second_width) = (first.strip_width(), second.strip_width());
        let take_second = second_width < first_width;
        info!("[APPEND] initial={first_width:.2},{second_width:.2} alternate={take_second}");
        if take_second {
            Ok(Some(second))
        } else {
            self.rng = first_rng;
            Ok(Some(first))
        }
    }

    /// Insert the requested copies into a partial layout, tightening each
    /// clear raster placement using the original continuous collision model.
    fn raster_fill(
        &self, prob: &mut SPProblem, order: &[usize], deadline: Instant, weight: f64, bound: f32,
    ) -> Option<(f64, usize)> {
        use crate::raster::Grid;
        use sparrow::eval::sample_eval::SampleEvaluator;
        use sparrow::sample::coord_descent::{refine_coord_desc, CDConfig};
        use std::collections::HashMap;

        let mut grid = Grid::new(prob)?;
        let mut masks = HashMap::new();
        let mut rng = self.rng.clone();
        let mut hits = 0;
        let mut search_ms = 0.0;
        for &idx in order {
            if Instant::now() >= deadline { return None; }
            let item = prob.instance().item(idx).clone();
            let variants = masks.entry(idx).or_insert_with(|| self.fill_masks[idx].for_grid(&item, &grid));
            let call = Instant::now();
            let candidate = grid.best_weighted(variants, deadline, weight);
            search_ms += call.elapsed().as_secs_f64() * 1000.0;
            let mut evaluator = LBFEvaluator::new(prob.layout(), &item);
            let placed = candidate.and_then(|dt| {
                let eval = evaluator.evaluate_sample(dt, None);
                if !matches!(eval, SampleEval::Clear { .. }) { return None; }
                hits += 1;
                let cd = CDConfig {
                    t_step_init: 3.0, t_step_limit: 0.05,
                    r_step_init: 0.0, r_step_limit: 0.0, wiggle: false,
                };
                Some(refine_coord_desc((dt, eval), &mut evaluator, cd, &mut rng).0)
            });
            let dt = match placed {
                Some(dt) => dt,
                None if Instant::now() < deadline => {
                    match search_placement(prob.layout(), &item, None, evaluator, self.lbf_config(), &mut rng).0 {
                        Some((dt, SampleEval::Clear { .. })) => dt,
                        _ => return None,
                    }
                }
                None => return None,
            };
            let pk = prob.place_item(SPPlacement { item_idx: idx, d_transf: dt });
            let shape = prob.layout().placed_items()[pk].shape();
            // Remaining insertions never move this piece to the left.
            // Only competing ranks receive a finite bound. A pruned
            // layout is discarded and never enters compression.
            if shape.bbox().x_max >= bound {
                info!("[ROW] pruned fill at {:.1} against {bound:.1}", shape.bbox().x_max);
                return None;
            }
            grid.add(shape);
        }
        Some((search_ms, hits))
    }

    // A third construction starts from exactly the incumbent used by the v24 orders.
    // Keep the baseline random stream for the separator whichever construction wins.
    fn choose_raster_append(&mut self, incumbent: &SPSolution, order: &[usize], deadline: Instant) -> Result<Option<SPProblem>> {
        let start = Instant::now();
        let Some(baseline) = self.choose_append(incumbent, order, deadline)? else { return Ok(None) };
        let base_ms = start.elapsed().as_secs_f64() * 1000.0;
        let base_width = baseline.strip_width();
        if base_width <= self.target_width || Instant::now() >= deadline { return Ok(Some(baseline)); }
        let raster_start = Instant::now();
        let mut prob = SPProblem::new(self.instance.clone())?;
        prob.restore(incumbent);
        // The retained v24 candidate is already feasible at base_width. Extra space
        // lets us finish and measure a wider candidate even when v24 will be kept.
        prob.change_strip_width(base_width + 0.1 * self.target_width)?;
        let Some((search_ms, hits)) = self.raster_fill(&mut prob, order, deadline, 0.06, f32::INFINITY) else {
            return Ok(Some(baseline));
        };
        prob.fit_strip()?;
        let raster_width = prob.strip_width();
        let raster_ms = raster_start.elapsed().as_secs_f64() * 1000.0;
        info!("[RASTER] base_width={base_width:.3} raster_width={raster_width:.3} base_ms={base_ms:.3} raster_ms={raster_ms:.3} search_ms={search_ms:.3} hits={hits} pieces={}", order.len());
        Ok(Some(if raster_width < base_width { prob } else { baseline }))
    }

    pub fn grow(&mut self, start: Found, deadline: Instant, mut report: impl FnMut(&Found)) -> Result<Found> {
        // Reconstruct the next set count from scratch once the incremental
        // search has spent most of the budget. Keep its best layout on failure.
        // In width selection, a raster fill competes with both sampled
        // orders. Other rotation and append modes keep their explicit opt-in.
        let raster = self.cfg.append_fft
            || (self.cfg.rot_rect && self.cfg.append_choice == AppendChoice::Width);
        let rebuild = self.cfg.rot_rect && raster && self.shared.is_none();
        let finish = deadline;
        let now = Instant::now();
        let deadline = if rebuild {
            // Building a fine angle catalog and settling a long contact
            // chain both have a fixed setup cost even on short searches.
            let budget = deadline.saturating_duration_since(now);
            // Scale the minimum reconstruction time with the number of
            // placements a fine-angle trial will need to evaluate.
            let placements = self.set_items.len() * (start.n + 1);
            // The skyline beam adds another bank of row fits. Reserve
            // enough time for a few separation steps on the best of them.
            let setup = 2.40 + (0.0012 * placements as f64).min(1.25);
            let rebuild_time = budget.mul_f64(0.16)
                .max(std::time::Duration::from_secs_f64(setup))
                .min(budget.mul_f64(0.25));
            deadline - rebuild_time
        } else {
            deadline
        };
        let mut best = start;
        let set_items = self.set_items.clone();

        let mut last_gain = Instant::now();
        while Instant::now() < deadline && best.n < self.n_cap {
            self.adopt_shared(&mut best, deadline)?;
            if best.n >= self.n_cap {
                break;
            }
            // optional stall limit: stop when the last added set is too long ago
            let deadline = if self.cfg.stall_secs > 0.0 {
                deadline.min(last_gain + std::time::Duration::from_secs_f64(self.cfg.stall_secs))
            } else {
                deadline
            };
            // -- insertion into a small gap, then compression (falls back to appending)
            if self.cfg.insert_eps > 0.0 {
                let mut done = false;
                let mut eps = self.cfg.insert_eps;
                for _ in 0..3 {
                    if Instant::now() >= deadline {
                        break;
                    }
                    if let Some(mut sep) = self.insert_set(&best, eps, deadline)? {
                        if let Some(sol) = self.compress_to_target(&mut sep, deadline) {
                            best = Found { n: best.n + 1, sol };
                            info!("[GROW] {} sets feasible (insertion)", best.n);
                            report(&best);
                            last_gain = Instant::now();
                            done = true;
                        }
                        break;
                    }
                    eps *= 2.0;
                }
                if done || self.shared_n() > best.n {
                    continue;
                }
                if Instant::now() >= deadline {
                    break;
                }
            }
            let appended = if raster {
                self.choose_raster_append(&best.sol, &set_items, deadline)?
            } else {
                self.choose_append(&best.sol, &set_items, deadline)?
            };
            let Some(mut prob) = appended else {
                break;
            };
            let n_try = best.n + 1;
            info!("[GROW] trying {n_try} sets, appended set needs width {:.1} (target {:.1})", prob.strip_width(), self.target_width);

            if prob.strip_width() <= self.target_width {
                prob.change_strip_width(self.target_width)?;
                best = Found { n: n_try, sol: prob.save() };
                report(&best);
                last_gain = Instant::now();
                continue;
            }

            // A very long append needs a sequence of successful cuts.
            // Reserve an independent row search when even the nominal
            // number of cuts at a moderate pace exceeds the entire time
            // left, including the reconstruction allowance.
            let gap = prob.strip_width() / self.target_width - 1.0;
            // A dense append rarely keeps the initial stride. Budget
            // a failed full shift plus one fast recovery per nominal
            // step, and leave enough time to reconstruct from rows.
            // A gap smaller than one average set width can often
            // be absorbed by shifting the appended pieces locally.
            let dense = n_try as f64 > 0.85 * self.n_cap as f64
                && gap * n_try as f32 > 1.0;
            // Once even the exact area (without rounding n_cap down)
            // exceeds the utilization goal, allow for two half steps
            // following a failed cut before committing to a long append.
            let pace = if dense && n_try as f64 * self.set_fraction > 0.85 {
                self.cfg.sep_cap_min + 2.0 * self.cfg.fast_secs
            } else {
                (self.cfg.fast_secs + self.cfg.sep_cap_min) * if dense { 1.0 } else { 0.5 }
            };
            // A suffix using most of an average set width leaves
            // little room to absorb the next cut at high density.
            // Prefer redesigning that stack while the budget is intact.
            // With enough time for full catalog construction and a
            // fallback, compare new rows sooner on dense suffixes.
            // The shorter preview budget retains its original trigger.
            let room = finish.saturating_duration_since(Instant::now()).as_secs_f64();
            let enough = room > 10.0 * self.cfg.sep_cap_min;
            let dense_limit = if enough { 0.85 } else { 0.865 };
            let crowded = n_try as f64 * self.set_fraction > dense_limit
                && gap * n_try as f32 > 2.0 / 3.0;
            if rebuild && gap > (if dense || crowded { 3.5 } else { 5.0 }) * self.cfg.step_init
                && (crowded || (gap / self.cfg.step_init) as f64 * pace
                    > finish.saturating_duration_since(Instant::now()).as_secs_f64())
            {
                info!("[ROW] rebuild instead of long append, gap {gap:.3}, crowded={crowded}");
                break;
            }
            // The number of timed cuts on a failed append can vary.
            // Keep a copy of the stream for the independent row search
            // before those cuts start drawing random split positions.
            let row_stream = self.rng.clone();
            // -- compress back to the sheet length
            let mut sep = Separator::new(prob, Xoshiro256PlusPlus::seed_from_u64(self.rng.random()), self.sep_config());
            let compressed = if self.cfg.explore {
                self.explore_to_target(&mut sep, deadline)
            } else {
                let window = if rebuild && self.cfg.attempt_stall == 0.0 {
                    Some(finish.saturating_duration_since(deadline))
                } else { None };
                self.compress_with_rebuild(&mut sep, deadline, window, false, false)
            };
            match compressed {
                Some(sol) => {
                    best = Found { n: n_try, sol };
                    info!("[GROW] {n_try} sets feasible");
                    report(&best);
                    last_gain = Instant::now();
                }
                // out of time, or another portfolio search already found this many sets
                None if self.shared_n() > best.n && Instant::now() < deadline => continue,
                // stalled attempt: append the set again with fresh randomness
                None if self.cfg.attempt_stall > 0.0 && Instant::now() < deadline => {
                    info!("[GROW] attempt at {n_try} sets stalled, restarting it");
                    continue;
                }
                None => {
                    // When many separator windows fit in the rebuild,
                    // isolate its sampling from the preceding timed cuts.
                    // A short preview can just continue the same search.
                    if rebuild && finish.saturating_duration_since(Instant::now()).as_secs_f64()
                        >= 4.0 * self.cfg.sep_cap_min
                    {
                        self.rng = row_stream;
                    }
                    break;
                }
            }
        }
        while rebuild && best.n > 0 && best.n < self.n_cap && Instant::now() < finish {
            let started = Instant::now();
            let Some(found) = self.rows_fill(best.n + 1, finish, true, best.n)? else { break };
            info!("[ROW] late reconstruction reached {} sets", found.n);
            best = found;
            report(&best);

            // The first successful rebuild sometimes leaves enough time
            // for a fresh, denser strip. Cover the observed reconstruction
            // cost and at least three fine shifts plus two fast corrections.
            let now = Instant::now();
            let elapsed = now.saturating_duration_since(started).as_secs_f64();
            let minimum = 6.0 * self.cfg.sep_cap_min + 2.0 * self.cfg.fast_secs;
            let density = (best.n + 1) as f64 * self.set_fraction;
            let left = finish.saturating_duration_since(now).as_secs_f64();
            if density > 0.91 || left < minimum.max(1.2 * elapsed) {
                break;
            }
            if density > 0.89 {
                // Require spare time for row fitting and an optimistic
                // sequence of shifts. Very dense goals are worth pursuing
                // when even the first complete layout is fairly short.
                let preview = finish.min(now + std::time::Duration::from_secs_f64(
                    self.cfg.sep_cap_min,
                ));
                let Some(test) = self.row_candidate(best.n + 1, 0, crate::rows::Sampling::Standard,
                    0.06, &OnceLock::new(), preview, f32::INFINITY)?
                else { break };
                let gap = (test.strip_width() / self.target_width - 1.0).max(0.0);
                let cuts = f64::from(gap / self.cfg.step_init);
                // Very dense layouts regularly descend to fine cuts.
                // Reserve one full capped fine-cut window per nominal
                // shift before starting a new independent row search.
                let allowance = minimum + cuts * (3.0 * self.cfg.sep_cap_min);
                info!("[ROW] dense preview at {:.1}, allowance {allowance:.2}s", test.strip_width());
                if cuts > 7.5 || (gap > 0.0 && left < allowance.max(2.0 * elapsed)) { break; }
            }
            info!("[ROW] continuing after early success at next density {density:.4}");
        }
        Ok(best)
    }

    /// Cut positions for one shrink step of `delta`. Random (sparrow's default), or, with `split_free`, at the vertical
    /// bands with the most free area: a cut there creates less overlap for the separator to resolve. Free area is
    /// estimated by spreading each piece's area uniformly over its bounding box's x-extent.
    fn choose_splits(&mut self, prob: &SPProblem, width: f32, delta: f32) -> Vec<f32> {
        let k = self.cfg.splits.max(1);
        if !self.cfg.split_free {
            return (0..k).map(|_| self.rng.random_range(0.0..width)).collect();
        }
        let band = 10.0f32;
        let nb = ((width / band).ceil() as usize).max(1);
        let mut occ = vec![0.0f32; nb];
        for pi in prob.layout().placed_items().values() {
            let (bb, a) = (pi.shape().bbox(), pi.shape().area());
            let (x0, x1) = (bb.x_min.max(0.0), bb.x_max.min(width));
            if x1 <= x0 {
                continue;
            }
            let dens = a / (x1 - x0);
            let (b0, b1) = (((x0 / band) as usize).min(nb - 1), ((x1 / band) as usize).min(nb - 1));
            for (b, o) in occ.iter_mut().enumerate().take(b1 + 1).skip(b0) {
                let lo = (b as f32 * band).max(x0);
                let hi = ((b + 1) as f32 * band).min(x1);
                *o += dens * (hi - lo).max(0.0);
            }
        }
        // free area in a window of about the shift per cut, centred on each band
        let win = ((delta / k as f32 / band).ceil() as usize).max(1);
        let cap = band * self.height;
        let free: Vec<f32> = occ.iter().map(|o| (cap - o).max(0.0)).collect();
        let mut score: Vec<(f32, usize)> = (0..nb)
            .map(|c| {
                let lo = c.saturating_sub(win / 2);
                let hi = (c + win / 2 + 1).min(nb);
                (free[lo..hi].iter().sum::<f32>(), c)
            })
            .collect();
        score.sort_by(|a, b| b.0.total_cmp(&a.0));
        // pick k well separated cuts, each at random among the best 5 % of the remaining bands
        let mut chosen: Vec<f32> = vec![];
        let top = (nb / 20).max(3);
        let min_dist = (width / (2 * k) as f32).max(band * win as f32);
        for _ in 0..k {
            let cands: Vec<usize> = score
                .iter()
                .filter(|(_, c)| chosen.iter().all(|&x| (x - (*c as f32 + 0.5) * band).abs() >= min_dist))
                .take(top)
                .map(|&(_, c)| c)
                .collect();
            let Some(&c) = cands.iter().choose(&mut self.rng) else { break };
            chosen.push((c as f32 + 0.5) * band);
        }
        if chosen.is_empty() {
            chosen.push(self.rng.random_range(0.0..width));
        }
        chosen
    }

    /// Shrinks the strip of a feasible layout until it reaches `target_width`.
    /// Returns the feasible layout at the target width, or None when the deadline hits first.
    /// Runs the LP compaction on the feasible layout in `sep`; true if it shortened the strip.
    fn lp_compact(
        &self, sep: &mut Separator, lp: &crate::compact::LpConfig, deadline: Instant, seam: bool,
    ) -> bool {
        if self.cfg.rot_rect && sep.prob.strip_width() > self.target_width
            && sep.prob.strip_width() < self.target_width * 1.04
            && (if seam {
                crate::contact::settle_seam(sep, self.target_width, deadline)
            } else {
                crate::contact::squeeze(sep, self.target_width, deadline)
            })
        {
            return true;
        }
        if (sep.prob.strip_width() as f64) > self.target_width as f64 * (1.0 + lp.near) {
            return false;
        }
        match crate::compact::compact(sep, lp, deadline) {
            Some(st) => {
                info!(
                    "[LPC] width {:.1} -> {:.1} ({} steps, {} rows, {:.2}s, LP {:.2}s)",
                    st.w_before, st.w_after, st.iters, st.rows, st.secs, st.solve_secs
                );
                true
            }
            None => false,
        }
    }

    /// Sparrow's exploration phase (Gardeyn 2025, Alg. 12) on the appended layout, stopped as soon as a feasible
    /// layout fits the sheet length.
    fn explore_to_target(&mut self, sep: &mut Separator, deadline: Instant) -> Option<SPSolution> {
        let mut cfg = DEFAULT_SPARROW_CONFIG.expl_cfg;
        cfg.separator_config = self.sep_config();
        let hit = Arc::new(std::sync::atomic::AtomicBool::new(false));
        let mut listener = TargetListener { target: self.target_width, hit: hit.clone(), best: None };
        let term = TargetTerm { timeout: Some(deadline), hit };
        sparrow::optimizer::explore::exploration_phase(sep, &mut listener, &term, &cfg);
        listener.best
    }

    fn compress_to_target(&mut self, sep: &mut Separator, deadline: Instant) -> Option<SPSolution> {
        self.compress_with_rebuild(sep, deadline, None, false, false)
    }

    fn compress_with_rebuild(
        &mut self, sep: &mut Separator, deadline: Instant, window: Option<std::time::Duration>,
        row_cut: bool, has_alternate: bool,
    ) -> Option<SPSolution> {
        let mut consecutive = 0;
        let mut capped_shortfall = 0.0;
        // sets in this layout (to abort when another portfolio search already has as many)
        let n_here = sep.prob.layout().placed_items().len() / self.set_items.len().max(1);
        // the freshly appended layout is feasible: close the slack of the whole layout first
        if let Some(lp) = self.cfg.lp.filter(|l| l.after_feasible) {
            self.lp_compact(sep, &lp, deadline, false);
        }
        let mut last_feasible = sep.prob.save();
        let mut lp_tried_here = false;
        let mut gradual_at = f32::INFINITY;
        let mut previous_repair = false;
        let mut approach: Option<SPSolution> = None;
        let mut retraced = false;
        let mut adopted_at_width = 0usize;
        let mut from_adoption = false;
        let mut step = self.cfg.step_init;
        let mut typical_dt = self.cfg.fast_secs;
        let mut last_gain = Instant::now();
        let mut cost_per_mm = 0.0;
        let mut intense = false;
        let mut pool: Vec<(SPSolution, f32)> = vec![];
        let mut listener = DummySolListener;
        // stall detection: last time the feasible width shrank by at least 0.05 %
        let (mut stall_w, mut stall_t) = (last_feasible.strip_width(), Instant::now());

        'compress: loop {
            if self.shared_n() >= n_here {
                return None;
            }
            let w_feas = last_feasible.strip_width();
            if w_feas <= self.target_width {
                return Some(last_feasible);
            }
            if Instant::now() >= deadline {
                return None;
            }
            if w_feas < stall_w * (1.0 - 0.0005) {
                (stall_w, stall_t) = (w_feas, Instant::now());
            } else if self.cfg.attempt_stall > 0.0 && stall_t.elapsed().as_secs_f64() > self.cfg.attempt_stall {
                return None;
            }
            // Save the approach before short cuts harden the contact
            // network. This snapshot is independent of the failed pool.
            // Refresh the checkpoint every few minimum strides. A
            // stale snapshot can give back most of a difficult fit.
            if row_cut && !retraced
                && w_feas < self.target_width * 1.011
                && step <= self.cfg.step_min * 2.0
                && approach.as_ref().is_none_or(|old|
                    old.strip_width() - w_feas >= 3.0 * self.cfg.step_min * w_feas)
            {
                approach = Some(last_feasible.clone());
            }
            // shrink from the last feasible layout, splitting at a random position
            let w_next = (w_feas * (1.0 - step)).max(self.target_width);
            let fresh = sep.prob.strip_width() != w_next;
            if fresh {
                if sep.prob.strip_width() != w_feas {
                    sep.change_strip_width(w_feas, None).ok()?;
                    sep.rollback(&last_feasible, None);
                }
                // cut the strip at one or more positions and slide the parts left (rightmost cut first, so the
                // positions of the cuts to its left stay valid)
                let delta = w_feas - w_next;
                let mut splits = self.choose_splits(&sep.prob, w_feas, delta);
                splits.sort_by(|a, b| b.total_cmp(a));
                let k = splits.len();
                for (i, &x) in splits.iter().enumerate() {
                    let w = if i + 1 == k { w_next } else { w_feas - delta * (i + 1) as f32 / k as f32 };
                    let shifted = if row_cut && !self.cfg.split_free && k == 1 {
                        let reduce = step > self.cfg.step_min && delta > self.cfg.step_min * w_feas
                            && w_feas < self.target_width * 1.02;
                        match seam::shift(&mut sep.prob, x, delta, deadline, reduce) {
                            seam::Shift::Applied => true,
                            seam::Shift::Fallback => false,
                            seam::Shift::Reduce => {
                                step = (0.5 * delta / w_feas).max(self.cfg.step_min);
                                continue 'compress;
                            }
                        }
                    } else { false };
                    sep.change_strip_width(w, Some(if shifted { f32::MAX } else { x })).ok()?;
                }
                pool.clear();
                adopted_at_width = 0;
                from_adoption = false;
            }
            // close to the target: fewer but more thorough separation iterations
            if !intense && self.cfg.intense_frac > 0.0 && w_feas <= self.target_width * (1.0 + self.cfg.intense_frac) {
                let [cs, fs, cd, it, st] = self.cfg.intense_cfg;
                let sc = SampleConfig { n_container_samples: cs, n_focussed_samples: fs, n_coord_descents: cd };
                sep.config.sample_config = sc;
                sep.config.iter_no_imprv_limit = it;
                sep.config.strike_limit = st;
                for w in sep.workers.iter_mut() {
                    w.sample_config = sc;
                }
                intense = true;
                info!("[CMPR] intense separation from width {w_feas:.1}");
            }
            // cap one separation: a failing one otherwise burns many seconds that smaller steps use better
            let t_sep = Instant::now();
            let cap = (self.cfg.sep_cap_mult * typical_dt).max(self.cfg.sep_cap_min) * if step <= self.cfg.step_min { 2.0 } else { 1.0 };
            // A stride enlarged after a fast shift can overshoot the
            // space that remains in an append. Budget two fast shifts
            // before returning to a shorter stride on a long contraction.
            let cap = if window.is_some() && step > self.cfg.step_init
                && w_feas > self.target_width * (1.0 + 3.0 * self.cfg.step_init)
            {
                cap.min((2.0 * self.cfg.fast_secs).max(0.5 * self.cfg.sep_cap_min))
            } else { cap };
            // With only a few windows left, spending the whole
            // first one on a blocked append can prevent an easy half
            // step and a fresh row search. Preserve time for both.
            let cap = if window.is_some() && step == self.cfg.step_init
                && w_feas > self.target_width * (1.0 + self.cfg.step_init)
                && w_feas <= self.target_width * (1.0 + 3.0 * self.cfg.step_init)
                && deadline.saturating_duration_since(t_sep).as_secs_f64() < 7.0 * self.cfg.sep_cap_min
            {
                cap.min((2.0 * self.cfg.fast_secs).max(0.5 * self.cfg.sep_cap_min))
            } else { cap };
            // Two fast successes enlarge a row cut by more than
            // half the usual stride. Limit the first speculative
            // attempt so a narrower follow-up still has time to run.
            let cap = if row_cut && step > 1.5 * self.cfg.step_init
                && w_feas - w_next > self.cfg.step_init * w_feas
            {
                cap.min((2.0 * self.cfg.fast_secs).max(0.5 * self.cfg.sep_cap_min))
            } else { cap };
            // Bound the exploratory step after regrowing a fine
            // shift. The neighboring half step is much cheaper if
            // projection can distribute the displacement.
            let cap = if row_cut && step > self.cfg.step_min
                && step < 1.2 * self.cfg.step_min
                && w_feas < self.target_width * 1.015
            {
                cap.min(self.cfg.sep_cap_min)
            } else { cap };
            // A projected seam may stall after the stride has grown
            // past half a step. Spend one window on local separation
            // before going back to a shorter projected displacement.
            let cap = if row_cut && fresh && step < self.cfg.step_min
                && step > 0.5 * self.cfg.step_min && w_next > self.target_width
            {
                cap.min(self.cfg.sep_cap_min)
            } else { cap };
            // A slow prior success can inflate several later windows.
            // On the finest seams, alternate a bounded local search and
            // a simultaneous contact repair while a retry is still useful.
            let cap = if row_cut && step <= self.cfg.step_min && w_feas < self.target_width * 1.015 {
                cap.min(3.0 * self.cfg.sep_cap_min)
            } else { cap };
            // If the previous fine shift needed a collective repair,
            // the next one often redistributes the same edge contacts.
            // Run the repair earlier on the first attempt at this width.
            let cuts_left = (w_feas - self.target_width) / (self.cfg.step_min * w_feas);
            let repair_budget = f64::from(cuts_left) * 1.5 * self.cfg.sep_cap_min;
            let cap = if previous_repair && fresh && step == self.cfg.step_min
                && deadline.saturating_duration_since(t_sep).as_secs_f64() < repair_budget
            {
                cap.min(0.75 * self.cfg.sep_cap_min)
            } else { cap };
            previous_repair = false;
            // If the final cut is shorter than the nominal minimum,
            // leave a full half of the local window to bisect it.
            let cap = if fresh && row_cut && w_next == self.target_width && step >= self.cfg.step_min
                && w_feas - w_next <= self.cfg.step_min * w_feas && w_feas - w_next > 0.5
            {
                cap.min(0.5 * deadline.saturating_duration_since(t_sep).as_secs_f64())
                    .min(self.cfg.sep_cap_min)
            } else { cap };
            let mut capped = BasicTerminator::new();
            // Preserve time for a repair and a final projection when a
            // nearly resolved seam would otherwise run to the deadline.
            let mut stop = deadline;
            if row_cut && step < self.cfg.step_init && w_feas < self.target_width * 1.01 {
                let left = deadline.saturating_duration_since(t_sep);
                if left.as_secs_f64() > self.cfg.sep_cap_min {
                    let reserve = left.mul_f64(0.22).min(std::time::Duration::from_secs_f64(
                        self.cfg.sep_cap_min * 0.65,
                    ));
                    stop -= reserve;
                }
            }
            capped.timeout = Some(stop.min(t_sep + std::time::Duration::from_secs_f64(cap)).into());
            // A fresh sub-minimum cut initially has only small
            // penetrations along its split. Share the displacement
            // before individual moves scatter the loaded contacts.
            let small = row_cut && fresh && (step < self.cfg.step_min
                || (w_next == self.target_width && w_feas - w_next <= self.cfg.step_min * w_feas))
                && sep.ct.get_total_loss() > 0.0;
            let (mut sol, ct) = if small && crate::contact::probe(
                sep, w_next, stop.min(t_sep + std::time::Duration::from_secs_f64(
                    0.35 * self.cfg.sep_cap_min,
                )),
            ) {
                info!("[CUT] projected fine seam at {w_next:.1}");
                (sep.prob.save(), sep.ct.save())
            } else {
                sep.separate(&capped, &mut listener)
            };
            let mut loss = ct.get_total_loss();
            // Single-piece separation can leave a few blocked contacts.
            // Try resolving them by a simultaneous rigid motion before
            // reverting the whole cut. Rebuild the tracker to verify it.
            // At minimum stride the alternative is a full retry of the
            // same cut. Allow a wider band of residuals in the last
            // one and a half nominal steps before taking that retry.
            let repair_limit = if step <= self.cfg.step_min && w_feas < self.target_width * 1.015 {
                (3.0 * (w_feas - w_next) * self.height).clamp(5000.0, 30000.0)
            } else { 5000.0 };
            if row_cut && loss > 0.0 && loss < repair_limit && Instant::now() < deadline {
                // A timed strike can finish on a different contact
                // chain from the lowest-loss snapshot. Try both in a
                // shared window before discarding a promising cut.
                let live = sep.ct.get_total_loss();
                let start = Instant::now();
                let until = deadline.min(start + std::time::Duration::from_secs_f64(
                    self.cfg.sep_cap_min * 0.5));
                let first = if live > loss {
                    start + until.saturating_duration_since(start).mul_f64(0.45)
                } else { until };
                let mut fits = crate::contact::probe(sep, w_next, first);
                if !fits && live > loss && Instant::now() < until {
                    info!("[CUT] restoring residual {loss:.2} from live loss {live:.2}");
                    sep.rollback(&sol, Some(&ct));
                    fits = crate::contact::probe(sep, w_next, until);
                }
                if fits {
                    info!("[CUT] repaired residual loss {loss:.2} at {w_next:.1}");
                    previous_repair = step <= self.cfg.step_min;
                    sol = sep.prob.save();
                    loss = 0.0;
                }
            }
            let dt = t_sep.elapsed().as_secs_f64();
            if loss == 0.0 {
                if adopted_at_width > 0 {
                    info!("[T13] feasible width={w_next} adoptions={adopted_at_width} direct={from_adoption}");
                    adopted_at_width = 0;
                    from_adoption = false;
                }
                info!("[CMPR] feasible at width {:.1} (step {:.3}%, {dt:.2}s)", sol.strip_width(), step * 100.0);
                // If a large failed cut was followed by a cheap half
                // step, recover some of the stride. A small timing
                // margin avoids taking a much longer route after a
                // borderline first success on the appended strip.
                let recovered = window.is_some() && consecutive > 0
                    && step == 0.5 * self.cfg.step_init;
                consecutive = 0;
                capped_shortfall = 0.0;
                last_feasible = sol;
                lp_tried_here = false;
                if let Some(lp) = self.cfg.lp.filter(|l| l.after_feasible) {
                    if self.lp_compact(sep, &lp, deadline, row_cut) {
                        last_feasible = sep.prob.save();
                    }
                }
                typical_dt = 0.7 * typical_dt + 0.3 * dt;
                // Include failed attempts and LP time between actual
                // improvements. Estimate seconds per millimeter of net
                // contraction, giving recent cuts the most weight.
                if let Some(allotment) = window {
                    let now = Instant::now();
                    let gain = w_feas - last_feasible.strip_width();
                    if gain > 0.0 {
                        let elapsed = now.saturating_duration_since(last_gain).as_secs_f64();
                        cost_per_mm = 0.5 * (cost_per_mm + elapsed / f64::from(gain));
                        last_gain = now;
                    }
                    let left = deadline.saturating_duration_since(now).as_secs_f64();
                    let gap = last_feasible.strip_width() - self.target_width;
                    let forecast = cost_per_mm * f64::from(gap);
                    // The next small step can overshoot the switch by
                    // several seconds even when it makes some progress.
                    // Account for at most one extra separator window.
                    let next = (cost_per_mm * f64::from(step * w_feas)).min(self.cfg.sep_cap_min);
                    // A long forecast usually includes several failed
                    // steps for every small net advance. Move the switch
                    // forward when even doubling the pace is insufficient.
                    if step <= self.cfg.step_init * 0.25 && gap > self.target_width * 0.02
                        && left < 3.8 * allotment.as_secs_f64() + next && forecast > 2.0 * left
                    {
                        info!("[ROW] slower than budget, {forecast:.1}s predicted for {gap:.1}mm");
                        return None;
                    }
                }
                // time-aware step: big steps only while separation stays cheap (far from the density limit)
                let fast = self.cfg.fast_secs * if recovered { 1.25 } else { 1.0 };
                step = if dt < fast {
                    (step * 1.3).min(self.cfg.step_max)
                } else if dt > self.cfg.slow_secs {
                    (step * 0.6).max(self.cfg.step_min)
                } else {
                    step
                };
                continue;
            }
            info!("[CMPR] infeasible at width {:.1} (step {:.3}%, {dt:.2}s, loss {loss:.3})", sep.prob.strip_width(), step * 100.0);
            consecutive += 1;
            // Count a shortened enlarged-stride trial as one nominal
            // failed separation when detecting a stall at this width.
            if window.is_some() && step > self.cfg.step_init && dt >= cap {
                capped_shortfall += (self.cfg.sep_cap_min - cap).max(0.0);
            }
            // Repeatedly halving the cut can spend an entire search on
            // the same blocked strip. Try one independent reconstruction
            // with the time otherwise available to the next few cuts.
            let now = Instant::now();
            // When more than three nominal cuts remain, two failed
            // separator windows already leave little chance of finishing
            // the current strip. Give those extra cuts to row search.
            let long = w_feas > self.target_width * (1.0 + 3.0 * self.cfg.step_init);
            // Absorb a small amount of timing variation on long
            // contractions. Avoid another full separator pass if the
            // switching point is only a fraction of a pass away.
            let margin = if long { 0.2 * self.cfg.sep_cap_min } else { 0.0 };
            // A costly failure can leave too little time to shrink
            // a very long append. Leave a larger reconstruction window
            // if more than five nominal cuts are still needed.
            let remaining = deadline.saturating_duration_since(now).as_secs_f64();
            let windows = if w_feas > self.target_width * (1.0 + 5.0 * self.cfg.step_init) {
                4.0
            } else { 2.0 };
            // After a large failed step the next attempt halves the
            // shift. Even a string of fast successes can run out of time
            // if there are still many such steps between here and target.
            // A larger step means the previous shift was fast enough
            // to increase the stride. Allow one reduction from that
            // successful pace before applying a conservative forecast.
            // A fast first shift can be followed by a much larger
            // failed cut. When its loss exceeds twice the removed area,
            // price the remaining half strides as full separator windows.
            if window.is_some() && long && step > self.cfg.step_init && dt >= 0.95 * cap
                && loss > 2.0 * (w_feas - w_next) * self.height
            {
                let cuts = (w_feas - self.target_width) / (0.5 * step * w_feas);
                if remaining < f64::from(cuts) * self.cfg.sep_cap_min {
                    info!("[ROW] switching after large loss {loss:.1} with {cuts:.1} cuts left");
                    return None;
                }
            }
            if window.is_some() && long && step == self.cfg.step_init && dt >= self.cfg.sep_cap_min {
                let cuts = (w_feas - self.target_width) / (0.5 * step * w_feas);
                // Budget at least half a separator window per shift
                // after an expensive failure, even for fast local moves.
                let pace = (1.5 * self.cfg.fast_secs).max(0.5 * self.cfg.sep_cap_min);
                if cuts > 5.0 && remaining < f64::from(cuts) * pace {
                    info!("[ROW] switching before {cuts:.1} half steps");
                    return None;
                }
            }
            if window.is_some() && long && remaining <= self.cfg.sep_cap_min * windows
                && dt >= self.cfg.sep_cap_min && loss as f64 > 2.0 * (w_feas - w_next) as f64 * self.height as f64
            {
                info!("[ROW] stalled with {remaining:.2}s left before reconstruction");
                return None;
            }
            if row_cut && fresh && step < self.cfg.step_min
                && step > 0.5 * self.cfg.step_min && w_next > self.target_width
                && loss > 2.0 * self.height * (w_feas - w_next)
                && remaining > self.cfg.sep_cap_min
            {
                step *= 0.5;
                sep.change_strip_width(w_feas, None).ok()?;
                sep.rollback(&last_feasible, None);
                continue;
            }
            // Two failed separator windows on the exact same fine
            // cut rarely clear a wide strip. Spend the remaining time
            // on an independently fitted row, keeping near fits alive.
            // If a fresh half step is itself blocked well short
            // of the target, the preceding full step was already
            // unsuccessful. Avoid burning another window at this cut.
            let blocked_half = step < self.cfg.step_min && w_feas > self.target_width * 1.006
                && loss > 2.0 * self.height * (w_feas - w_next);
            if has_alternate && row_cut && step <= self.cfg.step_min && (!fresh || blocked_half)
                && w_feas > self.target_width * 1.0015
                && remaining > 6.0 * self.cfg.sep_cap_min
            {
                info!("[ROW] trying another arrangement after a repeated fine loss at {w_next:.1}");
                return None;
            }
            // With no useful independent row left, retry from the
            // previous approach with a different cut. This allows the
            // chain to change before the final slides lock it again.
            // A fresh half step can fail with a displacement loss
            // much larger than the area removed. When there is not
            // enough time for an independent row, skip one full retry.
            let blocked = step < self.cfg.step_min
                && loss > 2.0 * self.height * (w_feas - w_next)
                && (!has_alternate || remaining <= 6.0 * self.cfg.sep_cap_min);
            if row_cut && (!fresh || blocked) && !retraced && step <= self.cfg.step_min
                && remaining > 2.0 * self.cfg.sep_cap_min
                && w_feas > self.target_width + 0.5
                && let Some(previous) = approach.take()
            {
                let back = previous.strip_width();
                if back - w_feas > 1.0 || step < self.cfg.step_min {
                    log::info!("[ROW] retracing a locked chain from {w_feas:.1} to {back:.1}");
                    sep.change_strip_width(back, Some(f32::MAX)).ok()?;
                    sep.rollback(&previous, None);
                    last_feasible = previous;
                    retraced = true;
                    gradual_at = f32::INFINITY;
                    pool.clear();
                    adopted_at_width = 0;
                    from_adoption = false;
                    consecutive = 0;
                    lp_tried_here = false;
                    typical_dt = self.cfg.fast_secs;
                    step = if remaining < 6.0 * self.cfg.sep_cap_min {
                        0.4 * self.cfg.step_min
                    } else { 1.5 * self.cfg.step_min };
                    (stall_w, stall_t) = (back, now);
                    continue;
                }
            }
            // After two expensive losses at the minimum step, the
            // remaining append needs many successful shifts on the
            // same contact chain. Rebuild while time still permits it.
            if window.is_some() && step <= self.cfg.step_min
                && !fresh && dt >= self.cfg.sep_cap_min
                && loss > 2.0 * self.height * (w_feas - w_next)
            {
                let fine_cuts = (w_feas - self.target_width) / (step * w_feas);
                if fine_cuts > 8.0 && f64::from(fine_cuts) * self.cfg.sep_cap_min > remaining {
                    info!("[ROW] stalled append needs {fine_cuts:.1} more minimum shifts");
                    return None;
                }
            }
            // At the minimum step another attempt will retry the
            // same width for up to twice the ordinary window. Charge
            // one observed retry when checking a long stalled strip.
            let retry = if long && step <= self.cfg.step_min { dt.min(cap) } else { 0.0 };
            if let Some(allotment) = window
                && consecutive >= (if long { 2 } else { 3 }) && w_feas > self.target_width * 1.02
                && stall_t.elapsed().as_secs_f64() + capped_shortfall >= self.cfg.sep_cap_min * (if long { 2.0 } else { 2.5 })
                && deadline.saturating_duration_since(now).as_secs_f64()
                    <= allotment.as_secs_f64() * (if long { 3.0 } else { 1.5 }) + margin + retry
            {
                // A fraction of a separator window is still useful for
                // ranking complete rows. Preserve it for reconstruction.
                info!("[ROW] switching to reconstruction after {consecutive} unsuccessful cuts");
                return None;
            }
            // If the remaining gap is already shorter than the
            // minimum step, the normal clamp retries exactly the same
            // seam. Bisect the actual displacement on a fresh attempt.
            if row_cut && w_next == self.target_width && step >= self.cfg.step_min
                && w_feas - w_next <= self.cfg.step_min * w_feas
                && w_feas - w_next > 0.5 && remaining > 0.5 * self.cfg.sep_cap_min
            {
                step = 0.5 * (w_feas - w_next) / w_feas;
                sep.change_strip_width(w_feas, None).ok()?;
                sep.rollback(&last_feasible, None);
                continue;
            }
            if step > self.cfg.step_min {
                // too ambitious: go back to the last feasible width and try a smaller step
                // When the last cut was capped at the target, halve
                // the shift actually attempted. An unchanged target
                // would select nearly the same minimum cut a second time.
                let failed = if row_cut && w_next == self.target_width { step.min((w_feas - w_next) / w_feas) } else { step };
                // A regrown fine step can be just above the minimum.
                // If it encounters a large loss, clamping the retry
                // to the minimum barely moves the seam. Go straight
                // to the existing half step from the feasible layout.
                let short_retry = row_cut && failed < 1.2 * self.cfg.step_min
                    && w_feas < self.target_width * 1.015
                    && loss > 2.0 * self.height * (w_feas - w_next)
                    && remaining > self.cfg.sep_cap_min;
                step = if short_retry {
                    0.5 * self.cfg.step_min
                } else { (failed * 0.5).max(self.cfg.step_min) };
                sep.change_strip_width(w_feas, None).ok()?;
                sep.rollback(&last_feasible, None);
                continue;
            }
            // A narrow minimum cut can repeatedly split the same
            // cluster. Try marching the wall through the feasible strip
            // once per cluster before returning to discrete restarts.
            if row_cut && step < self.cfg.step_min && w_feas < self.target_width * 1.012
                && w_feas + self.cfg.step_min * w_feas < gradual_at
                && remaining > 1.5 * self.cfg.sep_cap_min
            {
                gradual_at = w_feas;
                sep.change_strip_width(w_feas, Some(f32::MAX)).ok()?;
                sep.rollback(&last_feasible, None);
                let secs = (0.45 * remaining).min(3.5 * self.cfg.sep_cap_min);
                let until = now + std::time::Duration::from_secs_f64(secs);
                if crate::contact::advance_wall(sep, self.target_width, until) {
                    return Some(sep.prob.save());
                }
                sep.change_strip_width(w_next, Some(f32::MAX)).ok()?;
                sep.rollback(&sol, Some(&ct));
            }
            // A blocked minimum cut can still displace many tight
            // contacts by several millimeters. Before random restarts,
            // grant each rebuilt width one smaller cut from its last
            // feasible snapshot. A successful cut can regrow naturally.
            // Let an independent backup take a half step on a
            // longer row as well. There is no other plan left to try.
            let fine_range = if has_alternate { 1.015 } else { 1.02 };
            if row_cut && step == self.cfg.step_min && w_feas < self.target_width * fine_range
                && w_feas - self.target_width > 0.5 * step * w_feas
                && remaining > self.cfg.sep_cap_min
            {
                step *= 0.5;
                sep.change_strip_width(w_feas, None).ok()?;
                sep.rollback(&last_feasible, None);
                continue;
            }
            // smallest step and still stuck: first try to compact the last feasible layout by LP
            if let Some(lp) = self.cfg.lp.filter(|l| l.when_stuck) {
                if !lp_tried_here {
                    lp_tried_here = true;
                    sep.change_strip_width(w_feas, Some(f32::MAX)).ok()?;
                    sep.rollback(&last_feasible, None);
                    if self.lp_compact(sep, &lp, deadline, row_cut) {
                        last_feasible = sep.prob.save();
                        lp_tried_here = false;
                        step = self.cfg.step_init;
                        pool.clear();
                        adopted_at_width = 0;
                        from_adoption = false;
                        continue;
                    }
                    // The restart pool is at the failed shrink width. Synchronise workers as well as
                    // the master before restoring a pool layout after the LP attempt.
                    sep.change_strip_width(w_next, Some(f32::MAX)).ok()?;
                }
            }
            // smallest step and still stuck: sparrow-style restart from a pool of near-feasible layouts
            let added = pool.binary_search_by(|(_, l)| l.partial_cmp(&loss).unwrap())
                .unwrap_or_else(|i| i);
            pool.insert(added, (sol, loss));
            let pick = {
                let d = Normal::new(0.0, 0.25).unwrap();
                let s: f32 = d.sample(&mut self.rng);
                ((s.abs().min(0.999)) * pool.len() as f32) as usize
            };
            if self.cfg.pool_fusion != FusionMode::Off {
                let start = Instant::now();
                let (status, result) = if pool.len() == 1 {
                    ("first", None)
                } else if start >= deadline {
                    ("deadline", None)
                } else {
                    // The new failed layout and the best earlier layout at this width.
                    let other = usize::from(added == 0);
                    let result = sep.fuse_pool_parents([&pool[added].0, &pool[other].0], &|| Instant::now() >= deadline);
                    (if result.is_some() { "evaluated" } else { "incompatible" }, result)
                };
                if self.cfg.pool_fusion == FusionMode::Probe {
                    let (best, mixed) = result.unwrap_or((f32::NAN, f32::NAN));
                    eprintln!(
                        "T13POOL,{},{},{w_next},{status},{best},{mixed},{}",
                        pool.len(), sep.ct.size, start.elapsed().as_micros()
                    );
                } else if let Some((best, mixed)) = result {
                    if mixed < best {
                        adopted_at_width += 1;
                        from_adoption = true;
                        info!("[T13] adopt width={w_next} best={best} mixed={mixed}");
                        if mixed == 0. {
                            info!("[T13] feasible width={w_next} adoptions={adopted_at_width} direct=true");
                            adopted_at_width = 0;
                            from_adoption = false;
                            last_feasible = sep.prob.save();
                            lp_tried_here = false;
                            pool.clear();
                        }
                        // A strict improvement gets one separation pass without disruption.
                        continue;
                    }
                }
            }
            from_adoption = false;
            let chosen = pool[pick].0.clone();
            sep.rollback(&chosen, None);
            disrupt_solution(sep, 0.75);
        }
    }

}

/// Diversify the existing size-priority order while still favouring high-ranked pieces.
fn varied_append_order(order: &[usize], rng: &mut Xoshiro256PlusPlus) -> Vec<usize> {
    if order.is_empty() { return Vec::new(); }
    let mut chunk = order.len().isqrt();
    if chunk * chunk < order.len() { chunk += 1; }
    let mut buckets: Vec<_> = order.chunks(chunk).map(<[usize]>::to_vec).collect();
    let mut varied = Vec::with_capacity(order.len());
    while !buckets.is_empty() {
        let rank = (rng.random::<u64>().trailing_zeros() as usize).min(buckets.len() - 1);
        let bucket = &mut buckets[rank];
        let index = rng.random_range(0..bucket.len());
        varied.push(bucket.swap_remove(index));
        if bucket.is_empty() { buckets.remove(rank); }
    }
    if varied == order {
        if let Some(other) = order.iter().position(|&i| i != order[0]) { varied.swap(0, other); }
    }
    varied
}

/// Stops sparrow's exploration at the deadline or once a layout fits the target width.
struct TargetTerm {
    timeout: Option<Instant>,
    hit: Arc<std::sync::atomic::AtomicBool>,
}

impl sparrow::util::terminator::Terminator for TargetTerm {
    fn kill(&self) -> bool {
        self.hit.load(std::sync::atomic::Ordering::Relaxed) || self.timeout.is_some_and(|t| Instant::now() >= t)
    }
    fn new_timeout(&mut self, timeout: std::time::Duration) {
        self.timeout = Some(Instant::now() + timeout);
    }
    fn timeout_at(&self) -> Option<Instant> {
        self.timeout
    }
}

/// Keeps the first feasible exploration layout at or below the target width.
struct TargetListener {
    target: f32,
    hit: Arc<std::sync::atomic::AtomicBool>,
    best: Option<SPSolution>,
}

impl sparrow::util::listener::SolutionListener for TargetListener {
    fn report(&mut self, report: sparrow::util::listener::ReportType, sol: &SPSolution) {
        use sparrow::util::listener::ReportType;
        if matches!(report, ReportType::ExplFeas) && sol.strip_width() <= self.target && self.best.is_none() {
            self.best = Some(sol.clone());
            self.hit.store(true, std::sync::atomic::Ordering::Relaxed);
        }
    }
}

/// Tiny normalized interiors can force jagua's breadth-first pole search to
/// allocate millions of cells before the ordinary import has a chance to fail.
fn unresolved_interior(vertices: &[[f64; 2]], area: f64) -> bool {
    let (mut lo, mut hi) = (vertices[0], vertices[0]);
    for &[x, y] in &vertices[1..] {
        lo = [lo[0].min(x), lo[1].min(y)];
        hi = [hi[0].max(x), hi[1].max(y)];
    }
    let extent_sq = (hi[0] - lo[0]).powi(2) + (hi[1] - lo[1]).powi(2);
    // Use the importer's relative edge resolution as the normalized area cutoff.
    area <= f64::from(jagua_rs::geometry::primitives::SPolygon::MIN_EDGE_LENGTH_RATIO) * extent_sq
}

/// A search-only enclosure for a numerically thin or rejected contour. Vertices stay in the
/// source coordinate frame so the recovered rigid motion also applies to the input.
fn contour_enclosure(vertices: &[[f64; 2]], angle_deg: f64) -> ExtShape {
    let (s, c) = angle_deg.to_radians().sin_cos();
    let [ox, oy] = vertices[0];
    let (mut lo, mut hi) = ([0.0_f64; 2], [0.0_f64; 2]);
    let mut scale = 1.0_f64;
    for &[x, y] in vertices {
        let (dx, dy) = (x - ox, y - oy);
        let q = [c * dx - s * dy, s * dx + c * dy];
        for axis in 0..2 {
            lo[axis] = lo[axis].min(q[axis]);
            hi[axis] = hi[axis].max(q[axis]);
        }
        scale = scale.max(x.abs()).max(y.abs());
    }
    // Give the pole search an interior at its first 10-level resolution and
    // cover rounding of the four corners when converting back to source-space f32.
    let diagonal = (hi[0] - lo[0]).hypot(hi[1] - lo[1]);
    let pad = (diagonal / 512.0).max(0.01).max(16.0 * f64::from(f32::EPSILON) * scale);
    let [x0, y0] = lo.map(|x| x - pad);
    let [x1, y1] = hi.map(|x| x + pad);
    let corners = [[x0, y0], [x1, y0], [x1, y1], [x0, y1]];
    ExtShape::SimplePolygon(ExtSPolygon(corners.into_iter().map(|[x, y]| {
        ((ox + c * x + s * y) as f32, (oy - s * x + c * y) as f32)
    }).collect()))
}

/// Allowed rotations of one piece type. Discrete modes keep only angles at which the piece fits the sheet; when a
/// mode leaves none (e.g. a long piece given diagonally), fall back to the minimum-rectangle angles, then to free rotation.
fn rotation_for(t: &crate::problem::PieceType, problem: &Problem, cfg: &EngineConfig) -> ExtRotation {
    let (l, w) = (problem.length, problem.width);
    let keep = |angles: Vec<f32>| -> Vec<f32> { angles.into_iter().filter(|&a| t.fits_at(a as f64, l, w)).collect() };
    let discrete: Option<Vec<f32>> = if cfg.rot_rect {
        Some(t.candidate_angles_deg())
    } else if cfg.rot_step > 0.0 {
        let k = (360.0 / cfg.rot_step).round().max(1.0) as usize;
        Some((0..k).map(|i| i as f32 * 360.0 / k as f32).collect())
    } else {
        None
    };
    let Some(angles) = discrete else { return ExtRotation::Continuous {} };
    let ok = keep(angles);
    if !ok.is_empty() {
        return ExtRotation::Discrete { angles: ok };
    }
    let ok = keep(t.candidate_angles_deg());
    if !ok.is_empty() {
        log::info!("[ENGINE] piece {}: no fitting angle in the chosen set, using its minimum-rectangle angles", t.id);
        return ExtRotation::Discrete { angles: ok };
    }
    log::info!("[ENGINE] piece {}: using free rotation", t.id);
    ExtRotation::Continuous {}
}

/// Converts an internal placement into (type index, rotation, translation) in sheet coordinates.
/// `shift` is `Engine::shift`: internal coordinates minus `shift` are sheet coordinates.
pub fn sheet_transform(shift: f64, item: &Item, dt: jagua_rs::geometry::DTransformation) -> (usize, f64, [f64; 2]) {
        let pre = item.shape_orig().pre_transform;
        let (tp, theta_p) = (pre.translation(), pre.rotation() as f64);
        let theta = dt.rotation() as f64;
        let t = dt.translation();
        let (s, c) = theta.sin_cos();
        let (tpx, tpy) = (tp.0 as f64, tp.1 as f64);
        // internal = R(theta) (R(theta_p) p + tp) + t
        let tx = c * tpx - s * tpy + t.0 as f64 - shift;
        let ty = s * tpx + c * tpy + t.1 as f64 - shift;
        (item.idx(), theta + theta_p, [tx, ty])
}

/// Disruption step of sparrow's exploration phase (Gardeyn 2025, Alg. 12; MIT licence, adapted):
/// swap two large items and carry along the small items that sat inside them.
fn disrupt_solution(sep: &mut Separator, large_item_percentile: f32) {
    if sep.prob.layout().placed_items().len() < 2 {
        return;
    }
    // placed items only (the instance holds spare demand for extra sets)
    let mut ch_areas: Vec<f32> = sep
        .prob
        .layout()
        .placed_items()
        .values()
        .map(|pi| pi.shape().surrogate().convex_hull_area)
        .collect();
    ch_areas.sort_by(|a, b| b.total_cmp(a));
    let total: f32 = ch_areas.iter().sum();
    let mut cum = 0.0;
    let mut cutoff = 0.0;
    for a in &ch_areas {
        cum += a;
        if cum > total * large_item_percentile {
            cutoff = *a;
            break;
        }
    }
    let large = sep
        .prob
        .layout()
        .placed_items()
        .iter()
        .filter(|(_, pi)| pi.shape().surrogate().convex_hull_area >= cutoff);
    let Some((pk1, pi1)) = large.clone().choose(&mut sep.rng) else { return };
    let second = large
        .clone()
        .filter(|(_, pi)| {
            !approx_eq!(f32, pi.shape().area(), pi1.shape().area(), epsilon = pi1.shape().area() * 0.01)
                && !approx_eq!(f32, pi.shape().diameter(), pi1.shape().diameter(), epsilon = pi1.shape().diameter() * 0.01)
        })
        .choose(&mut sep.rng)
        .or_else(|| sep.prob.layout().placed_items().iter().filter(|(pk, _)| *pk != pk1).choose(&mut sep.rng));
    let Some((pk2, pi2)) = second else { return };
    let (dt1_old, dt2_old) = (pi1.d_transf(), pi2.d_transf());
    let dt1_new = convert_sample_to_closest_feasible(dt2_old, pi1.item());
    let dt2_new = convert_sample_to_closest_feasible(dt1_old, pi2.item());
    let pk1 = sep.move_item(pk1, dt1_new);
    let pk2 = sep.move_item(pk2, dt2_new);
    // items now practically inside a swapped item are carried over to the space that item vacated
    for (pk, old, new, other) in [(pk1, dt1_old, dt1_new, pk2), (pk2, dt2_old, dt2_new, pk1)] {
        let conv = new.compose().inverse().transform(&old.compose());
        for ck in practically_contained_items(sep.prob.layout(), pk).into_iter().filter(|k| *k != other) {
            let Some(cpi) = sep.prob.layout().placed_items().get(ck) else { continue };
            let new_dt = cpi.d_transf().compose().transform(&conv).decompose();
            let new_dt = convert_sample_to_closest_feasible(new_dt, cpi.item());
            sep.move_item(ck, new_dt);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::compact::LpConfig;
    use crate::problem::PieceType;
    use std::time::Duration;

    #[test]
    fn whole_contour_area_guard_distinguishes_slivers_from_short_seams() {
        let needle = [[0., 0.], [2800., 0.], [1250., 0.0001]];
        let seam = [[0., 0.], [0.000001, 0.], [400., 0.], [400., 500.], [0., 500.]];
        assert!(unresolved_interior(&needle, crate::problem::polygon_area(&needle)));
        assert!(!unresolved_interior(&seam, crate::problem::polygon_area(&seam)));
    }

    #[test]
    fn collapsed_notch_retries_only_the_rejected_polygon() {
        let v = vec![[0., 0.], [800., 0.], [800., 700.], [510.000001, 700.],
                     [510.000001, 385.], [510., 385.], [510., 700.], [200., 750.], [0., 500.]];
        let area = crate::problem::polygon_area(&v);
        assert!(!unresolved_interior(&v, area));
        let sheet = Problem { length: 6000., width: 1500., types: vec![
            PieceType { id: "notch".into(), quantity: 1, area, shape: Shape::Polygon(v) },
            PieceType { id: "circle".into(), quantity: 1, area: std::f64::consts::PI * 400.0_f64.powi(2), shape: Shape::Circle(400.) },
        ] };
        let engine = Engine::new(&sheet, EngineConfig::default()).unwrap();
        assert_eq!(engine.instance.item(0).shape_orig().shape.n_vertices(), 4);
        assert_eq!(engine.instance.item(1).shape_orig().shape.n_vertices(), circumscribed_polygon(400.).len());
    }

    #[test]
    fn copies_of_a_rejected_sliver_keep_the_original_outline() {
        let triangle = vec![[0., 0.], [2800., 0.], [2800., 0.0001]];
        let sheet = Problem { length: 6000., width: 1500., types: vec![
            PieceType { id: "sliver".into(), quantity: 1, area: 0.14, shape: Shape::Polygon(triangle.clone()) },
            PieceType { id: "circle".into(), quantity: 1, area: std::f64::consts::PI * 400.0_f64.powi(2), shape: Shape::Circle(400.) },
        ] };
        let mut engine = Engine::new(&sheet, EngineConfig::default()).unwrap();
        let found = engine.greedy_fill(Instant::now() + Duration::from_secs(5)).unwrap();
        assert!(found.n > 0);
        let placed = crate::output::placed_from_solution(&sheet, engine.shift, &found.sol);
        assert_eq!(placed.len(), found.n * sheet.pieces_per_set());
        let exported = crate::output::export(&sheet, &placed, found.n, "{}");
        assert!(exported.n > 0);
        let json: serde_json::Value = serde_json::from_str(&exported.json).unwrap();
        let slivers: Vec<_> = json["placements"].as_array().unwrap().iter()
            .filter(|p| p["piece_id"] == "sliver").collect();
        assert_eq!(slivers.len(), exported.n);
        for p in slivers {
            assert_eq!(p["vertices"].as_array().unwrap().len(), triangle.len());
        }
    }

    #[test]
    fn rounded_enclosure_contains_an_oblique_offset_contour() {
        let v = [[50000., -24000.], [52240., -22320.], [52239.99994, -22319.99992]];
        let ExtShape::SimplePolygon(ExtSPolygon(corners)) = contour_enclosure(&v, -0.6_f64.atan2(0.8).to_degrees()) else { unreachable!() };
        for i in 0..4 {
            let (ax, ay) = corners[i];
            let (bx, by) = corners[(i + 1) % 4];
            for [x, y] in v {
                let cross = (f64::from(bx) - f64::from(ax)) * (y - f64::from(ay))
                    - (f64::from(by) - f64::from(ay)) * (x - f64::from(ax));
                assert!(cross > 0.0);
            }
        }
    }

    fn two_squares(cfg: EngineConfig) -> (Engine, Separator) {
        let square = PieceType {
            id: "square".into(), quantity: 1, area: 1600.0,
            shape: Shape::Polygon(vec![[0.0, 0.0], [40.0, 0.0], [40.0, 40.0], [0.0, 40.0]]),
        };
        let sheet = Problem { length: 120.0, width: 45.0, types: vec![square] };
        let engine = Engine::new(&sheet, cfg).unwrap();
        let mut prob = SPProblem::new(engine.instance.clone()).unwrap();
        prob.change_strip_width(engine.target_width).unwrap();
        let bb = prob.instance().item(0).shape_cd().bbox();
        for x in [3.0, 53.0] {
            prob.place_item(SPPlacement {
                item_idx: 0,
                d_transf: DTransformation::new(0.0, (x - bb.x_min, 3.0 - bb.y_min)),
            });
        }
        let sep = Separator::new(prob, Xoshiro256PlusPlus::seed_from_u64(1), engine.sep_config());
        assert_eq!(sep.ct.get_total_loss(), 0.0);
        (engine, sep)
    }

    #[test]
    fn append_perturbation_preserves_every_copy() {
        for seed in 1..32 {
            let order = [0, 0, 0, 1, 1, 2, 3, 3];
            let mut rng = Xoshiro256PlusPlus::seed_from_u64(seed);
            let mut varied = varied_append_order(&order, &mut rng);
            assert_ne!(varied, order);
            varied.sort();
            assert_eq!(varied, order);
            assert_eq!(varied_append_order(&[2, 2], &mut rng), [2, 2]);
            assert!(varied_append_order(&[], &mut rng).is_empty());
        }
    }

    #[test]
    fn single_append_preserves_primary_layout_and_random_stream() {
        let rectangle = |id: &str, width: f64| PieceType {
            id: id.to_owned(), quantity: 1, area: width * 40.0,
            shape: Shape::Polygon(vec![[0.0, 0.0], [width, 0.0], [width, 40.0], [0.0, 40.0]]),
        };
        let sheet = Problem { length: 88.0, width: 43.0, types: vec![rectangle("a", 40.0), rectangle("b", 58.0)] };
        let signature = |prob: &SPProblem| {
            prob.layout().placed_items().values().map(|p| {
                let t = p.d_transf();
                (p.item().idx(), t.rotation().to_bits(), t.translation().0.to_bits(), t.translation().1.to_bits())
            }).collect::<Vec<_>>()
        };
        for seed in [3, 7, 11] {
            let cfg = EngineConfig { seed, threads: 1, rot_step: 90.0, ..Default::default() };
            assert_eq!(cfg.append_choice, AppendChoice::Single);
            let mut engine = Engine::new(&sheet, cfg).unwrap();
            let mut empty = SPProblem::new(engine.instance.clone()).unwrap();
            empty.change_strip_width(engine.target_width).unwrap();
            let incumbent = empty.save();
            let initial_rng = engine.rng.clone();
            let deadline = Instant::now() + Duration::from_secs(5);
            let first = engine.append_one(&incumbent, &[0, 1], deadline).unwrap().unwrap();
            assert!(first.strip_width() > engine.target_width);
            let first_next_draw = engine.rng.random::<u64>();
            engine.rng = initial_rng.clone();
            let single = engine.choose_append(&incumbent, &[0, 1], deadline).unwrap().unwrap();
            assert_eq!(signature(&single), signature(&first));
            assert_eq!(engine.rng.random::<u64>(), first_next_draw);

            engine.rng = initial_rng;
            engine.cfg.append_choice = AppendChoice::Width;
            let best = engine.choose_append(&incumbent, &[0, 1], deadline).unwrap().unwrap();
            assert_eq!(best.layout().placed_items().len(), 2);
            assert!(best.strip_width() <= first.strip_width());
            if best.strip_width() == first.strip_width() {
                assert_eq!(signature(&best), signature(&first));
                assert_eq!(engine.rng.random::<u64>(), first_next_draw);
            }
        }
    }

    #[test]
    fn worker_count_and_concurrency_are_independent() {
        for (threads, workers, expected) in [(1, 0, 3), (2, 0, 4), (4, 0, 4), (8, 0, 8), (1, 7, 7), (4, 1, 1)] {
            let (_, sep) = two_squares(EngineConfig { threads, workers, ..Default::default() });
            assert_eq!(sep.workers.len(), expected);
            assert_eq!(sep.thread_pool.unwrap().current_num_threads(), threads.min(expected));
        }
    }

    #[test]
    fn compression_returns_feasible_target_at_expired_deadline() {
        let (mut engine, mut sep) = two_squares(EngineConfig { threads: 1, ..Default::default() });
        let accepted = engine.compress_to_target(&mut sep, Instant::now()).unwrap();
        assert_eq!(accepted.strip_width(), engine.target_width);
    }

    #[test]
    fn pool_restart_after_filtered_stuck_lp_restores_worker_widths() {
        let cfg = EngineConfig {
            threads: 2, step_init: 0.5, step_min: 0.5,
            // The small strip cannot hold both squares. Return each failed separation immediately.
            sep_iters: Some([0, 0]),
            lp: Some(LpConfig { after_feasible: false, when_stuck: true, near: 0.0, ..Default::default() }),
            ..Default::default()
        };
        let (mut engine, mut sep) = two_squares(cfg);
        engine.target_width = 64.0;
        let deadline = Instant::now() + Duration::from_millis(100);
        assert!(engine.compress_to_target(&mut sep, deadline).is_none());
        assert_eq!(sep.prob.strip_width(), engine.target_width);
        for worker in &sep.workers {
            assert_eq!(worker.prob.strip_width(), engine.target_width);
        }
    }
}
