use crate::consts::{GLS_WEIGHT_DECAY, GLS_WEIGHT_MAX, GLS_WEIGHT_MAX_INC_RATIO, GLS_WEIGHT_MIN_INC_RATIO};
use crate::quantify::pair_matrix::PairMatrix;
use crate::quantify::{quantify_collision_poly_container, quantify_collision_poly_poly};
use crate::util::assertions::tracker_matches_layout;
use jagua_rs::collision_detection::hazards::collector::{BasicHazardCollector, HazardCollector};
use jagua_rs::collision_detection::hazards::BasicHazardEntity;
use jagua_rs::collision_detection::hazards::filter::NoFilter;
use jagua_rs::entities::{Layout, PItemKey};
use ordered_float::Float;
use slotmap::SecondaryMap;

/// Tracker of both collisions between pair of items and collisions with the container.
/// It also stores the weights for every pair of hazards and is used as a cache for collisions.
#[derive(Debug, Clone)]
pub struct CollisionTracker {
    pub size: usize,
    pub pk_idx_map: SecondaryMap<PItemKey, usize>,
    pub pair_collisions: PairMatrix,
    pub container_collisions: Vec<CTEntry>,
}

pub type CTSnapshot = CollisionTracker;

impl CollisionTracker {
    #[cfg(feature = "loss-cut")]
    pub(crate) fn copy_from_tracker(&mut self, source: &Self) {
        self.size = source.size;
        self.pair_collisions.size = source.pair_collisions.size;
        self.pair_collisions.data.clone_from(&source.pair_collisions.data);
        self.container_collisions.clone_from(&source.container_collisions);
        self.pk_idx_map.clone_from(&source.pk_idx_map);
    }

    #[cfg(feature = "loss-cut")]
    pub(crate) fn colliding_keys(&self, layout: &Layout) -> Vec<PItemKey> {
        // Tracker entries are zero or strictly positive. The stock row sum
        // is positive iff its wall entry or any incident pair is positive.
        let mut active: Vec<_> = self.container_collisions.iter().map(|e| e.loss > 0.0).collect();
        #[cfg(feature = "speed2")]
        {
            let mut row = 0;
            let mut row_start = 0;
            for (offset, page) in self.pair_collisions.data.allocated() {
                for (k, entry) in page.iter().enumerate().filter(|(_, e)| e.loss > 0.) {
                    let flat = offset + k;
                    while flat >= row_start + self.size - row {
                        row_start += self.size - row;
                        row += 1;
                    }
                    active[row] = true;
                    active[row + flat - row_start] = true;
                    debug_assert!(entry.loss > 0.);
                }
            }
        }
        #[cfg(not(feature = "speed2"))]
        {
        let mut entries = self.pair_collisions.data.as_slice();
        for i in 0..self.size {
            let (row, rest) = entries.split_at(self.size - i);
            entries = rest;
            for (j, entry) in row.iter().enumerate() {
                if entry.loss > 0.0 {
                    active[i] = true;
                    active[i + j] = true;
                }
            }
        }
        }
        // The shuffle must see exactly the same key order as the restored workers.
        layout.placed_items().keys().filter(|&pk| active[self.pk_idx_map[pk]]).collect()
    }

    pub fn new(l: &Layout) -> Self {
        let mut ot = Self::empty(l);

        // Recompute the loss for all items
        l.placed_items().keys().for_each(|pk| {
            ot.recompute_loss_for_item(pk, l)
        });

        debug_assert!(tracker_matches_layout(&ot, l));

        ot
    }

    fn empty(l: &Layout) -> Self {
        let size = l.placed_items().len();

        // Create the tracker
        Self {
            size,
            pk_idx_map: l.placed_items().keys().enumerate()
                .map(|(i, pk)| (pk, i))
                .collect(),
            pair_collisions: PairMatrix::new(size),
            container_collisions: vec![CTEntry { weight: 1.0, loss: 0.0 }; size],
        }
    }

    /// Fresh restart weights, retaining contacts detected from either direction.
    pub(crate) fn for_pool(l: &Layout, stop: &dyn Fn() -> bool) -> Option<Self> {
        let mut ct = Self::empty(l);
        ct.rebuild_losses(l, stop).then_some(ct)
    }

