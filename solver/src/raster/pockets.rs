//! Rank candidate openings using the coverage of small obstacles. Only
//! the copies intersecting the proposed mask need to be reinserted.
//! Inspired by the pose-induced neighborhoods in GeoNest (arXiv:2609.38863).
use super::*;

struct Candidate {
    score: usize,
    mask: usize,
    x: usize,
    y: usize,
}

fn overlap(mask: &Mask, x: usize, y: usize, grid: &Grid, limit: usize) -> usize {
    let mut hits = 0;
    for (dy, row) in mask.rows.iter().enumerate().step_by(2) {
        for &(a,b) in row {
            for k in (a..=b).step_by(64) {
                let bits = grid.word(x+k,y+dy) & low_bits((b-k+1).min(64));
                hits += bits.count_ones() as usize;
            }
        }
        if hits >= limit { break; }
    }
    hits
}

impl Grid {
    /// Propose positions which avoid the fixed part of the layout and
    /// displace little area of the movable part. Keep different parts of
    /// the sheet represented even when one bay has many equivalent poses.
    pub(crate) fn openings(
        &self, loose: &Grid, masks: &[Mask], phase: usize, deadline: Instant,
    ) -> Vec<DTransformation> {
        let mut bins: Vec<Option<Candidate>> = (0..self.width.div_ceil(64)).map(|_|None).collect();
        for (id, mask) in masks.iter().enumerate() {
            let max_x = self.width - mask.width;
            let stride = (mask.rows.len() / 10).clamp(1, 5);
            for y in (phase % stride..=self.height-mask.rows.len()).step_by(stride) {
                if Instant::now()>=deadline { return Vec::new(); }
                for (i, bin) in bins.iter_mut().enumerate().take(1+max_x/64) {
                    if bin.as_ref().is_some_and(|c|c.score==0) { continue; }
                    let x0 = 64*i;
                    let mut offsets = low_bits((max_x-x0+1).min(64));
                    for &(dx,dy) in mask.probes.iter() {
                        offsets &= !self.word(x0+dx,y+dy);
                        if offsets==0 { break; }
                    }
                    while offsets!=0 {
                        let bit = offsets.trailing_zeros() as usize;
                        let x = x0+bit;
                        if let Some(blocked)=self.blocked_run(mask,x,y) {
                            offsets &= !low_bits((bit+blocked).min(64));
                            continue;
                        }
                        let limit = bin.as_ref().map_or(usize::MAX,|c|c.score);
                        let score = overlap(mask,x,y,loose,limit);
                        if score<limit {
                            *bin = Some(Candidate { score, mask: id, x, y });
                        }
                        if score==0 { break; }
                        offsets &= !low_bits((bit+(mask.width/5).max(3)).min(64));
                    }
                }
            }
        }
        let mut best: Vec<_> = bins.into_iter().flatten().collect();
        best.sort_by_key(|c| c.score);
        best.into_iter().take(10).map(|c| {
            let m = &masks[c.mask];
            let x = self.origin[0] + c.x as f64*CELL - m.origin[0];
            let y = self.origin[1] + c.y as f64*CELL - m.origin[1];
            DTransformation::new(m.angle,(x as f32,y as f32))
        }).collect()
    }

    /// Mark only copies that share a covered cell with the trial shape.
    pub(crate) fn intersects(&self, shape: &SPolygon) -> bool {
        let (y0, rows) = cover(shape.vertices(), self.origin, self.width, self.height);
        rows.iter().enumerate().any(|(dy,row)|row.iter().any(|&(a,b)| {
            (a..=b).step_by(64).any(|k|
                self.word(k,y0+dy) & low_bits((b-k+1).min(64)) != 0)
        }))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn scores_across_word_boundaries() {
        let mut grid = Grid {
            width: 130, height: 3, stride: 4, origin: [0.,0.], words:vec![0;12],
            envelopes: None,
        };
        grid.words[0]=3u64<<62;
        grid.words[1]=7;
        grid.words[8]=1u64<<63;
        let mask = Mask {
            angle:0., rotated:None, origin:[0.;2], extent_x:18., width:6, first_word:0,
            rows:vec![vec![(0,5)],vec![(0,5)],vec![(1,4)]].into(),
            probes:vec![(0,0),(5,2)].into(), outline:Arc::default(),
        };
        assert_eq!(overlap(&mask,62,0,&grid,99),6);
        assert_eq!(overlap(&mask,65,0,&grid,99),2);
        assert_eq!(overlap(&mask,78,0,&grid,99),0);
        let mut fixed = grid;
        fixed.words.fill(0);
        let mut loose = Grid {
            width: 130, height: 3, stride: 4, origin: [0.,0.], words:vec![0;12],
            envelopes: None,
        };
        loose.words[0]=u64::MAX;
        let poses=fixed.openings(&loose,&[mask],0,Instant::now()+std::time::Duration::from_secs(1));
        assert_eq!(poses.len(),2);
        assert!(poses[0].translation().0 >= 64.*CELL as f32);
    }
}
