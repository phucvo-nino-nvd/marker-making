use super::{Board, DTransformation, Instant, Mask, SPPlacement, SPProblem, templates};
use crate::contact::{Device, reserve};
mod cpu;
use rand::rngs::Xoshiro256PlusPlus;
use rand::{RngExt, SeedableRng};
#[repr(C)]
struct SlotBatch {
    rows: i32,
    width: i32,
    capacity: i32,
    layouts: i32,
    objects: i32,
    variants: i32,
    spans: i32,
    rotations: i32,
    solid: i32,
}
#[repr(C)]
#[derive(Clone, Copy, Default)]
struct Form {
    start: i32,
    height: i32,
    width: i32,
}
#[repr(C)]
#[derive(Clone, Copy, Default)]
struct Pick {
    first: u16,
    count: u16,
    slope: u16,
    kind: u16,
}
#[repr(C)]
#[derive(Default)]
struct Stats {
    workspace: u64,
    steps: i32,
    line: i32,
    setup_ms: f32,
    elapsed_ms: f32,
}
#[cfg(iu_cuda)]
#[repr(align(16))]
struct Module<const N: usize>([u8; N]);
#[cfg(iu_cuda)]
const IMAGE: &[u8] = include_bytes!(concat!(env!("OUT_DIR"), "/slots.fatbin"));
#[cfg(iu_cuda)]
static BINARY: Module<{ IMAGE.len() }> =
    Module(*include_bytes!(concat!(env!("OUT_DIR"), "/slots.fatbin")));
const _: () = {
    assert!(
        size_of::<SlotBatch>() == 36
            && size_of::<Stats>() == 24
            && size_of::<Form>() == 12
            && size_of::<Pick>() == 8
    );
};
#[cfg(iu_rust_cuda)]
mod rust_launch {
    use super::{Form, Pick, SlotBatch, Stats};
    include!(concat!(env!("IU_CUDA_SRC"), "/slots.rs"));
}
#[cfg(iu_rust_cuda)]
use rust_launch::iu_slots;
#[cfg(all(iu_cuda, not(iu_rust_cuda)))]
unsafe extern "C" {
    fn iu_slots(
        image: *const u8,
        uuid: *const u8,
        params: *const SlotBatch,
        initial: *const [u16; 2],
        len: *const i32,
        forms: *const Form,
        spans: *const [u16; 4],
        order: *const Pick,
        result: *mut [u16; 4],
        budget: f32,
        stats: *mut Stats,
    ) -> i32;
}
const UNIT: f32 = 8.;
const GAP_LIMIT: usize = 96;
struct Slots {
    initial: Vec<[u16; 2]>,
    len: Vec<i32>,
    forms: Vec<Form>,
    spans: Vec<[u16; 4]>,
    order: Vec<Pick>,
    params: SlotBatch,
    masks: Vec<(usize, Mask)>,
    corner: [f32; 2],
    cell: f32,
}
impl Slots {
    fn raster(b: &Board) -> (Vec<[u16; 2]>, Vec<i32>) {
        let rows = b.gap.len();
        let mut initial = vec![[0u16; 2]; rows * GAP_LIMIT];
        let mut len = vec![0i32; rows];
        for (y, row) in b.gap.iter().enumerate() {
            let mut usable = row
                .iter()
                .filter_map(|e| {
                    let l = (e.l * UNIT).ceil() as u16;
                    let r = (e.r * UNIT).floor() as u16;
                    (l < r).then_some([l, r])
                })
                .collect::<Vec<_>>();
            if usable.len() > GAP_LIMIT {
                usable.sort_unstable_by_key(|s| std::cmp::Reverse(s[1] - s[0]));
                usable.truncate(GAP_LIMIT);
                usable.sort_unstable();
            }
            len[y] = usable.len() as i32;
            for (j, g) in usable.into_iter().enumerate() {
                initial[j * rows + y] = g;
            }
        }
        (initial, len)
    }

