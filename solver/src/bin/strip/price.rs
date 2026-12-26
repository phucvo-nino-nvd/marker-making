//! Price one periodic band of ARBITRARY pieces: maximise sum(value) / period.
//! State = a feasible ring. Every move edits the multiset or the order, sets the
//! period so that the ratio would change by a chosen amount, and asks Sparrow to
//! separate. The Python checker revalidates plans on the original outlines.
use super::outline::Layout;
use super::ring::certify;
use super::search::{BORDER, Model};
use super::{Point, Request};
use anyhow::{Result, ensure};
use jagua_rs::entities::PItemKey;
use jagua_rs::geometry::{DTransformation, primitives::Rect};
use jagua_rs::probs::spp::entities::{SPPlacement, SPProblem, SPSolution, enable_ring};
use rand::{Rng, RngExt, SeedableRng, rngs::Xoshiro256PlusPlus};
use serde::Deserialize;
use sparrow::config::DEFAULT_SPARROW_CONFIG;
use sparrow::eval::sep_evaluator::SeparationEvaluator;
use sparrow::optimizer::separator::Separator;
use sparrow::quantify::tracker::CollisionTracker;
use sparrow::sample::{
    search::{SampleConfig, search_placement},
    uniform_sampler::UniformBBoxSampler,
};
use sparrow::util::{listener::DummySolListener, terminator::BasicTerminator};
use std::collections::BTreeMap;
use std::io::Write;
use std::time::{Duration, Instant};

const IN: f64 = 0.002; // mm
type Piece = (usize, f64, f64, i16); // shape, lower-left of the turned bbox, angle

#[derive(Deserialize)]
struct Price {
    #[serde(rename = "W")]
    width: f64,
    seconds: f64,
    seed: u64,
    shapes: Vec<Vec<Point>>,
    kin: Vec<usize>, // same garment part, other size
    value: Vec<f64>, // mm of fabric length each piece is worth
    cap: Vec<usize>,
    start: Vec<Piece>,
    period: f64,
    max_items: usize,
    hot: f64,
    #[serde(default)]
    keep: bool, // only squeeze: the multiset stays
    #[serde(default)]
    top: usize, // layouts to report, 0 = 4
}

fn tall(p: &[Point], width: f64) -> bool {
    let (lo, hi) = p.iter().fold((f64::INFINITY, f64::NEG_INFINITY), |a, v| {
        (a.0.min(v[1]), a.1.max(v[1]))
    });
    hi - lo > width - 1.
}

/// Outline pulled in by d (mitre joins, capped), either winding.
pub fn shrink(p: &[Point], d: f64) -> Vec<Point> {
    let n = p.len();
    let turn = (0..n)
        .map(|i| {
            let (a, b) = (p[i], p[(i + 1) % n]);
            a[0] * b[1] - a[1] * b[0]
        })
        .sum::<f64>()
        .signum();
    let normal = |a: Point, b: Point| {
        let (x, y) = (b[0] - a[0], b[1] - a[1]);
        let l = x.hypot(y).max(1e-12);
        [-y / l * turn, x / l * turn]
    };
    (0..n)
        .map(|i| {
            let (u, v) = (
                normal(p[(i + n - 1) % n], p[i]),
                normal(p[i], p[(i + 1) % n]),
            );
            let k = d / (1. + u[0] * v[0] + u[1] * v[1]).max(0.25);
            [p[i][0] + (u[0] + v[0]) * k, p[i][1] + (u[1] + v[1]) * k]
        })
        .collect()
}

