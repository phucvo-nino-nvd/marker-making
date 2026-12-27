//! A full-sheet incumbent for tiled searches and quadrilateral pieces. Each type gets a strip
//! containing homogeneous columns in either of two orientations. Complete-set demand is exact.
use crate::geom::Placed;
use crate::problem::{GAP, Problem, Shape};
use std::time::Instant;

const SPACE: f64 = GAP + 0.04;
const EDGE: f64 = 0.01;
// Less than half a unit at the ten decimal places used by the output format.
const ROUNDING: f64 = 4e-11;

fn touches_axis(size: [f64; 2], sheet: [f64; 2], axis: usize) -> bool {
    size[axis] > sheet[axis] - 2.0 * EDGE
        && size[axis] <= sheet[axis] + ROUNDING
        && size[1 - axis] <= sheet[1 - axis] + ROUNDING
}

pub fn applicable(problem: &Problem, blocks: usize) -> bool {
    if blocks > 1
        || problem
            .types
            .iter()
            .all(|t| matches!(&t.shape, Shape::Polygon(p) if p.len() == 4))
    {
        return true;
    }
    // Ordinary garment pieces are much smaller than the sheet's shorter side.
    // Avoid computing minimum-rectangle poses unless a tight fit is geometrically possible.
    let sheet = [problem.length, problem.width];
    problem.types.iter().enumerate().any(|(idx, t)| {
        let diameter_upper = match &t.shape {
            Shape::Circle(r) => 2.0 * r,
            Shape::Polygon(v) => {
                let (mut lo, mut hi) = (v[0], v[0]);
                for &[x, y] in v {
                    lo = [lo[0].min(x), lo[1].min(y)];
                    hi = [hi[0].max(x), hi[1].max(y)];
                }
                (hi[0] - lo[0]).hypot(hi[1] - lo[1])
            }
        };
        if diameter_upper < sheet[0].min(sheet[1]) - 2.0 * EDGE {
            return false;
        }
        poses(problem, idx, false)
            .iter()
            .any(|p| (0..2).any(|j| touches_axis(p.size, sheet, j)))
    })
}

/// Area certificate for inputs with integral sheet dimensions and axis-aligned integral
/// rectangles. With a 1 mm gap, dilation by 0.49 mm leaves the pieces disjoint.
/// Zero-gap orders can touch, so only their undilated area is a lower bound. Use a conservative
/// integer bound in hundredths of a millimetre, allowing 0.01 mm outside each sheet edge.
pub fn rectangle_set_bound(problem: &Problem) -> Option<u128> {
    const SCALE: u128 = 100;
    const R: u128 = if GAP >= 1.0 { 49 } else { 0 };
    let integral = |x: f64| x.is_finite() && x.fract() == 0.0 && x.abs() <= 1e9;
    if !integral(problem.length)
        || !integral(problem.width)
        || problem.length <= 0.0
        || problem.width <= 0.0
    {
        return None;
    }
    let l = problem.length as u128 * SCALE + 2;
    let w = problem.width as u128 * SCALE + 2;
    // A rounded rectangle has area L*W + 2r(L+W) + pi*r². Use 3 < pi < 4.
    let sheet_upper = l * w + 2 * R * (l + w) + 4 * R * R;
    let mut set_lower = 0u128;
    for piece in &problem.types {
        let Shape::Polygon(vertices) = &piece.shape else {
            return None;
        };
        // Coordinates up to 2^52 have exactly representable integral differences (<= 2^53).
        // Even the product of two such edge lengths scaled by 100 fits comfortably in u128.
        let exact_coordinate =
            |x: f64| x.is_finite() && x.fract() == 0.0 && x.abs() <= (1_u64 << 52) as f64;
        if vertices.len() != 4 || !vertices.iter().flatten().all(|&x| exact_coordinate(x)) {
            return None;
        }
        let edge = |i: usize| {
            let p = vertices[i];
            let q = vertices[(i + 1) % 4];
            [q[0] - p[0], q[1] - p[1]]
        };
        let [a, b, c, d] = [edge(0), edge(1), edge(2), edge(3)];
        let axis_rectangle = ((a[0] != 0.0 && a[1] == 0.0 && b[0] == 0.0 && b[1] != 0.0)
            || (a[0] == 0.0 && a[1] != 0.0 && b[0] != 0.0 && b[1] == 0.0))
            && c == [-a[0], -a[1]]
            && d == [-b[0], -b[1]];
        if !axis_rectangle {
            return None;
        }
        let x = (a[0].abs() + a[1].abs()) as u128 * SCALE;
        let y = (b[0].abs() + b[1].abs()) as u128 * SCALE;
        let lower = x * y + 2 * R * (x + y) + 3 * R * R;
        set_lower = set_lower.checked_add(lower.checked_mul(piece.quantity as u128)?)?;
    }
    sheet_upper.checked_div(set_lower)
}