    fn recompute_loss_for_item(&mut self, pk: PItemKey, l: &Layout) {
        let idx = self.pk_idx_map[pk];
        // Reset all current loss values for the item
        for i in 0..self.size {
            #[cfg(feature = "speed2")]
            if self.pair_collisions[(idx, i)].loss == 0. { continue; }
            self.pair_collisions[(idx, i)].loss = 0.0;
        }
        self.container_collisions[idx].loss = 0.0;
        self.record_detected_losses(pk, l);
    }

    // A move records both neighbouring images from the moving piece's side.
    // Recompute each direction, allowing the same one-sided contacts as on open strips.
    pub(crate) fn ring_losses_match(&self, l: &Layout) -> bool {
        let mut fresh = Self::empty(l);
        let mut matched = vec![false; self.size * self.size];
        for pk in l.placed_items().keys() {
            fresh.recompute_loss_for_item(pk, l);
            if self.get_container_loss(pk) != fresh.get_container_loss(pk) {
                return false;
            }
            for other in l.placed_items().keys() {
                let (i, j) = (self.pk_idx_map[pk], self.pk_idx_map[other]);
                let stored = self.get_pair_loss(pk, other);
                let loss = fresh.get_pair_loss(pk, other);
                if float_cmp::approx_eq!(f32, stored, loss, epsilon = 0.1 * stored) {
                    matched[i * self.size + j] = true;
                    matched[j * self.size + i] = true;
                }
            }
        }
        matched.into_iter().all(|yes| yes)
    }

    fn record_on_ring(&mut self, pk: PItemKey, l: &Layout) {
        let idx = self.pk_idx_map[pk];
        let pi = &l.placed_items()[pk];
        let period = l.container().outer_cd().bbox().x_max / 4.;
        let reach = crate::eval::sep_evaluator::reach(l);
        let (x, y) = pi.d_transf().translation();
        let mut found: Vec<(usize, f32)> = vec![];
        for k in [0f32, 1., -1.] {
            let dt = jagua_rs::geometry::DTransformation::new(pi.d_transf().rotation(), (x + k * period, y));
            let image = jagua_rs::entities::PlacedItem::new(pi.item(), dt);
            let shape = image.shape();
            if k != 0. && (shape.bbox().x_max <= reach.0 || shape.bbox().x_min >= reach.1) {
                continue;
            }
            let mut collector = BasicHazardCollector::with_capacity(l.placed_items().len() + 1);
            l.cde().collect_poly_collisions(shape, &NoFilter, &mut collector);
            for (_, haz) in collector.iter() {
                match haz {
                    BasicHazardEntity::PlacedItem { pk: other, .. } if *other == pk => {}
                    BasicHazardEntity::PlacedItem { pk: other, .. } => {
                        let loss = quantify_collision_poly_poly(shape, l.placed_items()[*other].shape());
                        let o = self.pk_idx_map[*other];
                        match found.iter_mut().find(|f| f.0 == o) {
                            Some(f) => f.1 += loss,
                            None => found.push((o, loss)),
                        }
                    }
                    BasicHazardEntity::Exterior => {
                        if k == 0. {
                            self.container_collisions[idx].loss =
                                quantify_collision_poly_container(shape, l.container().outer_cd().bbox());
                        }
                    }
                    _ => unimplemented!("unsupported hazard entity"),
                }
            }
        }
        for (o, loss) in found {
            let entry = &mut self.pair_collisions[(idx, o)];
            entry.loss = entry.loss.max(loss);
        }
    }

    fn record_detected_losses(&mut self, pk: PItemKey, l: &Layout) {
        if jagua_rs::probs::spp::entities::ring() { return self.record_on_ring(pk, l); }
        let idx = self.pk_idx_map[pk];
        let pi = &l.placed_items()[pk];
        let shape = pi.shape();
        // Compute which hazards are currently colliding with the item
        let mut collector = BasicHazardCollector::with_capacity(l.placed_items().len() + 1);
        l.cde().collect_poly_collisions(shape, &NoFilter, &mut collector);
        // Remove the item itself from the detector
        collector.remove_by_entity(&BasicHazardEntity::from((pk, pi)));

        // For each colliding hazard, quantify the collision and store it in the tracker
        for (_, haz) in collector.iter() {
            match haz {
                BasicHazardEntity::PlacedItem { pk: other_pk, .. } => {
                    let shape_other = l.placed_items()[*other_pk].shape();
                    let idx_other = self.pk_idx_map[*other_pk];

                    let loss = quantify_collision_poly_poly(shape, shape_other);
                    assert!(loss > 0.0, "loss for a collision should be > 0.0");
                    let entry = &mut self.pair_collisions[(idx, idx_other)];
                    entry.loss = entry.loss.max(loss);
                }
                BasicHazardEntity::Exterior => {
                    let loss = quantify_collision_poly_container(shape, l.container().outer_cd().bbox());
                    assert!(loss > 0.0, "loss for a collision should be > 0.0");
                    self.container_collisions[idx].loss = loss;
                }
                _ => unimplemented!("unsupported hazard entity"),
            }
        }
    }

