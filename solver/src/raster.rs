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
}

impl Mask {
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
                    probes: probes.into(),
                })
            })
            .collect()
    }
}

pub struct Grid {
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
        };
        for placed in prob.layout().placed_items().values() {
            grid.add(placed.shape());
        }
        Some(grid)
    }

    pub fn add(&mut self, shape: &SPolygon) {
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

    fn clear(&self, mask: &Mask, x: usize, y: usize) -> bool {
        for (dy, row) in mask.rows.iter().enumerate() {
            for &(a, b) in row {
                for k in (a..=b).step_by(64) {
                    if self.word(x + k, y + dy) & low_bits((b - k + 1).min(64)) != 0 {
                        return false;
                    }
                }
            }
        }
        true
    }

    pub fn best(&self, masks: &mut [Mask], deadline: Instant) -> Option<DTransformation> {
        self.best_weighted(masks, deadline, LOW_WEIGHT)
    }

    pub fn best_weighted(&self, masks: &mut [Mask], deadline: Instant, weight: f64) -> Option<DTransformation> {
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
                        if self.clear(mask, x, y) {
                            let tx = self.origin[0] + x as f64 * CELL - mask.origin[0];
                            let ty = self.origin[1] + y as f64 * CELL - mask.origin[1];
                            best = Some(DTransformation::new(mask.angle, (tx as f32, ty as f32)));
                            excluded = false;
                            cost = score;
                            break;
                        }
                        offsets &= offsets - 1;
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

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::Duration;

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
    fn word_search_matches_scalar_correlation_across_boundaries() {
        let mut grid = Grid {
            width: 158,
            height: 19,
            stride: 4,
            origin: [0., 0.],
            words: vec![0; 76],
        };
        let mut mask = Mask {
            angle: 0.,
            origin: [0., 0.],
            extent_x: 70.0 * CELL,
            width: 70,
            first_word: 0,
            rows: vec![vec![(3, 66)], vec![(0, 5), (68, 69)], vec![(1, 67)]].into(),
            probes: vec![(3, 0), (69, 1)].into(),
        };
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
                    assert_eq!(free, grid.clear(&mask, x, y));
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
}
