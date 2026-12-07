# Failed-work operator

`scripts/failed_work.py` is an on-demand checkout tool for the custom
`ingestion.work_failed` inbox. It creates no infrastructure, starts no background
consumer and is excluded from the production image. Use the repository's Python
environment and an operator AWS profile. SDK retries are disabled for these
explicit actions; a failed or ambiguous command requires inspection of its audit.

The queue holds reports, not original jobs. DynamoDB checkpoints control runtime
work. SQS receipt handles are temporary and are never persisted for later deletion.
Queue retention is 14 days; keep capture/plan/audit files in private, backed-up
operator storage outside Git and the shared dataset tree. Files are exclusively
created with mode 0600, checksummed where reusable, flushed to disk before changes,
and never overwritten. They contain original reports and checkpoint evidence, not
AWS credentials. Local checksums detect accidental changes; they are not signatures.

## Capture reports

Replace `ACCOUNT_ID` with the account owning the existing resources. The command
verifies the caller account, queue owner and exact queue ARN. It rejects an inbox
that has its own native SQS redrive policy. It does not accept arbitrary queue URLs.

```bash
.venv/bin/python scripts/failed_work.py capture \
  --account ACCOUNT_ID --region us-east-1 --prefix finbot-prod --profile default \
  --limit 50 --output /private/tmp/finbot-failures-capture-001.json
```

Capture explicitly calls ReceiveMessage: it changes receive counts and temporarily
hides reports for up to 120 seconds. It saves original bodies/system attributes,
then restores their visibility. It never deletes messages or changes checkpoints.
If interrupted, messages become visible when their timeout expires. An incomplete
capture is rejected; use a new output filename. Captures are bounded to 1–100
messages and do not promise a complete queue inventory. SQS may return short
batches, no messages or duplicates even when more reports exist.

## Preview current work

```bash
.venv/bin/python scripts/failed_work.py preview \
  --capture /private/tmp/finbot-failures-capture-001.json \
  --output /private/tmp/finbot-failures-plan-001.json --profile default
```

`preview` is also the default action. It makes only identity/queue-attribute reads
and strongly consistent DynamoDB reads; it does not receive queue messages. It
deduplicates stable failure IDs and refuses conflicting contents under one ID.
Invalid messages are counted and retained in the capture, with no eligible action.

| Classification | Meaning |
| --- | --- |
| `resolved` | Matching source/failure evidence proves later publication, or an explicit current-policy exclusion resolves a filing enumeration failure. Eligible for acknowledgment. |
| `retryable` | The exact terminal envelope still matches current durable facts; current selection and parent state permit an explicit operator retry after a deployed fix. This does not reclassify the original error as transient. |
| `pending` | Work has resumed but completion is not proven. Leave its report queued. |
| `review` | Missing, malformed, changed, blocked or unsupported state. No retry/acknowledgment is allowed by the tool. |

All classifications concern upstream acquisition/publication. An acquisition
report can be resolved even if downstream earnings extraction requires review,
as happened with WMT's separate image-pixel bound. This tool never reads or writes
earnings/notification state and never claims SNS acceptance proves inbox delivery.

## Retry selected failures

Fix and deploy the underlying cause first. Copy exact `failure_id` values from
the reviewed plan; repeat `--failure-id` for a bounded selected batch.

```bash
.venv/bin/python scripts/failed_work.py retry \
  --plan /private/tmp/finbot-failures-plan-001.json \
  --failure-id 'FAILURE_ID_FROM_PREVIEW' \
  --reason 'Deployed and verified the fix for this failure' \
  --audit /private/tmp/finbot-failures-retry-001.jsonl --execute --profile default
```

Retry supports filing `ENUMERATE` and artifact `ACQUIRE` failures. `PUBLISH`
failures stay review-only because publication may already have succeeded. Normal
runtime publication recovery remains responsible for its saved event intent.

An `ENUMERATE` failure can also be retried when all four selection fields are
absent: `selection_policy`, `selection_decision`, `selection_reason` and
`selection_checked_at`. Preview reports `enumeration_before_selection`. Some
forms, including 6-Ks, require successful enumeration before normal routing can
decide eligibility. Retry restores enumeration only; it does not write `SELECT`
or remove selection fields. Explicit `EXCLUDE`/`UNRESOLVED`, partial/null selection
metadata and incompatible recorded policies remain review-only. Artifact retry
and parent-readiness requirements are unchanged. Use a fresh preview after a tool
update; a prior review-classified plan does not authorize retry.

