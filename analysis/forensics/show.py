import json, sys, glob
sys.path.insert(0, sys.argv[3])
from loops import norm, kind
p = glob.glob(sys.argv[1] + '/*/agent/react-bash-trajectory.json')[0]
d = json.load(open(p)); lo, hi = map(int, sys.argv[2].split(':'))
for s in d['steps'][lo:hi]:
    a = s.get('assistant') or {}
    calls = a.get('tool_calls') or []
    c = json.loads(calls[0]['function']['arguments']).get('command', '') if calls else '<none>'
    out = (s.get('tool_results') or [{}])[0].get('content', '')
    say = (a.get('content') or '').strip().replace('\n', ' ')
    print(f"{s['step']:3} [{kind(c)[:5]}] {norm(c)[:110]}")
    if say: print(f"      say: {say[:170]}")
    print(f"      out: {out.replace(chr(10),' | ')[:150]}")
