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

mod anytime;
mod approach;
pub(crate) use approach::Approach;
pub(crate) use anytime::continue_search;
mod seam;
mod fixed;
mod slices;
mod soft;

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

/// A complete reconstruction may finish through the original-outline writer.
#[derive(Clone, Copy, PartialEq, Eq)]
enum Cut {
    Strip,
    Row,
    Complete(usize),
}

#[derive(Debug, Clone, Copy)]
pub struct EngineConfig {
    /// internal separation between inflated shapes (mm); slightly above the compiled gap to absorb f32 error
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
    pub rotation: crate::Rotation,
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
            sep: crate::problem::GAP as f32 + 0.03,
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
            rotation: crate::Rotation::Free,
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

pub struct Engine<'out> {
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
    // Closest feasible oversized strip for an independent final repair.
    blocked: Option<SPSolution>,
    pub(crate) close: Option<Approach>,
    pub(crate) fine: crate::contact::Outline<'out>,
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

impl Engine<'_> {
    pub fn new(problem: &Problem, cfg: EngineConfig) -> Result<Self> {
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
            blocked: None,
            close: None,
            fine: crate::contact::Outline::new(problem, (sep - cfg.margin) as f64, cfg.threads),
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
            let result = if self.cfg.rotation == crate::Rotation::BySet {
                // Alternate whole sets even when the fill orders pieces by size.
                let used = prob.instance().item_qty(item_idx) - prob.item_demand_qtys()[item_idx];
                let quantity = self.set_items.iter().filter(|&&i| i == item_idx).count();
                let angle = if used / quantity % 2 == 0 { 0.0 } else { std::f32::consts::PI };
                let shape = item.shape_cd().transform_clone(&DTransformation::new(angle, (0., 0.)).compose());
                let evaluator = fixed::Translation::new(layout, &shape, angle);
                let cfg = SampleConfig { n_container_samples: 2 * cfg.n_container_samples, ..cfg };
                search_placement(layout, &item, None, evaluator, cfg, &mut self.rng)
            } else {
                let evaluator = LBFEvaluator::new(layout, &item);
                search_placement(layout, &item, None, evaluator, cfg, &mut self.rng)
            };
            match result.0 {
                Some((dt, SampleEval::Clear { .. })) => dt,
                _ => return None,
            }
        };
        Some(prob.place_item(SPPlacement { item_idx, d_transf: dt }))
    }

    /// Seek a single multi-set checkpoint before constructing lower counts one at a time.
    /// The standard row catalog does not advance the main placement stream.
    pub fn first_rows(&self, deadline: Instant) -> Result<Option<Found>> {
        let n = self.n_cap * 3 / 4;
        let now = Instant::now();
        if !self.cfg.rot_rect || n < 2 || now >= deadline { return Ok(None); }
        let until = now + deadline.saturating_duration_since(now).mul_f64(0.05)
            .min(std::time::Duration::from_secs_f64(self.cfg.fast_secs));
        let Some(mut prob) = self.row_candidate(n, 0, crate::rows::Sampling::Standard,
            0.06, &OnceLock::new(), until, self.target_width)?
        else { return Ok(None); };
        if prob.strip_width() > self.target_width { return Ok(None); }
        prob.change_strip_width(self.target_width)?;
        info!("[FIRST] initial layout with {n} sets");
        Ok(Some(Found { n, sol: prob.save() }))
    }

    /// Stage 1: add complete sets greedily at the sheet length until one does not fit.
    pub fn greedy_fill(&mut self, deadline: Instant, mut report: impl FnMut(&Found)) -> Result<Found> {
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
            report(&Found { n, sol: prob.save() });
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
        self.row_variant(n, (rank, mode), weight, cache, deadline, bound, None, None, 0.)
    }

    fn row_variant(
        &self, n: usize, plan: (usize, crate::rows::Sampling), weight: f64,
        cache: &OnceLock<Option<crate::rows::Catalog>>, deadline: Instant, bound: f32,
        priorities: Option<&[f32]>, band: Option<usize>, contour: f64,
    ) -> Result<Option<SPProblem>> {
        self.oriented_stack(n, plan, weight, cache, deadline, bound, priorities, band, contour, false)
    }

    fn oriented_stack(
        &self, n: usize, plan: (usize, crate::rows::Sampling), weight: f64,
        cache: &OnceLock<Option<crate::rows::Catalog>>, deadline: Instant, bound: f32,
        priorities: Option<&[f32]>, band: Option<usize>, contour: f64, turn: bool,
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
        if turn && crate::rows::turn_stack(&mut prob).is_none() { return Ok(None); }
        if let Some(which) = band
            && crate::rows::band(&mut prob, &mut counts, bound, which, deadline).is_none()
        {
            return Ok(None);
        }
        let mut remaining = Vec::new();
        for &i in &self.set_items {
            remaining.extend(std::iter::repeat_n(i, std::mem::take(&mut counts[i])));
        }
        if let Some(priority) = priorities {
            remaining.sort_by(|&a,&b| priority[b].total_cmp(&priority[a]));
        }
        if self.raster_fill(&mut prob, &remaining, deadline, weight, bound, contour).is_none() {
            return Ok(None);
        }
        prob.fit_strip()?;
        info!("[ROW] {n} sets at {:.1}, rank {rank}", prob.strip_width());
        Ok(Some(prob))
    }

    /// Refill uses the priority values only as a stable sort key, so
    /// two permutations of the remaining kinds with identical pressure
    /// generate the same raster search from the same initial RNG state.
    fn fill_key(kinds: &[usize], priority: &[f32], weight: f64) -> (u64, Vec<usize>) {
        let mut order = kinds.to_vec();
        order.sort_by(|&a, &b| priority[b].total_cmp(&priority[a]));
        (weight.to_bits(), order)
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
        let mut seen = std::collections::BTreeSet::new();
        if Instant::now() >= until || before <= self.target_width * 1.012 {
            return Ok(None);
        }
        // Every permutation starts at the same fixed rows. Paint those
        // rows once, then give each worker an independent board, layout,
        // mask cursor and RNG state.
        let mut fixed = SPProblem::new(self.instance.clone())?;
        fixed.change_strip_width(1.22 * self.target_width)?;
        let mut left = self.row_counts(n);
        let Some(cat) = cache.get_or_init(|| crate::rows::catalog(
            &fixed, &left, self.target_width, plan.1, until, false,
        )) else { return Ok(None); };
        if crate::rows::build(&mut fixed, &mut left, cat, plan.0.saturating_sub(1)).is_none() {
            return Ok(None);
        }
        let Some(occupancy) = crate::raster::Grid::new(&fixed) else { return Ok(None); };
        let mut kinds = Vec::new();
        let mut order = Vec::new();
        for &id in &self.set_items {
            if left[id] > 0 {
                kinds.push(id);
                order.extend(std::iter::repeat_n(id, std::mem::take(&mut left[id])));
            }
        }
        let mut repeated = 0;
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
            // Bound only decreases in this loop. An earlier pruned fill
            // cannot start winning against a shorter incumbent. Still
            // draw both perturbations to preserve later trials.
            let fresh = [&a,&b].map(|v| seen.insert(Self::fill_key(&kinds, &v.0, v.1)));
            repeated += usize::from(!fresh[0]) + usize::from(!fresh[1]);
            let build = |v: &(Vec<f32>, f64)| -> Result<Option<SPProblem>> {
                if Instant::now() >= until { return Ok(None); }
                let mut q = fixed.clone();
                let mut items = order.clone();
                items.sort_by(|&a,&b| v.0[b].total_cmp(&v.0[a]));
                if self.fill_prepared(&mut q, &items, until, v.1, bound, 0., occupancy.clone()).is_none() {
                    return Ok(None);
                }
                q.fit_strip()?;
                info!("[ROW] {n} sets at {:.1}, rank {}", q.strip_width(), plan.0);
                Ok(Some(q))
            };
            let (first, second) = if self.cfg.threads >= 2 && fresh == [true,true] {
                std::thread::scope(|scope| {
                    let worker = std::thread::Builder::new().spawn_scoped(scope, || build(&b));
                    let first = build(&a);
                    let second = match worker {
                        Ok(w) => w.join().expect("gap search failed"),
                        Err(_) => build(&b),
                    };
                    (first, Some(second))
                })
            } else {
                let first = if fresh[0] { build(&a) } else { Ok(None) };
                (first, fresh[1].then(|| build(&b)))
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
        if repeated > 0 { info!("[ROW] skipped {repeated} equivalent permutations"); }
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
        let pool = cache.get().and_then(Option::as_ref)
            .filter(|p| p.len() > 1).map(|p| p.shortlist(36));
        let mut tried = crate::rows::Tried::default();
        let mut mixed = 0;
        for iteration in 0..112 {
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
                let candidate = if iteration < 96 {
                    basis.reshape(plan.0, &mut rng)
                } else {
                    let alt = pool.as_ref().and_then(|other|
                        basis.crossover(plan.0, other, &mut rng, &mut tried)
                    );
                    mixed += usize::from(alt.is_some());
                    alt
                };
                (OnceLock::from(candidate), settings)
            };
            let a = sample();
            let b = sample();
            let mode = plan.1;
            let bound = prob.strip_width();
            let build = |v: &(OnceLock<Option<crate::rows::Catalog>>, (bool, f64))| {
                let (reuse, weight) = v.1;
                let order = priorities.as_ref().filter(|_| reuse).map(|x| x.0.as_slice());
                self.row_variant(n, (1, mode), weight, &v.0, until, bound, order, None, 0.)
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
        if mixed > 0 { info!("[ROW] crossovers {mixed}"); }
        info!("[ROW] adjusted {accepted}/{attempts} stacks {before:.1} -> {:.1}", prob.strip_width());
        Ok(())
    }

    /// Evaluate two adjacent ranks within the existing thread budget.
    /// Use rank order for selection even when the second fill finishes first.
    fn pair_fills<T: Send>(
        &self, rank: usize, build: impl Fn(usize) -> Result<Option<T>> + Sync,
    ) -> Result<[Option<T>; 2]> {
        if self.cfg.threads < 2 { return Ok([build(rank)?, build(rank + 1)?]); }
        std::thread::scope(|scope| {
            let worker = std::thread::Builder::new().spawn_scoped(scope, || build(rank + 1));
            let first = build(rank)?;
            let second = match worker {
                Ok(handle) => handle.join().expect("band fill failed")?,
                Err(_) => build(rank + 1)?,
            };
            Ok([first, second])
        })
    }

    /// Make a type that sticks out at the end compete earlier for free
    /// pockets. A companion fill moves a different exposed type, so one
    /// bulky tail cannot monopolize every attempt.
    fn promote_tail(
        &self, n: usize, plan: (usize, crate::rows::Sampling),
        catalog: &OnceLock<Option<crate::rows::Catalog>>, prob: &mut SPProblem, until: Instant,
    ) -> Result<()> {
        let start = prob.strip_width();
        let mut priority: Vec<_> = self.instance.items.iter()
            .map(|(item,_)| item.shape_cd().area()).collect();
        let mut best = priority.clone();
        let mut weight = 0.06;
        let mut attempts = 0;
        let mut retire = 8;
        for step in 0..48 {
            if step >= retire { break; }
            if Instant::now() >= until || prob.strip_width() < self.target_width * 1.011 { break; }
            let mut pressure: Vec<f32> = vec![0.;priority.len()];
            let mut front: Vec<f32> = vec![0.;priority.len()];
            for (_,pi) in prob.layout().placed_items().iter() {
                let k = pi.item().idx();
                let bb = pi.shape().bbox();
                front[k] = front[k].max(bb.x_max);
                pressure[k] += (bb.x_max-self.target_width).max(0.) / bb.width().max(1.);
            }
            let mut order: Vec<_> = (0..priority.len()).filter(|&i| front[i] > self.target_width).collect();
            order.sort_by(|&i,&j| pressure[j].total_cmp(&pressure[i]));
            if order.is_empty() { break; }
            if step%5 == 0 { priority.clone_from(&best); }
            let k = order[(step/2)%order.len()];
            let mut raised = priority.clone();
            raised[k] = raised[k].max(1.) * (1.7+pressure[k].min(2.0));
            let mut other = best.clone();
            let j = order[(step/2+1)%order.len()];
            other[j] *= if k==j { 0.4 } else { 2.5 };
            let w1 = if step%3==1 { weight } else { (step as f64 * 0.618034).fract()*0.14 };
            let w2 = (step as f64 * 0.414214 + 0.37).fract()*0.20;
            let bound = prob.strip_width();
            let mut divided = false;
            let build = |r: usize| {
                let (pri,w) = if r==0 { (&raised,w1) } else { (&other,w2) };
                self.row_variant(n,plan,w,catalog,until,bound,Some(pri),None,0.)
            };
            let choices = self.pair_fills(0, build)?;
            for (idx,candidate) in choices.into_iter().enumerate() {
                attempts += 1;
                if let Some(alt) = candidate && alt.strip_width() < prob.strip_width() {
                    *prob = alt;
                    best.clone_from(if idx==0 { &raised } else { &other });
                    weight = if idx==0 { w1 } else { w2 };
                    divided = true;
                    // Only extend the search on evidence that changing
                    // which pieces get first pick can move the wall.
                    retire = step + 17;
                }
            }
            priority = if divided { best.clone() } else { raised };
        }
        info!("[ROW] tail priority {attempts} attempts {start:.1} -> {:.1}",prob.strip_width());
        Ok(())
    }

    /// The ordinary preview may leave a dense set untried. Where a
    /// large fraction consists of compact panels, inspect diagonal
    /// contacts before concluding that the remaining area is unusable.
    fn diagonal_jump(&mut self, n: usize, end: Instant) -> Result<Option<Found>> {
        use crate::rows::Sampling;
        let now=Instant::now();
        let left=end.saturating_duration_since(now).as_secs_f64();
        if n > self.n_cap || left < 2.0*self.cfg.sep_cap_min+self.cfg.fast_secs {
            return Ok(None);
        }
        let counts=self.row_counts(n);
        let compact: f32 = counts.iter().enumerate().map(|(i,&copies)| {
            let p=self.instance.item(i).shape_cd();
            let (x,y)=(p.bbox().width(),p.bbox().height());
            if x.min(y) >= 0.47*x.max(y) && p.area() < 0.92*x*y {
                copies as f32*p.area()
            } else {0.}
        }).sum();
        if compact < 0.14*self.height*self.target_width { return Ok(None); }
        let until=now+std::time::Duration::from_secs_f64((left*0.4).min(8.0));
        let empty=SPProblem::new(self.instance.clone())?;
        let mode=Sampling::Diagonal;
        let Some(batch)=crate::rows::catalog(&empty,&counts,self.target_width,mode,until,self.cfg.threads>=2)
            else {return Ok(None)};
        let size=batch.len().min(32);
        let mut cache=OnceLock::from(Some(batch));
        let mut bound=self.target_width*1.06;
        let mut top=None;
        for rank in (1..=size).step_by(2) {
            if Instant::now()>=until || bound<=self.target_width*1.012 {break;}
            let build=|r| self.row_candidate(n,r,mode,0.06,&cache,until,bound);
            for (i,alt) in self.pair_fills(rank,build)?.into_iter().enumerate() {
                if let Some(p)=alt && p.strip_width() < bound {
                    bound=p.strip_width();
                    top=Some((rank+i,p));
                }
            }
        }
        let Some((rank,mut layout))=top else {
            info!("[ROW] diagonal preview exhausted {size} ranks above {bound:.1}");
            return Ok(None)
        };
        if bound>self.target_width*1.013 && Instant::now()<until {
            let mut plan = (rank,mode);
            let settings = self.refill_rows(n,&mut layout,plan,&cache,until)?;
            self.tune_rows(n,&mut layout,&mut plan,&mut cache,until,settings)?;
        }
        let width=layout.strip_width();
        info!("[ROW] diagonal jump {n} sets {bound:.1} -> {width:.1}");
        if width<=self.target_width {
            layout.change_strip_width(self.target_width)?;
            return Ok(Some(Found {n,sol:layout.save()}));
        }
        if width>self.target_width*1.045 {return Ok(None)}
        let mut sep=Separator::new(layout,self.rng.clone(),self.sep_config());
        if width>self.target_width*1.018 {
            let half=(width+self.target_width)*0.5;
            let now=Instant::now();
            let start=now+end.saturating_duration_since(now).mul_f64(0.23);
            if crate::contact::squeeze(&mut sep,half,start) {
                info!("[ROW] settled diagonal at {half:.1}");
            } else if width>self.target_width*1.035 { return Ok(None); }
        }
        // The nominal seam budget can stop early when a finer cut
        // looks too costly. Try redistributing the contact chain in
        // the shortest verified strip with the remaining time.
        self.blocked=None;
        let initial = sep.prob.save();
        if let Some(sol) = self.compress_with_rebuild(&mut sep, end, None, Cut::Complete(n), false) {
            return Ok(Some(Found{n,sol}));
        }
        if Instant::now() >= end || self.fine.saved(n) {return Ok(None)}
        let saved=self.blocked.take().unwrap_or(initial);
        if saved.strip_width()>self.target_width*1.016 {return Ok(None)}
        info!("[ROW] collective diagonal repair at {:.1}",saved.strip_width());
        sep.prob.restore(&saved);
        Ok(crate::contact::unlock(&sep,self.target_width,end, &mut self.fine).map(|sol|Found{n,sol}))
    }

    fn rows_fill(&mut self, mut n: usize, deadline: Instant, diversify: bool, incumbent: usize) -> Result<Option<Found>> {
        let now = Instant::now();
        let sample_until = now + deadline.saturating_duration_since(now).mul_f64(0.52);
        use crate::rows::Sampling;
        let mut chosen = OnceLock::new();
        let mut alternate: Option<SPSolution> = None;
        // An incomplete first fill can exceed the trial strip.
        // Try another skeleton before abandoning a full rebuild.
        let mut initial = (0, Sampling::Standard);
        let mut prob = if let Some(first) = self.row_candidate(
            n, 0, Sampling::Standard, 0.06, &chosen, deadline, f32::INFINITY,
        )? {
            first
        } else {
            if !diversify || Instant::now() >= sample_until { return Ok(None); }
            let mut recovered = None;
            for mode in [Sampling::Tight, Sampling::Fine, Sampling::Finite] {
                if Instant::now() >= sample_until { break; }
                let cache = OnceLock::new();
                for rank in 1..=5 {
                    if Instant::now() >= sample_until { break; }
                    if let Some(next) = self.row_candidate(n, rank, mode, 0.06, &cache,
                        sample_until, f32::INFINITY)?
                    {
                        initial = (rank, mode);
                        recovered = Some(next);
                        break;
                    }
                }
                if recovered.is_some() { chosen = cache; break; }
            }
            let Some(next) = recovered else { return Ok(None) };
            info!("[ROW] recovered first strip at {:.1}", next.strip_width());
            next
        };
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
            let mut preferred = initial;
            let mut tried = crate::rows::Tried::default();
            let mut finite: Option<crate::rows::Catalog> = None;
            for mode in [Sampling::Tight, Sampling::Fine, Sampling::Finite, Sampling::Aligned, Sampling::Sequence, Sampling::Balanced, Sampling::Linked, Sampling::Coupled, Sampling::Layers] {
                // Linking reuses the finite catalog. The paired search
                // still requires its own angular sweep.
                if mode == Sampling::Linked
                    && (prob.strip_width() < self.target_width * 1.024
                        || sample_until.saturating_duration_since(Instant::now()).as_secs_f64()
                            < self.cfg.fast_secs) { continue; }
                if mode == Sampling::Coupled
                    && (prob.strip_width() < self.target_width * 1.024
                        || sample_until.saturating_duration_since(Instant::now()).as_secs_f64()
                            < 3.0 * self.cfg.sep_cap_min)
                {
                    continue;
                }
                // When the strip is still long, compare discrete layer
                // counts before committing to another large contraction.
                if mode == Sampling::Layers && prob.strip_width() < self.target_width * 1.04 {
                    break;
                }
                // A two-piece period makes the free pockets less
                // flexible. Require one fine cut of savings before
                // displacing a strip already built from individual rows.
                let entry = prob.strip_width();
                let pair_bound = if matches!(mode, Sampling::Coupled | Sampling::Linked) {
                    entry * (1.0 - self.cfg.step_min)
                } else { entry };
                let refine = mode != Sampling::Tight;
                // A marginal reduction in length can destroy the slack
                // needed to slide a finite stack. Try compressing it first.
                // A fine pitch already within two nominal cuts gives
                // a strong short-budget candidate. Keep time for
                // contact-aware gap filling and compression.
                let short = sample_until.saturating_duration_since(now).as_secs_f64()
                    < 3.5 * self.cfg.sep_cap_min;
                let threshold = if preferred.1 == Sampling::Finite { 1.022 }
                    else if short && preferred.1 == Sampling::Fine { 1.02 }
                    else { 1.016 };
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
                    Sampling::Balanced if short => 16,
                    Sampling::Linked if short => 8,
                    Sampling::Layers if short => 12,
                    Sampling::Aligned => 16,
                    Sampling::Sequence => 24,
                    Sampling::Balanced => 34,
                    Sampling::Layers | Sampling::Coupled | Sampling::Linked => 24,
                    _ => 11,
                };
                if mode == Sampling::Linked {
                    let Some(batch) = finite.as_ref().and_then(|m| m.linked(until))
                        else { continue; };
                    let _ = cache.set(Some(batch));
                } else if !matches!(mode, Sampling::Layers | Sampling::Coupled) && let Some(basis) = &finite {
                    let _ = cache.set(basis.reorder(mode, until, &tried, candidates));
                }
                // No separator is running here. Use at most one extra CPU
                // from this engine's allocation to fill a second layout.
                // Read the pair in rank order, independent of finish order.
                let mut pending = None;
                for rank in 1..=candidates {
                    let bound = prob.strip_width().min(pair_bound);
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
                    if candidate.strip_width() < prob.strip_width().min(pair_bound) {
                        // A slightly longer plan can have a different
                        // contact network. Keep one complete runner-up.
                        if prob.strip_width() <= self.target_width * 1.04
                            && prob.strip_width() > candidate.strip_width() + 0.5
                        {
                            alternate = Some(prob.save());
                        }
                        if mode == Sampling::Linked {
                            info!("[ROW] linked strip {:.1} -> {:.1}", prob.strip_width(),candidate.strip_width());
                        }
                        preferred = (rank, mode);
                        prob = candidate;
                    }
                }
                if mode == Sampling::Finite {
                    finite = cache.into_inner().flatten();
                } else if mode == preferred.1 && cache.get().is_some_and(Option::is_some) {
                    chosen = cache;
                }
            }
            if preferred.1 == Sampling::Finite && finite.is_some() {
                chosen = OnceLock::from(finite);
            }
            // Keep the best panel order. Refill its pockets with continuous
            // x coordinates at two different vertical discretizations.
            let now = Instant::now();
            let room = sample_until.saturating_duration_since(now);
            if prob.strip_width() > self.target_width
                && room.as_secs_f64() > 0.45 * self.cfg.fast_secs
                && let Some(Some(catalog)) = chosen.get()
            {
                let end = now + room.mul_f64(0.36).min(std::time::Duration::from_secs(2));
                let old = prob.strip_width();
                let fill = |i: usize| self.sliced_fill(n, catalog, preferred.0, [2., 1.][i], old, end);
                let results = self.pair_fills(0, fill)?;
                if let Some(next) = results.into_iter().flatten()
                    .min_by(|a,b| a.strip_width().total_cmp(&b.strip_width()))
                    && (next.strip_width() <= self.target_width
                        || next.strip_width() + self.target_width * 0.5 * self.cfg.step_min < old)
                {
                    info!("[SLICE] {n} sets at {old:.2} -> {:.2}", next.strip_width());
                    if old <= self.target_width * 1.04 { alternate = Some(prob.save()); }
                    prob = next;
                    if prob.strip_width() <= self.target_width {
                        prob.change_strip_width(self.target_width)?;
                        return Ok(Some(Found { n, sol: prob.save() }));
                    }
                }
            }
            // A good preliminary fill can hide an entire family of
            // different stacks. Keep the batch result while refining
            // the shape changes justified by the first layout.
            let mut pending_fill = None;
            // The batch proposal competes against the ordinary fill.
            // Give back the lease before the two separator workers resume.
            if crate::contact::BATCH_PROPOSALS {
                let now = Instant::now();
                let room = sample_until.saturating_duration_since(now);
                // On long contractions the number of nominal wall
                // moves can cost the whole window. Protect one CPU
                // separation attempt per move before a batch search.
                // This can only change which construction we compress.
                let strides = (prob.strip_width() / self.target_width - 1.) / self.cfg.step_init;
                let reserve = f64::from(strides.ceil()) * self.cfg.sep_cap_min;
                if prob.strip_width() > self.target_width && room.as_secs_f64() >= 3.0
                    && deadline.saturating_duration_since(now).as_secs_f64() >= reserve + 3.
                    && let Some(Some(cat)) = chosen.get()
                {
                    let end = now + room.mul_f64(0.48).min(std::time::Duration::from_secs(3));
                    let before = prob.strip_width();
                    if let Some(candidate) = self.batch_fill(n, cat, preferred.0, before, end)?
                        && (candidate.strip_width() <= self.target_width
                            || candidate.strip_width() + 0.5 * self.cfg.step_min * self.target_width < before)
                    {
                        let mut candidate = candidate;
                        if candidate.strip_width() <= self.target_width {
                            candidate.change_strip_width(self.target_width)?;
                            return Ok(Some(Found { n, sol: candidate.save() }));
                        }
                        // With a long contraction ahead, compare the
                        // ordinary and batch fills. A marginally
                        // shorter fill can be more rigid than the other.
                        if before > self.target_width * (1. + 2. * self.cfg.step_init)
                            && candidate.strip_width() > self.target_width * (1. + self.cfg.step_init)
                        {
                            pending_fill = Some(candidate);
                        } else {
                            if before <= self.target_width * 1.04 { alternate = Some(prob.save()); }
                            prob = candidate;
                        }
                    }
                }
            }
            // When an angular sweep already found a close skeleton,
            // try to settle a provisional fill before reordering the gaps.
            let now=Instant::now();
            let room=sample_until.saturating_duration_since(now);
            let width=prob.strip_width();
            if width>self.target_width*(1.+1.4*self.cfg.step_init)
                && width<self.target_width*(1.+3.5*self.cfg.step_init)
                && room.as_secs_f64()>self.cfg.fast_secs
            {
                let budget=room.mul_f64(0.48).min(std::time::Duration::from_secs_f64(self.cfg.fast_secs*1.6));
                let candidate=self.soft_close(&prob,n,now+budget)?;
                if candidate.is_some() || self.shared_n()>=n {return Ok(candidate);}
            }
            // Long contractions are sensitive to the shape of the gaps
            // between rows. Keep the best skeleton and change the order
            // in which remaining kinds compete for its free pockets.
            let left = sample_until.saturating_duration_since(Instant::now());
            let siblings = chosen.get().and_then(Option::as_ref)
                .filter(|c| c.len() > 1 && left.as_secs_f64() > 3.0 * self.cfg.sep_cap_min)
                .map(|c| (preferred, OnceLock::from(Some(c.shortlist(12)))));
            let mut fill_settings = None;
            // Also try changing the fill order on medium strips when
            // we can afford to compress a second arrangement. Start
            // from the same catalog and keep the old layout on ties.
            // If the medium fill saves too little length, a full
            // contraction will still take several fine separator windows.
            // Account for that cost before displacing the primary layout.
            let strides = (prob.strip_width() / self.target_width - 1.0) / self.cfg.step_init;
            // Both refill workers share the same row geometry.
            // Four separator windows per nominal shift leave room
            // for a second fill order and still cover the contraction.
            let allowance = (4.0 * self.cfg.sep_cap_min * f64::from(strides)).max(5.0 * self.cfg.sep_cap_min);
            // When the stack does most of the work, spending a short
            // interval to spread the small pieces can avoid a stiff
            // column that blocks subsequent pressure transfer.
            let spread = strides > 2. && left.as_secs_f64() > self.cfg.sep_cap_min
                && chosen.get().and_then(Option::as_ref).is_some_and(|cat| {
                    let area = self.set_items.iter().map(|&id|
                        self.instance.items[id].0.shape_cd().area()).sum::<f32>() * n as f32;
                    cat.concentrated(preferred.0, self.set_items.len() * n, area)
                });
            let medium = prob.strip_width() > self.target_width * 1.021
                && (left.as_secs_f64() > allowance || spread);
            if spread { info!("[ROW] spreading fillers on a concentrated stack"); }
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
            // Compare both ends of an aligned lane on the same main
            // skeleton. The previous full placement remains available.
            if prob.strip_width() > self.target_width * 1.016
                && sample_until.saturating_duration_since(Instant::now()).as_secs_f64()
                    > self.cfg.fast_secs
            {
                let entry = prob.strip_width();
                let limit = entry * (1.0 - self.cfg.step_min);
                let build = |r| self.row_variant(n,preferred,0.06,&chosen,sample_until,
                    limit,None,Some(r),0.);
                let choices = self.pair_fills(9,build)?;
                if let Some(other) = choices.into_iter().flatten()
                    .min_by(|a,b| a.strip_width().total_cmp(&b.strip_width()))
                    && other.strip_width() < limit
                {
                    info!("[ROW] curved lane {entry:.1} -> {:.1}",other.strip_width());
                    // The lane is absent from the ordinary gap orders.
                    // Settle a short translated run before spending an
                    // entire contact pass on a different, longer skeleton.
                    if other.strip_width() > self.target_width
                        && other.strip_width() < self.target_width*(1.+self.cfg.step_init)
                    {
                        let mut test = Separator::new(other.clone(),self.rng.clone(),self.sep_config());
                        if crate::contact::probe(&mut test,self.target_width,sample_until) {
                            info!("[ROW] translated lane reached {n}");
                            return Ok(Some(Found {n,sol:test.prob.save()}));
                        }
                    }
                    if entry < self.target_width*1.04 { alternate=Some(prob.save()); }
                    prob=other;
                }
            }
            let mut helped_band = false;
            // Fill a vertical band first when medium-sized panels
            // remain after the primary rows. Recheck all residual
            // placements, preserving the previous layout for backup.
            if prob.strip_width() > self.target_width * 1.026
                && sample_until.saturating_duration_since(Instant::now()).as_secs_f64()
                    > self.cfg.sep_cap_min
            {
                let before = prob.strip_width();
                // Two identical budgets per pair. Both fills read the
                // same row skeleton. Compare in rank order.
                for rank in (0..12).step_by(2) {
                    // Change the gap weights only on long contractions
                    // where the first gap fill gave little relief.
                    if rank == 6 && (prob.strip_width() < self.target_width * 1.026
                        || before - prob.strip_width() >= 2.0 * self.cfg.step_min * before
                        || sample_until.saturating_duration_since(Instant::now()).as_secs_f64()
                            < 3.0 * self.cfg.sep_cap_min)
                    {
                        break;
                    }
                    if Instant::now() >= sample_until { break; }
                    let bound = prob.strip_width();
                    let build = |r: usize| {
                        let weight = [0.06, 0.02, 0.0, 0.11][r / 3];
                        self.row_variant(n, preferred, weight, &chosen, sample_until,
                            bound, None, Some(r % 6), 0.)
                    };
                    for alt in self.pair_fills(rank, build)?.into_iter().flatten() {
                        if alt.strip_width() + 0.5 < prob.strip_width() {
                            if before == prob.strip_width() && before < self.target_width * 1.04 {
                                alternate = Some(prob.save());
                            }
                            prob = alt;
                        }
                    }
                }
                helped_band = prob.strip_width() < before - 0.5;
                info!("[ROW] band trial {before:.1} -> {:.1}", prob.strip_width());
            }
            // On persistent long strips, compare contact-rich placements
            // of the remaining pieces. The same primary rows are reused.
            if prob.strip_width() > self.target_width * 1.026
                && sample_until.saturating_duration_since(Instant::now()).as_secs_f64()
                    > 3.0 * self.cfg.sep_cap_min
            {
                let before = prob.strip_width();
                for (weight, contour) in [(0.06, 0.45), (0.02, 0.95), (0.0, 0.55), (0.09, 1.4)] {
                    if Instant::now() >= sample_until { break; }
                    let Some(candidate) = self.row_variant(n, preferred, weight, &chosen,
                        sample_until, prob.strip_width(), None, None, contour)? else { continue };
                    if candidate.strip_width() + 0.5 < prob.strip_width() {
                        if before == prob.strip_width() && before <= self.target_width * 1.04 {
                            alternate = Some(prob.save());
                        }
                        prob = candidate;
                    }
                }
                info!("[ROW] contact fill {before:.1} -> {:.1}", prob.strip_width());
            }
            // A plan rejected by a plain gap fill may allow
            // a better vertical band. Revisit the other leading
            // group orders when the remaining gap is still large.
            let room = sample_until.saturating_duration_since(Instant::now());
            if let Some(((original, mode), family)) = siblings
                && prob.strip_width() > self.target_width * 1.026
                && prob.strip_width() < self.target_width * 1.055
                && room.as_secs_f64() > 3.0 * self.cfg.sep_cap_min
            {
                let before = prob.strip_width();
                let until = Instant::now() + room.mul_f64(0.45);
                let count = family.get().and_then(Option::as_ref).map_or(0, |c| c.len());
                'plans: for rank in 1..=count {
                    if rank == original { continue; }
                    for which in (0..6).step_by(2) {
                        if Instant::now() >= until
                            || prob.strip_width() <= self.target_width * 1.02 { break 'plans; }
                        let bound = prob.strip_width();
                        let build = |v: usize| {
                            let weight = if v < 3 { 0.06 } else { 0.02 };
                            self.row_variant(n, (rank, mode), weight, &family, until,
                                bound, None, Some(v), 0.)
                        };
                        for candidate in self.pair_fills(which, build)?.into_iter().flatten() {
                            if candidate.strip_width() + 0.5 < prob.strip_width() {
                                if before == prob.strip_width() && before <= self.target_width * 1.04 {
                                    alternate = Some(prob.save());
                                }
                                info!("[ROW] sibling band rank {rank} length {:.1}", candidate.strip_width());
                                prob = candidate;
                            }
                        }
                    }
                }
                info!("[ROW] sibling fill {before:.1} -> {:.1}", prob.strip_width());
            }
            // Compare columns made of opposing pairs on the free edge
            // once the main stack and individual bands have been ranked.
            let room = sample_until.saturating_duration_since(Instant::now());
            if prob.strip_width() > self.target_width * 1.023
                && prob.strip_width() < self.target_width * 1.07
                && room.as_secs_f64() > 2.0 * self.cfg.sep_cap_min
            {
                let before = prob.strip_width();
                let until = Instant::now() + room.mul_f64(0.28);
                for k in (0..6).step_by(2) {
                    if Instant::now() >= until { break; }
                    let bound = prob.strip_width().min(before * (1.0 - self.cfg.step_min));
                    let build = |r: usize| {
                        let weight = if r < 3 { 0.06 } else { 0.02 };
                        self.row_variant(n, preferred, weight, &chosen, until,
                            bound, None, Some(6 + r % 3), 0.)
                    };
                    for candidate in self.pair_fills(k, build)?.into_iter().flatten() {
                        if candidate.strip_width() < prob.strip_width().min(bound) {
                            if before == prob.strip_width() && before < self.target_width * 1.04 {
                                alternate = Some(prob.save());
                            }
                            prob = candidate;
                        }
                    }
                }
                info!("[ROW] paired column {before:.1} -> {:.1}", prob.strip_width());
            }
            let room = sample_until.saturating_duration_since(Instant::now());
            // The opposite edge changes contact chains throughout
            // the stack. Keep a near-feasible arrangement intact.
            if prob.strip_width() > self.target_width * 1.026
                && prob.strip_width() < self.target_width * 1.055
                && room.as_secs_f64() > 3.0 * self.cfg.sep_cap_min
            {
                let before = prob.strip_width();
                let until = Instant::now() + room.mul_f64(0.28);
                for k in (0..10).step_by(2) {
                    if Instant::now() >= until { break; }
                    let bound = prob.strip_width().min(before * (1.0 - self.cfg.step_min));
                    let build = |r: usize| {
                        let band = (r >= 4).then(|| r - 4);
                        let weight = if r == 0 || r == 2 || (4..=6).contains(&r) { 0.06 } else { 0.02 };
                        let contour = if r == 2 { 0.45 } else if r == 3 { 0.95 } else { 0. };
                        self.oriented_stack(n, preferred, weight, &chosen, until,
                            bound, None, band, contour, true)
                    };
                    for candidate in self.pair_fills(k, build)?.into_iter().flatten() {
                        if candidate.strip_width() < prob.strip_width().min(bound) {
                            if before == prob.strip_width() && before < self.target_width * 1.04 {
                                alternate = Some(prob.save());
                            }
                            prob = candidate;
                        }
                    }
                }
                info!("[ROW] reversed edge {before:.1} -> {:.1}", prob.strip_width());
            }
            // Reorder exposed pieces only when changing the vertical
            // band proved the tail can absorb them. Spend the unused
            // construction time on the actual contact bottleneck.
            if helped_band && prob.strip_width() > self.target_width * 1.025
                && prob.strip_width() <= self.target_width * 1.04
                && sample_until > Instant::now()
            {
                let previous = prob.save();
                self.promote_tail(n,preferred,&chosen,&mut prob,sample_until)?;
                if previous.strip_width() > prob.strip_width() + 0.5 {
                    alternate = Some(previous);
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
                // When a good primary pattern still needs nearly two
                // full shifts, a set of quick probes is expensive in a
                // short budget. Keep the first alternate and use the
                // remaining time to compress the original rows.
                let brief = sample_until.saturating_duration_since(now).as_secs_f64()
                    < 3.5 * self.cfg.sep_cap_min && prob.strip_width() > self.target_width * 1.017;
                for &weight in if brief { &[0.025][..] } else { &[0.025, 0.10, 0.0][..] } {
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
                    // A candidate that needs even more contraction
                    // can still serve as backup. With little time for
                    // sampling, try the shortest geometry first.
                    if prob.strip_width() > self.target_width * 1.01
                        && alt.strip_width() > prob.strip_width() + 0.5
                        && sample_until.saturating_duration_since(Instant::now()).as_secs_f64()
                            < 4.0 * self.cfg.sep_cap_min
                    {
                        continue;
                    }
                    let mut sep = Separator::new(alt, self.rng.clone(), self.sep_config());
                    if crate::contact::probe(&mut sep, self.target_width, sample_until) {
                        info!("[ROW] alternate gap fill at weight {weight} reached {n}");
                        return Ok(Some(Found { n, sol: sep.prob.save() }));
                    }
                }
            }
            if let Some(other) = pending_fill {
                info!("[ROW] compare refined {:.2} with batch {:.2}", prob.strip_width(), other.strip_width());
                // Stay with the refined layout on a difference
                // below one fine separation step. Any actual fit was
                // already returned at the time of discovery.
                if other.strip_width() + self.cfg.step_min * self.target_width < prob.strip_width() {
                    alternate = Some(prob.save());
                    prob = other;
                } else if alternate.as_ref().is_none_or(|old| other.strip_width() < old.strip_width()) {
                    alternate = Some(other.save());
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
        let row = if diversify { Cut::Complete(n) } else { Cut::Row };
        let cut = if diversify { row } else { Cut::Strip };
        let primary = self.compress_with_rebuild(&mut sep, deadline, None, cut, alternate.is_some());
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
        if next.strip_width() > self.target_width * (1.0 + 2.0 * self.cfg.step_init)
            && deadline.saturating_duration_since(Instant::now()).as_secs_f64() < 4.0 * self.cfg.sep_cap_min
        {
            let fits = crate::contact::probe(&mut sep, self.target_width, deadline);
            return Ok(fits.then(|| Found { n, sol: sep.prob.save() }));
        }
        Ok(self.compress_with_rebuild(&mut sep, deadline, None, row, false).map(|sol| Found { n, sol }))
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
            .max(self.fine.best_n())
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
            // This orientation may be wider than the opened strip.
            if w0 + delta - bb.x_max < -bb.x_min { return Ok(None); }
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
        &self, prob: &mut SPProblem, order: &[usize], deadline: Instant, weight: f64, bound: f32, contour: f64,
    ) -> Option<(f64, usize)> {
        let grid = crate::raster::Grid::with_envelopes(prob, contour > 1.)?;
        self.fill_prepared(prob, order, deadline, weight, bound, contour, grid)
    }

    fn fill_prepared(
        &self, prob: &mut SPProblem, order: &[usize], deadline: Instant,
        weight: f64, bound: f32, contour: f64, mut grid: crate::raster::Grid,
    ) -> Option<(f64, usize)> {
        use sparrow::eval::sample_eval::SampleEvaluator;
        use sparrow::sample::coord_descent::{refine_coord_desc, CDConfig};
        use std::collections::HashMap;
        let mut masks = HashMap::new();
        let mut rng = self.rng.clone();
        let mut hits = 0;
        let mut search_ms = 0.0;
        for &idx in order {
            if Instant::now() >= deadline { return None; }
            let item = prob.instance().item(idx).clone();
            let variants = masks.entry(idx).or_insert_with(|| self.fill_masks[idx].for_grid(&item, &grid));
            let call = Instant::now();
            let candidate = grid.best_fitted(variants, deadline, weight, contour);
            search_ms += call.elapsed().as_secs_f64() * 1000.0;
            let placed = candidate.and_then(|dt| {
                let source=crate::raster::Mask::rotated(variants,dt.rotation())?;
                let mut evaluator=fixed::Translation::new(prob.layout(),source,dt.rotation());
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
                    let evaluator=LBFEvaluator::new(prob.layout(),&item);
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
        let Some((search_ms, hits)) = self.raster_fill(&mut prob, order, deadline, 0.06, f32::INFINITY, 0.) else {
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
            // A small overhang at high density can still involve
            // a chain through the full strip. Check if a fresh stack
            // fits outright before trying a long sequence of cuts.
            let left = deadline.saturating_duration_since(Instant::now()).as_secs_f64();
            if rebuild && gap >= self.cfg.step_init && gap <= 2.0 * self.cfg.step_init
                && n_try as f64 * self.set_fraction >= 0.85
                && left >= 3.0 * self.cfg.sep_cap_min
            {
                let preview = deadline.min(Instant::now()
                    + std::time::Duration::from_secs_f64(self.cfg.fast_secs));
                for mode in [crate::rows::Sampling::Standard, crate::rows::Sampling::Tight] {
                    if Instant::now() >= preview { break; }
                    if let Some(mut other) = self.row_candidate(n_try, 1, mode, 0.06,
                        &OnceLock::new(), preview, self.target_width)?
                        && other.strip_width() <= self.target_width
                    {
                        other.change_strip_width(self.target_width)?;
                        best = Found { n: n_try, sol: other.save() };
                        info!("[ROW] direct short reconstruction reached {} sets", best.n);
                        report(&best);
                        last_gain = Instant::now();
                        break;
                    }
                }
                if best.n == n_try { continue; }
            }
            // A suffix shorter than a typical set benefits from
            // changing all of the row pitches together. Before spending
            // several cuts on one set, test the strongest fine-angle
            // stack for two. A failed preview consumes no random draws.
            if rebuild && gap > 2.0 * self.cfg.step_init
                && f64::from(gap) < self.set_fraction
                && n_try < self.n_cap
                && deadline.saturating_duration_since(Instant::now()).as_secs_f64()
                    > self.cfg.sep_cap_min
            {
                let preview = deadline.min(Instant::now()
                    + std::time::Duration::from_secs_f64(self.cfg.fast_secs));
                if let Some(mut second) = self.row_candidate(n_try + 1, 1,
                    crate::rows::Sampling::Fine, 0.06, &OnceLock::new(), preview, self.target_width)?
                    && second.strip_width() <= self.target_width
                {
                    second.change_strip_width(self.target_width)?;
                    best = Found { n: n_try + 1, sol: second.save() };
                    info!("[ROW] direct double jump reached {} sets", best.n);
                    report(&best);
                    last_gain = Instant::now();
                    continue;
                }
            }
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
            let room = finish.saturating_duration_since(Instant::now()).as_secs_f64();
            let enough = room > 10.0 * self.cfg.sep_cap_min;
            // Even a moderately dense set count can leave an
            // oversized suffix. Reserve the earlier rebuild for that
            // case so short suffixes can still benefit from appending.
            // A moderately long suffix which uses almost a full
            // set of width rarely fits by local contraction alone.
            // Reserve time for renewed rows and fine contact repairs.
            let full_suffix = (0.9..=1.0).contains(&(gap * n_try as f32))
                && gap < 6.0 * self.cfg.step_init;
            let dense_limit = if enough && gap > 6.0 * self.cfg.step_init { 0.83 }
                else if enough { 0.85 }
                else if full_suffix { 0.83 } else { 0.865 };
            let crowded = n_try as f64 * self.set_fraction > dense_limit
                && gap * n_try as f32 > 2.0 / 3.0;
            // Once the suffix consumes most of a set, a failed
            // nominal cut can cause a long series of minimum cuts.
            // Compare complete stacks first if there is still enough
            // time for a separate fallback.
            let threshold = if crowded && enough { 2.0 }
                else if dense || crowded { 3.5 } else { 5.0 };
            if rebuild && gap > threshold * self.cfg.step_init
                && (crowded || (gap / self.cfg.step_init) as f64 * pace
                    > finish.saturating_duration_since(Instant::now()).as_secs_f64())
            {
                info!("[ROW] rebuild instead of long append, gap {gap:.3}, crowded={crowded}");
                break;
            }
            // Test a more compact reconstruction before a long contraction.
            // Preserve the append and its RNG on every failed preview.
            if rebuild && gap > 3.0*self.cfg.step_init
                && f64::from(gap) < self.set_fraction
                && room > 4.0*self.cfg.sep_cap_min
            {
                let now = Instant::now();
                let end = deadline.min(now + std::time::Duration::from_secs_f64(
                    1.5*self.cfg.sep_cap_min));
                let plan_end = now + end.saturating_duration_since(now).mul_f64(0.45);
                let cache = OnceLock::new();
                let counts = self.row_counts(n_try);
                let base = crate::rows::catalog(
                    &prob,&counts,self.target_width,crate::rows::Sampling::Finite,
                    plan_end,self.cfg.threads >= 2,
                );
                let mode = crate::rows::Sampling::Sequence;
                let _ = cache.set(base.and_then(|c|
                    c.reorder(mode,plan_end,&crate::rows::Tried::default(),2)
                ));
                let limit = self.target_width * (1.0 + (gap*0.5).min(2.0*self.cfg.step_init));
                let build = |r| self.row_candidate(n_try,r,mode,0.06,&cache,plan_end,limit);
                let layouts = self.pair_fills(1,build)?;
                if let Some(mut short) = layouts.into_iter().flatten()
                    .min_by(|a,b| a.strip_width().total_cmp(&b.strip_width()))
                    && short.strip_width() < limit && Instant::now() < end
                {
                    let width = short.strip_width();
                    let previous = self.rng.clone();
                    let next = if width <= self.target_width {
                        short.change_strip_width(self.target_width)?;
                        Some(short.save())
                    } else {
                        let stream = Xoshiro256PlusPlus::seed_from_u64(self.rng.random());
                        let mut sep = Separator::new(short,stream,self.sep_config());
                        self.compress_with_rebuild(&mut sep, end, None, Cut::Row, false)
                    };
                    info!("[ROW] short beam contracted {width:.1}, success={}, {:.3}s",
                        next.is_some(), now.elapsed().as_secs_f64());
                    if let Some(sol) = next {
                        best = Found { n:n_try, sol };
                        report(&best);
                        last_gain = Instant::now();
                        continue;
                    }
                    self.rng = previous;
                }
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
                self.compress_with_rebuild(&mut sep, deadline, window, Cut::Strip, false)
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
                    if rebuild && room > 7.0 * self.cfg.sep_cap_min
                        && finish.saturating_duration_since(Instant::now()).as_secs_f64()
                            >= 4.5 * self.cfg.sep_cap_min
                    {
                        self.rng = row_stream;
                    }
                    break;
                }
            }
        }
        let mut last_rebuild = 0;
        while rebuild && best.n > 0 && best.n < self.n_cap && Instant::now() < finish {
            last_rebuild = best.n+1;
            let started = Instant::now();
            self.blocked = None;
            let next = self.rows_fill(best.n + 1, finish, true, best.n)?;
            if next.is_none() && self.fine.saved(last_rebuild) {
                break;
            }
            let next = if next.is_none() && Instant::now() < finish
                && let Some(last) = self.blocked.take()
                && last.layout_snapshot().placed_items().len() == self.set_items.len() * (best.n + 1)
            {
                let mut prob = SPProblem::new(self.instance.clone())?;
                prob.restore(&last);
                let sep = Separator::new(prob, self.rng.clone(), self.sep_config());
                let repair_end = finish.min(Instant::now()
                    + std::time::Duration::from_secs_f64(12. * self.cfg.sep_cap_min));
                crate::contact::unlock_with_finish(&sep, self.target_width, repair_end, finish, &mut self.fine)
                    .map(|sol| Found { n: best.n + 1, sol })
            } else { next };
            let Some(found) = next else { break };
            info!("[ROW] late reconstruction reached {} sets", found.n);
            best = found;
            report(&best);

            // The first successful rebuild sometimes leaves enough time
            // for a fresh, denser strip. Cover the observed reconstruction
            // cost and at least three fine shifts plus two fast corrections.
            let now = Instant::now();
            let elapsed = now.saturating_duration_since(started).as_secs_f64();
            let minimum = 6.0 * self.cfg.sep_cap_min + 2.0 * self.cfg.fast_secs;
            let left = finish.saturating_duration_since(now).as_secs_f64();
            if left < minimum.max(1.2 * elapsed) { break; }
            // After a successful stack, compare diagonal arrangements
            // before another long contraction of parallel rows. Failure
            // leaves the ordinary reconstruction and stream available.
            if best.n < self.n_cap {
                let prior = self.rng.clone();
                let span = (left * 0.4).min(15. * self.cfg.sep_cap_min);
                let until = finish.min(now + std::time::Duration::from_secs_f64(span));
                if let Some(advanced) = self.diagonal_jump(best.n + 1, until)? {
                    best = advanced;
                    report(&best);
                } else if self.fine.saved(best.n + 1) {
                    break;
                } else {
                    self.rng = prior;
                }
            }
            info!("[ROW] continuing reconstruction for {} sets", best.n + 1);
        }
        if rebuild && best.n > 0 && best.n < self.n_cap && last_rebuild<=best.n
            && let Some(advanced)=self.diagonal_jump(best.n+1,finish)?
        {
            best=advanced;
            report(&best);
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
        &mut self, sep: &mut Separator, lp: &crate::compact::LpConfig, deadline: Instant, cut: Cut,
    ) -> bool {
        let seam = cut != Cut::Strip;
        if self.cfg.rot_rect && sep.prob.strip_width() > self.target_width
            && sep.prob.strip_width() < self.target_width * 1.04
            && (if seam {
                crate::contact::settle_seam(sep, self.target_width, deadline, &mut self.fine)
            } else {
                crate::contact::squeeze(sep, self.target_width, deadline)
            })
        {
            return true;
        }
        // The writer can seed a fresh search for an additional set.
        // Repeating this repair would only duplicate a saved count.
        if let Cut::Complete(n) = cut && self.fine.saved(n) {
            info!("[ROW] current target of {n} sets already written");
            return false;
        }
        if (sep.prob.strip_width() as f64) > self.target_width as f64 * (1.0 + lp.near) {
            return false;
        }
        // A long strip with very little time left still needs at
        // least one separator pass. Keep the first few LP moves and
        // spend the rest trying to separate the next seam.
        let mut local = *lp;
        if seam && sep.prob.strip_width() > self.target_width * (1. + 1.5 * self.cfg.step_init)
            && deadline.saturating_duration_since(Instant::now()).as_secs_f64()
                < 4.5 * self.cfg.sep_cap_min
        {
            local.max_iters = local.max_iters.min(3);
        }
        match crate::compact::compact(sep, &local, deadline) {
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
        self.compress_with_rebuild(sep, deadline, None, Cut::Strip, false)
    }

    fn compress_with_rebuild(
        &mut self, sep: &mut Separator, deadline: Instant, window: Option<std::time::Duration>,
        cut: Cut, has_alternate: bool,
    ) -> Option<SPSolution> {
        let row_cut = cut != Cut::Strip;
        let mut consecutive = 0;
        let mut capped_shortfall = 0.0;
        // sets in this layout (to abort when another portfolio search already has as many)
        let n_here = sep.prob.layout().placed_items().len() / self.set_items.len().max(1);
        // the freshly appended layout is feasible: close the slack of the whole layout first
        if let Some(lp) = self.cfg.lp.filter(|l| l.after_feasible) {
            self.lp_compact(sep, &lp, deadline, Cut::Strip);
        }
        let mut last_feasible = sep.prob.save();
        let mut lp_tried_here = false;
        let mut gradual_at = f32::INFINITY;
        let mut last_pressure = f32::INFINITY;
        let mut relaxed = false;
        let mut previous_repair = false;
        let mut repair_run = 0;
        let mut approach: Option<SPSolution> = None;
        let mut batch_until = 5.0 * self.cfg.step_min * self.target_width;
        let mut retraced = false;
        let mut adopted_at_width = 0usize;
        let mut from_adoption = false;
        let mut step = self.cfg.step_init;
        let mut typical_dt = self.cfg.fast_secs;
        let mut last_gain = Instant::now();
        let mut cost_per_mm = 0.0;
        let mut intense = false;
        let mut pool: Vec<(SPSolution, f32)> = vec![];
        let mut listener = StepWork::default();
        let mut recovery_cost = 0.0_f64;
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
            if row_cut && self.shared.is_none() {
                Approach::remember(&mut self.close,n_here,&last_feasible,self.target_width,
                    self.target_width*(self.set_fraction as f32).min(2.*self.cfg.step_init));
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
            // Switch methods after repeated failures at the same width.
            if row_cut && !fresh && !has_alternate && pool.len() >= 6
                && deadline.saturating_duration_since(Instant::now()).as_secs_f64()
                    > 4. * self.cfg.sep_cap_min
            {
                if w_feas < self.target_width * (1. + 1.5 * self.cfg.step_init)
                    && self.blocked.as_ref().is_none_or(|old| old.strip_width() > w_feas)
                {
                    self.blocked = Some(last_feasible);
                }
                info!("[ROW] switching after repeated failures at {w_next:.1}");
                return None;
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
            // A brief recovery in iteration count can still be slow
            // under contention. Budget the regrown shift from that cost
            // only when we still have time to try a second arrangement.
            let cap = if recovery_cost > 0.
                && deadline.saturating_duration_since(t_sep).as_secs_f64() > 7.0 * self.cfg.sep_cap_min
                && step > 0.25 * self.cfg.step_init && step < self.cfg.step_init
            {
                cap.max((recovery_cost * 5.).min(2. * self.cfg.sep_cap_min))
            } else { cap };
            recovery_cost = 0.;
            listener.iterations = None;
            let cap = if window.is_some() && step > self.cfg.step_init
                && w_feas > self.target_width * (1.0 + 3.0 * self.cfg.step_init)
            {
                let short = deadline.saturating_duration_since(t_sep).as_secs_f64()
                    < 6.0 * self.cfg.sep_cap_min;
                if short {
                    cap.min(1.15 * self.cfg.fast_secs)
                } else {
                    cap.min((2.0 * self.cfg.fast_secs).max(0.5 * self.cfg.sep_cap_min))
                }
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
            // A long append with only a few windows left cannot
            // afford two full trials of a regrown step. Charge the
            // missing portion against the forecast if this one stalls.
            let regrown = window.is_some() && step < self.cfg.step_init
                && step >= 0.5 * self.cfg.step_init
                && w_feas > self.target_width * (1.0 + 3.0 * self.cfg.step_init);
            let room = deadline.saturating_duration_since(t_sep).as_secs_f64();
            // The first enlarged retry can leave just over four
            // separation windows. Match the recovery budget to that
            // horizon before deciding how little time is left.
            let near_switch = regrown && room < 4.1 * self.cfg.sep_cap_min;
            // At most two ordinary attempts remain before the
            // switching window. Avoid giving all of one to a large
            // half step that may overshoot an otherwise easy cut.
            let cap = if regrown && !near_switch && room < 5.25 * self.cfg.sep_cap_min
                && step > 0.75 * self.cfg.step_init
            {
                // Leave room for one more half cut if another
                // speculative growth stalls on the same append.
                cap.min(1.1 * self.cfg.fast_secs)
            } else { cap };
            // Reserve more of the last append window for an independent
            // rebuild and the true wall constraints on its compact layout.
            let cap = if near_switch { cap.min(0.75 * self.cfg.fast_secs) } else { cap };
            // Two fast successes enlarge a row cut by more than
            // half the usual stride. Limit the first speculative
            // attempt so a narrower follow-up still has time to run.
            let cap = if row_cut && step > 1.5 * self.cfg.step_init
                && w_feas - w_next > self.cfg.step_init * w_feas
            {
                // A long speculative stride far from the target
                // should still leave time for smaller verified steps.
                if w_feas > self.target_width * 1.03 && room < 7.0 * self.cfg.sep_cap_min {
                    cap.min(1.1 * self.cfg.fast_secs)
                } else {
                    cap.min((2.0 * self.cfg.fast_secs).max(0.5 * self.cfg.sep_cap_min))
                }
            } else { cap };
            // Bound the exploratory step after regrowing a fine
            // shift. The neighboring half step is much cheaper if
            // projection can distribute the displacement.
            // After a successful reduced stride the average duration
            // can be stale. A regrown medium shift should get at least
            // the opening allowance while a backup is still affordable.
            let cap = if row_cut && fresh && step > 0.4 * self.cfg.step_init
                && step < self.cfg.step_init && room > 7.0 * self.cfg.sep_cap_min
            {
                if step < 0.5 * self.cfg.step_init {
                    cap.max(self.cfg.fast_secs * self.cfg.sep_cap_mult)
                } else if step > 0.5 * self.cfg.step_init && w_next < self.target_width * 1.01 {
                    cap.max(1.6 * self.cfg.sep_cap_min)
                } else { cap }
            } else { cap };
            // A difficult first cut measures current separation cost.
            // The half cut inherits most of its contacts. Allow it the
            // work of half a full strike sequence under variable load,
            // leaving ample time for another sequence at the next width.
            let cap = if row_cut && step == 0.5*self.cfg.step_init && consecutive == 1
                && w_next < self.target_width * (1. + 2.5*self.cfg.step_init)
                && room > 7.*self.cfg.sep_cap_min
            {
                let count = sep.config.iter_no_imprv_limit * sep.config.strike_limit;
                let estimate = listener.last_pace * count as f64 * 0.5;
                let reserved = estimate.min(2.0*self.cfg.sep_cap_min);
                if reserved > cap {
                    info!("[ROW] measured half cut at {w_next:.1}, time {cap:.2} -> {reserved:.2}");
                }
                cap.max(reserved)
            } else { cap };
            // Allow a nearly settled fine cut to finish naturally
            // before applying a more disruptive local repair.
            let cap = if row_cut && fresh && step > 1.5 * self.cfg.step_min
                && step <= 2.0 * self.cfg.step_min && w_feas < self.target_width * 1.01
                && room > 7.0 * self.cfg.sep_cap_min
            {
                cap.max(1.5 * self.cfg.sep_cap_min)
            } else { cap };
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
                // A first minimum displacement near the wall can still
                // improve its best residual near the usual timeout.
                // Let it finish a longer strike before projecting.
                let sustained = fresh && step == self.cfg.step_min
                    && w_feas < self.target_width * 1.012 && room > 7.0 * self.cfg.sep_cap_min;
                if sustained && cap > 2.25 * self.cfg.sep_cap_min {
                    // On entry to a tight sequence, let a slow but
                    // improving call exhaust its strikes before falling
                    // back to the best available contact snapshot.
                    3.75 * self.cfg.sep_cap_min
                } else {
                    cap.min(3.0 * self.cfg.sep_cap_min)
                }
            } else { cap };
            // A successful but slow longer cut can reduce the next
            // stride to one or two minimum shifts. Avoid truncating
            // its first separation just before a close repair.
            let cap = if row_cut && fresh && step > self.cfg.step_min
                && step <= 2.5 * self.cfg.step_min && w_next < self.target_width * 1.005
                && room > 7.0 * self.cfg.sep_cap_min && cap >= 2.5 * self.cfg.sep_cap_min
            {
                cap.max(3.75 * self.cfg.sep_cap_min)
            } else if row_cut && fresh && step > 2.5 * self.cfg.step_min
                && step <= 4.0 * self.cfg.step_min && w_next < self.target_width * 1.01
                && room > 7.0 * self.cfg.sep_cap_min && cap >= 1.5 * self.cfg.sep_cap_min
            {
                // Let the approach finish cleanly before rebuilding
                // the contact graph from a partial separation.
                cap.max(2.1 * self.cfg.sep_cap_min)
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
            repair_run = if previous_repair { repair_run + 1 } else { 0 };
            let repeated_repair = row_cut && fresh && step == self.cfg.step_min
                && repair_run >= 2 && w_feas < self.target_width * 1.01
                // Allow one more full repair close to the wall. Cutting
                // this window short also discards the active projection.
                && (room > 7.0 * self.cfg.sep_cap_min
                    || w_next < self.target_width * 1.005 && room > 4.5 * self.cfg.sep_cap_min);
            let cap = if repeated_repair {
                cap.max(4.0 * self.cfg.sep_cap_min)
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
            let cap = if row_cut && fresh && step < self.cfg.step_min
                && w_feas < self.target_width * 1.004
            {
                cap.min(0.6 * self.cfg.sep_cap_min)
            } else { cap };
            // A fine cut with over eight such cuts left in a
            // wide strip is a poor use of the remaining time if even
            // this shift cannot be settled in one quick attempt.
            // Keep all successful shifts and let a failed one release
            // the rest of the budget to a different arrangement.
            let long_fine = row_cut && step <= 0.5 * self.cfg.step_init
                && w_next > self.target_width * (1.0 + 2.5 * self.cfg.step_init)
                && w_feas - self.target_width > 8.0 * (w_feas - w_next);
            // A late fine cut can leave several more equal shifts,
            // each with less than one fast separator window. Cap this
            // attempt and try the independent backup on failure.
            let short_tail = long_fine || row_cut && step <= 0.4 * self.cfg.step_init
                && w_next > self.target_width * (1. + 8. * self.cfg.step_min)
                && w_feas - self.target_width > 3.0 * (w_feas - w_next)
                && room < 4.0 * self.cfg.sep_cap_min;
            let cap = if long_fine { cap.min(0.75 * self.cfg.fast_secs) }
                else if short_tail { cap.min(0.3 * self.cfg.fast_secs) }
                else { cap };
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
            } else if repeated_repair {
                // For a sequence of repairs, favor consistent work
                // over a variable cutoff at a wall-clock instant.
                // With fewer than five minimum shifts left, reserve
                // part of the second strike budget for projecting
                // the best snapshot and settling the new contacts.
                listener.threshold = 2.0 * (w_feas - w_next) * self.height;
                let window = sep.config.strike_limit * sep.config.iter_no_imprv_limit;
                let cycles = if w_next < self.target_width * 1.005 { 1.75 } else { 2.15 };
                listener.minimum = (cycles * window as f64).round() as usize;
                listener.low_at = None;
                listener.repair.store(false, std::sync::atomic::Ordering::Relaxed);
                let term = TargetTerm {
                    timeout: Some(stop.min(t_sep + std::time::Duration::from_secs_f64(cap))),
                    hit: listener.repair.clone(),
                };
                let result = sep.separate(&term, &mut listener);
                if listener.repair.load(std::sync::atomic::Ordering::Relaxed) {
                    // A combination of worker motions can block a
                    // pocket even with a lower weighted loss. Seed
                    // the local projection from one coherent worker.
                    // The best separator snapshot stays available
                    // to the normal fallback below.
                    if let Some(parent) = sep.workers.iter()
                        .min_by_key(|w| OrderedFloat(w.ct.get_total_weighted_loss()))
                        && parent.prob.strip_width() == w_next
                        && parent.ct.get_total_loss() <= 3.0 * listener.threshold
                    {
                        info!("[CUT] worker projection at {w_next:.1}, loss {:.2} -> {:.2}",
                            sep.ct.get_total_loss(), parent.ct.get_total_loss());
                        sep.prob.restore(&parent.prob.save());
                        sep.ct = parent.ct.clone();
                    }
                }
                listener.threshold = 0.;
                result
            } else if row_cut && fresh && step > self.cfg.step_min && step < self.cfg.step_init
                && w_next > self.target_width && room > 7.*self.cfg.sep_cap_min
            {
                // A light residual is repairable, but projecting the
                // snapshot can lock the next cut. At the normal cutoff
                // keep a live near-feasible chain for one more strike.
                let original = t_sep + std::time::Duration::from_secs_f64(cap);
                let end = stop.min(original + std::time::Duration::from_secs_f64(
                    0.5*self.cfg.sep_cap_min));
                let mut grace=Grace {
                    state:&mut listener, cutoff:original, extra:None,
                    strike:sep.config.iter_no_imprv_limit, finished:Arc::default(),
                };
                let term=TargetTerm {timeout:Some(end),hit:grace.finished.clone()};
                let result=sep.separate(&term,&mut grace);
                if let Some((at,start))=grace.extra {
                    info!("[CUT] live finish at {w_next:.1} iteration {at} loss {start:.2} -> {:.2}",
                        result.1.get_total_loss());
                }
                result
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
                // When very little width is left to recover, even a
                // successful repair can lock the next seam. Prefer the
                // snapshot with the smallest loss at this scale. Keep
                // the ongoing search as a fallback in the same window.
                let primary = step <= self.cfg.step_min
                    && (w_feas < self.target_width * 1.005
                        || (repeated_repair && w_next < self.target_width * 1.005));
                let backup = if primary {
                    let saved = (sep.prob.save(), sep.ct.save());
                    info!("[CUT] starting with best residual {loss:.2} instead of {live:.2}");
                    sep.rollback(&sol, Some(&ct));
                    Some(saved)
                } else { None };
                let first = if primary || live > loss {
                    start + until.saturating_duration_since(start).mul_f64(if primary { 0.55 } else { 0.45 })
                } else { until };
                let mut fits = crate::contact::probe(sep, w_next, first);
                if !fits && (primary || live > loss) && Instant::now() < until {
                    if let Some((saved, tracker)) = &backup {
                        sep.rollback(saved, Some(tracker));
                    } else {
                        info!("[CUT] restoring residual {loss:.2} from live loss {live:.2}");
                        sep.rollback(&sol, Some(&ct));
                    }
                    fits = crate::contact::probe(sep, w_next, until);
                }
                if fits {
                    info!("[CUT] repaired residual loss {loss:.2} at {w_next:.1}");
                    previous_repair = step <= self.cfg.step_min;
                    sol = sep.prob.save();
                    loss = 0.0;
                }
            }
            // A long cut can be nearly resolved in area even when its
            // raw loss is too high for an ordinary seam repair. Finish
            // from the best coherent separator snapshot. Try once before
            // halving the stride and losing the current contact graph.
            if row_cut && !relaxed && step >= 0.5 * self.cfg.step_init
                && w_next < self.target_width * (1. + 0.5*self.cfg.step_init)
                && loss > 0. && loss < 0.20 * (w_feas - w_next) * self.height
                && deadline.saturating_duration_since(Instant::now()).as_secs_f64()
                    > self.cfg.fast_secs
            {
                // The projection reads only the problem and pool.
                // Use the existing workers and restore the live problem
                // before returning control to the separator.
                let live = sep.prob.save();
                sep.prob.restore(&sol);
                let end = deadline.min(Instant::now()
                    + std::time::Duration::from_secs_f64(self.cfg.sep_cap_min));
                info!("[ROW] recovering long cut with residual {loss:.2} at {w_next:.1}");
                let recovered = crate::contact::unlock_with_finish(
                    sep, self.target_width, end, deadline, &mut self.fine,
                );
                sep.prob.restore(&live);
                if recovered.is_some() { return recovered; }
                relaxed = true;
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
                // Include the first successful half of an enlarged
                // stride while the append still spans several cuts.
                let recovered = window.is_some() && consecutive > 0
                    && (step == 0.5 * self.cfg.step_init
                        || (step > 0.5 * self.cfg.step_init && step <= 0.7 * self.cfg.step_init
                            && w_feas > self.target_width * 1.04));
                // A reduced stride that took very few iterations may
                // otherwise be counted as slow just because more
                // workers on the machine are active.
                let quick = listener.iterations.is_some_and(|i| {
                    if step >= 0.25 * self.cfg.step_init {
                        i <= 128
                    } else {
                        step >= 1.5 * self.cfg.step_min && w_next > self.target_width * 1.01
                            && i <= sep.config.iter_no_imprv_limit
                    }
                });
                let loaded = row_cut && quick && step <= 0.5 * self.cfg.step_init
                    && room > 7.0 * self.cfg.sep_cap_min
                    && dt >= self.cfg.fast_secs && dt < 1.5 * self.cfg.fast_secs;
                if loaded {
                    recovery_cost = dt;
                    info!("[CMPR] short recovery under load at {w_next:.1}, {dt:.2}s");
                }
                consecutive = 0;
                capped_shortfall = 0.0;
                last_feasible = sol;
                lp_tried_here = false;
                // Several tiny seam movements can cost less than a
                // single strip-wide contact solve. Let them accumulate
                // one nominal fine stride before repeating that solve.
                let width = last_feasible.strip_width();
                let skip_pressure = row_cut && step < self.cfg.step_min
                    && width < self.target_width * 1.008 && width > self.target_width + 2.0
                    && last_pressure >= width && last_pressure - width < self.cfg.step_min * width;
                if !skip_pressure && let Some(lp) = self.cfg.lp.filter(|l| l.after_feasible) {
                    if self.lp_compact(sep, &lp, deadline, cut) {
                        last_feasible = sep.prob.save();
                    }
                    last_pressure = last_feasible.strip_width();
                    // After the LP the previously open pockets can have
                    // moved. Explore them before a fine cut hardens the
                    // contact chain, but only once for this arrangement.
                    let room = deadline.saturating_duration_since(Instant::now());
                    if row_cut && !relaxed
                        && last_pressure > self.target_width
                        && last_pressure < self.target_width * (1.0 + self.cfg.step_init)
                        && width - last_pressure > self.cfg.step_min * width
                        && room.as_secs_f64() > self.cfg.fast_secs
                    {
                        relaxed = true;
                        let end = deadline.min(Instant::now()
                            + std::time::Duration::from_secs_f64(2.0*self.cfg.sep_cap_min));
                        if let Some(sol) = crate::contact::unlock_with_finish(
                            sep, self.target_width, end, deadline, &mut self.fine,
                        ) {
                            return Some(sol);
                        }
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
                let fast = self.cfg.fast_secs * if loaded { 1.5 } else if recovered { 1.25 } else { 1.0 };
                step = if dt < fast {
                    (step * 1.3).min(self.cfg.step_max)
                } else if dt > self.cfg.slow_secs {
                    // A successful cut can be followed immediately by a
                    // substantial compaction. Count that extra progress
                    // before treating the separator as slow. Keep the
                    // wall-clock caps on this and subsequent attempts.
                    let bonus = width - last_feasible.strip_width();
                    let advance = (w_feas - width).max(self.cfg.step_min * w_feas);
                    let rate = (bonus / advance).min(0.5);
                    if row_cut && bonus >= self.cfg.step_min * w_feas
                        && dt <= self.cfg.slow_secs * (1. + f64::from(rate))
                        && step > self.cfg.step_min
                    {
                        info!("[RATE] advanced {advance:.1} + {bonus:.1} mm, held step {step:.5}");
                        step
                    } else {
                        (step * 0.6).max(self.cfg.step_min)
                    }
                } else {
                    step
                };
                continue;
            }
            info!("[CMPR] infeasible at width {:.1} (step {:.3}%, {dt:.2}s, loss {loss:.3})", sep.prob.strip_width(), step * 100.0);
            consecutive += 1;
            // A jammed row near the target is a useful seed for an
            // independent population of continuous, full-sheet poses.
            // A busy device never blocks the ordinary CPU search.
            if crate::contact::BATCH_PROPOSALS && row_cut && w_feas - self.target_width <= batch_until
                && (step <= 0.6 * self.cfg.step_min || consecutive > 1
                    || w_feas - self.target_width < 2.5 * self.cfg.step_min * self.target_width)
                && deadline.saturating_duration_since(Instant::now()).as_secs_f64() > 4.
                && crate::BEST_N.load(std::sync::atomic::Ordering::SeqCst) > 0
                && let Some(saved) = self.fine.batch_compress(
                    &last_feasible, n_here, w_feas - self.target_width, deadline, self.cfg.seed,
                )
            {
                // Only reconsider this chain after a substantial CPU advance.
                batch_until = 0.48 * (w_feas - self.target_width);
                if saved { return None; }
            }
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
            // A speculative cut with less than half a normal window
            // has not yet demonstrated the cost of a half stride.
            // Allow that correction unless reconstruction is urgent.
            if window.is_some() && long && step > self.cfg.step_init && dt >= 0.95 * cap
                && (dt >= 0.5 * self.cfg.sep_cap_min || remaining < 4.0 * self.cfg.sep_cap_min)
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
            let saved = if near_switch && dt >= cap {
                (self.cfg.sep_cap_min - cap).max(0.0)
            } else { 0.0 };
            // Reserve a full separator window for rebuilding
            // even when earlier speculative attempts ended quickly.
            let fill = if near_switch { self.cfg.sep_cap_min + self.cfg.fast_secs } else { 0.0 };
            if window.is_some() && long && remaining <= self.cfg.sep_cap_min * windows + saved + fill
                && dt + saved >= self.cfg.sep_cap_min
                && loss as f64 > 2.0 * (w_feas - w_next) as f64 * self.height as f64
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
            // Close to the wall, a blocked half step can spend
            // every remaining restart at the same impossible width.
            // Bisect the actual shift, keeping at least a small
            // fraction of a nominal step to avoid numerical stalling.
            if row_cut && fresh && step < self.cfg.step_min
                && w_feas < self.target_width * 1.004
                && w_feas - w_next > 0.18 * self.cfg.step_min * w_feas
                && loss > 2.0 * self.height * (w_feas - w_next)
                && remaining > self.cfg.sep_cap_min
            {
                step = 0.5 * (w_feas - w_next) / w_feas;
                info!("[CUT] retrying with {:.3} mm", step * w_feas);
                sep.change_strip_width(w_feas, Some(f32::MAX)).ok()?;
                sep.rollback(&last_feasible, None);
                continue;
            }
            if short_tail && dt >= 0.95 * cap {
                if row_cut && remaining > 0.5
                    && w_feas < self.target_width * (1.0 + 1.5 * self.cfg.step_init)
                    && self.blocked.as_ref().is_none_or(|other| other.strip_width() > w_feas)
                {
                    self.blocked = Some(last_feasible);
                }
                info!("[ROW] short horizon at {w_next:.1}, {remaining:.2}s remaining, long={long_fine}");
                return None;
            }
            // A costly fine cut with many contacts can leave
            // several such cuts but less than two separator windows.
            // Give the backup a chance to fit by direct projection.
            if row_cut && remaining < 2.0 * self.cfg.sep_cap_min
                && step <= 0.3 * self.cfg.step_init
                && w_next > self.target_width * (1.0 + 8.0 * self.cfg.step_min)
                && dt > 0.90 * self.cfg.sep_cap_min
                && loss > 2.0 * self.height * (w_feas - w_next)
            {
                info!("[ROW] late fine cut blocked at {w_next:.1}, {remaining:.2}s remaining");
                return None;
            }
            // An oversized row can fail repeatedly at a single
            // minimum step. If even twenty further shifts of this
            // size would fall short, switch to the next layout. Keep
            // the full separator window for closer approaches.
            if row_cut && !fresh && step <= self.cfg.step_min
                && w_next > self.target_width * (1.0 + 20.0 * self.cfg.step_min)
                && consecutive >= 2
            {
                info!("[ROW] blocked minimum step at {w_next:.1}, {remaining:.2}s remaining");
                return None;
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
                    if self.lp_compact(sep, &lp, deadline, cut) {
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

/// Keep the workload of the most recent separation, including
/// successful calls made under a slow wall-clock allocation.
#[derive(Default)]
struct StepWork {
    iterations: Option<usize>,
    last_pace: f64,
    threshold: f32,
    minimum: usize,
    low_at: Option<usize>,
    repair: Arc<std::sync::atomic::AtomicBool>,
}

impl sparrow::util::listener::SolutionListener for StepWork {
    fn report(&mut self, _: sparrow::util::listener::ReportType, _: &SPSolution) {}
    fn report_separation_progress(&mut self, p: sparrow::util::listener::SeparationProgress) {
        if p.min_loss > 0. && p.min_loss < self.threshold {
            let since = *self.low_at.get_or_insert(p.iteration);
            if p.iteration >= since + 128 && p.iteration > self.minimum {
                self.repair.store(true, std::sync::atomic::Ordering::Relaxed);
            }
        }
    }
    fn report_separation_result(&mut self, result: sparrow::util::listener::SeparationResult) {
        self.iterations = result.success.then_some(result.iterations);
        self.last_pace = f64::from(result.elapsed_seconds) / result.iterations.max(1) as f64;
    }
}

struct Grace<'a> {
    state:&'a mut StepWork,
    cutoff:Instant,
    extra:Option<(usize,f32)>,
    strike:usize,
    finished:Arc<std::sync::atomic::AtomicBool>,
}

impl sparrow::util::listener::SolutionListener for Grace<'_> {
    fn report(&mut self, _:sparrow::util::listener::ReportType, _: &SPSolution) {}
    fn report_separation_progress(&mut self, p:sparrow::util::listener::SeparationProgress) {
        if Instant::now()<self.cutoff || p.min_loss==0. {return;}
        if p.min_loss>=5000. || p.iteration>=self.extra.get_or_insert((p.iteration,p.min_loss)).0+self.strike {
            self.finished.store(true,std::sync::atomic::Ordering::Relaxed);
        }
    }
    fn report_separation_result(&mut self, result:sparrow::util::listener::SeparationResult) {
        sparrow::util::listener::SolutionListener::report_separation_result(self.state,result);
    }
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
    if cfg.rotation != crate::Rotation::Free {
        return ExtRotation::Discrete { angles };
    }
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
        let mut written = Vec::new();
        let found = engine.greedy_fill(Instant::now() + Duration::from_secs(5), |f| {
            assert_eq!(f.sol.layout_snapshot().placed_items().len(), f.n * sheet.pieces_per_set());
            written.push(f.n);
        }).unwrap();
        assert_eq!(written, (1..=found.n).collect_vec());
        assert!(found.n > 0);
        let placed = crate::output::placed_from_solution(&sheet, engine.shift, &found.sol);
        assert_eq!(placed.len(), found.n * sheet.pieces_per_set());
        let exported = crate::output::export(&sheet, &placed, found.n, crate::Rotation::Free, |_| "{}".into());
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

    fn two_squares(cfg: EngineConfig) -> (Engine<'static>, Separator) {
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
    fn reusing_a_strip_checks_counts_dimensions_and_latest_state() {
        let (engine,mut sep)=two_squares(EngineConfig {threads:1,..Default::default()});
        let t=engine.target_width;
        let mut slot=None;
        let end=Instant::now()+std::time::Duration::from_secs(2);
        Approach::remember(&mut slot,2,&sep.prob.save(),t,20.);
        assert!(slot.is_none());
        sep.prob.change_strip_width(t+8.).unwrap();
        Approach::remember(&mut slot,2,&sep.prob.save(),t,5.);
        assert!(slot.is_none());
        Approach::remember(&mut slot,2,&sep.prob.save(),t,10.);
        let saved=slot.as_ref().unwrap();
        for turn in [false,true] {
            assert_eq!(saved.rebuild(&engine,turn,end).unwrap().layout().placed_items().len(),2);
        }
        assert!(saved.rebuild(&engine,false,Instant::now()).is_none());
        sep.prob.change_strip_width(t+4.).unwrap();
        Approach::remember(&mut slot,1,&sep.prob.save(),t,20.);
        assert_eq!(slot.as_ref().unwrap().width,t+8.);
        Approach::remember(&mut slot,2,&sep.prob.save(),t,20.);
        assert_eq!(slot.as_ref().unwrap().width,t+4.);
        slot.as_mut().unwrap().n=1;
        assert!(slot.unwrap().rebuild(&engine,false,end).is_none());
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
    fn repair_requires_a_sustained_low_residual() {
        use sparrow::util::listener::{SeparationProgress, SolutionListener};
        use std::sync::atomic::Ordering;
        let mut w = StepWork { threshold: 10., minimum: 384, ..StepWork::default() };
        let pass = |i, loss| SeparationProgress {
            strip_width: 1., density: 0., iteration: i, min_loss: loss,
        };
        w.report_separation_progress(pass(200,12.));
        w.report_separation_progress(pass(250,9.));
        w.report_separation_progress(pass(377,8.));
        assert!(!w.repair.load(Ordering::Relaxed));
        w.report_separation_progress(pass(378,8.));
        assert!(!w.repair.load(Ordering::Relaxed));
        w.report_separation_progress(pass(384,8.));
        assert!(!w.repair.load(Ordering::Relaxed));
        w.report_separation_progress(pass(385,8.));
        assert!(w.repair.load(Ordering::Relaxed));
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

#[test]
fn refill_depends_only_on_kind_order_and_exact_pressure() {
    let ids = [2,0,3];
    let original = Engine::fill_key(&ids, &[4.,2.,4.,-1.], 0.025);
    assert_eq!(original.1, ids);
    assert_eq!(original, Engine::fill_key(&ids, &[1.,200.,2.,0.], 0.025));
    assert_ne!(original, Engine::fill_key(&ids, &[3.,200.,2.,0.], 0.025));
    assert_ne!(original, Engine::fill_key(&ids, &[1.,200.,2.,0.], 0.02500001));
}
