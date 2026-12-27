use crate::eval::collision_loss::CollisionLossEvaluator;
use crate::eval::sample_eval::{SampleEval, SampleEvaluator};
use crate::quantify::tracker::CollisionTracker;
#[cfg(not(feature = "loss-cut"))]
use jagua_rs::collision_detection::hazards::collector::BasicHazardCollector as SampleHazards;
#[cfg(feature = "loss-cut")]
use super::sample_hazards::SampleHazards;
#[cfg(feature = "loss-cut")]
use jagua_rs::collision_detection::hazards::collector::HazardCollector;
use jagua_rs::collision_detection::hazards::filter::NoFilter;
use jagua_rs::collision_detection::hazards::{BasicHazardEntity, HazKey};
use jagua_rs::entities::{Item, Layout, PItemKey};
use jagua_rs::geometry::geo_traits::TransformableFrom;
use jagua_rs::geometry::geo_enums::RotationRange;
use jagua_rs::geometry::primitives::{RotationCache, SPolygon};
use jagua_rs::geometry::DTransformation;
use jagua_rs::probs::spp::entities::{ring, wrap};
use std::sync::LazyLock;

// Read once per process; keep the environment lookup outside the sample loop.
static USE_AVX: LazyLock<bool> =
    LazyLock::new(|| std::env::var("IU_C_RUST").as_deref() == Ok("1"));
static USE_ROT_CACHE: LazyLock<bool> =
    LazyLock::new(|| std::env::var("IU_C_ROT_CACHE").as_deref() == Ok("1"));

pub struct SeparationEvaluator<'a> {
    layout: &'a Layout,
    item: &'a Item,
    collector: SampleHazards,
    current_hazard: (HazKey, BasicHazardEntity),
    loss_evaluator: CollisionLossEvaluator<'a>,
    shape_buff: SPolygon,
    use_avx: bool,
    rotations: Option<RotationCache<'a>>,
    n_evals: usize,
    reach: (f32, f32),
}

impl<'a> SeparationEvaluator<'a> {
    pub fn new(
        layout: &'a Layout,
        item: &'a Item,
        current_pk: PItemKey,
        ct: &'a CollisionTracker,
    ) -> Self {
        let current_entity = BasicHazardEntity::from((current_pk, &layout.placed_items()[current_pk]));
        let current_haz_key = layout
            .cde()
            .haz_key(&current_entity)
            .expect("placed item should be registered in the CDE");
        let current_hazard = (current_haz_key, current_entity);

        Self {
            layout,
            item,
            collector: SampleHazards::with_capacity(layout.placed_items().len() + 1),
            current_hazard,
            loss_evaluator: CollisionLossEvaluator::new(layout, ct, current_pk),
            shape_buff: item.shape_cd().as_ref().clone(),
            use_avx: *USE_AVX,
            rotations: (*USE_ROT_CACHE && item.allowed_orientations().rotations() != &RotationRange::Continuous)
                .then(|| RotationCache::new(item.shape_cd())),
            n_evals: 0,
            reach: if ring() { reach(layout) } else { (0., 0.) },
        }
    }

    /// Select either branch explicitly for fixed-work differential tests.
    #[doc(hidden)]
    pub fn with_vertex_avx(mut self, enabled: bool) -> Self {
        self.use_avx = enabled;
        self
    }

    #[doc(hidden)]
    pub fn with_rotation_cache(mut self, enabled: bool) -> Self {
        self.rotations = enabled.then(|| RotationCache::new(self.item.shape_cd()));
        self
    }
}

/// Horizontal extent of all placed representatives.
pub fn reach(l: &Layout) -> (f32, f32) {
    l.placed_items()
        .values()
        .map(|p| p.shape().bbox())
        .fold((f32::INFINITY, f32::NEG_INFINITY), |a, b| {
            (a.0.min(b.x_min), a.1.max(b.x_max))
        })
}

