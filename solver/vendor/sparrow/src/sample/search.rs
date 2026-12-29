use crate::consts::{PRE_REFINE_CD_R_STEPS, PRE_REFINE_CD_TL_RATIOS, SND_REFINE_CD_R_STEPS, SND_REFINE_CD_TL_RATIOS, UNIQUE_SAMPLE_THRESHOLD};
use crate::eval::sample_eval::{SampleEval, SampleEvaluator};
use crate::sample::best_samples::BestSamples;
use crate::sample::coord_descent::{refine_coord_desc, CDConfig};
use crate::sample::uniform_sampler::UniformBBoxSampler;
use jagua_rs::entities::{Item, Layout, PItemKey};
use jagua_rs::geometry::geo_enums::RotationRange;
use jagua_rs::geometry::DTransformation;
use log::debug;
use rand::Rng;
use jagua_rs::geometry::primitives::Rect;
use std::cell::RefCell;
use std::collections::VecDeque;
use std::sync::atomic::{AtomicBool, Ordering};

static VACANCIES: AtomicBool = AtomicBool::new(false);

/// B911 runs a single strip per process and reuses vacated boxes across its workers' moves.
pub fn enable_vacancies() {
    VACANCIES.store(true, Ordering::Relaxed);
}

#[derive(Debug, Clone, Copy)]
pub struct SampleConfig {
    pub n_container_samples: usize,
    pub n_focussed_samples: usize,
    pub n_coord_descents: usize,
}

/// Algorithm 6 and Figure 7 from https://doi.org/10.48550/arXiv.2509.13329
pub fn search_placement(l: &Layout, item: &Item, ref_pk: Option<PItemKey>, mut evaluator: impl SampleEvaluator, sample_config: SampleConfig, rng: &mut impl Rng) -> (Option<(DTransformation, SampleEval)>, usize) {
    let item_min_dim = f32::min(item.shape_cd().bbox().width(), item.shape_cd().bbox().height());

    let mut best_samples = BestSamples::new(sample_config.n_coord_descents, item_min_dim * UNIQUE_SAMPLE_THRESHOLD);

    //Create the two uniform samplers, one focussed around the reference placement, one for the whole container
    let focussed_sampler = match ref_pk {
        Some(ref_pk) => {
            //Add the current placement (and evaluation) as a candidate
            let dt = l.placed_items()[ref_pk].d_transf();
            let eval = evaluator.evaluate_sample(dt, Some(best_samples.upper_bound()));

            debug!("[S] Starting from: {:?}", (dt, eval));
            best_samples.report(dt, eval);

            //Create a uniform sampler focussed around the current placement
            let pi_bbox = l.placed_items()[ref_pk].shape().bbox();
            UniformBBoxSampler::new(pi_bbox, item, l.container().outer_cd().bbox())
        }
        None => None,
    };
    let ext = l.container().outer_cd().bbox();
    let periodic = jagua_rs::probs::spp::entities::ring();
    let cell = if periodic { Rect { x_min: 0., x_max: ext.x_max / 4., ..ext } } else { ext };
    let container_sampler = UniformBBoxSampler::new(cell, item, ext);

    //Perform the focussed sampling
    if let Some(focussed_sampler) = focussed_sampler {
        for _ in 0..sample_config.n_focussed_samples {
            let dt = focussed_sampler.sample(rng);
            let eval = evaluator.evaluate_sample(dt, Some(best_samples.upper_bound()));
            best_samples.report(dt, eval);
        }
    }

    let use_vacancies = periodic || VACANCIES.load(Ordering::Relaxed);
    let hints = if use_vacancies {
        ref_pk.map(|id| vacate_samples(l, item, id)).unwrap_or_default()
    } else {
        Vec::new()
    };
    for &dt in &hints {
        let eval = evaluator.evaluate_sample(dt, Some(best_samples.upper_bound()));
        best_samples.report(dt, eval);
    }
    //Perform the container-wide sampling
    if let Some(container_sampler) = container_sampler {
        for i in 0..sample_config.n_container_samples {
            let dt = container_sampler.sample(rng);
            // Keep subsequent random draws stable when a vacancy replaces a sample.
            if i < hints.len() {
                continue;
            }
            let eval = evaluator.evaluate_sample(dt, Some(best_samples.upper_bound()));
            best_samples.report(dt, eval);
        }
    }

    //Refine some of the best random samples to a local minimum in two steps:

    //1. Do a first refinement of all 'best samples' using coordinate descent
    for start in best_samples.samples.clone() {
        let descended = refine_coord_desc(start, &mut evaluator, prerefine_cd_config(item), rng);
        best_samples.report(descended.0, descended.1);
    }


    //2. Take the best one and do an even finer coordinate descent refinement
    let final_sample = best_samples.best().map(|s|
        refine_coord_desc(s, &mut evaluator, final_refine_cd_config(item), rng)
    );

    if let (true, Some(pk), Some((answer, _))) = (use_vacancies, ref_pk, final_sample) {
        let obj = &l.placed_items()[pk];
        vac_save(obj.shape().bbox(), obj.d_transf(), answer);
    }
    debug!("[S] {} samples evaluated, final: {:?}",evaluator.n_evals(),final_sample);
    (final_sample, evaluator.n_evals())
}

