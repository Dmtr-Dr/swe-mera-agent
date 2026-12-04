"""Loop analysis of ReactBashAgent trajectories (b0-v9 and r13-steps250)."""
import json, re, sys
from collections import Counter
from pathlib import Path

ROOT = Path(sys.argv[1])
HIST = 12


def norm(cmd):
    c = re.sub(r'^cd /testbed\s*&&\s*', '', cmd.strip())
    c = re.sub(r'\s+', ' ', c)
    return c


def kind(cmd):
    c = norm(cmd)
    if re.search(r"(python3?|php|perl) - <<|cat > |cat <<|sed -i|>\s*\S+\.(go|py|php)\b|apply_patch|git apply|patch -p|str_replace|tee ", c):
        return 'edit'
    if re.search(r'\b(go test|pytest|phpunit|vendor/bin|python3? -m pytest|tox|make test)\b', c):
        return 'test'
    if re.search(r'\b(go build|go vet|php -l|python3? -c|python3? -m py_compile|composer)\b', c):
        return 'build/run'
    if re.search(r'^git (diff|status|log|show|stash|checkout)', c):
        return 'git'
    if re.search(r'\b(grep|rg|find|ls)\b', c):
        return 'search'
    if re.search(r'\b(cat|sed -n|head|tail|nl|awk)\b', c):
        return 'read'
    if re.search(r'^python3? ', c):
        return 'build/run'
    return 'other'


def trial_rows():
    for traj in sorted(ROOT.glob('*/jobs/*/*__*/agent/react-bash-trajectory.json')):
        job = traj.parents[2].name
        rnd = traj.parents[4].name
        d = json.loads(traj.read_text())
        cmds = []
        for s in d['steps']:
            a = s.get('assistant') or {}
            calls = a.get('tool_calls') or []
            if not calls:
                cmds.append(('<no tool call>', ''))
                continue
            try:
                c = json.loads(calls[0]['function']['arguments']).get('command', '')
            except Exception:
                c = '<bad args>'
            out = (s.get('tool_results') or [{}])[0].get('content', '')
            cmds.append((c, out))
        yield rnd, job, d, cmds


def analyse(rnd, job, d, cmds):
    kinds = [kind(c) for c, _ in cmds]
    norms = [norm(c) for c, _ in cmds]
    first_seen = {}
    repeat_in_window = repeat_out_window = 0
    for i, n in enumerate(norms):
        if n in first_seen:
            last = first_seen[n]
            if i - last <= HIST:
                repeat_in_window += 1
            else:
                repeat_out_window += 1
        first_seen[n] = i
    edits = [i for i, k in enumerate(kinds) if k == 'edit']
    tests = [i for i, k in enumerate(kinds) if k == 'test']
    top = Counter(norms).most_common(3)
    return {
        'round': rnd, 'job': job, 'steps': len(cmds), 'stop': d.get('stop_reason'),
        'kinds': Counter(kinds), 'first_edit': edits[0] if edits else None, 'n_edits': len(edits),
        'n_tests': len(tests), 'rep_in': repeat_in_window, 'rep_out': repeat_out_window,
        'top': top, 'kinds_seq': kinds,
    }


if __name__ == '__main__':
    rows = [analyse(*r) for r in trial_rows()]
    for r in rows:
        k = r['kinds']
        print(f"{r['round'][:5]:5} {r['job']:22} {r['stop']:10} st={r['steps']:3} edit1={r['first_edit']!s:4} "
              f"edits={r['n_edits']:3} tests={r['n_tests']:3} read={k['read']:3} search={k['search']:3} git={k['git']:3} "
              f"run={k['build/run']:3} rep_in={r['rep_in']:3} rep_out={r['rep_out']:3}")
        for cmd, n in r['top']:
            if n >= 4:
                print(f"      x{n}: {cmd[:140]}")
