//! Final polishing on the input outlines. A layout that stalls in
//! the simplified, inflated search model may still have enough space.
//! Keep such candidates separate from the search model and only emit
//! verified complete sets through the usual f64 writer.
pub(super) mod gpu;

mod rigid;
mod transport;

use super::{Body, Contact, Motion, Point};
use crate::engine::sheet_transform;
use crate::geom::{Placed, PlacedGeom, jitter, validate};
use crate::problem::{GAP,Problem};
use jagua_rs::geometry::DTransformation;
use jagua_rs::probs::spp::entities::SPProblem;
use std::time::Instant;

const GUARD: f64 = 0.005;
const BAND: f64 = 0.8;

type Checkpoint<'a> = dyn Fn(&[Placed], usize) -> bool + Sync + 'a;

pub(crate) struct Outline<'a> {
    problem: Problem,
    shift: f64,
    threads: usize,
    pub checkpoint: Option<&'a Checkpoint<'a>>,
    best_n: usize,
    pending: Option<Vec<Placed>>,
}

impl Outline<'_> {
    pub fn new(problem: &Problem, shift: f64, threads: usize) -> Self {
        Self { problem: problem.clone(), shift, threads, checkpoint: None, best_n: 0, pending: None }
    }

    pub fn best_n(&self) -> usize {
        self.best_n
    }

    pub fn saved(&self, n: usize) -> bool {
        n > 0 && self.best_n >= n && self.pending.is_none()
    }

    pub(super) fn best_piece_count(&self) -> usize {
        self.best_n * self.problem.pieces_per_set()
    }

    /// Hand the original poses to the normal writer, never to the padded separator.
    /// Keep the poses for a final retry if the output could not be committed.
    pub fn flush(&mut self) {
        if let (Some(write), Some(pieces)) = (self.checkpoint, &self.pending)
            && write(pieces, self.best_n)
        {
            self.pending = None;
        }
    }

    pub(super) fn retry(
        &mut self, prob: &SPProblem, bodies: &[Body], poses: &[DTransformation],
        peak: f64, deadline: Instant,
    ) {
        if bodies.len() != poses.len() || bodies.is_empty() || Instant::now() >= deadline {
            return;
        }
        let problem = &self.problem;
        let n = poses.len() / problem.pieces_per_set().max(1);
        if n <= self.best_n {
            return;
        }
        let mut count = vec![0; problem.types.len()];
        let mut pieces = Vec::with_capacity(poses.len());
        for (body, &dt) in bodies.iter().zip(poses) {
            let item = prob.instance().item(body.item);
            let (i, theta, t) = sheet_transform(self.shift, item, dt);
            count[i] += 1;
            pieces.push(Placed::new(problem, i, theta, t));
        }
        if problem.types.iter().zip(count).any(|(piece, m)| m != piece.quantity * n) {
            return;
        }
        // For a larger error on the inflated model, check convergence
        // on the original geometry first. There might be only one
        // loaded corner in an otherwise loose layout.
        let ok = project_outlines(problem, &mut pieces, deadline, peak >= 0.65);
        if ok {
            self.best_n = n;
            self.pending = Some(pieces);
            self.flush();
        }
        log::info!("[OUTLINE] peak {peak:.4}, {n} sets, valid={ok}");
    }
}

#[derive(Clone,Copy)]
struct Pivot {
    center: Point,
    inv: f64,
}

impl Pivot {
    fn at(p:&Placed) -> Self {
        let [l,b,r,t]=p.bbox;
        Self {center:[0.5*(l+r),0.5*(b+t)],inv:2./(r-l).hypot(t-b).max(1.)}
    }

    fn jac(&self, [x,y]:Point, [u,v]:Point) -> Motion {
        [u,v,((x-self.center[0])*v-(y-self.center[1])*u)*self.inv]
    }

    fn apply(self, problem:&Problem, p:&mut Placed, [dx,dy,d]:Motion) {
        let scale = scale([dx,dy,d]);
        let angle = scale*d*self.inv;
        let (s,c)=angle.sin_cos();
        let [x,y]=self.center;
        let (u,v)=(p.t[0]-x,p.t[1]-y);
        let t=[x+scale*dx+c*u-s*v,y+scale*dy+s*u+c*v];
        *p=Placed::new(problem,p.type_idx,p.theta+angle,t);
    }
}