#[derive(Clone, Copy)]
struct BoxPose {
    angle: f64,
    min: [f64; 2],
    size: [f64; 2],
}

fn poses(problem: &Problem, idx: usize, directional: bool) -> [BoxPose; 2] {
    let angles = if directional {
        [0.0; 2]
    } else {
        let base = problem.types[idx].min_rect_rotation_deg().to_radians();
        [base, base + std::f64::consts::FRAC_PI_2]
    };
    angles.map(|angle| {
        let [x0, y0, x1, y1] = Placed::new(problem, idx, angle, [0.0, 0.0]).bbox;
        BoxPose {
            angle,
            min: [x0, y0],
            size: [x1 - x0, y1 - y0],
        }
    })
}

#[derive(Clone, Copy)]
struct Column {
    capacity: usize,
    pitch: f64,
}

/// Minimise pitch[0]*x + pitch[1]*y subject to cap[0]*x + cap[1]*y >= need.
/// If A is cheaper per copy than B, cap_A columns of B can always be replaced
/// by cap_B columns of A with the same capacity. Only a bounded range of B counts matters.
fn cover(columns: [Column; 2], need: usize) -> Option<(f64, [usize; 2])> {
    let [a, b] = columns;
    if a.capacity == 0 && b.capacity == 0 {
        return None;
    }
    let cheap = usize::from(
        a.capacity == 0
            || (b.capacity > 0 && a.pitch * b.capacity as f64 > b.pitch * a.capacity as f64),
    );
    let (first, second) = (columns[cheap], columns[1 - cheap]);
    let mut best = [0; 2];
    best[cheap] = need.div_ceil(first.capacity);
    let mut cost = first.pitch * best[cheap] as f64;
    if second.capacity > 0 {
        let limit = (first.capacity - 1).min(need.div_ceil(second.capacity));
        for j in 1..=limit {
            let i = need
                .saturating_sub(j * second.capacity)
                .div_ceil(first.capacity);
            let trial = i as f64 * first.pitch + j as f64 * second.pitch;
            if trial < cost {
                cost = trial;
                best[cheap] = i;
                best[1 - cheap] = j;
            }
        }
    }
    Some((cost, best))
}

struct Group {
    quantity: usize,
    poses: [BoxPose; 2],
}

impl Group {
    fn columns(&self, along: usize, height: f64, need: usize) -> [Column; 2] {
        self.poses.map(|p| Column {
            capacity: (((height + SPACE) / (p.size[1 - along] + SPACE)).floor() as usize).min(need),
            pitch: p.size[along] + SPACE,
        })
    }
}

fn plan(groups: &[Group], sets: usize, dims: [f64; 2], along: usize) -> Option<Vec<[usize; 2]>> {
    let mut used = 0.0;
    let mut counts = Vec::with_capacity(groups.len());
    for group in groups {
        let need = sets * group.quantity;
        let (length, cols) = cover(group.columns(along, dims[1 - along], need), need)?;
        used += length;
        // Every pitch includes a trailing gap, also on the outermost column.
        if used > dims[along] + SPACE {
            return None;
        }
        counts.push(cols);
    }
    Some(counts)
}

