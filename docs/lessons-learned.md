# Lessons Learned

Problems and surprises from building and running the pipeline, in the order they came up. Each entry covers what happened, why, and what I did. New entries are added as the run goes on.

## 1. EventBridge Scheduler sends a static payload

**What happened.** The handler derives `snapshot_ts` (and every S3 key) from the scheduled time. EventBridge *rules* put that time in `event["time"]`, but EventBridge *Scheduler* sends whatever static payload you configure, so the handler would have fallen back to "now".

**What I did.** Set the target payload to `{"scheduled_time": "<aws.scheduler.scheduled-time>"}`. The first scheduled run produced the expected key for its hour, which confirmed the payload works.

**Takeaway.** Idempotent keys depend on the trigger carrying its own timestamp. Check what the trigger actually sends before relying on it.

## 2. Same S3 key means overwrite, not append

**What happened.** I ran the test event three times with the same fixed `scheduled_time` and expected the raw file to hold 750 entries. It held 250.

**Why.** S3 objects can't be appended to. Writing to an existing key replaces the whole object, and the deterministic key meant all three runs targeted the same one. Last modified updated each time, and only one file existed after three runs.

**Takeaway.** This is the idempotency design working as intended. The dataset grows by new hourly files, never by appending to one file.

## 3. Parquet column types can differ between files

**What happened.** pandas picks a column's type from each snapshot's data, so a column like `total_volume` is `int64` in an hour where every value is whole and `double` otherwise. Athena needs one type per column across all files, and a mix fails with `HIVE_BAD_DATA`.

**What I did.** Caught this before creating the Athena table (it never failed in a query). Cast all numeric columns to `float64` in the transform, redeployed, and rebuilt the already-written curated files. Athena then read every file without errors.

**Takeaway.** Don't let a library infer types per batch when the downstream reader needs a fixed schema. State the types explicitly.

## 4. Rebuilding curated from raw, and why raw is kept

**What happened.** A few curated files had been written before the type fix. The raw JSON for those hours was untouched, so they could be regenerated.

**What I did.** CloudShell was unavailable (blocked by an account verification issue), so I added a `rebuild_from_raw` mode to the Lambda, triggered only by the event `{"rebuild_from_raw": true}`. It needs read access the role normally lacks, so I attached a temporary read policy, ran the event (3 files rebuilt, 250 rows each), then deleted the policy.

**Takeaway.** Keeping raw next to curated makes transform bugs fixable. Temporary, narrowly scoped permissions beat widening the permanent role.

## 5. Test data labelled as a real hour

**What happened.** My manual tests used a fixed `scheduled_time` of 11:00 UTC, but the data inside was fetched later (the last test ran around 13:24 UTC). The files were labelled as an hourly snapshot that never really happened.

**What I did.** Deleted the 11:00 test files so the dataset contains only real scheduled snapshots. The first real one is 14:00 UTC on 2026-10-28.

**Takeaway.** Test output written to the production path pollutes the dataset. Delete it, or send tests somewhere separate.

## 6. A rate-based schedule counts from creation time

**What happened.** The schedule fires at about two minutes past each hour, not exactly on it, because a rate-based schedule counts from the moment it was created and the start time field was left blank.

**Why it's harmless.** The handler truncates the scheduled time to the hour, so a run at 19:02 writes the 19:00 key.

## 7. Budgets can read differently from the same spend

**What happened.** My two budgets showed different percentages for the same account. The $5 budget excludes the *Credit* and *Refund* charge types, so it counts gross usage; the zero-spend budget has no filter, so it counts net spend after credits.

**What I did.** Confirmed in Cost Explorer (grouped by charge type): Usage $0.00125364, Credit -$0.00125364, Total $0. The gross figure matches the $5 budget's 99.98% remaining.

**Takeaway.** The zero-spend budget stays quiet while credits cover usage, so the $5 budget is the real runaway-cost alarm. Cost Explorer's default view rounds to cents and showed $0.00 everywhere. The table view shows the real digits.

## 8. Athena shows `-` for data scanned on DDL

**What happened.** `CREATE VIEW` showed no data scanned, which looked like missing cost information.

**Why.** DDL reads no data. Scan figures appear only when the view is queried. A `SELECT * FROM latest_snapshot` over 13 files scanned 56.06 KB, and Athena bills a 10 MB minimum per query, so queries at this scale all cost the minimum.

## 9. Budget alert emails showed "Pending" verification

**What I observed.** Early in the run, the notification email on the budgets
showed as pending verification, so alert emails might not have been delivered.

**What I did.** Checked spend manually each week (Cost Explorer by charge
type) in the meantime. Both emails are now verified *(2026-11-04)*.

**Takeaway.** Confirm that an alert channel works before relying on it, and
keep a manual check running until you have.

**Takeaway.** An alert that may not arrive isn't a control. Keep a manual check on a fixed day each week.

## 10. Lambda's Duration metric hides cold-start cost

**What happened.** The Duration metric averaged about 0.92 s per run, but billed
duration averaged about 3.9 s (658,624 ms over 169 runs in Logs Insights).

**Why.** Init time is billed but isn't part of the Duration metric. With an
hourly schedule, nearly every run is a cold start, so init dominates.

**What I did.** Computed GB-seconds from billed duration (about 329 over the
first week at 512 MB) instead of from the metric. Logs Insights query:

    filter @type = "REPORT"
    | stats sum(@billedDuration) as billed_ms, count(*) as runs

