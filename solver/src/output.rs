//! Turning an internal layout into the official solution JSON (after exact re-validation).

use crate::engine::sheet_transform;
use crate::geom::{jitter, validate, Placed, PlacedGeom};
use crate::problem::{Problem, Shape};
use crate::Rotation;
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

/// Restore the exact grain direction after floating-point search and polishing.
/// Keep the bounding box centered and validate again before accepting the pose.
fn align(problem: &Problem, p: &Placed, rotation: Rotation) -> Placed {
    if p.theta == 0.0 || matches!(p.geom, PlacedGeom::Circle { .. }) {
        return p.clone();
    }
    let angle = if rotation == Rotation::BySet && p.theta.cos() < 0.0 {
        std::f64::consts::PI
    } else {
        0.0
    };
    let b = Placed::new(problem, p.type_idx, angle, [0.0; 2]).bbox;
    let t = [0, 1].map(|i| (p.bbox[i] + p.bbox[i+2] - b[i] - b[i+2]) / 2.0);
    Placed::new(problem, p.type_idx, angle, t)
}

/// Validates placed pieces exactly, assigns them to sets and serialises the official JSON.
pub fn export(problem: &Problem, placed: &[Placed], n_internal: usize, rotation: Rotation, meta: impl FnOnce(usize) -> String) -> Exported {
    let placed = &match rotation {
        Rotation::Free => jitter(problem, placed),
        _ => placed.iter().map(|p| align(problem, p, rotation)).collect(),
    };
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
    if rotation == Rotation::BySet {
        // Keep the same number of forward sets for every polygon type.
        // Remaining half-turn copies then share set IDs. Circles fit either group.
        let mut forward = n_internal;
        for (piece, list) in problem.types.iter().zip(&mut by_type) {
            if matches!(piece.shape, Shape::Polygon(_)) {
                list.sort_by_key(|&i| placed[i].theta != 0.0);
                let split = list.partition_point(|&i| placed[i].theta == 0.0);
                forward = forward.min(split / piece.quantity);
            }
        }
        for (piece, list) in problem.types.iter().zip(&mut by_type) {
            if matches!(piece.shape, Shape::Polygon(_)) {
                let split = list.partition_point(|&i| placed[i].theta == 0.0);
                list.drain(forward * piece.quantity..split);
            }
        }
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
    let meta = meta(n);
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
