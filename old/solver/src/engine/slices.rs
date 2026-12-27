//! Semi-discrete placement of the remaining pieces. Slice the physical y axis into thin
// horizontal slabs while retaining continuous x for both ends of each gap.
// Occupied projections can have multiple components in one slab.
mod cells;
use jagua_rs::geometry::DTransformation;
use jagua_rs::geometry::geo_enums::RotationRange;
use jagua_rs::geometry::geo_traits::Transformable;
use jagua_rs::geometry::primitives::SPolygon;
use jagua_rs::probs::spp::entities::{SPPlacement, SPProblem};
use std::time::Instant;

const PAD: f32 = 0.009;

#[derive(Clone, Copy, Debug)]
struct Span {
    l: f32,
    r: f32,
}
impl Span {
    fn width(self) -> f32 {
        self.r - self.l
    }
    fn extend(&mut self, x: f32) {
        self.l = self.l.min(x - PAD);
        self.r = self.r.max(x + PAD);
    }
}

fn across(shape: &SPolygon, offset: [f32; 2], cell: f32, height: usize) -> Option<(usize, Vec<Span>)> {
    let y0 = ((shape.bbox().y_min - PAD - offset[1]) / cell).floor().max(0.) as usize;
    let y1 = ((shape.bbox().y_max + PAD - offset[1]) / cell).floor().max(0.) as usize;
    if y0 >= height || y0 > y1 {
        return None;
    }
    let mut rows = vec![
        Span {
            l: f32::INFINITY,
            r: f32::NEG_INFINITY
        };
        y1.min(height - 1) + 1 - y0
    ];
    let v = shape.vertices();
    let mut prev = *v.last()?;
    for &p in v {
        let (a, b) = if prev.1 <= p.1 { (prev, p) } else { (p, prev) };
        prev = p;
        let (x, y) = (a.0 - offset[0], a.1 - offset[1]);
        let (z, t) = (b.0 - offset[0], b.1 - offset[1]);
        let from = (((y - PAD) / cell).floor() as usize).max(y0);
        let to = (((t + PAD) / cell).floor() as usize).min(y0 + rows.len() - 1);
        for j in from..=to {
            let f = &mut rows[j - y0];
            if t - y > 1e-7 {
                let at = |u: f32| x + (z - x) * ((u - y) / (t - y)).clamp(0., 1.);
                f.extend(at(j as f32 * cell - PAD));
                f.extend(at((j + 1) as f32 * cell + PAD));
            } else {
                f.extend(x);
                f.extend(z);
            }
        }
    }
    rows.iter()
        .all(|s| s.l <= s.r && s.l.is_finite() && s.r.is_finite())
        .then_some((y0, rows))
}

