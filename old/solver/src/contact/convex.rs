//! Contact normals from the separating axis test, including edge crossings.
//! A partition uses vertex indices so all copies share the same decomposition.
use super::{Body, Contact, Point};
use crate::problem::cross;

pub(super) fn partition(p: &[Point]) -> Vec<Vec<usize>> {
    if !(3..=256).contains(&p.len()) {
        return vec![];
    }
    let turn = |a: usize, b: usize, c: usize| cross(p[a], p[b], p[c]);
    let mut ring: Vec<_> = (0..p.len()).collect();
    let mut pieces = Vec::new();
    while ring.len() > 3 {
        let n = ring.len();
        let mut ear = None;
        for i in 0..n {
            let (a, b, c) = (ring[(i+n-1)%n], ring[i], ring[(i+1)%n]);
            if turn(a, b, c) <= 0.0 {
                continue;
            }
            if !ring.iter().copied().any(|v| {
                v != a && v != b && v != c
                    && turn(a,b,v) >= 0.0 && turn(b,c,v) >= 0.0 && turn(c,a,v) >= 0.0
            }) {
                ear = Some((i, vec![a,b,c]));
                break;
            }
        }
        let Some((i, triangle)) = ear else { return vec![] };
        pieces.push(triangle);
        ring.remove(i);
    }
    pieces.push(ring);

    // Greedily dissolve internal edges when both endpoints stay convex.
    for i in 0..pieces.len() {
        if i >= pieces.len() {
            break;
        }
        let mut j = i + 1;
        while j < pieces.len() {
            let (a, b) = (&pieces[i], &pieces[j]);
            let (n, m) = (a.len(), b.len());
            let mut merged = None;
            for k in 0..n {
                let (u, v) = (a[k], a[(k+1)%n]);
                let Some(l) = b.iter().position(|&x| x == v) else { continue };
                if b[(l+1)%m] == u && turn(a[(k+n-1)%n], u, b[(l+2)%m]) >= 0.0
                    && turn(b[(l+m-1)%m], v, a[(k+2)%n]) >= 0.0
                {
                    let poly = (1..=n).map(|d| a[(k+d)%n])
                        .chain((2..m).map(|d| b[(l+d)%m])).collect::<Vec<_>>();
                    merged = Some(poly);
                    break;
                }
            }
            if let Some(poly) = merged {
                pieces[i] = poly;
                pieces.swap_remove(j);
                j = i + 1;
            } else {
                j += 1;
            }
        }
    }
    pieces
}

pub(super) struct Part {
    ids: Vec<usize>,
    bounds: [f64; 4],
    edges: Vec<(Point, Point)>,
}

impl Part {
    pub(super) fn new(ids: &[usize], p: &[Point]) -> Self {
        let mut out = Self { ids: ids.to_vec(), bounds: [0.; 4], edges: vec![([0.; 2], [0.; 2]); ids.len()] };
        out.refresh(p);
        out
    }

    pub(super) fn refresh(&mut self, p: &[Point]) {
        let mut a = p[*self.ids.last().unwrap()];
        let mut bb = [a[0], a[1], a[0], a[1]];
        // Cache each world-space endpoint next to its normal. The
        // separating-axis loop revisits these vertices for every nearby
        // fragment, in exactly the original partition order.
        for (&k, edge) in self.ids.iter().zip(&mut self.edges) {
            let b = p[k];
            let (dx, dy) = (b[0]-a[0], b[1]-a[1]);
            let inv = 1.0 / (dx*dx + dy*dy).sqrt().max(1e-12);
            *edge = (b, [dy*inv, -dx*inv]);
            bb[0] = bb[0].min(b[0]);
            bb[1] = bb[1].min(b[1]);
            bb[2] = bb[2].max(b[0]);
            bb[3] = bb[3].max(b[1]);
            a = b;
        }
        self.bounds = bb;
    }
}

fn dist(a: Point, b: Point, n: Point) -> f64 {
    (a[0]-b[0])*n[0] + (a[1]-b[1])*n[1]
}

#[derive(Clone, Copy)]
struct Axis {
    gap: f64,
    anchor: Point,
    normal: Point,
    reverse: bool,
}

/// Check the face normals of A. Stop as soon as one axis separates by the search range.
fn faces(a: &Part, b: &Part, reverse: bool, range: f64, best: &mut Axis) -> bool {
    for &(anchor, n) in &a.edges {
        let mut gap = f64::INFINITY;
        for &(point, _) in &b.edges {
            gap = gap.min(dist(point, anchor, n));
            if gap <= best.gap {
                break;
            }
        }
        if gap >= range {
            return false;
        }
        if gap > best.gap {
            *best = Axis { gap, anchor, normal: n, reverse };
        }
    }
    true
}

pub(super) fn add(bodies: &[Body], i: usize, j: usize, range: f64, rows: &mut Vec<Contact>) {
    let (a, b) = (&bodies[i], &bodies[j]);
    for u in &a.parts {
        for v in &b.parts {
            let (c, d) = (u.bounds, v.bounds);
            if c[0] > d[2]+range || c[1] > d[3]+range || d[0] > c[2]+range || d[1] > c[3]+range {
                continue;
            }
            let mut axis = Axis { gap: f64::NEG_INFINITY, anchor: [0.;2], normal: [0.;2], reverse: false };
            if !faces(u, v, false, range, &mut axis)
                || !faces(v, u, true, range, &mut axis)
            {
                continue;
            }
            let (first, other, vertices) = if axis.reverse { (i, j, u) } else { (j, i, v) };
            let n = axis.normal;
            for &(p, _) in &vertices.edges {
                let gap = dist(p, axis.anchor, n);
                if gap < range && gap <= axis.gap + 2.0 {
                    rows.push(Contact::new(
                        first, other, bodies[first].jacobian(p,n),
                        bodies[other].jacobian(p, [-n[0], -n[1]]), gap,
                    ));
                }
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn partition_preserves_area_and_convexity() {
        let p = [[0.,0.],[6.,0.],[6.,2.],[2.,2.],[2.,5.],[0.,5.]];
        let pieces = partition(&p);
        assert_eq!(pieces.len(), 2);
        let mut area = 0.0;
        for ids in pieces {
            let q: Vec<_> = ids.iter().map(|&k| p[k]).collect();
            let n = q.len();
            assert!((0..n).all(|i| cross(q[i],q[(i+1)%n],q[(i+2)%n]) >= 0.0));
            area += crate::problem::polygon_area(&q);
        }
        assert_eq!(area, 18.0);
    }

    #[test]
    fn crossing_bars_have_negative_signed_clearance() {
        let h = [[0.,2.],[5.,2.],[5.,3.],[0.,3.]];
        let v = [[2.,0.],[3.,0.],[3.,5.],[2.,5.]];
        let a = Part::new(&[0,1,2,3], &h);
        let b = Part::new(&[0,1,2,3], &v);
        let mut axis = Axis { gap: f64::NEG_INFINITY, anchor: [0.;2], normal: [0.;2], reverse: false };
        assert!(faces(&a,&b,false, 1., &mut axis));
        assert!(faces(&b,&a,true, 1., &mut axis));
        assert_eq!(axis.gap, -3.0);
    }
}
