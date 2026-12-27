// Host controller for compress.cu, shared by both nest builds. Types are
// imported from the solver so there is only one host definition of each ABI.
use crate::cuda_driver::{Arena, INVALID, Session, Status, TIMEOUT, elapsed};
use std::time::Instant;

fn valid(p: &Params) -> bool {
    (1..=512).contains(&p.kinds)
        && (1..=4096).contains(&p.pieces)
        && (1..=1_000_000).contains(&p.points)
        && (1..=250_000).contains(&p.pairs)
        && (0..=32_000_000).contains(&p.cells)
        && (1..=64).contains(&p.lanes)
        && (1..=32_768).contains(&p.steps)
        && (4.0..=100.0).contains(&p.travel)
}

// Reject bad batch indices before they become device reads. Count zero
// denotes a circle with boundary samples and no distance-field allocation.
fn validate(p: &Params, maps: &[Map], poses: &[Pose], pairs: &[[i32; 2]]) -> Status<i32> {
    let in_bounds = |offset: i32, count: i32, cap: i32| {
        offset >= 0 && count >= 0 && offset.checked_add(count).is_some_and(|end| end <= cap)
    };
    let mut biggest = 0;
    for m in maps {
        let size = m.nx.checked_mul(m.ny).ok_or(INVALID)?;
        if !in_bounds(m.first, m.count, p.points)
            || !in_bounds(m.points, m.samples, p.points)
            || !in_bounds(m.offset, size, p.cells)
            || m.nx < 0
            || m.ny < 0
            || (m.count > 0 && (m.nx < 2 || m.ny < 2))
        {
            return Err(INVALID);
        }
        biggest = biggest.max(size);
    }
    if poses.iter().any(|v| !(0..p.kinds).contains(&v.kind))
        || pairs.iter().flatten().any(|i| !(0..p.pieces).contains(i))
    {
        return Err(INVALID);
    }
    Ok(biggest)
}

