"""Freeze offline weights using approved CALIBRATION reports only; no runtime write."""
import argparse
from datetime import datetime, timezone
from pathlib import Path

from shared.atelier_ranking import weights
from .dataset import load, save, verify_bundle
from .metrics import file_hash

FULL = 'content+semantic+kg+behavior'


def freeze(bundle, reports, output, approved_by):
    manifest = verify_bundle(bundle)
    config_hash = file_hash(Path(bundle)/'protocol.json')
    eligible = []
    for path in reports:
        report = load(path)
        if (report.get('split') != 'calibration' or report.get('quality_evaluated') is not True or
            report.get('dataset_id') != manifest['dataset_id'] or report.get('k') != 5 or
            report.get('protocol_sha256') != config_hash or not report.get('human_signoff_sha256')):
            raise ValueError('Only approved calibration NDCG@5 reports may select weights')
        full = report['variants'].get(FULL)
        if not full or full['metrics']['queries'] != 40 or full['metrics']['ndcg_at_k'] is None:
            raise ValueError('Complete 40-scenario calibration report required')
        if full['metrics']['constraint_violations']:
            continue
        configured = weights(full['weights'])
        eligible.append((-full['metrics']['ndcg_at_k'], file_hash(path), path, configured))
    if not eligible or not approved_by.strip():
        raise ValueError('No constraint-safe configuration or missing human selector')
    _, report_hash, selected, configured = sorted(eligible, key=lambda row: row[:2])[0]
    save(output, {'dataset_id': manifest['dataset_id'], 'selection_split': 'calibration', 'weights': configured,
                  'primary_metric': 'NDCG@5', 'protocol_sha256': config_hash,
                  'calibration_report_sha256': report_hash, 'calibration_report_path': str(Path(selected).resolve()),
                  'locked_at_utc': datetime.now(timezone.utc).isoformat(), 'approved_by': approved_by,
                  'selection_rule': 'zero constraint violations; highest full-hybrid NDCG@5; SHA256 tie break',
                  'runtime_modified': False})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bundle', type=Path, required=True)
    parser.add_argument('--calibration-reports', type=Path, nargs='+', required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--approved-by', required=True)
    args = parser.parse_args()
    freeze(args.bundle, args.calibration_reports, args.output, args.approved_by)
    print('Offline calibration lock written; runtime unchanged')


if __name__ == '__main__':
    main()
