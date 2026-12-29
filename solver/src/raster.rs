//! Zero-overlap translations of a conservatively rasterized item against a strip.
//! Each bit of a search word represents a different horizontal translation.

use jagua_rs::entities::Item;
use jagua_rs::geometry::DTransformation;
use jagua_rs::geometry::geo_enums::RotationRange;
use jagua_rs::geometry::geo_traits::Transformable;
use jagua_rs::geometry::primitives::{Point, SPolygon};
use jagua_rs::probs::spp::entities::SPProblem;
use std::sync::{Arc, OnceLock};
use std::time::Instant;

const CELL: f64 = 3.0;
// mm. Guards raster arithmetic and the f32 rotate/translate roundtrip on a standard sheet.
const PAD: f64 = 0.003;
const LOW_WEIGHT: f64 = 0.06;

type Span = (usize, usize); // Inclusive x-cell interval.

// Mark all cells touched by an edge, plus the even-odd interior on each row's midline.
// Any intersected cell missed by the edges is wholly interior. Merging per row
// preserves multiple disjoint intervals in concave pieces.
fn cover(
    points: &[Point],
    origin: [f64; 2],
    width: usize,
    height: usize,
) -> (usize, Vec<Vec<Span>>) {
    let pts: Vec<_> = points
        .iter()
        .map(|p| {
            (
                (f64::from(p.0) - origin[0]) / CELL,
                (f64::from(p.1) - origin[1]) / CELL,
            )
        })
        .collect();
    let eps = PAD / CELL;
    let row_index = |v: f64| (v.floor() as isize).clamp(0, height as isize) as usize;
    let y0 = row_index(pts.iter().map(|p| p.1).fold(f64::INFINITY, f64::min) - eps);
    let end = row_index(pts.iter().map(|p| p.1).fold(f64::NEG_INFINITY, f64::max) + eps + 1.0);
    let mut rows = Vec::with_capacity(end - y0);
    let mut crossings = Vec::new();
    for y in y0..end {
        let mut spans = Vec::new();
        let mut add = |a: f64, b: f64| {
            let lo = (a.min(b) - eps).floor() as isize;
            let hi = (a.max(b) + eps).floor() as isize;
            if hi >= 0 && lo < width as isize {
                spans.push((lo.max(0) as usize, (hi as usize).min(width - 1)));
            }
        };
        crossings.clear();
        let mid = y as f64 + 0.5;
        let slab_lo = y as f64 - eps;
        let slab_hi = y as f64 + 1.0 + eps;
        for (i, &(ax, ay)) in pts.iter().enumerate() {
            let (bx, by) = pts[(i + 1) % pts.len()];
            if ay.min(by) > slab_hi || ay.max(by) < slab_lo {
                continue;
            }
            if ay == by {
                add(ax, bx);
                continue;
            }
            let x_at = |v: f64| ax + (bx - ax) * ((v - ay) / (by - ay)).clamp(0.0, 1.0);
            add(x_at(slab_lo), x_at(slab_hi));
            if (ay > mid) != (by > mid) {
                crossings.push(x_at(mid));
            }
        }
        crossings.sort_unstable_by(f64::total_cmp);
        for pair in crossings.chunks_exact(2) {
            add(pair[0], pair[1]);
        }
        spans.sort_unstable();
        let mut merged: Vec<Span> = Vec::with_capacity(spans.len());
        for (a, b) in spans {
            if let Some(last) = merged.last_mut()
                && a <= last.1 + 1
            {
                last.1 = last.1.max(b);
            } else {
                merged.push((a, b));
            }
        }
        rows.push(merged);
    }
    (y0, rows)
}

/// Immutable masks are valid for the same item and grid dimensions.
/// Each new layout gets private cursors, starting at the first word.
#[derive(Default)]
pub struct Templates(OnceLock<(usize, usize, Vec<Mask>)>);

impl Templates {
    pub fn for_grid(&self, item: &Item, grid: &Grid) -> Vec<Mask> {
        let (w,h,masks) = self.0.get_or_init(|| {
            (grid.width, grid.height, Mask::rotations(item, grid))
        });
        if (*w,*h) == (grid.width,grid.height) {
            masks.clone()
        } else {
            Mask::rotations(item, grid)
        }
    }
}

