use super::*;

fn toy() -> Request {
    Request {
        width: 80.,
        seconds: 0.,
        threads: 2,
        seed: 223,
        shapes: vec![
            // Clockwise, well away from the origin, with a collinear point.
            vec![[901., -11.], [901., 69.], [981., -11.], [941., -11.]],
            vec![[0., 0.], [30., 0.], [30., 20.], [0., 20.]],
            vec![
                [0., 0.],
                [50., 0.],
                [50., 50.],
                [40., 50.],
                [40., 10.],
                [10., 10.],
                [10., 50.],
                [0., 50.],
            ],
        ],
        items: vec![(0, 0), (0, 180)],
        initial: None,
    }
}

fn solve(req: &Request) -> Vec<(f64, Vec<Pose>)> {
    #[derive(Deserialize)]
    struct Line {
        length_mm: f64,
        poses: Vec<Pose>,
    }
    let mut bytes = Vec::<u8>::new();
    run(req, &mut bytes, false).unwrap();
    let layout = Layout::new(req).unwrap();
    let mut last = f64::INFINITY;
    String::from_utf8(bytes)
        .unwrap()
        .lines()
        .map(|line| {
            let line: Line = serde_json::from_str(line).unwrap();
            assert!(layout.feasible(&line.poses));
            assert!(line.length_mm < last);
            assert!((layout.length(&line.poses) - line.length_mm).abs() < 1e-8);
            last = line.length_mm;
            (last, line.poses)
        })
        .collect()
}

#[test]
fn boundary_contact_and_exact_pair_compaction() {
    let req = toy();
    let layout = Layout::new(&req).unwrap();
    let p = vec![(0., 0., 0), (80., 0., 180)];
    assert!(layout.feasible(&p));
    let q = layout.compact(&p).unwrap();
    assert!(layout.feasible(&q));
    assert_eq!(q[1], (0., 0., 180));
    assert_eq!(layout.length(&q), 80.);
    assert!(!layout.feasible(&[(0., 0., 0), (0., 0., 0)]));
    assert!(!layout.feasible(&[(0., 0., 0), (0., 0., 90)]));
    assert!(!layout.feasible(&[(0., 0., 0), (0., 0.001, 180)]));
}

#[test]
fn concave_multi_interval_touch_and_containment() {
    let mut req = toy();
    req.items = vec![(2, -1), (1, -1)];
    let layout = Layout::new(&req).unwrap();
    for (angle, y) in [(0, 10.), (180, 20.)] {
        let p = [(0., 0., angle), (10., y, 180)];
        assert!(layout.feasible(&p));
        assert_eq!(layout.compact(&p).unwrap(), p);
        for x in [0., 9.9999, 10.0001, 22., 49.] {
            assert!(!layout.feasible(&[p[0], (x, y, 0)]));
        }
    }
    assert!(!layout.feasible(&[(0., 0., 0), (10., 9.999, 180)]));
    assert!(layout.feasible(&[(0., 0., 0), (10., 50., 180)]));
    req.items = vec![(0, -1), (1, -1)];
    assert!(
        !Layout::new(&req)
            .unwrap()
            .feasible(&[(0., 0., 0), (2., 2., 0)])
    );
}

#[test]
fn incumbent_preserved_without_budget() {
    let mut req = toy();
    req.initial = Some(vec![(333., 0., 0), (333., 0., 180)]);
    assert_eq!(solve(&req), vec![(80., vec![(0., 0., 0), (0., 0., 180)])]);
    req.initial = Some(vec![(0., 0., 0), (0., 0., 0)]);
    assert_eq!(solve(&req)[0].0, 160.);
}

#[test]
fn all_copies_and_directions_survive_search_and_reimport() {
    let mut req = toy();
    req.width = 132.;
    req.items = vec![
        (0, -1),
        (1, 0),
        (1, 180),
        (0, 0),
        (1, 0),
        (0, 180),
        (2, -1),
        (1, -1),
    ];
    req.seconds = 0.18;
    let cold = solve(&req);
    assert!(!cold.is_empty());
    let (length, poses) = cold.last().unwrap();
    req.initial = Some(poses.clone());
    let warm = solve(&req);
    assert!(warm[0].0 <= *length + 1e-8);
    assert_eq!(&warm[0].1, poses);
}

#[test]
fn rejects_wrong_inventory_angle_and_height() {
    for item in [(5, 0), (0, 90), (0, 45)] {
        let mut req = toy();
        req.items = vec![item];
        assert!(Layout::new(&req).is_err());
    }
    let mut req = toy();
    req.width = 79.;
    assert!(Layout::new(&req).is_err());
}

#[test]
fn rectangle_stack_first_checkpoint_is_fully_valid() {
    let mut req = toy();
    req.items = vec![(1, -1); 12];
    let answer = solve(&req);
    assert_eq!(
        answer,
        vec![(
            90.,
            (0..12)
                .map(|i| ((i / 4) as f64 * 30., (i % 4) as f64 * 20., 0))
                .collect()
        )]
    );
}