    // The original lanes keep the same orders and masks. An extra
    // group retries the same orders with the open projection. Both
    // groups share one launch sequence and one device workspace.
    fn pair(&mut self, base: &SPProblem, extra: usize) -> Option<()> {
        let solid = &self.params;
        let n = usize::try_from(solid.objects).ok()?;
        let count = usize::try_from(solid.layouts).ok()?;
        if solid.solid != 0 || extra == 0 || extra > count || !extra.is_multiple_of(4)
            || count + extra > 192 || self.order.len() != count * n
        {
            return None;
        }
        let b = Board::new(base, self.cell, false)?;
        if b.gap.len() != self.len.len() || b.origin != self.corner || (b.width * UNIT).floor() as i32 != solid.width {
            return None;
        }
        let (initial, len) = Self::raster(&b);
        self.initial.extend(initial);
        self.len.extend(len);
        self.order.extend_from_within(..extra * n);
        self.params.solid = self.params.layouts;
        self.params.layouts += extra as i32;
        Some(())
    }


    fn encode(p: &SPProblem, items: &[usize], cell: f32, layouts: usize, seed: u64) -> Option<Self> {
        let b = Board::new(p, cell, true)?;
        let width = (b.width * UNIT).floor() as usize;
        let rows = b.gap.len();
        if !(1..65535).contains(&width)
            || !(1..=2048).contains(&rows)
            || !(1..=1536).contains(&items.len())
            || !(1..=192).contains(&layouts)
        {
            return None;
        }
        let (initial, len) = Self::raster(&b);
        let mut cells = super::cells::Cells::default();
        let mut masks = vec![];
        let mut forms = vec![];
        let mut spans = vec![];
        let mut groups = Vec::<(usize, usize, f32, usize, usize)>::new();
        let mut rotations = 1;
        for &i in items {
            if let Some(g) = groups.iter_mut().find(|g| g.0 == i) {
                g.1 += 1;
                continue;
            }
            let angles = templates(p, &b, i);
            if angles.is_empty() || angles.len() > 16 || i >= 65535 {
                return None;
            }
            let first = forms.len();
            let amount = angles.len();
            rotations = rotations.max(amount);
            for m in angles {
                let start = spans.len();
                let w = (m.w * UNIT).ceil() as u16;
                for &y in &m.order {
                    let a = m.mask[y];
                    let l = (a.l * UNIT).floor() as u16;
                    let r = (a.r * UNIT).ceil() as u16;
                    if l >= r || r > w {
                        return None;
                    }
                    spans.push([l, r, y as u16, 0]);
                }
                // The second section belongs only to the placement update.
                // Search still tests the full silhouette. A zero offset
                // keeps the original conservative behaviour.
                use jagua_rs::geometry::geo_traits::Transformable;
                let shape = p.instance().item(i).shape_cd()
                    .transform_clone(&DTransformation::new(m.theta, (0., 0.)).compose());
                if let Some(open) = cells.openings(&shape, m.offset, cell, m.mask.len(), UNIT) {
                    for j in start..start + m.mask.len() {
                        let [l, r, y, _] = spans[j];
                        let [a, b] = open[usize::from(y)];
                        if l < a && a < b && b < r {
                            let offset = spans.len() - j;
                            debug_assert!(offset <= 2 * m.mask.len());
                            spans[j][3] = u16::try_from(offset).ok()?;
                            spans.push([a, b, y, 0]);
                        }
                    }
                }
                forms.push(Form {
                    start: start as i32,
                    height: m.mask.len() as i32,
                    width: w as i32,
                });
                masks.push((i, m));
            }
            if forms.len() > 1024 || spans.len() > 1 << 20 {
                return None;
            }
            groups.push((i, 1, p.instance().item(i).shape_cd().area(), first, amount));
        }
        let mut order = Vec::with_capacity(layouts * items.len());
        let mut rng = Xoshiro256PlusPlus::seed_from_u64(seed);
        // Use the same order and slope under four placement rules.
        if !layouts.is_multiple_of(4) {
            return None;
        }
        for trial in 0..layouts / 4 {
            let previous = order.len();
            let mut priority = groups.clone();
            let weight = match trial {
                0 => 0.06,
                1 => 0.0,
                2 => 0.14,
                _ => rng.random_range(0.0_f32..0.18),
            };
            let slope = (weight * cell * UNIT * 256.).round() as u16;
            if trial >= 3 {
                let vary = if trial % 3 == 0 { 0.65 } else { 0.28 };
                for e in &mut priority {
                    e.2 *= 1. + vary * rng.random_range(-1.0_f32..1.0);
                }
                priority.sort_by(|a, b| b.2.total_cmp(&a.2));
            }
            for (k, n, _, first, count) in priority {
                let pick = Pick {
                    first: first as u16,
                    count: count as u16,
                    slope,
                    kind: k as u16,
                };
                order.extend(std::iter::repeat_n(pick, n));
            }
            let end = order.len();
            for _ in 1..4 {
                order.extend_from_within(previous..end);
            }
        }
        let params = SlotBatch {
            rows: rows as i32,
            width: width as i32,
            capacity: GAP_LIMIT as i32,
            layouts: layouts as i32,
            objects: items.len() as i32,
            variants: forms.len() as i32,
            spans: spans.len() as i32,
            rotations: rotations as i32,
            solid: 0,
        };
        Some(Self {
            initial,
            len,
            forms,
            spans,
            order,
            params,
            masks,
            corner: b.origin,
            cell,
        })
    }
    fn run(&self, until: Instant, device: Device) -> Option<Vec<[u16; 4]>> {
        let rows = usize::try_from(self.params.rows).ok()?;
        let cap = usize::try_from(self.params.capacity).ok()?;
        let boards = if self.params.solid == 0 { 1 } else { 2 };
        if rows.checked_mul(boards)? > self.len.len() || rows.checked_mul(cap)?.checked_mul(boards)? > self.initial.len()
            || self.params.objects.checked_mul(self.params.layouts)? as usize != self.order.len()
            || self.params.spans as usize != self.spans.len() || self.params.variants as usize != self.forms.len()
        {
            return None;
        }
        match device {
            Device::Cpu(threads) => self.run_cpu(until, threads),
            #[cfg(iu_cuda)]
            Device::Cuda(lease, uuid) => self.run_cuda(until, lease, uuid),
        }
    }
    #[cfg(iu_cuda)]
    fn run_cuda(&self, until: Instant, lease: std::fs::File, uuid: [u8; 16]) -> Option<Vec<[u16; 4]>> {
        let mut res = vec![[0u16; 4]; self.order.len()];
        let mut stats = Stats::default();
        let budget =
            (until.saturating_duration_since(Instant::now()).as_secs_f32() * 1000. - 150.).min(2700.);
        if budget < 500. {
            return None;
        }
        // SAFETY: the lengths in SlotBatch are derived from the slices
        // above. The synchronous driver validates every range and never
        // keeps a host pointer or a CUDA context after returning.
        let rc = unsafe {
            iu_slots(
                BINARY.0.as_ptr(),
                uuid.as_ptr(),
                &self.params,
                self.initial.as_ptr(),
                self.len.as_ptr(),
                self.forms.as_ptr(),
                self.spans.as_ptr(),
                self.order.as_ptr(),
                res.as_mut_ptr(),
                budget,
                &mut stats,
            )
        };
        drop(lease);
        log::info!(
            "[SLOT] code={rc} at={} parts={} cells={} layouts={} processed={} workspace={} setup={:.2} ms={:.3}",
            stats.line,
            self.params.objects,
            self.params.rows,
            self.params.layouts,
            stats.steps,
            stats.workspace,
            stats.setup_ms,
            stats.elapsed_ms
        );
        (rc == 0).then_some(res)
    }
    fn valid_choice(&self, row: &[u16; 4], p: Pick) -> Option<usize> {
        let [x, y, a, kind] = *row;
        if a == 0 || a <= p.first || a > p.first + p.count || kind != p.kind {
            return None;
        }
        let i = usize::from(a - 1);
        let f = self.forms.get(i)?;
        if self.masks.get(i)?.0 != kind as usize
            || i32::from(x) + f.width > self.params.width
            || i32::from(y) + f.height > self.params.rows
        {
            return None;
        }
        Some(i)
    }
    fn decode(&self, base: &SPProblem, rows: &[[u16; 4]], idx: usize) -> Option<SPProblem> {
        if rows.len() != self.params.objects as usize {
            return None;
        }
        let mut result = base.clone();
        for (j, r) in rows.iter().enumerate() {
            let i = self.valid_choice(r, self.order[idx * rows.len() + j])?;
            let (item_idx, m) = &self.masks[i];
            let x = self.corner[0] + f32::from(r[0]) / UNIT - m.offset[0];
            let y = self.corner[1] + f32::from(r[1]) * self.cell - m.offset[1];
            result.place_item(SPPlacement {
                item_idx: *item_idx,
                d_transf: DTransformation::new(m.theta, (x, y)),
            });
        }
        if !result.layout().is_collision_free() {
            return None;
        }
        result.fit_strip().ok()?;
        Some(result)
    }
}
// Reserve early batches for promising fills. Compare the actual
// overhang of this complete layout to the strip length occupied by one
// full set by area alone. This is only a scheduling heuristic. Longer
// layouts continue on the CPU and can try again after reconstruction.
fn first_wave(age: std::time::Duration, overhang: f64, increment: f64) -> Option<bool> {
    (age.as_secs() < 30).then_some(overhang <= increment)
}