// Same preconditions as the original iu_compress: host buffer sizes come from
// the batch, outputs are disjoint and the device lease stays alive through drop.
#[allow(clippy::too_many_arguments)]
pub(super) unsafe fn iu_compress(
    image: *const u8,
    uuid: *const u8,
    params: *const Params,
    shapes: *const Map,
    vertices: *const [f32; 2],
    input: *const Pose,
    pairs: *const [i32; 2],
    best: *mut Pose,
    scores: *mut Score,
    budget: f32,
    stats: *mut Stats,
) -> i32 {
    let start = Instant::now();
    let (p, stats) = unsafe { (&*params, &mut *stats) };
    let outcome = (|| -> Status<()> {
        if !valid(p) {
            return Err(INVALID);
        }
        let kinds = p.kinds as usize;
        let lanes = p.lanes as usize;
        let pieces = p.pieces as usize;
        let edges = p.pairs as usize;
        let n = lanes * pieces;
        let mut arena = Arena::default();
        let shape = arena.reserve::<Map>(kinds)?;
        let vertex = arena.reserve::<[f32; 2]>(p.points as usize)?;
        let poses = arena.reserve::<Pose>(pieces)?;
        let pair = arena.reserve::<[i32; 2]>(edges)?;
        let pressure = arena.reserve::<f32>(edges * lanes)?;
        let sdf = arena.reserve::<f32>(p.cells as usize)?;
        let state = arena.reserve::<[f32; 8]>(n)?;
        let push = arena.reserve::<[f32; 6]>(n)?;
        let output = arena.reserve::<Pose>(n)?;
        let score = arena.reserve::<Score>(lanes)?;
        stats.workspace = arena.bytes as u64;
        let maps = unsafe { std::slice::from_raw_parts(shapes, kinds) };
        let input = unsafe { std::slice::from_raw_parts(input, pieces) };
        let pairs = unsafe { std::slice::from_raw_parts(pairs, edges) };
        let biggest = validate(p, maps, input, pairs)?;
        let device =
            unsafe { Session::open(image, &*uuid.cast::<[u8; 16]>(), arena.bytes, start, budget)? };
        let field = device.function(c"field")?;
        let initialize = device.function(c"initialize")?;
        let collisions = device.function(c"collisions")?;
        let update = device.function(c"update")?;
        unsafe {
            device.upload(shape, maps)?;
            device.upload(
                vertex,
                std::slice::from_raw_parts(vertices, p.points as usize),
            )?;
            device.upload(poses, input)?;
            device.upload(pair, pairs)?;
        }
        device.zero(output, n * size_of::<Pose>())?;
        device.zero(pressure, lanes * edges * size_of::<f32>())?;
        // Workspace order in model.h differs from allocation order (sdf before pressure).
        let mut w = [
            shape, vertex, poses, pair, sdf, pressure, state, push, output, score,
        ]
        .map(|o| device.address(o));
        let mut step = 0i32;
        let mut args = [
            params.cast_mut().cast(),
            (&raw mut w).cast(),
            (&raw mut step).cast(),
        ];
        if elapsed(start) >= budget {
            return Err(TIMEOUT);
        }
        unsafe {
            if biggest > 0 {
                device.launch(
                    field,
                    (biggest as u32).div_ceil(256),
                    kinds as u32,
                    256,
                    &mut args,
                )?;
            }
            device.launch(
                initialize,
                (pieces as u32).div_ceil(128),
                lanes as u32,
                128,
                &mut args,
            )?;
        }
        device.sync()?;
        stats.setup_ms = elapsed(start);
        let scores = unsafe { std::slice::from_raw_parts_mut(scores, lanes) };
        while step < p.steps && elapsed(start) < budget {
            let end = (step + 32).min(p.steps);
            while step < end {
                unsafe {
                    device.launch(
                        collisions,
                        (edges as u32).div_ceil(4),
                        lanes as u32,
                        128,
                        &mut args,
                    )?;
                    device.launch(update, lanes as u32, 1, 256, &mut args)?;
                }
                step += 1;
            }
            // A blocking read of the compact scores synchronizes the private context.
            unsafe {
                device.read(score, scores)?;
            }
            stats.steps = step;
            if scores.iter().any(|s| s.worst < 0.01) {
                break;
            }
        }
        if step == 0 {
            return Err(TIMEOUT);
        }
        unsafe { device.read(output, std::slice::from_raw_parts_mut(best, n)) }
    })();
    stats.elapsed_ms = elapsed(start);
    match outcome {
        Ok(()) => 0,
        Err((rc, line)) => {
            stats.line = line;
            rc
        }
    }
}

#[cfg(test)]
mod preflight_tests {
    use super::*;
    #[test]
    fn reject_out_of_range_geometry_before_driver() {
        let p = Params {
            kinds: 1,
            points: 6,
            pieces: 1,
            pairs: 1,
            cells: 8,
            lanes: 1,
            steps: 1,
            seed: 223,
            width: 5.,
            height: 3.,
            excess: 0.,
            cell: 0.5,
            travel: 24.,
        };
        let mut maps = [Map {
            count: 3,
            points: 3,
            samples: 3,
            nx: 4,
            ny: 2,
            ..Map::default()
        }];
        let mut poses = [Pose::default()];
        assert!(valid(&p));
        assert_eq!(validate(&p, &maps, &poses, &[[0, 0]]), Ok(8));
        assert_eq!(validate(&p, &maps, &poses, &[[0, 1]]), Err(INVALID));
        maps[0].offset = 1;
        assert_eq!(validate(&p, &maps, &poses, &[[0, 0]]), Err(INVALID));
        maps[0].offset = 0;
        maps[0].first = i32::MAX;
        assert_eq!(validate(&p, &maps, &poses, &[[0, 0]]), Err(INVALID));
        maps[0] = Map {
            samples: 6,
            radius: 1.,
            ..Map::default()
        };
        assert_eq!(validate(&p, &maps, &poses, &[[0, 0]]), Ok(0));
        poses[0].kind = -1;
        assert_eq!(validate(&p, &maps, &poses, &[[0, 0]]), Err(INVALID));
    }
}
