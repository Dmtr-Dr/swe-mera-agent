"""Per-trial outcome anatomy across rounds: which tests fail (issue tests vs tests that passed
before the fix), scratch files left in the patch, whether the agent ran the repository's tests,
what the submit checkpoint changed, and time per step.

Usage (from server-state/rounds): outcomes.py . FORENSICS_DIR ROUND [ROUND ...]
Writes outcomes-anatomy.json next to the rounds. Validity runs (gold/empty) are analyst labels only.
"""
import json, re, sys
from collections import Counter
from pathlib import Path
from statistics import median
sys.path.insert(0, sys.argv[2])
sys.path.insert(0, str(Path(sys.argv[2]).resolve().parents[2]/'swe_mera_v3x/shared'))
from loops import trial_rows, norm, kind  # noqa: E402
from finish_guard import _HELPER  # noqa: E402

ROUNDS = sys.argv[3:]
VALIDITY = Path('../validity')
SCRATCH_CMD = re.compile(r'zz_|repro|debug_|scratch|/tmp/|tmp_|_tmp|test_(direct|simple|quick)|quick_test|simple_test')


def files(diff_text):
    return [m.group(1) for m in re.finditer(r'^diff --git a/(\S+) b/', diff_text, re.M)]


def load_outcomes():
    out = {}
    for rnd in ROUNDS:
        for line in open(f'{rnd}/outcomes.jsonl'):
            o = json.loads(line)
            out[(rnd, o['job'])] = o
    return out


def main():
    outcomes = load_outcomes()
    rows = []
    for rnd, job, d, cmds in trial_rows():
        if rnd not in ROUNDS or (rnd, job) not in outcomes:
            continue
        o = outcomes[(rnd, job)]
        trial = next(Path(f'{rnd}/jobs/{job}').glob('*__*'))
        validity = json.loads((VALIDITY/f"{o['task']}.json").read_text())
        issue = set(validity.get('issue_tests') or [])
        gold_failed = set(validity.get('gold_failed_tests') or [])
        parse = trial/'verifier/parse_result.json'
        failed = set(json.loads(parse.read_text()).get('failed_tests') or []) if parse.exists() else None
        patch_path = trial/'artifacts/logs/artifacts/model_patch.diff'
        patch = patch_path.read_text(errors='replace') if patch_path.exists() else ''
        touched = files(patch)
        scratch = [f for f in touched if _HELPER.search(f.rsplit('/', 1)[-1]) or _HELPER.search(f.split('/', 1)[0])
                   or f == 'change.diff']
        test_log = trial/'verifier/command_test.log'
        log = test_log.read_text(errors='replace') if test_log.exists() else ''
        build_broken = [f for f in scratch if f.rsplit('/', 1)[-1] in log and re.search(
            r'setup failed|build failed|cannot|undefined|redeclared|SyntaxError|ParseError|ImportError|collected 0', log)]
        fv = d.get('final_verification') or {}
        checkpoint_diff = next((r.get('stdout') or '' for r in fv.get('records', []) if r.get('name') == 'diff'), None)
        steps_after = None
        submits = [i for i, (c, _) in enumerate(cmds) if 'submit' in norm(c).lower() and 'COMPLETE_TASK' in c]
        if submits:
            steps_after = len(cmds) - 1 - submits[0]
        repo_tests = [c for c, _ in cmds if kind(c) == 'test' and not SCRATCH_CMD.search(norm(c))]
        request = [s['thinking'].get('request_sec') for s in d['steps'] if isinstance(s.get('thinking'), dict)
                   and s['thinking'].get('request_sec') is not None]
        rows.append({
            'round': rnd, 'task': o['task'], 'success': o['success'], 'class': o.get('class'),
            'stop': d.get('stop_reason'), 'steps': len(cmds), 'seconds': o.get('seconds'),
            'issue_tests': len(issue),
            'issue_failed': None if failed is None else len(failed & issue),
            'regressions': None if failed is None else sorted(failed - issue - gold_failed),
            'scratch': scratch, 'scratch_breaks_tests': build_broken,
            'repo_test_runs': len(repo_tests),
            'checkpoint_changed_patch': None if checkpoint_diff is None else checkpoint_diff.strip() != patch.strip(),
            'steps_after_first_submit': steps_after,
            'request_sec_median': round(median(request), 1) if request else None,
        })
    Path('outcomes-anatomy.json').write_text(json.dumps(rows, indent=1))
    fails = [r for r in rows if not r['success'] and r['issue_failed'] is not None]
    print(f'trials {len(rows)}, solved {sum(r["success"] for r in rows)}, failed with verifier output {len(fails)}')
    kinds = Counter()
    for r in fails:
        reg, iss = bool(r['regressions']), r['issue_failed'] > 0
        kinds['issue tests fail + regressions' if reg and iss else 'regressions only' if reg
              else 'issue tests fail only' if iss else 'nothing failed?'] += 1
    print('failed trials by what fails:', dict(kinds))
    print('issue tests fixed share in failed trials (median):',
          median([1 - r['issue_failed'] / r['issue_tests'] for r in fails if r['issue_tests']]))
    print('trials with scratch in patch:', sum(bool(r['scratch']) for r in rows),
          '| solved among them:', sum(bool(r['scratch']) and r['success'] for r in rows),
          '| scratch named in a failing test log:', sum(bool(r['scratch_breaks_tests']) for r in rows))
    for label, group in (('solved', [r for r in rows if r['success']]), ('failed', [r for r in rows if not r['success']])):
        print(f'{label}: ran repo tests in {sum(r["repo_test_runs"] > 0 for r in group)}/{len(group)}, '
              f'median runs {median([r["repo_test_runs"] for r in group]) if group else None}, '
              f'checkpoint changed patch {sum(bool(r["checkpoint_changed_patch"]) for r in group)}, '
              f'stops {dict(Counter(r["stop"] for r in group))}')
    print()
    print(f'{"round":14} {"task":8} ok {"stop":10} st  issue_fail  regr  scratch  tests  cp_chg  s/req')
    for r in sorted(rows, key=lambda r: (r['task'], r['round'])):
        print(f'{r["round"][:14]:14} {r["task"]:8} {"Y" if r["success"] else "-"}  {str(r["stop"])[:10]:10} {r["steps"]:3} '
              f'{str(r["issue_failed"])+"/"+str(r["issue_tests"]):>10}  {len(r["regressions"] or []):4}  '
              f'{len(r["scratch"]):7}  {r["repo_test_runs"]:5}  {str(r["checkpoint_changed_patch"])[:5]:6}  {r["request_sec_median"]}')


if __name__ == '__main__':
    main()
