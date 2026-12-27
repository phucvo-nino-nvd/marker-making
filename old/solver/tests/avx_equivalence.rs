//! Differential tests for the 4C transform, independent of the strip driver and benchmark data.
use jagua_rs::geometry::{
    DTransformation as Dt, Transformation,
    fail_fast::SPSurrogateConfig,
    geo_traits::TransformableFrom,
    primitives::{Circle, Point, Rect, RotationCache, SPolygon},
};
use jagua_rs::io::ext_repr::{
    ExtItem as BaseItem, ExtOrientation, ExtRotation, ExtSPolygon, ExtShape,
};
use jagua_rs::io::import::Importer;
use jagua_rs::probs::spp::entities::SPPlacement;
use jagua_rs::probs::spp::entities::SPProblem;
use jagua_rs::probs::spp::io::ext_repr::{ExtItem, ExtSPInstance};
use jagua_rs::probs::spp::io::import_instance;
use sparrow::config::DEFAULT_SPARROW_CONFIG;
use sparrow::eval::{
    sample_eval::{SampleEval, SampleEvaluator},
    sep_evaluator::SeparationEvaluator,
};
use sparrow::quantify::tracker::CollisionTracker;
use std::f32::consts::PI;

fn stock(dst: &mut [Point], src: &[Point], t: &Transformation) -> Rect {
    assert_eq!(dst.len(), src.len());
    for (p, q) in dst.iter_mut().zip(src) {
        p.transform_from(q, t);
    }
    SPolygon::generate_bounding_box(dst)
}

fn assert_same(a: &[Point], b: &[Point], aa: Rect, bb: Rect) {
    let bits = |p: &Point| [p.0.to_bits(), p.1.to_bits()];
    assert_eq!(a.len(), b.len());
    for (i, (p, q)) in a.iter().zip(b).enumerate() {
        assert_eq!(bits(p), bits(q), "vertex {i}");
    }
    let bbox = |r: Rect| [r.x_min, r.y_min, r.x_max, r.y_max].map(f32::to_bits);
    assert_eq!(bbox(aa), bbox(bb));
}

fn transforms() -> Vec<Transformation> {
    [0., -0., PI, -PI, 0.7]
        .into_iter()
        .flat_map(|angle| {
            [
                (0., 0.),
                (-0., -0.),
                (4., -10.),
                (1500_f32.next_down(), 0.002),
                (1500., -0.002),
                (1500_f32.next_up(), 0.002),
            ]
            .map(|xy| Dt::new(angle, xy).compose())
        })
        .collect()
}

fn tails() -> Vec<Vec<Point>> {
    (3..=19)
        .map(|n| {
            let mut v = vec![Point(-0., 0.), Point(12., -0.), Point(8., 10.)];
            for i in 3..n {
                v.push(Point(if i % 2 == 0 { 0. } else { -0. }, 10. / i as f32));
            }
            v
        })
        .collect()
}

fn check_kernel(src: &[Point], kernel: impl Fn(&mut [Point], &[Point], &Transformation) -> Rect) {
    let mut expected = src.to_vec();
    let mut actual = src.to_vec();
    for t in transforms() {
        let a = stock(&mut expected, src, &t);
        let b = kernel(&mut actual, src, &t);
        assert_same(&expected, &actual, a, b);
    }
}

#[test]
fn phase4c_bits_tails_and_signed_zero() {
    for src in tails() {
        check_kernel(&src, SPolygon::transform_vertices_avx);
    }
}

