"""Planner and fixed-angle geometry tests independent of organizer files."""
from __future__ import annotations
from collections import Counter
from types import SimpleNamespace
from itertools import product
import json
import random
from pathlib import Path
import unittest

from checker import Checker
from solver.cutting import master,periodic,transfer,turn
from solver.cutting.explore import Portfolio
from unittest.mock import patch
from solver.cutting.model import Order,Shape,by_size
from solver.cutting.native import Native,native_available
from solver.cutting.planner import Planner
from solver.cutting.pricing import Pricing
from solver.cutting.quick import pack
from solver.cutting.solver import Session,simple_marker


def model(order=None):
    sizes=order or dict(S=23,M=15,L=9,XL=4)
    pieces=[]
    for i,(size,n) in enumerate(sizes.items()):
        if n:
            pieces.extend([dict(size=size,id='A',quantity=1,
                                vertices=[[-3,-4],[41+i,-4],[34+i,8],[33,16],[5,18]]),
                           dict(size=size,id='B',quantity=2,vertices=[[0,0],[8,0],[10,4+i],[5,9],[0,9]])])
    return dict(W=55,order=sizes,pieces=pieces)


class CuttingAngles(unittest.TestCase):
    def setUp(self):
        self.inp = model(dict(S=2, M=1))
        self.angles = [dict(size="S", piece_id="B", angle=180), dict(size="M", piece_id="B", angle=0)]
        self.req = dict(input=self.inp, angles=self.angles, seconds=.08)

    def test_all_copies_by_size_and_all_published_results(self):
        mix = (2, 1, 0, 0)
        items = Session(self.req).order.items(mix)
        self.assertEqual([it.angle for it in items], [-1, 180, 180] * 2 + [-1, 0, 0])
        for extra in (dict(task="marker", mix=by_size(mix)), dict(task="order")):
            published = []
            result = Session(self.req | extra, publish=published.append).run()
            self.assertTrue(published)
            for reply in [*published, result]:
                for candidate in reply["candidates"]:
                    rows = candidate["result"]["placements"]
                    angles = candidate["score"]["angles"]
                    self.assertEqual(len(rows), len(angles))
                    for row, angle in zip(rows, angles):
                        if row["piece_id"] == "B":
                            self.assertEqual(angle, 180 if row["size"] == "S" else 0)

    def test_repack_rejects_old_layout_and_conflicting_lock(self):
        req = dict(self.req, task="marker", mix={"S": 1}, target_marker=1)
        mix = (1, 0, 0, 0)
        order = Order(self.inp, "fixed", {})
        items = order.items(mix)
        req["initial"] = simple_marker(mix, order, items, pack(order, items))
        lock = dict(marker_id=1, set_id=1, size="S", piece_id="B", copy=0, angle=0)
        with self.assertRaisesRegex(ValueError, "Góc khóa"):
            Session(dict(req, constraints=[lock])).run()
        reply = Session(dict(req, constraints=[dict(lock, angle=180)])).run()
        self.assertEqual(reply["candidates"][0]["score"]["angles"][1:], [180, 180])

    def test_wrong_angle_cannot_enter_planner_or_best_result(self):
        session = Session(self.req)
        planner = Planner(session)
        mix = (2, 1, 0, 0)
        items = planner.items[mix] = session.order.items(mix)
        poses = pack(session.order, items)
        x, y, _ = poses[1]
        poses[1] = (x, y, 0)
        trial = simple_marker(mix, session.order, items, poses)
        self.assertTrue(Checker(self.inp).check(trial)["valid"])
        self.assertFalse(planner.update(mix, poses))
        self.assertFalse(session.accept("test", trial, 0))
        self.assertFalse(session.accepted)

    def test_auto_and_invalid_rules(self):
        for rotation in ("fixed", "set", "free"):
            req = dict(input=self.inp, rotation=rotation)
            mix = (1, 1, 0, 0)
            self.assertEqual(Session(req).order.items(mix), Session(dict(req, angles=[])).order.items(mix))
            if rotation != "free":
                with self.assertRaises(ValueError):
                    Session(dict(req, angles=self.angles))
        for rules in (None, [dict(piece_id="B", angle=180)], [dict(self.angles[0], angle=90)]):
            with self.assertRaises(ValueError):
                Session(dict(self.req, angles=rules))

    @patch("solver.cutting.periodic.strip.available", return_value=True)
    def test_periodic_only_without_rules(self, _):
        req = dict(self.req, input=model(dict(S=200, M=1)), seconds=60)
        self.assertTrue(periodic.eligible(Session(dict(req, angles=[]))))
        self.assertFalse(periodic.eligible(Session(req)))


