// The same slot preflight runs before either the stock or cached GPU kernel.
// Invalid ranges must be rejected before loading a driver or allocating a buffer.
use crate::cuda_driver::{Arena, INVALID, Session, Status, TIMEOUT, elapsed};
use std::time::Instant;

fn valid(p: &SlotBatch) -> bool {
    (1..=2048).contains(&p.rows)
        && (1..65535).contains(&p.width)
        && (1..=192).contains(&p.capacity)
        && (1..=384).contains(&p.layouts)
        && (1..=1536).contains(&p.objects)
        && (1..=1024).contains(&p.variants)
        && (1..=1_048_576).contains(&p.spans)
        && (1..=16).contains(&p.rotations)
        && (0..p.layouts).contains(&p.solid)
}

fn validate(
    p: &SlotBatch,
    initial: &[[u16; 2]],
    lengths: &[i32],
    forms: &[Form],
    spans: &[[u16; 4]],
    order: &[Pick],
) -> Status<()> {
    let rows = p.rows as usize;
    for (y, &len) in lengths.iter().enumerate() {
        if !(0..=p.capacity).contains(&len) {
            return Err(INVALID);
        }
        let base = (y / rows) * rows * p.capacity as usize + y % rows;
        let mut last = 0;
        for i in 0..len as usize {
            let [l, r] = initial[base + i * rows];
            if i32::from(r) > p.width || l >= r || l < last {
                return Err(INVALID);
            }
            last = r;
        }
    }
    // One generation per variant avoids clearing 2 KiB for every short form.
    let mut marks = [0u16; 2048];
    for (id, m) in forms.iter().enumerate() {
        if !(1..=p.rows).contains(&m.height)
            || !(1..=p.width).contains(&m.width)
            || !(0..=p.spans - m.height).contains(&m.start)
        {
            return Err(INVALID);
        }
        for j in m.start..m.start + m.height {
            let [l, r, dy, pocket] = spans[j as usize];
            let tag = (id + 1) as u16;
            if l >= r
                || i32::from(r) > m.width
                || i32::from(dy) >= m.height
                || marks[dy as usize] == tag
            {
                return Err(INVALID);
            }
            if pocket != 0 {
                let &[a, b, row, next] = spans.get(j as usize + pocket as usize).ok_or(INVALID)?;
                if row != dy || next != 0 || a <= l || a >= b || b >= r {
                    return Err(INVALID);
                }
            }
            marks[dy as usize] = tag;
        }
    }
    if order.iter().any(|k| {
        k.count == 0
            || i32::from(k.count) > p.rotations
            || i32::from(k.first) > p.variants - i32::from(k.count)
    }) {
        return Err(INVALID);
    }
    Ok(())
}

