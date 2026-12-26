"""Sanity checks for diagnostics and paired aggregation."""
from unittest import TestCase
from unittest.mock import patch

from phase4a.confirm import confirm
from phase4a.seams import edges, first_contact, join


def square(y, x=0):
    return dict(marker_id=2,set_id=0,vertices=[[x,y],[x+2,y],[x+2,y+2],[x,y+2]])


def sweep(seed, gains):
    def arm(lengths):
        rows = {n:dict(length_mm=l,area_mm2=100,fabric_mm2=l, width=1,
                       u=10000/l,verified=3,exit=180.5,last=179.5,rss_mib=10.,
                       check_s=1.,duet_s=2.,layouts=3,improved=1)
                for n,l in zip("ab",lengths)}
        fabric=sum(lengths)
        u=20000/fabric
        value = dict(u=u,delta_pp=u-50.,length_m=fabric/1000,saved_m=(400-fabric)/1000,
                     delta90_m2=(fabric-200/.9)/1e6,
                     hit_s=None,wins=sum(l<200 for l in lengths),losses=sum(l>200 for l in lengths),
                     omit={"a":rows["b"]["u"]-50,"b":rows["a"]["u"]-50})
        return dict(rows=rows,point=value,curve=dict(common_pp=u-50,u_at={"180":u}))
    info={seed:dict(overlap=arm([200,200]),duo=arm([200-d for d in gains]))}
    return dict(sha256={"kernel":"same"},python="3",kernel="linux",seconds=180,
                orders=["a","b"],cores=[0,2],topology={0:"0",2:"2"}),info


class EvidenceTest(TestCase):
    def test_boundary_touch_does_not_block_along_x(self):
        a = list(edges([square(0)]))
        self.assertAlmostEqual(first_contact(a,edges([square(2)])),1e-6)
        self.assertAlmostEqual(first_contact(a,edges([square(1,1)])),1+1e-6)
        self.assertAlmostEqual(first_contact(a,a),2+1e-6)

    def test_doubled_marker_keeps_odd_remainder(self):
        left=[square(0)]
        result=join(dict(markers=[{"marker_id":2,"spreads":[5]}],placements=left),
                    dict(marker_id=2,layers=5),left,left,2.,10)
        self.assertEqual([m["spreads"] for m in result["markers"]],[[1],[2]])
        self.assertEqual([p["marker_id"] for p in result["placements"]],[2,3,3])
        self.assertEqual([p["set_id"] for p in result["placements"]],[0,0,1])
        self.assertEqual(result["placements"][-1]["vertices"],square(0,2)["vertices"])

    def test_confirmation_keeps_each_seed_including_losses(self):
        a,b=sweep(1,(10,5)),sweep(2,(-20,0))
        with patch("phase4a.confirm.experiment",side_effect=[a,b]):
            data=confirm("d","t","duo")
        total=data["combined"]
        self.assertEqual((total["wins"],total["losses"]),(2,1))
        self.assertEqual(total["arms"]["duo"]["exited"],0)
        self.assertEqual(total["arms"]["duo"]["written"],4)
        self.assertAlmostEqual(total["arms"]["duo"]["u"],(20000/385+20000/420)/2)
        self.assertLess(total["saved_m2"],0)
        self.assertGreater(data["development"]["saved_m2"],0)
        self.assertLess(data["held_out"]["saved_m2"],0)

    def test_reject_reused_seed_or_changed_solver(self):
        a,b=sweep(1,(1,1)),sweep(2,(1,1))
        b[0]["sha256"]["kernel"]="other"
        for trial in [a,b]:
            with patch("phase4a.confirm.experiment",side_effect=[a,trial]), self.assertRaises(ValueError):
                confirm("d","t","duo")
