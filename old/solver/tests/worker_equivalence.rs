//! Fixed-work regression for the process-wide transform switches. No order files or timers.
#![cfg(not(target_arch = "wasm32"))]

use jagua_rs::geometry::DTransformation as Dt;
use jagua_rs::io::ext_repr::{
    ExtItem as BaseItem, ExtOrientation, ExtRotation, ExtSPolygon, ExtShape,
};
use jagua_rs::io::import::Importer;
use jagua_rs::probs::spp::entities::{SPPlacement, SPProblem};
use jagua_rs::probs::spp::io::ext_repr::{ExtItem, ExtSPInstance};
use jagua_rs::probs::spp::io::import_instance;
use rand::{Rng, SeedableRng, prelude::SliceRandom, rngs::Xoshiro256PlusPlus};
use serde::{Deserialize, Serialize};
use sparrow::config::DEFAULT_SPARROW_CONFIG;
use sparrow::eval::sep_evaluator::SeparationEvaluator;
use sparrow::optimizer::separator::Separator;
use sparrow::quantify::tracker::CollisionTracker;
use sparrow::sample::search::search_placement;
use std::process::Command;

const CHILD: &str = "IU_TEST_WORKER_CHILD";
const SWEEPS: usize = 3;

fn fixture() -> SPProblem {
    // More area than the strip allows, so every sweep must handle collisions.
    // The pentagon also exercises the scalar tail of the vertex transform.
    let shapes = [
        vec![(0., 0.), (72., 0.), (72., 40.), (0., 40.)],
        vec![(0., 0.), (72., 0.), (72., 24.), (56., 40.), (0., 40.)],
    ];
    let items = shapes
        .into_iter()
        .enumerate()
        .map(|(id, points)| ExtItem {
            base: BaseItem {
                id: id as u64,
                orientation: ExtOrientation {
                    rotation: ExtRotation::Discrete {
                        angles: vec![0., 180.],
                    },
                    reflection_axes: vec![],
                },
                shape: ExtShape::SimplePolygon(ExtSPolygon(points)),
                min_quality: None,
            },
            demand: 3,
        })
        .collect();
    let ext = ExtSPInstance {
        name: "overlapping pieces".into(),
        strip_height: 70.,
        min_item_separation: 0.,
        items,
    };
    let importer = Importer::new(DEFAULT_SPARROW_CONFIG.cde_config, None, None);
    let mut prob = SPProblem::new(import_instance(&importer, &ext).unwrap()).unwrap();
    prob.change_strip_width(180.).unwrap();
    for col in 0..3 {
        for row in 0..2 {
            prob.place_item(SPPlacement {
                item_idx: (col + row) % 2,
                d_transf: Dt::new(0., (38. + 52. * col as f32, 21. + 28. * row as f32)),
            });
        }
    }
    prob
}

#[derive(Debug, PartialEq, Serialize, Deserialize)]
struct State {
    rng: [u64; 4],
    totals: [u32; 2],
    // Stable tracker index, item type, x, y, rotation, reflection, loss and weighted loss.
    pieces: Vec<[u32; 8]>,
}

fn state(prob: &SPProblem, ct: &CollisionTracker, rng: &Xoshiro256PlusPlus) -> State {
    let mut rng = rng.clone();
    State {
        rng: std::array::from_fn(|_| rng.next_u64()),
        totals: [
            ct.get_total_loss().to_bits(),
            ct.get_total_weighted_loss().to_bits(),
        ],
        pieces: prob
            .layout()
            .placed_items()
            .iter()
            .map(|(pk, piece)| {
                let dt = piece.d_transf();
                let (x, y) = dt.translation();
                [
                    ct.pk_idx_map[pk] as u32,
                    piece.item().idx() as u32,
                    x.to_bits(),
                    y.to_bits(),
                    dt.rotation().to_bits(),
                    dt.reflected as u32,
                    ct.get_loss(pk).to_bits(),
                    ct.get_weighted_loss(pk).to_bits(),
                ]
            })
            .collect(),
    }
}

