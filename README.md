# Team K chart experiment

Run from this directory with Python 3.10+ and the standard library. For live runs, export
`SYSEN5300_PROJECT_1` with a key that has access to the OpenAI Responses and Containers APIs.

## Prepare

- Write generation guidance in `prompts/A.md` and validation criteria in `prompts/B.md`.
  AB uses A in round 1 and B in round 2. `prompts/AB.md` is unused.
- Define defects in B using the column names in `results/results.csv`. To add a subtype,
  add an empty `*_defect` column to the template and describe it in B.
  `final_defect` is reserved for human scoring.
- The runner reads T01–T12 from `task.md` and checks the SHA-256 of `data/mpg_frozen.csv`.
  It does not use the separate tasks or answer criteria in `tasks.json`.

## Run

```sh
# Preview and offline tests. Neither requires an API key.
python3 runner.py --output pilot --limit 4 --dry-run
python3 -m unittest -v

# Live pilot on T01 with all four treatments
python3 runner.py --output pilot --limit 4

# Full experiment, one replicate at a time
python3 runner.py --output main --replicate 1
python3 runner.py --output main --replicate 2
```

Replicate 1 is the default. Each replicate runs serially in template order, with
48 runs and 72 model requests. Container setup and file transfers are separate API operations.
`--limit` counts runs. Defaults are `--model gpt-6-luna --reasoning-effort medium
--max-output-tokens 32768` per response. Other models must support the same tools,
image input, structured outputs and explicit cache controls.

| Treatment | Generation | Validation |
|---|---|---|
| Baseline | Task only | None |
| A | Task + A | None |
| B | Task only | B |
| AB | Task + A | B |

Each run gets a new 1 GB Code Interpreter container with the original CSV. Each
request includes the full CSV text, task and common file delivery instructions.
Validation reuses the container and receives the actual draft code and PNG as
text and image inputs. It reports each draft defect and either keeps the original
files or produces one revised pair. No third request is sent.

## Review and resume

- `outputs/<name>/results.csv` is the scoring table for both replicates. The runner
  fills only `runtime`. Enter scores and `api_cost` here after the batch finishes.
  The original table remains a template. Do not edit the output table or start
  another batch with the same name while a batch is running.
- `outputs/<name>/<run_id>/` contains `plot.py`, `plot.png`, a copy of the CSV,
  and `record.json`. B and AB also retain `draft.py` and `draft.png`.
  The runner checks Python syntax and PNG file markers without executing generated code locally.
- The JSON contains the exact request bodies (including the encoded draft image),
  returned responses, per-round metrics and totals. Model self-checks stay in JSON.
  `output_tokens` includes `reasoning_tokens`. Tool counts and container IDs are
  recorded separately. No monetary cost or billable duration is inferred.
- Runtime is the sum of server processing times in seconds. Each round uses
  `openai-processing-ms` or, when absent, `completed_at - created_at` at second
  resolution. File transfers are excluded. Missing measurements are null in JSON
  and blank in CSV. Cache mode is explicit with no breakpoints. Reported nonzero
  cache reads or writes stop the experiment.

Reusing an output name replaces only runs actually started and clears their old
scores and costs. Errors stop the batch without automatic retries. The terminal
and the failed run's `error.txt` identify the run and stage. Completed rounds stay
in the JSON, so totals on a failed run can be partial. Preflight errors stop
before any run or output changes.

To restart at a failed run, use its original output name and replicate. This
repeats the run from generation and replaces its error record. Copy the failed
folder first if you need its usage for separate accounting.

```sh
python3 runner.py --output main --replicate 2 --start-at r060
```

Add `--limit 1` to repeat only that run.
