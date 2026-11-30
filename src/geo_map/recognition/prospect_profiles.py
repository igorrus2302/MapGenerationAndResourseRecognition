"""Validated configuration for ordinary, non-radiological mineral hypotheses.

The profile uses the public geological catalogue and exact analyte/unit match.
The original direct recognition paths are independent of these profiles.
"""
from __future__ import annotations

import math

ORDINARY_COMPONENTS = {
    'copper': ('Cu', '% Cu'), 'iron': ('Fe', '% Fe'), 'gold': ('Au', 'g/t Au'),
    'coal': ('Coal', '% coal'), 'diamond': ('Diamond', 'ct/t'),
    'emerald': ('Emerald', 'ct/t'), 'bauxite': ('Al₂O₃', '% Al₂O₃'),
    'lead_zinc': ('Pb+Zn', '% Pb+Zn'), 'nickel_copper': ('Ni+Cu', '% Ni+Cu'),
    'chromite': ('Cr₂O₃', '% Cr₂O₃'), 'tin_tungsten': ('Sn+W', '% Sn+W'),
    'lithium': ('Li₂O', '% Li₂O'), 'copper_zinc_vms': ('Cu+Zn', '% Cu+Zn'),
    'phosphorite': ('P₂O₅', '% P₂O₅'), 'manganese': ('Mn', '% Mn'),
    'rare_earth': ('TREO', '% TREO'),
}
ORIGINAL_PROFILES = ('copper', 'iron', 'gold')


def original_profiles(config):
    """Backward compatibility for saved assessment configurations without profiles."""
    return {mid: {
        'surface': {'weights': config['magnetic_surface_weights' if mid == 'iron' else 'surface_weights'],
                    'minimum_coverage': 0, 'minimum_families': 1},
        'subsurface': {'weights': config['magnetic_subsurface_weights' if mid == 'iron' else 'subsurface_weights'],
                       'minimum_coverage': 0, 'minimum_families': 2},
    } for mid in ORIGINAL_PROFILES}


def _number(value, low, high):
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(value) and low <= value <= high)


def resolve_profiles(config):
    profiles = config.get('profiles', original_profiles(config))
    if not isinstance(profiles, dict) or not profiles or not set(profiles) <= set(ORDINARY_COMPONENTS):
        raise ValueError('Некорректный список профилей перспективности')
    for mid, profile in profiles.items():
        if not isinstance(profile, dict) or set(profile) != {'surface', 'subsurface'}:
            raise ValueError(f'Некорректный профиль: {mid}')
        for stage, required in [('surface', {'geochemistry', 'geology'}), ('subsurface', {'assay', 'geology', 'core'})]:
            entry = profile[stage]
            if not isinstance(entry, dict) or set(entry) != {'weights', 'minimum_coverage', 'minimum_families'}:
                raise ValueError(f'Некорректные параметры профиля: {mid}/{stage}')
            weights = entry['weights']
            allowed = required | ({'magnetic'} if mid == 'iron' else set())
            if (not isinstance(weights, dict) or not required <= set(weights) <= allowed
                    or any(not _number(v, 0, 100) or v == 0 for v in weights.values())
                    or not math.isclose(sum(weights.values()), 100)):
                raise ValueError(f'Некорректные веса профиля: {mid}/{stage}')
            minimum = entry['minimum_families']
            if (not _number(entry['minimum_coverage'], 0, 100) or not isinstance(minimum, int)
                    or isinstance(minimum, bool) or not (2 if stage == 'subsurface' else 1) <= minimum <= len(weights)):
                raise ValueError(f'Некорректные ограничения профиля: {mid}/{stage}')
    return profiles


def is_ordinary_rule(rule):
    return ORDINARY_COMPONENTS.get(rule.get('id')) == (rule.get('mineral'), rule.get('grade', {}).get('unit'))
