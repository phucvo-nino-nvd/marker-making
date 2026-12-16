use jagua_rs::collision_detection::hazards::{BasicHazardEntity, HazKey};
use jagua_rs::collision_detection::hazards::collector::HazardCollector;
use slotmap::{Key, SecondaryMap};

/// A pose query typically hits only a few of the layout's hazards. Record
/// their keys so clearing for the next pose visits only occupied slots.
pub(super) struct SampleHazards {
    hazards: SecondaryMap<HazKey, BasicHazardEntity>,
    touched: Vec<HazKey>,
    bits: u64,
}

impl SampleHazards {
    pub(super) fn with_capacity(capacity: usize) -> Self {
        Self { hazards: SecondaryMap::with_capacity(capacity), touched: Vec::new(), bits: 0 }
    }

    pub(super) fn clear(&mut self) {
        for key in self.touched.drain(..) {
            self.hazards.remove(key);
        }
        self.bits = 0;
    }

    fn bit(key: HazKey) -> u64 {
        1 << (key.data().as_ffi() & 63)
    }
}

impl HazardCollector for SampleHazards {
    type Entity = BasicHazardEntity;

    fn contains_key(&self, key: HazKey) -> bool {
        self.bits & Self::bit(key) != 0 && self.hazards.contains_key(key)
    }

    fn insert(&mut self, key: HazKey, entity: Self::Entity) {
        if self.hazards.insert(key, entity).is_none() {
            self.touched.push(key);
        }
        self.bits |= Self::bit(key);
    }

    fn remove_by_key(&mut self, key: HazKey) {
        if self.hazards.remove(key).is_some() {
            self.touched.retain(|&k| k != key);
        }
    }

    fn len(&self) -> usize { self.hazards.len() }

    fn iter(&self) -> impl Iterator<Item = (HazKey, &Self::Entity)> {
        self.hazards.iter()
    }
}