#[test]
fn phase4c_reflection_reuse_and_surrogate() {
    let mut poly = SPolygon::new(vec![
        Point(0., 0.),
        Point(9., 0.),
        Point(10., 4.),
        Point(4., 2.),
        Point(-0., 4.),
    ])
    .unwrap();
    poly.generate_surrogate(SPSurrogateConfig {
        n_pole_limits: [(4, 0.), (3, 0.75), (2, 0.85)],
        ff_pole_area_ratio: 0.75,
    })
    .unwrap();
    let circle = |p: Circle| [p.center.0, p.center.1, p.radius].map(f32::to_bits);
    let (mut a, mut b) = (poly.clone(), poly.clone());
    for reflected in [false, true, true, false] {
        for angle in [0., PI, 0.7] {
            let t = Dt::new(angle, (8., -4.))
                .with_reflection(reflected)
                .compose();
            a.transform_from(&poly, &t);
            b.transform_from_avx(&poly, &t);
            assert_same(a.vertices(), b.vertices(), a.bbox(), b.bbox());
            assert_eq!(circle(a.poi()), circle(b.poi()));
            let (sa, sb) = (a.surrogate(), b.surrogate());
            assert_eq!(sa.convex_hull_indices, sb.convex_hull_indices);
            assert_eq!(sa.poles.len(), sb.poles.len());
            for (&p, &q) in sa.poles.iter().zip(&sb.poles) {
                assert_eq!(circle(p), circle(q));
            }
        }
    }
}

// Two copies separated by 4 mm. Evaluate a fixed list across the neighbour
// and wall, preserving both the search transform and loss bound per sample.
fn fixture() -> SPProblem {
    let importer = Importer::new(DEFAULT_SPARROW_CONFIG.cde_config, None, None);
    let ext = ExtSPInstance {
        name: "two rectangles".into(),
        strip_height: 128.,
        min_item_separation: 0.,
        items: vec![ExtItem {
            base: BaseItem {
                id: 0,
                orientation: ExtOrientation {
                    rotation: ExtRotation::Discrete {
                        angles: vec![0., 180.],
                    },
                    reflection_axes: vec![],
                },
                shape: ExtShape::SimplePolygon(ExtSPolygon(vec![
                    (0., 0.),
                    (80., 0.),
                    (80., 40.),
                    (0., 40.),
                ])),
                min_quality: None,
            },
            demand: 2,
        }],
    };
    let mut prob = SPProblem::new(import_instance(&importer, &ext).unwrap()).unwrap();
    prob.change_strip_width(256.).unwrap();
    // Importer centers each 80 x 40 rectangle. Leave 4 mm beside the wall and between items.
    for x in [44., 128.] {
        prob.place_item(SPPlacement {
            item_idx: 0,
            d_transf: Dt::new(0., (x, 24.)),
        });
    }
    prob
}

fn samples(prob: &SPProblem) -> Vec<(Dt, Option<SampleEval>)> {
    let item = prob.layout().placed_items().values().next().unwrap();
    let (x, y) = item.d_transf().translation();
    let contact = x + 4.;
    let mut v = Vec::new();
    for angle in [0., PI] {
        for tx in [
            x - 8.,
            x,
            contact.next_down(),
            contact,
            contact.next_up(),
            x + 7.,
            x + 32.,
            2. * x,
        ] {
            for bound in [
                None,
                Some(SampleEval::Clear { loss: 0. }),
                Some(SampleEval::Collision { loss: 0.1 }),
            ] {
                v.push((Dt::new(angle, (tx, y)), bound));
            }
        }
    }
    v
}

fn evaluators<'a>(
    prob: &'a SPProblem,
    tracker: &'a CollisionTracker,
) -> [SeparationEvaluator<'a>; 2] {
    let layout = prob.layout();
    let (pk, p) = layout.placed_items().iter().next().unwrap();
    [false, true]
        .map(|avx| SeparationEvaluator::new(layout, p.item(), pk, tracker).with_vertex_avx(avx))
}

