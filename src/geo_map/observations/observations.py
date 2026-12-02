"""Vertical and inclined drilling campaigns sampled from the ground-truth model."""

from __future__ import annotations

import csv
import json
import math
import secrets
from copy import deepcopy
from datetime import date
from pathlib import Path
from typing import Any

from ..geology.boreholes import collar_bounds, direction, orientation, validate_trajectory
from ..paths import PROJECT_ROOT
from .core_resampling import boundary_intervals, planned_core_samples, resampling_settings, sample_intervals
from .downhole_gamma import DEFAULT_SETTINGS as GAMMA_LOG_DEFAULTS, DownholeGammaLogger, TABLE_FIELDS as GAMMA_LOG_FIELDS, validate_gamma_logging
from .downhole_magnetic import DEFAULT_SETTINGS as MAGNETIC_LOG_DEFAULTS, DownholeMagneticLogger, TABLE_FIELDS as MAGNETIC_LOG_FIELDS, validate_magnetic_logging
from .drilling_plan import DEFAULT_RANDOM_FRACTION, finish_at_bottom, target_boreholes, validate_or_repair_holes
from .geophysical_observations import GEOPHYSICAL_DIRECTORIES, GEOPHYSICAL_TABLES, LEGACY_GEOPHYSICAL_TABLE, line_geojson, point_geojson, split_legacy_geophysical_bundle
from .observation_tools import TruthSampler, _number, _rng, measure_grade
from .observation_models import EXTRA_TABLE_FIELDS, extend_campaign, survey_preliminary, survey_soil, validate_extensions
from .observation_objects import save_observation_objects
from .observation_sources import BOREHOLE_SOURCE_TABLES, describe_borehole_sources, make_borehole_source
from .soil_plan import supported_soil_anomalies
from .surface_grid import analysis_tables
from .surface_contacts import TABLE_NAME as CONTACT_TABLE


TABLE_FIELDS = {
    "borehole_collars": "campaign_id hole_id x_m y_m collar_elevation_m total_depth_m azimuth_deg dip_deg coordinate_system position_uncertainty_m drilling_method start_date end_date hole_status".split(),
    "borehole_lithology": "campaign_id hole_id interval_id from_m to_m observed_rock_id observed_rock_name description weathering alteration confidence observer logged_date".split(),
    "borehole_assays": "campaign_id sample_id hole_id from_m to_m analyte result_value result_qualifier unit detection_limit analysis_method laboratory certificate_id qc_type qc_flag".split(),
    "downhole_properties": "campaign_id hole_id measurement_id from_m to_m depth_m density_g_cm3 porosity_percent measurement_method density_error_g_cm3 porosity_error_percent qc_flag".split(),
    "downhole_gamma": GAMMA_LOG_FIELDS,
    "downhole_magnetic": MAGNETIC_LOG_FIELDS,
    "structural_observations": "campaign_id observation_id hole_id x_m y_m depth_m feature_type strike_deg dip_deg dip_direction_deg offset_estimate_m confidence observation_method notes".split(),
}
TABLE_FIELDS.update(EXTRA_TABLE_FIELDS)
PRELIMINARY_TABLES = (*GEOPHYSICAL_TABLES.values(), "terrain_observations", "outcrop_observations", CONTACT_TABLE)

SUMMARY_FOLDERS = {
    **dict.fromkeys(BOREHOLE_SOURCE_TABLES, "boreholes"),
    **dict.fromkeys(("trenches", "trench_intervals", "trench_samples", "trench_paths"), "trenches"),
    "surface_geochemistry": "surface_geochemistry",
    "outcrop_observations": "outcrops",
    CONTACT_TABLE: "outcrops",
    "terrain_observations": "terrain",
    **GEOPHYSICAL_DIRECTORIES,
    "quality_control": "quality_control",
}


def load_observation_config(path: str | Path) -> dict[str, Any]:
    with Path(path).open(encoding="utf-8") as stream:
        return json.load(stream)


def with_magnetic_log_schema(bundle: dict[str, Any]) -> dict[str, Any]:
    """Upgrade older observation bundles with an empty, importable log table."""
    if "downhole_magnetic" in bundle["table_fields"]:
        return bundle
    migrated = {**bundle, "schema_version": "1.9",
                "table_fields": {**bundle["table_fields"], "downhole_magnetic": list(MAGNETIC_LOG_FIELDS)},
                "tables": {**bundle["tables"], "downhole_magnetic": []},
                "summary": {**bundle["summary"], "magnetic_log_count": 0},
                "plan": {**bundle["plan"], "methods": {**bundle["plan"].get("methods", {}),
                                                        "downhole_magnetic": {"enabled": False}}}}
    migrated["borehole_sources"] = describe_borehole_sources(migrated)
    return migrated