**Takeaway.** Read billed duration from the REPORT lines, not the Duration
metric. The cost is still far inside the free tier, but the metric would have
understated it by roughly 4x.

## 11. Count one-off runs separately

**What happened.** Logs Insights showed 169 runs while the Invocations metric
and B1 showed 168 scheduled runs.

**Why.** The extra REPORT line is the one-off `rebuild_from_raw` invocation
(3,989 ms billed), which was real usage but not a scheduled snapshot.

**What I did.** Logged 168 scheduled runs plus 1 rebuild, and split the
GB-seconds (about 327.3 scheduled, 2.0 rebuild).

**Takeaway.** Maintenance and test invocations land in the same logs as
scheduled runs. Separate them in the cost log, or per-run figures drift.

## 12. S3 BucketSizeBytes needs Average or Maximum, not Sum

**What happened.** My first S3 readings were 143.9 MB for the data bucket and
565,815 bytes for the results bucket, which was too high.

**Why.** BucketSizeBytes is one data point per day. A Sum over the week adds
seven daily sizes together instead of giving the current size.

**What I did.** Re-read both buckets with the Maximum statistic and a 1-day
period: 42.9 MB and 1.37 MB. The latest daily point can lag a day behind.

**Takeaway.** For gauge-style metrics (sizes, counts of stored items), pick
Average or Maximum. Sum only makes sense for counters such as requests.

## 13. Confirm which bucket a storage reading came from

**What happened.** A 113,163-byte reading was taken from the S3 metrics graph
and logged against the data bucket. It belonged to the results bucket, which
is a different size, and nothing on screen made that obvious.

**Why.** A metric graph shows whichever bucket and storage type are selected,
so a reading can come from the wrong one without any warning.

**What I did.** Matched the figure against the results bucket's object
listing, which summed to about 109 KB before the 4 Nov check.

**Takeaway.** Before logging a storage figure, check the BucketName and
StorageType on the graph, then confirm it against the object listing for that
same bucket.

## 14. Check what a cost export's rows mean

**What happened.** I described a November row in the cost export as a single
day's usage, and then explained a change in its value as a restatement. The
row is a month-to-date total for the period ending at the export's end date.
The change was just the period growing, and the earlier week's figure had been
correct for its own window.

**Takeaway.** Before reading a row as a day, check what its label groups by.
For a month, the label is the first day of the month and the figure covers
everything from then to the export's end date.

## 15. Validate a metric against a direct count before trusting its trend

**What happened.** Early S3 readings from the metric and from the console's
object total disagreed, and the metric's 4 Nov value looked low against the
next day's. Both could be right at different times, so neither could be used
alone.

**What I did.** Compared the object-level total with the metric on the same
day. They matched in week 3, which made the object total the reference.

**Takeaway.** When two sources disagree, don't pick the one that looks
plausible. Check one against the other on the same day, and record which
method you trust and why.

## 16. Derive expected counts from the schedule's actual boundaries

**What happened.** I planned for 730 snapshots, assuming a final run at 23:00
UTC on 27 Nov. The schedule ended at 23:00:00 and runs fire at about two
minutes past the hour, so the last run was at 22:02:57 and the last snapshot
is 22:00. The real count was 729, which B1 and a direct Athena count confirmed.

**Takeaway.** Work out expected counts from the schedule's end time and its
real offset, not from round numbers. Also expect folder placeholders to
inflate the console's object counts by one.

## 17. A per-service cost export nets credits unless you exclude them

**What happened.** My first by-service exports showed $0 for every service
except S3, which showed a rounding residue of -$0.0000000019. Credits were
netted against each service's usage, so the table looked empty.

**What I did.** Re-exported with credits excluded. It showed gross usage: S3
96.3%, Athena 3.6%, Secrets Manager 0.09%, matching the charge-type total.

**Takeaway.** On a credit-funded account, check whether an export includes
credits before reading it. Reconcile a breakdown against the total.

## 18. CLI access was worth setting up, even though it came late

**What happened.** Most of the build was done through the console. Once CLI
access was working (after an early block that later resolved), bulk
operations that would have been slow or impossible in the console became a
few commands: syncing 729 files to two local backups (`aws s3 sync`),
checking a bucket's real object count and size (`aws s3 ls --summarize`),
and tearing down the ingestion resources in a short, repeatable script
instead of clicking through five separate console pages.

**Takeaway.** For a project with more than a handful of objects, set up CLI
access early. It replaces repetitive console work with commands that can be
copied, checked and re-run.

## 19. Check IAM policies with Access Analyzer before using them

**What happened.** I wrote an explicit Deny on listing `raw/` using `s3:prefix`
and described `raw/` as "denied twice". Access Analyzer's `validate-policy`
flagged it: a Deny on `s3:prefix` only matches requests that send that exact
prefix, so a listing with no prefix or a shorter one would not match it.

**Why it was safe to remove.** The listing Allow already requires the prefix to
match `curated/*`, so any other listing request has no Allow and is refused.
The Deny added nothing and made the policy look stronger than it was.

**What I did.** Removed the statement, kept the object-level Deny on `raw/*`,
and confirmed with tests under the restricted profile that listing the bucket
root and reading `raw/` are both denied.

**Takeaway.** Restrict listing with an Allow that carries a prefix condition,
not a Deny. Run `aws accessanalyzer validate-policy` on every policy, and test
the restrictions with the restricted credentials.