The operator rechecks the entire selected preview before the first write. Each
retry then conditionally updates one work record using its revision and original
terminal facts, with a parent-revision condition for artifacts. It restores the
correct pending-work index and removes terminal/dead-letter markers while
preserving cumulative failure/retry counters, latest error observations, selection,
source metadata and original timestamps. The prior full evidence is fsynced into
the audit before the request. The normal worker resumes downloading, publication,
and possible paid downstream extraction/email processing under existing limits.

Retries do not acknowledge queue messages. Each selected work item has its own
transaction; a batch can be partially applied if a later operation fails. Read the
audit and create a fresh preview to distinguish queued, completed, unchanged or
newly failed work. Never reset counters or replay an old plan blindly. Idempotency
tokens identify the exact prepared transaction; they do not replace state checks.

## Acknowledge verified resolutions

After recovery, preview the saved capture again to produce a new plan with current
completion evidence. Use a fresh filename; a pre-recovery plan remains stale.

```bash
.venv/bin/python scripts/failed_work.py preview \
  --capture /private/tmp/finbot-failures-capture-001.json \
  --output /private/tmp/finbot-failures-resolved-001.json --profile default

.venv/bin/python scripts/failed_work.py acknowledge \
  --plan /private/tmp/finbot-failures-resolved-001.json --all-resolved \
  --audit /private/tmp/finbot-failures-ack-001.jsonl --execute --profile default
```

An enumeration report can also become `resolved / upstream_filing_excluded`
when normal routing records an explicit `EXCLUDE` under the current policy after
the reported failure. The original failure stage, time, error and count must
remain unchanged, terminal flags must be cleared, and no enumeration membership
may have completed. The source decision and failure proof are retained in the
acknowledgment audit. `UNRESOLVED`, earlier exclusions, changed failure history or
other-stage reports do not qualify. Exclusion resolves acquisition scope; it does
not imply that an earnings event or email was produced.

Alternatively select individual resolved IDs with repeated `--failure-id`. The
operator checks current work again, receives fresh queue messages, matches the
exact original failure envelope, records resolution evidence, then calls
DeleteMessage with the fresh receipt handle. Duplicate reports for the same
resolved failure are safe to acknowledge. Unknown, changed, unresolved and
unselected messages are retained and their visibility is restored.

Acknowledgment changes only the SQS reports. It does not delete DynamoDB records,
source objects, snapshots, failed-attempt history or downstream review outcomes.
The tool never purges the queue. A bounded pass receives at most 100 messages;
its summary lists selected IDs not observed. Absence from a receive pass is not
proof that the queue is empty. Later duplicate delivery is possible under SQS
at-least-once semantics; the same state checks make another pass safe.

Exit 0 means the requested pass completed, 1 means refusal/failure, and 2 means
selected reports were not observed or visibility restoration needs review. Inspect
the private audit after any failed/ambiguous operation. There is no automatic
resend or rollback of an acknowledged report. Keep its original capture and audit.

## Access and verification

The operator identity needs caller identification, queue URL/attribute reads,
ReceiveMessage/ChangeMessageVisibility for capture, and strongly consistent reads
on the selected filings/artifacts tables. Acknowledgment additionally needs
DeleteMessage; retry needs conditional transactional update/condition-check access
on those tables. No SEC, model, SNS publish, upstream resource creation, IAM change
or infrastructure deployment is performed directly by the tool. Keep this access
separate from the ingestion runtime role; do not broaden that role for local ops.

```bash
.venv/bin/python -m pytest -q tests/unit/test_failed_work_operator.py
.venv/bin/python -m compileall -q src tests scripts
.venv/bin/python -m pytest -q
```

Tests block networking and use deterministic records, stateful fakes and real SDK
Stubber validation. Live queue capture/acknowledgment and terminal retries remain
separately authorized operator actions. Read-only production-snapshot replay also
classified the 22 repaired image reports as resolved without receiving or deleting
any queue messages. An alarm can remain active until unrelated failures are
resolved; neither queue expiration nor an empty queue proves all work succeeded.

The pre-selection recovery extension passed 75 operator tests and the full
1,113-test native suite (nine hosted image cases skipped), compilation and diff
checks. Offline replay of the saved ERIC/GLDG production preview classified both
as `retryable / enumeration_before_selection` and validated the conditional
request shapes without API calls, writes, queue receives or model calls. Fresh
live preview and explicit user execution are still required for recovery.
