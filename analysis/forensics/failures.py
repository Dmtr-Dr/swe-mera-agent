"""One failure type per failed trial, from the final patch, the trace and the verifier result.

Usage (from server-state/rounds): failures.py . FORENSICS_DIR TASKS_DIR ROUND [ROUND ...]
Types:
  infra          agent_error / infra outcome
  no_patch       nothing changed in the repository when the agent stopped
  scratch_only   the patch has only the agent's own test/debug files, no source change
  wrong_place    source changed, but none of the files the gold patch changes
  partial        some, not all, of the gold source files changed
  wrong_fix      every gold source file changed, issue tests still fail
Gold patches are read only as analyst labels, never shown to an agent.
"""
import json, re, sys
from collections import Counter, defaultdict
from pathlib import Path
sys.path.insert(0, sys.argv[2])
sys.path.insert(0, str(Path(sys.argv[2]).resolve().parents[2]/'swe_mera_v3x/shared'))
from loops import trial_rows, norm, kind  # noqa: E402
from work_ledger import _SCRATCH  # noqa: E402

TASKS = Path(sys.argv[3])
ROUNDS = sys.argv[4:]
NOT_SOURCE = re.compile(r'(^|/)(tests?|testing|spec|__tests__)/|_test\.go$|(^|/)test_[^/]*\.py$|_test\.py$|Test\.php$|'
                        r'\.md$|\.rst$|\.txt$|CHANGELOG|composer\.(json|lock)$|pyproject\.toml$|go\.(mod|sum)$|^change\.diff$')
ENV = re.compile(r'composer (install|update|require|dump)|pip install|go mod (download|tidy|vendor)|go env|GOPROXY|GOFLAGS|'
                 r'vendor/bin|ls (-la )?vendor|which |apt|curl |wget |--version|pip (list|show)')


def files(diff):
    return {m.group(1) for m in re.finditer(r'^diff --git a/(\S+) b/', diff, re.M)}


def is_source(path):
    return not NOT_SOURCE.search(path) and not _SCRATCH.search(path.rsplit('/', 1)[-1])


def profile(cmds):
    kinds = Counter(kind(c) for c, _ in cmds)
    env = sum(bool(ENV.search(norm(c))) for c, _ in cmds)
    n = max(len(cmds), 1)
    return {'read+search': round((kinds['read'] + kinds['search']) / n, 2), 'env': round(env / n, 2),
            'test+run': round((kinds['test'] + kinds['build/run']) / n, 2), 'edit': round(kinds['edit'] / n, 2)}


rows = []
outcomes = {}
for rnd in ROUNDS:
    for line in open(f'{rnd}/outcomes.jsonl'):
        o = json.loads(line)
        outcomes[(rnd, o['job'])] = o
for rnd, job, d, cmds in trial_rows():
    o = outcomes.get((rnd, job))
    if rnd not in ROUNDS or not o or o['success']:
        continue
    patch = next(Path(f'{rnd}/jobs/{job}').glob('*/artifacts/logs/artifacts/model_patch.diff'), None)
    touched = files(patch.read_text(errors='replace')) if patch else set()
    gold = {f for f in files((TASKS/o['task']/'solution/fix.patch').read_text()) if is_source(f)}
    source = {f for f in touched if is_source(f)}
    if o['class'] in ('agent_error', 'infra'):
        kind_ = 'infra'
    elif not touched:
        kind_ = 'no_patch'
    elif not source:
        kind_ = 'scratch_only'
    elif not gold & source:
        kind_ = 'wrong_place'
    elif gold - source:
        kind_ = 'partial'
    else:
        kind_ = 'wrong_fix'
    rows.append({'round': rnd, 'job': job, 'task': o['task'], 'lang': o['task'].split('-')[0], 'type': kind_,
                 'stop': d.get('stop_reason'), 'steps': len(cmds), **profile(cmds),
                 'source_files': sorted(source)[:4], 'gold_files': sorted(gold)[:4]})

TYPES = ['infra', 'no_patch', 'scratch_only', 'wrong_place', 'partial', 'wrong_fix']
for rnd in ROUNDS:
    rs = [r for r in rows if r['round'] == rnd]
    solved = sum(o['success'] for (r, _), o in outcomes.items() if r == rnd)
    print(f'\n{rnd}: solved {solved}, failed {len(rs)}')
    for lang in ['go', 'php', 'py', 'all']:
        sub = [r for r in rs if lang == 'all' or r['lang'] == lang]
        c = Counter(r['type'] for r in sub)
        print(f'  {lang:4}', ' '.join(f'{t}={c[t]}' for t in TYPES))
    for t in TYPES:
        sub = [r for r in rs if r['type'] == t]
        if sub:
            mean = {k: round(sum(r[k] for r in sub) / len(sub), 2) for k in ('read+search', 'env', 'test+run', 'edit')}
            stops = Counter(r['stop'] for r in sub)
            print(f'  {t:12} n={len(sub):2} stops={dict(stops)} step mix={mean}')
print('\nper task (round: types of failed attempts)')
by_task = defaultdict(dict)
for r in rows:
    by_task[r['task']].setdefault(r['round'], []).append(r['type'])
for task in sorted(by_task):
    print(f'{task:8}', ' | '.join(f"{rnd[:3]}: {','.join(by_task[task].get(rnd, ['-']))}" for rnd in ROUNDS))
Path('failures.json').write_text(json.dumps(rows, indent=1))
