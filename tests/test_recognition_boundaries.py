"""The boundary pass must use measured positive AND negative evidence."""
import sys
import unittest
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from geo_map.recognition.reconstruction import Grid
from geo_map.recognition.recognition_boundaries import _sections, reconstruct_boundaries, connected_to_measurements


class BoundaryTests(unittest.TestCase):
    def setUp(self):
        self.grid = Grid(100,100,0,-50,10,10,5)
        self.points = defaultdict(list)
        self.predicted = {}
        self.negative = set()
        # A lens intersected by two holes, enclosed by four barren holes.
        for n,(x,y) in enumerate(((35,55),(65,55),(5,55),(95,55),(55,5),(55,95))):
            for layer in range(5):
                p = (x,y,(layer+.5)*10)
                tid = f'T{n}' if n<2 and layer in (1,2) else None
                index = self.grid.index(*p)
                self.points[layer].append((p,('borehole',str(n)),.6 if tid else 0.,tid,1.))
                if tid:
                    self.predicted[index] = (2,{tid})
                else:
                    self.negative.add(index)

    def contour(self, support=None):
        return reconstruct_boundaries(self.grid,self.points,self.predicted,self.negative,
                                      support or [1]*self.grid.size,.1,60,.6)

    def test_boundary_fills_interior_and_cuts_barren_envelope(self):
        inside = self.grid.index(55,55,15)
        outside = self.grid.index(55,55,35)
        self.predicted[outside] = (3,{'T0'})
        accepted,excluded = self.contour()
        self.assertIn(inside,accepted)
        self.assertIn(outside,excluded)
        status,ids,grade,spread,signal,details = accepted[inside]
        self.assertEqual(status,1)
        self.assertEqual(ids,{'T0','T1'})
        self.assertGreaterEqual(grade,.1)
        self.assertGreater(signal,0)
        self.assertGreaterEqual(details['negative_sections'],1)
        self.assertGreater(details['boundary_indicator'],0)
        self.assertFalse(self.negative & set(accepted))
        self.assertFalse({i for i,(s,_) in self.predicted.items() if s==2} & excluded)
        self.assertNotIn(self.grid.index(55,55,35),accepted)
        # The measured and inferred body must remain connected.
        unified = {**self.predicted,**{i:(v[0],v[1]) for i,v in accepted.items()}}
        for i in excluded: unified.pop(i)
        self.assertIn(inside,connected_to_measurements(self.grid,unified))

    def test_never_infer_above_surface_or_in_a_negative_cell(self):
        inside = self.grid.index(55,55,15)
        self.negative.add(inside)
        self.assertNotIn(inside,self.contour()[0])
        self.negative.remove(inside)
        support = [1]*self.grid.size
        support[inside] = -1
        self.assertNotIn(inside,self.contour(support)[0])

    def test_missing_or_low_quality_samples_do_not_define_boundary(self):
        # Removing all negative sites leaves no exterior constraint.
        for layer,entries in self.points.items():
            self.points[layer] = [e for e in entries if int(e[1][1])<2]
        self.assertEqual(self.contour(),({},set()))
        self.points[1].append(((55,55,15),('borehole','bad'),0.,None,.1))
        self.assertEqual(self.contour(),({},set()))

    def test_sections_follow_inclined_hole_and_interpolate_vertical_contact(self):
        points = {0:[((10.,20.,2.),('borehole','A'),.6,'T',1.)],
                  1:[((18.,20.,10.),('borehole','A'),0.,None,1.)],
                  3:[((40.,20.,35.),('borehole','A'),.6,'T',1.)]}
        sections = _sections(self.grid,points,.6)
        sample = sections[0][0]
        self.assertEqual(sample.position,(13.,20.,5.))
        self.assertAlmostEqual(sample.indicator,.25)
        self.assertNotIn(1,sections)  # gap is wider than one depth step
        self.assertNotIn(2,sections)
        self.assertNotIn(4,sections)  # never extrapolate beyond measured samples

    def test_disconnected_hypotheses_are_removed(self):
        first = self.grid.index(35,55,15)
        neighbor = self.grid.index(45,55,15)
        isolated = self.grid.index(95,95,45)
        self.assertEqual(connected_to_measurements(self.grid,{first:(2,{'T'}),neighbor:(1,{'T'}),isolated:(3,{'T'})}),{first,neighbor})