class AnyRotation(unittest.TestCase):
    def solve(self, req, **options):
        published = []
        reply = Session(dict(req, rotation="any", seconds=options.pop("seconds", .6)), publish=published.append).run()
        for response in [*published, reply]:
            self.assertEqual(response["rotation"], "any")
            for c in response["candidates"]:
                score = Checker(req["input"]).check(c["result"], rotation="any", limits=req.get("limits"),
                                                    mix=req.get("mix"), constraints=req.get("constraints"))
                self.assertTrue(score["valid"], score)
        return reply

    @unittest.skipUnless(turn.available(), "cargo build --release")
    def test_turns_pieces_and_never_loses_the_half_turn_plan(self):
        inp = model(dict(S=4, M=2))
        for extra in ({}, dict(task="marker", mix=dict(S=2, M=1))):
            calls = []

            def improve(*args):
                calls.append(args)
                yield from original(*args)

            original = turn.improve
            with patch("solver.cutting.turn.improve", improve):
                reply = self.solve(dict(input=inp, **extra), seconds=1.5)
            self.assertTrue(calls)
            self.assertTrue(any(a % 180 for a in reply["candidates"][0]["score"]["angles"]))
            for _, rows, angles, length, *_ in calls:
                self.assertEqual(len(rows), len(angles))
                self.assertGreaterEqual(length, reply["candidates"][0]["score"]["markers"][0]["length_mm"] - 1e-6
                                        if extra else 0)

    def test_missing_program_falls_back_to_half_turns(self):
        with patch.object(turn, "BINARY", Path("/missing/turn")):
            reply = self.solve(dict(input=model(dict(S=2))), seconds=.2)
        self.assertTrue(all(a in (0, 180) for c in reply["candidates"] for a in c["score"]["angles"]))
        self.assertIn("0° và 180°", " ".join(reply["warnings"]))

    def test_piece_that_only_fits_after_turning(self):
        box = dict(size="S", id="A", quantity=1, vertices=[[0, 0], [20, 0], [20, 80], [0, 80]])
        tilted = Shape.read(box).turned(322.5)
        inp = dict(W=55, order=dict(S=2), pieces=[dict(box, vertices=[list(p) for p in tilted.points])])
        limits = dict(max_length_mm=85)
        with self.assertRaisesRegex(ValueError, "khổ vải"):
            Session(dict(input=inp, limits=limits, seconds=.1)).run()
        self.solve(dict(input=inp, limits=limits))
        with self.assertRaisesRegex(ValueError, "mọi góc"):
            Session(dict(input=inp, limits=dict(max_length_mm=15), rotation="any", seconds=.1))

    def test_repack_keeps_odd_angles_and_locks(self):
        inp = dict(W=100, order=dict(S=1), pieces=[
            dict(size="S", id="A", quantity=2, vertices=[[0, 0], [40, 0], [40, 12], [0, 12]])])
        shape = Shape.read(inp["pieces"][0])
        row = dict(marker_id=1, set_id=1, size="S", piece_id="A")
        first = shape.turned(37.5).vertices((3, 4, 0))
        initial = dict(markers=[dict(marker_id=1, spreads=[1])], placements=[
            dict(row, vertices=first), dict(row, vertices=shape.turned(22.8).vertices((140, 10, 0)))])
        lock = dict(row, copy=0, x=3, y=4, angle=37.5)
        req = dict(input=inp, initial=initial, target_marker=1, constraints=[lock])
        best = self.solve(req)["candidates"][0]
        self.assertLess(best["score"]["length_mm"], 100)
        for a, b in zip(best["result"]["placements"][0]["vertices"], first):
            self.assertAlmostEqual(a[0], b[0], places=6)
            self.assertAlmostEqual(a[1], b[1], places=6)
        # A kept angle may move, and may differ from the present one.
        req["constraints"] = [lock, dict(row, copy=1, angle=228.25)]
        reply = Session(dict(req, rotation="any", seconds=.3)).run()
        self.assertAlmostEqual(reply["candidates"][0]["score"]["angles"][1], 228.25, places=4)
        for angle in (360, -1, True, None, float("inf")):
            with self.assertRaises(ValueError):
                Session(dict(req, rotation="any", seconds=.1, constraints=[dict(lock, angle=angle)])).run()
        # Without locks the free search continues from the edited layout.
        free = self.solve(dict(req, constraints=[]))["candidates"][0]
        self.assertLessEqual(free["score"]["length_mm"], best["score"]["length_mm"] + 1e-6)


