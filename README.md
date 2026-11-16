# Revailo technical assessment

The [Part 1 walkthrough](#part-1--takeoff-pipeline) runs locally and needs no AWS credentials. The [Part 2 cloud proof](cloud/CLOUD-PROOF.md) records the completed AWS deployment, both executions, the DynamoDB results, and verified teardown. Reviewers can read that evidence without redeploying. To reproduce it in their own AWS account, follow the commands in the proof document.

## Part 2 deployment and teardown

| Stage | Evidence |
| --- | --- |
| Deploy | [Terraform apply added eight resources](cloud/assets/after-terraform-apply.png) · [State after apply](cloud/assets/terraform-state-list-after-apply.png) |
| Verify | [Both executions succeeded](cloud/assets/step-function.png) · [DynamoDB returned three rows after replay](cloud/assets/dynamo-db.png) |
| Tear down | [Terraform destroyed eight resources](cloud/assets/after-terraform-destroy.png) · [Empty state after destroy](cloud/assets/terraform-state-list-after-destroy.png) |

## Part 1 — takeoff pipeline

### Run the before-and-after suites

This submission uses **test-driven development**. I reproduced each defect with a failing regression before changing the application code, then reran the same regression after the fix and ran the full suite to check for unintended changes. The tests use controlled inputs, injected failures, or synchronized workers so they can reproduce specific behavior without relying on chance.

| Directory | Contents | Expected result |
| --- | --- | --- |
| `takeoff-pipeline-before/` | Original backend behavior with the regression tests | **14 failed, 28 passed** |
| `takeoff-pipeline/` | Fixed backend with the same regression cases | **42 passed** |

Run the following in **Windows Command Prompt** from the repository root. I verified the suites with Python 3.13.13 and pytest 9.1.1. Each directory contains its own application, settings, and tests.

**1. Set up the test environment.** Create and activate a local virtual environment, then install pytest into it. The application itself uses the Python standard library. If pytest is already available in your preferred environment, skip this step.

```bat
python -m venv .venv
call .venv\Scripts\activate.bat
python -m pip install pytest==9.1.1
```

**2. Run the before suite.** Change into the original application copy and run its full test suite, including the new regressions. Expect **14 failed, 28 passed** and exit code **1**. The failures reproduce the defects described below, so continue to the next step.

```bat
cd takeoff-pipeline-before
python -B -m pytest -q -p no:cacheprovider --tb=short
```

**3. Run the fixed suite.** From the before folder, switch to its sibling and run the same tests against the fixes. Expect **42 passed** and exit code **0**.

```bat
cd ../takeoff-pipeline
python -B -m pytest -q -p no:cacheprovider --tb=short
```

In both commands, `-B` suppresses Python bytecode files, `-q` keeps the output short, `-p no:cacheprovider` prevents pytest from writing its cache, and `--tb=short` keeps failure traces compact. The `assessment-before-fixes` tag identifies the original failing-test baseline at commit `20b2670`. Commit `28f7ebe` contains the completed application fixes. Git is optional for running either copy. [Assignment](ASSIGNMENT.md) · [Application entry points](takeoff-pipeline/README.md)

**4. Try the CLI (optional).** From the fixed folder, process a synthetic 97-page job at drawing scale 48 using the default in-memory database. The job ID labels this run in the output. Page 97 is deliberately unreadable, so the summary reports successful measurements separately from the failed page.

```bat
python -B -m scripts.run_job --pages 97 --scale 48 --job-id review-demo
```

The fixed smoke run exited **0** and reported `status=complete`, **96 measured pages**, **1 failed page**, and **21,984.04 sq ft** from the fixture.

## Findings ranked by customer impact

The highest-impact issues silently changed quantities. Completion and throttling affected when customers could use the results. The API findings round out the local investigation. The order reflects impact and exposure suggested by the reproduction. Customer job data was unavailable, so incident frequency and attribution are unknown.

To reproduce an individual finding, run its command from **each** of the two application folders. A `tests/file.py::test_name` argument selects that specific test, while `tests/test_completion.py` runs both completion tests in that file. The selected regressions fail in the before copy and pass in the fixed copy. The observations are from the local fixture, where areas are synthetic.

### 1. A retried page could inflate the total

**Observed.** When the first progress publication failed after saving page 1, retrying saved a second **191.30 sq ft** row. Two concurrent deliveries of the same page produced the same outcome. In each case the fixed code went from **2 rows and 2 completed pages to 1 row and 1 completed page**, reducing the stored total from **382.60 to 191.30 sq ft**.

**Why it happened.** The result key included a fresh invocation ID. A retry after a saved result therefore looked like a new result. More pages create more opportunities for a late failure, and workloads with redelivery can hit it even when the measurement service is healthy. The starter storage test inserted the same receipt twice, while the retry test substituted the worker before any storage occurred. The test for distinct invocation receipts still holds because those receipts are useful for tracing attempts.

**Fix.** SQLite enforces one result per `(job_id, page_no)` and commits the result, page state, and counters together. A retry reads the saved measurement and can publish progress again. If progress retries are exhausted, the saved measurement still counts. On opening an older SQLite file, the migration keeps the first result per page, removes later duplicates, and reconciles page state and counts. It cannot determine whether the retained area was originally measured against the right drawing.

```bat
python -B -m pytest -q -p no:cacheprovider tests/test_scheduler.py::test_progress_failure_does_not_double_count_a_saved_page tests/test_worker.py::test_concurrent_deliveries_count_a_page_once
```

### 2. A warm measurement cache could return the wrong drawing’s area

**Observed.** A one-page scale-48 job measured **191.30 sq ft**. The next job had the same sheet size and page count at scale 96 and also returned **191.30**. After the fix, the scale-96 job returned **28.67 sq ft** and the two jobs made **two measurement calls**.

**Why it happened.** The cache key included the set fingerprint and page number, but the fingerprint omitted scale. This affects a different-scale upload that matches an earlier job’s paper size and page count while its cache entry is still warm. A cold run or a genuine repeat of the same input can look healthy. Starter cache tests checked expiry, round trips, and identical re-upload keys. They never warmed the cache with one scale before measuring a second.

**Fix.** The final cache key includes the existing set fingerprint and a versioned digest of the rendered input, which includes scale. The new key bypasses old entries. A controlled re-upload of an identical 500-page set still produced **495 cache hits** and required no additional measurement calls.

```bat
python -B -m pytest -q -p no:cacheprovider tests/test_cache.py::test_jobs_at_different_scales_use_their_own_measurements
```

### 3. A job could finish processing and still be marked stuck

**Observed.** The 97-page case recorded **96 measured pages, one permanent failure, and 960 sq ft** with the controlled measurement of 10 sq ft per usable page. The CLI changed from **exit 1 and `stuck`** to **exit 0 and `complete`**. Both API status and totals changed from `stuck` to `complete` with the failure count preserved. A separate check with **one pending page** still timed out as `stuck`.

**Why it happened.** Completion only counted successful measurements. A permanent failure could leave the job waiting for a success that would never arrive. In the fixture, page 97 is the first intentional render failure. Shorter jobs with no exhausted failures avoid this path. The starter suite tested a small successful job and a permanent page failure separately, without checking the terminal state of a mixed job.

**Fix.** Both scheduler paths settle when successful and permanently failed pages together account for all submitted pages. `complete` means every page has an outcome. The measured-page and failed-page counts tell the customer whether the total is partial.

```bat
python -B -m pytest -q -p no:cacheprovider tests/test_completion.py
```

### 4. Distinct pages could reach measurement with identical input

**Observed.** A 500-page set contains **495 renderable pages**. It previously produced **491 distinct labels and inputs** and now produces **495 of each**. Pages 100 and 199 previously both measured **82.19 sq ft** from the same bytes. With the corrected labels they measured **246.65** and **221.37 sq ft**, respectively.

**Why it happened.** The renderer advanced the letter every 100 positions but used a remainder of 99 for the suffix. It generated identical inputs for pairs 100/199, 200/299, 300/399, and 400/499. The issue is easier to hit in larger sets. The starter test rendered one position twice, which verifies repeatability but misses collisions between positions.

**Fix.** One zero-based calculation assigns A-01 through A-100, then B-01 onward. The five intentionally unreadable pages stay unreadable. This change alters some synthetic fixture values. Previously saved areas still represent their original inputs and would require remeasurement. The renderer continues to produce the same bytes for a shared position across sets that differ only in page count. The set fingerprint keeps their cache entries separate.

```bat
python -B -m pytest -q -p no:cacheprovider tests/test_worker.py::test_renderable_pages_have_distinct_labels_and_measurement_inputs
```

### 5. Overlapping jobs could exceed the account’s measurement limit

**Observed.** Two overlapping six-page jobs completed all **12 measurements** both before and after. Throttles and retries went from **2 each to 0 each**, with **10 peak in-flight calls** in both runs. The same test passed with the legacy runner enabled after the fix.

**Why it happened.** The shipped settings enabled `vision.shared_gate`, but dispatch read `flags.shared_gate`. Separate gates let overlapping jobs compete for the same ten dependency slots. Retries can hide the problem from final job status. An isolated job or a warm cache may never hit it. The starter tests verified a gate’s limit and registry reuse in isolation without submitting jobs through the shipped settings.

**Fix.** The settings loader maps the shipped setting to the flag dispatch reads. Environment overrides still win over file settings, and the canonical spelling wins when both occur in the same source. Both scheduler paths now share the process-wide gate when enabled.

```bat
python -B -m pytest -q -p no:cacheprovider tests/test_limiter.py::test_overlapping_jobs_share_vision_capacity
```

In a separate local probe with an injected 30 ms measurement delay, cold-cache elapsed time was **84.2 ms with per-job gates** and **64.7 ms with the shared gate**. The run traded **four throttles and four retries** for about **56.6 ms of summed caller time acquiring the shared gate**. Warm runs made **zero measurement calls**. These are illustrative timings. The synchronized regression above is the reproducible check for the throttle defect. [Probe details](plan.md#phase-5-evidence--share-the-measurement-gate-across-jobs)

### 6. Concurrent submissions could reject a valid retry

**Observed.** **One of two** simultaneous submissions of the same ID succeeded before the fix. The other raised a SQLite uniqueness error. After the fix, **both** returned the same job ID and **one** background run started.

**Why it happened.** The API checked whether the ID existed and inserted the job in separate operations. Callers could both see no row. This matters for clients retrying while the original request is still being handled. The starter idempotency test submitted twice in sequence.

**Fix.** SQLite chooses the winning insert and creates its page rows in one transaction. Only the winning request starts processing. A replay returns the existing job.

```bat
python -B -m pytest -q -p no:cacheprovider tests/test_api.py::test_concurrent_submissions_of_same_id_are_idempotent
```

### 7. Invalid inputs could silently change the requested job

**Observed.** **3.9 pages became 3**, **scale 48.9 became 48**, and an infinite page count raised `OverflowError`. After the fix, all **three cases** raised `ValidationError`. Separate API checks confirmed invalid requests created **zero job rows**.

**Why it happened.** Converting to an integer before validation removed the fraction. The conversion error for infinity also escaped the handler’s expected exception type. This affects clients that send invalid numeric values. The starter scale test used an unsupported whole number and missed fractions that became allowed values.

**Fix.** Validate that the exact decoded numeric value is finite and integral before converting it. Valid whole numbers such as `48`, `48.0`, and `"4.8e1"` remain accepted.

```bat
python -B -m pytest -q -p no:cacheprovider tests/test_api.py::test_submit_rejects_invalid_integer_fields
```

### 8. The API could report a false UTC timestamp

**Observed.** An instant of **14:00 UTC** appeared as **08:00Z** or **09:00Z** at offsets UTC−6 and UTC−5. Both creation and update timestamps now report **14:00Z** at both offsets.

**Why it happened.** The database saved the deployment’s local clock reading without an offset. The API appended a UTC suffix. This can mislead customers or operations when correlating runs across timezones. The starter test only checked for the suffix.

**Fix.** New rows store an explicit UTC offset. The API interprets older offset-free rows using the configured deployment timezone, while the CLI still displays regional time. Older rows cannot identify which occurrence of a repeated local hour was intended. The parser uses the first occurrence. A fixed timezone fallback also cannot reconstruct historical daylight-saving offsets that were never stored.

```bat
python -B -m pytest -q -p no:cacheprovider tests/test_api.py::test_job_timestamps_report_the_actual_utc_instant
```

### 9. A cached job status could cross database instances

**Observed.** After looking up a **one-page** job in one local database, a separate **two-page** job with the same ID was reported as **one page**. After the fix, each lookup returned its own count.

**Why it happened.** The process-wide status cache used only the job ID. The fault requires more than one database in the same process, matching IDs, and a warm status entry. The starter API tests used one database at a time and did not reuse an ID this way. This establishes a local isolation defect. Production data scope and exposure were unverified.

**Fix.** Cache and background-run tracking now use the database instance and job ID. The local `wait` helper tracks work started through that instance.

```bat
python -B -m pytest -q -p no:cacheprovider tests/test_api.py::test_job_status_cache_is_scoped_to_the_database
```

## Ruled out

The following six checks passed in both copies. They distinguish working components from the interactions that caused the defects.

| Candidate | Evidence |
| --- | --- |
| Summation of clean result rows | Three rows of **10.25 + 20.50 + 30.00** returned **60.75 sq ft** with three measured pages. An empty job returned **0**. Extra rows explain the retry example. |
| Lost increments on the harness’s shared SQLite connection | **32 threads × 25 increments** produced exactly **800** increments. That check isolates counter updates from duplicate page delivery. |
| Re-inserting the identical receipt | The second insert with receipt `r1` left **one row**. The failing retry obtains a different receipt. |
| Unstable rendering of the same page | Two renders of page 4 of the same set produced identical bytes. The collision involved different page positions. |
| A broken semaphore | A gate configured for **3** reached a peak of **3** with **12** callers. The failing configuration gave jobs separate gates. |

Run this command in either pipeline folder to repeat just those checks. Expect **6 passed** in each copy.

```bat
python -B -m pytest -q -p no:cacheprovider tests/test_totals.py tests/test_storage.py::test_increment_done_is_exact_under_contention tests/test_storage.py::test_duplicate_receipt_is_not_stored_twice tests/test_worker.py::test_render_is_stable_for_the_same_page tests/test_limiter.py::test_gate_bounds_concurrency
```

## Production coordination across Lambdas

I would enforce the ten-call limit at a shared admission point for **every caller using the same measurement account**, across jobs, application environments, and Regions that share that account. A Step Functions Map setting limits its own execution. Two Maps capped at ten can still submit twenty calls together.

One implementation is a centrally owned measurement gateway with ten permits per account. All callers route through it, and it releases a permit when the corresponding upstream call is confirmed finished. A distributed implementation can use ten DynamoDB slot records acquired with conditional writes against the same authority. Each permit needs an owner and a bounded lifetime, with owner-checked release. Reclaim a slot only after the prior call is known to have finished or cannot still be in flight. If ownership is uncertain, hold the slot and surface the fault. Measure queue wait, admitted calls, throttles, and retries separately to distinguish demand from service failures.

The SQLite transaction maps to DynamoDB conditional or transactional writes keyed by job and page. A retried Lambda must return or reuse the stored measurement and leave counters unchanged. Completion needs durable terminal page state or counters updated transactionally. Repeated job submissions need a conditional create and a durable way to dispatch the job once. The process-local memo must become a shared, versioned store if measurements should be reused across workers. Reliable progress delivery across restarts needs a durable outbox or queue and deduplication by event identity. Status caching needs a key that includes the relevant tenant or datastore identity and job ID. The pure input validation, UTC conversion, and cache-key calculation can run in each worker. The synthetic renderer belongs to this harness, while real measurement identity must reflect the bytes sent and any options that affect the result.

## Customer-success note

> We found ways a drawing page could be counted twice or use an area calculated from a different scale. We also found why some jobs could appear stuck after every page had been handled. We’ve verified corrections in testing.
>
> When the corrected version is available, rerun a drawing set you use often and check that the number of measured pages matches what you expected. Review any pages listed as unreadable before using the total, because their area is missing. If you rely on a previous total, rerun that set before using it for a purchase or bid. If a new result still looks wrong or takes unusually long, send us the job ID and the pages you checked so we can trace what happened.

## Confidence and next check

I’m confident in the local reproductions and the behavior of the fixes in the tested cases. I cannot say the findings explain every report or establish which previous jobs were affected. The morning pattern remains a hypothesis about overlapping work and cold caches. The local progress retry also has no durable delivery across a process restart. Historical timestamps without an offset and historical measurements without trustworthy input identity may need separate review.

I would next compare a slow morning with a normal period and trace a reported job from rendered input through cache lookup, dependency call, stored page rows, and the total shown to the customer. I would look for overlap, cache hits, throttles, distinct measured pages, and failed-page coverage. **An incorrect displayed total for a job with verified per-page measurements and exactly one stored result per measured page would change my diagnosis.** I would then compare the reporting response and client display against that same stored snapshot.