fn select_fill(widths: [Option<f32>; 2], step: f32) -> usize {
    match widths {
        [None, Some(_)] => 1,
        [Some(a), Some(b)] if b + step < a => 1,
        _ => 0,
    }
}

impl crate::engine::Engine<'_> {
    /// Complete a panel stack in parallel. Rebuild only the leading strips
    /// on the host. A failed attempt leaves the CPU solution untouched.
    pub(in crate::engine) fn batch_fill(
        &self,
        n: usize,
        cat: &crate::rows::Catalog,
        rank: usize,
        bound: f32,
        until: Instant,
    ) -> anyhow::Result<Option<SPProblem>> {
        if until.saturating_duration_since(Instant::now()).as_secs_f64() < 1.2
            || crate::BEST_N.load(std::sync::atomic::Ordering::SeqCst) == 0
        {
            return Ok(None);
        }
        static FIRST_REQUEST: std::sync::OnceLock<Instant> = std::sync::OnceLock::new();
        let requested = FIRST_REQUEST.get_or_init(Instant::now);
        let increment = (f64::from(self.target_width) - 2. * self.shift) * self.set_fraction;
        let early = first_wave(requested.elapsed(), f64::from(bound - self.target_width), increment);
        if early == Some(false) {
            log::info!("[SCHEDULE] CPU repair on the longer strip, length={bound:.2}");
            return Ok(None);
        }
        let Some(lease) = reserve(self.cfg.threads) else {
            return Ok(None);
        };
        let mut base = SPProblem::new(self.instance.clone())?;
        base.change_strip_width(1.22 * self.target_width)?;
        let mut rem = self.row_counts(n);
        if crate::rows::build(&mut base, &mut rem, cat, rank.saturating_sub(1)).is_none() {
            return Ok(None);
        }
        let mut items = Vec::new();
        for &i in &self.set_items {
            items.extend(std::iter::repeat_n(i, std::mem::take(&mut rem[i])));
        }
        let Some(mut pack) = Slots::encode(&base, &items, 1., 96, self.cfg.seed) else {
            return Ok(None);
        };
        if pack.pair(&base, 96).is_none() {
            return Ok(None);
        }
        let Some(rows) = pack.run(until, lease) else {
            return Ok(None);
        };
        let mut ordered = [Vec::new(), Vec::new()];
        for (i, res) in rows.chunks_exact(items.len()).enumerate() {
            // The maximum right end uses a conservative width for each
            // mask. A nonzero form is required for every single item.
            if res.last().is_none_or(|s| s[2] == 0) {
                continue;
            }
            let width = res
                .iter()
                .enumerate()
                .map(|(j, r)| {
                    let ix = pack.valid_choice(r, pack.order[i * items.len() + j])?;
                    Some(i32::from(r[0]) + pack.forms[ix].width)
                })
                .try_fold(0, |best, t| Some(best.max(t?)));
            if let Some(edge) = width {
                ordered[usize::from(i >= pack.params.solid as usize)].push((edge, i));
            }
        }
        let mut leaders = [None, None];
        for (arm, ranked) in ordered.iter_mut().enumerate() {
            ranked.sort_unstable();
            for &(end, i) in ranked.iter().take(6) {
                if Instant::now() >= until || end as f32 / UNIT > bound + 2. {
                    break;
                }
                if let Some(candidate) = pack.decode(&base, &rows[i * items.len()..][..items.len()], i)
                    && candidate.layout().placed_items().len() == n * self.set_items.len()
                    && candidate.strip_width() < bound
                {
                    if candidate.strip_width() <= self.target_width {
                        log::info!("[SLOT] n={n} rank={rank} lane={i} width={:.2} before={bound:.2}", candidate.strip_width());
                        return Ok(Some(candidate));
                    }
                    leaders[arm] = Some((i, candidate));
                    break;
                }
            }
        }
        // A tiny reduction can leave an interlocked row that no longer
        // slides under pressure. Prefer a whole fine cut of improvement.
        let widths = leaders.each_ref().map(|lead| lead.as_ref().map(|(_, p)| p.strip_width()));
        let chosen = select_fill(widths, self.cfg.step_min * self.target_width);
        if let Some((i, candidate)) = leaders[chosen].take() {
            log::info!("[SLOT] n={n} rank={rank} lane={i} width={:.2} before={bound:.2}", candidate.strip_width());
            return Ok(Some(candidate));
        }
        Ok(None)
    }
}