class CuttingMaster(unittest.TestCase):
    def test_long_order_combines_shortest_markers_from_both_searches(self):
        inp = dict(W=10, order={"S": 1, "M": 1}, pieces=[
            dict(size=size, id="A", quantity=1, vertices=[[0,0],[10,0],[10,10],[0,10]])
            for size in ("S", "M")])
        stages = []

        def search(planner):
            stages.append(planner.duet is not None)
            markers, placements = [], []
            for mid, mix in enumerate(planner.units, 1):
                markers.append(dict(marker_id=mid, spreads=[1]))
                x = 0 if mid == len(stages) else 5
                placements.extend(planner.order.placements(mid, planner.order.items(mix), [(x, 0, 0)]))
            result = dict(markers=markers, placements=placements)
            self.assertTrue(planner.s.accept("test", result, planner.warm))
            self.assertEqual(planner.s.accepted[0][2]["score"]["length_mm"], 25)

        with patch.object(Planner, "run", search):
            reply = Session(dict(input=inp, seconds=4200)).run()
        self.assertEqual(stages, [True, False])
        self.assertEqual(reply["candidates"][0]["score"]["length_mm"], 20)

    def test_decompositions_and_remainders(self):
        for req in ((1,0,0,0),(3,0,2,5),(0,18,0,0),(8,22,13,10),(20,17,16,0)):
            raw=model(by_size(req))
            order=Order(raw,'free',dict(max_sets=6,max_length_mm=400))
            prices=Pricing(order)
            expected={m for m in product(*(range(min(6,d)+1) for d in req))
                      if 2<=sum(m)<=6 and order.fits_bounds(m)}
            self.assertEqual(set(prices.columns),expected)
            self.assertEqual(len(set(prices.pairs)),len(prices.pairs))
            for pair in prices.pairs:
                self.assertEqual(master.products(pair),req)
                self.assertTrue(all(order.fits_bounds(m) and h>=1 for m,h in pair))
            self.assertTrue(all(m in expected for m in prices.prime()))
            warm=master.complete_with_units(req,[])
            plan=SimpleNamespace(lengths={m:order.ideal(m)*1.4 for m,h in warm},warm=warm,
                    prices=None,rng=random.Random(17),attempts=Counter())
            seen=set()
            for _ in range(min(4,len(expected))):
                proposal=prices.offer(plan)
                self.assertIn(proposal,expected)
                self.assertNotIn(proposal,seen)
                seen.add(proposal)
                plan.attempts[proposal]+=1
            plan.attempts.update(expected)
            self.assertIsNone(prices.offer(plan))

    def test_spread_split_and_integer_master(self):
        for cap in [None,1,2,3,5,40]:
            for count in range(1,65):
                for policy in range(3):
                    spreads=master.split(count,cap,policy)
                    self.assertEqual(sum(spreads),count)
                    self.assertTrue(all(0<x<=(cap or count) for x in spreads))
        costs={(1,0,0,0):10.,(0,1,0,0):16.,(1,1,0,0):20.,(2,1,0,0):29.}
        target=(41,23,0,0)
        actual,prices=master.optimize(target,costs,1.,master.complete_with_units(target,[]))
        self.assertEqual(master.products(actual),target)
        brute=min(10*(41-a-2*b)+16*(23-a-b)+20*a+29*b
                  for a in range(24) for b in range(21) if 41-a-2*b>=0 and 23-a-b>=0)
        self.assertAlmostEqual(master.cost(actual,costs),brute)
        self.assertTrue(all(sum(u*t for u,t in zip(m,prices))<=v+1e-6 for m,v in costs.items()))

    def test_constrained_single_set_alternatives(self):
        inp=dict(W=40,order={'M':1},pieces=[
            dict(size='M',id='Z',quantity=1,vertices=[[0,0],[25,0],[25,15],[0,15]])])
        for mode in ('fixed','set','free'):
            s=Session(dict(input=inp,rotation=mode,seconds=.08,
                           limits=dict(max_layers=1,max_length_mm=25,max_sets=1)))
            reply=s.run()
            self.assertEqual(len(reply['candidates']),3)
            self.assertEqual(len({json.dumps(c['result']) for c in reply['candidates']}),3)
            for c in reply['candidates']:
                self.assertTrue(Checker(inp).check(c['result'],rotation=mode,limits=reply['limits'])['valid'])
                self.assertAlmostEqual(c['score']['length_mm'],25)
        # One tight rectangle, with no geometric or production freedoms.
        inp['W']=15
        only=Session(dict(input=inp,rotation='fixed',seconds=.05,
                          limits=dict(max_layers=1,max_length_mm=25,max_sets=1))).run()
        self.assertEqual(len(only['candidates']),1)
        self.assertTrue(only['warnings'])

    def test_grade_transfer_and_repetition(self):
        src=(1,1,0,0)
        for mode in ("free","set","fixed"):
            order=Order(model(),mode,{})
            old=order.items(src)
            poses=pack(order,old,0)
            span=max(x+order.shapes[it.shape].width for it,(x,y,_) in zip(old,poses))
            same=order.items((2,2,0,0))
            self.assertEqual(transfer.nearest_donor(order,(2,2,0,0),{src:span}),(src,2))
            trial=transfer.substitute(order,src,poses,same,random.Random(5),2,mode!="fixed")
            report=Checker(order.inp).check(simple_marker((2,2,0,0),order,same,trial),
                    rotation=mode,mix=by_size((2,2,0,0)))
            self.assertTrue(report["valid"],report["errors"])
            self.assertAlmostEqual(report["length_mm"],span*2)
            if mode=="fixed":
                self.assertIsNone(transfer.substitute(order,src,poses,same,random.Random(5),2,True))
            graded=order.items((1,0,1,0))
            alt=transfer.substitute(order,src,poses,graded,random.Random(2))
            self.assertEqual(len(alt),len(graded))
            locked=tuple([graded[0]._replace(lock=alt[0]),*graded[1:]])
            self.assertIsNone(transfer.substitute(order,src,poses,locked,random.Random(2)))

    @unittest.skipUnless(native_available(),"native geometry not compiled")
    def test_bound_single_batch_without_incumbent(self):
        s=Session(dict(input=model(),seconds=3600))
        items=s.order.items((1,0,0,0))
        with Portfolio(s) as search, patch.object(search,"evolve",return_value=None) as evolve:
            for attempt,limit in ((2,.1),(6,.24)):
                list(search.batch(items,attempt=attempt,initial=None))
                self.assertLessEqual(evolve.call_args.args[2],limit)
                self.assertIsNone(evolve.call_args.args[3])

    def test_early_output_and_progress(self):
        raw=model()
        limits=dict(max_layers=4,max_sets=4,max_length_mm=150)
        for mode in ('free','set','fixed'):
            series=[]
            s=Session(dict(input=raw,rotation=mode,limits=limits,seconds=.4),
                      publish=lambda o:series.append(o['candidates'][0]['score']['length_mm']))
            out=s.run()
            self.assertEqual(len(out['candidates']),3)
            self.assertEqual(out['best'],0)
            self.assertEqual(out['limits'],limits)
            self.assertTrue(all(a>=b-1.e-8 for a,b in zip(series,series[1:])))
            check=Checker(raw)
            for row in out['candidates']:
                self.assertTrue(check.check(row['result'],rotation=mode,limits=limits)['valid'])

    @unittest.skipUnless(native_available(),"native geometry not compiled")
    def test_moving_edge_and_neighborhood(self):
        raw=model()
        mix=(1,1,1,1)
        for mode in ('free','set','fixed'):
            order=Order(raw,mode,{})
            items=order.items(mix)
            engine=Native(order)
            poses=pack(order,items,0)
            fixed=items[0]._replace(lock=poses[0],angle=poses[0][2])
            items=(fixed,*items[1:])
            for style in (11,12,14):
                before=max(x+order.shapes[it.shape].width for it,(x,y,a) in zip(items,poses))
                updated=engine.search(items,223,style,5,.2,poses)
                self.assertIsNotNone(updated)
                self.assertAlmostEqual(updated[0][0],fixed.lock[0])
                self.assertAlmostEqual(updated[0][1],fixed.lock[1])
                report=Checker(raw).check(simple_marker(mix,order,items,updated),rotation=mode,mix=by_size(mix))
                self.assertTrue(report['valid'],report['errors'])
                self.assertLessEqual(report['length_mm'],before+1e-7)
                poses=updated


    @unittest.skipUnless(native_available(),"native geometry not compiled")
    def test_periodic_rows_under_rotation_rules(self):
        from solver.cutting.offer import row_mix
        inp=model()
        for mode in ("free","fixed","set"):
            obj=Order(inp,mode,dict(max_layers=5,max_sets=10,max_length_mm=520))
            engine=Native(obj)
            for visit in (0,4,5):
                m=row_mix(obj,random.Random(601),visit)
                self.assertIsNotNone(m)
                self.assertTrue(obj.fits_bounds(m))
                self.assertTrue(all(n<=d for n,d in zip(m,obj.demand)))
                items=obj.items(m)
                # A periodic cell can be unavailable at a particular
                # phase when rotation is shared by the whole set.
                found=0
                for seed in range(731,741):
                    placed=engine.search(items,seed,16,64,.25)
                    if placed is None:
                        continue
                    result=simple_marker(m,obj,items,placed)
                    v=Checker(inp).check(result,rotation=mode,limits=obj.limits,mix=by_size(m))
                    self.assertTrue(v["valid"],v["errors"])
                    found+=1
                self.assertGreater(found,0)

    @unittest.skipUnless(native_available(),"native geometry not compiled")
    def test_missing_period_does_not_replace_valid_order(self):
        from solver.cutting.offer import offer_rows
        from solver.cutting.planner import Planner
        s=Session(dict(input=model(),rotation='set',seconds=2.0))
        p=Planner(s)
        for m in p.units:
            p.quick(m,[0])
        p.alternatives()
        before=s.response()["candidates"][0]["result"]
        with Portfolio(s) as search, patch.object(search.workers[0],"search",return_value=None):
            self.assertFalse(offer_rows(p,search,0))
        self.assertEqual(s.stats["row_empty"],1)
        self.assertEqual(before,s.response()["candidates"][0]["result"])

    @unittest.skipUnless(native_available(),"native geometry not compiled")
    def test_strip_fallback_and_gpu_handoff(self):
        from solver.cutting.planner import Planner
        from unittest.mock import MagicMock
        import io
        s=Session(dict(input=model(),seconds=2.,device="gpu"))
        p=Planner(s)
        for m in p.units:
            p.quick(m,[0])
        m=p.units[0]
        released=[]
        def release():
            released.append(True)
        fake=MagicMock()
        fake.stdin.write.side_effect=BrokenPipeError()
        fake.stdin.close.side_effect=BrokenPipeError()
        fake.stdout=io.BytesIO()
        fake.poll.return_value=3
        with Portfolio(s) as search:
            search.population=SimpleNamespace(release_device=release,stats={},close=lambda:None)
            search.request_cuda=True
            with patch("solver.cutting.cooperate.subprocess.Popen",return_value=fake):
                self.assertFalse(p.duet.play(search,m,.15))
            self.assertEqual(released,[True])
            self.assertTrue(fake.stdout.closed)
            self.assertTrue(s.response(True)["candidates"][0]["score"]["valid"])
            self.assertTrue(any("CUDA" in text for text in s.response(True)["warnings"]))

    @unittest.skipUnless(native_available(),"native geometry not compiled")
    def test_live_strip_candidate(self):
        from solver.cutting.planner import Planner
        from solver.cutting import strip
        if not strip.available():
            self.skipTest("optional strip unavailable")
        for mode in ("free","fixed","set"):
            inp=model()
            s=Session(dict(input=inp,rotation=mode,seconds=2.0))
            p=Planner(s)
            m=(2,2,2,1)
            for c in p.units+[m]:
                p.quick(c,[0])
            before=p.lengths[m]
            with Portfolio(s) as search:
                self.assertTrue(p.duet.play(search,m,.25))
            self.assertLessEqual(p.lengths[m],before+1e-7)
            verdict=Checker(inp).check(simple_marker(m,p.order,p.items[m],p.cols[m].poses),
                rotation=mode,mix=by_size(m))
            self.assertTrue(verdict["valid"],verdict["errors"])


if __name__=="__main__":
    unittest.main()
