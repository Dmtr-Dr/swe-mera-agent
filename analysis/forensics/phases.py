"""Compress each trial into a run-length string of step kinds, and mark restarts / env fights."""
import json, re, sys
sys.path.insert(0, sys.argv[2])
from loops import trial_rows, norm, kind
ENV = re.compile(r'composer (install|update|require)|pip install|go mod (download|tidy|vendor)|go env|GOMODCACHE|GOFLAGS|GOPROXY|vendor/bin|which (phpunit|pytest|go)|apt|curl |wget |pip list|pip show|ls (-la )?vendor')
RESTART = re.compile(r"(start by|let me (explore|understand) the (repository|codebase|structure|issue)|explore the repository|Phase 1|let's start)", re.I)
SYM = {'read': 'r', 'search': 's', 'edit': 'E', 'test': 'T', 'build/run': 'b', 'git': 'g', 'other': 'o'}
only = sys.argv[3] if len(sys.argv) > 3 else 'max_steps'
for rnd, job, d, cmds in trial_rows():
    if (d.get('stop_reason') or '') != only:
        continue
    seq = []
    for i, ((c, out), s) in enumerate(zip(cmds, d['steps'])):
        n = norm(c); say = (s.get('assistant') or {}).get('content') or ''
        ch = SYM[kind(c)]
        if ENV.search(n): ch = 'X'
        if i >= 3 and RESTART.search(say): ch = '!'
        seq.append(ch)
    print(f"{rnd[:5]} {job:22} {''.join(seq)}")
