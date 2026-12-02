from __future__ import annotations

import io
import json
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from test_observations import campaign_config, small_map
from geo_map.observations.observations import (PRELIMINARY_TABLES, generate_observations,
                                  generate_preliminary_observations, save_preliminary_observations,
                                  save_observations)
from geo_map.web.workspace_server import expedition_input, serve_workspace
from geo_map.observations.surface_grid import analysis_tables, iter_grid_rows, surface_grid_public, surface_reading_page


class WorkspaceStagesTests(unittest.TestCase):
    def setUp(self):
        self.truth = small_map()
        self.config = campaign_config()
        self.config["terrain_survey"] = {"enabled": True, "point_count": 2}
        self.config["outcrops"] = {"enabled": True, "point_count": 2}

    def test_preliminary_stage_does_not_plan_or_generate_drilling(self):
        with (patch("geo_map.observations.observations._plan_holes") as plan,
              patch("geo_map.observations.observations.extend_campaign") as fieldwork):
            preliminary = generate_preliminary_observations(self.truth, self.config, seed=42)
        plan.assert_not_called()
        fieldwork.assert_not_called()
        self.assertEqual(preliminary["stage"], "preliminary")
        self.assertEqual(len(preliminary["tables"]["terrain_observations"]), 2)
        self.assertTrue(all(not rows for name, rows in preliminary["tables"].items() if name not in PRELIMINARY_TABLES))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            saved = save_preliminary_observations(preliminary, root)
            self.assertEqual(json.loads(saved.read_text()), preliminary)
            self.assertTrue((root / "tables/terrain/terrain_observations.csv").exists())
            self.assertTrue((root / "objects/terrain/TER-0001.json").exists())
            self.assertFalse((root / "tables/boreholes").exists())
            self.assertFalse((root / "objects/vertical_boreholes").exists())
            self.assertFalse((root / "sources").exists())
            self.assertFalse((root / "borehole_sources.json").exists())

    def test_fieldwork_uses_exact_preliminary_records_without_resampling(self):
        preliminary = generate_preliminary_observations(self.truth, self.config, seed=42)
        expected = generate_observations(self.truth, self.config, seed=42)
        with patch("geo_map.observations.observations.survey_preliminary", side_effect=AssertionError("Repeated survey")):
            actual = generate_observations(self.truth, self.config, seed=42, preliminary_tables=preliminary["tables"])
        self.assertEqual(expected, actual)
        self.assertGreater(actual["summary"]["hole_count"], 0)

    def test_dense_metres_are_saved_and_reused_with_bounded_summaries(self):
        self.config["surface_grid_spacing_m"] = 1
        self.config["geophysical_survey"] = {"enabled": True, "point_count": 2}
        self.truth["geophysics"] = {}
        for i, cell in enumerate(self.truth["cells"]):
            cell["geophysical_fields"] = {"magnetic_anomaly_nt": i * 10, "gamma_count_rate_cps": i * 10}

        preliminary = generate_preliminary_observations(self.truth, self.config, seed=42)
        grid = preliminary["surface_grid"]
        self.assertEqual(grid["point_count"], 200)
        channels = ("gamma_observations", "magnetic_observations", "terrain_observations")
        raw = list(iter_grid_rows(grid, channels))
        self.assertEqual(raw[9], (9.5, .5, 4.5, 4.5, 0.))
        self.assertEqual(raw[10], (10.5, .5, 5.5, 5.5, 0.))
        self.assertEqual(raw[-1][:2], (19.5, 9.5))
        page = surface_reading_page(grid, "gamma_observations", 8, 5)
        self.assertEqual(
            [(row["x_m"], row["y_m"], row["gamma_count_rate_cps"]) for row in page["rows"]],
            [row[:3] for row in raw[8:13]],
        )
        rows = preliminary["tables"]["gamma_observations"]
        self.assertEqual([row["gamma_count_rate_cps"] for row in rows], [1.25, 8.75])
        self.assertEqual(grid["analysis_tables"]["gamma_observations"][0]["gamma_count_rate_cps"], 5.)
        manual = {**rows[0], "observation_id": "MANUAL-GAM"}
        combined = analysis_tables({**preliminary["tables"], "gamma_observations": [*rows, manual]}, grid)
        self.assertEqual([row["observation_id"] for row in combined["gamma_observations"]], ["GAM-A0001", "MANUAL-GAM"])

        with patch("geo_map.observations.observations.survey_preliminary", side_effect=AssertionError("Repeated survey")):
            final = generate_observations(self.truth, self.config, seed=42, preliminary_tables=preliminary["tables"],
                                          preliminary_grid=grid)
        self.assertEqual(final["surface_grid"], grid)
        self.assertNotIn("values", surface_grid_public(final)["surface_grid"]["channels"]["gamma_observations"])
        with tempfile.TemporaryDirectory() as directory:
            path = save_preliminary_observations(preliminary, directory)
            self.assertEqual(json.loads(path.read_text())["surface_grid"], grid)

    def test_manual_preliminary_records_are_preserved_and_validated(self):
        preliminary = generate_preliminary_observations(self.truth, self.config, seed=42)
        payload = {name: deepcopy(preliminary["tables"][name]) for name in PRELIMINARY_TABLES}
        row = {**payload["terrain_observations"][0], "observation_id": "MANUAL-01", "surface_elevation_m": 5}
        payload["terrain_observations"].append(row)
        tables = expedition_input(self.truth, self.config, preliminary, payload)
        self.assertEqual(tables["terrain_observations"][-1], row)
        full = generate_observations(self.truth, self.config, seed=42, preliminary_tables=tables)
        self.assertIn(row, full["tables"]["terrain_observations"])
        manual_only = {name: [] for name in PRELIMINARY_TABLES}
        manual_only["terrain_observations"] = [row]
        self.assertEqual(expedition_input(self.truth, self.config, None, manual_only), manual_only)
        for invalid in ({**row, "campaign_id": "OTHER"}, {**row, "observation_id": "TER-0001"}, {**row, "x_m": -100}):
            bad = deepcopy(payload)
            bad["terrain_observations"][-1] = invalid
            with self.assertRaises(ValueError):
                expedition_input(self.truth, self.config, preliminary, bad)
        with self.assertRaises(ValueError):
            expedition_input(self.truth, self.config, None, None)

    def test_server_waits_for_each_button_and_does_not_repeat_stages(self):
        calls = []
        self.config["surface_grid_spacing_m"] = 1
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            output = root / "observations"

            def preliminary():
                calls.append("preliminary")
                result = generate_preliminary_observations(self.truth, self.config, seed=42)
                save_preliminary_observations(result, output)
                return result

            def expedition(tables, *, preliminary_grid):
                calls.append("expedition")
                result = generate_observations(self.truth, self.config, seed=42, preliminary_tables=tables,
                                               preliminary_grid=preliminary_grid)
                save_observations(result, output)
                return result

            def recognize(bundle):
                calls.append("recognition")
                self.assertEqual(bundle, json.loads((output / "observations.json").read_text()))
                return {"reconstructed_map": {"test": True}}

            def viewer(_data, path, **kwargs):
                path.write_text(json.dumps(kwargs))
                return path

            test = self

            class FakeServer:
                def __init__(self, _address, handler):
                    self.handler = handler
                    self.server_port = 9999

                def __enter__(self):
                    return self

                def __exit__(self, *_args):
                    pass

                def request(self, method, path, payload=None):
                    body = json.dumps(payload).encode() if payload is not None else b""
                    handler = object.__new__(self.handler)
                    handler.path = path
                    handler.headers = {"Content-Length": str(len(body))}
                    handler.rfile = io.BytesIO(body)
                    handler.wfile = io.BytesIO()
                    result = []
                    handler.send_bytes = lambda *args: result.append(args)
                    handler.send_error = lambda code: result.append((code,))
                    handler.send_response = lambda status: result.append((status, handler.wfile))
                    handler.send_header = lambda *args: None
                    handler.end_headers = lambda: None
                    getattr(handler, "do_" + method)()
                    if method == "GET" and path == "/":
                        return result[0][0], handler.wfile.getvalue()
                    return result[0]

                def serve_forever(self):
                    initial = json.loads(self.request("GET", "/")[1])
                    test.assertEqual(calls, [])
                    test.assertFalse(output.exists())
                    collect_url, expedition_url = initial["collect_endpoint"], initial["expedition_endpoint"]
                    recognition_url = initial["recognition_endpoint"]
                    test.assertEqual(self.request("POST", expedition_url)[0], 400)
                    test.assertEqual(self.request("POST", recognition_url)[0], 400)
                    test.assertEqual(calls, [])
                    test.assertEqual(self.request("POST", collect_url)[0], 200)
                    test.assertEqual(self.request("POST", collect_url)[0], 200)
                    middle = json.loads(self.request("GET", "/")[1])
                    test.assertEqual(calls, ["preliminary"])
                    test.assertTrue(middle["preliminary_collected"])
                    test.assertFalse(middle["expedition_collected"])
                    test.assertFalse((output / "tables/boreholes").exists())
                    test.assertFalse((root / "recognition.json").exists())
                    status, archive = self.request("GET", "/observations/observations.json")
                    test.assertEqual(status, 200)
                    grid = json.loads(archive.getvalue())["surface_grid"]
                    test.assertEqual(grid["point_count"], 200)
                    readings_url = middle["surface_endpoint"] + "?table=terrain_observations"
                    status, payload, _ = self.request("GET", readings_url + "&start=199&count=50")
                    test.assertEqual(status, 200)
                    test.assertEqual(json.loads(payload)["rows"], [
                        {"observation_id": "MET-200", "x_m": 19.5, "y_m": 9.5, "surface_elevation_m": 0.},
                    ])
                    test.assertEqual(self.request("GET", readings_url + "&start=200&count=50")[0], 400)
                    test.assertEqual(self.request("POST", recognition_url)[0], 400)
                    test.assertEqual(self.request("POST", expedition_url)[0], 200)
                    test.assertEqual(self.request("POST", expedition_url)[0], 200)
                    test.assertEqual(calls, ["preliminary", "expedition"])
                    page = json.loads(self.request("GET", "/")[1])
                    test.assertTrue(page["expedition_collected"])
                    test.assertIsNone(page["recognition"])
                    test.assertEqual(page["observations"]["surface_grid"], grid)
                    test.assertTrue((output / "tables/boreholes/borehole_collars.csv").exists())
                    test.assertFalse((root / "recognition.json").exists())
                    test.assertEqual(self.request("POST", recognition_url, {"forged": True})[0], 400)
                    test.assertEqual(self.request("POST", recognition_url)[0], 200)
                    test.assertEqual(self.request("POST", recognition_url)[0], 200)
                    test.assertEqual(calls, ["preliminary", "expedition", "recognition"])
                    page = json.loads(self.request("GET", "/")[1])
                    test.assertEqual(page["recognition"], {"reconstructed_map": {"test": True}})

            with (patch("geo_map.web.workspace_server.ThreadingHTTPServer", FakeServer),
                  patch("geo_map.web.workspace_server.build_viewer", side_effect=viewer)):
                serve_workspace(self.truth, self.config, 42, preliminary, expedition, recognize,
                                open_browser=False, output_directory=root)


if __name__ == "__main__":
    unittest.main()