def _validate_config(config: dict[str, Any], dimensions: dict[str, Any], surface=None) -> None:
    for key in ("campaign_id", "title", "date"):
        if not isinstance(config.get(key), str) or not config[key].strip():
            raise ValueError(f"Не заполнено поле экспедиции {key}")
    date.fromisoformat(config["date"])
    if not isinstance(config.get("ideal", False), bool):
        raise ValueError("ideal должен быть логическим значением")
    drilling = config["drilling"]
    depth = _number(drilling["depth_m"], "drilling.depth_m", positive=True)
    if drilling.get("depth_mode", "fixed") not in {"fixed", "to_bottom"}:
        raise ValueError("drilling.depth_mode: допустимы fixed, to_bottom")
    sample_length = _number(drilling["sample_length_m"], "drilling.sample_length_m", positive=True)
    if sample_length < 0.000001:
        raise ValueError("Шаг опробования должен быть не меньше 0.000001 м")
    layout = drilling.get("layout", "grid")
    if layout not in {"grid", "random", "manual", "hybrid"}:
        raise ValueError("drilling.layout: допустимы grid, random, manual, hybrid")
    if layout == "hybrid":
        random_fraction = _number(drilling.get("random_fraction", DEFAULT_RANDOM_FRACTION),
                                  "drilling.random_fraction", positive=True)
        if random_fraction >= 1:
            raise ValueError("drilling.random_fraction должна быть меньше 1")
        if drilling.get("coverage_layout", "random") not in {"random", "stratified"}:
            raise ValueError("drilling.coverage_layout: допустимы random, stratified")
    if layout == "manual":
        holes = drilling.get("holes", [])
        if not holes:
            raise ValueError("Для ручного плана нужны drilling.holes")
        ids = set()
        for hole in holes:
            hole_id = hole.get("hole_id")
            if not isinstance(hole_id, str) or not hole_id.strip() or hole_id in ids:
                raise ValueError("hole_id должен быть непустым и уникальным")
            ids.add(hole_id)
            for axis, limit in (("x_m", "width_m"), ("y_m", "height_m")):
                if _number(hole[axis], axis) >= dimensions[limit]:
                    raise ValueError(f"{hole_id}: устье скважины выходит за границы карты")
            _number(hole.get("depth_m", depth), "depth_m", positive=True)
    else:
        count = drilling["hole_count"]
        if isinstance(count, bool) or not isinstance(count, int) or not 1 <= count <= 10000:
            raise ValueError("drilling.hole_count: требуется целое число от 1 до 10000")
    holes = _plan_holes(dimensions, drilling, seed=0)
    if drilling.get("depth_mode") == "to_bottom":
        finish_at_bottom(holes, surface, manual=layout == "manual")
    validate_gamma_logging(config, _legacy_log_holes(holes, drilling))
    validate_magnetic_logging(config, holes)
    planned_samples = planned_core_samples(holes, drilling)
    noise = config.get("noise", {})
    for key in ("position_sigma_m", "boundary_sigma_m", "density_sigma_g_cm3", "porosity_sigma_percent", "assay_relative_sigma", "assay_detection_limit_sigma_fraction"):
        _number(noise.get(key, 0), f"noise.{key}")
    for key in ("missing_sample_probability", "lithology_error_probability"):
        if _number(noise.get(key, 0), f"noise.{key}") > 1:
            raise ValueError(f"noise.{key}: вероятность должна лежать в [0, 1]")
    analytes = config.get("analytes", [])
    names = [item.get("analyte") for item in analytes]
    if not names or any(not isinstance(name, str) or not name.strip() for name in names) or len(names) != len(set(names)):
        raise ValueError("Нужен непустой список уникальных аналитов")
    for item in analytes:
        if not isinstance(item.get("unit"), str) or not item["unit"].strip():
            raise ValueError("Для каждого аналита нужна единица измерения")
        _number(item["detection_limit"], "detection_limit", positive=True)
    if planned_samples * len(analytes) > 1000000:
        raise ValueError("План превышает миллион анализов; увеличьте шаг проб или уменьшите число скважин")
    validate_extensions(config, dimensions, planned_samples, planned_samples * len(analytes))


