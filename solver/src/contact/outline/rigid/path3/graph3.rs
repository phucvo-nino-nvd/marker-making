//! Symmetric positive definite normal equations, with three variables
//! per marker piece. The moving wall always goes last. Build the
//! elimination pattern once for each frozen set of contact gradients.
use super::{Instant, Motion, dot};
type Block = [Motion; 3];
const ZERO: Block = [[0.; 3]; 3];
const NONE: usize = usize::MAX;

#[inline]
fn inverse_cholesky(x: Block) -> Option<Block> {
    let a = x[0][0].sqrt().recip();
    let b = x[1][0] * a;
    let c = (x[1][1] - b * b).sqrt().recip();
    let d = x[2][0] * a;
    let e = (x[2][1] - b * d) * c;
    let f = (x[2][2] - d * d - e * e).sqrt().recip();
    if !(a.is_finite() && c.is_finite() && f.is_finite()) {
        return None;
    }
    Some([
        [a, 0., 0.],
        [-b * a * c, c, 0.],
        [(e * b * c - d) * a * f, -e * c * f, f],
    ])
}
#[inline]
fn product(a: Block, b: Block) -> Block {
    let mut out = ZERO;
    for i in 0..3 {
        for j in 0..3 {
            out[i][j] = dot(a[i], b[j]);
        }
    }
    out
}
#[inline]
fn apply(a: Block, v: Motion) -> Motion {
    [dot(a[0], v), dot(a[1], v), dot(a[2], v)]
}
#[inline]
fn at(a: Block, x: Motion) -> Motion {
    let mut y = [0.; 3];
    for i in 0..3 {
        for k in 0..3 {
            y[k] += a[i][k] * x[i];
        }
    }
    y
}
#[inline]
fn minus(a: &mut Motion, b: Motion) {
    for k in 0..3 {
        a[k] -= b[k];
    }
}

struct Front {
    pivot: usize,
    links: Vec<(usize, usize)>,
    targets: Vec<usize>,
}