fn scale([dx,dy,d]: Motion) -> f64 {
    (0.40/(dx.abs().max(dy.abs())+d.abs()).max(1e-10)).min(1.)
}

fn vertices(g:&PlacedGeom) -> (&[Point], f64) {
    match g {
        PlacedGeom::Poly(v)=>(v,0.),
        PlacedGeom::Circle{c,r}=>(std::slice::from_ref(c),*r),
    }
}

// The remaining penetration is small compared with the 1 mm gap.
// A vertex-edge constraint at each nearest point also represents
// the centre of a circle if we add the corresponding radius.
fn pair(
    pieces:&[Placed], pivots:&[Pivot], i:usize, j:usize, rows:&mut Vec<Contact>,
) {
    pair_with_band(pieces, pivots, i, j, rows, BAND);
}

fn pair_with_band(
    pieces:&[Placed], pivots:&[Pivot], i:usize, j:usize, rows:&mut Vec<Contact>, band:f64,
) {
    let (a,ra)=vertices(&pieces[i].geom);
    let (b,rb)=vertices(&pieces[j].geom);
    let pad=GAP+GUARD+ra+rb;
    let range=pad+band;
    let [l,d,r,t]=pieces[j].bbox;
    for &p in a {
        if p[0]<l-range || p[0]>r+range || p[1]<d-range || p[1]>t+range {continue;}
        let mut best=range*range;
        let mut offset=[0.;2];
        let mut q=b[b.len()-1];
        for &e in b {
            let [x,y]=q;
            q=e;
            if p[0]<x.min(e[0])-range || p[0]>x.max(e[0])+range
                || p[1]<y.min(e[1])-range || p[1]>y.max(e[1])+range { continue; }
            let (dx,dy)=(e[0]-x,e[1]-y);
            let z=(((p[0]-x)*dx+(p[1]-y)*dy)/(dx*dx+dy*dy).max(1e-24)).clamp(0.,1.);
            let (u,v)=(p[0]-x-z*dx,p[1]-y-z*dy);
            let d2=u*u+v*v;
            if d2<best {
                best=d2;
                offset=[u,v];
            }
        }
        if best<range*range && best>1e-16 {
            let dist=best.sqrt();
            let [u,v]=offset.map(|x| x/dist);
            let mut row=Contact::new(i,j,pivots[i].jac(p,[u,v]),pivots[j].jac(p,[-u,-v]),0.);
            row.rhs=pad-dist;
            rows.push(row);
        }
    }
}

fn polish(problem:&Problem,pieces:&mut [Placed],deadline:Instant)->bool {
    project_outlines(problem,pieces,deadline,false)
}

