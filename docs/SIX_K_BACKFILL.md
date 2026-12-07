# Complete 6-K acquisition and explicit backfill

The v4 producer admits new 6-K/6-K/A filings without earnings-topic routing.
Deploy earnings configuration `eps-openai-luna-v7-v3` first (32 HTML documents,
1,000,000 locally estimated tokens), then the v4 filings release. Model, prompt,
preparation format and event contracts remain unchanged; notification compatibility
does not require a release. Unsupported/oversized snapshots still fail visibly.

Filings CI automatically releases pushes to main. Keep the producer merge until
the earnings deployment is verified. Historical v3 blocked rows stay blocked;
old admitted/frozen work retains its original membership. V4 broad acquisition
cannot satisfy the scheduler's expected-earnings match.

## Backfill scope and prerequisites

Backfill is a separate operator action after deploying and checking new traffic.
Use a reviewed JSON array of canonical accessions, not a ticker scan or an implicit
all-records switch. The initial audit identified 33 v3 EXCLUDE/UNRESOLVED filings;
refresh current state before execution. Do not commit captures, plans or audits.

Stop/wait for the ingestion service before both preview and apply. Record the
verified deployed image URI with its immutable `@sha256:` digest. The tool checks
caller account, task-definition account/region, stopped tasks, exact image and
production environment. A complete strongly consistent artifact-table scan and
per-accession GSI reads guard against existing children. Maintenance assumes no
other operator writes these checkpoints during the operation.

Only unenumerated v3 6-K/6-K/A parents with EXCLUDE/UNRESOLVED decisions, no artifacts,
no publication state and no active terminal/dead-letter markers qualify. Cleared
failure counters/history are retained. Active failures need separate repair first.
The fixed live cutoff still applies and is never widened for backfill.

## Preview and apply

Run from this checkout using its native Python environment. Replace placeholders
with the verified deployment values. These commands are instructions, not evidence
that a deployment or backfill has been performed.

```bash
.venv/bin/python -m scripts.backfill_6k preview \
  --account ACCOUNT_ID --region us-east-1 --profile default \
  --image 'ACCOUNT_ID.dkr.ecr.us-east-1.amazonaws.com/finbot-prod-ingestion@sha256:DEPLOYED_DIGEST' \
  --accessions /private/tmp/finbot-6k-accessions.json \
  --output /private/tmp/finbot-6k-plan-001.json
```

Preview performs reads only. It writes an exclusive mode-0600 checksummed local
plan containing exact deployment and before/after rows. Checksums detect accidental
changes, not malicious tampering. Keep files private and backed up outside Git.

```bash
.venv/bin/python -m scripts.backfill_6k apply \
  --account ACCOUNT_ID --region us-east-1 --profile default \
  --image 'ACCOUNT_ID.dkr.ecr.us-east-1.amazonaws.com/finbot-prod-ingestion@sha256:DEPLOYED_DIGEST' \
  --plan /private/tmp/finbot-6k-plan-001.json \
  --audit /private/tmp/finbot-6k-apply-001.jsonl --execute
```

Apply rechecks the complete selected set before the first write, verifies the
stopped deployment before each record, and uses conditional revision/selection
checks. It fsyncs original evidence before restoring SELECT under v4 and the
canonical ENUMERATE pending index. It preserves every unrelated field, counter,
source timestamp and old failure observation. It never deletes/recreates a filing,
resets retries, changes the cutoff, downloads SEC files or publishes directly.

Each filing is independently conditional: a failure can leave a partially applied
batch. Keep ingestion stopped and inspect the audit. The same reviewed plan with
a new audit filename recognizes exact already-reopened rows after interruption or
a lost acknowledgment. Changed rows/deployments require a fresh preview; never
blindly retry after runtime work has resumed. SDK retries are disabled.

Restart the verified ingestion service to acquire/store/publish normally. Start
with one known earnings filing and one non-earnings filing, inspect their receipts,
then continue the remaining reviewed scope. Normal EPS events generate normal
emails, including historical filings; no suppression or company/quarter deduplication
is introduced. Empty EPS output saves `no_eps_extracted` without an event/email.

The tool never receives, deletes or acknowledges SQS reports. After publication,
use a fresh failed-work preview to acknowledge any matching old resolved report
(including ERIC). The old GLDG report was already acknowledged independently.

No cloud operation has been performed merely by implementing this tool. Model
accuracy evaluation remains in `finbot-filing-evals`; offline tests cover state,
scope, fencing, preservation, restart and explicit failure behavior.
