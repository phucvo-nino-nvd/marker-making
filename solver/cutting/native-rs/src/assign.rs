//! Match physical pieces to a small set of nearby poses. This minimises a
//! separable estimate only. Joint separation and feasibility checks follow.
use crate::place::{Placed, Search};
use crate::profile::{INF, V};
use crate::relax::Projection;

const CAP: usize = 9;

#[derive(Clone, Copy, Default)]
struct Choice {
    value: f64,
    p: V,
    id: usize,
}

type Costs = [[Choice; CAP]; CAP];

// Hungarian algorithm. Index zero is the root of each augmenting path.
// Wait until the entire assignment is known before modifying any piece.
fn assign(a: &mut [Placed], ix: &[usize], choices: &Costs) {
    let k = ix.len();
    let mut p = [0; CAP + 1];
    let mut path = [0; CAP + 1];
    let mut u = [0.0; CAP + 1];
    let mut v = [0.0; CAP + 1];
    for i in 1..=k {
        let mut used = [false; CAP + 1];
        let mut gap = [INF; CAP + 1];
        p[0] = i;
        let mut j = 0;
        loop {
            used[j] = true;
            let r = p[j];
            let mut next = 0;
            let mut delta = INF;
            for b in 1..=k {
                if used[b] {
                    continue;
                }
                let y = choices[r - 1][b - 1].value - u[r] - v[b];
                if y < gap[b] {
                    gap[b] = y;
                    path[b] = j;
                }
                if gap[b] < delta {
                    delta = gap[b];
                    next = b;
                }
            }
            if next == 0 {
                return;
            }
            for b in 0..=k {
                if used[b] {
                    u[p[b]] += delta;
                    v[b] -= delta;
                } else {
                    gap[b] -= delta;
                }
            }
            j = next;
            if p[j] == 0 {
                break;
            }
        }
        while j != 0 {
            let b = path[j];
            p[j] = p[b];
            j = b;
        }
    }
    for b in 1..=k {
        let r = p[b] - 1;
        let q = choices[r][b - 1];
        let x = &mut a[ix[r]];
        x.p = q.p;
        x.id = q.id;
    }
}

fn score(
    s: &Search,
    limit: f64,
    a: &[Placed],
    i: usize,
    id: usize,
    mut p: V,
    near: &[usize],
) -> Choice {
    let mut ans = Choice { value: INF, p, id };
    let h = a[i].half;
    for _ in 0..6 {
        let mut g = V::new(
            (p.x - h.x).min(0.) + (p.x + h.x - limit).max(0.),
            (p.y - h.y).min(0.) + (p.y + h.y - s.w).max(0.),
        );
        let mut loss = 2. * g.norm2();
        g = g * 2.;
        let mut active = 0;
        for &j in near {
            let b = a[j];
            let d = p - b.p;
            let r = h + b.half;
            if d.x.abs() >= r.x || d.y.abs() >= r.y {
                continue;
            }
            let mut pr = Projection::default();
            if pr.inside(&s.table.get(b.id, id, false), d) {
                loss += pr.best;
                g = g + pr.d;
                active += 1;
            }
        }
        if loss < ans.value {
            ans = Choice { value: loss, p, id };
        }
        if g.norm2() < 1e-10 {
            break;
        }
        p = p - g * (1.55 / (active + 2) as f64);
    }
    ans
}

pub(crate) fn reassign(s: &mut Search, limit: f64, a: &mut [Placed], center: usize) -> bool {
    if s.spec[center].locked {
        return false;
    }
    let h = a[center].half;
    let area = s.table.shapes[0][a[center].id].area;
    let mut close = Vec::new();
    for (j, q) in a.iter().enumerate() {
        if center == j || s.spec[j].locked {
            continue;
        }
        let b = q.half;
        let x = (b.x - h.x) / (b.x + h.x);
        let y = (b.y - h.y) / (b.y + h.y);
        let w = s.table.shapes[0][q.id].area;
        let z = (w - area) / (w + area);
        let dist = x * x + y * y + z * z;
        if dist < 0.14 {
            close.push(((dist + 0.0006) * (0.20 + s.random()), j));
        }
    }
    close.sort_unstable_by(|a, b| a.partial_cmp(b).unwrap());
    let take = CAP.min(4 + s.pick(6));
    let flexible = s.spec[center].group < 0 && s.spec[center].turn < 0;
    let mut ix = [center; CAP];
    let mut k = 1;
    for (_, j) in close {
        if a[j].id / 2 == a[center].id / 2 {
            continue;
        }
        ix[k] = j;
        k += 1;
        if k >= take {
            break;
        }
    }
    if k == 1 {
        return false;
    }
    let ix = &ix[..k];
    let mut gone = vec![false; s.n];
    let mut size = V::default();
    for &i in ix {
        gone[i] = true;
        size.x = size.x.max(a[i].half.x);
        size.y = size.y.max(a[i].half.y);
    }
    let mut near = Vec::new();
    let mut choices = [[Choice::default(); CAP]; CAP];
    let noise = 10_f64.powf(4. * s.random() - 3.);
    for (b, &slot) in ix.iter().enumerate() {
        let old = a[slot];
        near.clear();
        for (j, q) in a.iter().enumerate() {
            if gone[j] {
                continue;
            }
            let d = old.p - q.p;
            let cut = size * 1.25 + q.half;
            if d.x.abs() < cut.x && d.y.abs() < cut.y {
                near.push(j);
            }
        }
        for (r, &i) in ix.iter().enumerate() {
            let turn = flexible && s.spec[i].group < 0 && s.spec[i].turn < 0;
            let id = if turn {
                (a[i].id / 2) * 2 + (old.id & 1)
            } else {
                a[i].id
            };
            let mut c = score(s, limit, a, i, id, old.p, &near);
            if turn && c.value > 0.01 {
                let other = score(s, limit, a, i, id ^ 1, old.p, &near);
                if other.value < c.value {
                    c = other;
                }
            }
            c.value = (c.value + noise * s.random()) * (0.6 + 0.8 * s.random());
            if r == 0 && b == 0 {
                c.value = 1e16;
            }
            choices[r][b] = c;
        }
    }
    assign(a, ix, &choices);
    true
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn augmenting_path_can_displace_an_earlier_match() {
        let mut choices = [[Choice::default(); CAP]; CAP];
        for (i, row) in [[4., 1., 3.], [2., 0., 5.], [3., 2., 2.]]
            .iter()
            .enumerate()
        {
            for (j, &value) in row.iter().enumerate() {
                choices[i][j] = Choice {
                    value,
                    p: V::new(j as f64, 0.),
                    id: 2 * i,
                };
            }
        }
        let mut a = [Placed {
            p: V::default(),
            half: V::new(1., 1.),
            id: 99,
        }; 4];
        assign(&mut a, &[3, 0, 2], &choices);
        assert_eq!(
            a.map(|q| (q.id, q.p.x)),
            [(2, 0.), (99, 0.), (4, 2.), (0, 1.)]
        );
    }
}