pub(super) struct Graph {
    fronts: Vec<Front>,
    rank: Vec<usize>,
    slot: Vec<usize>,
    blocks: Vec<Block>,
}
impl Graph {
    pub(super) fn new(n: usize, pairs: impl Iterator<Item = (usize, usize)>, end: Instant) -> Option<Self> {
        let m = n + 1;
        if !(1..=1400).contains(&n) {
            return None;
        }
        let mut slot = vec![NONE; m * m];
        let mut next = vec![Vec::new(); m];
        let mut entries = m;
        let edge = |i: usize, j: usize, slot: &mut [usize], next: &mut [Vec<usize>], entries: &mut usize| {
            if i != j && slot[i * m + j] == NONE {
                slot[i * m + j] = *entries;
                slot[j * m + i] = *entries;
                next[i].push(j);
                next[j].push(i);
                *entries += 1;
            }
        };
        for i in 0..m {
            slot[i * m + i] = i;
            edge(i, n, &mut slot, &mut next, &mut entries);
        }
        for (i, j) in pairs {
            if i >= m || j >= m {
                return None;
            }
            edge(i, j, &mut slot, &mut next, &mut entries);
        }
        let mut rank = vec![NONE; m];
        let mut fronts = Vec::with_capacity(m);
        let mut work = 0;
        for k in 0..m {
            if Instant::now() >= end {
                return None;
            }
            let i = if k == n {
                n
            } else {
                (0..n)
                    .filter(|&a| rank[a] == NONE)
                    .min_by_key(|&a| next[a].len())?
            };
            rank[i] = k;
            let nodes = std::mem::take(&mut next[i]);
            work += nodes.len() * (nodes.len() + 1) / 2;
            if work > 450000 || entries > 90000 {
                return None;
            }
            for (pos, &j) in nodes.iter().enumerate() {
                let p = next[j].iter().position(|&a| a == i)?;
                next[j].swap_remove(p);
                for &h in &nodes[..pos] {
                    edge(j, h, &mut slot, &mut next, &mut entries);
                }
            }
            let links = nodes.into_iter().map(|j| (j, slot[i * m + j])).collect();
            fronts.push(Front {
                pivot: i,
                links,
                targets: Vec::new(),
            });
        }
        for f in &mut fronts {
            f.links.sort_unstable_by_key(|&(j, _)| rank[j]);
            f.targets.reserve(f.links.len() * (f.links.len() + 1) / 2);
            for (pos, &(j, _)) in f.links.iter().enumerate() {
                for &(k, _) in &f.links[..=pos] {
                    f.targets.push(slot[j * m + k]);
                }
            }
        }
        Some(Self {
            fronts,
            rank,
            slot,
            blocks: vec![ZERO; entries],
        })
    }
    pub(super) fn reset(&mut self, diag: &[Motion]) {
        self.blocks.fill(ZERO);
        for (i, d) in diag.iter().enumerate() {
            for k in 0..3 {
                self.blocks[i][k][k] = d[k];
            }
        }
    }
    // Add only the triangle below the diagonal in elimination order.
    #[inline]
    pub(super) fn outer(&mut self, i: usize, j: usize, a: Motion, b: Motion, w: f64) {
        let at = self.slot[i * self.rank.len() + j];
        let (a, b) = if self.rank[i] >= self.rank[j] {
            (a, b)
        } else {
            (b, a)
        };
        let block = &mut self.blocks[at];
        for k in 0..3 {
            let t = w * a[k];
            for h in 0..3 {
                block[k][h] += t * b[h];
            }
        }
    }
    pub(super) fn factor(&mut self, end: Instant) -> Option<()> {
        let a = &mut self.blocks;
        for (r, f) in self.fronts.iter().enumerate() {
            if r % 48 == 0 && Instant::now() >= end {
                return None;
            }
            let l = inverse_cholesky(a[f.pivot])?;
            a[f.pivot] = l;
            let mut k = 0;
            for (pos, &(_, slot)) in f.links.iter().enumerate() {
                let b = product(a[slot], l);
                a[slot] = b;
                for &(_, other) in &f.links[..=pos] {
                    let c = product(b, a[other]);
                    let v = &mut a[f.targets[k]];
                    k += 1;
                    for j in 0..3 {
                        minus(&mut v[j], c[j]);
                    }
                }
            }
        }
        Some(())
    }
    pub(super) fn solve(&self, b: &mut [Motion]) -> Option<()> {
        let a = &self.blocks;
        for f in &self.fronts {
            let i = f.pivot;
            let p = apply(a[i], b[i]);
            b[i] = p;
            for &(j, s) in &f.links {
                minus(&mut b[j], apply(a[s], p));
            }
        }
        for f in self.fronts.iter().rev() {
            let i = f.pivot;
            let mut y = b[i];
            for &(j, s) in &f.links {
                minus(&mut y, at(a[s], b[j]));
            }
            b[i] = at(a[i], y);
        }
        b.iter().flatten().all(|x| x.is_finite()).then_some(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::Duration;
    #[test]
    fn sparse_fill_and_two_solutions_match_original_matrix() {
        let n = 26;
        let arcs: Vec<_> = (0..n)
            .flat_map(|i| [(i, (i + 1) % n), ((i + 7) % n, i), (i, n)])
            .collect();
        let end = Instant::now() + Duration::from_secs(1);
        let mut graph = Graph::new(n, arcs.iter().copied(), end).unwrap();
        let dir = |k: usize| {
            [
                (k as f64 + 0.2).cos(),
                (k as f64 * 0.31).sin(),
                0.7 - (k % 7) as f64 / 14.,
            ]
        };
        for pressure in [0.01, 0.7, 132.] {
            let diag = vec![[0.03, 0.3, 1.7]; n + 1];
            graph.reset(&diag);
            for (k, &(i, j)) in arcs.iter().enumerate() {
                let (u, v) = (dir(k), dir(k + 39));
                graph.outer(i, i, u, u, pressure);
                graph.outer(i, j, u, v, pressure);
                graph.outer(j, j, v, v, pressure);
            }
            graph.factor(end).unwrap();
            for phase in [8, 33] {
                let expected: Vec<_> = (0..=n).map(|k| dir(k + phase)).collect();
                let mut x = expected.clone();
                for (v, d) in x.iter_mut().zip(&diag) {
                    for k in 0..3 {
                        v[k] *= d[k];
                    }
                }
                for (k, &(i, j)) in arcs.iter().enumerate() {
                    let (u, v) = (dir(k), dir(k + 39));
                    let w = pressure * (dot(u, expected[i]) + dot(v, expected[j]));
                    for t in 0..3 {
                        x[i][t] += w * u[t];
                        x[j][t] += w * v[t];
                    }
                }
                graph.solve(&mut x).unwrap();
                let error = x
                    .iter()
                    .flatten()
                    .zip(expected.iter().flatten())
                    .map(|(a, b)| (a - b).abs())
                    .fold(0., f64::max);
                assert!(error < 1e-8, "{error}");
            }
        }
    }
    #[test]
    fn bad_patterns_and_indefinite_pivots_fail_without_a_step() {
        let end = Instant::now() + Duration::from_secs(1);
        assert!(Graph::new(1, [(1, 2)].into_iter(), end).is_none());
        assert!(Graph::new(2, std::iter::empty(), Instant::now()).is_none());
        let mut g = Graph::new(2, [(0, 1)].into_iter(), end).unwrap();
        g.reset(&[[-1., 1., 1.]; 3]);
        assert!(g.factor(end).is_none());
    }
}
