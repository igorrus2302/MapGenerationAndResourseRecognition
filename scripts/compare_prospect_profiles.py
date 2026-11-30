"""Compare the original and expanded ordinary profiles on saved synthetic runs."""
from __future__ import annotations

import argparse
from collections import Counter
from copy import deepcopy
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'src'))
from geo_map.recognition.evidence_assessment import load_settings
from geo_map.evaluation.miss_diagnostics import diagnose_deposits
from geo_map.recognition.prospect_profiles import is_ordinary_rule
from geo_map.recognition.recognition import recognize_deposits


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def summarize(truth, model, catalogue, observations):
    diagnostics = diagnose_deposits(truth, model, catalogue, observations)
    missed = [d for d in diagnostics if d['reason'] != 'matched']
    hypotheses = model['prospect_fusion']['subsurface_hypotheses']
    return {
        'profile_count': len(model['prospect_fusion']['supported_mineral_ids']),
        'hypothesis_type_count': len({h['mineral_id'] for h in hypotheses}),
        'hypothesis_sample_count': len({(h['mineral_id'],h['sample_id']) for h in hypotheses}),
        'missed_deposit_count': len(missed),
        'misses_with_matching_hypothesis': sum(d['matching_surface_hypothesis'] or d['matching_subsurface_hypothesis'] for d in missed),
        'miss_reasons': dict(Counter(d['reason'] for d in missed)),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run_dirs', nargs='+', type=Path, help='Saved synthetic expedition directories')
    args = parser.parse_args()
    catalogue = {'minerals': [r for r in read(ROOT/'config/minerals.json')['minerals'] if is_ordinary_rule(r)]}
    rocks = read(ROOT/'config/rocks.json')
    expanded = load_settings()
    expanded['prospect_fusion']['mode'] = 'fusion'
    original = deepcopy(expanded)
    original['prospect_fusion'].pop('profiles', None)
    for directory in args.run_dirs:
        truth = read(directory/'map.json')
        observations = read(directory/'observations/observations.json')
        if observations.get('recognition_stale'):
            raise ValueError(f'{directory}: наблюдения изменены после распознавания')
        models = {label: recognize_deposits(observations,catalogue,rock_catalog=rocks,
                                           assessment_settings=settings)['reconstructed_map']
                  for label, settings in [('original',original),('expanded',expanded)]}
        before, after = models['original'], models['expanded']
        unchanged = all(before[key] == after[key] for key in ('mineral_zones','mineral_deposit_estimates'))
        if not unchanged:
            raise AssertionError('Профили изменили подтверждённые зоны или оценки ресурсов')
        print(json.dumps({'directory':str(directory),'confirmed_unchanged':unchanged,
                          **{label:summarize(truth,model,catalogue,observations) for label,model in models.items()}},
                         ensure_ascii=False), flush=True)


if __name__ == '__main__':
    main()
