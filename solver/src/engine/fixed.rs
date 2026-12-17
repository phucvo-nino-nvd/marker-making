//! A raster mask already contains the geometry at the chosen angle.
//! Evaluate translations by adding the offset to its pole and extrema
//! before transforming the polygon or querying the spatial index.
use super::*;
use jagua_rs::collision_detection::hazards::filter::NoFilter;
use jagua_rs::entities::Layout;
use jagua_rs::geometry::geo_traits::TransformableFrom;
use jagua_rs::geometry::primitives::SPolygon;
use sparrow::eval::lbf_evaluator::{X_MULTIPLIER,Y_MULTIPLIER};
use sparrow::eval::sample_eval::SampleEvaluator;

pub(super) struct Translation<'a> {
    layout:&'a Layout,
    source:&'a SPolygon,
    translated:SPolygon,
    angle:f32,
    calls:usize,
}

impl<'a> Translation<'a> {
    pub(super) fn new(layout:&'a Layout,source:&'a SPolygon,angle:f32) -> Self {
        Self {layout,source,translated:source.clone(),angle,calls:0}
    }

    fn score(&self,x:f32,y:f32) -> SampleEval {
        let pole=self.source.poi().center;
        let upper=self.source.bbox().corners()[0];
        let loss = X_MULTIPLIER*((pole.0+x)+(upper.0+x))
            +Y_MULTIPLIER*((pole.1+y)+(upper.1+y));
        SampleEval::Clear{loss}
    }
}

impl SampleEvaluator for Translation<'_> {
    fn evaluate_sample(&mut self, dt:DTransformation,limit:Option<SampleEval>) -> SampleEval {
        self.calls+=1;
        if dt.reflected || dt.rotation()!=self.angle {return SampleEval::Invalid;}
        let (x,y)=dt.translation();
        // The limits use the standard comparator, including float ties.
        // Do not round the sum or combine the two offsets.
        let score=self.score(x,y);
        if limit.is_some_and(|best|score>best) {return SampleEval::Invalid;}
        let motion=DTransformation::new(0.,(x,y)).compose();
        self.translated.transform_from(self.source,&motion);
        if self.layout.cde().detect_poly_collision(&self.translated,&NoFilter) {
            SampleEval::Invalid
        } else { score }
    }

    fn n_evals(&self) -> usize {self.calls}
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::problem::PieceType;

    #[test]
    fn rotated_extrema_preserve_cost_and_collisions() {
        let piece=PieceType { id:"right".into(),quantity:1,area:600.,
            shape:Shape::Polygon(vec![[0.,0.],[40.,0.],[0.,30.]]) };
        let sheet=Problem {length:240.,width:180.,types:vec![piece]};
        let e=Engine::new(&sheet,EngineConfig::default()).unwrap();
        let mut p=SPProblem::new(e.instance.clone()).unwrap();
        p.change_strip_width(e.target_width).unwrap();
        p.place_item(SPPlacement {item_idx:0,d_transf:DTransformation::new(0.,(80.,70.))});
        let item=e.instance.item(0);
        let mut reference=LBFEvaluator::new(p.layout(),item);
        for angle in [0.,0.36,1.57,2.7,4.61] {
            let base=item.shape_cd().transform_clone(&DTransformation::new(angle,(0.,0.)).compose());
            let mut cached=Translation::new(p.layout(),&base,angle);
            for k in 0..128 {
                let dt=DTransformation::new(angle,(1.7*k as f32,30.+(k%13) as f32*4.3));
                let a=reference.evaluate_sample(dt,None);
                let b=cached.evaluate_sample(dt,None);
                assert_eq!(a,b);
                if let SampleEval::Clear{loss}=a {
                    let SampleEval::Clear{loss:found}=b else {unreachable!()};
                    assert_eq!(loss.to_bits(),found.to_bits());
                    assert_eq!(cached.evaluate_sample(dt,Some(a)),a);
                    let bound=SampleEval::Clear{loss:loss-1.};
                    assert_eq!(cached.evaluate_sample(dt,Some(bound)),SampleEval::Invalid);
                }
            }
        }
    }
}