#[test]
fn exact_lp_slides_a_pair_along_their_common_diagonal() {
    let mut req = toy();
    req.width = 100.;
    req.seconds = 0.5;
    req.initial = Some(vec![(0., 20., 0), (20., 0., 180)]);
    let layout = Layout::new(&req).unwrap();
    let q = layout.compact(req.initial.as_ref().unwrap()).unwrap();
    assert_eq!(layout.length(&q), 100.);
    let mut stream = Vec::new();
    run(&req, &mut stream, true).unwrap();
    let rows: Vec<serde_json::Value> = String::from_utf8(stream)
        .unwrap()
        .lines()
        .map(|line| serde_json::from_str(line).unwrap())
        .collect();
    assert!(rows.last().unwrap()["length_mm"].as_f64().unwrap() < 80.00001);
    for row in rows {
        let p: Vec<Pose> = serde_json::from_value(row["poses"].clone()).unwrap();
        assert!(layout.feasible(&p));
        assert_eq!(p[0].2, 0);
        assert_eq!(p[1].2, 180);
    }
}

#[test]
fn seam_perturbation_keeps_orientation_and_inventory() {
    use rand::{SeedableRng, rngs::Xoshiro256PlusPlus};
    let mut rng = Xoshiro256PlusPlus::seed_from_u64(51);
    for free in [true, false] {
        let mut req = toy();
        req.width = 200.;
        req.items = (0..21)
            .map(|i| (i % 3, if free { -1 } else { (i % 2) as i16 * 180 }))
            .collect();
        let layout = Layout::new(&req).unwrap();
        let mut p = layout.shelves();
        for _ in 0..64 {
            let q = search::seam(&layout, &p, &mut rng).unwrap();
            assert!(layout.feasible(&q));
            p = q;
        }
    }
}

#[test]
fn polish_only_requires_a_usable_layout() {
    let mut req = toy();
    let mut bytes = Vec::new();
    assert!(run(&req, &mut bytes, true).is_err());
    req.initial = Some(vec![(0., 0., 180), (0., 0., 0)]);
    assert!(run(&req, &mut bytes, true).is_err());
    assert!(bytes.is_empty());
}

#[test]
fn f32_import_opens_a_flat_seam_without_charging_the_answer() {
    let mut req = toy();
    req.width = 20.;
    req.items = vec![(1, 0), (1, 180)];
    let layout = Layout::new(&req).unwrap();
    let p = vec![(0., 0., 0), (30., 0., 180)];
    let q = polish::reopen(&layout, &p, Instant::now() + Duration::from_secs(1), 0.002).unwrap();
    assert!(layout.feasible(&q));
    assert!(q[1].0 - q[0].0 > 30.0019);
    assert_eq!(layout.compact(&q).unwrap(), p);
}

#[test]
fn polish_alone_preserves_a_zero_budget_complete_marker() {
    let mut req = toy();
    req.threads = 1;
    req.initial = Some(vec![(25., 0., 0), (105., 0., 180)]);
    let mut stream = Vec::new();
    run(&req, &mut stream, true).unwrap();
    let line: serde_json::Value = serde_json::from_slice(&stream).unwrap();
    assert_eq!(line["length_mm"].as_f64(), Some(160.));
    assert_eq!(line["poses"][1][2].as_i64(), Some(180));
}

#[test]
fn periodic_compaction_checks_both_sides_of_the_seam() {
    let mut req = toy();
    req.items = vec![(1, 0), (1, 180)];
    let layout = Layout::new(&req).unwrap();
    let start = vec![(1., 0., 0), (40., 0., 180)];
    // Both pieces fit in an open strip, but a 55 mm repeat intersects its neighbour.
    assert!(layout.feasible(&start));
    let end = Instant::now() + Duration::from_secs(1);
    assert!(
        ring::certify(&layout, start.clone(), 55., end)
            .unwrap()
            .is_none()
    );
    let (cell, period) = ring::certify(&layout, start, 77., end).unwrap().unwrap();
    assert!((period - 60.).abs() < 1e-7);
    let poses = polish::unroll(&layout, &cell, period, 3);
    req.items = req.items.repeat(3);
    assert!(Layout::new(&req).unwrap().feasible(&poses));
}

#[test]
fn pricing_rejects_missing_values_and_overfilled_inventory() {
    let mut request = serde_json::json!({
        "W": 80., "seconds": 1., "seed": 3, "shapes": [toy().shapes[1]],
        "kin": [0], "value": [], "cap": [1], "max_items": 3, "hot": 0.002,
        "start": [[0, 0, 0, 0], [0, 31, 0, 180]], "period": 65.
    });
    let reject = |q: &serde_json::Value| {
        price::run(&q.to_string(), &mut Vec::new())
            .unwrap_err()
            .to_string()
    };
    assert!(reject(&request).contains("pricing vectors"));
    request["value"] = serde_json::json!([7.5]);
    assert!(reject(&request).contains("piece cap"));
}
