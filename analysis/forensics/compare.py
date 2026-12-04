"""Side-by-side round metrics: when the agent submits, where it edits, how much it fights the
environment, scratch left in the patch, and how many gold source files its patch touches.

Usage (from server-state/rounds): compare.py . FORENSICS_DIR TASKS_DIR ROUND [ROUND ...]
Gold patches are read only as analyst labels (which files the fix needs), never shown to an agent.
"""
import json, re, sys
from collections import Counter, defaultdict
from pathlib import Path
from statistics import median
sys.path.insert(0, sys.argv[2])
sys.path.insert(0, str(Path(sys.argv[2]).resolve().parents[2]/'swe_mera_v3x/shared'))
from loops import trial_rows, norm, kind  # noqa: E402
from work_ledger import _SCRATCH  # noqa: E402

TASKS = Path(sys.argv[3])
ROUNDS = sys.argv[4:]
HIST = 12
ENV = re.compile(r'composer (install|update|require)|pip install|go mod (download|tidy|vendor)|go env|GOMODCACHE|GOFLAGS|GOPROXY|ls (-la )?vendor|apt|curl |wget |which |--version|pip list|pip show')
NOT_SOURCE = re.compile(r'(^|/)(tests?|testing|spec)/|_test\.go$|(^|/)test_[^/]*\.py$|Test\.php$|\.md$|\.rst$|\.txt$|CHANGELOG|composer\.json$|pyproject\.toml$|go\.(mod|sum)$')


def files(diff_text):
    return {m.group(1) for m in re.finditer(r'^diff --git a/(\S+) b/', diff_text, re.M)}


def gold_sources(task):
    return {f for f in files((TASKS/task/'solution/fix.patch').read_text()) if not NOT_SOURCE.search(f)}


outcomes = {}
for rnd in ROUNDS:
    for line in open(f'{rnd}/outcomes.jsonl'):
        o = json.loads(line)
        outcomes[(rnd, o['job'])] = o
rows = defaultdict(list)
for rnd, job, d, cmds in trial_rows():
    if rnd not in ROUNDS or (rnd, job) not in outcomes:
        continue
    o = outcomes[(rnd, job)]
    patch = next(Path(f'{rnd}/jobs/{job}').glob('*/artifacts/logs/artifacts/model_patch.diff'), None)
    touched = files(patch.read_text(errors='replace')) if patch else set()
    gold = gold_sources(o['task'])
    last, out_window = {}, 0
    for i, (c, _) in enumerate(cmds):
        n = norm(c)
        if n in last and i - last[n] > HIST:
            out_window += 1
        last[n] = i
    edits = [i for i, (c, _) in enumerate(cmds) if kind(c) == 'edit' and '/tmp/' not in c
             and not re.search(r'test_|reproduc|debug', c.split('<<')[0])]
    ledger = d.get('work_ledger') or {}
    rows[rnd].append({
        'task': o['task'], 'success': o['success'], 'stop': d.get('stop_reason'), 'steps': len(cmds),
        'first_edit': edits[0] if edits else None, 'env': sum(bool(ENV.search(norm(c))) for c, _ in cmds),
        'out_window': out_window, 'skips': ledger.get('skipped_commands', 0),
        'removed': len((d.get('scratch_cleanup') or {}).get('removed') or []),
        'scratch_in_patch': sum(bool(_SCRATCH.search(f.rsplit('/', 1)[-1])) or f == 'change.diff' for f in touched),
        'recall': len(gold & touched) / len(gold) if gold else None,
    })


def summary(rs):
    sub = [r['steps'] for r in rs if r['stop'] == 'submitted']
    failed = [r for r in rs if not r['success'] and r['recall'] is not None]
    edits = [r['first_edit'] for r in rs if r['first_edit'] is not None]
    return {
        'trials': len(rs), 'solved': sum(r['success'] for r in rs),
        'solved_by_120': sum(r['success'] and r['steps'] <= 120 for r in rs),
        'stops': dict(Counter(r['stop'] for r in rs)),
        'submit_step_median': median(sub) if sub else None,
        'first_edit_median': median(edits) if edits else None, 'no_source_edit': len(rs) - len(edits),
        'env_steps_mean': round(sum(r['env'] for r in rs) / len(rs), 1),
        'out_window_repeats_mean': round(sum(r['out_window'] for r in rs) / len(rs), 1),
        'ledger_skips': sum(r['skips'] for r in rs), 'scratch_removed': sum(r['removed'] for r in rs),
        'trials_with_scratch_in_patch': sum(r['scratch_in_patch'] > 0 for r in rs),
        'failed_gold_files_none/partial/all': [sum(r['recall'] == 0 for r in failed),
                                               sum(0 < r['recall'] < 1 for r in failed),
                                               sum(r['recall'] == 1 for r in failed)],
    }


for rnd in ROUNDS:
    print(rnd, json.dumps(summary(rows[rnd]), ensure_ascii=False))
print('\nper task: solved | submit steps | gold-file recall of failed trials')
for task in sorted({r['task'] for rnd in ROUNDS for r in rows[rnd]}):
    cells = []
    for rnd in ROUNDS:
        rs = [r for r in rows[rnd] if r['task'] == task]
        steps = ','.join(str(r['steps']) + ('' if r['stop'] == 'submitted' else (r['stop'] or '?')[0]) for r in rs)
        recall = ','.join(f"{r['recall']:.1f}" for r in rs if not r['success'] and r['recall'] is not None)
        cells.append(f"{sum(r['success'] for r in rs)}/{len(rs)} [{steps}] {{{recall}}}")
    print(f'{task:8} ' + ' | '.join(f'{c:34}' for c in cells))
