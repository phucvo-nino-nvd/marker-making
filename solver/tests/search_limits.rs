use jagua_rs::geometry::DTransformation;
use rand::{SeedableRng, rngs::Xoshiro256PlusPlus};
use sparrow::eval::sample_eval::{SampleEval, SampleEvaluator};
use sparrow::sample::coord_descent::{CDConfig, refine_coord_desc};
use std::process::Command;

#[test]
fn binary_reports_its_compiled_gap() {
    let output = Command::new(env!("CARGO_BIN_EXE_nest"))
        .arg("--print-gap-mm")
        .output()
        .unwrap();
    assert!(output.status.success());
    let expected = if cfg!(feature = "train-gap-1mm") {
        "1"
    } else {
        "0"
    };
    assert_eq!(
        std::str::from_utf8(&output.stdout).unwrap().trim(),
        expected
    );
}

#[test]
fn stalled_descent_returns_the_incumbent() {
    struct Blocked(usize);
    impl SampleEvaluator for Blocked {
        fn evaluate_sample(&mut self, _: DTransformation, _: Option<SampleEval>) -> SampleEval {
            self.0 += 1;
            assert!(self.0 <= 8192, "descent failed to stop");
            SampleEval::Invalid
        }
        fn n_evals(&self) -> usize {
            self.0
        }
    }
    // Force the guard by making the normal step < limit comparison unreachable.
    let config = CDConfig {
        t_step_init: 1.0,
        t_step_limit: 0.0,
        r_step_init: 0.0,
        r_step_limit: 0.0,
        wiggle: false,
    };
    let initial = DTransformation::new(0., (1., 2.));
    let eval = SampleEval::Clear { loss: 1.0 };
    let mut blocked = Blocked(0);
    let mut rng = Xoshiro256PlusPlus::seed_from_u64(223);
    let (pose, value) = refine_coord_desc((initial, eval), &mut blocked, config, &mut rng);
    assert_eq!(blocked.0, 8192);
    assert_eq!(pose.translation(), initial.translation());
    assert_eq!(value, eval);
}