#[cfg(all(test, iu_cuda, feature = "slots-diff"))]
mod slots_diff;

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn early_allocation_tracks_the_physical_width_of_a_set() {
        use std::time::Duration;
        let now = Duration::ZERO;
        assert_eq!(first_wave(now, 200., 200.), Some(true));
        assert_eq!(first_wave(now, 200., 199.), Some(false));
        assert_eq!(first_wave(now, 200., 300.), Some(true));
        assert_eq!(first_wave(Duration::from_secs(64), 200., 100.), None);
    }

    fn test_device() -> Device {
        let device = reserve(2).unwrap();
        #[cfg(iu_cuda)]
        assert!(matches!(device, Device::Cuda(..)));
        device
    }
    fn synthetic() -> (SlotBatch, Vec<Pick>) {
        (
            SlotBatch {
                rows: 4,
                width: 800,
                capacity: 8,
                layouts: 2,
                objects: 2,
                variants: 1,
                spans: 2,
                rotations: 1,
                solid: 0,
            },
            vec![
                Pick {
                    first: 0,
                    count: 1,
                    slope: 1,
                    kind: 0
                };
                4
            ],
        )
    }
    fn fixture() -> Slots {
        let (params, order) = synthetic();
        let mut initial = vec![[0; 2]; 32];
        initial[..4].copy_from_slice(&[[0, 800]; 4]);
        Slots {
            params,
            order,
            initial,
            len: vec![1; 4],
            forms: vec![Form {
                start: 0,
                height: 2,
                width: 400,
            }],
            spans: vec![[0, 400, 0, 0], [0, 400, 1, 0]],
            masks: vec![(
                0,
                Mask {
                    offset: [0., 0.],
                    w: 50.,
                    theta: 0.,
                    mask: vec![],
                    order: vec![],
                    first: vec![],
                },
            )],
            corner: [0.; 2],
            cell: 1.,
        }
    }
    #[test]
    #[cfg_attr(iu_cuda, ignore = "requires the selected GPU with a single lease")]
    fn device_places_a_second_form_inside_a_clipped_cavity() {
        let mut f = fixture();
        f.params.variants = 2;
        f.params.spans = 8;
        f.forms[0].height = 4;
        f.forms[0].width = 800;
        f.forms.push(Form { start: 6, height: 2, width: 200 });
        f.spans = vec![
            [0, 800, 0, 0], [0, 800, 2, 3], [0, 800, 1, 3], [0, 800, 3, 0],
            [100, 300, 2, 0], [100, 300, 1, 0], [0, 200, 1, 0], [0, 200, 0, 0],
        ];
        for chunk in f.order.chunks_exact_mut(2) {
            chunk[1].first = 1;
            chunk[1].kind = 1;
        }
        let run = |p: &Slots| p.run(Instant::now() + std::time::Duration::from_secs(6), test_device());
        let out = run(&f).unwrap();
        for q in out.chunks_exact(2) {
            assert_eq!(q[0], [0, 0, 1, 0]);
            assert_eq!(q[1], [100, 1, 2, 1]);
        }
        f.spans[1][3] = u16::MAX;
        assert!(run(&f).is_none());
        f.spans[1][3] = 3;
        f.spans[4][1] = 803;
        assert!(run(&f).is_none());
    }

    #[test]
    #[cfg_attr(iu_cuda, ignore = "requires the selected GPU with a single lease")]
    fn device_rechecks_both_sides_when_an_opening_straddles_an_obstacle() {
        let mut f = fixture();
        f.params.spans = 6;
        f.params.objects = 1;
        f.order.truncate(2);
        f.forms[0].height = 4;
        f.forms[0].width = 620;
        f.spans = vec![
            [0, 620, 0, 0], [0, 620, 2, 3], [0, 620, 1, 3], [0, 620, 3, 0],
            [100, 500, 2, 0], [100, 500, 1, 0],
        ];
        for y in 1..=2 {
            f.len[y] = 3;
            f.initial[y] = [0, 100];
            f.initial[4 + y] = [150, 270];
            f.initial[8 + y] = [516, 800];
        }
        // At x=0 the right lobe forces x>=16. At x=16 the left lobe
        // must move again to x>=150. Both fit across disjoint intervals.
        for cap in [8, 3] {
            f.params.capacity = cap;
            let out = f.run(Instant::now() + std::time::Duration::from_secs(6), test_device()).unwrap();
            assert_eq!(out, [[150, 0, 1, 0]; 2]);
        }
    }

    #[test]
    fn portfolio_requires_a_full_step_unless_only_one_layout_survives() {
        assert_eq!(select_fill([Some(30.), Some(25.)], 5.), 0);
        assert_eq!(select_fill([Some(30.), Some(24.)], 5.), 1);
        assert_eq!(select_fill([None, Some(30.)], 5.), 1);
        assert_eq!(select_fill([Some(30.), None], 5.), 0);
    }

    #[test]
    #[cfg_attr(iu_cuda, ignore = "requires the selected GPU with a single lease")]
    fn device_lanes_read_separate_initial_intervals() {
        let mut set = fixture();
        set.params.solid = 1;
        let mut plain = set.initial.clone();
        plain[..4].fill([8, 800]);
        set.initial.extend(plain);
        set.len.extend_from_within(..);
        let rows = set.run(Instant::now() + std::time::Duration::from_secs(6), test_device()).unwrap();
        assert_eq!(rows[0], [8, 0, 1, 0]);
        assert_eq!(rows[2], [0, 0, 1, 0]);
    }

    #[test]
    fn malformed_positions_are_ineligible_for_reconstruction() {
        let mut problem = fixture();
        let pick = problem.order[0];
        assert_eq!(problem.valid_choice(&[400, 2, 1, 0], pick), Some(0));
        for r in [
            [0, 0, 0, 0],
            [0, 0, 2, 0],
            [0, 0, 1, 1],
            [401, 0, 1, 0],
            [0, 3, 1, 0],
        ] {
            assert!(problem.valid_choice(&r, pick).is_none());
        }
        problem.masks.clear();
        assert_eq!(problem.valid_choice(&[0, 0, 1, 0], pick), None);
    }
    #[test]
    #[cfg_attr(iu_cuda, ignore = "requires the selected GPU with a single lease")]
    fn device_result_passes_a_two_level_slot_test() {
        let set = fixture();
        let lease = test_device();
        let rows = set
            .run(Instant::now() + std::time::Duration::from_secs(6), lease)
            .unwrap();
        assert_eq!(rows, vec![[0, 0, 1, 0], [0, 2, 1, 0], [0, 0, 1, 0], [0, 2, 1, 0]]);
    }

    #[test]
    #[cfg_attr(iu_cuda, ignore = "requires the selected GPU with a single lease")]
    fn device_mixed_rows_use_clipped_fragment_cost_before_breaking_ties() {
        let mut set = fixture();
        set.params.objects = 1;
        set.params.layouts = 4;
        set.initial[2..4].copy_from_slice(&[[8, 408]; 2]);
        let lease = test_device();
        let rows = set
            .run(Instant::now() + std::time::Duration::from_secs(6), lease)
            .unwrap();
        // A two-cell mask may straddle rows 1 and 2. At x=8 the wide
        // row and one closed row already give a negative sum. The
        // nonnegative fragmentation penalty is therefore zero at both
        // y=1 and y=2. Only the signed objectives prefer two closed rows.
        let loss = |v: i32| {
            let d = (v + 2) / 4;
            (4 * d * 9216) / (9216 + d * d)
        };
        let half = loss(8) + loss(392) - loss(800) - loss(400);
        assert!(half < 0);
        let wide = loss(400) - loss(800);
        assert!(40 * 8 * wide > 8 * 256 + 2);
        assert_eq!(rows, vec![[0, 0, 1, 0], [8, 1, 1, 0], [8, 2, 1, 0], [8, 2, 1, 0]]);
    }

    #[test]
    #[cfg_attr(iu_cuda, ignore = "requires the selected GPU with a single lease")]
    fn device_fragment_cost_prefers_an_isolated_narrow_pocket() {
        let mut set = fixture();
        set.params.rows = 5;
        set.params.objects = 1;
        set.order.truncate(2);
        set.initial.resize(40, [0, 0]);
        set.initial[2] = [0, 0];
        set.initial[3..5].fill([8, 408]);
        set.len = vec![1, 1, 0, 1, 1];
        let lease = test_device();
        let rows = set
            .run(Instant::now() + std::time::Duration::from_secs(6), lease)
            .unwrap();
        assert_eq!(rows, vec![[0, 0, 1, 0], [8, 3, 1, 0]]);
    }
    // Fourteen copies fill seven columns. Force a second kernel launch
    // and ensure the fifteenth copy cannot reuse an invalidated cursor.
    #[test]
    #[cfg_attr(iu_cuda, ignore = "requires the selected GPU with a single lease")]
    fn device_cache_survives_a_batch_boundary_and_detects_a_full_strip() {
        let mut set = fixture();
        set.params.objects = 15;
        set.params.layouts = 4;
        set.params.width = 2800;
        set.initial[..4].fill([0, 2800]);
        set.order.resize(60, set.order[0]);
        let lease = test_device();
        let output = set
            .run(Instant::now() + std::time::Duration::from_secs(6), lease)
            .unwrap();
        assert_eq!(output.len(), 60);
        for row in output.chunks_exact(15) {
            let mut seen = [[false; 2]; 7];
            for &r in &row[..14] {
                assert_eq!(set.valid_choice(&r, set.order[0]), Some(0));
                assert_eq!(r[0] % 400, 0);
                assert_eq!(r[1] % 2, 0);
                let x = usize::from(r[0] / 400);
                let y = usize::from(r[1] / 2);
                assert!(!seen[x][y]);
                seen[x][y] = true;
            }
            assert_eq!(row[14], [0; 4]);
        }
    }
}
