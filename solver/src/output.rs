//! Turning an internal layout into the official solution JSON (after exact re-validation).

use crate::engine::sheet_transform;
use crate::geom::{jitter, validate, Placed, PlacedGeom};
use crate::problem::Problem;
use anyhow::Result;
use jagua_rs::probs::spp::entities::SPSolution;
use std::fmt::Write as _;
use std::path::Path;

pub struct Exported {
    pub n: usize,
    pub json: String,
    pub min_clearance: f64,
    pub dropped: usize,
}

/// Every placed item of an internal layout, recomputed in f64 sheet coordinates from the input geometry.
pub fn placed_from_solution(problem: &Problem, shift: f64, sol: &SPSolution) -> Vec<Placed> {
    sol.layout_snapshot()
        .placed_items()
        .values()
        .map(|pi| {
            let (ti, theta, t) = sheet_transform(shift, pi.item(), pi.d_transf());
            Placed::new(problem, ti, theta, t)
        })
        .collect()
}

/// Validates placed pieces exactly, assigns them to sets and serialises the official JSON.
/// Pieces of one type are interchangeable between sets, so any `quantity` copies form a set's share of that type.
pub fn export(problem: &Problem, placed: &[Placed], n_internal: usize, meta: &str) -> Exported {
    let placed = &jitter(problem, placed);
    let v = validate(problem, placed);

    // usable copies per type, ordered left to right so that set 1 is the leftmost
    let mut by_type: Vec<Vec<usize>> = vec![vec![]; problem.types.len()];
    for (i, p) in placed.iter().enumerate() {
        if v.ok[i] {
            by_type[p.type_idx].push(i);
        }
    }
    for list in &mut by_type {
        list.sort_by(|&a, &b| (placed[a].bbox[0] + placed[a].bbox[2]).total_cmp(&(placed[b].bbox[0] + placed[b].bbox[2])));
    }
    let n = problem
        .types
        .iter()
        .zip(&by_type)
        .map(|(t, list)| list.len() / t.quantity)
        .min()
        .unwrap_or(0)
        .min(n_internal);

    let mut out = String::with_capacity(64 * 1024);
    out.push_str("{\"placements\": [");
    let mut first = true;
    for (ti, t) in problem.types.iter().enumerate() {
        for (k, &i) in by_type[ti].iter().take(n * t.quantity).enumerate() {
            let set_id = k / t.quantity + 1;
            if !first {
                out.push(',');
            }
            first = false;
            let id = serde_json::to_string(&t.id).unwrap();
            match &placed[i].geom {
                PlacedGeom::Poly(vs) => {
                    write!(out, "\n{{\"set_id\": {set_id}, \"piece_id\": {id}, \"vertices\": [").unwrap();
                    for (j, p) in vs.iter().enumerate() {
                        if j > 0 {
                            out.push(',');
                        }
                        write!(out, "[{:.10},{:.10}]", p[0], p[1]).unwrap();
                    }
                    out.push_str("]}");
                }
                PlacedGeom::Circle { c, .. } => {
                    write!(out, "\n{{\"set_id\": {set_id}, \"piece_id\": {id}, \"center\": [{:.10},{:.10}]}}", c[0], c[1]).unwrap();
                }
            }
        }
    }
    write!(out, "\n], \"meta\": {meta}}}\n").unwrap();
    let dropped = n_internal.saturating_sub(n);
    Exported { n, json: out, min_clearance: v.min_clearance, dropped }
}

pub fn empty_solution(meta: &str) -> String {
    format!("{{\"placements\": [], \"meta\": {meta}}}\n")
}

/// Write via a temporary file + rename, so a reader (or a kill) never sees a half-written file.
pub fn write_atomic(path: &Path, text: &str) -> Result<()> {
    let tmp = path.with_extension("json.tmp");
    std::fs::write(&tmp, text)?;
    std::fs::rename(&tmp, path)?;
    Ok(())
}
