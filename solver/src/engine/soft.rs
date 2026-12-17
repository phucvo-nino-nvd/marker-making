//! Place the outstanding inventory against a relaxed raster in a
//! disposable strip. The result must pass rigid separation and the
//! complete collision tracker before it can replace a feasible answer.
use super::*;
use crate::raster::{Grid,Mask};

impl Engine<'_> {
    pub(super) fn soft_layout(&self,src:&SPProblem,until:Instant,depth:usize,area:bool)
        -> Result<Option<SPProblem>> {
        use std::collections::HashMap;
        let mut frequency = HashMap::new();
        let items = src.layout().placed_items();
        let keys = |idx,dt: DTransformation| {
            let (x,y) = dt.translation();
            let a = dt.rotation().to_bits();
            [(idx,a,0,x.to_bits()),(idx,a,1,y.to_bits())]
        };
        for pi in items.values() {
            for k in keys(pi.item().idx(),pi.d_transf()) {
                *frequency.entry(k).or_insert(0) += 1;
            }
        }
        let mut base = SPProblem::new(self.instance.clone())?;
        base.change_strip_width(self.target_width * 1.22)?;
        let mut pending = vec![0;self.instance.items.len()];
        for pi in items.values() {
            let item_idx = pi.item().idx();
            let d_transf = pi.d_transf();
            let bb = pi.shape().bbox();
            if bb.x_max <= self.target_width
                && keys(item_idx,d_transf).iter().any(|k| frequency[k] >= 3)
            {
                base.place_item(SPPlacement{ item_idx, d_transf });
            } else {
                pending[item_idx] += 1;
            }
        }
        let movable = items.len() - base.layout().placed_items().len();
        if movable < 4 || movable > items.len()*3/4 || Instant::now() >= until {
            return Ok(None);
        }
        let Some(mut grid) = Grid::new(&base) else {return Ok(None);};
        let mut order=Vec::new();
        for &i in &self.set_items {
            order.extend(std::iter::repeat_n(i,std::mem::take(&mut pending[i])));
        }
        if order.len()!=movable {return Ok(None);}
        if area {
            order.sort_by(|&a,&b|base.instance().item(b).shape_cd().area()
                .total_cmp(&base.instance().item(a).shape_cd().area()));
        }
        let mut masks:HashMap<usize,Vec<Mask>>=HashMap::new();
        for idx in order {
            if Instant::now()>=until {return Ok(None);}
            let variants=masks.entry(idx).or_insert_with(|| {
                let item=base.instance().item(idx);
                let mut list=self.fill_masks[idx].for_grid(item,&grid);
                for mask in &mut list {mask.inset(depth);}
                list
            });
            let Some(dt)=grid.best_weighted(variants,until,if area {0.025} else {0.06})
                else {return Ok(None);};
            let pk=base.place_item(SPPlacement{item_idx:idx,d_transf:dt});
            let shape=base.layout().placed_items()[pk].shape();
            if shape.bbox().x_max>=src.strip_width() {return Ok(None);}
            grid.add(shape);
        }
        if items.len()!=base.layout().placed_items().len() {return Ok(None);}
        base.fit_strip()?;
        let width=base.strip_width();
        info!("[SOFT] {movable} pieces at depth {depth} area={area} from {:.1} to {width:.1}",src.strip_width());
        if width<self.target_width {
            // Spread slack among all pairs, including long stacks.
            let mut roomy=SPProblem::new(self.instance.clone())?;
            roomy.change_strip_width(self.target_width)?;
            let ratio=(self.target_width-width)/width.max(1.);
            for pi in base.layout().placed_items().values() {
                let bb=pi.shape().bbox();
                let dx=0.5*(bb.x_min+bb.x_max)*ratio;
                let dt=pi.d_transf();
                let (x,y)=dt.translation();
                roomy.place_item(SPPlacement{item_idx:pi.item().idx(),
                    d_transf:DTransformation::new(dt.rotation(),(x+dx,y))});
            }
            base=roomy;
        }
        Ok(Some(base))
    }

    pub(super) fn soft_close(&mut self,src:&SPProblem,n:usize,end:Instant) -> Result<Option<Found>> {
        // Build one conservative and one more permissive pair.
        // Spare strip length distributes the corrections between rows.
        for depth in 1..=2 {
            let now=Instant::now();
            if end.saturating_duration_since(now).as_secs_f64()<0.22 {break;}
            let build=|r| self.soft_layout(src,end,depth,r==1);
            let mut layouts=self.pair_fills(0,build)?.into_iter().flatten().collect_vec();
            layouts.reverse();
            for layout in layouts {
                if Instant::now()>=end {return Ok(None);}
                if layout.strip_width()>self.target_width {continue;}
                let mut sep=Separator::new(layout,self.rng.clone(),self.sep_config());
                let initial=sep.ct.get_total_loss();
                let ok=crate::contact::settle_seam(&mut sep,self.target_width,end,&mut self.fine);
                info!("[SOFT] depth {depth} loss {initial:.3}, ok={ok}");
                if ok && sep.prob.strip_width()<=self.target_width
                    && sep.prob.layout().is_collision_free() {
                    return Ok(Some(Found{n,sol:sep.prob.save()}));
                }
                if self.shared_n()>=n {return Ok(None);}
            }
        }
        Ok(None)
    }
}
