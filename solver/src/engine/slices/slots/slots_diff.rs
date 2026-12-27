//! Differential check for the two slots.fatbin variants in perf/cuda/slots_diff.cpp.
//! Use matching CUDA toolkits and architectures, plus the normal GPU UUID and
//! gate settings. Set IU_SLOTS_REFERENCE and IU_SLOTS_CACHED to the two images.
//! Run: cargo test --features slots-diff slots_diff::compare_fatbins -- --ignored --nocapture --test-threads=1
use super::{Device, Form, Module, Pick, SlotBatch, Slots, Stats, iu_slots, reserve};
use std::{env, fs};

const CASES: [(usize, u16, usize); 3] = [(5, 81, 1), (257, 127, 3), (2048, 65534, 192)];

// The CUDA driver requires aligned image storage. Use the same alignment as
// the embedded module, without changing a byte of the image itself.
const _: () = assert!(size_of::<Module<16>>() == 16 && align_of::<Module<16>>() == 16);
fn aligned(image: &[u8]) -> Vec<Module<16>> {
    image
        .chunks(16)
        .map(|chunk| {
            let mut block = Module([0; 16]);
            block.0[..chunk.len()].copy_from_slice(chunk);
            block
        })
        .collect()
}

fn fixture(rows: usize, width: u16, capacity: usize) -> Slots {
    // Both mask types, all four scoring rules, three batches of at most 12 picks.
    let params = SlotBatch {
        rows: rows as i32,
        width: i32::from(width),
        capacity: capacity as i32,
        layouts: 8,
        objects: 29,
        variants: 2,
        spans: 4,
        rotations: 2,
        solid: 4,
    };
    let forms = vec![
        Form {
            start: 0,
            height: 2,
            width: 13,
        },
        Form {
            start: 3,
            height: 1,
            width: 7,
        },
    ];
    let spans = vec![[0, 13, 1, 2], [2, 10, 0, 0], [3, 8, 1, 0], [0, 7, 0, 0]];
    let order = (0..params.layouts * params.objects)
        .map(|i| {
            let k = i % params.objects;
            Pick {
                first: u16::from(k >= 20),
                count: if (13..20).contains(&k) { 2 } else { 1 },
                slope: ((i / params.objects) * 3) as u16,
                kind: (k + 1) as u16,
            }
        })
        .collect();
    let mut initial = vec![[0; 2]; 2 * rows * capacity];
    let mut len = vec![0; 2 * rows];
    for board in 0..2 {
        for y in 0..rows {
            if (rows == 2048 && y < rows - 5) || y % 7 == 0 {
                continue;
            }
            let n = capacity.min(1 + (y + board) % 3);
            len[board * rows + y] = n as i32;
            for j in 0..n {
                let left = (j * 30) as u16;
                let right = if j + 1 == n { width } else { left + 21 };
                initial[(board * capacity + j) * rows + y] = [left, right];
            }
        }
    }
    Slots {
        params,
        initial,
        len,
        forms,
        spans,
        order,
        masks: Vec::new(),
        corner: [0.; 2],
        cell: 1.,
    }
}

#[test]
fn fixture_preflight() {
    let image = aligned(&[7; 17]);
    assert_eq!(image.len(), 2);
    assert_eq!(image[0].0, [7; 16]);
    assert_eq!(image[1].0[0], 7);
    assert_eq!(image[1].0[1..], [0; 15]);
    for (rows, width, capacity) in CASES {
        let f = fixture(rows, width, capacity);
        assert_eq!(f.order.len(), 232);
        assert_eq!(f.order[13].count, 2);
        assert_eq!(f.order[20].first, 1);
        assert_eq!(f.order[231].slope, 21);
        assert_eq!(f.initial.len(), 2 * rows * capacity);
        assert_eq!(f.len.len(), 2 * rows);
        assert!(f.len.iter().all(|&n| (0..=f.params.capacity).contains(&n)));
        if rows == 2048 {
            assert!(f.len[..rows - 5].iter().all(|&n| n == 0));
            assert_eq!(&f.len[rows - 5..rows], &[1, 0, 3, 1, 2]);
            assert_eq!(f.initial[(capacity + 2) * rows + rows - 1], [60, width]);
        }
    }
}

#[test]
#[ignore = "requires two fatbins and an exclusive GPU lease"]
fn compare_fatbins() {
    let load = |key: &str| {
        let path = env::var_os(key).unwrap_or_else(|| panic!("set {key} to a slots.fatbin path"));
        fs::read(&path).unwrap_or_else(|e| panic!("{key}={path:?}: {e}"))
    };
    let reference = load("IU_SLOTS_REFERENCE");
    let cached = load("IU_SLOTS_CACHED");
    assert!(
        !reference.is_empty() && !cached.is_empty() && reference != cached,
        "expected two distinct nonempty slots fatbins"
    );
    let (reference, cached) = (aligned(&reference), aligned(&cached));
    let Some(Device::Cuda(_lease, uuid)) = reserve(1) else {
        panic!("select one matching GPU UUID and acquire its gate");
    };
    for (rows, width, capacity) in CASES {
        let f = fixture(rows, width, capacity);
        let run = |name: &str, image: &[Module<16>]| {
            let mut out = vec![[0u16; 4]; f.order.len()];
            let mut stats = Stats::default();
            // SAFETY: the fixture owns both boards and all arrays with lengths
            // given by params. Aligned images and the single GPU lease stay
            // live until both synchronous launches and their teardown finish.
            let rc = unsafe {
                iu_slots(
                    image.as_ptr().cast(),
                    uuid.as_ptr(),
                    &f.params,
                    f.initial.as_ptr(),
                    f.len.as_ptr(),
                    f.forms.as_ptr(),
                    f.spans.as_ptr(),
                    f.order.as_ptr(),
                    out.as_mut_ptr(),
                    10_000.,
                    &mut stats,
                )
            };
            assert!(
                rc == 0 && stats.steps == f.params.objects,
                "{name} rows={rows} capacity={capacity} rc={rc} line={} steps={}",
                stats.line,
                stats.steps
            );
            out
        };
        let a = run("reference", &reference);
        let b = run("cached", &cached);
        // Each result is four u16 fields, with no padding. Compare all bytes,
        // including the kind and coordinates of unplaced picks.
        for (index, (left, right)) in a.iter().zip(&b).enumerate() {
            assert_eq!(
                left, right,
                "rows={rows} capacity={capacity} result={index}"
            );
        }
        let placed = a.iter().filter(|r| r[2] != 0).count();
        assert!(
            placed > 0 && (placed == a.len()) == (capacity != 1),
            "unexpected occupancy at rows={rows} capacity={capacity} placed={placed}/{}",
            a.len()
        );
        println!(
            "rows={rows} capacity={capacity} placed={placed}/{} identical",
            a.len()
        );
    }
}
