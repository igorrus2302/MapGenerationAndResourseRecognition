"""Tests for independent, observation-only spatial reconstruction."""
import json
import unittest
from copy import deepcopy

from test_observations import ROOT, campaign_config, small_map
from geo_map.observations.observations import generate_observations
from geo_map.recognition.recognition import recognize_deposits
from geo_map.recognition.recognition_geometry import forecast_extensions
from geo_map.recognition.evidence_assessment import load_settings
from geo_map.recognition.reconstruction import Grid
from geo_map.recognition.resource_estimates import grade_mass_fraction, summarize_resources


class ReconstructionTests(unittest.TestCase):
    def setUp(self):
        self.catalog = json.loads((ROOT / 'config/minerals.json').read_text())
        self.bundle = generate_observations(small_map(), campaign_config(), seed=1)

    def result(self):
        return recognize_deposits(self.bundle, self.catalog)['reconstructed_map']

    def test_reconstruction_is_spatial_and_independent(self):
        model = self.result()
        d = model['dimensions']
        self.assertEqual(model['data_kind'], 'reconstructed_geological_map')
        self.assertEqual(d['width_m'], 20)
        self.assertEqual(d['height_m'], 10)
        self.assertEqual(model['grid_order'], 'z_y_x')
        self.assertEqual(len(model['lithology']), d['width_cells'] * d['height_cells'] * d['depth_cells'])
        self.assertEqual(len(model['lithology']), len(model['lithology_support']))
        self.assertGreater(model['summary']['observed_lithology_cells'], 0)
        self.assertGreater(model['summary']['interpolated_lithology_cells'], 0)
        self.assertGreater(model['summary']['observed_mineral_cells'], 0)
        self.assertEqual(model['summary']['interpolated_mineral_cells'], 0)
        self.assertNotIn('SECRET-DEPOSIT', json.dumps(model))
        self.assertEqual(model, self.result())

    def test_single_hole_without_compatible_geology_does_not_extrapolate_minerals(self):
        self.assertTrue(all(z['sites'] == ['BH-001'] for z in self.result()['mineral_zones']))
        self.assertTrue(all(status == 2 for z in self.result()['mineral_zones'] for _, status in z['cells']))

    def test_supported_single_site_forecasts_but_keeps_evidence_separate(self):
        self.bundle['campaign'].update(width_m=200, height_m=100)
        first, second = self.bundle['tables']['borehole_collars']
        first.update(x_m=55, y_m=50)
        second.update(x_m=105, y_m=50)
        copper = next(r for r in self.catalog['minerals'] if r['id']=='copper')
        copper['geological_model']['host_rock_ids'] = ['a']
        for row in self.bundle['tables']['borehole_assays']:
            row['result_qualifier'] = None
            row['result_value'] = .6 if row['hole_id']=='BH-001' and row['from_m']<10 else 0.
        model = self.result()
        self.assertEqual(len(model['mineral_zones']), 1)
        zone = model['mineral_zones'][0]
        self.assertEqual(zone['sites'], ['BH-001'])
        self.assertGreater(zone['forecast_cell_count'], 0)
        self.assertEqual(zone['interpolated_cell_count'], 0)
        self.assertEqual(zone['observed_cell_count'], 1)
        self.assertEqual({status for _,status in zone['cells']}, {2,3})
        self.assertEqual(zone['forecast_models'][0]['geometry'], 'stockwork')
        self.assertEqual(model['summary']['forecast_mineral_cells'], zone['forecast_cell_count'])
        resource = zone['resources']
        self.assertGreater(resource['forecast_cells_volume_m3'], 0)
        self.assertAlmostEqual(resource['volume_m3'], resource['observed_cells_volume_m3'] +
                               resource['interpolated_cells_volume_m3'] + resource['forecast_cells_volume_m3'])
        self.assertEqual(model['mineral_deposit_estimates'][0]['resources']['forecast_cells_volume_m3'],
                         resource['forecast_cells_volume_m3'])
        self.assertEqual(self.result(), model)

    def test_forecast_geometry_and_constraints(self):
        grid = Grid(200, 200, 0, -100, 20, 20, 10)
        seed = grid.flat(10, 10, 4)
        target = {'target_id':'T', 'from_m':40., 'to_m':80., 'threshold':.1,
                  'supporting_signals':['host_rock','adjacent_positive_samples'], 'geology':{},
                  'center_xyz_m':[105,105,45]}
        anchors = [(seed, grid.center(seed), .6)]
        rocks, support = [1]*grid.size, [1]*grid.size
        rule = {'geological_model':{'geometry':'thin_seam','host_rock_ids':['a']}}
        def forecast(negative=(), by_slice=None):
            return forecast_extensions(grid,target,rule,anchors,rocks,support,{'a':1},set(negative),
                                       by_slice or {},100)[0]
        lens = forecast()
        self.assertGreater(len(lens), 0)
        self.assertEqual({grid.axes(i)[2] for i in lens}, {4})
        self.assertTrue(all(.1 <= grade <= .6 for grade in lens.values()))
        rule['geological_model']['geometry'] = 'vertical_pipe'
        pipe = forecast()
        self.assertGreater(len({grid.axes(i)[2] for i in pipe}), 1)
        self.assertLess(max(abs(grid.axes(i)[0]-10) for i in pipe),
                        max(abs(grid.axes(i)[0]-10) for i in lens))
        blocked = grid.flat(11,10,4)
        self.assertIn(blocked, pipe)
        self.assertNotIn(blocked, forecast([blocked], {4:[grid.center(blocked)]}))
        # An adjacent strongly negative observation also prevents further expansion.
        self.assertNotIn(grid.flat(12,10,4), forecast([blocked], {4:[grid.center(blocked)]}))
        rocks[blocked] = 0
        self.assertNotIn(blocked, forecast())
        rocks[blocked] = 1
        support[blocked] = -1
        self.assertNotIn(blocked, forecast())
        support[blocked] = 1
        # A ring of unsuited rocks leaves no connected path from the positive seed.
        for i in grid.neighbors(seed):
            rocks[i] = 0
        self.assertEqual(forecast(), {})

    def test_measured_steep_fault_controls_orientation(self):
        grid = Grid(200, 200, 0, -100, 20, 20, 10)
        seed = grid.flat(10,10,4)
        target = {'target_id':'T', 'from_m':20., 'to_m':65., 'threshold':.1,
                  'supporting_signals':['host_rock','observed_fault','steep_fault'],
                  'geology':{'fault_observations':[{'strike_deg':0,'dip_deg':90,'dip_direction_deg':90}]},
                  'center_xyz_m':[105,105,45]}
        rule = {'geological_model':{'geometry':'steep_vein','host_rock_ids':['a']}}
        def forecast():
            cells, meta = forecast_extensions(grid,target,rule,[(seed,grid.center(seed),.6)],
                [1]*grid.size,[1]*grid.size,{'a':1},set(),{},100)
            self.assertTrue(meta['fault_oriented'])
            return [grid.axes(i) for i in cells]
        north = forecast()
        self.assertGreater(max(abs(y-10) for x,y,z in north),max(abs(x-10) for x,y,z in north))
        target['geology']['fault_observations'][0].update(strike_deg=90,dip_direction_deg=180)
        east = forecast()
        self.assertGreater(max(abs(x-10) for x,y,z in east),max(abs(y-10) for x,y,z in east))

    def test_adaptive_shape_expands_supported_thin_layer_without_crossing_negatives(self):
        grid = Grid(400,400,0,-100,40,40,10)
        seed = grid.flat(20,20,4)
        target = {'target_id':'T', 'from_m':40., 'to_m':50., 'threshold':.1,
                  'supporting_signals':['host_rock','adjacent_positive_samples'],
                  'geology':{},'center_xyz_m':[205,205,45]}
        rule = {'geological_model':{'geometry':'thin_seam','host_rock_ids':['a']}}
        blocked = grid.flat(21,20,4)
        args = (grid,target,rule,[(seed,grid.center(seed),.6)], [1]*grid.size,[1]*grid.size,
                {'a':1},{blocked},{4:[grid.center(blocked)]},150)
        legacy,_ = forecast_extensions(*args)
        adaptive,details = forecast_extensions(*args,adaptive=True)
        self.assertGreater(len(adaptive),len(legacy))
        self.assertEqual({grid.axes(i)[2] for i in adaptive},{4})
        self.assertNotIn(blocked,adaptive)
        self.assertTrue(details['adaptive_geometry'])

    def test_adjacent_positive_independent_holes_form_one_zone(self):
        rows = self.bundle['tables']['borehole_assays']
        for row in rows:
            row['result_qualifier'] = None
            row['result_value'] = 0.6 if row['from_m'] < 10 else 0.
        model = self.result()
        self.assertEqual(len(model['mineral_zones']), 1)
        zone = model['mineral_zones'][0]
        self.assertEqual(zone['sites'], ['BH-001', 'BH-002'])
        self.assertGreater(zone['interpolated_cell_count'], 0)
        self.assertEqual(zone['sample_count'], 4)
        self.assertEqual(zone['peak_measured_grade'], 0.6)
        estimate = model['mineral_deposit_estimates'][0]
        self.assertEqual(estimate['estimated_deposit_count'], 1)
        self.assertEqual(estimate['multi_site_zone_count'], 1)
        self.assertEqual(estimate['single_site_zone_count'], 0)
        self.assertEqual(estimate['zone_ids'], [zone['zone_id']])

    def test_adaptive_interpolation_bridges_only_supported_sites(self):
        config = campaign_config()
        config['drilling']['holes'] += [
            {'hole_id':'BH-003','x_m':5,'y_m':5},
            {'hole_id':'BH-004','x_m':15,'y_m':5},
        ]
        bundle = generate_observations(small_map(), config, seed=1)
        bundle['campaign'].update(width_m=400, height_m=400)
        holes = bundle['tables']['borehole_collars']
        for hole, (x,y) in zip(holes, [(75,100),(225,100),(75,300),(225,300)]):
            hole.update(x_m=x,y_m=y)
        for row in bundle['tables']['borehole_assays']:
            row.update(result_qualifier=None, result_value=.6 if row['hole_id'] in ('BH-001','BH-002') and row['from_m']<10 else 0.)
        settings = load_settings()
        settings.update(adaptive_interpolation=False, adaptive_forecast=False, boundary_reconstruction=False)
        legacy = recognize_deposits(bundle, self.catalog, assessment_settings=settings)['reconstructed_map']
        settings['adaptive_interpolation'] = True
        adaptive = recognize_deposits(bundle, self.catalog, assessment_settings=settings)['reconstructed_map']
        self.assertGreater(adaptive['summary']['interpolated_mineral_cells'], legacy['summary']['interpolated_mineral_cells'])
        self.assertEqual(adaptive['summary']['observed_mineral_cells'], legacy['summary']['observed_mineral_cells'])
        self.assertEqual(adaptive['summary']['mineral_zone_count'], 1)
        # An actual barren path between the two positive sites obstructs interpolation.
        holes[2].update(x_m=150,y_m=100)
        blocked = recognize_deposits(bundle, self.catalog, assessment_settings=settings)['reconstructed_map']
        dims = blocked['dimensions']
        grid = Grid(dims['width_m'],dims['height_m'],dims['top_elevation_m'],dims['bottom_elevation_m'],
                    dims['width_cells'],dims['height_cells'],dims['depth_cells'])
        negative = grid.index(150,100,5)
        self.assertIsNotNone(negative)
        self.assertNotIn(negative, {i for zone in blocked['mineral_zones'] for i,_ in zone['cells']})

    def test_boundary_refinement_is_used_by_recognizer_and_preserves_measurements(self):
        config = campaign_config()
        config['drilling']['holes'] += [
            {'hole_id':f'BH-{i:03d}','x_m':5+i,'y_m':5} for i in range(3,7)
        ]
        bundle = generate_observations(small_map(),config,seed=1)
        bundle['campaign'].update(width_m=250,height_m=250)
        for hole,(x,y) in zip(bundle['tables']['borehole_collars'],
                              [(87.5,137.5),(162.5,137.5),(12.5,137.5),(237.5,137.5),(137.5,12.5),(137.5,237.5)]):
            hole.update(x_m=x,y_m=y)
        for row in bundle['tables']['borehole_assays']:
            row.update(result_qualifier=None,result_value=.6 if row['hole_id'] in ('BH-001','BH-002') and row['from_m']<10 else 0.)
        settings=load_settings()
        settings['boundary_reconstruction']=False
        old=recognize_deposits(bundle,self.catalog,assessment_settings=settings)['reconstructed_map']
        settings['boundary_reconstruction']=True
        new=recognize_deposits(bundle,self.catalog,assessment_settings=settings)['reconstructed_map']
        measured=lambda m:{i for z in m['mineral_zones'] for i,status in z['cells'] if status==2}
        self.assertEqual(measured(old),measured(new))
        self.assertGreater(new['parameters']['boundary_diagnostics_by_mineral']['copper']['contour_supported_cells'],0)
        self.assertTrue(any(z['boundary_model']['contour_supported_cell_count']>0 for z in new['mineral_zones']))
        for zone in new['mineral_zones']:
            self.assertTrue(zone['boundary_model']['estimated_not_measured'])
            self.assertLessEqual(zone['boundary_model']['surface_cell_count'],len(zone['cells']))
            self.assertEqual(len(zone['resources']['block_estimates']),len(zone['cells']))
        self.assertEqual(new,recognize_deposits(bundle,self.catalog,assessment_settings=settings)['reconstructed_map'])

    def test_deposit_count_groups_disconnected_zones_by_mineral(self):
        # Move the second observation far enough away that interpolation cannot link
        # the copper intersections. Include a separate iron finding as well.
        self.bundle['campaign']['width_m'] = 200
        self.bundle['tables']['borehole_collars'][1]['x_m'] = 185
        for row in self.bundle['tables']['borehole_assays']:
            row['result_qualifier'] = None
            row['result_value'] = 0.6 if row['from_m'] < 10 else 0.
            if row['hole_id'] == 'BH-001' and row['from_m'] == 15:
                row.update(analyte='Fe', unit='% Fe', result_value=30.)
        model = self.result()
        estimates = {e['mineral_id']: e for e in model['mineral_deposit_estimates']}
        self.assertEqual(estimates['copper']['estimated_deposit_count'], 2)
        self.assertEqual(estimates['copper']['single_site_zone_count'], 2)
        self.assertEqual(estimates['copper']['multi_site_zone_count'], 0)
        self.assertEqual(estimates['iron']['estimated_deposit_count'], 1)
        self.assertEqual(model['summary']['estimated_deposit_count'], 3)
        self.assertEqual(model['summary']['mineral_types'], 2)
        self.assertAlmostEqual(estimates['copper']['resources']['volume_m3'],
                               sum(z['resources']['volume_m3'] for z in model['mineral_zones'] if z['mineral_id'] == 'copper'))
        self.assertAlmostEqual(estimates['copper']['resources']['ore_mass_t'],
                               sum(z['resources']['ore_mass_t'] for z in model['mineral_zones'] if z['mineral_id'] == 'copper'))
        self.assertEqual(
            {zone_id for e in estimates.values() for zone_id in e['zone_ids']},
            {zone['zone_id'] for zone in model['mineral_zones']},
        )

    def test_resource_estimate_uses_block_volume_core_density_and_mean_grade(self):
        for row in self.bundle['tables']['borehole_assays']:
            row['result_qualifier'] = None
            row['result_value'] = 0.6 if row['from_m'] < 10 else 0.
        for row in self.bundle['tables']['downhole_properties']:
            row['density_g_cm3'] = 2.5 if row['from_m'] < 10 else 10.
        model = self.result()
        zone = model['mineral_zones'][0]
        estimate = zone['resources']
        dims = model['dimensions']
        cell_volume = dims['cell_size_x_m'] * dims['cell_size_y_m'] * dims['depth_step_m']
        expected_volume = len(zone['cells']) * cell_volume
        self.assertAlmostEqual(estimate['block_volume_m3'], expected_volume)
        self.assertAlmostEqual(estimate['full_block_reference']['volume_m3'], expected_volume)
        self.assertLess(estimate['volume_m3'],expected_volume)
        self.assertAlmostEqual(estimate['observed_cells_volume_m3'] + estimate['interpolated_cells_volume_m3'], estimate['volume_m3'])
        self.assertAlmostEqual(estimate['density_t_m3'], 2.5)
        self.assertAlmostEqual(estimate['ore_mass_t'], estimate['volume_m3'] * 2.5)
        self.assertAlmostEqual(estimate['average_grade'], 0.6)
        self.assertAlmostEqual(estimate['component_mass_t'], estimate['volume_m3'] * 2.5 * 0.006)
        self.assertEqual(estimate['density_source'], 'mixed_local')
        self.assertIn('measured_core',estimate['density_source_counts'])
        self.assertIn('interpolated_core',estimate['density_source_counts'])
        totals = model['mineral_deposit_estimates'][0]['resources']
        self.assertAlmostEqual(totals['component_mass_t'], estimate['component_mass_t'])
        self.assertEqual(totals['zones_without_density'], 0)

    def test_missing_core_density_uses_catalog_or_leaves_mass_unknown(self):
        # Failed density measurements must not be used to estimate ore tonnage.
        for row in self.bundle['tables']['downhole_properties']:
            row['qc_flag'] = 'fail'
            row['density_g_cm3'] = 99.
        model = self.result()
        zone = model['mineral_zones'][0]['resources']
        self.assertGreater(zone['volume_m3'], 0)
        self.assertIsNone(zone['ore_mass_t'])
        self.assertIsNone(zone['component_mass_t'])
        self.assertEqual(zone['density_source'], 'unavailable')
        catalog = {'rocks': [
            {'id': 'a', 'density_g_cm3': [2., 4.]},
            {'id': 'b', 'density_g_cm3': [2., 4.]}
        ]}
        model = recognize_deposits(self.bundle, self.catalog, rock_catalog=catalog)['reconstructed_map']
        zone = model['mineral_zones'][0]['resources']
        self.assertEqual(zone['density_source'], 'rock_catalog')
        self.assertAlmostEqual(zone['ore_mass_t'], zone['volume_m3'] * 3.)

    def test_grade_mass_units_and_unknown_aggregate_mass(self):
        self.assertAlmostEqual(grade_mass_fraction(5., '% Cu'), 0.05)
        self.assertAlmostEqual(grade_mass_fraction(5., 'g/t Au'), 0.000005)
        self.assertAlmostEqual(grade_mass_fraction(5., 'ct/t'), 0.000001)
        self.assertIsNone(grade_mass_fraction(5., 'unknown'))
        self.assertIsNone(grade_mass_fraction(120., '% Cu'))
        # A total must not imply that an unquantified zone has zero mass.
        known = {'volume_m3': 100., 'observed_cells_volume_m3': 40.,
                 'interpolated_cells_volume_m3': 60., 'density_t_m3': 2.,
                 'ore_mass_t': 200., 'average_grade': 1., 'grade_unit': '% Cu',
                 'component_mass_t': 2.}
        unknown = {**known, 'density_t_m3': None, 'ore_mass_t': None, 'component_mass_t': None}
        total = summarize_resources([known, unknown])
        self.assertEqual(total['volume_m3'], 200.)
        self.assertIsNone(total['ore_mass_t'])
        self.assertIsNone(total['component_mass_t'])
        self.assertEqual(total['zones_without_density'], 1)

    def test_failed_and_censored_assays_never_create_positive_cells(self):
        rows = self.bundle['tables']['borehole_assays']
        for row in rows:
            row['result_value'] = 1.
            row['result_qualifier'] = 'lt'
        self.bundle['tables']['quality_control'] = [{
            'qc_type':'duplicate', 'qc_flag':'fail', 'parent_sample_id':rows[0]['sample_id'],
            'analyte':'Cu', 'unit':'% Cu'
        }]
        rows[0]['result_qualifier'] = None
        self.assertEqual(self.result()['mineral_zones'], [])

    def test_borehole_elevation_controls_grid_position(self):
        self.bundle['tables']['borehole_collars'][0]['collar_elevation_m'] = 50
        model = self.result()
        self.assertEqual(model['dimensions']['top_elevation_m'], 50)
        self.assertTrue(all(z['bounds_m']['elevation'][0] >= 30 for z in model['mineral_zones']))

    def test_empty_campaign_marks_cells_unknown(self):
        for table in self.bundle['tables']:
            self.bundle['tables'][table] = []
        model = self.result()
        self.assertEqual(model['summary']['unknown_cells'], model['summary']['cell_count'])
        self.assertEqual(model['mineral_zones'], [])
        self.assertEqual(model['mineral_deposit_estimates'], [])
        self.assertEqual(model['summary']['estimated_deposit_count'], 0)
        self.assertTrue(all(v is None for v in model['surface_elevation_m']))
        self.assertTrue(all(v is None for v in model['geophysical_fields']['magnetic']['values']))

    def test_outcrops_and_geophysics_are_used_without_becoming_ore(self):
        for table in self.bundle['tables']:
            self.bundle['tables'][table] = []
        self.bundle['tables']['outcrop_observations'] = [{
            'observation_id':'O-1','x_m':5,'y_m':5,'surface_elevation_m':0,
            'observed_rock_id':'a','observed_rock_name':'Песчаник'
        }]
        self.bundle['tables']['magnetic_observations'] = [{
            'observation_id':'M-1','x_m':5,'y_m':5,'surface_elevation_m':0,
            'magnetic_anomaly_nt':20,'magnetic_sigma_nt':1
        }]
        model = self.result()
        self.assertEqual(model['summary']['observed_lithology_cells'], 1)
        self.assertIn(20, model['geophysical_fields']['magnetic']['values'])
        self.assertEqual(model['mineral_zones'], [])


if __name__ == '__main__':
    unittest.main()