impl<'a> SeparationEvaluator<'a> {
    fn on_ring(&mut self, dt: DTransformation, upper_bound: Option<SampleEval>) -> SampleEval {
        let cde = self.layout.cde();
        let period = self.layout.container().outer_cd().bbox().x_max / 4.;
        let dt = wrap(self.item, dt, period);
        let (x, y) = dt.translation();
        let bound = match upper_bound {
            Some(SampleEval::Collision { loss }) => loss,
            Some(SampleEval::Clear { .. }) => 0.0,
            _ => f32::INFINITY,
        };
        let mut hit = false;
        for k in [0f32, 1., -1.] {
            let pose = DTransformation::new(dt.rotation(), (x + k * period, y)).with_reflection(dt.reflected);
            let shape = self
                .shape_buff
                .transform_from(self.item.shape_cd().as_ref(), &pose.compose());
            if k == 0. {
                self.loss_evaluator.reload(bound, shape);
            } else if shape.bbox().x_max <= self.reach.0 || shape.bbox().x_min >= self.reach.1 {
                continue;
            }
            self.collector.clear();
            // Own images move along: never a hazard while period >= every piece width.
            self.collector
                .insert(self.current_hazard.0, self.current_hazard.1);
            let skip = self.collector.len();
            // The y-walls are charged once, by the representative.
            let mut stop = |h| match h {
                BasicHazardEntity::Exterior if k != 0. => false,
                _ => self.loss_evaluator.add(h, shape),
            };
            if cde.collect_surrogate_collisions_until(shape, &NoFilter, &mut self.collector, &mut stop)
                || cde.collect_poly_collisions_until(shape, &NoFilter, &mut self.collector, &mut stop)
            {
                return SampleEval::Invalid;
            }
            hit |= self.collector.len() != skip;
        }
        if hit {
            SampleEval::Collision {
                loss: self.loss_evaluator.loss(),
            }
        } else {
            SampleEval::Clear { loss: 0.0 }
        }
    }
}

impl<'a> SampleEvaluator for SeparationEvaluator<'a> {
    /// Evaluates a transformation. An upper bound can be provided to early terminate the process.
    /// Algorithm 7 from https://doi.org/10.48550/arXiv.2509.13329
    fn evaluate_sample(&mut self, dt: DTransformation, upper_bound: Option<SampleEval>) -> SampleEval {
        self.n_evals += 1;
        if ring() { return self.on_ring(dt, upper_bound); }
        let cde = self.layout.cde();

        // Calculate an upper bound of quantification, above which samples are guaranteed to be rejected (because they are dominated by previous ones).
        let loss_bound = match upper_bound {
            Some(SampleEval::Collision { loss }) => loss,
            Some(SampleEval::Clear { .. }) => 0.0,
            _ => f32::INFINITY,
        };
        let shape = &mut self.shape_buff;
        if !self.rotations.as_mut().is_some_and(|cache| cache.try_transform(shape, dt)) {
            let reference = self.item.shape_cd().as_ref();
            let t = dt.compose();
            if self.use_avx {
                shape.transform_from_avx(reference, &t);
            } else {
                shape.transform_from(reference, &t);
            }
        }
        self.collector.clear();
        // Mark the moving item's existing hazard as already collected so traversal skips it.
        self.collector.insert(self.current_hazard.0, self.current_hazard.1);
        let n_ignored_hazards = self.collector.len();
        self.loss_evaluator.reload(loss_bound, shape);

        let mut should_stop = |hazard| self.loss_evaluator.add(hazard, shape);
        let stopped_during_surrogate_check = cde.collect_surrogate_collisions_until(
            shape,
            &NoFilter,
            &mut self.collector,
            &mut should_stop,
        );

        match stopped_during_surrogate_check {
            true => SampleEval::Invalid,
            false => {
                let stopped_during_precise_check = cde.collect_poly_collisions_until(
                    shape,
                    &NoFilter,
                    &mut self.collector,
                    &mut should_stop,
                );

                match stopped_during_precise_check {
                    true => SampleEval::Invalid,
                    false if self.collector.len() == n_ignored_hazards => {
                        SampleEval::Clear { loss: 0.0 }
                    }
                    false => SampleEval::Collision {
                        loss: self.loss_evaluator.loss(),
                    },
                }
            }
        }
    }

    fn n_evals(&self) -> usize {
        self.n_evals
    }
}
