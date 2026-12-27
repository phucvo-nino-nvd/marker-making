//! The logical triangle is dense. Pages containing only unit-weight zero contacts
//! need no storage. Every scan of stored values follows the dense index order.
use super::tracker::CTEntry;
use std::ops::{Index, IndexMut};

const PAGE: usize = 64;
const UNIT: CTEntry = CTEntry { loss: 0., weight: 1. };

#[derive(Debug, Clone)]
pub struct PairPages {
    pages: Vec<Option<Box<[CTEntry; PAGE]>>>,
    len: usize,
}

impl PairPages {
    pub(super) fn new(len: usize) -> Self {
        Self { pages: vec![None; len.div_ceil(PAGE)], len }
    }

    pub fn len(&self) -> usize { self.len }

    /// Logical iteration, including implicit values, for dense diagnostics.
    pub fn iter(&self) -> impl Iterator<Item = &CTEntry> {
        (0..self.len).map(|i| &self[i])
    }

    pub(crate) fn stored(&self) -> impl Iterator<Item = &CTEntry> {
        self.pages.iter().flatten().flat_map(|p| p.iter())
    }

    pub(super) fn allocated(&self) -> impl Iterator<Item = (usize, &[CTEntry; PAGE])> {
        self.pages.iter().enumerate().filter_map(|(i, p)| Some((i * PAGE, p.as_deref()?)))
    }

    pub(super) fn pages_mut(&mut self) -> impl Iterator<Item = &mut [CTEntry; PAGE]> {
        self.pages.iter_mut().filter_map(Option::as_deref_mut)
    }

    pub(super) fn prune(&mut self) {
        for page in &mut self.pages {
            if page.as_ref().is_some_and(|p| p.iter().all(|e| e.loss == 0. && e.weight == 1.)) {
                *page = None;
            }
        }
    }

    pub fn fill(&mut self, value: CTEntry) {
        if value.loss.to_bits() == 0 && value.weight == 1. {
            self.pages.fill(None);
        } else {
            for i in 0..self.len { self[i] = value; }
        }
    }

    pub(super) fn restore_losses(&mut self, from: &Self) {
        assert_eq!(self.len, from.len);
        for (dst, src) in self.pages.iter_mut().zip(&from.pages) {
            match (dst.as_mut(), src.as_ref()) {
                (Some(d), Some(s)) => {
                    for (a,b) in d.iter_mut().zip(s.iter()) { a.loss = b.loss; }
                }
                (Some(d), None) => {
                    for a in d.iter_mut() { a.loss = 0.; }
                }
                (None, Some(s)) if s.iter().any(|e| e.loss != 0.) => {
                    *dst = Some(Box::new(s.map(|e| CTEntry { loss: e.loss, ..UNIT })));
                }
                _ => {}
            }
        }
    }
}

impl Index<usize> for PairPages {
    type Output = CTEntry;
    #[inline]
    fn index(&self, i: usize) -> &CTEntry {
        assert!(i < self.len);
        self.pages[i / PAGE].as_ref().map_or(&UNIT, |p| &p[i % PAGE])
    }
}
impl IndexMut<usize> for PairPages {
    #[inline]
    fn index_mut(&mut self, i: usize) -> &mut CTEntry {
        assert!(i < self.len);
        &mut self.pages[i / PAGE].get_or_insert_with(|| Box::new([UNIT; PAGE]))[i % PAGE]
    }
}