#[derive(Debug, PartialEq, Serialize, Deserialize)]
struct Sweep {
    // Stable tracker index and number of evaluations, in move order.
    moves: Vec<(usize, usize)>,
    state: State,
}

fn trajectory() -> Vec<Sweep> {
    let mut config = DEFAULT_SPARROW_CONFIG.expl_cfg.separator_config;
    config.n_workers = 2;
    config.max_threads = 1;
    let mut sep = Separator::new(fixture(), Xoshiro256PlusPlus::seed_from_u64(223), config);
    let mut worker = sep.workers.pop().unwrap();
    let mut replay = sep.workers.pop().unwrap();
    replay.rng = worker.rng.clone();
    let mut sweeps = Vec::new();
    for step in 0..SWEEPS {
        let stats = worker.move_items();
        assert!(stats.total_moves > 0 && stats.total_evals > stats.total_moves);

        // move_items exposes only counts. Replay its shuffle and search to record the
        // order, checking the replay against the production worker after each sweep.
        let mut keys: Vec<_> = replay
            .prob
            .layout()
            .placed_items()
            .keys()
            .filter(|&pk| replay.ct.get_loss(pk) > 0.)
            .collect();
        keys.shuffle(&mut replay.rng);
        let mut moves = Vec::new();
        for pk in keys {
            if replay.ct.get_loss(pk) <= 0. {
                continue;
            }
            let layout = replay.prob.layout();
            let item = layout.placed_items()[pk].item();
            let evaluator = SeparationEvaluator::new(layout, item, pk, &replay.ct);
            let (best, count) = search_placement(
                layout,
                item,
                Some(pk),
                evaluator,
                replay.sample_config,
                &mut replay.rng,
            );
            moves.push((replay.ct.pk_idx_map[pk], count));
            replay.move_item(pk, best.unwrap().0);
        }
        assert_eq!(stats.total_moves, moves.len());
        assert_eq!(stats.total_evals, moves.iter().map(|m| m.1).sum::<usize>());
        worker.ct.update_weights();
        replay.ct.update_weights();
        let end = state(&worker.prob, &worker.ct, &worker.rng);
        assert_eq!(
            end,
            state(&replay.prob, &replay.ct, &replay.rng),
            "replay at sweep {step}"
        );
        sweeps.push(Sweep { moves, state: end });
    }
    sweeps
}

fn child(mode: &str, cache: &str) -> Vec<Sweep> {
    // Sparrow caches flags on first use. Never mutate the test harness environment.
    let output = Command::new(std::env::current_exe().unwrap())
        .args([
            "--exact",
            "worker_equivalence",
            "--nocapture",
            "--test-threads=1",
        ])
        .env(CHILD, "1")
        .env("IU_C_RUST", mode)
        .env("IU_C_ROT_CACHE", cache)
        .output()
        .unwrap();
    assert!(
        output.status.success(),
        "IU_C_RUST={mode} IU_C_ROT_CACHE={cache}: {}\n{}",
        String::from_utf8_lossy(&output.stdout),
        String::from_utf8_lossy(&output.stderr)
    );
    let stdout = String::from_utf8(output.stdout).unwrap();
    let json = stdout
        .lines()
        .find_map(|s| s.strip_prefix("WORKER "))
        .expect("missing trace");
    serde_json::from_str(json).unwrap()
}

#[test]
fn worker_equivalence() {
    if std::env::var_os(CHILD).is_some() {
        println!("\nWORKER {}", serde_json::to_string(&trajectory()).unwrap());
        return;
    }
    let stock = child("0", "0");
    assert_eq!(stock.len(), SWEEPS);
    for (mode, cache) in [("1", "0"), ("0", "1"), ("1", "1")] {
        let other = child(mode, cache);
        assert_eq!(other.len(), SWEEPS);
        for step in 0..SWEEPS {
            assert_eq!(
                stock[step], other[step],
                "IU_C_RUST={mode} IU_C_ROT_CACHE={cache} differs at sweep {step}"
            );
        }
    }
}