fn prerefine_cd_config(item: &Item) -> CDConfig {
    let item_min_dim = f32::min(item.shape_cd().bbox().width(), item.shape_cd().bbox().height());
    let wiggle = item.allowed_orientations().rotations() == &RotationRange::Continuous;
    CDConfig {
        t_step_init: item_min_dim * PRE_REFINE_CD_TL_RATIOS.0,
        t_step_limit: item_min_dim * PRE_REFINE_CD_TL_RATIOS.1,
        r_step_init: PRE_REFINE_CD_R_STEPS.0,
        r_step_limit: PRE_REFINE_CD_R_STEPS.1,
        wiggle,
    }
}

fn final_refine_cd_config(item: &Item) -> CDConfig {
    let item_min_dim = f32::min(item.shape_cd().bbox().width(), item.shape_cd().bbox().height());
    let wiggle = item.allowed_orientations().rotations() == &RotationRange::Continuous;
    CDConfig {
        t_step_init: item_min_dim * SND_REFINE_CD_TL_RATIOS.0,
        t_step_limit: item_min_dim * SND_REFINE_CD_TL_RATIOS.1,
        r_step_init: SND_REFINE_CD_R_STEPS.0,
        r_step_limit: SND_REFINE_CD_R_STEPS.1,
        wiggle
    }
}

// Vacated bounding boxes are *proposals*. They can be distorted by a strip
// change or rollback. Evaluation always uses the current polygon and tracker.
thread_local! { static VACANT: RefCell<VecDeque<Rect>> = RefCell::new(VecDeque::with_capacity(36)); }
fn vac_save(box0: Rect, start: DTransformation, answer: DTransformation) {
    let (x0, y0) = start.translation();
    let (x1, y1) = answer.translation();
    let d2 = (x1 - x0).powi(2) + (y1 - y0).powi(2);
    if d2 < 0.18 * box0.width().min(box0.height()).powi(2) {
        return;
    }
    VACANT.with(|hist| {
        let mut h = hist.borrow_mut();
        if h.len() >= 36 {
            h.pop_back();
        }
        h.push_front(box0);
    });
}
fn vacate_samples(l: &Layout, item: &Item, pk: PItemKey) -> Vec<DTransformation> {
    use crate::sample::uniform_sampler::allowed_poses;
    let current = l.placed_items()[pk].shape().bbox();
    let x = current.centroid().0;
    let y = current.centroid().1;
    let w = current.width();
    let h = current.height();
    if w <= 0. || h <= 0. {
        return Vec::new();
    }
    let mut slots: Vec<(f32, f32, f32)> = Vec::with_capacity(16);
    VACANT.with(|hist| {
        for (age, r) in hist.borrow().iter().enumerate() {
            let x1 = r.centroid().0;
            let y1 = r.centroid().1;
            if (x1 - x).abs() < 0.22 * w && (y1 - y).abs() < 0.22 * h {
                continue;
            }
            let rx = r.width() / w;
            let ry = r.height() / h;
            if rx < 0.48 || ry < 0.48 || rx > 2.8 || ry > 2.8 {
                continue;
            }
            let err = (rx - 1.).abs() + (ry - 1.).abs() + 0.024 * age as f32;
            if slots
                .iter()
                .any(|&(_, x0, y0)| (x1 - x0).abs() < 0.15 * w && (y1 - y0).abs() < 0.15 * h)
            {
                continue;
            }
            slots.push((err, x1, y1));
        }
    });
    if slots.is_empty() {
        return Vec::new();
    }
    slots.sort_unstable_by(|a, b| a.0.total_cmp(&b.0));
    let ext = l.container().outer_cd().bbox();
    let center = item.shape_cd().bbox().centroid();
    let poses = allowed_poses(item)
        .filter(|(flip, a)| !*flip && (*a == 0. || a.abs() == std::f32::consts::PI))
        .map(|(_, a)| a)
        .collect::<Vec<_>>();
    let mut ans = Vec::with_capacity(8);
    for (_, x1, y1) in slots.iter().take(4) {
        let bx = x1.max(ext.x_min + w * 0.5).min(ext.x_max - w * 0.5);
        let by = y1.max(ext.y_min + h * 0.5).min(ext.y_max - h * 0.5);
        for &a in poses.iter() {
            let sign = if a == 0. { 1. } else { -1. };
            ans.push(DTransformation::new(
                a,
                (bx - sign * center.0, by - sign * center.1),
            ));
        }
    }
    ans
}