#[derive(Clone)]
pub struct Mask {
    angle: f32,
    rotated: Option<Arc<SPolygon>>,
    // Vector from the rotated item's local origin to its raster origin.
    origin: [f64; 2],
    extent_x: f64,
    width: usize,
    // This mask is reused on one monotonically growing occupancy grid.
    // Words completely rejected at every y stay impossible for later copies.
    first_word: usize,
    rows: Arc<[Vec<Span>]>,
    // Cheap necessary tests. Remaining bits always receive a full row-span check.
    probes: Arc<[(usize, usize)]>,
    outline: Arc<OnceLock<Vec<[isize; 4]>>>,
}

impl Mask {
    /// Erode only a provisional footprint. Use the original raster
    /// bounds at the walls. Each axis neighbor must still be covered.
    pub(crate) fn inset(&mut self,depth:usize) {
        let h=self.rows.len();
        for _ in 0..depth.min(self.width.min(h)/5) {
            let mut next=vec![Vec::new();h];
            for y in 1..h-1 {
                for &(a,b) in &self.rows[y] {
                    if b<a+2 {continue;}
                    for &(p,q) in &self.rows[y-1] {
                        let (l,r)=((a+1).max(p),(b-1).min(q));
                        if l>r {continue;}
                        for &(u,v) in &self.rows[y+1] {
                            let (x,z)=(l.max(u),r.min(v));
                            if x<=z {next[y].push((x,z));}
                        }
                    }
                }
            }
            if next.iter().all(Vec::is_empty) {break;}
            self.rows=next.into();
        }
        let mut sample=vec![];
        for k in [4,2,6,1,7,3,5] {
            let y=(h-1)*k/8;
            for &(a,b) in &self.rows[y] {
                sample.extend([((a+b)/2,y),(a,y),(b,y)]);
            }
        }
        self.probes=sample.into();
        self.outline=Arc::default();
        self.first_word=0;
    }

    pub(crate) fn rotated(masks:&[Self], angle:f32) -> Option<&SPolygon> {
        masks.iter().find(|m| m.angle==angle)?.rotated.as_deref()
    }


    /// Sample both sides of occupied spans along both axes. These
    /// samples only score already clear placements. They never replace
    /// the full mask check or collision test.
    fn outline(&self) -> &[[isize; 4]] {
        self.outline.get_or_init(|| {
            let mut out = Vec::new();
            let h = self.rows.len();
            let step = self.width.max(h).div_ceil(20).max(1);
            for y in (0..h).step_by(step) {
                for &(a, b) in &self.rows[y] {
                    out.push([a as isize, y as isize, -1, 0]);
                    out.push([b as isize, y as isize, 1, 0]);
                }
            }
            for x in (0..self.width).step_by(step) {
                let hit = |r: &Vec<Span>| r.iter().any(|&(a,b)| a <= x && x <= b);
                if let Some(lo) = self.rows.iter().position(hit)
                    && let Some(hi) = self.rows.iter().rposition(hit)
                {
                    out.push([x as isize, lo as isize, 0, -1]);
                    out.push([x as isize, hi as isize, 0, 1]);
                }
            }
            out
        })
    }

    pub fn rotations(item: &Item, grid: &Grid) -> Vec<Self> {
        let angles = match item.allowed_orientations().rotations() {
            RotationRange::None => &[0.0][..],
            RotationRange::Discrete(angles) => angles,
            RotationRange::Continuous => return Vec::new(),
        };
        angles
            .iter()
            .filter_map(|&angle| {
                let shape = item
                    .shape_cd()
                    .transform_clone(&DTransformation::new(angle, (0.0, 0.0)).compose());
                let bb = shape.bbox();
                let origin = [
                    f64::from(bb.x_min) - 2.0 * PAD,
                    f64::from(bb.y_min) - 2.0 * PAD,
                ];
                let extent_x = f64::from(bb.x_max) - origin[0];
                let width = ((extent_x + PAD) / CELL).floor() as usize + 1;
                let height = ((f64::from(bb.y_max) - origin[1] + PAD) / CELL).floor() as usize + 1;
                if width > grid.width || height > grid.height {
                    return None;
                }
                let (_, rows) = cover(shape.vertices(), origin, width, height);
                let mut probes = Vec::new();
                for i in [4, 0, 8, 2, 6, 1, 7, 3, 5] {
                    let y = (rows.len() - 1) * i / 8;
                    for &(a, b) in &rows[y] {
                        for x in [(a + b) / 2, a, b] {
                            if !probes.contains(&(x, y)) {
                                probes.push((x, y));
                            }
                        }
                    }
                }
                Some(Self {
                    angle,
                    origin,
                    extent_x,
                    width,
                    first_word: 0,
                    rows: rows.into(),
                    rotated:Some(Arc::new(shape)),
                    probes: probes.into(),
                    outline: Arc::default(),
                })
            })
            .collect()
    }
}