    /// The caller has updated the key-to-row map after changing poses. Keep the
    /// original row identities (including duplicate item types) and all GLS weights.
    /// A false return leaves a partial tracker. The caller must restore the parent.
    pub(crate) fn rebuild_losses(&mut self, layout: &Layout, stop: &dyn Fn() -> bool) -> bool {
        // A near-tangent or containment contact can be detected from just one
        // end. Clear once and keep the union (and larger directional loss),
        // just as the fusion catalog does for mobile pairs.
        #[cfg(feature = "speed2")]
        let chunks = self.pair_collisions.data.pages_mut();
        #[cfg(not(feature = "speed2"))]
        let chunks = self.pair_collisions.data.chunks_mut(4096);
        for chunk in chunks {
            if stop() {
                return false;
            }
            for entry in chunk {
                entry.loss = 0.;
            }
        }
        for entry in &mut self.container_collisions {
            entry.loss = 0.;
        }
        for pk in layout.placed_items().keys() {
            if stop() {
                return false;
            }
            self.record_detected_losses(pk, layout);
        }
        debug_assert!(tracker_matches_layout(self, layout));
        true
    }

    pub fn restore_but_keep_weights(&mut self, cts: &CTSnapshot, layout: &Layout) {
        //Copy the loss and keys, but keep the weights
        self.pk_idx_map = cts.pk_idx_map.clone();
        #[cfg(feature = "speed2")]
        self.pair_collisions.data.restore_losses(&cts.pair_collisions.data);
        #[cfg(not(feature = "speed2"))]
        self.pair_collisions.data.iter_mut()
            .zip(cts.pair_collisions.data.iter())
            .for_each(|(a, b)| a.loss = b.loss);
        self.container_collisions.iter_mut()
            .zip(cts.container_collisions.iter())
            .for_each(|(a, b)| a.loss = b.loss);
        debug_assert!(tracker_matches_layout(self, layout));
    }

    pub fn save(&self) -> CTSnapshot {
        self.clone()
    }

    pub fn register_item_move(&mut self, l: &Layout, old_pk: PItemKey, new_pk: PItemKey) {
        //swap the keys in the pk_idx_map
        let idx = self.pk_idx_map.remove(old_pk).unwrap();
        self.pk_idx_map.insert(new_pk, idx);

        self.recompute_loss_for_item(new_pk, l);

        debug_assert!(tracker_matches_layout(self, l));
    }


    /// Algorithm 8 from https://doi.org/10.48550/arXiv.2509.13329
    pub fn update_weights(&mut self) {
        // Find the maximum loss across all entries
        let max_loss = self.pair_collisions.entries()
            .chain(self.container_collisions.iter())
            .map(|e| e.loss)
            .fold(0.0, |a, b| a.max(b));

        // Go over all entries (pairs) and modify their weights.
        #[cfg(feature = "speed2")]
        let pairs = self.pair_collisions.data.pages_mut().flatten();
        #[cfg(not(feature = "speed2"))]
        let pairs = self.pair_collisions.data.iter_mut();
        for e in pairs.chain(self.container_collisions.iter_mut()) {
            let multiplier = match e.loss == 0.0 {
                true => {
                    // No collision at the moment, slowly decay the weight back to 1.0
                    GLS_WEIGHT_DECAY
                },
                false => {
                    // Collision detected, increase the weight based on 'how bad' the collision is relative to the worst collision
                    GLS_WEIGHT_MIN_INC_RATIO + (GLS_WEIGHT_MAX_INC_RATIO - GLS_WEIGHT_MIN_INC_RATIO) * (e.loss / max_loss)
                },
            };
            e.weight = (e.weight * multiplier).clamp(1.0, GLS_WEIGHT_MAX);
            debug_assert!(e.weight.is_finite());
        }
        #[cfg(feature = "speed2")]
        self.pair_collisions.data.prune();
    }

