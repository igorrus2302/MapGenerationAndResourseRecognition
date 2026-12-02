"""Compact metre-grid measurements and coarse summaries for existing consumers."""

from __future__ import annotations

from array import array
from base64 import b64decode, b64encode
import math
import struct
import sys

from .geophysical_observations import GEOPHYSICAL_TABLES
from .observation_tools import _number, _rng, surface_grid_shape


TERRAIN = "terrain_observations"
FIELDS = {"magnetic_observations": "magnetic_anomaly_nt", "gamma_observations": "gamma_count_rate_cps",
          TERRAIN: "surface_elevation_m"}


def grid_spacing(config):
    value = config.get("surface_grid_spacing_m")
    return None if value is None else _number(value, "surface_grid_spacing_m", positive=True)


def grid_plan(truth, config, seed):
    spacing = grid_spacing(config)
    if spacing is None:
        return None
    dimensions = truth["dimensions"]
    width, height = dimensions["width_m"], dimensions["height_m"]
    columns, rows = math.ceil(width / spacing), math.ceil(height / spacing)
    sources = {}
    terrain = config.get("terrain_survey", {})
    geo = config.get("geophysical_survey", {})
    if terrain.get("enabled"):
        sources[TERRAIN] = terrain
    if geo.get("enabled") and "geophysics" in truth:
        sources.update({name: geo for name in GEOPHYSICAL_TABLES.values()})
    if not sources:
        return None
    channels = {}
    for table, settings in sources.items():
        sigma_field = {TERRAIN: "elevation_sigma_m", "magnetic_observations": "magnetic_sigma_nt",
                       "gamma_observations": "gamma_sigma_cps"}[table]
        ideal = config.get("ideal", False)
        counting_time = settings.get("gamma_counting_time_s") if table == "gamma_observations" and not ideal else None
        preview, analysis = _shapes(width, height, settings["point_count"], dimensions, columns, rows)
        channels[table] = {"field": FIELDS[table], "sigma": 0. if ideal else settings.get(sigma_field, 0.),
                           "counting_time_s": counting_time, "seed": _rng(seed, "dense-surface", table).randrange(1, 2147483647),
                           "preview": preview, "analysis": analysis}
    return {"spacing_m": spacing, "model_cell_size_m": dimensions["cell_size_m"], "columns": columns, "rows": rows,
            "width_m": width, "height_m": height, "point_count": columns * rows,
            "ordering": "x_fastest_cell_centres", "encoding": "base64-float32-le", "channels": channels}


def _axis(length, spacing, model_step, model_size):
    for i in range(math.ceil(length / spacing)):
        x = i * spacing + min(spacing, length - i * spacing) / 2
        grid_x = min(model_size - 1., max(0., x / model_step - .5))
        left = math.floor(grid_x)
        yield x, left, min(left + 1, model_size - 1), grid_x - left


def _shapes(width, height, point_count, dim, cols, rows):
    view_cols, view_rows = surface_grid_shape(dim, point_count)
    preview = min(view_cols, cols), min(view_rows, rows)
    analysis = min(cols, 50, math.ceil(width / 25)), min(rows, 50, math.ceil(height / 25))
    return preview, analysis


def _measurements(cells, dims, x_axis, y_axis, table, spec):
    field = spec["field"]
    if table == TERRAIN:
        source = [c.get(field, 0.) for c in cells]
    else:
        source = [c["geophysical_fields"][field] for c in cells]
    count_time, sigma_squared_base = spec["counting_time_s"], spec["sigma"]**2
    width = dims["width_cells"]
    state, modulus = spec["seed"], 2147483647
    gamma = table == "gamma_observations"
    for _, low, high, wy in y_axis:
        row = [a + (b - a) * wy for a, b in zip(source[low*width:(low+1)*width], source[high*width:(high+1)*width])]
        for _, left, right, wx in x_axis:
            value = row[left] + (row[right] - row[left]) * wx
            sigma_squared = sigma_squared_base + (value / count_time if count_time else 0.)
            measured = value
            if sigma_squared:
                # Integer sequence and stationary noise match the standalone viewer.
                state = state * 16807 % modulus
                u = state / modulus
                state = state * 16807 % modulus
                measured += math.sqrt(-2 * sigma_squared * math.log(u)) * math.cos(math.tau * state / modulus)
            yield max(0., measured) if gamma else measured, sigma_squared


