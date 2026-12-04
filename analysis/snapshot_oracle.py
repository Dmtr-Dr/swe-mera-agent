"""Was a passing patch ever in /testbed during a failed attempt? (2026-11-22)

Analyst-only oracle diagnostic, no model calls. For every failed qwen3.8 attempt of r25-r34
(Flash-Next r29 excluded) it collects the intermediate states of the patch that the trajectory
records in full:
  - checkpoint: the diff the harness captured at the first submit (final_verification.records.diff);
  - agent_diff: the full stdout of a plain `git diff` the agent itself ran (no paths, no pipes).
States equal to the final (already scored) patch are dropped; equal states are kept once.
Both sources cover tracked files only, so new source files of the final patch are appended to the
snapshot and the candidate is flagged `final_new_files`.
Each candidate is scored on the hidden tests by state_snap_eval.sh (Harbor oracle agent, same as E4).
Gold patches and hidden tests are analyst labels only; nothing here reaches an agent.

Usage:
  python3 snapshot_oracle.py extract STATE_DIR OUT_DIR   # STATE_DIR = server-state (local copy of state/)
  python3 snapshot_oracle.py score STATE_DIR OUT_DIR JOBS_DIR
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path

ROUNDS = ['r25-v59-q38', 'r25-v59-q38-sweep', 'r26-v63-q38', 'r26b-v63-q38', 'r28-v67-q38',
          'r30-v73-scope', 'r31-v80-budget', 'r32-v82-modelcard', 'r33-v83-mini']
FAILED = {'f2p_fail', 'p2p_regression', 'agent_error', 'timeout_no_patch'}
PLAIN_DIFF = re.compile(r'^(?:cd /testbed\s*(?:&&|;)\s*)?(?:git status (?:--short|-s|--porcelain)\s*(?:&&|;)\s*)?'
                        r'git (?:--no-pager )?diff(?: HEAD)?(?:\s*\|\s*cat)?\s*(?:2>&1)?'
                        r'(?:\s*(?:&&|;)\s*git status (?:--short|-s|--porcelain))?\s*$')
DIFF_LINE = re.compile(r'^(?:[ +\-@\\]|diff --git |index |new file mode |deleted file mode |similarity |rename |old mode |'
                       r'new mode |Binary files |copy )')
# helper files the agents leave behind; mirrors the harness clean-up idea, used only to skip them
HELPER = re.compile(r'(^|/)(repro|reproduce|scratch|tmp|debug|test_(?:direct|simple|quick|fix|repro)[^/]*|check_[^/]*)'
                    r'(\.[a-z]+)?$|\.(orig|rej|bak)$|(^|/)change\.diff$')


def attempts(state: Path):
    for rnd in ROUNDS:
        for line in (state/'rounds'/rnd/'outcomes.jsonl').read_text().splitlines():
            row = json.loads(line)
            yield rnd, row
    for summary in sorted((state/'r34').glob('r34__*.json')):
        row = json.loads(summary.read_text())
        row.setdefault('trial_dir', None)
        row['job'] = summary.stem
        yield 'r34', row


def trial_dir(state: Path, rnd: str, row: dict) -> Path | None:
    if rnd == 'r34':
        hits = sorted((state/'trials'/row['job']).glob('*/agent'))
        return hits[0].parent if hits else None
    path = state/row['trial_dir'] if row.get('trial_dir') else None
    return path if path and (path/'agent').exists() else None


def split_files(diff: str) -> dict[str, str]:
    """diff text -> {path: block}, blocks start at 'diff --git'."""
    blocks, current, name = {}, [], None
    for line in diff.splitlines(keepends=True):
        if line.startswith('diff --git '):
            if name:
                blocks[name] = ''.join(current)
            m = re.match(r'diff --git a/(\S+) b/(\S+)', line)
            name, current = (m.group(2) if m else line), [line]
        elif name:
            current.append(line)
    if name:
        blocks[name] = ''.join(current)
    return blocks


def diff_part(text: str) -> str:
    """The diff inside a command output: from the first 'diff --git' to the first line a diff cannot hold."""
    start = text.find('diff --git ')
    if start < 0:
        return ''
    lines = []
    for line in text[start:].splitlines(keepends=True):
        if not DIFF_LINE.match(line):
            break
        lines.append(line)
    return ''.join(lines)


def normalize(blocks: dict[str, str]) -> str:
    keep = {p: re.sub(r'^index [0-9a-f]+\.\.[0-9a-f]+.*\n', '', b, flags=re.M)
            for p, b in blocks.items() if not HELPER.search(p)}
    return ''.join(keep[p] for p in sorted(keep))


def snapshots(agent: Path):
    trace = json.loads((agent/'react-bash-trajectory.json').read_text())
    for record in (trace.get('final_verification') or {}).get('records') or []:
        if record.get('name') == 'diff' and str(record.get('return_code')) == '0' and record.get('stdout'):
            yield 'checkpoint', None, record['stdout']
    for path in sorted((agent/'command-results').glob('step-*.json')):
        result = json.loads(path.read_text())
        text = diff_part(result.get('stdout') or '')
        if PLAIN_DIFF.match((result.get('command') or '').strip()) and str(result.get('return_code')) == '0' and text:
            yield 'agent_diff', int(result['step']), text


def extract(state: Path, out: Path):
    out.mkdir(parents=True, exist_ok=True)
    rows, total = [], 0
    for rnd, row in attempts(state):
        if row.get('class') not in FAILED:
            continue
        total += 1
        trial = trial_dir(state, rnd, row)
        if not trial:
            rows.append({'round': rnd, 'job': row['job'], 'task': row['task'], 'class': row['class'], 'note': 'no trial dir'})
            continue
        final_path = trial/'artifacts/logs/artifacts/model_patch.diff'
        final = split_files(final_path.read_text(errors='replace')) if final_path.exists() else {}
        new_source = {p: b for p, b in final.items() if 'new file mode' in b and not HELPER.search(p)}
        seen = {normalize(final)}
        kept = 0
        for source, step, text in snapshots(trial/'agent'):
            blocks = split_files(text)
            appended = sorted(p for p in new_source if p not in blocks)
            blocks.update({p: new_source[p] for p in appended})
            key = normalize(blocks)
            if not key or key in seen:
                continue
            seen.add(key)
            name = f"{row['task']}__{rnd}__{row['job'].split('__')[-1] if rnd == 'r34' else row['job']}__{kept:02d}"
            d = out/'in'/name
            d.mkdir(parents=True, exist_ok=True)
            (d/'fix.patch').write_text(key)
            (d/'task').write_text(row['task'] + '\n')
            meta = {'name': name, 'round': rnd, 'job': row['job'], 'task': row['task'], 'class': row['class'],
                    'stop_reason': row.get('stop_reason'), 'source': source, 'step': step,
                    'final_new_files': appended, 'bytes': len(key), 'sha': hashlib.sha256(key.encode()).hexdigest()[:12]}
            (d/'meta.json').write_text(json.dumps(meta, ensure_ascii=False, indent=1))
            rows.append(meta)
            kept += 1
        if not kept:
            rows.append({'round': rnd, 'job': row['job'], 'task': row['task'], 'class': row['class'], 'note': 'no distinct snapshot'})
    (out/'extract.jsonl').write_text(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in rows))
    cands = [r for r in rows if 'name' in r]
    print(f'failed attempts: {total}; with a distinct snapshot: {len({(r["round"], r["job"]) for r in cands})}; '
          f'candidates: {len(cands)} (checkpoint {sum(r["source"] == "checkpoint" for r in cands)}, '
          f'agent_diff {sum(r["source"] == "agent_diff" for r in cands)})')


def score(state: Path, out: Path, jobs: Path):
    rows = []
    for line in (out/'extract.jsonl').read_text().splitlines():
        meta = json.loads(line)
        if 'name' not in meta:
            continue
        reward = next(iter(sorted((jobs/meta['name']).glob('*/verifier/reward.txt'))), None)
        meta['reward'] = float(reward.read_text().strip()) if reward else None
        rows.append(meta)
    (out/'scored.jsonl').write_text(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in rows))
    for r in rows:
        if r['reward']:
            print('PASS', r['name'], r['source'], r['step'], r['stop_reason'], r['final_new_files'])
    print(f"scored {sum(r['reward'] is not None for r in rows)}/{len(rows)}; "
          f"passing {sum(bool(r['reward']) for r in rows)}; "
          f"attempts with a passing snapshot {len({(r['round'], r['job']) for r in rows if r['reward']})}")


if __name__ == '__main__':
    cmd, *rest = sys.argv[1:]
    {'extract': extract, 'score': score}[cmd](*map(Path, rest))
