"""Compare trench placements on paired synthetic maps and surface surveys."""

from __future__ import annotations

import argparse
from collections import defaultdict
from copy import deepcopy
import json
import math
from pathlib import Path
from statistics import mean
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from geo_map import generate_map, generate_observations, load_config, load_observation_config
from geo_map.evaluation.miss_diagnostics import _union
from geo_map.observations.observation_models import _path_parts
from geo_map.observations.observations import generate_preliminary_observations
from geo_map.observations.observation_tools import TruthSampler


VARIANTS = (("grid", 3), ("adaptive", 3), ("adaptive", 4), ("grid", 5), ("adaptive", 5), ("adaptive", 6))


def shallow_intervals(cell, from_m, to_m):
    elevation = cell.get("surface_elevation_m", 0.)
    return (row for row in cell["mineralization"]
            if min(row["to_depth_m"], to_m - elevation) > max(row["from_depth_m"], from_m - elevation))


def score_trenches(sampler, tables, settings, catalog):
    """Use truth only here, after the simulated observations are complete."""
    thresholds = {(row["mineral"], row["grade"]["unit"]): row["grade"]["display_threshold"]
                  for row in catalog["minerals"]}
    measured = defaultdict(list)
    for row in tables["trench_samples"]:
        measured[row["trench_id"], (row["analyte"], row["unit"])].append(row)
    hit, detected = set(), set()
    crossings, bracketed, errors = 0, 0, []
    for trench in tables["trenches"]:
        length, depth = trench["surveyed_length_m"], trench["depth_m"]
        start_depth = max(0., depth - settings["sampling_height_m"])
        intervals = defaultdict(list)
        for start, end, x, y in _path_parts(trench, 0., length, sampler.dimensions["cell_size_m"]):
            for ore in shallow_intervals(sampler.column(x, y), start_depth, depth):
                intervals[ore["deposit_id"], (ore["mineral"], ore["grade_unit"])].append((start, end))
        for (deposit, analyte), sections in intervals.items():
            hit.add(deposit)
            rows = measured[trench["trench_id"], analyte]
            threshold = thresholds[analyte]
            quantified = [row for row in rows if row["result_qualifier"] in (None, "", "eq")]
            positive = _union((row["from_m"], row["to_m"]) for row in quantified if row["result_value"] >= threshold)
            # A below-detection sample bounds a positive interval only if its limit is low enough.
            negative = [(row["from_m"], row["to_m"]) for row in rows
                        if row["result_qualifier"] == "lt" and row["detection_limit"] <= threshold
                        or row["result_qualifier"] in (None, "", "eq") and row["result_value"] < threshold]
            for a, b in _union(sections):
                matches = [(u, v) for u, v in positive if min(b, v) > max(a, u)]
                if matches:
                    detected.add(deposit)
                if a <= 1e-7 or b >= length - 1e-7:
                    continue
                crossings += 1
                bounded = [(u, v) for u, v in matches if any(abs(q - u) <= 1e-7 for _, q in negative)
                           and any(abs(p - v) <= 1e-7 for p, _ in negative)]
                if bounded:
                    u, v = max(bounded, key=lambda span: min(b, span[1]) - max(a, span[0]))
                    bracketed += 1
                    errors.extend((abs(a - u), abs(b - v)))
    return {"total_length_m": round(sum(trench["surveyed_length_m"] for trench in tables["trenches"]), 6),
            "hit": sorted(hit), "detected": sorted(detected), "true_crossings_with_two_edges": crossings,
            "crossings_bounded_by_assays": bracketed, "boundary_errors_m": errors}


def run_case(truth, catalog, settings, observation_seed):
    options = deepcopy(settings)
    # Keep the location of assays known exactly for the boundary-error metric.
    # Survey, laboratory and missing-sample noise remain enabled.
    options["trenches"]["position_sigma_m"] = 0.
    # The independent drilling plan cannot affect placement or primary trench assays.
    options["drilling"].update(layout="grid", hole_count=1, orientations=[{"azimuth_deg": 0, "dip_deg": -90}])
    options["downhole_gamma"]["enabled"] = False
    options["downhole_magnetic"]["enabled"] = False
    prelim = generate_preliminary_observations(truth, options, observation_seed)
    sampler = TruthSampler(truth)
    depth = options["trenches"]["depth_m"]
    height = options["trenches"]["sampling_height_m"]
    reachable = {row["deposit_id"] for cell in sampler.cells.values()
                 for row in shallow_intervals(cell, max(0., depth - height), depth)}
    scores = {}
    for layout, count in VARIANTS:
        options["trenches"].update(layout=layout, trench_count=count)
        obs = generate_observations(truth, options, seed=observation_seed, mineral_catalog=catalog,
                                    preliminary_tables=prelim["tables"], preliminary_grid=prelim.get("surface_grid"))
        score = score_trenches(sampler, obs["tables"], options["trenches"], catalog)
        score["placements"] = obs["plan"]["methods"]["trenches"].get("placements", {})
        scores[f"{layout}_{count}"] = score
    for count in (3, 5):
        regular_length = scores[f"grid_{count}"]["total_length_m"]
        adaptive_length = scores[f"adaptive_{count}"]["total_length_m"]
        if not math.isclose(regular_length, adaptive_length, abs_tol=1e-6):
            raise ValueError(f"В сравниваемых планах из {count} траншей различается суммарная длина")
    return {"map_seed": truth["seed"], "observation_seed": observation_seed,
            "reachable": sorted(reachable), "variants": scores}


def summarize(runs):
    result = {}
    for layout, count in VARIANTS:
        key = f"{layout}_{count}"
        rows = [run["variants"][key] for run in runs]
        errors = [value for row in rows for value in row["boundary_errors_m"]]
        result[key] = {"hit": sum(len(row["hit"]) for row in rows),
                       "detected": sum(len(row["detected"]) for row in rows),
                       "true_crossings_with_two_edges": sum(row["true_crossings_with_two_edges"] for row in rows),
                       "crossings_bounded_by_assays": sum(row["crossings_bounded_by_assays"] for row in rows),
                       "mean_absolute_boundary_error_m": mean(errors) if errors else None}
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=int, default=64)
    parser.add_argument("--map-seed", type=int, default=401)
    parser.add_argument("--observation-seed", type=int, default=1401)
    parser.add_argument("--output", type=Path, default=ROOT / "output/evaluation/trench_comparison.json")
    args = parser.parse_args()
    if args.runs < 1:
        parser.error("--runs должен быть положительным")
    config = ROOT / "config"
    generation = load_config(config / "generation.json", config / "rocks.json", config / "minerals.json")
    settings = load_observation_config(config / "observations.json")
    catalog = json.loads((config / "minerals.json").read_text(encoding="utf-8"))
    runs = []
    for index in range(args.runs):
        truth = generate_map(generation, seed=args.map_seed + index)
        run = run_case(truth, catalog, settings, args.observation_seed + index)
        runs.append(run)
        print(f"{index + 1}/{args.runs}, seed={truth['seed']}, доступно залежей: {len(run['reachable'])}", flush=True)
    report = {"reachable": sum(len(run["reachable"]) for run in runs), "summary": summarize(runs), "runs": runs}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({key: value for key, value in report.items() if key != "runs"}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
