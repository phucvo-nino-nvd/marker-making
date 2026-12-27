//! Recombine the poses already sampled by sibling separator workers.
use super::separator::{FusionMode, Separator};
use super::worker::SeparatorWorker;
use crate::quantify::quantify_collision_poly_poly;
use crate::quantify::tracker::CollisionTracker;
use jagua_rs::Instant;
use jagua_rs::collision_detection::hazards::BasicHazardEntity;
use jagua_rs::collision_detection::hazards::collector::BasicHazardCollector;
use jagua_rs::collision_detection::hazards::filter::NoFilter;
use jagua_rs::entities::PItemKey;
use jagua_rs::geometry::geo_traits::CollidesWith;
use jagua_rs::geometry::primitives::Rect;
use jagua_rs::probs::spp::entities::SPSolution;
use ordered_float::OrderedFloat;
use slotmap::Key;
use std::collections::BTreeMap;
use std::mem::size_of;
use std::ops::Range;

struct Variable {
    row: usize,
    /// Worker holding each distinct pose.
    sources: Vec<usize>,
    /// Pose label of each worker, including duplicate poses.
    labels: Vec<usize>,
    unary: Vec<f32>,
}

struct Edge {
    i: usize,
    j: usize,
    columns: usize,
    costs: Vec<f32>,
}

impl Edge {
    fn cost(&self, labels: &[usize]) -> f64 {
        self.costs[labels[self.i] * self.columns + labels[self.j]] as f64
    }
}

struct Catalog {
    vars: Vec<Variable>,
    edges: Vec<Edge>,
    incident: Vec<Vec<usize>>,
}

// The release panel peaked at 78,304 retained bytes. Allow 32 MiB for rarer
// states while staying below the absolute 192 MiB catalog ceiling.
const CATALOG_BYTE_LIMIT: usize = 33_554_432;
const _: () = assert!(CATALOG_BYTE_LIMIT <= 192 * 1024 * 1024);

#[derive(Debug)]
enum SkipCatalog {
    Deadline,
    Memory { bytes: usize },
}

// Each unordered edge owns one Edge and two incident lists gain one index.
// A nonempty Vec<usize> on this target uses at most four slots per pushed
// index (minimum allocation of four, then doubling). Count the two lists.
const EDGE_BYTES: usize = size_of::<Edge>() + 8 * size_of::<usize>();

fn edge_bytes(label_pairs: usize) -> usize {
    EDGE_BYTES.saturating_add(label_pairs.saturating_mul(size_of::<f32>()))
}

/// Bound the future catalog without building its edge map, pair tables or adjacency lists.
/// Only refine the complete-graph bound when it could reject. Every actual collision
/// implies overlap of two individual pose boxes, including boundary contact.
/// The enclosing row rectangles limit which pairs of pose lists we inspect.
fn check_pose_envelopes(
    envelopes: &mut [(Rect, Range<usize>)],
    poses: &[Rect],
    base: usize,
    limit: usize,
    stop: &dyn Fn() -> bool,
) -> Result<(), SkipCatalog> {
    envelopes.sort_unstable_by(|a, b| a.0.x_min.total_cmp(&b.0.x_min));
    let mut bytes = base;
    for (i, (a, labels_a)) in envelopes.iter().enumerate() {
        if stop() {
            return Err(SkipCatalog::Deadline);
        }
        for (b, labels_b) in &envelopes[i + 1..] {
            if b.x_min > a.x_max {
                break;
            }
            if b.y_min <= a.y_max && a.y_min <= b.y_max
                && poses[labels_a.clone()].iter().any(|p|
                    poses[labels_b.clone()].iter().any(|q| p.collides_with(q)))
            {
                bytes = bytes.saturating_add(edge_bytes(labels_a.len().saturating_mul(labels_b.len())));
                if bytes > limit {
                    return Err(SkipCatalog::Memory { bytes });
                }
            }
        }
    }
    Ok(())
}

impl Catalog {
    fn allocated_bytes(&self) -> usize {
        let rows = self.vars.iter().map(|v|
            (v.sources.capacity() + v.labels.capacity()) * size_of::<usize>()
                + v.unary.capacity() * size_of::<f32>()
        ).sum::<usize>();
        let tables = self.edges.iter().map(|e| e.costs.capacity() * size_of::<f32>()).sum::<usize>();
        let incident = self.incident.iter().map(|r| r.capacity() * size_of::<usize>()).sum::<usize>();
        self.vars.capacity() * size_of::<Variable>() + self.edges.capacity() * size_of::<Edge>()
            + self.incident.capacity() * size_of::<Vec<usize>>() + rows + tables + incident
    }