struct Board {
    origin: [f32; 2],
    width: f32,
    cell: f32,
    gap: Vec<Vec<Span>>,
}
impl Board {
    fn new(p: &SPProblem, cell: f32, pockets: bool) -> Option<Self> {
        let bb = p.layout().container().outer_cd().bbox();
        let width = bb.width() - 2. * PAD;
        let h = ((bb.height() - 2. * PAD) / cell).floor() as usize;
        if !(2..=2048).contains(&h) || width <= 0. {
            return None;
        }
        let mut b = Self {
            origin: [bb.x_min + PAD, bb.y_min + PAD],
            width,
            cell,
            gap: vec![vec![Span { l: 0., r: width }]; h],
        };
        // Keep the CPU seed independent of how a CUDA lane uses a
        // fragmented cavity. The two paths can explore different fills.
        if pockets {
            let mut raster = cells::Cells::default();
            for (_, pi) in p.layout().placed_items().iter() {
                raster.mark(&mut b, pi.shape())?;
            }
        } else {
            for (_, pi) in p.layout().placed_items().iter() {
                let (y, spans) = across(pi.shape(), b.origin, cell, h)?;
                b.paint(0., y, &spans);
            }
        }
        Some(b)
    }
    // Mark only the actual pose after translation refinement.
    fn paint(&mut self, x: f32, y: usize, mask: &[Span]) {
        for (i, s) in mask.iter().enumerate() {
            let spans = &mut self.gap[y + i];
            let l = x + s.l;
            let r = x + s.r;
            let mut j = spans.partition_point(|a| a.r <= l);
            while j < spans.len() && spans[j].l < r {
                let a = spans[j];
                let keep_l = l - a.l > 0.05;
                let keep_r = a.r - r > 0.05;
                if keep_l && keep_r {
                    spans[j].r = l;
                    spans.insert(j + 1, Span { l: r, r: a.r });
                    break;
                }
                if keep_l {
                    spans[j].r = l;
                    j += 1;
                    continue;
                }
                if keep_r {
                    spans[j].l = r;
                    break;
                }
                spans.remove(j);
            }
        }
    }
    // A later interval can invalidate an earlier one. After a jump
    // cycle over all slabs again before accepting a position.
    fn search(&self, t: &mut [Mask], weight: f32, until: Instant) -> Option<(usize, usize, f32)> {
        let mut best = None;
        let mut cost = f32::INFINITY;
        for (k, m) in t.iter_mut().enumerate() {
            if Instant::now() >= until {
                return None;
            }
            for (y, x0) in m.first.iter_mut().enumerate() {
                if y % 128 == 0 && Instant::now() >= until {
                    return None;
                }
                let fixed = m.w + weight * y as f32 * self.cell;
                if fixed + *x0 >= cost {
                    continue;
                }
                let mut x = *x0;
                let mut valid = 0;
                let mut idx = 0;
                let mut guard = 0;
                while valid < m.mask.len() {
                    let i = m.order[idx];
                    let s = m.mask[i];
                    let row = &self.gap[y + i];
                    let lo = row.partition_point(|q| q.r < x + s.r);
                    let Some(q) = row[lo..].iter().find(|q| q.width() >= s.width()) else {
                        x = f32::INFINITY;
                        break;
                    };
                    // PAD covers roundoff in these local f32 coordinates.
                    // The translation is always checked on the actual shape.
                    if q.l > x + s.l + 0.0008 {
                        x = (q.l - s.l).max(x + 0.0005);
                        valid = 0;
                        if fixed + x >= cost || x + m.w > self.width {
                            break;
                        }
                    }
                    valid += 1;
                    idx = if idx + 1 == m.order.len() { 0 } else { idx + 1 };
                    guard += 1;
                    if guard > 16384 {
                        x = f32::INFINITY;
                        break;
                    }
                }
                // Free intervals only shrink while placing copies. This
                // cursor remains a lower bound even for a pruned row.
                *x0 = x;
                if valid == m.mask.len() && fixed + x < cost && x + m.w <= self.width {
                    cost = fixed + x;
                    best = Some((k, y, x));
                }
            }
        }
        best
    }
}
struct Mask {
    offset: [f32; 2],
    w: f32,
    theta: f32,
    mask: Vec<Span>,
    order: Vec<usize>,
    first: Vec<f32>,
}
fn templates(p: &SPProblem, b: &Board, kind: usize) -> Vec<Mask> {
    let it = p.instance().item(kind);
    let angles = match it.allowed_orientations().rotations() {
        RotationRange::None => vec![0.],
        RotationRange::Discrete(a) => a.to_vec(),
        RotationRange::Continuous => (0..4).map(|i| i as f32 * std::f32::consts::FRAC_PI_2).collect(),
    };
    angles
        .into_iter()
        .filter_map(|theta| {
            let shape = it
                .shape_cd()
                .transform_clone(&DTransformation::new(theta, (0., 0.)).compose());
            let bb = shape.bbox();
            let offset = [bb.x_min - 2. * PAD, bb.y_min - 2. * PAD];
            let w = bb.x_max - offset[0] + PAD;
            let h = ((bb.y_max - offset[1] + PAD) / b.cell).floor() as usize + 1;
            if h > b.gap.len() || w > b.width {
                return None;
            }
            let (start, mask) = across(&shape, offset, b.cell, h)?;
            if start != 0 || mask.len() != h {
                return None;
            }
            let mut order = vec![];
            let widest = (0..h).max_by(|&i, &j| mask[i].width().total_cmp(&mask[j].width()))?;
            for i in [widest, (h - 1) / 2, 0, h - 1, h / 4, 3 * h / 4, h / 8, h * 7 / 8] {
                if !order.contains(&i) {
                    order.push(i);
                }
            }
            let count = order.len();
            for i in 0..h {
                if !order[..count].contains(&i) {
                    order.push(i)
                }
            }
            Some(Mask {
                offset,
                w,
                theta,
                mask,
                order,
                first: vec![0.; b.gap.len() + 1 - h],
            })
        })
        .collect()
}
impl super::Engine<'_> {
    /// Keep the best ordered panel stack and search only the loose pieces.
    /// Each allowed orientation of a piece has its own continuous-x cursor.
    pub(super) fn sliced_fill(
        &self,
        n: usize,
        catalog: &crate::rows::Catalog,
        rank: usize,
        cell: f32,
        bound: f32,
        end: Instant,
    ) -> anyhow::Result<Option<SPProblem>> {
        use super::{SampleEval, fixed};
        use sparrow::eval::sample_eval::SampleEvaluator;
        use sparrow::sample::coord_descent::{CDConfig, refine_coord_desc};

        let mut prob = SPProblem::new(self.instance.clone())?;
        prob.change_strip_width(1.22 * self.target_width)?;
        let mut rem = self.row_counts(n);
        if Instant::now() >= end
            || crate::rows::build(&mut prob, &mut rem, catalog, rank.saturating_sub(1)).is_none()
        {
            return Ok(None);
        }
        let Some(mut board) = Board::new(&prob, cell, false) else {
            return Ok(None);
        };
        let mut rng = self.rng.clone();
        for &kind in &self.set_items {
            let count = std::mem::take(&mut rem[kind]);
            if count == 0 {
                continue;
            }
            if Instant::now() >= end {
                return Ok(None);
            }
            let mut masks = templates(&prob, &board, kind);
            // Reuse the orientation at the origin for the exact translation
            // evaluator. These cursors live only until this type is exhausted.
            let item = prob.instance().item(kind);
            let shapes = masks
                .iter()
                .map(|m| {
                    item.shape_cd()
                        .transform_clone(&DTransformation::new(m.theta, (0., 0.)).compose())
                })
                .collect::<Vec<_>>();
            for _ in 0..count {
                let Some((k, y, x)) = board.search(&mut masks, 0.06, end) else {
                    return Ok(None);
                };
                let m = &masks[k];
                let tx = board.origin[0] + x - m.offset[0];
                let ty = board.origin[1] + y as f32 * cell - m.offset[1];
                let pose = DTransformation::new(m.theta, (tx, ty));
                let mut evaluator = fixed::Translation::new(prob.layout(), &shapes[k], m.theta);
                let eval = evaluator.evaluate_sample(pose, None);
                if !matches!(eval, SampleEval::Clear { .. }) {
                    return Ok(None);
                }
                let cd = CDConfig {
                    t_step_init: cell,
                    t_step_limit: 0.05,
                    r_step_init: 0.,
                    r_step_limit: 0.,
                    wiggle: false,
                };
                let dt = refine_coord_desc((pose, eval), &mut evaluator, cd, &mut rng).0;
                let placed = prob.place_item(SPPlacement {
                    item_idx: kind,
                    d_transf: dt,
                });
                let shape = prob.layout().placed_items()[placed].shape();
                if shape.bbox().x_max >= bound {
                    return Ok(None);
                }
                let Some((row, spans)) = across(shape, board.origin, cell, board.gap.len()) else {
                    return Ok(None);
                };
                board.paint(0., row, &spans);
            }
        }
        if Instant::now() >= end
            || !prob.layout().is_collision_free()
            || prob.layout().placed_items().len() != n * self.set_items.len()
        {
            return Ok(None);
        }
        prob.fit_strip()?;
        Ok((prob.strip_width() < bound).then_some(prob))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::Duration;
    fn mask(rows: &[(f32, f32)]) -> Mask {
        Mask {
            mask: rows.iter().map(|&(l, r)| Span { l, r }).collect(),
            order: (0..rows.len()).collect(),
            first: vec![0.],
            offset: [0., 0.],
            w: rows.iter().map(|e| e.1).fold(0., f32::max),
            theta: 0.,
        }
    }
    fn board(h: usize) -> Board {
        Board {
            origin: [0., 0.],
            width: 100.,
            cell: 2.,
            gap: vec![vec![Span { l: 0., r: 100. }]; h],
        }
    }
    #[test]
    fn a_new_block_can_split_then_join_existing_obstacles() {
        let mut b = board(1);
        b.paint(0., 0, &[Span { l: 4., r: 17. }]);
        b.paint(10., 0, &[Span { l: 13., r: 18. }]);
        assert_eq!(b.gap[0].len(), 3);
        b.paint(0., 0, &[Span { l: 12., r: 34. }]);
        assert_eq!(b.gap[0].len(), 2);
        assert_eq!(b.gap[0][0].r, 4.);
        assert_eq!(b.gap[0][1].l, 34.);
        b.paint(0., 0, &[Span { l: 0., r: 100. }]);
        assert!(b.gap[0].is_empty());
    }
    #[test]
    fn a_later_slab_must_recheck_the_first_one() {
        let mut b = board(3);
        b.paint(0., 0, &[Span { l: 12., r: 21.5 }]);
        b.paint(0., 1, &[Span { l: 0., r: 13. }]);
        let mut m = [mask(&[(0., 10.), (1., 11.), (3., 9.)])];
        let end = Instant::now() + Duration::from_secs(1);
        assert_eq!(b.search(&mut m, 0., end), Some((0, 0, 21.5)));
        b.paint(0., 1, &[Span { l: 31., r: 89.75 }]);
        assert_eq!(b.search(&mut m, 0., end), Some((0, 0, 88.75)));
        b.paint(0., 2, &[Span { l: 92., r: 100. }]);
        assert_eq!(b.search(&mut m, 0., end), None);
        assert_eq!(board(3).search(&mut m, 0., Instant::now()), None);
    }
    #[test]
    fn search_matches_an_integer_oracle_on_integer_inputs() {
        use rand::{RngExt, SeedableRng};
        let mut rng = rand::rngs::Xoshiro256PlusPlus::seed_from_u64(83);
        let end = Instant::now() + Duration::from_secs(3);
        for _ in 0..80 {
            let mut b = board(6);
            let mut m = mask(&[(0., 4.), (2., 8.), (1., 5.)]);
            m.first.resize(4, 0.);
            let mut m = [m];
            for _ in 0..20 {
                let y = rng.random_range(0..6);
                let x = rng.random_range(0..92) as f32;
                b.paint(
                    x,
                    y,
                    &[Span {
                        l: 0.,
                        r: rng.random_range(1..9) as f32,
                    }],
                );
                let mut best = f32::INFINITY;
                for dy in 0..4 {
                    let valid = |dx: f32| {
                        m[0].mask.iter().enumerate().all(|(i, s)| {
                            b.gap[dy + i].iter().any(|q| q.l <= dx + s.l && q.r >= dx + s.r)
                        })
                    };
                    if let Some(dx) = (0..=92).find(|&dx| valid(dx as f32)) {
                        best = best.min(dx as f32 + dy as f32 * 0.5);
                    }
                }
                let cost = b
                    .search(&mut m, 0.25, end)
                    .map_or(f32::INFINITY, |(_, y, x)| x + 0.5 * y as f32);
                assert_eq!(cost, best);
            }
        }
    }
}

#[cfg(iu_cuda)]
mod slots;
