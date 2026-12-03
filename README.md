# Team K chart experiment

## TL;DR

**1. Sync the environment.** Open a terminal in `teamk_experiment` with uv installed.

```sh
uv sync --locked
```

**2. Run the pilot.** Set `SYSEN5300_PROJECT_1` to your OpenAI API key in the
same terminal. The pilot runs all four treatments on T01 (4 runs, 6 model requests).

```sh
uv run runner.py --output pilot --limit 4
```

**3. Run all 48.** Check the plots in `outputs/pilot/` first. This command runs
all 12 tasks × 4 treatments for replicate 1 (72 model requests) and saves them
in `outputs/main/`. It runs T01 again and leaves the pilot untouched.

```sh
uv run runner.py --output main --replicate 1
```

Both runs incur API charges. Add `--dry-run` to either command for a free preview.
Runs are serial by default. Add `--concurrency 4` to run all four treatments
for each task in parallel.

## Environment and offline checks

```sh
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

## Second replicate and run settings

To run the second set of 48 and keep both replicates in `outputs/main/`, use
the same output name.

```sh
uv run runner.py --output main --replicate 2
```

Replicate 1 is the default. Each replicate has 48 runs and 72 model requests.
Container setup and file transfers are separate API operations.
`--concurrency` sets the maximum number of simultaneous runs per task (1–4,
default 1). The next task waits for the current one to finish. Within a run,
generation always finishes before validation. Each record includes the concurrency
setting. Use the same setting across replicates when comparing response times.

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

With concurrent runs, an error stops new model requests. Requests already sent
can still incur charges. The runner waits for them and saves their results.
If a run stops before validation, its status is `cancelled` and its draft and
first-round metrics are retained. Runs that never started keep their old files and scores.

To restart at a failed run, use its original output name and replicate. This
repeats the run from generation and replaces its error record. Copy the failed
folder first if you need its usage for separate accounting.

```sh
uv run runner.py --output main --replicate 2 --start-at r060
```

Add `--limit 1` to repeat only that run. After a parallel batch stops, check
all run IDs for the interrupted task. Later IDs may have completed while
earlier ones were cancelled. Rerun individual unfinished IDs to preserve
completed results, then resume at the first ID of the next task.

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