    fn from_workers(
        workers: &[SeparatorWorker],
        keys: &[Vec<PItemKey>],
        limit: usize,
        stop: &dyn Fn() -> bool,
    ) -> Result<Self, SkipCatalog> {
        let n = workers[0].ct.size;
        let mut variable_of = vec![None; n];
        let mut vars = Vec::new();
        let mut label_bytes: usize = 0;
        let mut previous_labels: usize = 0;
        let mut complete_edge_bytes: usize = 0;
        let mut base_bytes: usize = 0;
        for row in 0..n {
            if row % 64 == 0 && stop() {
                return Err(SkipCatalog::Deadline);
            }
            let pose = |w: usize| workers[w].prob.layout().placed_items()[keys[w][row]].d_transf();
            if (1..workers.len()).all(|w| pose(w) == pose(0)) {
                continue;
            }
            let mut poses = Vec::new();
            let mut sources = Vec::new();
            let mut labels = Vec::new();
            for w in 0..workers.len() {
                let dt = pose(w);
                let label = poses.iter().position(|&p| p == dt).unwrap_or_else(|| {
                    sources.push(w);
                    poses.push(dt);
                    poses.len() - 1
                });
                labels.push(label);
            }
            let d = sources.len();
            // For the complete graph the new row adds i edges and
            // d_i * sum_{j<i} d_j cells. Usually this fits without any sweep.
            complete_edge_bytes = complete_edge_bytes.saturating_add(vars.len().saturating_mul(EDGE_BYTES))
                .saturating_add(previous_labels.saturating_mul(d).saturating_mul(size_of::<f32>()));
            previous_labels = previous_labels.saturating_add(d);
            label_bytes = label_bytes.saturating_add(sources.capacity().saturating_mul(size_of::<usize>()))
                .saturating_add(labels.capacity().saturating_mul(size_of::<usize>()))
                .saturating_add(d.saturating_mul(size_of::<f32>()));
            variable_of[row] = Some(vars.len());
            vars.push(Variable {
                row,
                sources,
                labels,
                unary: Vec::new(),
            });
            base_bytes = vars.capacity().saturating_mul(size_of::<Variable>()).saturating_add(label_bytes)
                .saturating_add(vars.len().saturating_mul(size_of::<Vec<usize>>()))
                // Allow for the minimum capacity of a small collected edge vector.
                .saturating_add(3 * size_of::<Edge>());
            if base_bytes > limit {
                return Err(SkipCatalog::Memory { bytes: base_bytes });
            }
        }

        if base_bytes.saturating_add(complete_edge_bytes) > limit {
            let mut envelopes = Vec::with_capacity(vars.len());
            let mut boxes = Vec::with_capacity(previous_labels);
            for v in &vars {
                if stop() {
                    return Err(SkipCatalog::Deadline);
                }
                let start = boxes.len();
                for &w in &v.sources {
                    boxes.push(workers[w].prob.layout().placed_items()[keys[w][v.row]].shape().bbox());
                }
                let envelope = boxes[start + 1..].iter().copied().fold(boxes[start], Rect::bounding_rect);
                envelopes.push((envelope, start..boxes.len()));
            }
            check_pose_envelopes(&mut envelopes, &boxes, base_bytes, limit, stop)?;
        }
        let mut pairs = BTreeMap::new();
        let mut collector = BasicHazardCollector::with_capacity(n + 1);
        for i in 0..vars.len() {
            let row = vars[i].row;
            vars[i].unary = vec![0.; vars[i].sources.len()];
            for a in 0..vars[i].sources.len() {
                let source = vars[i].sources[a];
                let ct = &workers[source].ct;
                vars[i].unary[a] = ct.container_collisions[row].weighted_loss()
                    + (0..n)
                        .filter(|&j| variable_of[j].is_none())
                        .map(|j| ct.pair_collisions[(row, j)].weighted_loss())
                        .sum::<f32>();
                let shape = workers[source].prob.layout().placed_items()[keys[source][row]].shape();
                // Query each sibling's actual spatial index, including the cross-worker poses
                // absent from its collision tracker. Fixed contacts are already unary costs.
                for (w, target) in workers.iter().enumerate() {
                    if stop() {
                        return Err(SkipCatalog::Deadline);
                    }
                    collector.clear();
                    target.prob.layout().cde().collect_poly_collisions(
                        shape,
                        &NoFilter,
                        &mut collector,
                    );
                    for (_, hazard) in collector.iter() {
                        let BasicHazardEntity::PlacedItem { pk, .. } = hazard else {
                            continue;
                        };
                        let other = target.ct.pk_idx_map[*pk];
                        let Some(j) = variable_of[other] else {
                            continue;
                        };
                        if i == j {
                            continue;
                        }
                        let b = vars[j].labels[w];
                        let (lo, hi, left, right) = if i < j { (i, j, a, b) } else { (j, i, b, a) };
                        let columns = vars[hi].sources.len();
                        let edge = pairs.entry((lo, hi)).or_insert_with(|| Edge {
                            i: lo,
                            j: hi,
                            columns,
                            costs: vec![0.; vars[lo].sources.len() * columns],
                        });
                        let other_shape = target.prob.layout().placed_items()[*pk].shape();
                        let cost = quantify_collision_poly_poly(shape, other_shape)
                            * ct.pair_collisions[(row, other)].weight;
                        // Take the union of the two directional geometry queries.
                        let entry = &mut edge.costs[left * columns + right];
                        *entry = entry.max(cost);
                    }
                }
            }
        }
        let edges: Vec<_> = pairs.into_values().collect();
        let mut incident = vec![Vec::new(); vars.len()];
        for (e, edge) in edges.iter().enumerate() {
            incident[edge.i].push(e);
            incident[edge.j].push(e);
        }
        let catalog = Self {
            vars,
            edges,
            incident,
        };
        debug_assert!(catalog.allocated_bytes() <= limit);
        Ok(catalog)
    }

    fn component_loss(&self, component: &[usize], labels: &[usize]) -> f64 {
        component
            .iter()
            .map(|&i| {
                self.vars[i].unary[labels[i]] as f64
                    + self.incident[i]
                        .iter()
                        .map(|&e| &self.edges[e])
                        .filter(|e| e.i == i)
                        .map(|e| e.cost(labels))
                        .sum::<f64>()
            })
            .sum()
    }

    fn components(&self, stop: &dyn Fn() -> bool) -> Option<Vec<Vec<usize>>> {
        let mut seen = vec![false; self.vars.len()];
        let mut components = Vec::new();
        for root in 0..seen.len() {
            if seen[root] {
                continue;
            }
            seen[root] = true;
            let mut component = vec![root];
            let mut cursor = 0;
            while cursor < component.len() {
                if cursor % 64 == 0 && stop() {
                    return None;
                }
                let i = component[cursor];
                cursor += 1;
                for &e in &self.incident[i] {
                    let edge = &self.edges[e];
                    let j = if edge.i == i { edge.j } else { edge.i };
                    if !seen[j] {
                        seen[j] = true;
                        component.push(j);
                    }
                }
            }
            components.push(component);
        }
        Some(components)
    }