fn project_outlines(problem:&Problem,pieces:&mut [Placed],deadline:Instant,probe:bool)->bool {
    let mut baseline = 0.;
    let n=pieces.len();
    let mut rows=Vec::new();
    let mut order:Vec<_>=(0..n).collect();
    let mut motions=vec![[0.;3];n+1];
    let mut transport = transport::Transport::new(n);
    for iter in 0..72 {
        if Instant::now()>=deadline {break;}
        let pivots:Vec<_>=pieces.iter().map(Pivot::at).collect();
        order.sort_unstable_by(|&i,&j| pieces[i].bbox[0].total_cmp(&pieces[j].bbox[0]));
        rows.clear();
        for (pos,&i) in order.iter().enumerate() {
            if pos%16==0 && Instant::now()>=deadline {return false;}
            let [_,b,r,t]=pieces[i].bbox;
            let (v,radius)=vertices(&pieces[i].geom);
            for &p in v {
                let [x,y]=p;
                for (margin,dir) in [(x,[1.,0.]),(y,[0.,1.]),(problem.length-x,[-1.,0.]),(problem.width-y,[0.,-1.])] {
                    if margin>radius+BAND {continue;}
                    let mut row=Contact::new(i,n,pivots[i].jac(p,dir),[0.;3],0.);
                    row.rhs=radius+GUARD-margin;
                    rows.push(row);
                }
            }
            let room=GAP+GUARD+BAND;
            for &j in &order[pos+1..] {
                let [lo,bot,_,top]=pieces[j].bbox;
                if lo>r+room {break;}
                if bot>t+room || top<b-room {continue;}
                if matches!(pieces[j].geom,PlacedGeom::Circle{..}) {
                    pair(pieces,&pivots,j,i,&mut rows);
                } else {
                    pair(pieces,&pivots,i,j,&mut rows);
                    if !matches!(pieces[i].geom,PlacedGeom::Circle{..}) {
                        pair(pieces,&pivots,j,i,&mut rows);
                    }
                }
            }
        }
        let largest=rows.iter().map(|c| c.rhs).fold(0.,f64::max);
        if iter==0 || largest<GUARD*0.6 || iter%5==0 {
            if Instant::now()>=deadline {break;}
            let output=jitter(problem,pieces);
            if validate(problem,&output).ok.iter().all(|&v|v) {
                log::info!("[OUTLINE] certified at iteration {iter}, residual {largest:.5}");
                return true;
            }
        }
        if largest<1e-8 || largest>1.5 || Instant::now()>=deadline {break;}
        // A local trial on a copy must halve the squared residual
        // before occupying a longer slice of the compression window.
        if probe && (iter == 0 || iter == 6) {
            let energy = rows.iter().map(|r|r.rhs.max(0.).powi(2)).sum::<f64>();
            if iter == 0 { baseline = energy; }
            else if energy >= baseline * 0.5 { break; }
        }
        motions.fill([0.;3]);
        if !transport.next(&mut rows,&mut motions,deadline) {break;}
        for ((p,&v),pivot) in pieces.iter_mut().zip(&motions).zip(pivots) {
            if !v.into_iter().all(f64::is_finite) {return false;}
            pivot.apply(problem,p,v);
        }
    }
    false
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::contact::{strip_bodies, unlock};
    use crate::engine::{Engine, EngineConfig};
    use crate::problem::{PieceType,Shape};
    use jagua_rs::probs::spp::entities::SPPlacement;
    use rand::SeedableRng;
    use rand::rngs::Xoshiro256PlusPlus;
    use sparrow::optimizer::separator::Separator;
    use std::sync::Mutex;
    use std::time::Duration;

    #[test]
    fn checkpoints_before_return_and_retries_only_pending_output() {
        let square = PieceType {
            id: "square".into(), quantity: 2, area: 400.,
            shape: Shape::Polygon(vec![[0., 0.], [20., 0.], [20., 20.], [0., 20.]]),
        };
        let sheet = Problem { length: 120., width: 35., types: vec![square] };
        let calls = Mutex::new(Vec::new());
        let write = |pieces: &[Placed], n| {
            let out = crate::output::export(&sheet, pieces, n, crate::Rotation::Free, |_| "{}".into());
            assert_eq!(out.n, n);
            let mut calls = calls.lock().unwrap();
            calls.push(n);
            calls.len() != 2 // Simulate an I/O error on the second improvement.
        };
        let mut engine = Engine::new(&sheet, EngineConfig::default()).unwrap();
        engine.fine.checkpoint = Some(&write);
        let mut prob = SPProblem::new(engine.instance.clone()).unwrap();
        prob.change_strip_width(engine.target_width).unwrap();
        let bb = prob.instance().item(0).shape_cd().bbox();
        for x in [3., 30., 57., 84.] {
            prob.place_item(SPPlacement {
                item_idx: 0,
                d_transf: DTransformation::new(0., (x - bb.x_min, 3. - bb.y_min)),
            });
        }
        let sep = Separator::new(prob, Xoshiro256PlusPlus::seed_from_u64(1), engine.sep_config());
        let bodies = strip_bodies(&sep);
        let poses = unlock::save(&bodies);
        let until = Instant::now() + Duration::from_secs(2);
        let fine = &mut engine.fine;
        fine.retry(&sep.prob, &bodies[..3], &poses[..3], 0., until); // Incomplete set.
        fine.retry(&sep.prob, &bodies, &poses, 0., Instant::now());
        let outside = [DTransformation::new(0., (-1000., 0.)); 2];
        fine.retry(&sep.prob, &bodies[..2], &outside, 0., until);
        assert!(calls.lock().unwrap().is_empty());
        fine.retry(&sep.prob, &bodies[..2], &poses[..2], 0., until);
        assert_eq!(*calls.lock().unwrap(), [1]); // No grow() return or final flush.
        assert_eq!(fine.best_piece_count(), 2);
        assert!(fine.saved(1));
        assert!(!fine.saved(2));
        assert!(fine.pending.is_none());
        fine.retry(&sep.prob, &bodies[..2], &poses[..2], 0., until);
        fine.retry(&sep.prob, &bodies, &poses, 0., until);
        assert_eq!(*calls.lock().unwrap(), [1, 2]);
        assert_eq!(fine.best_n(), 2);
        assert!(!fine.saved(2));
        assert!(fine.pending.is_some());
        fine.retry(&sep.prob, &bodies[..2], &poses[..2], 0., until);
        fine.flush();
        fine.flush();
        assert_eq!(*calls.lock().unwrap(), [1, 2, 2]);
        assert!(fine.saved(2));
        assert!(fine.pending.is_none());
    }

    #[test]
    #[cfg(not(iu_cuda))]
    fn batch_repairs_overlapping_checkpoint_on_one_cpu_thread() {
        let square = PieceType {
            id: "square".into(), quantity: 2, area: 400.,
            shape: Shape::Polygon(vec![[0., 0.], [20., 0.], [20., 20.], [0., 20.]]),
        };
        let sheet = Problem { length: 55., width: 30., types: vec![square] };
        let write = |pieces: &[Placed], n| {
            assert_eq!(n, 1);
            assert!(validate(&sheet, pieces).ok.iter().all(|&ok| ok));
            true
        };
        let cfg = EngineConfig { threads: 1, ..EngineConfig::default() };
        let mut engine = Engine::new(&sheet, cfg).unwrap();
        let mut prob = SPProblem::new(engine.instance.clone()).unwrap();
        prob.change_strip_width(engine.target_width).unwrap();
        for x in [15., 40.] {
            prob.place_item(SPPlacement { item_idx: 0, d_transf: DTransformation::new(0., (x, 15.)) });
        }
        let sep = Separator::new(prob, Xoshiro256PlusPlus::seed_from_u64(1), engine.sep_config());
        let bodies = strip_bodies(&sep);
        let mut poses = unlock::save(&bodies);
        poses[1] = DTransformation::new(0., (34., 15.));
        let fine = &mut engine.fine;
        fine.checkpoint = Some(&write);
        let until = Instant::now() + Duration::from_secs(5);
        assert_eq!(fine.batch_repair(&sep.prob, &bodies, &poses, 0., until, 1), Some(true));
        assert!(fine.saved(1));
    }

    #[test]
    fn recovers_true_outline_contacts_and_checks_the_wall() {
        let rect = PieceType {
            id:"rectangle".into(), quantity:1, area:100.,
            shape:Shape::Polygon(vec![[0.,0.],[10.,0.],[10.,10.],[0.,10.]])
        };
        let circle = PieceType {
            id:"circle".into(), quantity:2, area:std::f64::consts::PI*4.,
            shape:Shape::Circle(2.)
        };
        let p=Problem {length:30.,width:13.,types:vec![rect,circle]};
        let initial=vec![Placed::new(&p,0,0.,[-0.02,0.1]),
            Placed::new(&p,1,0.,[12.97,3.]),Placed::new(&p,1,0.,[17.89,3.])];
        let mut pieces=initial.clone();
        let deadline=Instant::now()+Duration::from_secs(2);
        assert!(!polish(&p,&mut pieces,Instant::now()));
        assert!(!validate(&p,&initial).ok.iter().all(|&v|v));
        assert!(polish(&p,&mut pieces,deadline));
        assert!(validate(&p,&jitter(&p,&pieces)).ok.iter().all(|&v|v));
        let mut probe = initial.clone();
        assert!(project_outlines(&p,&mut probe,deadline,true));
        assert!(validate(&p,&jitter(&p,&probe)).ok.iter().all(|&v|v));
    }
}