def _plan_holes(dimensions: dict[str, Any], drilling: dict[str, Any], seed: int, *,
                geophysical_channels: dict[str, list[dict[str, Any]]] | None = None,
                soil_anomalies=(), surface_contacts=()) -> list[dict[str, Any]]:
    defaults = orientation(drilling)
    layout = drilling.get("layout", "grid")
    if layout == "manual":
        holes = []
        for settings in drilling["holes"]:
            hole = {"depth_m": drilling["depth_m"], **settings,
                    **orientation({**defaults, **settings})}
            if drilling.get("depth_mode") != "to_bottom":
                validate_trajectory(hole, dimensions)
            holes.append(hole)
        return holes
    patterns = drilling.get("orientations", [defaults])
    if not isinstance(patterns, list) or not patterns or any(not isinstance(item, dict) for item in patterns):
        raise ValueError("drilling.orientations: нужен непустой список направлений")
    angles = [orientation({**defaults, **item}) for item in patterns]
    # In bottom mode the initial placement remains based on the existing
    # nominal survey length; it is reduced only for maps that cannot fit it.
    # Actual trajectory lengths are then assigned from terrain geometry.
    lengths = []
    for item in angles:
        length = drilling["depth_m"]
        if drilling.get("depth_mode") == "to_bottom":
            dx, dy, dz = direction(item)
            length = min(length, dimensions["depth_m"] / dz,
                         dimensions["width_m"] * .95 / abs(dx) if dx else math.inf,
                         dimensions["height_m"] * .95 / abs(dy) if dy else math.inf)
        lengths.append(length)
    bounds = [collar_bounds(dimensions, length, item) for length, item in zip(lengths, angles)]
    count = drilling["hole_count"]
    width, height = dimensions["width_m"], dimensions["height_m"]
    columns = max(1, min(count, math.ceil(math.sqrt(count * width / height))))
    rows = math.ceil(count / columns)
    # A protected reconnaissance network covers the whole synthetic map. Jitter
    # within each tile prevents systematic alignment with the generator's grid.
    stratified = layout == "hybrid" and drilling.get("coverage_layout") == "stratified"
    if stratified:
        coverage_count = min(count - 1, max(1, math.floor(count * drilling.get("random_fraction", DEFAULT_RANDOM_FRACTION) + .5))) if count > 1 else 1
        coverage_columns = max(1, min(coverage_count, math.ceil(math.sqrt(coverage_count * width / height))))
        coverage_rows = math.ceil(coverage_count / coverage_columns)
    vertical_pattern = next((i for i, angle in enumerate(angles) if angle["dip_deg"] == -90), None)
    holes = []
    for index in range(count):
        rng = _rng(seed, "plan", index)
        pattern = index % len(bounds)
        if stratified and index < coverage_count and vertical_pattern is not None:
            pattern = vertical_pattern
        (xmin, xmax), (ymin, ymax) = bounds[pattern]
        if stratified and index < coverage_count:
            row, column = divmod(index, coverage_columns)
            row_count = min(coverage_columns, coverage_count - row * coverage_columns)
            fx = (column + rng.uniform(.25, .75)) / row_count
            fy = (row + rng.uniform(.25, .75)) / coverage_rows
        elif layout in {"random", "hybrid"}:
            fx, fy = rng.uniform(0.05, 0.95), rng.uniform(0.05, 0.95)
        else:
            fx = ((index % columns) + 0.5) / columns
            fy = ((index // columns) + 0.5) / rows
        holes.append({"hole_id": f"BH-{index + 1:03d}", "x_m": xmin + fx * (xmax - xmin),
                      "y_m": ymin + fy * (ymax - ymin), "depth_m": lengths[pattern], **angles[pattern]})
    if layout == "hybrid" and (geophysical_channels or soil_anomalies):
        target_boreholes(holes, bounds, dimensions, geophysical_channels or {},
                         drilling.get("random_fraction", DEFAULT_RANDOM_FRACTION), soil_anomalies, surface_contacts)
    return holes


def _legacy_log_holes(holes, drilling):
    """Retain the nominal range of the existing radiological measurements."""
    if drilling.get('depth_mode') != 'to_bottom':
        return holes
    return [{**h, 'depth_m': min(h['depth_m'], drilling['depth_m'])} for h in holes]


def generate_preliminary_observations(truth_map: dict[str, Any], config: dict[str, Any], seed: int | None = None) -> dict[str, Any]:
    """Collect the preliminary surface surveys without planning any drilling."""
    seed = secrets.randbits(63) if seed is None else int(seed)
    dimensions = truth_map["dimensions"]
    settings = {name: config.get(name, {}) for name in ("geophysical_survey", "terrain_survey", "outcrops")}
    validate_extensions(settings, dimensions)
    tables = {name: [] for name in TABLE_FIELDS}

    def append(table: str, **values: Any) -> None:
        row = dict.fromkeys(TABLE_FIELDS[table])
        row.update(campaign_id=config["campaign_id"], **values)
        tables[table].append(row)

    surface_grid = survey_preliminary(truth_map, config, seed, TruthSampler(truth_map), append)
    observed_ids = {row["observed_rock_id"] for row in tables["outcrop_observations"]}
    observed_ids.update(row[key] for row in tables[CONTACT_TABLE] for key in ("rock_a_id", "rock_b_id"))
    settings[CONTACT_TABLE] = {"enabled": settings["outcrops"].get("enabled", False)
                                           and settings["outcrops"].get("survey_contacts", False)}
    bundle = {
        "schema_version": "1.9", "data_kind": "exploration_observations", "stage": "preliminary",
        "campaign": {"campaign_id": config["campaign_id"], "title": config["title"], "date": config["date"],
                     "coordinate_system": "local_cartesian", "width_m": dimensions["width_m"], "height_m": dimensions["height_m"]},
        "plan": {"layout": config["drilling"].get("layout", "grid"), "sample_length_m": config["drilling"]["sample_length_m"],
                 "depth_mode": config["drilling"].get("depth_mode", "fixed"),
                 "borehole_path": "straight", "borehole_depth_reference": "measured_depth_m", "ideal": config.get("ideal", False),
                 "analytes": [{key: item[key] for key in ("analyte", "unit", "detection_limit")} for item in config["analytes"]],
                 "methods": deepcopy(settings)},
        "summary": {"hole_count": 0, "sample_count": 0, "assay_count": 0,
                    "outcrop_count": len(tables["outcrop_observations"]), "terrain_observation_count": len(tables["terrain_observations"]),
                    "surface_contact_count": len(tables[CONTACT_TABLE]),
                    "geophysical_observation_count": len({row["station_id"] for table in GEOPHYSICAL_TABLES.values() for row in tables[table]}),
                    **{f"{method}_observation_count": len(tables[table]) for method, table in GEOPHYSICAL_TABLES.items()}},
        "rock_catalog": [{key: rock[key] for key in ("id", "name", "color")} for rock in truth_map["rocks"] if rock["id"] in observed_ids],
        "table_fields": deepcopy(TABLE_FIELDS), "tables": tables, "notes": [], "borehole_sources": [],
        "geojson": {name: (line_geojson if name == CONTACT_TABLE else point_geojson)(name, tables[name], dimensions)
                    for name in PRELIMINARY_TABLES},
    }
    if surface_grid:
        bundle["surface_grid"] = surface_grid
    return bundle


def generate_observations(truth_map: dict[str, Any], config: dict[str, Any], seed: int | None = None, *,
                          mineral_catalog: dict[str, Any] | None = None,
                          preliminary_tables: dict[str, list[dict[str, Any]]] | None = None,
                          preliminary_grid: dict | None = None) -> dict[str, Any]:
    """Return measured data only; latent sample values never leave this function."""
    config = deepcopy(config)
    dimensions = truth_map["dimensions"]
    sampler = TruthSampler(truth_map)
    _validate_config(config, dimensions, sampler.surface)
    seed = secrets.randbits(63) if seed is None else int(seed)
    ideal = config.get("ideal", False)
    noise = {} if ideal else config.get("noise", {})
    sigma = lambda key: noise.get(key, 0.0)
    tables: dict[str, list[dict[str, Any]]] = {name: [] for name in TABLE_FIELDS}
    rocks = {rock["id"]: rock for rock in truth_map["rocks"]}
    campaign_id, logged_date = config["campaign_id"], config["date"]
    sample_count = planned_samples = 0
    source_samples: dict[str, dict[str, Any]] = {}
    structures = config.get("structures")
    observe_contacts = structures is None or (structures.get("enabled", False) and structures.get("observe_contacts", True))

    def append(table: str, **values: Any) -> None:
        row = dict.fromkeys(TABLE_FIELDS[table])
        row["campaign_id"] = campaign_id
        if not values.keys() <= row.keys():
            raise ValueError("Неизвестное поле наблюдения")
        row.update(values)
        tables[table].append(row)

    if preliminary_tables is None:
        surface_grid = survey_preliminary(truth_map, config, seed, sampler, append)
    else:
        # Preserve the actual measurements used to choose drilling locations.
        for name in PRELIMINARY_TABLES:
            tables[name] = deepcopy(preliminary_tables.get(name, []))
        surface_grid = preliminary_grid
    drilling = config["drilling"]
    soil_sources = {}
    unavailable_soil, infill_soil_measured = survey_soil(truth_map, config, seed, soil_sources, tables, append)
    soil_targets = []
    soil_point_count = config.get("surface_geochemistry", {}).get("point_count", 0)
    if drilling.get("layout") == "hybrid" and soil_point_count and tables["surface_geochemistry"]:
        supported, _ = supported_soil_anomalies(tables["surface_geochemistry"], dimensions, soil_point_count)
        soil_targets = [row for row, _ in supported]
    survey_tables = analysis_tables(tables, surface_grid)
    geophysical_channels = {method: survey_tables[table] for method, table in GEOPHYSICAL_TABLES.items()}
    holes = _plan_holes(dimensions, drilling, seed, geophysical_channels=geophysical_channels,
                        soil_anomalies=soil_targets, surface_contacts=tables[CONTACT_TABLE])
    bottom_mode = drilling.get("depth_mode") == "to_bottom"
    angle_adjustments = finish_at_bottom(holes, sampler.surface, manual=drilling.get("layout") == "manual") if bottom_mode else []
    terrain_adjustments = [] if bottom_mode else validate_or_repair_holes(holes, sampler.surface, manual=drilling.get("layout") == "manual")
    # Validate the actual lengths after the preliminary survey, not just the
    # nominal length or the provisional plan used in configuration validation.
    validate_gamma_logging(config, _legacy_log_holes(holes, drilling))
    validate_magnetic_logging(config, holes)
    expected_samples = planned_core_samples(holes, drilling)
    validate_extensions(config, dimensions, expected_samples, expected_samples*len(config['analytes']))
    gamma_enabled = config.get("downhole_gamma", {}).get("enabled", False)
    gamma_logger = DownholeGammaLogger(truth_map, config, seed, mineral_catalog) if gamma_enabled else None
    magnetic_enabled = config.get("downhole_magnetic", {}).get("enabled", False)
    magnetic_logger = DownholeMagneticLogger(truth_map, config, seed, mineral_catalog) if magnetic_enabled else None
    step = drilling["sample_length_m"]
    resampling = resampling_settings(drilling)
    thresholds, refined_holes = {}, {}
    if resampling:
        catalog = mineral_catalog if mineral_catalog is not None else load_observation_config(PROJECT_ROOT / "config/minerals.json")
        thresholds = {(rule["mineral"], rule["grade"]["unit"]): rule["grade"]["display_threshold"]
                      for rule in catalog["minerals"] if rule["grade"]["display_threshold"] > 0}
    qc = config.get("quality_control", {})
    for hole in holes:
        hole_id, x, y, depth = hole["hole_id"], hole["x_m"], hole["y_m"], hole["depth_m"]
        hole["collar_elevation_m"] = sampler.column(x, y).get("surface_elevation_m", 0)
        rng = _rng(seed, "collar", hole_id)
        measured_x, measured_y = x + rng.gauss(0, sigma("position_sigma_m")), y + rng.gauss(0, sigma("position_sigma_m"))
        # Keep the noisy published collar and final point in the rectangle.
        vx, vy, _ = direction(hole)
        def bounded_collar(value, delta, limit):
            low, high = max(0., -delta), min(limit, limit-delta)
            return round(max(low, min(value, high)), 6)
        measured_x = bounded_collar(measured_x, vx*depth, dimensions['width_m'])
        measured_y = bounded_collar(measured_y, vy*depth, dimensions['height_m'])
        append("borehole_collars", hole_id=hole_id,
               x_m=measured_x, y_m=measured_y,
               collar_elevation_m=hole["collar_elevation_m"], total_depth_m=depth, azimuth_deg=hole["azimuth_deg"], dip_deg=hole["dip_deg"],
               coordinate_system="local_cartesian", position_uncertainty_m=sigma("position_sigma_m"),
               drilling_method="synthetic_core", start_date=logged_date, end_date=logged_date, hole_status="completed")
        lithology = []
        parts = sampler.borehole_segments(hole, 0, depth)
        if gamma_logger:
            logging_hole = _legacy_log_holes([hole], drilling)[0]
            # The new model depth does not extend the radiological survey range.
            logging_parts = parts if logging_hole['depth_m'] == depth else sampler.borehole_segments(hole, 0, logging_hole['depth_m'])
            gamma_logger.log(logging_hole, logging_parts, append)
        if magnetic_logger:
            magnetic_logger.log(hole, parts, append)
        for part in parts:
            if lithology and lithology[-1]["rock_id"] == part["rock_id"]:
                lithology[-1]["to_m"] = part["to_m"]
            else:
                lithology.append({"from_m": part["from_m"], "to_m": part["to_m"], "rock_id": part["rock_id"]})
        boundaries = [0.0]
        for index, interval in enumerate(lithology[:-1]):
            boundary = interval["to_m"]
            next_end = lithology[index + 1]["to_m"]
            limit = 0.49 * min(boundary - interval["from_m"], next_end - boundary)
            shift = _rng(seed, "boundary", hole_id, index).gauss(0, sigma("boundary_sigma_m"))
            boundaries.append(boundary + max(-limit, min(limit, shift)))
        boundaries.append(depth)
        for index, interval in enumerate(lithology):
            rock = rocks[interval["rock_id"]]
            rng = _rng(seed, "lithology", hole_id, index)
            candidates = [item for item in rocks.values() if item["category"] == rock["category"] and item["id"] != rock["id"]]
            if candidates and rng.random() < sigma("lithology_error_probability"):
                rock = rng.choice(candidates)
            append("borehole_lithology", hole_id=hole_id, interval_id=f"{hole_id}-L{index + 1:03d}",
                   from_m=boundaries[index], to_m=boundaries[index + 1], observed_rock_id=rock["id"],
                   observed_rock_name=rock["name"], description=f"Керновое описание: {rock['name']}",
                   confidence="high" if ideal else "medium", observer="synthetic_geologist", logged_date=logged_date)
            if index and observe_contacts:
                append("structural_observations", hole_id=hole_id, observation_id=f"{hole_id}-C{index:03d}",
                       depth_m=boundaries[index], feature_type="contact", confidence="high" if ideal else "medium",
                       observation_method="core_logging", notes="Контакт пород в керне; ориентация не определялась")

        def measure_core(start, end, sample_id, measurement_id):
            rng = _rng(seed, "sample", sample_id)
            if rng.random() < sigma("missing_sample_probability"):
                return None
            panel = config['analytes']
            if bottom_mode and end > drilling['depth_m']:
                from ..recognition.prospect_profiles import ORDINARY_COMPONENTS
                ordinary = set(ORDINARY_COMPONENTS.values())
                panel = [a for a in panel if (a['analyte'], a['unit']) in ordinary]
            sample = sampler.sample_borehole(hole, start, end, panel)
            properties = dict(hole_id=hole_id, measurement_id=measurement_id,
                   from_m=start, to_m=end,
                   density_g_cm3=round(max(0.000001, sample["density_g_cm3"] + rng.gauss(0, sigma("density_sigma_g_cm3"))), 6),
                   porosity_percent=round(max(0, min(100, sample["porosity_percent"] + rng.gauss(0, sigma("porosity_sigma_percent")))), 6),
                   measurement_method="synthetic_core_measurement", density_error_g_cm3=sigma("density_sigma_g_cm3"),
                   porosity_error_percent=sigma("porosity_sigma_percent"), qc_flag="not_checked")
            results = {(a["analyte"], a["unit"]): measure_grade(sample["grades"][a["analyte"]], a, noise, seed, sample_id,
                        ideal=ideal, bias_fraction=qc.get("batch_bias_fraction", 0),
                        contamination_limits=qc.get("contamination_detection_limits", 0)) for a in panel}
            return {"source": "borehole", "hole_id": hole_id, "grades": sample["grades"], "analytes": panel}, properties, results

        def publish_core(sample_id, start, end, measured, detailed=False):
            nonlocal planned_samples, sample_count
            planned_samples += 1
            if measured is None:
                return
            sample_count += 1
            source_samples[sample_id], properties, results = measured
            if detailed:
                properties["measurement_method"] = "detailed_core_measurement"
            append("downhole_properties", **properties)
            for (analyte, _), result in results.items():
                append("borehole_assays", sample_id=sample_id, hole_id=hole_id, from_m=start, to_m=end,
                       analyte=analyte, **result,
                       analysis_method="detailed_core_assay" if detailed else "synthetic_assay",
                       laboratory="SYNTHETIC-LAB", certificate_id=f"{campaign_id}-CERT",
                       qc_type="primary", qc_flag="not_checked")

        initial = []
        for index, (start, end) in enumerate(sample_intervals(0., depth, step), 1):
            sample_id, measurement_id = f"{hole_id}-S{index:04d}", f"{hole_id}-P{index:04d}"
            measured = measure_core(start, end, sample_id, measurement_id)
            if resampling:
                initial.append((start, end, sample_id, measurement_id, measured))
            else:
                publish_core(sample_id, start, end, measured)
        if resampling:
            selected = boundary_intervals([item[4][2] if item[4] else None for item in initial],
                                          thresholds, resampling["max_intervals_per_hole"])
            for index, (start, end, sample_id, measurement_id, measured) in enumerate(initial):
                if index not in selected or end - start <= resampling["sample_length_m"]:
                    publish_core(sample_id, start, end, measured)
                    continue
                refined_holes.setdefault(hole_id, []).append({"from_m": start, "to_m": end,
                    "initial_sample_id": sample_id, "initial_assays": [
                        {"analyte": key[0], **measured[2][key], "threshold": thresholds[key]}
                        for key in sorted(selected[index])]})
                for part, (left, right) in enumerate(sample_intervals(start, end, resampling["sample_length_m"]), 1):
                    detail_id = f"{sample_id}-R{part:03d}"
                    measured = measure_core(left, right, detail_id, f"{measurement_id}-R{part:03d}")
                    publish_core(detail_id, left, right, measured, detailed=True)

    if source_samples.keys() & soil_sources.keys():
        raise ValueError("Повторяется идентификатор скважинной и почвенной пробы")
    source_samples.update(soil_sources)
    extra = extend_campaign(truth_map, config, seed, holes, source_samples, tables, append,
                            unavailable_soil=unavailable_soil, infill_soil_measured=infill_soil_measured,
                            surface_grid=surface_grid)
    extra["methods"]["downhole_gamma"] = {"enabled": gamma_enabled}
    if gamma_enabled:
        extra["methods"]["downhole_gamma"].update(
            {key: config["downhole_gamma"].get(key, value) for key, value in GAMMA_LOG_DEFAULTS.items()})
    extra["methods"]["downhole_magnetic"] = {"enabled": magnetic_enabled}
    if magnetic_enabled:
        extra["methods"]["downhole_magnetic"].update(
            {key: config["downhole_magnetic"].get(key, value) for key, value in MAGNETIC_LOG_DEFAULTS.items()})
    observed_ids = {item["observed_rock_id"] for name in ("borehole_lithology", "trench_intervals", "outcrop_observations") for item in tables[name]}
    observed_ids.update(row[key] for row in tables[CONTACT_TABLE] for key in ("rock_a_id", "rock_b_id"))
    bundle = {
        "schema_version": "1.9", "data_kind": "exploration_observations",
        "campaign": {"campaign_id": campaign_id, "title": config["title"], "date": logged_date,
                     "coordinate_system": "local_cartesian", "width_m": dimensions["width_m"], "height_m": dimensions["height_m"]},
        "plan": {"layout": config["drilling"].get("layout", "grid"), "sample_length_m": step,
                 "borehole_path": "straight", "borehole_depth_reference": "measured_depth_m",
                 "ideal": ideal, "terrain_adjustments": terrain_adjustments, "depth_mode": drilling.get("depth_mode", "fixed"),
                 "angle_adjustments": angle_adjustments, "analytes": [{key: item[key] for key in ("analyte", "unit", "detection_limit")} for item in config["analytes"]], "methods": extra["methods"]},
        "summary": {"hole_count": len(holes), "terrain_adjusted_hole_count": len(terrain_adjustments), "drilled_m": round(sum(hole["depth_m"] for hole in holes), 6),
                    "vertical_hole_count": sum(hole["dip_deg"] == -90 for hole in holes),
                    "inclined_hole_count": sum(hole["dip_deg"] != -90 for hole in holes),
                    "sample_count": sample_count, "missing_sample_count": planned_samples - sample_count,
                    "assay_count": len(tables["borehole_assays"]), "lithology_count": len(tables["borehole_lithology"]),
                    "property_count": len(tables["downhole_properties"]),
                    "gamma_log_count": len(tables["downhole_gamma"]),
                    "magnetic_log_count": len(tables["downhole_magnetic"]),
                    "contact_count": sum(row["feature_type"] == "contact" for row in tables["structural_observations"]),
                    "total_missing_sample_count": planned_samples - sample_count + extra["summary"]["trench_missing_sample_count"] + extra["summary"]["surface_unavailable_count"],
                    **extra["summary"]},
        "rock_catalog": [{"id": rock["id"], "name": rock["name"], "color": rock["color"]} for rock in rocks.values() if rock["id"] in observed_ids],
        "notes": [
            "Моделируются прямолинейные вертикальные и наклонные скважины, описание керна, интервальные анализы, физические свойства и включённые дополнительные методы.",
            "Скважинные total_depth_m, from_m, to_m и depth_m — расстояния вдоль ствола от устья. Азимут отсчитывается от +Y по часовой стрелке к +X; dip_deg — угол от горизонтали вниз, -90° означает вертикаль. Вертикальная глубина равна расстоянию вдоль ствола × sin(|dip_deg|).",
            "Отметка устья и отметки обнажений заданы относительно общего нулевого уровня. Глубины почвенных и траншейных проб отсчитываются от местной поверхности.",
            "В скважинных и траншейных пробах содержание постоянно внутри сохранённого интервала минерализации; вне таких интервалов принято нулевым. Для почвенной геохимии используется отдельная условная модель фона и переноса.",
            "Шаг опробования не повышает пространственное разрешение исходной модели.",
            *(["В режиме до дна длины скважин определяются геометрией карты. Обычные измерения продолжаются до забоя; диапазон радиологических измерений не расширяется."] if bottom_mode else []),
            "Гамма-каротаж моделирует локальный отклик пород вдоль ствола. Это условный измерительный канал, независимый от отбора проб.",
            "Магнитный каротаж измеряет объёмную магнитную восприимчивость (СИ) вдоль ствола; моделируется локальный отклик пород и магнитных руд, независимо от отбора керна.",
            "Результат с квалификатором lt означает содержание ниже указанного предела обнаружения, а не измеренный ноль.",
            "Ориентация разлома записывается при ориентированном керне. Ориентация поверхностного контакта оценивается по локальной геометрии выходов пород, когда достаточно точек.",
            "Фон и перенос поверхностной геохимии — условная синтетическая модель. Алмазы, уголь и составные показатели для почв не поддерживаются.",
            "Траншейная проба представляет полосу у дна вдоль оси выработки; ширина траншеи не добавляет поперечного разрешения. При мощной почве коренные породы не вскрываются.",
            "QA/QC оценивается по измеренным дубликатам, холостым пробам и сертифицированным значениям стандартов. Проверка отдельных первичных проб остаётся not_checked.",
        ],
        "table_fields": deepcopy(TABLE_FIELDS),
        "tables": tables,
        "geojson": extra["geojson"],
    }
    if drilling.get("layout") == "hybrid":
        bundle["plan"]["random_fraction"] = drilling.get("random_fraction", DEFAULT_RANDOM_FRACTION)
        bundle["plan"]["coverage_layout"] = drilling.get("coverage_layout", "random")
        bundle["drilling_targets"] = {hole["hole_id"]: hole["target"] for hole in holes if "target" in hole}
    if resampling:
        bundle["plan"]["core_resampling"] = {**resampling, "intervals_by_hole": refined_holes}
        bundle["summary"]["core_resampled_interval_count"] = sum(map(len, refined_holes.values()))
    if surface_grid:
        bundle["surface_grid"] = surface_grid
    bundle["borehole_sources"] = describe_borehole_sources(bundle)
    return bundle


def _save_bundle(bundle: dict[str, Any], directory: str | Path, *, group_tables: bool = False,
                 table_names: tuple[str, ...] | None = None) -> Path:
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)

    def export_path(name: str, extension: str) -> Path:
        folder = directory
        if group_tables:
            folder = directory / "tables" / SUMMARY_FOLDERS[name]
            folder.mkdir(parents=True, exist_ok=True)
        return folder / f"{name}.{extension}"

    output = directory / "observations.json"
    output.write_text(json.dumps(bundle, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
    for name, fields in bundle["table_fields"].items():
        if table_names is not None and name not in table_names:
            continue
        with export_path(name, "csv").open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=fields)
            writer.writeheader()
            writer.writerows(bundle["tables"][name])
    for name, data in bundle.get("geojson", {}).items():
        export_path(name, "geojson").write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
    return output


def save_preliminary_observations(bundle: dict[str, Any], directory: str | Path) -> Path:
    """Persist survey data only; drilling files are created by the next stage."""
    output = _save_bundle(bundle, directory, group_tables=True, table_names=PRELIMINARY_TABLES)
    save_observation_objects(bundle, output.parent)
    return output


def save_observations(bundle: dict[str, Any], directory: str | Path) -> Path:
    """Export the campaign, drilling sources and individual observation objects."""
    bundle = with_magnetic_log_schema(split_legacy_geophysical_bundle(bundle))
    output = _save_bundle(bundle, directory, group_tables=True)
    sources = describe_borehole_sources(bundle)
    (Path(directory) / "borehole_sources.json").write_text(
        json.dumps({"schema_version": bundle["schema_version"], "data_kind": "borehole_source_manifest",
                    "campaign": bundle["campaign"], "borehole_sources": sources},
                   ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
    for source in sources:
        _save_bundle(make_borehole_source(bundle, source["kind"]), Path(directory) / source["directory"])
    save_observation_objects(bundle, output.parent)
    # Clear generated files left at the root by earlier versions after their replacements exist.
    for names, extension in ((bundle["table_fields"], "csv"), (bundle.get("geojson", {}), "geojson")):
        for name in names:
            old_file = output.parent / f"{name}.{extension}"
            if old_file.is_file():
                old_file.unlink()
    if set(GEOPHYSICAL_TABLES.values()) <= bundle["table_fields"].keys():
        for folder in (output.parent, output.parent / "tables/geophysics"):
            for extension in ("csv", "geojson"):
                (folder / f"{LEGACY_GEOPHYSICAL_TABLE}.{extension}").unlink(missing_ok=True)
    return output