    /// Decide zero loss on the binary catalog spanned by two sibling layouts.
    /// A forbidden label implies its opposite. A forbidden pair gives two
    /// implications. Literal 2*r+b denotes choosing parent b for variable r.
    fn binary_zero(&self, component: &[usize], parents: [usize; 2], labels: &mut [usize], stop: &dyn Fn() -> bool) -> bool {
        let mut local = vec![0; self.vars.len()];
        for (r, &i) in component.iter().enumerate() {
            local[i] = r;
        }
        let mut graph = vec![Vec::new(); 2 * component.len()];
        for (r, &i) in component.iter().enumerate() {
            if r % 64 == 0 && stop() {
                return false;
            }
            let var = &self.vars[i];
            for (a, &w) in parents.iter().enumerate() {
                let label = var.labels[w];
                let p = 2 * r + a;
                if var.unary[label] > 0. {
                    graph[p].push(p ^ 1);
                }
                for &e in &self.incident[i] {
                    let edge = &self.edges[e];
                    if edge.i != i {
                        continue;
                    }
                    for (b, &other_w) in parents.iter().enumerate() {
                        let other = self.vars[edge.j].labels[other_w];
                        if edge.costs[label * edge.columns + other] > 0. {
                            let q = 2 * local[edge.j] + b;
                            graph[p].push(q ^ 1);
                            graph[q].push(p ^ 1);
                        }
                    }
                }
            }
        }
        let Some(bits) = satisfy(&graph, stop) else {
            return false;
        };
        for (&i, bit) in component.iter().zip(bits) {
            labels[i] = self.vars[i].labels[parents[bit]];
        }
        true
    }

    /// Enumerate short catalogs. For longer catalogs, make bounded strict-improvement
    /// coordinate moves, always starting from a best homogeneous sibling on this component.
    fn refine(&self, component: &[usize], labels: &mut [usize], mut best: f64, stop: &dyn Fn() -> bool) {
        if best == 0.0 || component.len() == 1 {
            return;
        }
        let size = component
            .iter()
            .fold(1usize, |p, &i| p.saturating_mul(self.vars[i].sources.len()));
        if size <= 512 {
            let mut trial = labels.to_vec();
            for mut index in 0..size {
                if index % 64 == 0 && stop() {
                    return;
                }
                for &i in component {
                    let d = self.vars[i].sources.len();
                    trial[i] = index % d;
                    index /= d;
                }
                let cost = self.component_loss(component, &trial);
                if cost < best {
                    best = cost;
                    for &i in component {
                        labels[i] = trial[i];
                    }
                    if best == 0.0 {
                        break;
                    }
                }
            }
        } else {
            let k = self.vars[component[0]].labels.len();
            for a in 0..k {
                for b in a + 1..k {
                    if stop() || self.binary_zero(component, [a, b], labels, stop) {
                        return;
                    }
                }
            }
            for pass in 0..3 {
                let mut changed = false;
                for pos in 0..component.len() {
                    if pos % 64 == 0 && stop() {
                        return;
                    }
                    let i = component[if pass % 2 == 0 {
                        pos
                    } else {
                        component.len() - 1 - pos
                    }];
                    let cost = |labels: &[usize]| {
                        self.vars[i].unary[labels[i]] as f64
                            + self.incident[i]
                                .iter()
                                .map(|&e| self.edges[e].cost(labels))
                                .sum::<f64>()
                    };
                    let start = labels[i];
                    let mut label = start;
                    let mut loss = cost(labels);
                    for a in 0..self.vars[i].sources.len() {
                        if loss == 0.0 {
                            break;
                        }
                        labels[i] = a;
                        let next = cost(labels);
                        if next < loss {
                            loss = next;
                            label = a;
                        }
                    }
                    labels[i] = label;
                    changed |= label != start;
                }
                if !changed {
                    break;
                }
            }
        }
    }

    fn optimize(&self, winner: usize, workers: usize, stop: &dyn Fn() -> bool) -> Option<(Vec<usize>, usize, f64)> {
        let mut labels: Vec<_> = self.vars.iter().map(|v| v.labels[winner]).collect();
        let mut trial = labels.clone();
        let components = self.components(stop)?;
        let mut component_gain = 0.;
        for component in &components {
            let initial = self.component_loss(component, &labels);
            let mut best = initial;
            for w in 0..workers {
                if stop() {
                    return None;
                }
                for &i in component {
                    trial[i] = self.vars[i].labels[w];
                }
                let cost = self.component_loss(component, &trial);
                if cost < best {
                    best = cost;
                    for &i in component {
                        labels[i] = trial[i];
                    }
                }
            }
            component_gain += initial - best;
            self.refine(component, &mut labels, best, stop);
        }
        Some((labels, components.len(), component_gain))
    }
}

/// Kosaraju's two passes, both iterative. For an implication graph the reverse
/// neighbors of v are the complements of the forward neighbors of its complement.
fn satisfy(graph: &[Vec<usize>], stop: &dyn Fn() -> bool) -> Option<Vec<usize>> {
    let mut seen = vec![false; graph.len()];
    let mut order = Vec::with_capacity(graph.len());
    let mut dfs = Vec::new();
    let mut steps = 0usize;
    for root in 0..graph.len() {
        if seen[root] {
            continue;
        }
        seen[root] = true;
        dfs.push((root, 0));
        while let Some((v, next)) = dfs.last_mut() {
            steps += 1;
            if steps % 1024 == 0 && stop() {
                return None;
            }
            if let Some(&j) = graph[*v].get(*next) {
                *next += 1;
                if !seen[j] {
                    seen[j] = true;
                    dfs.push((j, 0));
                }
            } else {
                order.push(*v);
                dfs.pop();
            }
        }
    }
    let mut scc = vec![usize::MAX; graph.len()];
    let mut stack = Vec::new();
    for (id, root) in order.into_iter().rev().enumerate() {
        if scc[root] != usize::MAX {
            continue;
        }
        scc[root] = id;
        stack.push(root);
        while let Some(v) = stack.pop() {
            if stop() {
                return None;
            }
            for &opposite in &graph[v ^ 1] {
                let j = opposite ^ 1;
                if scc[j] == usize::MAX {
                    scc[j] = id;
                    stack.push(j);
                }
            }
        }
    }
    scc.chunks_exact(2)
        .map(|p| (p[0] != p[1]).then_some(usize::from(p[1] > p[0])))
        .collect()
}