/// Envelope overlap and length increment, adapted from the
/// hybrid position strategy of Fang et al. (2024). Bounding
/// boxes rank clear candidates only, never decide feasibility.
#[derive(Default, Clone)]
struct Envelopes {
    right: f64,
    boxes: Vec<[f64;4]>,
}

impl Envelopes {
    fn include(&mut self, bounds: [f64;4]) {
        self.right = self.right.max(bounds[2]);
        self.boxes.push(bounds);
    }

    fn penalty(&self, [x,y,w,h]: [f64;4]) -> f64 {
        let (right,top) = (x+w,y+h);
        let mut shared = 0.;
        for &[x0,y0,x1,y1] in &self.boxes {
            if x0 >= right || y0 >= top || x1 <= x || y1 <= y { continue; }
            shared += (x1.min(right) - x0.max(x)) * (y1.min(top) - y0.max(y));
        }
        let unmatched = (1. - shared / (w*h).max(1e-9)).max(0.);
        1.75 * (right-self.right).max(0.) + unmatched * h.min(w).min(150.)
    }
}

#[derive(Clone)]
pub struct Grid {
    envelopes: Option<Envelopes>,
    width: usize,
    height: usize,
    stride: usize,
    origin: [f64; 2],
    words: Vec<u64>,
}

fn low_bits(n: usize) -> u64 {
    if n == 64 { u64::MAX } else { (1 << n) - 1 }
}

impl Grid {
    pub fn new(prob: &SPProblem) -> Option<Self> {
        Self::with_envelopes(prob, false)
    }

    pub fn with_envelopes(prob: &SPProblem, track: bool) -> Option<Self> {
        let bounds = prob.layout().container().outer_cd().bbox();
        let width = (f64::from(bounds.width()) / CELL).floor() as usize;
        let height = (f64::from(bounds.height()) / CELL).floor() as usize;
        if !(1..=4096).contains(&width) || !(1..=1024).contains(&height) {
            return None;
        }
        let stride = width.div_ceil(64) + 1; // Zero sentinel for unaligned word reads.
        let mut grid = Self {
            width,
            height,
            stride,
            origin: [bounds.x_min as f64, bounds.y_min as f64],
            words: vec![0; stride * height],
            envelopes: track.then(Envelopes::default),
        };
        for placed in prob.layout().placed_items().values() {
            grid.add(placed.shape());
        }
        Some(grid)
    }

    pub fn add(&mut self, shape: &SPolygon) {
        if let Some(env) = &mut self.envelopes {
            let bb = shape.bbox();
            env.include([
                f64::from(bb.x_min) - self.origin[0], f64::from(bb.y_min) - self.origin[1],
                f64::from(bb.x_max) - self.origin[0], f64::from(bb.y_max) - self.origin[1],
            ]);
        }
        let (y0, rows) = cover(shape.vertices(), self.origin, self.width, self.height);
        for (dy, row) in rows.iter().enumerate() {
            let base = (y0 + dy) * self.stride;
            for &(a, b) in row {
                for i in a / 64..=b / 64 {
                    let lo = a.saturating_sub(64 * i);
                    let len = (b - 64 * i + 1).min(64) - lo;
                    self.words[base + i] |= low_bits(len) << lo;
                }
            }
        }
    }

