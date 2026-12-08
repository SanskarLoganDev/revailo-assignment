# Revailo assessment walkthrough and implementation plan

## 1. Start with the building, the drawings, and the numbers

Imagine a contractor bidding to install flooring in a small office. The contractor needs to know how much flooring to buy before deciding what to charge. An **estimator** is the person who turns the drawings and project requirements into an expected cost.

1. **Read the plan set.** A plan set is a collection of drawings for one project. One sheet might show the layout of the first floor, another the second floor, and others details such as walls or electrical work.
2. **Take off the quantities.** A **quantity takeoff** means counting or measuring what the job requires from those plans. Count 12 doors, measure 80 linear feet of baseboard, or calculate 1,200 square feet of flooring. The word “takeoff” here refers to taking those quantities from the drawings.
3. **Turn quantities into an estimate.** At $4 per square foot, 1,200 square feet of flooring gives $4,800 in material cost. The estimator would also account for things like labor and waste. The takeoff supplies the quantities used in that calculation. [Procore’s construction takeoff overview](https://www.procore.com/library/construction-material-takeoff)

**Drawing scale** tells you how a distance on the page translates to a distance in the building. At ¼ inch = 1 foot, a room drawn 3 inches by 4 inches represents a room 12 feet by 16 feet, or 192 square feet. In this repository that scale is represented by `48` because one inch on the drawing represents 48 real-world inches. `ARCH_D` is a paper-size label, a separate input from scale.

### Which step Revailo models

Revailo describes a service that accepts plan sets of 1 to 500 pages and measures every page. The repository implements a **local simulation of the measurement workflow**. Give it the number of pages, scale, and sheet size, and it creates synthetic page data. Its simulated measurement service returns a repeatable area for given bytes. The generated area is test data. The repository has no PDF upload UI, PDF reader, flooring calculation, material ordering, or cost estimation. The simulated application stores per-page square footage, sums it, and exposes job status, progress, and failed-page counts. [Assignment](ASSIGNMENT.md) · [Pipeline README](takeoff-pipeline/README.md)

A **job** is one processing request for a plan set. A **job ID** is its lookup key. An **account** in the complaint is a customer organization. “Larger accounts” describes the customers who complained. The report gives neither their page counts nor their traffic, so larger drawings and heavier simultaneous usage are separate hypotheses to test. “Feels off” means users doubt the figures, with no known job or correct total to compare. Green dashboards say existing checks reported healthy. They provide no comparison between an individual drawing and its returned measurement. The release timing gives a lead, and there is no production job trace here to establish causation.

## 2. What the assessment asks you to deliver

### Part 1 — Investigate and fix the local pipeline

The scenario gives you a vague customer complaint and a passing starter suite. Your task is to make the problems observable, rank the confirmed findings by customer impact, and fix them. A good result explains how a job can return a wrong or incomplete total, or take longer, even when the function that measures a page behaves as specified.

For **each confirmed finding** include the following.

1. A regression test that fails on the original code and passes after the fix. A regression test is a repeatable check for the specific failure.
2. The fix and a short explanation of what caused the symptom, which inputs or workloads trigger it, why some users would see it, and what the existing tests failed to cover.
3. Exact commands for the original and fixed runs and a measured before/after value. For example, “one logical page produced two rows before and one after” is evidence. Only the original-side measurement has been collected in this walkthrough.

The report also needs a **Ruled out** section with the evidence for each dismissal, a short customer-success note written for customers who need to decide whether to trust the next number, and an honest confidence statement. Include what remains uncertain, the next check you would run, and one observation that would make you revise your diagnosis. For example, a production trace showing the correct page data, one correct stored result per page, and an incorrect API total for the same snapshot would shift attention to reporting or the client.

Treat `takeoff/services/vision.py` as a dependency you cannot edit. Keep the memo, progress updates, and feature flags useful. A feature shutdown only counts as a fix if you can justify retiring the feature. The passing suite is a starting point. If an assertion encodes the wrong behavior, change it and explain the reason. Keep the README entry points and signatures working, including `Database`, `run_job`, `api.app.submit_job/get_job/get_totals/wait`, `render.render_page`, `schemas.build_job`, `memo.clear`, `totals.job_total`, and `vision.SERVICE`. Preserve the CLI route as well. [Assignment](ASSIGNMENT.md) · [Pipeline README](takeoff-pipeline/README.md)

### Part 2 — Deploy a separate, small AWS exercise

**Terraform** describes the cloud resources so you can create and remove them reproducibly. **AWS Step Functions** runs the workflow. Its **Map** state takes an array and runs the same step for each item. **AWS Lambda** runs a small function for one page. **DynamoDB** stores the rows. The exercise uses a **Standard** Step Functions workflow with input such as `{"job_id":"demo-123","pages":[1,2,3]}`. Its worker computes `page_no * 10` square feet and stores one row per combination of job ID and page number. [Assignment](ASSIGNMENT.md) · [AWS Map documentation](https://docs.aws.amazon.com/step-functions/latest/dg/state-map.html)

Both executions must reach `SUCCEEDED`. The second execution has a **new execution name** and the **same job ID and pages**. The execution name identifies the workflow run. The job ID identifies the data. Query DynamoDB by the job ID after each run. In both queries you should see exactly the following three items. Repeating work without changing its final stored effect is called **idempotency**.

| Job ID | Page number | Area in sq ft |
| --- | ---: | ---: |
| `demo-123` | 1 | 10 |
| `demo-123` | 2 | 20 |
| `demo-123` | 3 | 30 |

Terraform must manage the state machine, Lambda, on-demand table, scoped IAM permissions and roles, and any log group you create. IAM is AWS’s system for controlling who can perform actions on which resources. Output the state machine ARN, its AWS identifier, and the table name. Keep it small and avoid idle-cost infrastructure such as VPC components, NAT gateways, RDS, EC2, and provisioned concurrency. Put Terraform, Lambda code, and the repeatable smoke commands or script under `cloud/` when implementing the exercise.

In `cloud/CLOUD-PROOF.md`, capture the AWS Region and UTC time, commands and relevant output for `terraform fmt -check`, `terraform validate`, and `terraform apply`, both executions and the two queries, then `terraform destroy` and an AWS check that the resources are gone. Record anything unverified and one cloud failure mode you would test next. Screenshots can support the commands and output. Keep AWS keys, secrets, `.terraform/`, and state files out of the submission. Stop at the overall time budget. If something blocks you, the assignment asks you to send the exact error promptly. Be ready to explain the code you submit and debug it live. [Assignment](ASSIGNMENT.md)

## 3. Follow one local job through the code

For a first run, from the repository root in PowerShell, run the following. `-B` suppresses Python bytecode files, and the CLI uses an in-memory database by default.

```powershell
Set-Location takeoff-pipeline
python -B -m scripts.run_job --pages 3 --scale 48 --sheet ARCH_D --job-id learning-demo
```

One observed run finished in 0.02 seconds with `status=complete`, three completed pages, zero failed pages, and **745.46 sq ft over three measured pages**. That is the fixture result for this input. The AWS demo uses its own formula and would produce 30 sq ft on page 3 and 60 sq ft across the three pages.

1. **Accept a job.** The CLI builds an in-memory `Database` and calls `orchestrator.run_job`. Alternatively, Python code can call `app.submit_job(db, {"job_id":"example","total_pages":3,"scale":48,"sheet_size":"ARCH_D"})`. That handler parses and validates the request, creates the job, then starts a background thread so the caller can check progress separately. Direct `run_job` uses the job builder and bypasses API request validation.
2. **Create records and divide the work.** SQLite gets one `jobs` row and three pending `pages` rows. The dispatcher schedules page numbers 1, 2, and 3 in a thread pool. Threads let multiple pages make progress at once. The default pool is 24 worker threads per job. A separate gate controls how many threads enter the measurement call at once.
3. **Prepare one drawing and look for prior work.** The worker records an attempt, then the renderer builds bytes such as `ARCH_D|48|A-01`. The worker checks the measurement memo, an expiring cache that can reuse a result for a re-upload. A cache miss goes through the measurement client and its concurrency gate to the vision fixture. The fixture may reject excess simultaneous calls or time out. A corrupt input such as page 97 fails at rendering.
4. **Save the measurement and update progress.** The worker inserts a result and increments `pages_done` if it inserted a new row. It then attempts to publish progress and marks the page `done`. A temporary failure can cause the dispatcher to repeat the whole page worker. A permanent failure or exhausted retries records a failed page.
5. **Report status and totals.** The completion checker polls the job row. In the starter it marks the job `complete` when `pages_done == total_pages` or `stuck` when polling times out. The API separately reads status from the job row and sums measurement rows for totals. The CLI prints the summary. These are different sources of information, so a status, a row count, and a total can disagree.

The `jobs` table answers “what does the system say about the whole job?” The `pages` table answers “what happened to page 2?” The `results` table answers “what measurements were saved?” A crucial distinction is the identity of a **logical page**, such as `(example, 2)`, versus the identity of an **attempt**, such as the second time the worker tried that page. Keeping attempt IDs for tracing is useful. Adding the area for each attempt makes the total incorrect.

## 4. Repository map

These are the files in the starter checkout. `.git/` is Git’s internal history and bookkeeping. The remaining directories are described below.

### Repository root and `takeoff-pipeline/`

| File or folder | Purpose |
| --- | --- |
| `ASSIGNMENT.md` | Assessment requirements, grading evidence, and constraints for both parts. |
| `.gitignore` | Repository-wide exclusions for common Python caches, virtual environments, build output, and other generated files. |
| `takeoff-pipeline/` | Self-contained Python reproduction. Run its CLI and tests from here. |
| `takeoff-pipeline/README.md` | Local setup, production-to-local mapping, synthetic input rules, and required entry points. |
| `takeoff-pipeline/settings.toml` | Runtime overrides for measurement limits, scheduler timing, retries, caches, and flags. The loader resolves it under `takeoff-pipeline/`. |
| `takeoff-pipeline/pytest.ini` | Points pytest at `tests/`. |
| `takeoff-pipeline/takeoff/__init__.py` | Marks the main package, configures logging on import, and declares the version. |

The directories below are relative to `takeoff-pipeline/`. Each listed `__init__.py` marks its folder as a Python package. The configuration package additionally re-exports the loaded settings.

### `scripts/` — command-line entry

| File | Purpose |
| --- | --- |
| `__init__.py` | Package marker for module execution. |
| `run_job.py` | Parses `--pages`, `--scale`, `--sheet`, `--job-id`, and `--db`, runs the job, prints the summary and elapsed time, and sets the exit code from the job status. |

### `takeoff/api/` — callable request handlers

| File | Purpose |
| --- | --- |
| `__init__.py` | Package marker. |
| `app.py` | Submits a job in the background, looks up job state with a short-lived cache, returns totals, and provides a wait helper. The API path can select the legacy runner. |
| `schemas.py` | Parses input, checks allowed page counts, scales and sizes when strict validation is on, builds a `Job`, and computes the current set fingerprint. |
| `serializers.py` | Formats job rows, timestamps, progress percentage, and totals with display units and rounding. |
| `errors.py` | Maps validation and missing-job errors to HTTP status codes and formats error bodies. |
| `v1.py` | Converts current job and total data to older response shapes. |

### `takeoff/config/` — settings and feature switches

| File | Purpose |
| --- | --- |
| `__init__.py` | Exports the module-level `settings` object. |
| `defaults.py` | Provides built-in configuration values, including display units and default flags. |
| `loader.py` | Merges defaults, the TOML file or `TAKEOFF_SETTINGS`, and finally environment overrides such as `TAKEOFF_FLAGS__SHARED_GATE=true`. Runtime settings load on import. |
| `flags.py` | Reads and snapshots boolean switches from `[flags]`, including the cache, progress events, strict schema, legacy runner, and shared gate. |
| `toml_lite.py` | Parses the small subset of TOML the settings file uses. |

### `takeoff/core/` — shared data and conventions

| File | Purpose |
| --- | --- |
| `__init__.py` | Package marker. |
| `models.py` | Defines `Job`, `PageImage`, `Measurement`, and the invocation’s `PageContext`. |
| `ids.py` | Creates job IDs, invocation IDs, and a result receipt derived from job, page, and invocation. |
| `clock.py` | Supplies UTC, regional wall time, stored timestamps, and a monotonic clock for elapsed intervals. |
| `errors.py` | Defines temporary and permanent failures, including measurement, rendering, storage, validation, and progress errors. |
| `retry.py` | Builds the retry policy from settings and enumerates attempts. |
| `units.py` | Converts square feet to square metres and supplies display labels. |

### `takeoff/scheduler/` — run and finish jobs

| File | Purpose |
| --- | --- |
| `__init__.py` | Package marker. |
| `orchestrator.py` | Creates a job, starts page dispatch, and waits for the completion check. |
| `dispatcher.py` | Starts a thread pool per job, selects a concurrency gate, retries temporary failures, and records failed pages. |
| `completion.py` | Polls job counters and sets the final job status. |
| `backoff.py` | Computes growing waits between attempts, with a cap before optional random variation. |
| `legacy_runner.py` | Holds the earlier runner for rollback. The API flag selects it. It has its own retry loop, per-job semaphore, and completion polling. The documented direct orchestrator path uses the dispatcher. |

### `takeoff/workers/` — handle a single page

| File | Purpose |
| --- | --- |
| `__init__.py` | Package marker. |
| `handler.py` | Wraps the worker in a context with an invocation ID and supplies a Lambda-shaped entry point. |
| `page_worker.py` | Records an attempt, renders the page, reads the memo or calls measurement, saves the result, and updates progress and page state. |
| `render.py` | Generates synthetic bytes and a sheet label and rejects pages outside the set or divisible by 97. |
| `progress.py` | Simulates progress publication and can raise a temporary error after the result is stored. The production analogue is a dashboard subscribed to SNS, AWS’s notification service. |

### `takeoff/services/` — measurement boundary and metrics

| File | Purpose |
| --- | --- |
| `__init__.py` | Package marker. |
| `vision.py` | Models the dependency with deterministic area by input bytes, occasional timeouts, and a hard maximum of 10 simultaneous calls. |
| `vision_client.py` | Calls measurement under a gate, maps throttles and timeouts to retryable errors, and records metrics. The timer includes time waiting at the gate. |
| `limiter.py` | Implements concurrency gates and a process-wide registry so callers can share one gate. |
| `metrics.py` | Collects in-process counters and elapsed-time measurements and exposes snapshots. |

### `takeoff/storage/` — SQLite persistence

| File | Purpose |
| --- | --- |
| `__init__.py` | Package marker. |
| `db.py` | Defines the three tables, opens SQLite, serializes operations on its connection, and provides transactions, queries, and writes. The default database lives in memory. |
| `repo_jobs.py` | Creates the job and its pending pages in one transaction, reads jobs, and updates counters and status. |
| `repo_pages.py` | Tracks attempts and status per logical page. |
| `repo_results.py` | Inserts by receipt, reads results ordered by page, counts rows, and sums area. The starter index on job ID and page number permits multiple receipts for the same page. |
| `migrations.py` | Provides schema-version helpers for a SQLite reporting replica described in the code. The local harness initializes directly from `db.py`. |

### `takeoff/cache/`, `takeoff/reporting/`, and `takeoff/util/`

| File | Purpose |
| --- | --- |
| `cache/__init__.py` | Package marker. |
| `cache/memo.py` | Stores reusable measurements by the current set fingerprint and page number and tracks hits and misses. The default lifetime is one hour. |
| `cache/ttl.py` | Thread-safe expiring dictionary used by the memo and API status cache. TTL is the time a cache entry may live. |
| `reporting/__init__.py` | Package marker. |
| `reporting/totals.py` | Exposes area sum, measurement row count, and page-by-page breakdown. |
| `reporting/summary.py` | Formats the CLI job row, area, memo stats, metrics counters, and regional time. |
| `util/__init__.py` | Package marker. |
| `util/logging.py` | Configures the logging format and returns named loggers. |
| `util/timing.py` | Supplies a stopwatch based on a monotonic clock and converts seconds to milliseconds. |
| `util/compat.py` | Retains older text and dictionary helpers. The current pipeline has no callers for them. |

### `tests/` — checks included with the assessment

| File | Purpose |
| --- | --- |
| `conftest.py` | Supplies a fresh in-memory database, seeds randomness, and resets the memo, metrics, and vision counters. |
| `test_api.py` | Covers submission, status, totals, a repeat submission, missing jobs, and rejected scale values. |
| `test_cache.py` | Covers TTL expiry, storing/retrieving a measurement, and stable memo identity on a re-upload. |
| `test_config.py` | Covers TOML parsing, defaults, file and environment precedence, and an absent flag. |
| `test_limiter.py` | Covers same-name shared gate reuse and the concurrency bound of a gate in isolation. |
| `test_scheduler.py` | Covers a small successful job, backoff, a permanent failure, and retry before success. |
| `test_storage.py` | Covers exact counter increments under contention on one connection, duplicate identical receipts, and page creation/status. |
| `test_totals.py` | Checks sums and counts over known result rows and zero for an empty job. |
| `test_worker.py` | Covers one-page success, corrupt rendering, stable rendering, receipt uniqueness per invocation, and handler invocation. |

## 5. Part 1 implementation options

### Start with evidence and target the customer-visible failures

I ran the three-page CLI example, read all starter files, and ran 24 starter tests with bytecode and pytest’s cache disabled. All 24 passed. I skipped four configuration tests that use temporary directories to honor the single-file constraint. I also ran in-memory probes using the original code and controlled failures. The following order is provisional and reflects impact on quantities and availability. Production prevalence is unknown.

| Finding and observed original behavior | Test and fix options |
| --- | --- |
| **1. Reusing the wrong area.** A one-page set at scale 48 returned **191.30** sq ft. A second job with the same sheet size and count at scale 96 also returned **191.30** from the memo. Direct measurement of the scale-96 rendered bytes returned **28.67**. The key uses a fingerprint that omits scale. Starter tests check same-input reuse and a basic cache round trip. | Run both jobs in one process and assert correct totals, then repeat a truly identical upload and assert a hit. Option A adds scale to the existing fingerprint and keeps the rest of the key. Option B keys the memo by a digest of the actual rendered measurement input, with a version or options in the key if they change the answer. Prefer B after addressing renderer identity. Plan how old production memo keys are invalidated and ensure intentional re-uploads still save calls. |
| **2. A retry can count a page twice.** Force progress publication to fail on the first attempt of a one-page job. It ended `stuck` with **2 attempts, 2 result rows, and 2 completed pages**. Both rows were **191.30** sq ft. Every invocation has a new receipt, so both writes succeed. Existing tests check the same receipt twice or explicitly expect invocation receipts to differ. | Keep the invocation ID for logs. Key the stored business result by `(job_id, page_no)` and atomically insert it, transition page state, and update any denormalized job counter. Test forced notification failure, retry after a successful write, and concurrent deliveries. Option A retries the notification through an already-committed page path using stable event identity. Option B records a pending event in the same transaction and retries publishing it separately. A is smaller locally. B provides durable recovery if the process dies. Decide and document how duplicate rows in existing file-backed databases are detected or reconciled before enforcing uniqueness. |
| **3. A failed page can leave a finished run stuck.** With dependency randomness neutralized and the completion deadline shortened to 0.6 seconds, a **97-page** job had **96 measured pages and 1 failure**, yet returned `stuck`. Page 97 is intentionally unreadable. The completion check only counts successes. Starter tests confirm the render error and the failed counter independently. | Test a 97-page job through CLI and API behavior, and test a genuinely unfinished job that should still time out. Option A checks both success and failure counters once their updates are replay-safe. Option B derives completion from unique terminal page states. Define and test how the API conveys settled jobs with partial results. A compatible starting contract is to retain `complete` for a settled run with explicit failure and coverage fields, and reserve `stuck` for a job with unfinished work. |
| **4. Two positions can render to identical measurement data.** Pages **100 and 199** of the same job both rendered as `ARCH_D\|48\|B-01`. The letter uses division by 100 while the suffix uses a remainder of 99. The fixture sees the same bytes and returns the same area. The starter renderer test renders the same page twice. | Test every renderable position through 500 pages for unique labels and bytes, plus series boundaries and corrupt pages. Choose a documented mapping. A zero-based index `page_no - 1` gives A-01 through A-100, then B-01, but changes some example labels and existing fixture measurements. Clarify the expected labels and document any old result/cache implications. The README also says different page counts identify different sets, while rendered bytes omit page count and the renderer comment favors stable sheet identity on re-upload. Check the intended behavior for shared drawings across sets before changing what the bytes represent. |
| **5. Jobs can compete for all ten measurement slots.** The settings file says `[vision] shared_gate = true`. The code reads `[flags]`, so the effective flag is false and jobs get different gates. With two overlapping six-call groups and the real vision fixture held open, the default path produced **10 successful calls and 2 throttles**. Forcing the shared flag produced **12 successful calls and 0 throttles**, with peak in-flight **10** in both cases. This was a configuration comparison, not a shipped fix. Starter gate tests do not drive the checked-in settings through dispatch. | Test the real configuration and overlapping jobs through the normal entry point. Make the shipped setting and reader agree, explicitly handle legacy config and environment precedence, and preserve the gate setting’s intended semantics. Measure throttle count, retry count, gate wait, and elapsed time separately on cold and warm caches. This demonstrates a plausible source of intermittent delays. Morning-specific behavior needs traffic evidence. |
| **6. The API can label local time as UTC.** `test_job_timestamps_report_the_actual_utc_instant` covers creation and update timestamps. The same **14:00 UTC** instant came back as **08:00Z** with UTC−6 and **09:00Z** with UTC−5. The starter API test only checks the trailing `Z`, so it misses a wrong time presented as UTC. | Write unambiguous UTC timestamps for new rows and define what to do with old naive regional values. Retain the regional CLI display. The tests supply both offsets explicitly so they can run without a system timezone database. |
| **7. Invalid numbers bypass request validation.** `test_submit_rejects_invalid_integer_fields` showed that **3.9 pages became 3**, **scale 48.9 became 48**, and an infinite page count raised **`OverflowError`**. The existing API test rejects an unsupported whole-number scale. It misses fractions that are truncated to valid values. | Reject fractional and non-finite inputs with `ValidationError` before integer conversion. Preserve supported whole-number inputs. The three cases cover page count, drawing scale, and the error path for a number outside the representable range. |
| **8. Job identity breaks in status lookups and simultaneous submissions.** `test_job_status_cache_is_scoped_to_the_database` showed that looking up a **one-page** job caused a separate database's **two-page** job with the same ID to report **one page**. `test_concurrent_submissions_of_same_id_are_idempotent` showed that **one of two simultaneous submissions** raised a SQLite uniqueness error. The existing tests use one database and submit duplicates sequentially. | Scope the cached status to the database and job ID. Make job creation atomic for repeated IDs so both callers can receive the same job and only the creator schedules work. The tests cover two different ways a job ID can be reused. Neither failure has been linked to the original customer complaint. |

Run the phase 6–8 regressions from `takeoff-pipeline/` with `python -B -m pytest -q -p no:cacheprovider tests/test_api.py --tb=short`. The original API behavior produced **7 failed, 4 passed**. Phase 6 accounts for two failures, phase 7 for three, and phase 8 for two.

### Phase 1 evidence — scale-aware measurement memo

From `takeoff-pipeline/`, run `python -B -m pytest -q -p no:cacheprovider tests/test_cache.py`. On the before-fixes baseline (`assessment-before-fixes`, commit `20b2670`), the scale-96 regression failed because the job returned **191.30 sq ft** instead of **28.67 sq ft**. After applying the fix, the cache suite reported **4 passed**. The scale-96 job returned **28.67 sq ft**, and the two different-scale jobs made two measurement calls. The starter re-upload key stability test passed. Running `python -B -m pytest -q -p no:cacheprovider --tb=no` after the phase 1 fix reported **13 failed, 29 passed**, with the remaining failures in phases 2–8.

The fix adds the rendered scale and a version prefix to the existing set fingerprint and page number. If the same key change is applied to the production memo, old entries are bypassed and can expire under the existing TTL policy. The first request for each new key will miss until the cache warms. Previously saved job results need separate investigation if historical correction is required.

### Phase 2 evidence — count each logical page once

From `takeoff-pipeline/`, run `python -B -m pytest -q -p no:cacheprovider tests/test_scheduler.py::test_progress_failure_does_not_double_count_a_saved_page tests/test_worker.py::test_concurrent_deliveries_count_a_page_once`. On `assessment-before-fixes`, both cases saved **2 rows** of **191.30 sq ft** and counted **2 completed pages** for one page. After the fix, both tests passed with **1 row**, **191.30 sq ft**, and **1 completed page**. The full suite reported **11 failed, 31 passed**, with the remaining failures in phases 3–8.

Each result is unique by job ID and page number. SQLite commits the result, page state, and counters together. A retried notification reuses the stored result and can publish progress again. If notification retries are exhausted, the saved measurement still counts as a successful page. This design retries within the existing scheduler and does not persist pending notifications across a process restart.

On first open of an older SQLite file, the migration keeps the first stored measurement for each page, removes later duplicates, and reconciles page state and job counters before the database is used. It preserves the stored job status. The retained value may still reflect a historical wrong-scale cache hit. Recovery of that value would require remeasurement. In temporary SQLite files, I verified migration of a duplicate pair, concurrent writes from two connections, rollback after a failure updating the counter, and a retry after a SQLite write lock. I also verified that two consecutive failed progress publications left one completed page and zero failed pages.

### Phase 3 evidence — settle jobs with failed pages

From `takeoff-pipeline/`, run `python -B -m pytest -q -p no:cacheprovider tests/test_completion.py --tb=short`. Before phase 3, both regressions failed. The CLI exited **1** and the API status and totals both reported `stuck`, even though the job had **96 measured pages and 1 failed page**. After the fix, both tests passed. The CLI exited **0**, the API returned `complete`, and both reported **960 sq ft across 96 measurements** with **1 failed page** in the controlled test. The full suite reported **9 failed, 33 passed**, with the remaining failures in phases 4–8.

Both scheduler paths now use the same completion check. The job settles when successful and permanently failed pages together equal the number of submitted pages. The failure count and measured-page coverage remain visible. A separate API check through the legacy runner returned `complete` for the same partial job, and a job with one page still pending timed out as `stuck`.

### Phase 4 evidence — distinct rendered page inputs

From `takeoff-pipeline/`, run `python -B -m pytest -q -p no:cacheprovider tests/test_worker.py::test_renderable_pages_have_distinct_labels_and_measurement_inputs`. Before phase 4, the test found **491 distinct labels and inputs across 495 renderable pages**. After the fix it passed with **495 of each**. The full suite reported **8 failed, 34 passed**, with the remaining failures in phases 5–8.

Sheet labels now start at A-01, go through A-100, then continue at B-01. Pages 100 and 199 previously shared the input for B-01 and both measured **82.19 sq ft**. They now render as A-100 and B-99 and measured **246.65** and **221.37 sq ft** in a controlled 500-page run. The same five intentionally corrupt positions were rejected.

The memo now uses a versioned digest of the actual rendered bytes within the existing set fingerprint. A seeded old-format entry was bypassed, and an identical re-upload produced **495 memo hits** without further measurement calls. Previously stored results still reflect the renderer used when they were saved. Recomputing them would require remeasurement.

The starter README describes page count as an input to the rendered bytes. In both the starter code and the phase 4 implementation, the count determines which page positions are valid and contributes to the set fingerprint used by the memo. For example, page 100 of a 200-page set and page 100 of a 500-page set produce the same bytes if sheet size and scale match, but their memo keys differ. Phase 4 preserves that behavior. The synthetic labels come from page positions, so the local harness has no sheet metadata for tracking a drawing across insertions or reordering. The starter README is preserved as the baseline description.

### Phase 5 evidence — share the measurement gate across jobs

From `takeoff-pipeline/`, run `python -B -m pytest -q -p no:cacheprovider tests/test_limiter.py::test_overlapping_jobs_share_vision_capacity --tb=short`. Before the fix, two overlapping six-page jobs completed all **12 measurements** but caused **2 throttles and 2 retries**. After the fix, the same test passed with **0 throttles and 0 retries**, still reaching **10 in-flight calls**. It also passed with `TAKEOFF_FLAGS__LEGACY_RUNNER=true`. The full suite reported **7 failed, 35 passed**, with the remaining failures in phases 6–8.

The checked-in file retains `[vision] shared_gate = true`. The loader maps that setting to the flag the scheduler reads and also accepts `TAKEOFF_VISION__SHARED_GATE`. Environment values override file values. If both spellings appear in the same source, `[flags]` or `TAKEOFF_FLAGS__SHARED_GATE` wins, including when it is explicitly false. With no file or override, the existing default remains off. Both scheduler paths use the same process-wide gate when enabled. With the original file restored, `python -B -m pytest -q -p no:cacheprovider tests/test_limiter.py tests/test_config.py` reported **8 passed**.

In a separate local probe with two concurrent six-page jobs, an injected 30 ms measurement delay, and random failures suppressed, these were the observed results. Gate time is the sum across callers. Elapsed time is wall-clock time for both jobs. These timings are illustrative local measurements.

| Gate | Memo | Measurement calls | Throttles | Retries | Time acquiring gate | Elapsed |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Per job | Cold | 12 successful | 4 | 4 | 0.1 ms | 84.2 ms |
| Shared | Cold | 12 successful | 0 | 0 | 56.6 ms | 64.7 ms |
| Per job | Warm | 0 | 0 | 0 | 0.0 ms | 23.9 ms |
| Shared | Warm | 0 | 0 | 0 | 0.0 ms | 21.5 ms |

Cold-cache calls wait at the shared gate instead of hitting the dependency limit and retrying. Warm-cache requests skip measurement and its gate. The complaint's morning pattern still needs production traffic evidence, and separate Lambda processes still need a shared coordination mechanism.

### Phase 6 evidence — report the correct instant in UTC

From `takeoff-pipeline/`, run `python -B -m pytest -q -p no:cacheprovider tests/test_api.py::test_job_timestamps_report_the_actual_utc_instant --tb=short`. Before phase 6, a fixed **14:00 UTC** instant appeared as **08:00Z** with a UTC−6 regional clock and **09:00Z** with UTC−5. After the fix, both cases passed with **14:00Z** in the creation and update fields. The full suite reported **5 failed, 37 passed**, with the remaining failures in phases 7 and 8.

New rows store UTC with an explicit offset. The API converts offset-aware values to UTC and interprets older values without an offset using the configured deployment timezone. A reopened SQLite file containing both formats returned the correct UTC times and listed jobs in chronological order by instant. A separate check confirmed that the CLI still displays regional time.

Legacy values contain no timezone or offset. Interpretation assumes the current deployment timezone matches the one that wrote the row. If clocks repeated a local hour, the parser uses the first occurrence. When regional timezone data is unavailable, the existing fixed UTC−6 fallback cannot recover daylight-saving offsets for older rows that were written with them.

### Phase 7 evidence — validate integer request fields

From `takeoff-pipeline/`, run `python -B -m pytest -q -p no:cacheprovider tests/test_api.py::test_submit_rejects_invalid_integer_fields --tb=short`. Before phase 7, **3.9 pages became 3**, **48.9 became scale 48**, and an infinite page count raised `OverflowError`. All three cases failed. After the fix, all three passed with `ValidationError` for the invalid field. The full suite reported **2 failed, 40 passed**, with the remaining failures in phase 8.

The parser checks the exact decimal value before converting it to an integer. It retains the previous finite numeric range and accepts whole numbers supplied as integers, floats, decimal strings, or scientific notation. I verified that **six invalid submissions** mapped to HTTP 400 without creating a job, including a string fraction close enough to 48 to round to 48 as a float. I also verified **four valid input forms**. The parser sees the already-decoded request, so it cannot recover digits discarded by an upstream JSON decoder.

### Phase 8 evidence — scope status and make submission idempotent

From `takeoff-pipeline/`, run `python -B -m pytest -q -p no:cacheprovider tests/test_api.py -k "status_cache or concurrent_submissions" --tb=short`. Before phase 8, both regressions failed. The second database reported **1 page instead of 2**, and only **1 of 2 simultaneous submissions** succeeded because the other raised a SQLite uniqueness error. After the fix, both regressions passed. The second database returned **2 pages**, and both submissions returned the job with **1 background run**. The full suite reported **42 passed**.

Status caching and run tracking now use the database instance and job ID. Job creation uses SQLite's job ID uniqueness constraint to select the winning request and creates the page rows in the same transaction. Only that request registers and starts processing. A separate probe verified isolation for two independent databases, and a race across two connections to one SQLite file produced **1 winning insert** and one complete set of page rows. The API's `wait` helper tracks work submitted through the same database instance. It is not a cross-process wait mechanism.

### Verify the chain, then write the report

1. **Keep an unchanged baseline.** For the actual assessment, record the starting Git revision. Run the full starter suite from `takeoff-pipeline/` using `python -m pytest -q`. Keep the same new regression checks available to the baseline and fixed code, and record each exact node command such as `python -m pytest -q tests/test_regressions.py::test_retry_saves_one_page_result`. That node is a proposed test name. It does not exist yet.
2. **Use controlled and realistic runs.** Use one-shot failures to reproduce specific retry paths and synchronized callers to reproduce contention. Then run representative jobs of 1, 96, 97, 120, and 500 pages and two overlapping jobs. Compare distinct successful pages, result rows, total area, attempts, failed pages, status, elapsed time, and throttles. Validate warm and cold memo behavior and exercise the API and direct CLI paths. Where applicable, add an existing SQLite file and compare behavior after reopening.
3. **Try to disprove each theory.** Known-result sum `10.25 + 20.50 + 30.00 = 60.75` passed. The starter counter contention check also passed at **800 expected and observed increments** on its single locked connection. These checks support ruling out basic summation over clean rows and lost increments in that exact setup. They leave open duplicate writes, partial commits, and multi-process contention. Compare the same rendered bytes through the real fixture to distinguish wrong inputs and duplicate storage from measurement arithmetic.
4. **Check remaining secondary risks before expanding scope.** The API findings are recorded in phases 7 and 8. Unexpected worker exceptions remain an investigation candidate. Triage by the contract and demonstrated impact.
5. **Write for two audiences.** Give graders the exact commands, numbers, fixes, ruled-out candidates, limitations, and diagnosis-changing observation. For customer success, explain in ordinary language which numbers were affected and how someone can verify their next result. If historical jobs cannot be identified, say so plainly. Avoid promising a historical correction until recovery has been proven.

**Scope options.** Start with the narrow fixes and regressions above. A broader redesign would make page state and result persistence authoritative, move event delivery to a durable queue of pending notifications, and standardize both runners’ paths. That approach can remove several partial-write paths, with a larger migration and compatibility burden. Given the time budget, favor targeted changes with a shared atomic page update where multiple findings require it. The AWS exercise can go first if access is ready and cloud evidence is the scheduling risk. Otherwise, establish the Part 1 reproductions first and reserve a timebox for the cloud run and teardown.

### How this changes when pages run in separate Lambdas

A local gate is a semaphore inside one Python process. Ten jobs or environments that use different processes have independent memory. A Map concurrency limit applies within its own Map execution. Two workflows each allowing ten simultaneous iterations can together attempt twenty calls to the same measuring account. [AWS Inline Map concurrency](https://docs.aws.amazon.com/step-functions/latest/dg/state-map-inline.html)

One production option is a **shared pool of ten permits per measuring-service account**, with every calling environment coordinating through the same authority. DynamoDB conditional acquisition of a slot can enforce ownership. Release after the call, and use owner-checked releases and bounded leases so crashed workers do not leave slots permanently occupied. Reclaim a lease only when the old call can no longer be in flight, or enforce admission at a gateway that can track the call to completion. A second option is one shared measurement queue and a central worker tier with a global cap, provided all callers enter through that tier. Discuss the tradeoffs in Part 1. The small AWS exercise needs neither mechanism.

Use DynamoDB conditional or transactional updates for replay-safe results and progress state. Use durable shared storage for memo reuse and notification recovery when those guarantees cross invocations. The local Python locks, process-level memo, and events cannot provide those cross-Lambda guarantees. The pure renderer logic, cache-key calculation, and UTC conversion can transfer if their inputs and data contracts match.

## 6. Part 2 implementation options and proof sequence

- **Smallest workflow.** Use a Standard workflow with an Inline Map. Read `$.pages` and pass the parent `job_id` with each page number to one Lambda. Use a low explicit Map concurrency and grant the state machine permission to invoke only that Lambda. Grant Lambda permission to write only the results table and to write logs only to its managed log group, if used. The Terraform operator separately needs permissions for provisioning, proof, and cleanup. [AWS Inline Map documentation](https://docs.aws.amazon.com/step-functions/latest/dg/state-map-inline.html)
- **Choose write semantics.** Set `job_id` as the partition key and numeric `page_no` as the sort key. Prefer conditional `PutItem` that inserts only if that exact item is absent, treating only the expected duplicate-condition failure as successful replay. Other failures should remain visible. A simpler unconditional put with the same key and deterministic value gives the same three values today, but can replace an existing item if the payload or function later changes. [DynamoDB conditional write documentation](https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/Expressions.ConditionExpressions.html)
- **Collect real evidence.** In the cloud directory, initialize Terraform, run the format check and validation, and apply. Read the outputs. Start one execution, poll or wait for `SUCCEEDED`, then use a strongly consistent `aws dynamodb query` on the table with `job_id` as the key condition. Assert the exact page/area pairs. Start a second execution with a fresh execution name and identical input, wait for success, then query and assert the same rows. A smoke script can automate the assertions, or exact CLI commands and output can show the same proof. [DynamoDB Query documentation](https://docs.aws.amazon.com/amazondynamodb/latest/APIReference/API_Query.html)
- **Tear down and verify.** Run `terraform destroy` after collecting evidence. Verify the table, function, state machine, managed roles/policies, and any log group are absent using AWS lookups in the selected region and account. Record the region, UTC time, outputs, and anything you could not verify. A next failure case would interrupt a workflow after only some pages were stored and verify that replay fills the missing rows while preserving the existing ones.

## 7. Block architecture diagram

The first diagram groups local Python modules into functional blocks. All of them run in one local process. In the deployed service described by the README, API Gateway and a Lambda front the handlers, a Step Functions distributed Map schedules per-page Lambdas, DynamoDB stores state and memo entries, SSM Parameter Store supplies configuration, and CloudWatch receives metrics.

```text
                     LOCAL REPRODUCTION
 [CLI or Python API caller]
            |
            v
 [Job input and orchestration] ---- creates job and pages ----> [SQLite]
            |
            v
 [Dispatcher: thread pool and retries]
            | one task per page
            v
 [Page worker: render synthetic bytes]
            |
            v
 [Measurement memo lookup] -- miss --> [Vision client and gate]
            |                                      |
            | hit                                  v
            |                         [Vision fixture: area in sq ft]
            |                                      |
            v                                      v
 [Save result and update progress] <---------------+
            |           |
            |           +----> [Progress event simulation]
            v
 [SQLite: jobs, pages, results]
            |
            v
 [Completion checker and reporting]
            |
            v
 [CLI summary or API status and totals]
```

The AWS assignment starts from a JSON job and implements a small, independent path.

```text
 [AWS CLI / smoke script] -- starts and checks --> [Standard Step Functions]
                                                            |
                                                     [Map over pages]
                                                            |
                                                   one invocation per page
                                                            v
 [Query rows by job ID] <---- [DynamoDB results] <---- [Lambda worker]
                              key: job ID + page      area = page x 10

 [Terraform] creates and destroys the workflow, function, table,
             IAM roles and permissions, and any managed log group.
```

## 8. Follow-up task — OCR and save each page’s text to S3

### What the request means

OCR stands for **optical character recognition**. It reads letters and numbers visible in an image and returns them as text. For example, if a picture of page 1 visibly says `FIRST FLOOR` and `OFFICE 101`, the OCR output is a text file with those two lines. The existing Lambda still writes the demo area of `10` to DynamoDB for page 1. The page image, the area row, and the detected text are separate outputs or inputs of the workflow.

The current AWS workflow receives `{"job_id":"demo-123","pages":[1,2,3]}` and ends after `MeasurePages`. Those page numbers identify the work but contain no image data. Start with one genuinely readable PNG per page, uploaded to private S3 before execution. If an upstream application already uploads pages, have it supply those objects using the same key convention. This plan assumes the caller supplies individual pages and that “Google search only” refers to research. AWS hosting does not specify an OCR provider. This plan proposes Amazon Textract. Confirm the provider before implementation if that phrase was intended to require Google Cloud Vision or if the caller has a specific OCR service already.

### Proposed workflow and input

```text
[Caller uploads PNG pages] --------------------------> [Private S3 bucket]
                                                              | source images
[Caller starts Standard Step Functions]                       |
                    |                                         |
              [MeasurePages] -> [Measurement Lambda] -> [DynamoDB areas]
                    |
              [OCR enabled?] -- no --> [Finish original workflow]
                    |
                   yes
                    v
              [OcrPages Map] -> [OCR Lambda reads source from S3]
                                      |               |
                                      |       [Textract DetectDocumentText]
                                      v
                             [S3: job_id_page_number.txt]
```

For an OCR run, the caller starts the state machine with `{"job_id":"ocr-demo","pages":[1,2],"ocr_enabled":true}`. The measurement Map finishes first. The appended Choice sends OCR-enabled jobs to a second Map. Each OCR iteration receives `job_id` and one `page_no`. An input with no `ocr_enabled` field takes the original route. Keep both Map results discarded so the original execution output shape is preserved and images and recognized text stay out of Step Functions state.

| Job and page | Uploaded S3 key | DynamoDB area | Output S3 key |
| --- | --- | ---: | --- |
| `ocr-demo`, page `1` | `inputs/ocr-demo/1.png` | 10 sq ft | `ocr-demo_1.txt` |
| `ocr-demo`, page `2` | `inputs/ocr-demo/2.png` | 20 sq ft | `ocr-demo_2.txt` |

Use a dedicated, private S3 bucket in the same Region as Textract. `DetectDocumentText` can read an S3 object and returns text as `LINE` and `WORD` blocks. Keep each nonempty `LINE` block's text in service response order, join lines with newlines, and upload UTF-8 with content type `text/plain; charset=utf-8`. If a readable page has no detected lines, save an empty text object so a blank page has an explicit result. Use PNG files under 5 MB for the first implementation. The general synchronous Textract quota lists 10 MB, while the `Document` API reference lists 5 MB for S3 input. Synchronous PDF and TIFF inputs are limited to one page. A caller with a multi-page PDF would have to supply individual page images or agree on a separate PDF workflow. [Textract DetectDocumentText](https://docs.aws.amazon.com/textract/latest/APIReference/API_DetectDocumentText.html) · [Textract S3Object](https://docs.aws.amazon.com/textract/latest/APIReference/API_S3Object.html) · [Document API](https://docs.aws.amazon.com/textract/latest/dg/API_Document.html) · [Textract input limits](https://docs.aws.amazon.com/textract/latest/dg/limits-document.html)

### Concurrency, request rate, and retries

**Concurrency** counts work happening at the same instant. **Request rate** counts calls started per second. For example, two executions with a Map cap of one can each start an OCR worker, so there can still be two workers. Even a single worker can make several requests per second if the service responds quickly and the next worker starts immediately. AWS currently lists the default Ohio `DetectDocumentText` quota as **10 requests per second per account in that Region**. Confirm the account's applied quota and available Lambda concurrency in Service Quotas before setting either limit. The old simulated measurement service's ten in-flight limit is unrelated. [AWS Textract quotas](https://docs.aws.amazon.com/general/latest/gr/textract.html) · [Inline Map concurrency](https://docs.aws.amazon.com/step-functions/latest/dg/state-map-inline.html)

| Option | How it works | When to choose it |
| --- | --- | --- |
| Shared DynamoDB slot and paced calls | Use `OcrPages.MaxConcurrency = 1` in each execution. Across executions, workers acquire the same DynamoDB slot with a conditional write. The worker waits at least one second before each call and allows one SDK attempt. Step Functions owns retries. | Implemented for this account. The applied Lambda concurrency quota is 10, below the capacity needed to reserve one function slot. The applied Textract quota is 10 requests per second in Ohio. |
| Reserved Lambda concurrency and paced calls | Use `OcrPages.MaxConcurrency = 1` and reserve one concurrent invocation of the single OCR Lambda. Pace new calls and retry when the Lambda is busy. | A simpler configuration when the account has room to reserve a slot. |
| Shared rate limiter or queue with a paced consumer | Route all callers that share the quota through a single admission authority. Use a shared rate limiter when multiple workers need to run at once, or have a paced queue consumer. If using a queue, the workflow must still wait for the page results before reporting success. | Useful for sustained overlap, higher throughput, or multiple functions or environments sharing the same account and Region quota. |
| Textract asynchronous workflow | Submit the original multi-page PDF and retrieve results when Textract finishes, then group lines by page and write a text object per page. Budget for the separate start, get, and asynchronous-job quotas. | Consider when upstream delivers whole PDFs and page images are unavailable. Adds completion handling and result pagination. |

Each fresh OCR attempt acquires a 60-second lease on the same DynamoDB item before calling Textract. The worker releases the lease after the service responds, with a condition that only the owner can release it. If a network error leaves the outcome uncertain, the lease stays in place until expiry. This lets the demo recover from a stopped Lambda, whose own timeout is 45 seconds. The timer cannot prove how long an upstream call kept running. A production system with an absolute upstream in-flight cap would need confirmation from the upstream service before releasing an uncertain slot. The one-second wait inside the lease keeps this stack's request starts at least about one second apart. Other Textract callers in the account need their own quota headroom or must share admission.

If two jobs arrive together, one holds the slot and the other retries its OCR **Task** with bounded backoff and jitter. The Task also retries transient Textract and S3 errors, including S3 `409`, and Lambda service errors. Missing input, unsupported image, conflicting source, and permissions errors surface in the execution. The workflow timeout defaults to 300 seconds for small batches and can be adjusted based on batch size and retry budget. [Lambda reserved concurrency](https://docs.aws.amazon.com/lambda/latest/dg/configuration-concurrency.html) · [Step Functions error handling and retries](https://docs.aws.amazon.com/step-functions/latest/dg/concepts-error-handling.html) · [SDK retry settings](https://docs.aws.amazon.com/sdkref/latest/guide/feature-retry-behavior.html)

### Build and test sequence

1. **Establish the page contract.** Validate the OCR job ID and positive integer page number before constructing S3 keys. Limit job IDs to 1–64 characters made up of letters, digits, underscores, and hyphens. Treat uploaded input objects as immutable for a job. Upload them with `If-None-Match: *` and use a fresh job ID for corrected drawings. The two sample PNGs under `cloud/assets/` have different large, high-contrast text.
2. **Write the OCR worker and targeted tests.** Add `cloud/lambda/ocr_worker.py`. Stub S3 and Textract in local tests. Verify line extraction and UTF-8 output, blank pages, filenames, missing input, a transient error, and replay. Read the source object's ETag and keep the source key and ETag as metadata on its text object. If the text object already exists with matching source metadata, return success without another Textract call. Reject a metadata mismatch. Use conditional `PutObject(IfNoneMatch="*")` so two deliveries cannot overwrite each other's result. On a `412`, verify the winning object's source metadata before treating the request as a replay. If the execution stops after some pages are written, rerunning with the same job ID and input can reuse saved pages and fill in missing ones. If it stops after Textract replies and before S3 commits the text, replay may call Textract again. [S3 conditional writes](https://docs.aws.amazon.com/AmazonS3/latest/userguide/conditional-writes.html)
3. **Extend Terraform in its current layout.** In `cloud/main.tf`, attach the Choice and OCR Map after `MeasurePages`. Give OCR its own Lambda and IAM role. Package it with `archive_file`, use its ZIP hash for code updates on `terraform apply`, and ignore the generated ZIP in the root `.gitignore`. Add the encrypted private S3 bucket, the DynamoDB gate table, and the OCR CloudWatch log group. Scope storage and log permissions to this stack. Add the OCR function ARN to the workflow's invoke policy, the workflow timeout in `cloud/variables.tf`, and `ocr_bucket_name` in `cloud/outputs.tf`.
4. **Verify compatibility and failure behavior.** Run the existing tests, OCR worker tests, and Terraform format and validate checks. Cover a measurement-only input, one OCR-enabled first run, an identical replay in a new execution, and two overlapping OCR jobs with different IDs. Prove partial recovery with a two-page job using only page 1 initially. With the OCR Map running sequentially, page 1's text should be saved before page 2 fails for missing input. Upload page 2 and replay. Check page 1's `LastModified` and the worker reuse log, then verify page 2 appears. Inspect execution history for a busy slot retry and CloudWatch log timestamps for Textract calls and reused objects. Use page and job IDs for tracing without logging recognized text.

### AWS deployment and smoke test (Windows Command Prompt)

Use the intended test account and Terraform state. Check the plan before applying, especially if there is a running stack. AWS credentials should already be configured through the CLI. Terraform packages both workers on its own. To run the local OCR tests from `cloud`, use `python -m venv .venv`, `.venv\Scripts\python.exe -m pip install -r requirements.txt`, and `.venv\Scripts\python.exe -B -m unittest discover -s tests -v`.

1. **Confirm where Terraform will deploy.** From the repository root, enter `cloud`, check the AWS account, and use the same Region for Terraform and the AWS CLI. Verify the applied Textract and Lambda quotas in the AWS console for this Region.

   ```bat
   cd cloud
   set "AWS_REGION=us-east-2"
   aws sts get-caller-identity --region %AWS_REGION% --no-cli-pager
   ```

2. **Validate, preview, and deploy.** `init` prepares providers, `fmt` and `validate` check the configuration, and `plan` shows the changes. `apply` creates or updates the stack and uploads the Terraform-packaged Lambda code. The prompt lets you confirm the reviewed changes.

   ```bat
   terraform init
   terraform fmt -check
   terraform validate
   terraform plan -var="aws_region=%AWS_REGION%" -out=ocr.tfplan
   terraform apply ocr.tfplan
   for /f "delims=" %A in ('terraform output -raw state_machine_arn') do set "SFN_ARN=%A"
   for /f "delims=" %A in ('terraform output -raw ocr_bucket_name') do set "OCR_BUCKET=%A"
   ```

3. **Upload a sample page and start OCR.** The included PNG contains `FIRST FLOOR` and `OFFICE 101` in large text. `put-object` saves the image under the path the worker expects. The JSON file tells the workflow which job and page to process and enables OCR. `start-execution` returns the ARN for a specific run.

   ```bat
   set "JOB_ID=ocr-demo-%RANDOM%-%RANDOM%"
   set "PAGE_FILE=assets\ocr-page-1.png"
   set "OCR_INPUT=%TEMP%\%JOB_ID%-input.json"
   aws s3api put-object --region %AWS_REGION% --bucket "%OCR_BUCKET%" --key "inputs/%JOB_ID%/1.png" --body "%PAGE_FILE%" --content-type image/png --if-none-match "*" --no-cli-pager
   >"%OCR_INPUT%" echo {"job_id":"%JOB_ID%","pages":[1],"ocr_enabled":true}
   for /f "delims=" %A in ('aws stepfunctions start-execution --region %AWS_REGION% --state-machine-arn "%SFN_ARN%" --name "%JOB_ID%-first" --input "file://%OCR_INPUT%" --query executionArn --output text --no-cli-pager') do set "FIRST_ARN=%A"
   ```

4. **Read the result.** Repeat `describe-execution` until it reaches `SUCCEEDED`, or inspect the failing step if it reports a terminal error. Read the S3 object to verify its contents. Keep the object's metadata to compare with replay. Use the existing DynamoDB smoke commands in `cloud/CLOUD-PROOF.md` to check the area row using the same job ID.

   ```bat
   aws stepfunctions describe-execution --region %AWS_REGION% --execution-arn "%FIRST_ARN%" --query "{Status:status,Error:error,Cause:cause}" --no-cli-pager
   aws s3 cp "s3://%OCR_BUCKET%/%JOB_ID%_1.txt" - --region %AWS_REGION% --no-cli-pager
   aws s3api head-object --region %AWS_REGION% --bucket "%OCR_BUCKET%" --key "%JOB_ID%_1.txt" --query "{Modified:LastModified,ETag:ETag,Source:Metadata}" --no-cli-pager
   ```

5. **Verify replay and overlapping executions.** Start again with the same JSON file and a new execution name. After `SUCCEEDED`, repeat the S3 checks. Expect the same text object and a reuse entry in the OCR worker's logs. Run the two-page partial-recovery case and the overlapping-job case separately. Save the execution statuses, S3 keys and contents, DynamoDB query output, and CloudWatch observations as deployment evidence.

   ```bat
   for /f "delims=" %A in ('aws stepfunctions start-execution --region %AWS_REGION% --state-machine-arn "%SFN_ARN%" --name "%JOB_ID%-replay" --input "file://%OCR_INPUT%" --query executionArn --output text --no-cli-pager') do set "REPLAY_ARN=%A"
   aws stepfunctions describe-execution --region %AWS_REGION% --execution-arn "%REPLAY_ARN%" --query "{Status:status,Error:error,Cause:cause}" --no-cli-pager
   ```

6. **Decide whether the stack stays deployed.** For a temporary test, save proof first. S3 requires an empty bucket for deletion, so remove the tracked test inputs and outputs from the dedicated test bucket, then run `terraform destroy -var "aws_region=%AWS_REGION%"` on the test stack. Use `terraform state list` and AWS lookups to confirm cleanup. If this stack is expected to remain available, leave it running and retain the output bucket and verification details.

### Verified in AWS

- Terraform created 16 resources in Ohio (`us-east-2`). The stack remains deployed. All 42 existing local tests and 11 OCR worker tests passed.
- `ocr-check-ed7caaaa-legacy-first` succeeded with the original measurement-only input. The DynamoDB result was correct, and the OCR bucket had no output for that job.
- `ocr-check-ed7caaaa-demo-first` and `ocr-check-ed7caaaa-demo-replay` succeeded. The text object contained `FIRST FLOOR` and `OFFICE 101`. Its ETag and last-modified time matched after replay.
- `ocr-check-ed7caaaa-partial-missing` failed on the missing second image after saving page 1. After uploading page 2, `ocr-check-ed7caaaa-partial-recovery` succeeded and preserved page 1's object while creating page 2's text.
- Two overlapping two-page executions succeeded, with two shared-slot retries in their execution histories. Across the smoke tests, CloudWatch recorded seven Textract calls and two reuses. The smallest observed gap between Textract call log entries was 1.68 seconds.