pub fn construct(problem: &Problem, deadline: Instant, directional: bool) -> Option<(Vec<Placed>, usize)> {
    let sheet = [problem.length, problem.width];
    if problem.types.is_empty() {
        return None;
    }
    let mut groups = Vec::with_capacity(problem.types.len());
    let mut vertices_per_set = 0usize;
    for (idx, piece) in problem.types.iter().enumerate() {
        if Instant::now() >= deadline {
            return None;
        }
        let vertices = match &piece.shape {
            Shape::Polygon(p) => p.len(),
            Shape::Circle(_) => 1,
        };
        vertices_per_set = vertices_per_set.checked_add(piece.quantity.checked_mul(vertices)?)?;
        let poses = poses(problem, idx, directional);
        groups.push(Group {
            quantity: piece.quantity,
            poses,
        });
    }
    // Bound the time and memory of this optional seed, including validation and JSON export.
    let upper = problem
        .area_upper_bound()
        .min(20_000 / problem.pieces_per_set())
        .min(250_000 / vertices_per_set);
    let mut best = 0;
    let mut selected = None;
    // Keep the ordinary padded solution on ties. Try the physical sheet edge only
    // on an axis a piece can span at one of the actual column orientations.
    let contact_edges = [0, 1].map(|axis| {
        let spans = groups
            .iter()
            .flat_map(|g| g.poses)
            .any(|p| touches_axis(p.size, sheet, axis));
        if spans { 0.0 } else { EDGE }
    });
    for edges in
        std::iter::once([EDGE; 2]).chain((contact_edges != [EDGE; 2]).then_some(contact_edges))
    {
        let dims = [0, 1]
            .map(|i| sheet[i] - 2.0 * edges[i] + if edges[i] == 0.0 { ROUNDING } else { 0.0 });
        for along in 0..2 {
            let (mut lo, mut hi) = (best, upper);
            while lo < hi {
                if Instant::now() >= deadline {
                    return None;
                }
                let mid = lo + (hi - lo).div_ceil(2);
                if let Some(counts) = plan(&groups, mid, dims, along) {
                    lo = mid;
                    best = mid;
                    selected = Some((along, counts, edges, dims));
                } else {
                    hi = mid - 1;
                }
            }
        }
    }
    let (along, counts, edges, dims) = selected?;
    let across = 1 - along;
    let mut layout = Vec::with_capacity(best * problem.pieces_per_set());
    let mut cursor = edges[along];
    for (idx, (group, counts)) in groups.iter().zip(counts).enumerate() {
        let mut remaining = best * group.quantity;
        let columns = group.columns(along, dims[across], remaining);
        for (orientation, count) in counts.into_iter().enumerate() {
            let pose = group.poses[orientation];
            for _ in 0..count {
                if Instant::now() >= deadline {
                    return None;
                }
                let copies = remaining.min(columns[orientation].capacity);
                for j in 0..copies {
                    let mut t = [0.0; 2];
                    t[along] = cursor - pose.min[along];
                    t[across] =
                        edges[across] + j as f64 * (pose.size[across] + SPACE) - pose.min[across];
                    layout.push(Placed::new(problem, idx, pose.angle, t));
                }
                remaining -= copies;
                cursor += columns[orientation].pitch;
            }
        }
        debug_assert_eq!(remaining, 0);
    }
    Some((layout, best))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::geom::validate;
    use crate::problem::PieceType;
    use std::time::Duration;

    #[test]
    fn clearance_certificate_recognizes_only_supported_geometry() {
        let tile = PieceType {
            id: "tile".into(),
            quantity: 1,
            area: 900.,
            shape: Shape::Polygon(vec![[0., 0.], [90., 0.], [90., 10.], [0., 10.]]),
        };
        let mut p = Problem {
            length: 90.,
            width: 20.,
            types: vec![tile],
        };
        assert_eq!(p.area_upper_bound(), 2);
        // Two 90 × 10 rectangles can share an edge on a 90 × 20 order.
        let capacity = if cfg!(feature = "train-gap-1mm") { 1 } else { 2 };
        assert_eq!(rectangle_set_bound(&p), Some(capacity));
        p.width = 22.;
        assert_eq!(rectangle_set_bound(&p), Some(2));
        p.types[0].quantity = 2;
        assert_eq!(rectangle_set_bound(&p), Some(1));
        if let Shape::Polygon(v) = &mut p.types[0].shape {
            v[1][1] = 1.;
        }
        assert_eq!(rectangle_set_bound(&p), None);
        p.types[0].shape = Shape::Circle(12.);
        assert_eq!(rectangle_set_bound(&p), None);
    }

    #[test]
    fn full_sheet_rectangle_survives_export_and_matches_the_bound() {
        let rect = PieceType {
            id: "full".into(),
            quantity: 1,
            area: 5000.,
            shape: Shape::Polygon(vec![[0., 0.], [100., 0.], [100., 50.], [0., 50.]]),
        };
        let p = Problem {
            length: 100.,
            width: 50.,
            types: vec![rect],
        };
        let (layout, n) = construct(&p, Instant::now() + Duration::from_secs(1), false).unwrap();
        assert_eq!(rectangle_set_bound(&p), Some(n as u128));
        assert_eq!(crate::output::export(&p, &layout, n, crate::Rotation::Free, |_| "{}".into()).n, 1);
    }

    #[test]
    fn exact_rectangle_certificate_is_independent_of_a_far_integer_origin() {
        for a in [1_000_000_000.0, (1_u64 << 52) as f64 - 1.0] {
            let tile = PieceType {
                id: "tile".into(),
                quantity: 1,
                area: 1.,
                shape: Shape::Polygon(vec![[a, a], [a + 1., a], [a + 1., a + 1.], [a, a + 1.]]),
            };
            let p = Problem {
                length: 1.,
                width: 1.,
                types: vec![tile],
            };
            assert_eq!(rectangle_set_bound(&p), Some(1));
        }
    }

    #[test]
    fn two_orientation_cover_matches_exhaustive_integer_search() {
        for cap0 in 0..8 {
            for cap1 in 0..8 {
                let cols = [
                    Column {
                        capacity: cap0,
                        pitch: 31.0,
                    },
                    Column {
                        capacity: cap1,
                        pitch: 19.0,
                    },
                ];
                for need in 1..25 {
                    let brute = (0..=need)
                        .flat_map(|i| (0..=need).map(move |j| (i, j)))
                        .filter(|&(i, j)| i * cap0 + j * cap1 >= need)
                        .map(|(i, j)| (31 * i + 19 * j) as f64)
                        .min_by(f64::total_cmp);
                    assert_eq!(cover(cols, need).map(|r| r.0), brute);
                }
            }
        }
    }

    #[test]
    fn rotated_copies_preserve_geometry_and_quantities() {
        let shape = Shape::Polygon(vec![[2., 1.], [6., 4.], [3., 8.], [-1., 5.]]);
        let data = Problem {
            length: 57.,
            width: 35.,
            types: vec![
                PieceType {
                    id: "square".into(),
                    shape,
                    area: 25.,
                    quantity: 3,
                },
                PieceType {
                    id: "disc".into(),
                    shape: Shape::Circle(2.),
                    area: 4. * std::f64::consts::PI,
                    quantity: 2,
                },
            ],
        };
        let (layout, n) = construct(&data, Instant::now() + Duration::from_secs(2), false).unwrap();
        assert!(n > 0);
        assert_eq!(layout.iter().filter(|p| p.type_idx == 0).count(), 3 * n);
        assert_eq!(layout.iter().filter(|p| p.type_idx == 1).count(), 2 * n);
        assert!(validate(&data, &layout).ok.into_iter().all(|x| x));
    }
}