    /// Peel one cell from each exposed side of occupied runs. This
    /// relaxed map is for proposing a displacement during overlap repair.
    /// It cannot certify a placement.
    pub(crate) fn erode(&mut self) {
        let old = self.words.clone();
        for y in 0..self.height {
            let base = y * self.stride;
            for x in 0..self.stride - 1 {
                let i = base + x;
                let v = old[i];
                let l = if x == 0 { 1 } else { old[i-1] >> 63 };
                let r = old[i+1] << 63;
                let above = if y == 0 { v } else { old[i-self.stride] };
                let below = if y + 1 < self.height { old[i+self.stride] } else { v };
                self.words[i] = v & ((v << 1) | l) & ((v >> 1) | r) & above & below;
            }
        }
    }

    #[inline]
    fn word(&self, x: usize, y: usize) -> u64 {
        let i = y * self.stride + x / 64;
        let shift = x % 64;
        if shift == 0 {
            self.words[i]
        } else {
            self.words[i] >> shift | self.words[i + 1] << (64 - shift)
        }
    }

    /// If a mask span [a,b] hits cell x+t, every origin from x to
    /// x+t-a still covers that cell. Return the number of translations
    /// eliminated by the rightmost witness in the first colliding word.
    fn blocked_run(&self, mask: &Mask, x: usize, y: usize) -> Option<usize> {
        for (dy, row) in mask.rows.iter().enumerate() {
            for &(a, b) in row {
                for k in (a..=b).step_by(64) {
                    let hits = self.word(x + k, y + dy) & low_bits((b - k + 1).min(64));
                    if hits != 0 {
                        return Some(k - a + 64 - hits.leading_zeros() as usize);
                    }
                }
            }
        }
        None
    }

    pub fn best(&self, masks: &mut [Mask], deadline: Instant) -> Option<DTransformation> {
        self.best_weighted(masks, deadline, LOW_WEIGHT)
    }

    pub fn best_weighted(&self, masks: &mut [Mask], deadline: Instant, weight: f64) -> Option<DTransformation> {
        self.search::<false>(masks, deadline, weight, 0.0)
    }

    // Penalize rows that leave a strip of unused material around
    // their perimeter. A contact on the neighboring cell is best.
    // Give partial credit within a few cells of the contour.
    fn open_edges(&self, mask: &Mask, x: usize, y: usize) -> f64 {
        let mut exposed = 0;
        let samples = mask.outline();
        for &[a,b,dx,dy] in samples {
            for distance in [1, 2, 4] {
                let px = (x as isize + a + dx * distance) as usize;
                let py = (y as isize + b + dy * distance) as usize;
                if px >= self.width || py >= self.height
                    || self.words[py * self.stride + px / 64] & (1u64 << (px % 64)) != 0
                {
                    break;
                }
                exposed += 1;
            }
        }
        let size = (mask.width.min(mask.rows.len()) as f64 * CELL).min(150.0);
        size * f64::from(exposed) / (3 * samples.len()).max(1) as f64
    }

    pub fn best_fitted(
        &self, masks: &mut [Mask], deadline: Instant, weight: f64, contour: f64,
    ) -> Option<DTransformation> {
        if contour > 0.0 {
            self.search::<true>(masks, deadline, weight, contour)
        } else {
            self.search::<false>(masks, deadline, weight, 0.0)
        }
    }