fn check_samples(prob: &SPProblem) {
    let tracker = CollisionTracker::new(prob.layout());
    let [mut stock, mut simd] = evaluators(prob, &tracker);
    let code = |v: SampleEval| match v {
        SampleEval::Invalid => (0, 0),
        SampleEval::Clear { loss } => (1, loss.to_bits()),
        SampleEval::Collision { loss } => (2, loss.to_bits()),
    };
    let mut seen = [false; 3];
    for (dt, limit) in samples(prob) {
        let expected = code(stock.evaluate_sample(dt, limit));
        assert_eq!(
            expected,
            code(simd.evaluate_sample(dt, limit)),
            "{dt:?} {limit:?}"
        );
        seen[expected.0] = true;
    }
    assert_eq!(
        seen, [true; 3],
        "fixture must exercise early exit, clear and collision samples"
    );
}

#[test]
fn phase4c_near_contact_and_early_exit() {
    check_samples(&fixture());
}

#[test]
fn rotation_cache_preserves_points_poles_and_hull_across_fallbacks() {
    let mut poly = SPolygon::new(vec![
        Point(0., 0.),
        Point(9., -0.),
        Point(10., 4.),
        Point(4., 2.),
        Point(-0., 4.),
    ])
    .unwrap();
    poly.generate_surrogate(SPSurrogateConfig {
        n_pole_limits: [(4, 0.), (3, 0.75), (2, 0.85)],
        ff_pole_area_ratio: 0.75,
    })
    .unwrap();
    let circle = |p: Circle| [p.center.0, p.center.1, p.radius].map(f32::to_bits);
    for cached in [[(0., false), (-0., false)], [(PI, false), (0.7, true)]] {
        let mut cache = RotationCache::new(&poly);
        let (mut stock, mut actual) = (poly.clone(), poly.clone());
        for (angle, reflected) in [cached[0], cached[1], (-PI, true), cached[0], cached[1]] {
            for xy in [
                (0., 0.),
                (-0., -0.),
                (1500_f32.next_down(), 0.002),
                (1500_f32.next_up(), -0.002),
                (-10., -4.),
                (1_000_000., -10_000.),
            ] {
                let dt = Dt::new(angle, xy).with_reflection(reflected);
                stock.transform_from(&poly, &dt.compose());
                let hit = cache.try_transform(&mut actual, dt);
                assert_eq!(hit, angle != -PI);
                if !hit {
                    actual.transform_from_avx(&poly, &dt.compose());
                }
                assert_same(
                    stock.vertices(),
                    actual.vertices(),
                    stock.bbox(),
                    actual.bbox(),
                );
                assert_eq!(circle(stock.poi()), circle(actual.poi()));
                let (a, b) = (stock.surrogate(), actual.surrogate());
                assert_eq!(a.convex_hull_indices, b.convex_hull_indices);
                assert_eq!(a.poles.len(), b.poles.len());
                for (&p, &q) in a.poles.iter().zip(&b.poles) {
                    assert_eq!(circle(p), circle(q));
                }
            }
        }
    }
}

#[test]
fn rotation_cache_matches_bounded_samples_near_contact() {
    let prob = fixture();
    let layout = prob.layout();
    let tracker = CollisionTracker::new(layout);
    let (pk, p) = layout.placed_items().iter().next().unwrap();
    let make = |cached, avx| {
        SeparationEvaluator::new(layout, p.item(), pk, &tracker)
            .with_vertex_avx(avx)
            .with_rotation_cache(cached)
    };
    let mut stock = make(false, false);
    let mut cached = [make(true, false), make(true, true)];
    let code = |v| match v {
        SampleEval::Invalid => (0, 0),
        SampleEval::Clear { loss } => (1, loss.to_bits()),
        SampleEval::Collision { loss } => (2, loss.to_bits()),
    };
    for (dt, limit) in samples(&prob).into_iter().cycle().take(96) {
        for pose in [dt, dt.with_reflection(true), Dt::new(0.7, dt.translation())] {
            let expected = code(stock.evaluate_sample(pose, limit));
            for eval in &mut cached {
                assert_eq!(code(eval.evaluate_sample(pose, limit)), expected);
                assert_eq!(eval.n_evals(), stock.n_evals());
            }
        }
    }
}
