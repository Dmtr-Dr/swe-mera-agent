# Stop Reading, Start Fixing — SWE-MERA Challenge solution

This repository has the agent and serving configuration of a top-three solution to the [SWE-MERA Challenge](https://ods.ai/competitions/swe-mera-challenge). On the public part of the final stage it solved 34 of 53 tasks (pass@1 0.6415). It also has the scripts we used to analyse agent trajectories.

The solution is one ReAct-style agent whose only tool is `bash`. It runs on the open-weight model Qwen3.8-27B-FP8, which vLLM serves on the organizers' GPUs. The model is not fine-tuned and uses no adapters. On top of the official example agent we added three small, deterministic harness mechanisms:

- **Four-step workflow.** The task template's eight-phase methodology is replaced by four steps: locate, edit early, check, review the diff and submit. The issue text and the constraints are kept verbatim (`instruction_rewrite.py`).
- **Forced first edit.** From call 25 on, if no source file has changed, the harness asks for the edit as the next command and quotes the agent's latest diagnosis. It does this at most twice (`edit_budget.py`).
- **Submit checkpoint with sibling functions.** The first submit is deferred once. The agent then sees its diff and the functions in the edited files whose names differ from an edited one in a single part, for example `getArrayNode` / `getMapNode`. No model call is made, and line patterns cover 14 languages (`final_verification.py`, `sibling_check.py`).

The agent also thinks on every turn for the first 20 minutes, using the model card's sampling settings (`thinking_policy.py`), and keeps its full history.

The report describes how the solution evolved over 90 versions, including the ideas that did not help.

## Layout

```
solution/                 the final submission (v90)
  example_stage2/
    submission.yaml       agent: custom_agent, model: qwen38-27b-chat
    custom_agent/         the agent (entry point custom_agent.react_bash_agent:ReactBashAgent)
    inference/Dockerfile  vLLM 0.31 serving Qwen3.8-27B-FP8 (DP=2, 10 sequences per replica, MTP)
  dist/                   the exact ZIP that was submitted, and its SHA-256
  tests/                  CPU-only tests with a mocked model and small local Git repositories
analysis/                 trajectory analysis scripts and the snapshot oracle used in the report
results/platform_runs.csv every scored platform run (version, stage, pass@1, solved of 53)
```

The files in `solution/example_stage2/` are byte-identical to the contents of `solution/dist/v90-qwen38-27b.zip`. Its SHA-256 is `45fa13bbce7a16b755ba69711091061d20772ff9d20529a06771437089787d3e`.

The first line of the Dockerfile still carries a comment inherited from an earlier version ("explicitly non-thinking"). The server default is indeed non-thinking, but the agent turns thinking on per request. We left the comment in place so that the files stay identical to the submission.

## Running the solution

The organizer runner (`run.sh`, `inference/test.sh`) and the public tasks are in the official repository, so they are not copied here.

1. Clone [MERA-Evaluation/SWE-MERA-CHALLENGE](https://github.com/MERA-Evaluation/SWE-MERA-CHALLENGE) and set it up as its README describes (uv, Docker, Harbor).
2. Copy `solution/example_stage2/{submission.yaml,custom_agent,inference/Dockerfile,inference/.dockerignore}` over the baseline's `example_stage2/`.
3. Run `./example_stage2/run.sh --username <name>` on a machine with two 96 GB GPUs. For a different number of GPUs, change `--data-parallel-size` in the Dockerfile.

## Tests

```bash
cd solution
python -m venv .venv && .venv/bin/pip install -r requirements.txt -r requirements-test.txt
.venv/bin/python -m pytest
```

Expected result: 86 passed and 2 skipped. One skipped test compares against the previous version's source tree, which is not shipped here.

## Analysis scripts

`analysis/forensics/` works on Harbor job directories, specifically each trial's `agent/` trajectory and `outcomes.jsonl`:

| Script | What it shows |
|---|---|
| `loops.py`, `loops2.py` | step types, first edit and repeated commands inside and outside the history window |
| `phases.py` | each trial as one line of step codes: read, search, Edit, Test, environment, and so on |
| `edits.py` | the first source edit, environment steps and patch size |
| `failures.py` | one failure type per failed attempt: `infra`, `no_patch`, `scratch_only`, `wrong_place`, `partial`, `wrong_fix` |
| `compare.py`, `outcomes.py` | rounds side by side, and per-attempt test outcomes |
| `show.py` | the steps of one trial with command, model message and output |

`analysis/snapshot_oracle.py` scores the intermediate patch states recorded in failed attempts against the tests of the public Stage I tasks. It answered one question: did a failed attempt ever hold a passing patch? In our data the answer was no.

## Compliance with the challenge rules

- One attempt per task.
- Only patches produced by the agent were submitted.
- No gold patches, evaluation tests or test-specific workarounds were used by the agent.
- The agent runs without network access.
- The sibling patterns are generic syntax rules for each language.

## Citation

> D. Druchinin, "Stop Reading, Start Fixing: A Minimal Open-Weight Agent for the SWE-MERA Challenge," ICSE 2027 Competitions (team report), 2027.

## License

MIT (see `LICENSE`).

The model weights (Qwen/Qwen3.8-27B-FP8) are downloaded during the Docker build and are covered by their own license. The organizer runner and tasks are in the official SWE-MERA repository.
