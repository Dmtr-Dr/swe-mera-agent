import json, re, sys
from collections import Counter
sys.path.insert(0, sys.argv[2])
from loops import trial_rows, norm, kind
gaps = Counter(); env_total = Counter(); restart = Counter(); trials = Counter()
ENV = re.compile(r'composer (install|update|require)|pip install|go mod (download|tidy|vendor)|go env|GOMODCACHE|GOFLAGS|GOPROXY|ls (-la )?vendor|apt|curl |wget |which |--version|pip list|pip show')
RESTART = re.compile(r"(let me (start|begin) by|first, let me (understand|explore|look at the (repository|structure|issue))|let me (explore|understand) the (repository|codebase|structure)|explore the repository)", re.I)
REREAD = re.compile(r"(let me (re-?)?(check|look at|view|read|see) (the )?(current|again)|again|re-?read)", re.I)
for rnd, job, d, cmds in trial_rows():
    stop = d.get('stop_reason') or 'none'
    trials[stop] += 1
    last = {}
    for i, (c, _) in enumerate(cmds):
        n = norm(c)
        if n in last:
            g = i - last[n]
            gaps[(stop, '1-3' if g <= 3 else '4-12' if g <= 12 else '13-30' if g <= 30 else '31+')] += 1
        last[n] = i
        if ENV.search(n):
            env_total[stop] += 1
    for s in d['steps'][12:]:
        txt = (s.get('assistant') or {}).get('content') or ''
        if RESTART.search(txt):
            restart[stop] += 1
print('trials', dict(trials))
for stop in trials:
    row = {b: gaps[(stop, b)] for b in ['1-3', '4-12', '13-30', '31+']}
    print(stop, 'repeat gaps', row, 'env-steps', env_total[stop], 'restart-phrases(after step 12)', restart[stop])
