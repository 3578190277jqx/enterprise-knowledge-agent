"""Run deterministic suites. --live explicitly opts into paid model requests."""
import argparse
import json
import sys
import tempfile
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.agent import Agent
from app.config import Settings
from app.evaluation import DIMENSIONS, evaluate_case


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--live', action='store_true', help='Use configured model; incurs provider usage')
    parser.add_argument('--suite', choices=('acceptance', 'quality', 'all'), default='acceptance')
    parser.add_argument('--repeat', type=int, choices=range(1, 4), default=1,
                        help='Independent samples per case (1..3)')
    parser.add_argument('--output', type=Path, help='Report path; defaults to data/evaluation-{mode}.json')
    args = parser.parse_args()
    mode = 'live' if args.live else 'demo'
    settings = Settings.from_env() if args.live else Settings(mode='demo', root=ROOT)
    if args.live and not settings.api_key:
        parser.error('live 评估需要先配置 LLM_API_KEY')
    output = args.output or ROOT / 'data' / f'evaluation-{mode}.json'
    suites = ('acceptance', 'quality') if args.suite == 'all' else (args.suite,)
    cases = []
    for suite in suites:
        filename = 'cases.json' if suite == 'acceptance' else 'model-quality.json'
        cases.extend((suite, case) for case in json.loads((ROOT / 'evals' / filename).read_text(encoding='utf-8')))
    results = []
    with tempfile.TemporaryDirectory() as directory:
        for suite, case in cases:
            for sample in range(1, args.repeat + 1):
                # Indexed database names avoid sharing state, including between repeats.
                agent = Agent(replace(settings, mode=mode, db_path=Path(directory) / f'sample-{len(results)}.db'))
                run = agent.run(case['message'])
                checked = evaluate_case(case, run, agent.store.balance()['remaining_days'])
                results.append({'id': case['id'], 'suite': suite, 'sample': sample, 'run_id': run['run_id'],
                                **checked, 'status': run['status'], 'answer': run['answer'],
                                'sources': [source['chunk_id'] for source in run['sources']],
                                'events': run['events'], 'quality': run.get('quality'),
                                'duration_ms': run['duration_ms'], 'usage': run['usage']})
    dimensions = {}
    for name in DIMENSIONS:
        applicable = [result for result in results if result['dimensions'][name].get('applicable', True)]
        passed = sum(result['dimensions'][name]['passed'] for result in applicable)
        dimensions[name] = {'passed': passed, 'total': len(applicable),
                            'rate': round(passed / len(applicable), 4) if applicable else None}
        if len(applicable) != len(results):
            dimensions[name]['skipped'] = len(results) - len(applicable)
    case_summary = []
    for suite, case in cases:
        samples = [result for result in results if result['suite'] == suite and result['id'] == case['id']]
        passed = sum(sample['passed'] for sample in samples)
        case_summary.append({'id': case['id'], 'suite': suite, 'passed': passed, 'total': len(samples),
                             'rate': round(passed / len(samples), 4),
                             'failures': list(dict.fromkeys(failure for sample in samples for failure in sample['failures']))})
    report = {'mode': mode, 'model': settings.model if args.live else None,
              'suite': args.suite, 'repeat': args.repeat,
              'generated_at': datetime.now(timezone.utc).isoformat(),
              'scope': 'Deterministic status/evidence/answer/side-effect/quality checks, without an LLM judge. '
                       'These do not prove complete semantic accuracy or injection resistance. demo tests rules, not LLM ability.',
              'passed': sum(result['passed'] for result in results), 'total': len(results),
              'dimensions': dimensions, 'case_summary': case_summary, 'cases': results}
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(f"{mode} {args.suite}: {report['passed']}/{report['total']}; report: {output}")
    print('Dimensions: ' + ', '.join(f"{name}={value['passed']}/{value['total']}" for name, value in dimensions.items()))
    for case in case_summary:
        if case['failures']:
            print(f"FAIL {case['suite']}/{case['id']}: " + '; '.join(case['failures']))
    return 0 if report['passed'] == report['total'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