    fn search<const FIT: bool>(
        &self, masks: &mut [Mask], deadline: Instant, weight: f64, contour: f64,
    ) -> Option<DTransformation> {
        let mut best = None;
        let mut cost = f64::INFINITY;
        for mask in masks {
            let max_x = self.width - mask.width;
            for x0 in (mask.first_word..=max_x).step_by(64) {
                if Instant::now() >= deadline {
                    return None;
                }
                let min_cost = mask.extent_x + x0 as f64 * CELL;
                if min_cost >= cost {
                    break;
                }
                let mut excluded = x0 == mask.first_word;
                for y in 0..=self.height - mask.rows.len() {
                    let row_cost = min_cost + weight * (y as f64 * CELL);
                    if row_cost >= cost {
                        excluded = false;
                        break;
                    }
                    let mut offsets = low_bits((max_x - x0 + 1).min(64));
                    for &(dx, dy) in mask.probes.iter() {
                        offsets &= !self.word(x0 + dx, y + dy);
                        if offsets == 0 {
                            break;
                        }
                    }
                    while offsets != 0 {
                        let bit = offsets.trailing_zeros() as usize;
                        let score = row_cost + bit as f64 * CELL;
                        if score >= cost {
                            excluded = false;
                            break;
                        }
                        let x = x0 + bit;
                        if let Some(run) = self.blocked_run(mask, x, y) {
                            offsets &= !low_bits((bit + run).min(64));
                            continue;
                        }
                        let score = if FIT {
                            let gap = if let Some(env) = &self.envelopes {
                                env.penalty([x as f64 * CELL, y as f64 * CELL,
                                    mask.extent_x, mask.rows.len() as f64 * CELL])
                            } else {
                                self.open_edges(mask, x, y)
                            };
                            score + contour * gap
                        } else { score };
                        if score >= cost {
                            excluded = false;
                            break;
                        }
                        let tx = self.origin[0] + x as f64 * CELL - mask.origin[0];
                        let ty = self.origin[1] + y as f64 * CELL - mask.origin[1];
                        best = Some(DTransformation::new(mask.angle, (tx as f32, ty as f32)));
                        excluded = false;
                        cost = score;
                        break;
                    }
                }
                if excluded {
                    mask.first_word += 64;
                }
            }
        }
        best
    }
}

// Rank candidate openings using the coverage of small obstacles. Only
// the copies intersecting the proposed mask need to be reinserted.
// Inspired by the pose-induced neighborhoods in GeoNest (arXiv:2609.38863).
struct Candidate {
    score: usize,
    mask: usize,
    x: usize,
    y: usize,
}

fn overlap(mask: &Mask, x: usize, y: usize, grid: &Grid, limit: usize) -> usize {
    let mut hits = 0;
    for (dy, row) in mask.rows.iter().enumerate().step_by(2) {
        for &(a,b) in row {
            for k in (a..=b).step_by(64) {
                let bits = grid.word(x+k,y+dy) & low_bits((b-k+1).min(64));
                hits += bits.count_ones() as usize;
            }
        }
        if hits >= limit { break; }
    }
    hits
}

impl Grid {
    /// Propose positions which avoid the fixed part of the layout and
    /// displace little area of the movable part. Keep different parts of
    /// the sheet represented even when one bay has many equivalent poses.
    pub(crate) fn openings(
        &self, loose: &Grid, masks: &[Mask], phase: usize, deadline: Instant,
    ) -> Vec<DTransformation> {
        let mut bins: Vec<Option<Candidate>> = (0..self.width.div_ceil(64)).map(|_|None).collect();
        for (id, mask) in masks.iter().enumerate() {
            let max_x = self.width - mask.width;
            let stride = (mask.rows.len() / 10).clamp(1, 5);
            for y in (phase % stride..=self.height-mask.rows.len()).step_by(stride) {
                if Instant::now()>=deadline { return Vec::new(); }
                for (i, bin) in bins.iter_mut().enumerate().take(1+max_x/64) {
                    if bin.as_ref().is_some_and(|c|c.score==0) { continue; }
                    let x0 = 64*i;
                    let mut offsets = low_bits((max_x-x0+1).min(64));
                    for &(dx,dy) in mask.probes.iter() {
                        offsets &= !self.word(x0+dx,y+dy);
                        if offsets==0 { break; }
                    }
                    while offsets!=0 {
                        let bit = offsets.trailing_zeros() as usize;
                        let x = x0+bit;
                        if let Some(blocked)=self.blocked_run(mask,x,y) {
                            offsets &= !low_bits((bit+blocked).min(64));
                            continue;
                        }
                        let limit = bin.as_ref().map_or(usize::MAX,|c|c.score);
                        let score = overlap(mask,x,y,loose,limit);
                        if score<limit {
                            *bin = Some(Candidate { score, mask: id, x, y });
                        }
                        if score==0 { break; }
                        offsets &= !low_bits((bit+(mask.width/5).max(3)).min(64));
                    }
                }
            }
        }
        let mut best: Vec<_> = bins.into_iter().flatten().collect();
        best.sort_by_key(|c| c.score);
        best.into_iter().take(10).map(|c| {
            let m = &masks[c.mask];
            let x = self.origin[0] + c.x as f64*CELL - m.origin[0];
            let y = self.origin[1] + c.y as f64*CELL - m.origin[1];
            DTransformation::new(m.angle,(x as f32,y as f32))
        }).collect()
    }