/// Number of hazard identities in the union of sibling conflict sets and in their
/// symmetric disagreement (present in some but not all). Only paid for in probe mode.
fn disagreement(workers: &[SeparatorWorker], stop: &dyn Fn() -> bool) -> Option<(usize, usize)> {
    let mut union = 0;
    let mut different = 0;
    let first = &workers[0].ct;
    let mut entries: Vec<_> = workers.iter().map(|w|
        w.ct.pair_collisions.data.iter().chain(&w.ct.container_collisions)
    ).collect();
    for i in 0..first.pair_collisions.data.len() + first.container_collisions.len() {
        if i % 4096 == 0 && stop() {
            return None;
        }
        let mut present = 0;
        for iter in &mut entries {
            present += usize::from(iter.next().expect("sibling tracker sizes agree").loss > 0.);
        }
        union += usize::from(present > 0);
        different += usize::from(present > 0 && present < workers.len());
    }
    Some((union, different))
}

fn improves_on_siblings(loss: (f32, f64), best: f32, best_precise: f64) -> bool {
    loss.0 < best * (1.0 - 1e-6) && loss.1 < best_precise * (1.0 - 1e-6)
}

impl Separator {
    /// Reuse two idle workers to compare saved layouts at a single trial width.
    /// Return the better parent loss and the verified mixture (or parent) loss.
    pub fn fuse_pool_parents(
        &mut self, parents: [&SPSolution; 2], stop: &dyn Fn() -> bool,
    ) -> Option<(f32, f32)> {
        let [a, b] = parents;
        let left = a.layout_snapshot().placed_items();
        let right = b.layout_snapshot().placed_items();
        if self.workers.len() < 2
            || left.len() > 1024
            || a.strip_width() != b.strip_width()
            || a.strip_width() != self.prob.strip_width()
            || left.len() != right.len()
            || !left.values().map(|p| p.item().idx()).eq(right.values().map(|p| p.item().idx()))
        {
            return None;
        }
        // Each move immediately reinserts the same copy in its vacated slot.
        // The slot order survives changes of key generation and snapshot restores.
        for (worker, parent) in self.workers.iter_mut().zip(parents) {
            if stop() {
                return None;
            }
            worker.prob.restore(parent);
            worker.ct = CollisionTracker::for_pool(worker.prob.layout(), stop)?;
        }
        Some(select_from_workers(self, 2, FusionMode::Apply, stop))
    }
}

pub(super) fn select(sep: &mut Separator, stop: &dyn Fn() -> bool) {
    select_from_workers(sep, sep.workers.len(), sep.config.fusion, stop);
}