    pub fn get_pair_weight(&self, pk1: PItemKey, pk2: PItemKey) -> f32 {
        let (idx1, idx2) = (self.pk_idx_map[pk1], self.pk_idx_map[pk2]);
        self.pair_collisions[(idx1, idx2)].weight
    }

    pub fn get_container_weight(&self, pk: PItemKey) -> f32 {
        let idx = self.pk_idx_map[pk];
        self.container_collisions[idx].weight
    }

    /// Algorithm 1 from https://doi.org/10.48550/arXiv.2509.13329
    /// Evaluations between item pairs are stored in this data-structure for quick and easy retrieval.
    pub fn get_pair_loss(&self, pk1: PItemKey, pk2: PItemKey) -> f32 {
        let (idx1, idx2) = (self.pk_idx_map[pk1], self.pk_idx_map[pk2]);
        self.pair_collisions[(idx1, idx2)].loss
    }

    pub fn get_container_loss(&self, pk: PItemKey) -> f32 {
        let idx = self.pk_idx_map[pk];
        self.container_collisions[idx].loss
    }

    pub fn get_loss(&self, pk: PItemKey) -> f32 {
        let idx = self.pk_idx_map[pk];

        let pair_loss = (0..self.size)
            .map(|i| self.pair_collisions[(idx, i)].loss)
            .sum::<f32>();

        self.container_collisions[idx].loss + pair_loss
    }

    pub fn get_weighted_loss(&self, pk: PItemKey) -> f32 {
        let idx = self.pk_idx_map[pk];

        let w_pair_loss = (0..self.size)
            .map(|i| self.pair_collisions[(idx, i)].weighted_loss())
            .sum::<f32>();

        self.container_collisions[idx].weighted_loss() + w_pair_loss
    }

    pub fn get_total_loss(&self) -> f32 {
        let cont_o = self.container_collisions.iter().map(|e| e.loss).sum::<f32>();

        let pair_o = self.pair_collisions.entries()
            .map(|e| e.loss)
            .sum::<f32>();

        cont_o + pair_o
    }

    pub fn get_total_weighted_loss(&self) -> f32 {
        let cont_w_o = self.container_collisions.iter()
            .map(|e| e.weighted_loss())
            .sum::<f32>();

        let pair_w_o = self.pair_collisions.entries()
            .map(|e| e.weighted_loss())
            .sum::<f32>();

        cont_w_o + pair_w_o
    }

    /// Keep v24's f32 score for parent selection. Also sum the same entries in
    /// f64 so a large early penalty cannot round away many small later ones.
    pub(crate) fn fusion_weighted_losses(&self) -> (f32, f64) {
        fn totals<'a>(entries: impl Iterator<Item = &'a CTEntry>) -> (f32, f64) {
            entries.fold((0.0_f32, 0.0_f64), |(legacy, precise), e| {
                (legacy + e.weighted_loss(), precise + f64::from(e.weight) * f64::from(e.loss))
            })
        }
        let (walls, precise_walls) = totals(self.container_collisions.iter());
        let (pairs, precise_pairs) = totals(self.pair_collisions.entries());
        (walls + pairs, precise_walls + precise_pairs)
    }
}

#[derive(Debug, Clone, Copy)]
pub struct CTEntry {
    pub loss: f32,
    pub weight: f32,
}