    /// Mark only copies that share a covered cell with the trial shape.
    pub(crate) fn intersects(&self, shape: &SPolygon) -> bool {
        let (y0, rows) = cover(shape.vertices(), self.origin, self.width, self.height);
        rows.iter().enumerate().any(|(dy,row)|row.iter().any(|&(a,b)| {
            (a..=b).step_by(64).any(|k|
                self.word(k,y0+dy) & low_bits((b-k+1).min(64)) != 0)
        }))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::Duration;

    #[test]
    fn soft_pocket_crosses_word_boundary() {
        let mut g = Grid { envelopes: None, width: 128, height: 3, stride: 3,
            origin: [0.;2], words: vec![0;9] };
        for row in g.words.chunks_mut(3) {
            row[0] = 3 << 62;
            row[1] = 3;
        }
        g.erode();
        assert_eq!(g.word(62,1) & 15, 6);
        g.erode();
        assert_eq!(g.word(62,1) & 15, 0);
    }

    #[test]
    fn tighter_envelopes_have_smaller_cost() {
        let mut env = Envelopes::default();
        env.include([0.,0.,10.,10.]);
        env.include([5.,0.,15.,10.]);
        assert_eq!(env.penalty([5.,0.,5.,5.]),0.);
        assert!(env.penalty([12.,0.,5.,5.]) > env.penalty([7.,10.,5.,5.]));
    }

    #[test]
    fn outer_cover_preserves_concavity_and_subpixel_edges() {
        // Two legs and a bridge; one leg ends inside a row and is thinner than a cell.
        let polygon = [
            (1., 1.),
            (2., 1.),
            (2., 28.),
            (23., 28.),
            (23., 5.),
            (29., 5.),
            (29., 32.),
            (1., 32.),
        ]
        .map(|(x, y)| Point(x, y));
        let (first, rows) = cover(&polygon, [0., 0.], 10, 11);
        assert_eq!(first, 0);
        assert_eq!(rows[0], [(0, 0)]);
        assert_eq!(rows[4], [(0, 0), (7, 9)]);
        assert_eq!(rows[9], [(0, 9)]);
        let triangle = [Point(0.1, 0.1), Point(8.8, 2.9), Point(8.9, 2.9)];
        assert_eq!(cover(&triangle, [0., 0.], 4, 1).1[0], [(0, 2)]);
    }

    #[test]
    fn inset_preserves_mask_dimensions_and_uses_only_covered_cells() {
        let rows=vec![vec![(0usize,10usize)];10];
        let mut mask=Mask {
            angle:0.,rotated:None,origin:[0.;2],extent_x:32.,width:11,
            first_word:64,rows:rows.clone().into(),probes:vec![(0,0)].into(),outline:Arc::default(),
        };
        let original=mask.clone();
        mask.inset(2);
        assert_eq!(original.rows.as_ref(),rows);
        assert_eq!(mask.first_word,0);
        assert_eq!(mask.rows.len(),10);
        assert_eq!(mask.width,11);
        assert_eq!(mask.rows[5],vec![(2,8)]);
        assert!(mask.rows[0].is_empty());
        assert!(mask.rows[8].is_empty());
        assert!(mask.probes.iter().all(|&(x,y)|mask.rows[y].iter().any(|&(a,b)|a<=x&&x<=b)));
    }

    #[test]
    fn word_search_matches_scalar_correlation_across_boundaries() {
        let mut grid = Grid {
            width: 158,
            height: 19,
            stride: 4,
            origin: [0., 0.],
            words: vec![0; 76],
            envelopes: None,
        };
        let mut mask = Mask {
            rotated:None,
            angle: 0.,
            origin: [0., 0.],
            extent_x: 70.0 * CELL,
            width: 70,
            first_word: 0,
            rows: vec![vec![(3, 66)], vec![(0, 5), (68, 69)], vec![(1, 67)]].into(),
            probes: vec![(3, 0), (69, 1)].into(),
            outline: Arc::default(),
        };
        assert!(grid.open_edges(&mask, 0, 0) < grid.open_edges(&mask, 40, 8));
        for seed in 0..12 {
            for y in 0..grid.height {
                for x in 0..grid.width {
                    let block = (x < 62 + seed && (x + y) % 4 != 0)
                        || (x * 7 + y * 17 + seed * 13) % 73 == 0;
                    let w = &mut grid.words[y * grid.stride + x / 64];
                    let pocket = (63 + seed..133 + seed).contains(&x) && (9..12).contains(&y);
                    if seed == 0 || (block && !pocket) {
                        *w |= 1 << (x % 64);
                    } else {
                        *w &= !(1 << (x % 64));
                    }
                }
            }
            let mut minimum = f64::INFINITY;
            for y in 0..=grid.height - mask.rows.len() {
                for x in 0..=grid.width - mask.width {
                    let free = mask.rows.iter().enumerate().all(|(dy, row)| {
                        row.iter().all(|&(a, b)| {
                            (a..=b).all(|dx| {
                                grid.words[(y + dy) * grid.stride + (x + dx) / 64]
                                    & (1 << ((x + dx) % 64))
                                    == 0
                            })
                        })
                    });
                    let blocked = grid.blocked_run(&mask, x, y);
                    assert_eq!(free, blocked.is_none());
                    if let Some(run) = blocked {
                        assert!(run >= 1);
                        for shift in 1..run.min(grid.width + 1 - mask.width - x) {
                            assert!(grid.blocked_run(&mask, x + shift, y).is_some());
                        }
                    }
                    if free {
                        minimum = minimum.min((x as f64 + LOW_WEIGHT * y as f64) * CELL);
                    }
                }
            }
            // Each seed starts a new grid. Repeat on the same grid to verify
            // that a cached prefix of blocked columns is never too long.
            mask.first_word = 0;
            let first = grid.best(
                std::slice::from_mut(&mut mask),
                Instant::now() + Duration::from_secs(1),
            );
            let dt = grid.best(
                std::slice::from_mut(&mut mask),
                Instant::now() + Duration::from_secs(1),
            );
            assert_eq!(minimum.is_finite(), seed > 0);
            assert_eq!(dt.is_some(), minimum.is_finite());
            assert_eq!(first.map(|t| t.translation()), dt.map(|t| t.translation()));
            if let Some(dt) = dt {
                let (x, y) = dt.translation();
                assert!((f64::from(x) + LOW_WEIGHT * f64::from(y) - minimum).abs() < 1e-6);
            }
        }
    }

    #[test]
    fn scores_across_word_boundaries() {
        let mut grid = Grid {
            width: 130, height: 3, stride: 4, origin: [0.,0.], words:vec![0;12],
            envelopes: None,
        };
        grid.words[0]=3u64<<62;
        grid.words[1]=7;
        grid.words[8]=1u64<<63;
        let mask = Mask {
            angle:0., rotated:None, origin:[0.;2], extent_x:18., width:6, first_word:0,
            rows:vec![vec![(0,5)],vec![(0,5)],vec![(1,4)]].into(),
            probes:vec![(0,0),(5,2)].into(), outline:Arc::default(),
        };
        assert_eq!(overlap(&mask,62,0,&grid,99),6);
        assert_eq!(overlap(&mask,65,0,&grid,99),2);
        assert_eq!(overlap(&mask,78,0,&grid,99),0);
        let mut fixed = grid;
        fixed.words.fill(0);
        let mut loose = Grid {
            width: 130, height: 3, stride: 4, origin: [0.,0.], words:vec![0;12],
            envelopes: None,
        };
        loose.words[0]=u64::MAX;
        let poses=fixed.openings(&loose,&[mask],0,Instant::now()+std::time::Duration::from_secs(1));
        assert_eq!(poses.len(),2);
        assert!(poses[0].translation().0 >= 64.*CELL as f32);
    }
}