fn select_from_workers(
    sep: &mut Separator, count: usize, mode: FusionMode, stop: &dyn Fn() -> bool,
) -> (f32, f32) {
    let start = Instant::now();
    let workers = &sep.workers[..count];
    let losses: Vec<_> = workers.iter().map(|w| w.ct.fusion_weighted_losses()).collect();
    let (winner, &(best, _)) = losses.iter()
        .enumerate()
        .min_by_key(|(_, loss)| OrderedFloat(loss.0))
        .unwrap();
    // Rounding can also change the order of the siblings.
    let best_precise = losses.iter().map(|&(_, loss)| loss).fold(f64::INFINITY, f64::min);
    let parent = &workers[winner];
    let parent_sol = parent.prob.save();
    sep.prob.restore(&parent_sol);
    sep.ct = parent.ct.clone();
    if stop() {
        return (best, best);
    }
    let mut verified = best;
    let mut component_gain = 0.;
    let mut variables = 0;
    let mut components = 0;
    let mut rebuilt = false;
    if best > 0. && workers.len() > 1 {
        sep.fusion_catalog_attempts = sep.fusion_catalog_attempts.saturating_add(1);
        let keys: Vec<_> = workers
            .iter()
            .map(|w| {
                let mut keys = vec![PItemKey::null(); w.ct.size];
                for (pk, &idx) in &w.ct.pk_idx_map {
                    keys[idx] = pk;
                }
                keys
            })
            .collect();
        let catalog = match Catalog::from_workers(workers, &keys, CATALOG_BYTE_LIMIT, stop) {
            Ok(catalog) => catalog,
            Err(SkipCatalog::Deadline) => return (best, best),
            Err(SkipCatalog::Memory { bytes }) => {
                sep.fusion_memory_skips = sep.fusion_memory_skips.saturating_add(1);
                if mode == FusionMode::Probe {
                    eprintln!("T6PROBE_MEMORY,skipped=1,total={},estimate_at_stop={},cap={}",
                              sep.fusion_memory_skips, bytes, CATALOG_BYTE_LIMIT);
                }
                log::info!("[FUSION] memory guard skipped catalog (total={}, estimate_at_stop={}, cap={})",
                           sep.fusion_memory_skips, bytes, CATALOG_BYTE_LIMIT);
                return (best, best);
            }
        };
        if log::log_enabled!(log::Level::Info) {
            let bytes = catalog.allocated_bytes();
            if bytes > sep.fusion_peak_catalog_bytes {
                sep.fusion_peak_catalog_bytes = bytes;
                log::info!("[FUSION] catalog_bytes_highwater={} mobile={} edges={} cap={}",
                           bytes, catalog.vars.len(), catalog.edges.len(), CATALOG_BYTE_LIMIT);
            }
        }
        let Some((labels, count, gain)) = catalog.optimize(winner, workers.len(), stop) else { return (best, best) };
        variables = catalog.vars.len();
        components = count;
        component_gain = gain;
        for (var, label) in catalog.vars.iter().zip(labels) {
            if stop() {
                break;
            }
            if label == var.labels[winner] {
                continue;
            }
            let pk = keys[winner][var.row];
            let source = var.sources[label];
            let mut pose = sep.prob.remove_item(pk);
            pose.d_transf =
                workers[source].prob.layout().placed_items()[keys[source][var.row]].d_transf();
            let new_pk = sep.prob.place_item(pose);
            sep.ct.pk_idx_map.remove(pk);
            sep.ct.pk_idx_map.insert(new_pk, var.row);
            rebuilt = true;
        }
        if rebuilt {
            // Full reconstruction can expose asymmetric/cached contacts or roundoff in
            // the model. A zero also needs an independent full-layout geometry pass.
            if !stop() && sep.ct.rebuild_losses(sep.prob.layout(), stop) {
                let loss = sep.ct.fusion_weighted_losses();
                if improves_on_siblings(loss, best, best_precise) && !stop()
                    && (loss.0 > 0. || sep.prob.layout().is_collision_free()) && !stop()
                {
                    verified = loss.0;
                }
            }
            if verified == best || mode == FusionMode::Probe {
                sep.prob.restore(&parent_sol);
                sep.ct = parent.ct.clone();
            }
        }
    }
    if mode == FusionMode::Probe && !stop() {
        let Some((union, different)) = disagreement(workers, stop) else { return (best, best) };
        eprintln!(
            "T6PROBE,{best},{verified},{component_gain},{variables},{components},{union},{different},{rebuilt},{}",
            start.elapsed().as_micros()
        );
    }
    (best, verified)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn squares(xs: &[f32], workers: usize) -> Separator {
        use crate::config::DEFAULT_SPARROW_CONFIG;
        use jagua_rs::geometry::DTransformation;
        use jagua_rs::io::import::Importer;
        use jagua_rs::probs::spp::entities::{SPPlacement, SPProblem};
        use jagua_rs::probs::spp::io::import_instance;
        use rand::SeedableRng;

        let config = DEFAULT_SPARROW_CONFIG;
        let importer = Importer::new(
            config.cde_config,
            None,
            config.narrow_concavity_cutoff_ratio,
        );
        let input = serde_json::from_value(serde_json::json!({
            "name":"repeated squares", "strip_height":25., "items":[{
                "id":0, "demand":xs.len().max(1), "orientation":{"rotation":{"mode":"discrete","angles":[0.]}},
                "shape":{"type":"rectangle","data":{"x_min":0.,"y_min":0.,"width":10.,"height":10.}}
            }]
        }))
        .unwrap();
        let mut prob = SPProblem::new(import_instance(&importer, &input).unwrap()).unwrap();
        prob.change_strip_width(xs.iter().fold(100_f32, |w, x| w.max(x + 20.))).unwrap();
        let bbox = prob.instance().item(0).shape_cd().bbox();
        let pose = |x| DTransformation::new(0., (x - bbox.x_min, 3. - bbox.y_min));
        for &x in xs {
            prob.place_item(SPPlacement { d_transf: pose(x), item_idx: 0 });
        }
        let mut cfg = config.cmpr_cfg.separator_config;
        cfg.n_workers = workers;
        cfg.max_threads = 1;
        cfg.fusion = FusionMode::Probe;
        Separator::new(prob, rand::rngs::Xoshiro256PlusPlus::seed_from_u64(17), cfg)
    }

    fn conflicting_siblings(xs: &[f32]) -> Separator {
        let mut sep = squares(xs, 2);
        let keys: Vec<_> = sep.prob.layout().placed_items().keys().collect();
        let bbox = sep.prob.instance().item(0).shape_cd().bbox();
        let pose = |x| jagua_rs::geometry::DTransformation::new(0., (x - bbox.x_min, 3. - bbox.y_min));
        for (w, worker) in sep.workers.iter_mut().enumerate() {
            worker.ct.pair_collisions[(0, 2)].weight = 7.;
            worker.ct.pair_collisions[(1, 2)].weight = 3.;
            worker.ct.container_collisions[0].weight = 5.;
            let pk = keys[w];
            let mut placement = worker.prob.remove_item(pk);
            placement.d_transf = pose(49.);
            let new_pk = worker.prob.place_item(placement);
            worker
                .ct
                .register_item_move(worker.prob.layout(), pk, new_pk);
            assert!(worker.ct.get_total_loss() > 0.);
        }
        // The shared fixed square is a unary hazard for each mobile. The two
        // encroaching alternatives also form a cross-worker pairwise conflict.
        sep
    }

    fn repeated_squares() -> Separator {
        conflicting_siblings(&[11., 80., 48.])
    }

    #[test]
    fn pool_rebuilds_parents_and_accepts_only_an_improving_mix() {
        let mut sep = repeated_squares();
        let parents = [sep.workers[0].prob.save(), sep.workers[1].prob.save()];
        let (best, mixed) = sep.fuse_pool_parents([&parents[0], &parents[1]], &|| false).unwrap();
        assert!(best > 0.);
        assert_eq!(mixed, 0.);
        assert!(sep.prob.layout().is_collision_free());
        assert!(sep.ct.pair_collisions.data.iter().all(|e| e.weight == 1.));
        let (best, mixed) = sep.fuse_pool_parents([&parents[0], &parents[0]], &|| false).unwrap();
        assert_eq!(mixed, best);
        assert!(sep.fuse_pool_parents([&parents[0], &parents[1]], &|| true).is_none());
    }

    #[test]
    fn fusion_preserves_copy_weights_and_probe_restores_parent() {
        let mut sep = repeated_squares();
        let bbox = sep.prob.instance().item(0).shape_cd().bbox();
        let pose = |x| jagua_rs::geometry::DTransformation::new(0., (x - bbox.x_min, 3. - bbox.y_min));
        let winner = sep.workers[1].ct.get_total_weighted_loss();
        select(&mut sep, &|| false);
        assert_eq!(sep.ct.get_total_weighted_loss(), winner);
        sep.config.fusion = FusionMode::Apply;
        select(&mut sep, &|| false);
        assert_eq!(sep.ct.get_total_weighted_loss(), 0.);
        assert!(sep.prob.layout().is_collision_free());
        assert_eq!(sep.ct.pair_collisions[(0, 2)].weight, 7.);
        assert_eq!(sep.ct.pair_collisions[(1, 2)].weight, 3.);
        assert_eq!(sep.ct.container_collisions[0].weight, 5.);
        for (pk, &row) in &sep.ct.pk_idx_map {
            assert_eq!(
                sep.prob.layout().placed_items()[pk].d_transf(),
                pose([11., 80., 48.][row])
            );
        }
    }

    #[test]
    fn cancellation_at_every_checkpoint_restores_the_exact_parent() {
        use std::cell::Cell;
        use crate::quantify::tracker::CollisionTracker;
        use jagua_rs::probs::spp::entities::SPProblem;

        let snapshot = |prob: &SPProblem, ct: &CollisionTracker| {
            let poses: Vec<_> = prob.layout().placed_items().iter().map(|(pk, pi)|
                (pk, ct.pk_idx_map[pk], pi.item().idx(), pi.d_transf())
            ).collect();
            let entries: Vec<_> = ct.pair_collisions.data.iter().chain(&ct.container_collisions)
                .map(|e| (e.loss.to_bits(), e.weight.to_bits())).collect();
            (prob.strip_width().to_bits(), poses, entries)
        };
        let mut sep = repeated_squares();
        sep.config.fusion = FusionMode::Apply;
        let parent = &sep.workers[1];
        let expected = snapshot(&parent.prob, &parent.ct);
        select(&mut sep, &|| true);
        assert_eq!(snapshot(&sep.prob, &sep.ct), expected, "already expired");
        let calls = Cell::new(0);
        select(&mut sep, &|| { calls.set(calls.get() + 1); false });
        assert_eq!(sep.ct.get_total_loss(), 0.);
        for cutoff in 0..calls.get() {
            let n = Cell::new(0);
            select(&mut sep, &|| {
                n.set(n.get() + 1);
                n.get() > cutoff
            });
            assert_eq!(snapshot(&sep.prob, &sep.ct), expected, "cutoff {cutoff}");
        }
    }

    #[test]
    fn full_tracker_rejects_a_gain_manufactured_by_f32_rounding() {
        // Exercise the acceptance gate with 129 occupied penalty entries.
        // At 2^25 the spacing of f32 is 4. Each of 128 unit losses rounds away.
        let size = 17;
        let xs: Vec<_> = (0..size).map(|i| 2. + 15. * i as f32).collect();
        let mut parent = squares(&xs, 1).ct;
        let mut candidate = parent.clone();
        parent.pair_collisions[(0, 1)].loss = 33_554_496.;
        candidate.pair_collisions[(0, 1)].loss = 33_554_432.;
        for (i, j) in (0..size).flat_map(|i| (i + 1..size).map(move |j| (i, j))).skip(1).take(128) {
            candidate.pair_collisions[(i, j)].loss = 1.;
        }
        let (legacy, precise) = parent.fusion_weighted_losses();
        let loss = candidate.fusion_weighted_losses();
        assert_eq!(legacy, parent.get_total_weighted_loss());
        assert_eq!(loss.0, candidate.get_total_weighted_loss());
        assert!(loss.0 < legacy * (1. - 1e-6));
        assert_eq!(loss.1, precise + 64.);
        assert!(!improves_on_siblings(loss, legacy, precise));
    }

    #[test]
    fn binary_feasibility_matches_enumeration() {
        // Exercise every subset of four unit forbiddances and the four mixed-pair
        // forbiddances. Check the implied assignment, as well as satisfiability.
        for mask in 0_u16..256 {
            let mut graph = vec![Vec::new(); 4];
            for p in 0..4 {
                if mask & (1 << p) != 0 {
                    graph[p].push(p ^ 1);
                }
            }
            for a in 0..2 {
                for b in 0..2 {
                    if mask & (1 << (4 + 2 * a + b)) != 0 {
                        graph[a].push(2 + (b ^ 1));
                        graph[2 + b].push(a ^ 1);
                    }
                }
            }
            let valid = |a: usize, b: usize| {
                let forbidden = (1u16 << a) | (1u16 << (2 + b)) | (1u16 << (4 + 2 * a + b));
                mask & forbidden == 0
            };
            let expected = (0..2).any(|a| (0..2).any(|b| valid(a, b)));
            let answer = satisfy(&graph, &|| false);
            assert_eq!(answer.is_some(), expected);
            if let Some(x) = answer {
                assert!(valid(x[0], x[1]));
            }
        }
    }

    #[test]
    fn a_modeled_gain_below_the_full_tracker_threshold_restores_the_parent() {
        let mut sep = conflicting_siblings(&[11., 80., 48., -3.]);
        for w in &mut sep.workers {
            w.ct.container_collisions[3].weight = crate::consts::GLS_WEIGHT_MAX;
        }
        // Without the fixed wall term the component can become clear. The
        // unchanged wall makes that gain smaller than one ppm of the total.
        let winner = sep.workers.iter().min_by_key(|w| OrderedFloat(w.ct.get_total_weighted_loss())).unwrap();
        let expected = winner.ct.save();
        let poses: Vec<_> = winner.prob.layout().placed_items().iter()
            .map(|(k, p)| (k, p.d_transf())).collect();
        sep.config.fusion = FusionMode::Apply;
        select(&mut sep, &|| false);
        for (k, pose) in poses {
            assert_eq!(sep.prob.layout().placed_items()[k].d_transf(), pose);
            assert_eq!(sep.ct.pk_idx_map[k], expected.pk_idx_map[k]);
        }
        for (a, b) in sep.ct.pair_collisions.data.iter().chain(&sep.ct.container_collisions)
            .zip(expected.pair_collisions.data.iter().chain(&expected.container_collisions))
        {
            assert_eq!((a.loss.to_bits(), a.weight.to_bits()), (b.loss.to_bits(), b.weight.to_bits()));
        }
    }

    #[test]
    fn empty_stationary_and_single_mobile_catalogs_keep_the_winning_copy() {
        for (xs, k) in [(vec![], 1), (vec![5.], 4), (vec![-2.], 1), (vec![5., 6.], 4)] {
            let mut sep = squares(&xs, k);
            let expected = sep.workers[0].ct.get_total_weighted_loss();
            sep.config.fusion = FusionMode::Apply;
            select(&mut sep, &|| false);
            assert_eq!(sep.ct.get_total_weighted_loss(), expected);
            assert_eq!(sep.prob.layout().placed_items().len(), xs.len());
            for (pk, pi) in sep.prob.layout().placed_items() {
                assert_eq!(pi.d_transf(), sep.workers[0].prob.layout().placed_items()[pk].d_transf());
            }
        }
        // Positive wall penalties with no colliding pairs; only one row can move.
        let mut sep = squares(&[-3.], 2);
        let w = &mut sep.workers[1];
        let pk = w.prob.layout().placed_items().keys().next().unwrap();
        let mut place = w.prob.remove_item(pk);
        let (x, y) = place.d_transf.translation();
        place.d_transf = jagua_rs::geometry::DTransformation::new(0., (x + 1., y));
        let new_pk = w.prob.place_item(place);
        w.ct.register_item_move(w.prob.layout(), pk, new_pk);
        let expected = w.ct.get_total_weighted_loss();
        assert!(expected > 0. && expected < sep.workers[0].ct.get_total_weighted_loss());
        sep.config.fusion = FusionMode::Apply;
        select(&mut sep, &|| false);
        assert_eq!(sep.ct.get_total_weighted_loss(), expected);
        assert_eq!(sep.ct.pk_idx_map[new_pk], 0);
    }

    #[test]
    fn alternating_chains_cross_the_enumeration_cap_and_saturate_the_product() {
        // 2^9 = 512 enumerates. Longer chains use binary catalogs. Four
        // siblings share two labels; no homogeneous parent is feasible.
        for n in [9, 10, 70, 5000] {
            let vars = (0..n).map(|row| Variable {
                row, sources: vec![0, 1], labels: vec![0, 1, 0, 1],
                unary: vec![0., if row == 0 { 1. } else { 0. }],
            }).collect();
            let mut incident = vec![Vec::new(); n];
            let edges = (0..n-1).map(|i| {
                incident[i].push(i);
                incident[i+1].push(i);
                Edge { i, j: i+1, columns: 2, costs: vec![1., 0., 0., 1.] }
            }).collect();
            let c = Catalog { vars, edges, incident };
            let (labels, components, _) = c.optimize(0, 4, &|| false).unwrap();
            assert_eq!(components, 1);
            assert!(labels.iter().enumerate().all(|(i, &l)| l == i % 2));
            // Adding a constant to the last variable makes zero impossible.
            // The binary passes must fail and descent must keep a parent or improve it.
            let mut c = c;
            c.vars[n-1].unary = vec![1., 1.];
            let (labels, _, _) = c.optimize(0, 4, &|| false).unwrap();
            let component: Vec<_> = (0..n).collect();
            let loss = c.component_loss(&component, &labels);
            assert!(loss >= 1. && loss <= c.component_loss(&component, &vec![0; n]));
        }
    }

    fn offset_siblings(xs: &[f32]) -> (Separator, Vec<Vec<PItemKey>>) {
        let mut sep = squares(xs, 4);
        let mut keys = Vec::new();
        for (w, worker) in sep.workers.iter_mut().enumerate() {
            let old: Vec<_> = worker.prob.layout().placed_items().keys().collect();
            let mut new = Vec::new();
            for (row, pk) in old.into_iter().enumerate() {
                let mut p = worker.prob.remove_item(pk);
                let (x, y) = p.d_transf.translation();
                p.d_transf = jagua_rs::geometry::DTransformation::new(0., (x + w as f32 / 4., y));
                let k = worker.prob.place_item(p);
                worker.ct.register_item_move(worker.prob.layout(), pk, k);
                assert_eq!(worker.ct.pk_idx_map[k], row);
                new.push(k);
            }
            keys.push(new);
        }
        (sep, keys)
    }

    #[test]
    fn dense_mixed_poses_of_one_type_keep_every_pair() {
        let n = 12;
        let (mut sep, keys) = offset_siblings(&vec![25.; n]);
        let catalog = Catalog::from_workers(&sep.workers, &keys, CATALOG_BYTE_LIMIT, &|| false).unwrap();
        assert_eq!(catalog.edges.len(), n * (n - 1) / 2);
        assert!(catalog.edges.iter().all(|e| e.costs.len() == 16 && e.costs.iter().all(|v| *v > 0.)));
        sep.config.fusion = FusionMode::Apply;
        select(&mut sep, &|| false);
        let positive = sep.ct.pair_collisions.data.iter().filter(|e| e.loss > 0.).count();
        assert_eq!(positive, n * (n - 1) / 2);
        assert!(!sep.prob.layout().is_collision_free());
    }

    #[test]
    fn sparse_catalog_survives_a_limit_that_rules_out_the_complete_graph() {
        let xs: Vec<_> = (0..12).map(|i| 2. + 14. * i as f32).collect();
        let (sep, keys) = offset_siblings(&xs);
        let limit = 4096;
        assert!(edge_bytes(16) * (12 * 11 / 2) > limit);
        let catalog = Catalog::from_workers(&sep.workers, &keys, limit, &|| false).unwrap();
        assert_eq!(catalog.vars.len(), 12);
        assert!(catalog.edges.is_empty());
        assert!(catalog.allocated_bytes() <= limit);
    }

    #[test]
    fn preflight_counts_only_intersecting_envelopes_and_uses_both_label_counts() {
        let rect = |x, y| Rect { x_min: x, x_max: x + 1., y_min: y, y_max: y + 1. };
        // Two touching rows with 2 and 3 labels. The other rows are disjoint
        // in x or y even though a complete graph would exceed the limit.
        let mut poses = vec![rect(0., 0.); 2];
        poses.extend([rect(1., 1.); 3]);
        // These two poses span the first two rows, but neither pose intersects one.
        poses.extend([rect(-9., 0.), rect(9., 0.)]);
        poses.push(rect(0., 9.));
        let mut envelopes = [(Rect::bounding_rect(poses[5], poses[6]), 5..7),
            (poses[0], 0..2), (poses[2], 2..5), (poses[7], 7..8)];
        let base = 100;
        let exact = base + edge_bytes(6);
        assert!(check_pose_envelopes(&mut envelopes, &poses, base, exact, &|| false).is_ok());
        assert!(matches!(check_pose_envelopes(&mut envelopes, &poses, base, exact - 1, &|| false),
                         Err(SkipCatalog::Memory { bytes }) if bytes == exact));
        assert!(matches!(check_pose_envelopes(&mut envelopes, &poses, base, exact, &|| true), Err(SkipCatalog::Deadline)));
        assert_eq!(edge_bytes(usize::MAX), usize::MAX);
    }

    #[test]
    #[ignore = "2,000 overlapping copies; run the release test in isolation for peak RSS"]
    fn dense_memory_guard_restores_the_best_sibling_before_table_allocation() {
        let (mut sep, _) = offset_siblings(&vec![25.; 2000]);
        // All four workers differ on every row and all mixed pairs collide.
        let (winner, best) = sep.workers.iter().enumerate()
            .map(|(i, w)| (i, w.ct.get_total_weighted_loss()))
            .min_by_key(|&(_, score)| OrderedFloat(score)).unwrap();
        let parent = &sep.workers[winner];
        let poses: Vec<_> = parent.prob.layout().placed_items().iter()
            .map(|(pk, pi)| (pk, pi.d_transf(), parent.ct.pk_idx_map[pk])).collect();
        #[cfg(target_os = "linux")]
        let peak = || -> usize {
            std::fs::read_to_string("/proc/self/status").unwrap().lines()
                .find(|l| l.starts_with("VmHWM:")).unwrap().split_whitespace().nth(1).unwrap().parse().unwrap()
        };
        #[cfg(target_os = "linux")]
        let before = peak();
        for (iteration, mode) in [FusionMode::Apply, FusionMode::Probe].into_iter().enumerate() {
            sep.config.fusion = mode;
            select(&mut sep, &|| false);
            assert_eq!(sep.fusion_memory_skips, iteration + 1);
            assert_eq!(sep.fusion_catalog_attempts, iteration + 1);
            assert_eq!(sep.ct.get_total_weighted_loss(), best);
            let source = &sep.workers[winner].ct;
            assert!(sep.ct.pair_collisions.data.iter().chain(&sep.ct.container_collisions)
                .zip(source.pair_collisions.data.iter().chain(&source.container_collisions))
                .all(|(a,b)| (a.loss.to_bits(),a.weight.to_bits()) == (b.loss.to_bits(),b.weight.to_bits())));
            for &(pk, transform, row) in &poses {
                assert_eq!(sep.prob.layout().placed_items()[pk].d_transf(), transform);
                assert_eq!(sep.ct.pk_idx_map[pk], row);
            }
        }
        #[cfg(target_os = "linux")]
        {
            let after = peak();
            println!("guarded peak RSS: before selection {before} KiB, after {after} KiB");
            // Ordinary parent selection clones a 15.3 MiB tracker. The
            // unguarded catalog alone grew peak RSS by over 400 MiB.
            assert!(after.saturating_sub(before) < 64 * 1024);
        }
    }

    #[test]
    fn mixed_conflict_blocks_independent_unary_minima() {
        // Candidate 0 of item 0 and candidate 1 of item 1 would overlap. The
        // feasible minimum is the all-0 sibling. A disconnected third variable
        // can then take the other sibling's pose.
        let var = |row, a, b| Variable {
            row,
            sources: vec![0, 1],
            labels: vec![0, 1],
            unary: vec![a, b],
        };
        let catalog = Catalog {
            vars: vec![var(0, 0., 5.), var(1, 2., 0.), var(2, 8., 0.)],
            edges: vec![Edge {
                i: 0,
                j: 1,
                columns: 2,
                costs: vec![0., 30., 0., 0.],
            }],
            incident: vec![vec![0], vec![0], vec![]],
        };
        let (labels, components, gain) = catalog.optimize(1, 2, &|| false).unwrap();
        assert_eq!(components, 2);
        assert_eq!(labels, [0, 0, 1]);
        assert_eq!(gain, 3.);
        assert_eq!(catalog.component_loss(&[0, 1, 2], &labels), 2.);
    }
}