impl CTEntry {
    pub fn weighted_loss(&self) -> f32 {
        self.weight * self.loss
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::config::DEFAULT_SPARROW_CONFIG;
    use jagua_rs::geometry::DTransformation;
    use jagua_rs::io::import::Importer;
    use jagua_rs::probs::spp::entities::{SPPlacement, SPProblem};
    use jagua_rs::probs::spp::io::import_instance;
    use serde_json::json;

    #[test]
    #[ignore = "large release-only fixture with a 95 MiB triangular tracker"]
    fn rebuild_five_thousand_copies_preserves_the_single_live_pair() {
        let n = 5000;
        let input = serde_json::from_value(json!({
            "name":"large grid", "strip_height":1500,
            "items":[{"id":0,"demand":n,
                "orientation":{"rotation":{"mode":"discrete","angles":[0]}},
                "shape":{"type":"rectangle","data":{"x_min":0,"y_min":0,"width":10,"height":10}}}]
        })).unwrap();
        let importer = Importer::new(DEFAULT_SPARROW_CONFIG.cde_config, None, None);
        let mut prob = SPProblem::new(import_instance(&importer, &input).unwrap()).unwrap();
        prob.change_strip_width(6000.).unwrap();
        let b = prob.instance().item(0).shape_cd().bbox();
        let mut map = SecondaryMap::new();
        for row in 0..n {
            let slot = row.min(n - 2);
            let x = 2. + (slot % 400) as f32 * 12. + usize::from(row == n - 1) as f32;
            let y = 2. + (slot / 400) as f32 * 12.;
            let pk = prob.place_item(SPPlacement { item_idx: 0,
                d_transf: DTransformation::new(0., (x - b.x_min, y - b.y_min)) });
            map.insert(pk, row);
        }
        let mut tracker = CollisionTracker {
            size: n, pk_idx_map: map, pair_collisions: PairMatrix::new(n),
            container_collisions: vec![CTEntry { weight: 1., loss: 0. }; n],
        };
        let live = (n - 2, n - 1);
        tracker.pair_collisions[live].weight = 7.;
        tracker.pair_collisions[(0, 1)].loss = 42.;
        assert!(tracker.rebuild_losses(prob.layout(), &|| false));
        assert_eq!(tracker.pair_collisions.data.len(), 12_502_500);
        assert_eq!(tracker.pair_collisions.data.iter().filter(|e| e.loss > 0.).count(), 1);
        assert!(tracker.pair_collisions[live].loss > 0.);
        assert_eq!(tracker.pair_collisions[live].weight, 7.);
        assert!(tracker.container_collisions.iter().all(|e| e.loss == 0.));
    }

    #[test]
    fn fusion_rebuild_keeps_one_way_containment_with_other_positive_loss() {
        // The L is strictly inside the square. Their bounds agree within four
        // f32 ulps, so both queries treat their target's box as the outer one.
        // The square contains the L's interior point; the reverse is false.
        let span = 100.0 - 1.0 / 2048.0;
        let shapes = [
            json!({"type":"simple_polygon","data":[[0,0],[span,0],[span,10],[10,10],[10,span],[0,span]]}),
            json!({"type":"rectangle","data":{"x_min":0,"y_min":0,"width":100,"height":100}}),
        ];
        let items: Vec<_> = shapes.into_iter().enumerate().map(|(id, shape)| {
            json!({"id":id,"demand":2,"shape":shape,"orientation":{"rotation":{"mode":"discrete","angles":[0]}}})
        }).collect();
        let input = serde_json::from_value(json!({
            "name":"near-equal bounds", "strip_height":1500, "items":items
        })).unwrap();
        let importer = Importer::new(DEFAULT_SPARROW_CONFIG.cde_config, None, None);
        let mut problem = SPProblem::new(import_instance(&importer, &input).unwrap()).unwrap();
        problem.change_strip_width(6000.).unwrap();
        let mut place = |id, x, y| {
            let b = problem.instance().item(id).shape_cd().bbox();
            problem.place_item(SPPlacement {
                item_idx: id,
                d_transf: DTransformation::new(0., (x - b.x_min, y - b.y_min)),
            })
        };
        let inset = 1.0 / 4096.0;
        let inner = place(0, 1200. + inset, 1200. + inset);
        let outer = place(1, 1200., 1200.);
        let wall = place(1, -15., 400.);
        let layout = problem.layout();
        let detects = |pk, other| {
            let mut hits = BasicHazardCollector::new();
            layout.cde().collect_poly_collisions(layout.placed_items()[pk].shape(), &NoFilter, &mut hits);
            hits.contains_entity(&BasicHazardEntity::from((other, &layout.placed_items()[other])))
        };
        assert!(detects(inner, outer));
        assert!(!detects(outer, inner), "inner {:?}, outer {:?}", layout.placed_items()[inner].shape().vertices(), layout.placed_items()[outer].shape().vertices());
        let mut ct = CollisionTracker::new(layout);
        let rows = (ct.pk_idx_map[inner], ct.pk_idx_map[outer]);
        ct.pair_collisions[rows].weight = 7.;
        assert!(ct.rebuild_losses(layout, &|| false));
        assert!(ct.get_container_loss(wall) > 0.);
        assert!(ct.get_pair_loss(inner, outer) > 0.);
        assert_eq!(ct.pair_collisions[rows].weight, 7.);
    }
}