pub fn run(line: &str, sink: &mut dyn Write) -> Result<()> {
    let begin = Instant::now();
    let mut q: Price = serde_json::from_str(line)?;
    let strict = std::env::var("PRICE_STRICT").is_ok_and(|s| s == "1");
    let types = q.shapes.len();
    ensure!(
        q.cap.len() == types && q.value.len() == types && q.kin.len() == types,
        "pricing vectors must match the shapes"
    );
    ensure!(
        q.period > 0. && (q.period as f32).is_normal(),
        "invalid period"
    );
    ensure!(
        q.width > 0. && q.value.iter().all(|v| *v > 0.),
        "non-positive width or piece value"
    );
    ensure!((0.0..1.0).contains(&q.hot), "invalid search temperature");
    ensure!(
        q.start.len() >= 2 && q.start.len() <= q.max_items,
        "invalid starting inventory"
    );
    let mut used = vec![0; types];
    for &(s, x, y, a) in &q.start {
        ensure!(
            s < types && matches!(a, 0 | 180) && (x as f32).is_finite() && (y as f32).is_finite(),
            "invalid starting pose"
        );
        used[s] += 1;
        ensure!(used[s] <= q.cap[s], "start exceeds piece cap");
    }
    // Poses speak about the true lower-left corner, the search about the pulled-in one.
    let low = |p: &[Point]| {
        p.iter()
            .fold([f64::INFINITY; 2], |a, v| [a[0].min(v[0]), a[1].min(v[1])])
    };
    let size = |p: &[Point]| p.iter().fold(f64::NEG_INFINITY, |a, v| a.max(v[1])) - low(p)[1];
    let heights: Vec<f64> = q.shapes.iter().map(|s| size(s)).collect();
    if strict {
        for s in &mut q.shapes {
            if !tall(s, q.width) {
                *s = shrink(s, IN);
            }
        }
    }
    let gap = |s: usize| {
        if strict && !tall(&q.shapes[s], q.width) {
            IN
        } else {
            0.
        }
    };
    let end = begin
        .checked_add(Duration::try_from_secs_f64(q.seconds)?)
        .ok_or_else(|| anyhow::anyhow!("invalid pricing deadline"))?;
    let universe = Request {
        width: q.width,
        seconds: 0.,
        threads: 1,
        seed: 0,
        shapes: q.shapes.clone(),
        initial: None,
        items: (0..q.shapes.len())
            .flat_map(|t| {
                std::iter::repeat_n(
                    (t, if tall(&q.shapes[t], q.width) { 0 } else { -1 }),
                    q.cap[t].min(q.max_items),
                )
            })
            .collect(),
    };
    // A piece as tall as the fabric is a divider (both neighbours of a window in one outline): never turned.
    let all = Layout::new(&universe)?;
    let full = |s: usize| all.shapes[s].h > q.width - 1.;
    enable_ring();
    let model = Model::new(&all, end, strict)?;
    let shape_of: Vec<usize> = model.slots.iter().map(|s| universe.items[s[0]].0).collect();
    let mut item_of = vec![None; q.shapes.len()];
    for (i, &s) in shape_of.iter().enumerate() {
        item_of[s] = Some(i);
    }
    let flat = |s: usize| all.shapes[s].area / q.width;
    let shift = |s: usize| {
        let (u, v) = model
            .instance
            .item(item_of[s].unwrap())
            .shape_orig()
            .pre_transform
            .translation();
        (f64::from(u), f64::from(v), all.shapes[s].w, all.shapes[s].h)
    };
    let to_dt = |(s, x, y, a): Piece| {
        let (u, v, w, h) = shift(s);
        let (dx, dy) = if a == 180 { (u + w, v + h) } else { (-u, -v) };
        DTransformation::new(
            (a as f32).to_radians(),
            ((x + dx + BORDER) as f32, (y + dy + BORDER) as f32),
        )
    };
    let pieces = |sol: &SPSolution| -> Vec<Piece> {
        sol.layout_snapshot()
            .placed_items()
            .values()
            .map(|p| {
                let s = shape_of[p.item().idx()];
                let ((u, v, w, h), (x, y)) = (shift(s), p.d_transf().translation());
                let (dx, dy, a) = if p.d_transf().rotation().cos() < 0. {
                    (-u - w, -v - h, 180)
                } else {
                    (u, v, 0)
                };
                (s, f64::from(x) + dx - BORDER, f64::from(y) + dy - BORDER, a)
            })
            .collect()
    };
    // (value, flat length)
    let measure = |p: &SPProblem| {
        p.layout()
            .placed_items()
            .values()
            .map(|p| shape_of[p.item().idx()])
            .fold((0., 0.), |a, s| (a.0 + q.value[s], a.1 + flat(s)))
    };

    let mut rng = Xoshiro256PlusPlus::seed_from_u64(q.seed);
    let mut cfg = DEFAULT_SPARROW_CONFIG.expl_cfg.separator_config;
    (
        cfg.max_threads,
        cfg.n_workers,
        cfg.iter_no_imprv_limit,
        cfg.strike_limit,
    ) = (1, 1, 100, 3);
    let mut prob = SPProblem::new(model.instance.clone())?;
    prob.change_strip_width(q.period as f32)?;
    for &(s, x, y, a) in &q.start {
        let p = (s, x + gap(s), y + gap(s), a);
        if let Some(i) = item_of[p.0] {
            prob.place_item(SPPlacement {
                item_idx: i,
                d_transf: to_dt(p),
            });
        }
    }
    ensure!(prob.n_placed_items() > 1, "empty start");
    let mut sep = Separator::new(prob, Xoshiro256PlusPlus::seed_from_u64(rng.next_u64()), cfg);
    loop {
        let (sol, ct) = sep.separate(
            &BasicTerminator { timeout: Some(end) },
            &mut DummySolListener,
        );
        sep.rollback(&sol, None);
        if ct.get_total_loss() == 0. {
            break;
        }
        ensure!(Instant::now() < end, "start does not separate");
        let wider = sep.prob.strip_width() * if strict { 1.003 } else { 1.02 };
        sep.change_strip_width(wider, None)?;
    }
    let iters = std::env::var("PRICE_ITERS")
        .ok()
        .and_then(|v| v.parse().ok())
        .filter(|n| *n > 0)
        .unwrap_or(2);
    (sep.config.iter_no_imprv_limit, sep.config.strike_limit) = (iters, 1);
    let patience = Duration::from_millis(900);
    let ratio = |p: &SPProblem| measure(p).0 / f64::from(p.strip_width());
    let mut cur = ratio(&sep.prob);
    // Best layout per multiset: every one is a column for the master.
    let mut bank: BTreeMap<Vec<usize>, (f64, SPSolution)> = BTreeMap::new();
    let mut top = 0.;
    // Step length by a success rule (about one move in four is kept): big strides from a loose start, small ones near the end.
    let mut step = 0.012;
    let top_n = if q.top == 0 { 4 } else { q.top };
    let work = q.seconds - 0.9 - 0.02 * q.max_items as f64 - 0.05 * (top_n - 4.min(top_n)) as f64;
    while begin.elapsed().as_secs_f64() < work {
        let tau = begin.elapsed().as_secs_f64() / work;
        let snap = sep.prob.save();
        let (value, area) = measure(&sep.prob);
        let period = f64::from(sep.prob.strip_width());
        let here: Vec<usize> = sep
            .prob
            .layout()
            .placed_items()
            .values()
            .map(|p| shape_of[p.item().idx()])
            .collect();
        let n = here.len();
        let used = |s: usize| here.iter().filter(|&&h| h == s).count();
        let open: Vec<usize> = (0..q.shapes.len())
            .filter(|&s| item_of[s].is_some() && !full(s) && used(s) < q.cap[s])
            .collect();
        let pick = |w: &dyn Fn(usize) -> f64,
                    set: &[usize],
                    rng: &mut Xoshiro256PlusPlus|
         -> Option<usize> {
            let total: f64 = set.iter().map(|&s| w(s)).sum();
            if total <= 0. {
                return None;
            }
            let mut r = rng.random::<f64>() * total;
            for &s in set {
                r -= w(s);
                if r <= 0. {
                    return Some(s);
                }
            }
            set.last().copied()
        };
        let (mut add, mut cut, mut twist) = (None, None, false);
        let roll: f64 = rng.random();
        let kind = if q.keep {
            if roll < 0.5 { 3 } else { 5 }
        } else if roll < 0.30 {
            0
        } else if roll < 0.55 {
            1
        } else if roll < 0.65 {
            2
        } else if roll < 0.78 {
            3
        } else if roll < 0.86 {
            4
        } else {
            5
        };
        match kind {
            0 if n < q.max_items => {
                // A filler that could fit the void, valued by what it is worth per area.
                let void = period - area;
                add = pick(
                    &|s| {
                        (q.value[s] / flat(s)).powi(3)
                            * if flat(s) < void * 0.6 { 1. } else { 0.06 }
                    },
                    &open,
                    &mut rng,
                );
            }
            1 | 2 => {
                let old = here[rng.random_range(0..n)];
                if full(old) {
                    continue;
                }
                cut = Some(old);
                let near: Vec<usize> = open
                    .iter()
                    .copied()
                    .filter(|&s| {
                        s != old
                            && if kind == 1 {
                                q.kin[s] == q.kin[old]
                            } else {
                                (flat(s) / flat(old)).ln().abs() < 0.7
                            }
                    })
                    .collect();
                add = pick(&|s| (q.value[s] / flat(s)).powi(3), &near, &mut rng);
                if add.is_none() {
                    cut = None;
                }
            }
            3 => twist = true,
            4 if n > 4 => {
                let all: Vec<usize> = here.iter().copied().filter(|&s| !full(s)).collect();
                cut = pick(
                    &|s| (flat(s) / q.value[s].max(1e-6)).powi(3) / flat(s),
                    &all,
                    &mut rng,
                );
            }
            _ => {}
        }
        let eps = if rng.random::<f64>() < 0.2 {
            -q.hot * (1. - tau) * rng.random::<f64>()
        } else {
            step * rng.random_range(0.2..1.)
        };
        let next = value + add.map_or(0., |s| q.value[s]) - cut.map_or(0., |s| q.value[s]);
        let next_flat = area + add.map_or(0., flat) - cut.map_or(0., flat);
        let widest = here
            .iter()
            .copied()
            .chain(add)
            .map(|s| all.shapes[s].w)
            .fold(0., f64::max);
        let target = (next / (cur * (1. + eps)))
            .max(widest * 1.0005)
            .max(next_flat / 0.99);
        if next / target < cur * (1. - q.hot) || target > 3.2 * period {
            continue;
        }
        let at = rng.random_range(0f32..sep.prob.strip_width());
        sep.change_strip_width(target as f32, Some(at))?;
        // Keys change when pieces are shifted, so look the piece up now.
        let find = |p: &SPProblem, s: usize, rng: &mut Xoshiro256PlusPlus| -> PItemKey {
            let k: Vec<PItemKey> = p
                .layout()
                .placed_items()
                .iter()
                .filter(|(_, p)| shape_of[p.item().idx()] == s)
                .map(|(k, _)| k)
                .collect();
            k[rng.random_range(0..k.len())]
        };
        let centre = |p: &SPProblem, k: PItemKey| {
            let i = &p.layout().placed_items()[k];
            (
                i.shape().bbox().centroid(),
                i.d_transf().rotation().cos() < 0.,
            )
        };
        let set = |s: usize, c: (f64, f64), turned: bool| {
            let (w, h) = (all.shapes[s].w, all.shapes[s].h);
            let y = (c.1 - h * 0.5 - BORDER).clamp(0., (q.width - h).max(0.));
            SPPlacement {
                item_idx: item_of[s].unwrap(),
                d_transf: to_dt((s, c.0 - w * 0.5 - BORDER, y, if turned { 180 } else { 0 })),
            }
        };
        if let (Some(old), Some(new)) = (cut, add) {
            let k = find(&sep.prob, old, &mut rng);
            let (c, turned) = centre(&sep.prob, k);
            sep.prob.remove_item(k);
            sep.prob
                .place_item(set(new, (f64::from(c.0), f64::from(c.1)), turned));
        } else if let Some(old) = cut {
            let k = find(&sep.prob, old, &mut rng);
            sep.prob.remove_item(k);
        } else if let Some(new) = add {
            let ext = sep.prob.layout().container().outer_cd().bbox();
            let item = model.instance.item(item_of[new].unwrap()).clone();
            let Some(sampler) = UniformBBoxSampler::new(
                Rect {
                    x_min: 0.,
                    x_max: ext.x_max / 4.,
                    ..ext
                },
                &item,
                ext,
            ) else {
                sep.prob.restore(&snap);
                continue;
            };
            let pose = sampler.sample(&mut rng);
            let k = sep.prob.place_item(SPPlacement {
                item_idx: item_of[new].unwrap(),
                d_transf: pose,
            });
            sep.ct = CollisionTracker::new(sep.prob.layout());
            // Least-overlap pocket over the whole ring, before anyone else moves.
            let ev = SeparationEvaluator::new(sep.prob.layout(), &item, k, &sep.ct);
            let (found, _) = search_placement(
                sep.prob.layout(),
                &item,
                Some(k),
                ev,
                SampleConfig {
                    n_container_samples: 200,
                    n_focussed_samples: 0,
                    n_coord_descents: 3,
                },
                &mut rng,
            );
            if let Some((dt, _)) = found {
                sep.prob.remove_item(k);
                sep.prob.place_item(SPPlacement {
                    item_idx: item.idx(),
                    d_transf: dt,
                });
            }
        } else if twist {
            let loose: Vec<usize> = here.iter().copied().filter(|&s| !full(s)).collect();
            if loose.is_empty() {
                sep.prob.restore(&snap);
                continue;
            }
            let (a, b) = (
                loose[rng.random_range(0..loose.len())],
                loose[rng.random_range(0..loose.len())],
            );
            if a == b {
                let k = find(&sep.prob, a, &mut rng);
                let (c, turned) = centre(&sep.prob, k);
                sep.prob.remove_item(k);
                sep.prob
                    .place_item(set(a, (f64::from(c.0), f64::from(c.1)), !turned));
            } else {
                let (i, j) = (find(&sep.prob, a, &mut rng), find(&sep.prob, b, &mut rng));
                let ((c, t), (d, r)) = (centre(&sep.prob, i), centre(&sep.prob, j));
                sep.prob.remove_item(i);
                sep.prob.remove_item(j);
                sep.prob
                    .place_item(set(a, (f64::from(d.0), f64::from(d.1)), r));
                sep.prob
                    .place_item(set(b, (f64::from(c.0), f64::from(c.1)), t));
            }
        }
        sep.ct = CollisionTracker::new(sep.prob.layout());
        let t0 = Instant::now();
        let until = end.min(t0 + patience);
        let (sol, ct) = sep.separate(
            &BasicTerminator {
                timeout: Some(until),
            },
            &mut DummySolListener,
        );
        if ct.get_total_loss() > 0. {
            sep.prob.restore(&snap);
            if eps > 0. {
                step = f64::max(step * 0.93, 0.0004);
            }
            continue;
        }
        sep.prob.restore(&sol);
        if eps > 0. {
            step = f64::min(step * 1.25, 0.04);
        }
        cur = ratio(&sep.prob);
        top = f64::max(top, cur);
        if cur > top - 0.012 {
            let mut key = vec![0; q.shapes.len()];
            for p in sep.prob.layout().placed_items().values() {
                key[shape_of[p.item().idx()]] += 1;
            }
            let e = bank.entry(key).or_insert_with(|| (cur, sol.clone()));
            if cur > e.0 {
                *e = (cur, sol);
            }
        }
    }
    // A short budget can leave time only for separating and polishing the start.
    if bank.is_empty() {
        bank.insert(used, (cur, sep.prob.save()));
    }
    let mut rank: Vec<_> = bank.into_values().collect();
    rank.sort_by(|a, b| b.0.total_cmp(&a.0));
    for (i, (_, sol)) in rank.iter().take(top_n).enumerate() {
        if i > 0 && Instant::now() > end {
            break;
        }
        let mut p = pieces(sol);
        for v in &mut p {
            v.2 = v.2.clamp(0., (q.width - all.shapes[v.0].h).max(0.));
        }
        let req = Request {
            width: q.width,
            seconds: 0.,
            threads: 1,
            seed: 0,
            shapes: q.shapes.clone(),
            items: p
                .iter()
                .map(|v| (v.0, if full(v.0) { 0 } else { -1 }))
                .collect(),
            initial: None,
        };
        let mut l = Layout::new(&req)?;
        // The relaxed contact height applies only to strict pricing proposals.
        if strict {
            l.touch = 0.0035;
        }
        let raw = f64::from(sol.strip_width());
        let Some((pose, period)) =
            certify(&l, p.iter().map(|v| (v.1, v.2, v.3)).collect(), raw, end)?
        else {
            continue;
        };
        let out: Vec<Piece> = p
            .iter()
            .zip(&pose)
            .map(|(v, r)| {
                (
                    v.0,
                    r.0 - gap(v.0),
                    (r.1 - gap(v.0)).clamp(0., (q.width - heights[v.0]).max(0.)),
                    r.2,
                )
            })
            .collect();
        let (value, area) = p
            .iter()
            .fold((0., 0.), |a, v| (a.0 + q.value[v.0], a.1 + flat(v.0)));
        writeln!(
            sink,
            "{}",
            serde_json::json!({"period": period, "ratio": value / period, "density": 100. * area / period, "pieces": out})
        )?;
        sink.flush()?;
    }
    Ok(())
}
