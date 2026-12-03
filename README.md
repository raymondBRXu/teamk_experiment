# Team K chart experiment

## Set up with uv

With uv installed, run these commands from the `teamk_experiment` directory.

```sh
uv sync --locked
uv run python -m unittest -v
uv run runner.py --output pilot --limit 4 --dry-run
```

This project uses its own `.venv` and `uv.lock`. uv selects Python 3.12 and
can download it if needed. The runner and tests use only the standard library.
No environment activation or API key is needed for the tests or preview.

For live runs, export `SYSEN5300_PROJECT_1` with a key that has access to the
OpenAI Responses and Containers APIs.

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
# Live pilot on T01 with all four treatments
uv run runner.py --output pilot --limit 4

# Full experiment, one replicate at a time
uv run runner.py --output main --replicate 1
uv run runner.py --output main --replicate 2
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
  leaves scores, `api_cost` and `runtime` blank for later entry.
  The original table remains a template. Do not edit the output table or start
  another batch with the same name while a batch is running.
- `outputs/<name>/<run_id>/` contains `plot.py`, `plot.png` and `record.json`.
  B and AB also retain `draft.py` and `draft.png`.
  The runner checks Python syntax and PNG file markers without executing generated code locally.
- `rounds[].input` in the JSON lists the assembled text in request order.
  The dataset, draft code and draft image appear as file references. The JSON
  omits response bodies, encrypted reasoning and validation notes. For B and AB,
  `revised` indicates whether a new pair of files was selected.
- Per-round usage is in `rounds[].metrics` and cumulative usage is in `totals`.
  `output_tokens` includes `reasoning_tokens`. Tool counts and container IDs are
  recorded separately. No monetary cost or billable duration is inferred.
- `totals.runtime` is the sum of server processing times in seconds. Each round uses
  `openai-processing-ms` or, when absent, `completed_at - created_at` at second
  resolution. File transfers are excluded. Missing measurements are null in JSON.
  Cache mode is explicit with no breakpoints. Reported nonzero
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
uv run runner.py --output main --replicate 2 --start-at r060
```

Add `--limit 1` to repeat only that run.

## Reproduce a plot locally

Plots are generated in Code Interpreter. Local rendering is optional.
After reviewing the script, use a temporary folder with a link to the CSV.
Adjust the `--with` packages to match the script's imports. They apply only
to this command and are outside the experiment lockfile.

```sh
work=$(mktemp -d)
cp outputs/pilot/r004/plot.py "$work/"
ln -s "$PWD/data/mpg_frozen.csv" "$work/mpg_frozen.csv"
uv run --with numpy --with pandas --with matplotlib python "$work/plot.py"
echo "$work/plot.png"
```
