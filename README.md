# Team K chart experiment

## TL;DR

The commands below use `--concurrency 4` to run one task's four treatments
in parallel. Omit the flag for the default serial execution. B and AB always
finish their own draft before validation.

**1. Sync the environment.** Open a terminal in `teamk_experiment` with uv installed.

```sh
uv sync --locked
```

**2. Run the pilot.** Set `SYSEN5300_PROJECT_1` to your OpenAI API key in the
same terminal. The pilot runs all four treatments on T01 (4 runs, 6 model requests).

```sh
uv run runner.py --output pilot --limit 4 --concurrency 4
```

**3. Run all 48.** Check the plots in `outputs/pilot/` first. This command runs
all 12 tasks × 4 treatments for replicate 1 (72 model requests) and saves them
in `outputs/main/`. It runs T01 again and leaves the pilot untouched.

```sh
uv run runner.py --output main --replicate 1 --concurrency 4
```

The pilot and full batch incur API charges. Add `--dry-run` to preview either for free.

## Run selected tasks

Pass space-separated task numbers in the order you want. This example runs
T01 then T04, with four treatments each (8 runs, 12 model requests).

```sh
uv run runner.py --output test --tasks 01 04 --concurrency 4
```

**Omit `--limit` to run the entire selection.** There is no automatic cap.
With no task selection or starting point, this means all 48 runs in one replicate.

The runner applies these options in order within the chosen replicate.

1. `--tasks` selects and orders tasks. Leading zeros are optional. Omit it
   to include all tasks in template order. Run IDs stay unchanged.
2. `--start-at` skips everything before the specified run ID in that selection.
   The specified run is included.
3. `--limit` caps the total number of remaining runs. Adding `--limit 6` to
   the example above keeps all four T01 runs and the first two T04 runs (Baseline and B).

`--concurrency` controls how many runs can overlap and does not change the total.

## Run all 12 baselines in parallel

```sh
./run_baseline.sh --dry-run
./run_baseline.sh
```

The script runs replicate 1 in `outputs/baseline/` using `--baseline-only
--concurrency 12`. Each task sends one model request as soon as its container
is ready. All 12 can overlap. Add `--replicate 2` for the second replicate or
`--output NAME` to choose a different folder. To reduce the risk of rate
limits, lower the concurrency with `--concurrency 4`.

After an error, check the run statuses. Requests already sent can still
complete and incur charges. Use `--tasks` to repeat only unfinished tasks
with the same output name and replicate.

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

To run the second set of 48, reuse the output name and concurrency setting
from replicate 1. Both replicates will be available in `outputs/main/`.

```sh
uv run runner.py --output main --replicate 2 --concurrency 4
```

Replicate 1 is the default. Each replicate has 48 runs and 72 model requests.
Container setup and file transfers are separate API operations.

For regular experiments, `--concurrency` sets the maximum number of simultaneous
runs (1–12, default 1). Settings 1–4 run one task at a time. Settings 5–12
group up to three selected tasks per batch. The next batch waits for every
run in the current batch, including B and AB validation.

```sh
uv run runner.py --output main --replicate 1 --concurrency 12
```

This runs four batches of 3 tasks × 4 treatments. Each full batch has
12 runs and 18 model requests, with at most 12 requests in flight.
With `--baseline-only`, all selected tasks share one batch.
Concurrency can affect response times, so each `record.json` includes the setting.

`--limit` counts runs. Defaults are `--model gpt-6-luna --reasoning-effort medium
--max-output-tokens 32768` per response. Other models must support the same tools,
image input, structured outputs and explicit cache controls.

| Treatment | Generation | Validation |
|---|---|---|
| Baseline | Task only | None |
| A | Task + A | None |
| B | Task only | B |
| AB | Task + A | B |

Each run has its own 1 GB Code Interpreter container and output folder. Each
request includes the full CSV text, task and common file delivery instructions.

For B and AB, round 2 can start as soon as that run's draft is ready, even if
another treatment is still generating. It reuses the same container and receives
only that run's draft code and PNG. It checks each defect and either keeps the
draft or produces one revised pair. No third request is sent.

## Review and resume

- `outputs/<name>/results.csv` is the scoring table for both replicates. The runner
  leaves scores, `api_cost` and `runtime` blank for later entry.
  The original table remains a template. Do not edit the output table or start
  another batch with the same name while a batch is running.
- Completed runs have `plot.py`, `plot.png` and `record.json` in `outputs/<name>/<run_id>/`.
  B and AB also retain the available draft files.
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

### Errors confined to one run

An HTTP 400 response, including `invalid_prompt`, ends the affected run
immediately for any treatment or round. The runner records `status: failed`
and `http_status: 400`, prints the error and saves it in `error.txt`. It skips
any remaining round without retrying. Earlier drafts and measurements are
retained. Other runs and later batches continue.

A traceback in Code Interpreter logs marks that round `failed`. The terminal,
`error.txt` and `rounds[].error` show the error. Other runs and later batches continue.

- **Baseline or A, or B/AB round 2.** The run ends with `status: failed`.
- **B/AB round 1.** Round 2 receives the traceback and any available draft files,
  even if neither file was produced. It must execute the repaired script and
  deliver both revised files. If successful, the run is `completed` and the
  two round statuses are `failed`, then `completed`. A missing or invalid
  repair leaves the run `failed`. No extra round is added.

Check the top-level `status` in `record.json` for the final outcome. Recovered
runs keep their error log and include both rounds in their usage and runtime.
After all selected runs finish, the runner lists any unresolved failures and
exits with code 1 if any remain.

### Batch interruptions and retries

Preflight errors stop before any run or output changes. Other API errors, network failures and
batch-level errors stop new requests without automatic retries. For other B and
AB runs, the outcome depends on when the interruption occurs.

- **Round 2 pending.** If round 1 succeeds, the runner keeps the draft and
  first-round metrics, skips validation and marks the run `cancelled`.
- **Round 2 already sent.** The runner waits for the response and saves the
  final files and metrics if it succeeds.

Requests already sent can still incur charges. Runs that never started keep
their old files and scores.

To restart a failed run, use its original output name and replicate. This
repeats generation, replaces the error record and clears old scores and costs
only for runs that actually start. Copy the failed
folder first if you need its usage for separate accounting.

```sh
uv run runner.py --output main --replicate 2 --start-at r060 --limit 1
```

The example repeats only `r060`. Check all run IDs in the interrupted batch.
Later IDs may have completed while earlier ones were cancelled. Repeat each
unfinished run with `--limit 1` to preserve completed results. Then resume at
the first ID of the next batch without `--limit`, using the original concurrency.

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