// Same preconditions as the original iu_slots: all buffer lengths originate
// from this batch, the result is disjoint and its device lease is still held.
#[allow(clippy::too_many_arguments)]
pub(super) unsafe fn iu_slots(
    image: *const u8,
    uuid: *const u8,
    params: *const SlotBatch,
    initial: *const [u16; 2],
    lengths: *const i32,
    forms: *const Form,
    spans: *const [u16; 4],
    order: *const Pick,
    result: *mut [u16; 4],
    budget: f32,
    stats: *mut Stats,
) -> i32 {
    let start = Instant::now();
    let (p, stats) = unsafe { (&*params, &mut *stats) };
    let outcome = (|| -> Status<()> {
        if !valid(p) {
            return Err(INVALID);
        }
        let boards = if p.solid > 0 { 2 } else { 1 };
        let rows = p.rows as usize;
        let layouts = p.layouts as usize;
        let slots = rows * p.capacity as usize;
        let n = layouts * p.objects as usize;
        let (initial, lengths, forms, spans, order) = unsafe {
            use std::slice::from_raw_parts as view;
            (
                view(initial, boards * slots),
                view(lengths, boards * rows),
                view(forms, p.variants as usize),
                view(spans, p.spans as usize),
                view(order, n),
            )
        };
        validate(p, initial, lengths, forms, spans, order)?;
        let mut arena = Arena::default();
        let init = arena.reserve::<[u16; 2]>(initial.len())?;
        let gaps = arena.reserve::<[u16; 2]>(slots * layouts)?;
        let init_len = arena.reserve::<i32>(lengths.len())?;
        let len = arena.reserve::<i32>(rows * layouts)?;
        let models = arena.reserve::<Form>(forms.len())?;
        let slices = arena.reserve::<[u16; 4]>(spans.len())?;
        let picks = arena.reserve::<Pick>(n)?;
        let lower = arena.reserve::<u32>(rows * layouts * p.rotations as usize)?;
        let output = arena.reserve::<[u16; 4]>(n)?;
        stats.workspace = arena.bytes as u64;
        let device =
            unsafe { Session::open(image, &*uuid.cast::<[u8; 16]>(), arena.bytes, start, budget)? };
        let prepare = device.function(c"prepare_slots")?;
        let fill = device.function(c"fill_slots")?;
        unsafe {
            device.upload(init, initial)?;
            device.upload(init_len, lengths)?;
            device.upload(models, forms)?;
            device.upload(slices, spans)?;
            device.upload(picks, order)?;
        }
        device.zero(output, n * size_of::<[u16; 4]>())?;
        // Plan in slots.h is passed by value, with nine device addresses.
        let mut plan = [
            init, gaps, init_len, len, models, slices, picks, lower, output,
        ]
        .map(|o| device.address(o));
        let mut begin = 0i32;
        let mut end = 0i32;
        let mut args = [
            params.cast_mut().cast(),
            (&raw mut plan).cast(),
            (&raw mut begin).cast(),
            (&raw mut end).cast(),
        ];
        unsafe {
            device.launch(
                prepare,
                (slots as u32).div_ceil(256),
                layouts as u32,
                256,
                &mut args,
            )?;
        }
        device.sync()?;
        stats.setup_ms = elapsed(start);
        while begin < p.objects && elapsed(start) < budget {
            end = p.objects.min(begin + 12);
            unsafe {
                device.launch(fill, layouts as u32, 1, 256, &mut args)?;
            }
            device.sync()?;
            stats.steps = end;
            begin = end;
        }
        if begin < p.objects {
            return Err(TIMEOUT);
        }
        unsafe { device.read(output, std::slice::from_raw_parts_mut(result, n)) }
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
    fn reject_malformed_masks_and_form_indices_before_driver() {
        let p = SlotBatch {
            rows: 2,
            width: 20,
            capacity: 2,
            layouts: 1,
            objects: 1,
            variants: 1,
            spans: 3,
            rotations: 1,
            solid: 0,
        };
        let f = [Form {
            start: 0,
            height: 2,
            width: 12,
        }];
        let order = [Pick {
            first: 0,
            count: 1,
            slope: 0,
            kind: 0,
        }];
        let mut initial = [[0, 10], [0, 20], [10, 20], [0, 0]];
        let mut spans = [[0, 12, 0, 2], [1, 11, 1, 0], [2, 8, 0, 0]];
        let run = |intervals: &[[u16; 2]], s: &[[u16; 4]]| {
            validate(&p, intervals, &[2, 1], &f, s, &order)
        };
        assert!(valid(&p));
        assert!(run(&initial, &spans).is_ok());
        initial[2][0] = 9;
        assert_eq!(run(&initial, &spans), Err(INVALID));
        initial[2][0] = 10;
        spans[2][1] = 12;
        assert_eq!(run(&initial, &spans), Err(INVALID));
        spans[2][1] = 8;
        spans[1][2] = 0;
        assert_eq!(run(&initial, &spans), Err(INVALID));
        let bad = [Pick {
            first: 1,
            ..order[0]
        }];
        spans[1][2] = 1;
        assert_eq!(
            validate(&p, &initial, &[2, 1], &f, &spans, &bad),
            Err(INVALID)
        );
    }
}
