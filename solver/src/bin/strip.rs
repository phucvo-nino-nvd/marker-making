//! One cutting marker. Read one JSON request, stream strictly improving complete
//! placements as JSON lines. Units are mm and angles are exact half-turns.
//! Uses the vendored Sparrow and jagua-rs as search engines only. No legacy
//! fixed-length objective, continuous rotation, jitter or cutting allowance.
#[path = "strip/outline.rs"]
mod outline;
#[path = "strip/polish.rs"]
mod polish;
#[path = "strip/price.rs"]
mod price;
#[path = "strip/ring.rs"]
mod ring;
#[path = "strip/search.rs"]
mod search;
#[cfg(test)]
#[path = "strip/tests.rs"]
mod tests;

use anyhow::{Result, ensure};
use outline::Layout;
use serde::{Deserialize, Serialize};
use std::io::{self, BufRead, Write};
use std::time::{Duration, Instant};

type Point = [f64; 2];
// Absolute lower left corner of the transformed bounding box, angle in degrees.
type Pose = (f64, f64, i16);

#[derive(Deserialize)]
struct Request {
    #[serde(rename = "W")]
    width: f64,
    seconds: f64,
    threads: usize,
    seed: u64,
    shapes: Vec<Vec<Point>>,
    // (shape index, required angle), -1 permits either half-turn.
    items: Vec<(usize, i16)>,
    initial: Option<Vec<Pose>>,
}

#[derive(Serialize)]
struct Answer<'a> {
    length_mm: f64,
    poses: &'a [Pose],
}

struct Results<'a, 'b> {
    layout: &'a Layout<'b>,
    best: Vec<Pose>,
    length: f64,
    deadline: Instant,
    sink: &'a mut dyn Write,
    failed: bool,
}

impl Results<'_, '_> {
    fn publish(&mut self, p: &[Pose]) {
        let length = self.layout.length(p);
        if self.failed || length >= self.length || !self.layout.feasible(p) {
            return;
        }
        let answer = Answer {
            length_mm: length,
            poses: p,
        };
        if serde_json::to_writer(&mut self.sink, &answer).is_err()
            || self
                .sink
                .write_all(b"\n")
                .and_then(|_| self.sink.flush())
                .is_err()
        {
            self.failed = true;
            return;
        }
        self.length = length;
        self.best = p.to_vec();
    }

    fn consider(&mut self, mut p: Vec<Pose>) {
        if !self.layout.normalize(&mut p) {
            return;
        }
        self.publish(&p);
        if Instant::now() < self.deadline
            && let Some(q) = self.layout.compact(&p)
        {
            self.publish(&q);
        }
    }
}

fn run(req: &Request, sink: &mut dyn Write, polish_only: bool) -> Result<()> {
    let start = Instant::now();
    ensure!(
        req.seconds.is_finite() && req.seconds >= 0.,
        "invalid duration"
    );
    let budget = Duration::try_from_secs_f64(req.seconds)?;
    let deadline = start
        .checked_add(budget)
        .ok_or_else(|| anyhow::anyhow!("invalid deadline"))?;
    let layout = Layout::new(req)?;
    let mut out = Results {
        layout: &layout,
        best: Vec::new(),
        length: f64::INFINITY,
        deadline,
        sink,
        failed: false,
    };
    if let Some(warm) = &req.initial {
        out.consider(warm.clone());
    }
    let warm = !out.best.is_empty();
    ensure!(
        !polish_only || warm,
        "--polish needs a usable initial layout"
    );
    if !warm {
        out.consider(layout.shelves());
    }
    ensure!(out.length.is_finite(), "could not form a complete strip");
    let lower_bound = (0..req.items.len()).map(|i| layout.shape(i).w).fold(
        (0..req.items.len())
            .map(|i| layout.shape(i).area)
            .sum::<f64>()
            / req.width,
        f64::max,
    );
    if polish_only {
        polish::polish(&mut out, deadline, lower_bound, None);
        return Ok(());
    }
    if out.length > lower_bound + 1e-9
        && Instant::now() < deadline
        && !out.failed
        && let Err(error) = search::improve(&mut out, warm, lower_bound)
    {
        // A failed f32 import or construction cannot invalidate an emitted f64 answer.
        eprintln!("strip: {error:#}");
    }
    Ok(())
}

fn main() -> Result<()> {
    let mut line = String::new();
    io::stdin().lock().read_line(&mut line)?;
    let mut out = io::stdout().lock();
    let mut args = std::env::args().skip(1);
    let mode = args.next();
    ensure!(args.next().is_none(), "expected a single strip mode");
    match mode.as_deref() {
        Some("--price") => price::run(&line, &mut out),
        Some("--ring") => ring::run(&serde_json::from_str(&line)?, &mut out),
        Some("--b911") => {
            sparrow::sample::search::enable_vacancies();
            run(&serde_json::from_str(&line)?, &mut out, false)
        }
        None | Some("--polish") => run(&serde_json::from_str(&line)?, &mut out, mode.is_some()),
        _ => anyhow::bail!("usage: strip [--b911 | --polish | --ring | --price]"),
    }
}
