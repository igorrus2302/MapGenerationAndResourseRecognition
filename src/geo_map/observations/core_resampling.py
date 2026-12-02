"""Select shorter core intervals using the initial measured assays."""

from __future__ import annotations

from itertools import pairwise
import math

from .observation_tools import _number


def sample_intervals(start, end, step):
    for index in range(math.ceil((end - start) / step)):
        left = round(start + index * step, 6)
        if left >= end:
            break
        right = min(end, round(start + (index + 1) * step, 6))
        if left >= right:
            raise ValueError("Шаг опробования меньше поддерживаемой точности 0.000001 м")
        yield left, right


def resampling_settings(drilling):
    settings = drilling.get("core_resampling", {})
    if not isinstance(settings, dict) or not isinstance(settings.get("enabled", False), bool):
        raise ValueError("drilling.core_resampling: нужен объект с логическим enabled")
    if not settings.get("enabled"):
        return None
    step = _number(settings.get("sample_length_m"), "core_resampling.sample_length_m", positive=True)
    if not 0.000001 <= step < drilling["sample_length_m"]:
        raise ValueError("Шаг повторного опробования должен быть меньше базового и не меньше 0.000001 м")
    limit = settings.get("max_intervals_per_hole")
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 10000:
        raise ValueError("core_resampling.max_intervals_per_hole: требуется целое число от 1 до 10000")
    return settings


def planned_core_samples(holes, drilling):
    base_step = drilling["sample_length_m"]
    settings = resampling_settings(drilling)
    base_counts = [math.ceil(hole["depth_m"] / base_step) for hole in holes]
    if settings is None:
        return sum(base_counts)
    extra_per_interval = math.ceil(base_step / settings["sample_length_m"])
    return sum(count + min(count, settings["max_intervals_per_hole"]) * extra_per_interval for count in base_counts)


def boundary_intervals(initial, thresholds, limit):
    """Keep neighboring positive and negative assays together within the budget."""
    transitions = []
    for (left_index, left), (right_index, right) in pairwise(enumerate(initial)):
        if left is None or right is None:
            continue
        evidence = []
        for key in left.keys() & right.keys() & thresholds.keys():
            threshold = thresholds[key]

            def result_status(row):
                if row["result_qualifier"] == "lt":
                    return False if row["detection_limit"] <= threshold else None
                return row["result_value"] >= threshold

            a, b = left[key], right[key]
            a_status, b_status = result_status(a), result_status(b)
            if a_status is not None and b_status is not None and a_status != b_status:
                evidence.append((max(a["result_value"], b["result_value"]) / threshold, key))
        if evidence:
            strength = max(value for value, _ in evidence)
            transitions.append((-strength, left_index, right_index, sorted(key for _, key in evidence)))
    selected = {}
    for _, left, right, analytes in sorted(transitions):
        indexes = {left, right}
        if len(selected.keys() | indexes) > limit:
            continue
        for index in indexes:
            selected.setdefault(index, set()).update(analytes)
    return selected
