import json, re, sys
from pathlib import Path
sys.path.insert(0, sys.argv[2])
from loops import trial_rows, norm, kind
outcomes = {}
for f in Path('.').glob('*/outcomes.jsonl'):
    for l in f.open():
        o = json.loads(l); outcomes[(f.parent.name, o['job'])] = o['class']
ENV = re.compile(r'composer (install|update|require)|pip install|go mod (download|tidy)|vendor/bin|which (phpunit|pytest)|ls (-la )?vendor')
SRC_EDIT = re.compile(r"(sed -i|cat > |python3? - <<|tee )(?!.*/tmp/)", re.S)
rows = []
for rnd, job, d, cmds in trial_rows():
    stop = d.get('stop_reason')
    src_edits = [i for i, (c, _) in enumerate(cmds) if kind(c) == 'edit' and '/tmp/' not in c and 'test_' not in c.split('<<')[0] and 'reproduc' not in c]
    env = [i for i, (c, _) in enumerate(cmds) if ENV.search(norm(c))]
    after_edit_reads = 0
    if src_edits:
        e = src_edits[0]
    cls = outcomes.get((rnd, job), '?')
    patch = Path(f'{rnd}/jobs/{job}').glob('*/artifacts/logs/artifacts/model_patch.diff')
    pb = sum(p.stat().st_size for p in patch)
    rows.append((rnd[:5], job, stop, cls, len(cmds), src_edits[0] if src_edits else None, len(src_edits), len(env), pb))
for r in rows:
    if r[2] == 'max_steps':
        print('%-5s %-22s %-10s %-16s steps=%3s first_src_edit=%-4s src_edits=%3s env=%3s patch=%6s' % r)