def _accumulate(values, x_axis, y_axis, shapes):
    width, height = len(x_axis), len(y_axis)
    sums = {shape: [[0., 0., 0] for _ in range(math.prod(shape))] for shape in shapes}
    x_bins = {shape: [i * shape[0] // width for i in range(width)] for shape in sums}
    packed = array("f")
    values = iter(values)
    for y in range(height):
        bins = [(sums[shape], x_bins[shape], y * shape[1] // height * shape[0]) for shape in sums]
        for x in range(width):
            value, error = next(values)
            packed.append(value)
            value = packed[-1]
            for entries, indices, offset in bins:
                entry = entries[offset + indices[x]]
                entry[0] += value
                entry[1] += error
                entry[2] += 1
    if sys.byteorder != "little":
        packed.byteswap()
    return b64encode(packed).decode("ascii"), sums


def _aggregate_rows(entries, shape, x_axis, y_axis):
    centers = []
    for n, axis in zip(shape, (x_axis, y_axis)):
        boundaries = [(i * len(axis) + n - 1) // n for i in range(n + 1)]
        centers.append([(axis[a][0] + axis[b-1][0]) / 2 for a, b in zip(boundaries, boundaries[1:])])
    return [(x, y, value / n, math.sqrt(error) / n) for (value, error, n), (x, y) in
            zip(entries, ((x, y) for y in centers[1] for x in centers[0]))]


def collect_grid(truth, config, seed):
    """Measure every grid centre, then average the readings for two existing resolutions."""
    plan = grid_plan(truth, config, seed)
    if plan is None:
        return None, {}
    dims = truth["dimensions"]
    width, height = dims["width_m"], dims["height_m"]
    step, spacing = dims["cell_size_m"], plan["spacing_m"]
    x_axis = list(_axis(width, spacing, step, dims["width_cells"]))
    y_axis = list(_axis(height, spacing, step, dims["height_cells"]))
    cells = sorted(truth["cells"], key=lambda c: (c["y_index"], c["x_index"]))
    grid = {**plan, "channels": {}}
    aggregates = {}
    # Elevation at geophysical stations is reported at the same aggregation scale.
    grid_shapes = {name: (spec["preview"], spec["analysis"]) for name, spec in plan["channels"].items()}
    for table, spec in plan["channels"].items():
        shapes = grid_shapes[table]
        required_shapes = set(shapes)
        if table == TERRAIN:
            required_shapes.update(shape for pair in grid_shapes.values() for shape in pair)
        values = _measurements(cells, dims, x_axis, y_axis, table, spec)
        encoded, sums = _accumulate(values, x_axis, y_axis, required_shapes)
        grid["channels"][table] = {"field": FIELDS[table], "values": encoded}
        aggregates[table] = {shape: _aggregate_rows(sums[shape], shape, x_axis, y_axis) for shape in sums}
    return grid, {name: (shapes, aggregates[name]) for name, shapes in grid_shapes.items()}


def analysis_tables(tables, surface_grid):
    """Use denser summaries and retain independently imported readings."""
    summaries = (surface_grid or {}).get("analysis_tables", {})
    if not summaries:
        return tables
    result = dict(tables)
    for name, rows in summaries.items():
        preview_ids = set(surface_grid.get("preview_ids", {}).get(name, ()))
        result[name] = rows + [row for row in tables.get(name, ()) if row["observation_id"] not in preview_ids]
    return result


def surface_grid_public(observations):
    """Keep the browser payload bounded; the full arrays are in the campaign export."""
    if not observations or not observations.get("surface_grid"):
        return observations
    grid = observations["surface_grid"]
    meta = {key: value for key, value in grid.items() if key not in {"analysis_tables", "channels", "preview_ids"}}
    meta["channels"] = {key: {"field": channel["field"]} for key, channel in grid["channels"].items()}
    return {**observations, "surface_grid": meta}


def surface_reading_page(grid, name, start, count):
    """Decode only the requested rows from a packed Base64 observation channel."""
    columns, spacing = grid["columns"], grid["spacing_m"]
    channel = grid["channels"][name]
    stop = min(start + count, grid["point_count"])

    # Three float32 values occupy exactly sixteen Base64 characters.
    block = start // 3
    encoded = channel["values"][block * 16:((stop + 2) // 3) * 16]
    offset = (start - block * 3) * 4
    raw = b64decode(encoded, validate=True)[offset:offset + (stop - start) * 4]
    field = channel["field"]

    def center(index, extent):
        return index * spacing + min(spacing, extent - index * spacing) / 2

    rows = [
        {"observation_id": f"MET-{index + 1}",
         "x_m": center(index % columns, grid["width_m"]),
         "y_m": center(index // columns, grid["height_m"]),
         field: value}
        for index, (value,) in enumerate(struct.iter_unpack("<f", raw), start)
    ]
    return {"rows": rows, "fields": ["observation_id", "x_m", "y_m", field]}


def iter_grid_rows(grid, names):
    columns, rows, spacing = grid["columns"], grid["rows"], grid["spacing_m"]
    channels = []
    for name in names:
        values = array("f")
        values.frombytes(b64decode(grid["channels"][name]["values"], validate=True))
        if sys.byteorder != "little":
            values.byteswap()
        if len(values) != columns * rows:
            raise ValueError(f"Размер канала {name} не соответствует сетке")
        channels.append(values)
    xs = [i * spacing + min(spacing, grid["width_m"] - i * spacing) / 2 for i in range(columns)]
    for j in range(rows):
        y = j * spacing + min(spacing, grid["height_m"] - j * spacing) / 2
        for i, x in enumerate(xs):
            index = j * columns + i
            yield x, y, *(channel[index] for channel in channels)
