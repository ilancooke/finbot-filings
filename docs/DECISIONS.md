# Architecture decisions

These accepted decisions explain the current SEC acquisition service. IDs are
retained from the original ADRs. [ARCHITECTURE](ARCHITECTURE.md) defines the current
contracts; [DEPLOYMENT](DEPLOYMENT.md) defines operating procedures. A material
change should add a new numbered decision and state what it supersedes, rather
than silently rewriting the rationale. Original ADRs and migration plans remain
recoverable in Git.

<a id="adr-001"></a>
## ADR 001 — Calendar-driven per-company polling

**Accepted.** Use one calendar provider behind an interface to schedule aggressive
per-company SEC submissions polling around expected earnings. Outside windows,
use low-frequency safety polling. Calendar observations are hints; SEC is
authoritative for filings. Polling targets are subject to the shared request budget.

This keeps scheduling understandable for a curated universe and avoids a global
EDGAR feed before it is needed. Missing/wrong calendar dates can delay discovery;
request volume grows with coverage. Revisit when coverage grows into thousands,
active windows saturate the budget or a global feed becomes operationally simpler.

<a id="adr-002"></a>
## ADR 002 — One continuously running ECS/Fargate task

**Accepted.** Run one Fargate task with in-memory schedules, queues and a process
limiter. Local Docker execution for development is retired (2026-12-05); use native Python. A long-running worker fits
the polling workload without Lambda/EventBridge orchestration or homelab operation.

One task limits availability/throughput and has continuous baseline cost. Revisit
for measured multi-task needs, disproportionate cost or a workload that becomes
naturally event/schedule driven. Adding a task also requires revisiting ADR 006.

<a id="adr-003"></a>
## ADR 003 — S3 bytes and DynamoDB metadata/state

**Accepted.** S3 owns immutable document bytes. Four DynamoDB tables own company
configuration, calendar expectations and filing/artifact checkpoints. Deterministic
keys use CIK/accession/original filename. Content hashes are outside current scope.

Key-based operational access needs no relational joins. Ad hoc analytics are less
convenient and new access patterns may need indexes or a separate analytical store.
Revisit for demonstrated relational/analytical requirements or integrity needs
that justify hashes. Encryption follows ADR 010.

<a id="adr-004"></a>
## ADR 004 — SNS fanout and consumer-owned SQS queues

**Accepted.** Publish generic metadata-only ArtifactReady events after durable S3
and DynamoDB storage. Each consumer owns its subscribed SQS queue, retries and
processing rate. A single shared queue would make independent consumers compete.

At-least-once delivery requires artifact-ID deduplication and stable versioned
events. Resource count grows with consumers. Revisit for routing/cross-account
requirements that justify an event bus. The ingestion failed-work queue is separate
from consumer queues and subscription DLQs; encryption follows ADR 010.

<a id="adr-005"></a>
## ADR 005 — Immutable point-in-time history

**Accepted; foundational.** Amendments/restatements create new accessions and
artifacts. They never replace original bytes or publication facts. This prevents
later information from leaking into historical research/backtests.

Downstream consumers choose latest-restated versus as-known-at-the-time values.
Append-only history costs storage but is a core correctness requirement, not a
normal optimization target. SEC acceptance time remains distinct from an observed
public-availability instant.

<a id="adr-006"></a>
## ADR 006 — One process-wide SEC request budget

**Accepted.** All SEC calls share one client/limiter and bounded in-memory work
queues. Polls, indexes, downloads, retries and redirects obey at most five request
starts per second across the task. Due times establish eligibility, not dispatch.

One serialized HTTP attempt and reused session keep enforcement simple; slow
downloads compete with discovery. This is not a global limiter for multiple tasks.
Revisit for observed starvation, required multi-task execution or strict
cross-process admission guarantees; do not add coordination speculatively.

<a id="adr-007"></a>
## ADR 007 — Application and CDK in one repository

**Accepted.** Keep tightly coupled application and `infra/cdk/` code together.
GitHub delivers application images; operators deploy infrastructure manually.
CDK baseline task configuration and application release revisions have different
owners and must be reconciled deliberately.

This reduces overhead for one maintainer. Revisit for shared infrastructure,
separate platform ownership or different permissions/release lifecycles.

Routine application automation is specified by [ADR 025](#adr-025); it preserves
this manual infrastructure boundary.

<a id="adr-008"></a>
## ADR 008 — Conservative automatic recovery

**Accepted 2026-10-09; implemented and deployed.** Keep ECS automatic replacement
with active desired count one, minimumHealthyPercent zero, maximumPercent 100,
120-second stop timeout and a configured 150-second quiet period before SEC work
on every ECS process start. Local quiet delay defaults to zero. ECS health startup
allowance is 300 seconds; calendar readiness is separate from process liveness.
SIGTERM closes admissions for new SEC attempts, including retries/redirects and
limiter waiters; dispatched I/O/checkpoints can finish.

Controlled releases/maintenance wait for actual STOPPED tasks, settle the selected
revision at zero, then separately start it. Automatic recovery is conservative
protection, **not formal mutual exclusion**: control-plane task counts do not prove
a STOPPING process has finished. The quiet period alone adds 2.5 minutes; detection,
shutdown and provisioning add more. Durable recovery cannot restore timeliness.

Revisit through [ARCH-001](BACKLOG.md#arch-001--recovery-delay) when active-window
delay is unacceptable, overlap is observed or strict global enforcement/multiple
tasks become necessary. Compare verified handoff, fencing and centralized dispatch
using realistic failure tests; a lease alone does not prevent stale dispatch.

References: [ECS services](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/ecs_services.html),
[graceful shutdown](https://aws.amazon.com/blogs/containers/graceful-shutdowns-with-ecs/).

<a id="adr-009"></a>
## ADR 009 — Yahoo observations with replacement-only reconciliation

**Accepted 2026-10-09; implemented.** Daily 30-day Yahoo observations are scheduling
hints. Complete collection does not establish cancellation authority: omissions
preserve expectations. Only unique same-provider/CIK quarterly-title evidence can
link a replacement date. Persist and strongly confirm the replacement before
cancelling the unchanged old observation; preserve tombstones and ambiguity.
Authoritative fixture providers retain omission-based reconciliation.

Use pinned yfinance transport with raw query/schema/total evidence, bounded repeated
day slices and a separate executor/session/private temporary cache. Yahoo supplies
no stable event ID/update time; replacement hints are evidence, not fabricated IDs.
Satisfaction is date-specific. Strict consistency checks may reject unstable
refreshes; omissions can cause extra polling until normal window/grace expiry.
Application is not a multi-row transaction; later valid refresh repairs interruption.

Revisit the pinned private seam on dependency upgrades and reconciliation only when
new authoritative evidence supports a different rule. Successful collection does
not prove source accuracy, all-company coverage or ongoing access permission.
Yahoo access/reliability remains an operational follow-up in [BACKLOG](BACKLOG.md).

<a id="adr-010"></a>
## ADR 010 — Service-managed encryption without project KMS integration

**Accepted 2026-10-09; implemented and deployed.** Supersedes the original dedicated
SNS key, AWS-managed DynamoDB key and standard bootstrap asset-encryption choices.
Public regulatory documents and metadata-only events currently require no
customer-controlled keys or cross-account decryption governance.

| Service | Policy |
| --- | --- |
| Bootstrap and raw S3 | SSE-S3 (`AES256`) |
| DynamoDB | Default AWS-owned encryption (`TableEncryption.DEFAULT`) |
| Ingestion failed-work SQS | SSE-SQS |
| ArtifactReady SNS | Message bodies unencrypted at rest; HTTPS/scoped publish required |
| ECR and CloudWatch Logs | Service defaults; no custom keys |

No project KMS resources, aliases, clients, key identifiers or KMS Allow statements
are introduced. AWS services may use KMS internally. Preserve HTTPS, private
storage, immutable writes, retention/recovery protections and role separation.

Customized bootstrap derives from pinned CDK 2.1145.0, resource version 32, variant
`Finbot: SSE-S3 v1`. Preserve naming/qualifier, five roles, outputs and version
contract. The inert `FileAssetsBucketKmsKeyId=AWS_MANAGED_KEY` input exists for CLI
compatibility; it cannot select KMS. Preserve the protective lookup-role decryption
deny. Upgrades require comparison with upstream; deployed retained keys/old data
must never be deleted as incidental cleanup. See [bootstrap guidance](../infra/bootstrap/README.md).

Revisit for sensitive private data, regulatory/customer requirements, independently
controlled decryption, key-level audit or cross-account key governance.
References: [S3 encryption](https://docs.aws.amazon.com/AmazonS3/latest/userguide/UsingServerSideEncryption.html),
[DynamoDB options](https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/EncryptionAtRest.html),
[SNS encryption](https://docs.aws.amazon.com/sns/latest/dg/sns-server-side-encryption.html).

<a id="adr-011"></a>
## ADR 011 — Separate live ingestion from historical backfill

**Accepted 2026-10-10; live boundary deployed; backfill tooling deferred.** Normal
live discovery uses fixed inclusive acceptance cutoff `2026-10-10T00:00:00Z`,
saved in configuration. Restarts/deployments and newly enabled companies share it.
Live startup must not initiate incidental historical acquisition. Pending recovery
uses the same eligibility checks while preserving stored/published/terminal facts.

Explicit backfill must declare company/date scope, share immutable identities and
idempotent storage/publication, and respect the aggregate SEC request budget.
There is no independent concurrent request allowance. Current recent-submissions
coverage does not guarantee recovery after arbitrarily long outages.

This narrows broad acquisition from the POC/migration. Removing implicit history
does not require building backfill first. Plan the operation when historical
coverage is requested; see [DATA-003](BACKLOG.md#data-003--explicit-historical-backfill).

<a id="adr-012"></a>
## ADR 012 — Select earnings releases and financial reports

**Accepted 2026-10-10; deployed.** `earnings-acquisition-v1` selects 8-K/8-K/A with
unambiguous Item 2.02 evidence and periodic-report primaries including amendments.
Selected 8-Ks retain primary, identified releases and financial supplements in
HTML/text/PDF. Descriptions and primary exhibit references determine roles, not
fixed exhibit numbers. Missing/conflicting evidence remains visible.

Exclude decks, standalone images/logos, complete submission TXT bundles, unrelated
exhibits and auxiliary files. Do not follow external/asset links. Legitimate text
releases are allowed. Routing is structural, with no LLM, OCR or financial-value
extraction. Preserve policy/skip/unresolved reasons in existing checkpoints/logs;
no separate manifest/review store is needed. Selected documents retain the 64-MiB
acquisition limit; primary routing inspection is bounded to 4 MiB.

Update (2026-12-05): supporting raster acquisition accepts JPEG/PNG/GIF signatures
independently of original raster suffix/response MIME. Real SEC sources supplied
valid PNGs with `.jpg` filenames and JPEG headers. Preserve those source labels
and original bytes; consumers verify actual encoding and use its model MIME.
This supersedes the filename/signature agreement rule without widening selection
or size bounds. Deploy the compatible consumer first; terminal records require
separate reviewed recovery.

Update (2026-10-21): the linked-image exclusion is superseded only for supporting
rasters of already-selected HTML, as specified in ARCHITECTURE.md's Supporting
images section. Preserve page images and ambiguous material graphics while
excluding confidently decorative assets. No OCR, model call or financial-value
extraction belongs in ingestion. Existing snapshots require explicit scoped
recovery; activate compatible consumers first. Filing admission remains v3.

This intentionally narrows coverage: decks can contain unique guidance/KPIs.
Completion means
selected documents, not full-package or complete earnings coverage. Recovery also
filters older pending acquisition/publication. Historical published objects/events
are not retracted, and terminal/dead-letter facts are neither deleted nor redriven.
Pre-filter images cannot safely read skip checkpoints and are unsuitable rollback
targets. Live selection of a newly eligible filing remained unobserved in the
last recorded startup inspection; see [OPS-002](BACKLOG.md#ops-002--observe-live-selection-and-daily-calendar-operation).

The current `earnings-acquisition-v2` revision refines attachment routing within
this same scope. Descriptive same-package links cover nonstandard exhibit-table
layouts. Generic news/press releases and quarterly supplements require exact
Item 2.02 exhibit references; explicitly labelled financial statements and
supplementary sales data also qualify. Evidence remains attachment-specific and
presentation/conflicting-role exclusions remain in force. Exact matching rules
are maintained in [ARCHITECTURE](ARCHITECTURE.md#filing-admission-and-document-selection).

Only affirmative v1 checkpoints may upgrade to v2 after re-evaluation; the first
affirmative reason and processing facts are preserved. Blocked work requires an
explicit reviewed operation, and completed packages do not automatically acquire
newly recognized attachments. This is an application release with no schema or
infrastructure change, not an acquisition reset or historical backfill.

The policy supersedes broad acquisition of supported forms/directory contents.
Revisit for explicit coverage needs, unsupported layouts or demonstrated ambiguous
routing. Examples motivating the rule:
[KDP release](https://www.sec.gov/Archives/edgar/data/1418135/000141813526000048/kdp-20260806.htm),
[CNA release/supplement/deck](https://www.sec.gov/Archives/edgar/data/21175/000002117526000043/cna-20260803.htm),
[EPR image-based deck](https://www.sec.gov/Archives/edgar/data/1045450/000104545026000022/q12026earningscallpresen.htm).

<a id="adr-013"></a>
## ADR 013 — Readable artifact folders and explicit acquisition reset

**Accepted 2026-10-11.** Supersedes ADR 003's CIK-only S3 location and ADR 011's
original cutoff value. Stable company/filing/artifact identities remain unchanged.
S3 locations become `<ticker>/<YYYY-MM-DD>_<form>_<accession>/<original-filename>`;
the date is SEC acceptance day in America/New_York, form slashes become hyphens,
and the canonical original artifact ticker is used. Filenames retain case.
Version 2 object provenance additionally records the parent acceptance timestamp.
Conditional creation, immutable bytes and metadata-only event schema 1.0 remain.

The user authorized restarting acquisition without downstream dependencies.
The inclusive fixed cutoff becomes `2026-10-09T04:00:00Z` (October 9 midnight New
York). This is an explicit reset scope, not automatic historical backfill. Normal
restarts and newly enabled companies keep the same value.

After validating/staging a compatible image at zero, delete all raw bucket object
versions/delete markers and all Filings/Artifacts records. Clear Calendar filing
satisfaction and historical failed-work messages, preserving Companies, calendar
expectations/tombstones/sync, resources, policies and logs. Reacquire through normal
recent-submissions discovery and the existing earnings selector. No rename/migration
or legacy-key fallback is introduced. Pre-reset images are unsuitable active
rollback targets. Preserve reset inventories and verification outside Git.

Ticker changes affect future discoveries but do not rename existing objects; CIK
remains identity. Revisit if historical symbol mapping or downstream consumers
require another presentation. The one-time reset is an explicitly authorized
exception to normal preservation rules, not a general repair procedure.

<a id="adr-014"></a>
## ADR 014 — Move the fixed live cutoff to October 6

**Accepted 2026-10-11; production configured 2026-10-12 UTC.**
Supersedes only ADR 013's cutoff value. The user requested the fixed inclusive
cutoff `2026-10-06T04:00:00Z` (October 6 midnight in America/New_York).
Application and CDK defaults and deployment inputs use this value; production
adoption follows the existing CDK/release procedure.

Normal recent-submissions discovery applies the existing earnings selector to
newly eligible filings. Existing bytes/checkpoints remain unchanged; previously
checkpointed exclusions do not automatically reopen. No data reset or historical
traversal is introduced. Restarts and newly enabled companies retain this fixed
value; explicit historical backfill remains deferred under ADR 011.

<a id="adr-015"></a>
## ADR 015 — Track production settings separately from private inputs

**Accepted 2026-10-11; implemented and deployed 2026-10-12 UTC.** Supersedes the single ignored
production configuration file. Track deployment settings, including the fixed
live cutoff and approved image digest, in `infra/cdk/config.prod.json`.
The ignored `config.local.json` retains only `account`, `sec_user_agent`, and
optional `alarm_email`, preserving the existing SEC and alarm contacts separately.

Select the public and private files explicitly through `FINBOT_INFRA_CONFIG`
and `FINBOT_INFRA_PRIVATE_CONFIG`. Reject private deployment overrides and
private fields in the public input when using the split. Keep standalone dummy
fixture synthesis supported with the matching public/private example pair and
without real private input or AWS access. Existing local
files require a one-time split; no fallback silently loads old configuration.

This makes production settings reviewable in Git while respecting the user's
public-repository privacy preferences. Existing historical account references
are outside this change. Normal CDK/release handoff and manual infrastructure
ownership remain unchanged; no AWS resources or durable data are changed by
editing these files.

<a id="adr-016"></a>
## ADR 016 — Match earnings on the expected New York date

**Accepted 2026-10-13.** Supersedes earnings-satisfaction-v1's use of the active
polling window as an acceptance constraint for new matches. Legitimate early
earnings filings can arrive before that window and still be downloaded, leaving
their calendar expectations unsatisfied.

New `earnings-satisfaction-v2` matches use the expected date in
`America/New_York`, from midnight inclusive to the next midnight exclusive,
independent of provider timing and polling/session configuration. Keep the same
CIK, original-form and unambiguous submissions Item 2.02 requirements, deterministic
candidate ordering and ambiguity safeguards. Do not reuse an already matched
accession for another expectation. Polling windows, safety cadence, acquisition
selection and document processing remain as defined previously.

Retain existing v1 checkpoints unchanged; both ingestion and dashboard readers
support v1/v2, while new v2 bounds are validated strictly. Normal recent-submissions
polls can link completed filings for loaded expectations without redownloading.
No data migration, reset, historical traversal or infrastructure change is needed.
This remains a scheduling heuristic rather than validated financial-result evidence.

<a id="adr-017"></a>
## ADR 017 — Continue frequent polling briefly after an earnings match

**Accepted 2026-10-13.** Supersedes immediate return to safety polling after
durable earnings satisfaction. A periodic report can satisfy an expectation
before its companion earnings release becomes visible in SEC submissions. That
release can add revised guidance even when the periodic report already contains
reported and adjusted EPS.

Continue the existing active poll cadence for a fixed ten minutes after the first
durable match, then return to safety polling unless another unsatisfied expectation
requires active polling. Derive the deadline from the existing `satisfied_at`;
later filings, reloads, restarts and compatible checkpoint replays cannot extend it.
The follow-up can span original polling-window boundaries. Preserve matching and
acquisition rules, SEC pacing, retry backoff and durable checkpoints. No new
database fields, infrastructure or alarm changes are needed. Revisit the duration
if observed companion-report publication delays show that ten minutes is unsuitable.

<a id="adr-018"></a>
## ADR 018 — Earnings-only foreign-issuer 6-K acquisition

**Accepted 2026-10-13; implemented, activation not recorded here.** Extends ADR 012's
form scope with 6-K and 6-K/A under `earnings-acquisition-v3`. Preserve domestic
v2 routing. Require explicit reported periodic financial results or an actual
periodic financial report, using document-specific index/primary labels and a
reporting period. Support safe links, unlinked numbered exhibits and explicit
attached-Item/Exhibit references with unique canonical bindings. Unknown layouts
and conflicting/generic labels remain unresolved. No issuer or filename guesses,
LLM, OCR, PDF interpretation, numerical extraction or new evidence store.

Document-label conflicts are resolved before filing admission. Require an
unambiguously qualifying results document or independent results in the primary;
a disputed attachment cannot supply the context that admits itself or generic
supplements. Other clear results documents can still qualify the package.

Retain primary plus identified results releases, periodic financial reports/statements
and financial/operating supplements. Exclude presentations, transcripts, newspaper
advertisements, unrelated exhibits and assets. Bound primary routing to 4 MiB and
short blocks to 1,500 normalized characters; explicit index evidence can still
qualify a larger primary for normal bounded acquisition. Persist existing minimal
selection checkpoints, not named routing rules, sources or excerpts. Affirmative
v1/v2 work may upgrade; blocked and completed historical snapshots retain their
existing guards. No cutoff change, data reset or backfill is authorized.

Original 6-K calendar matches use `earnings-satisfaction-v3`, extending ADR 016
with a completed v3 SELECT / earnings_6_k canonical parent prerequisite. Strongly
recheck it in runtime and the satisfaction repository. Preserve exact New York date,
identity, amendment, overlap, accession-reuse and fixed post-match polling rules.
Do not fabricate Item 2.02 evidence. Domestic matching and old checkpoints remain
unchanged. Update the dashboard reader before ingestion delivery; older images
cannot safely process these forms/checkpoints. No AWS infrastructure changes.

Revisit conservative coverage for demonstrated unsupported issuer layouts or
new requested document roles. Current rules are in ARCHITECTURE; rollout is in
DEPLOYMENT. Application/container tests use synthetic representative source layouts
and mocked boundaries, not live SEC or AWS calls.

<a id="adr-019"></a>
## ADR 019 — Publish complete filings as the unit of work

**Accepted 2026-10-14; implemented locally, activation not recorded here.**
Topic naming and infrastructure rollout details below are superseded by ADR 020.
Supersedes ADR 004's per-document notification unit. Publish one `FilingReady`
(`filing.ready` / `1.0`) after every selected file in the filing is stored.
The payload lists the full document manifest and company/filing context so earnings
can process it in one request. Retain the existing SNS topic and consumer-owned queues.

Persist exact selected membership, immutable payloads and first readiness time;
recover filing-level publication without downloading stored files again. Manifest
SHA-256 identifies input snapshots, not document bytes. Explicit later attachments
produce a new full snapshot; previous payloads remain immutable. Failed selected
files block readiness. At-least-once delivery requires snapshot deduplication.

Reuse the existing Filings table/index for filing publication and reserved saved
notification rows. Preserve original enumeration counts/times and artifact
checkpoints. Do not automatically replay historical completed filings. Older
images are incompatible rollback targets; update the dashboard reader first.
No infrastructure change, cutoff change, reset or cloud activation is authorized
by this local implementation. See FILING_READY for the authoritative contract.

<a id="adr-020"></a>
## ADR 020 — Name the producer topic for filing-level work

**Accepted 2026-10-14; implemented locally, activation not recorded here.**
Supersedes ADR 019's use of the existing topic for new filing notifications.
Use `<prefix>-<environment>-filing-ready` (`finbot-prod-filing-ready`), CDK state
output `FilingTopicArn`, and application setting `FILING_READY_TOPIC_ARN`.
The payload remains FilingReady 1.0. Do not fall back to the old artifact setting.

SNS topics cannot be renamed in place. Add a `FilingReady` CDK construct and
switch the runtime's environment and scoped publish grant to its ARN. Preserve
the deployed `ArtifactReady` resource, policy, output and strong export during
cutover; a runtime `LegacyArtifactTopicArn` output keeps the old import alive.
This prevents the producer-first deployment from removing an export still used by
the deployed runtime. The legacy output supplies migration inventory, not runtime
publisher configuration. Other retained state and alarms remain unchanged.

Retirement of the old topic/subscriptions/export is a separate reviewed migration,
not incidental deletion in this release. Subscriptions do not move automatically.
New earnings subscriptions use the new topic. Review existing consumers before
retirement. The state/runtime CDK deployment and baseline handoff are required
before activating the compatible application image; see DEPLOYMENT.

No resources were deployed or deleted by implementing this local change.


<a id="adr-021"></a>
## ADR 021 — Keep discovery latency informational during research operation

**Accepted 2026-10-15 Pacific.** Discovery latency remains a useful metric, but the
current research service has no customer latency commitment. Omit its CloudWatch
alarm by default with `discovery_latency_alarm_enabled=false`; disabling email
actions alone would still leave an unwanted red alarm. Keep `DiscoveryLatencyMs`
emission, original acceptance/discovery timestamps and historical data unchanged.
Other operational alarms and their notification configuration remain in force.

The specifically requested production latency alarm was removed directly without
restarting ingestion. CDK now makes that alarm opt-in; its next normal reviewed
infrastructure deployment reconciles the removed resource in CloudFormation.
Revisit and explicitly enable it when the service has a production latency target;
review whether the threshold and acceptance-based measurement fit that commitment.


<a id="adr-022"></a>
## ADR 022 — Count Yahoo ticker groups separately from calendar event rows

**Implemented locally; production activation pending.** Refines ADR 009's raw-page
completeness validation. Live October 15 responses reported 192 companies and
returned 194 distinct events: two non-curated tickers each had two quarterly
announcements. The first page held 100 tickers/101 events; offset 100 held 92
tickers/93 events, followed by an empty page. Event counts are not pagination
counts for this endpoint.

Validate requested page size, stable total and offsets using distinct normalized
tickers. Preserve and validate every expanded event row, reject repeated ticker
groups across pages and duplicate/conflicting events, require terminal-empty
response evidence, and compare all events across the two verification passes.
Continue charging every event to the bounded raw-row budget. Keep query/date/
schema evidence, request/page/deadline limits, bounded restart and curated-company
same-date ambiguity checks. This is a counting correction, not acceptance of
unexplained missing/extra companies or an assumption that Yahoo has complete
company coverage.

Use normal application delivery without infrastructure, schema, cutoff or universe
changes. Failed refreshes keep the prior expectations/freshness until a complete
collection is applied. Do not rewrite health checkpoints or force alarms to OK.
Revisit the ticker-group assumption if provider evidence changes; unknown or
inconsistent layouts must continue to fail explicitly.


<a id="adr-023"></a>
## ADR 023 — Recover wrapped 6-K titles and inspect generic release attachments

**Accepted 2026-10-20; implemented locally, production activation pending.**
The ERIC October 15 results cover splits a quoted title and Exhibit 99.1 description
across absolute-positioned lines. TSM's cover identifies a generic press release;
the release's opening paragraph explicitly reports the quarter's financial results.
Refine v3 evidence handling without changing domestic routing or the fixed cutoff.

Reconstruct only bounded, closed quoted descriptions across at most three adjacent
layout lines in one container, retaining unique exhibit/link binding guards.
For otherwise unresolved 6-Ks, permit at most two 4-MiB same-package EX-99.x HTML/text
generic release inspections, with a results headline and independent period/results
evidence in the first four blocks. Reuse existing text checks; no issuer/filename
guesses, full-document keyword windows, PDF interpretation or extraction. Conflicting
roles remain guarded. Store only selected original bytes through normal acquisition.

Blocked checkpoints remain blocked during normal delivery. A dedicated stopped-service,
preview-first operator operation may reopen only ERIC `0001628280-26-065962` and TSM
`0001046179-26-000726` after the normal selector reproduces the exact two-document
membership per filing. Pin source fingerprints/deployment/state in the preview,
revalidate before revision-conditional writes, preserve original row/history fields
and queue enumeration. Interrupted execution resumes using the same manifest;
other unresolved/completed/terminal work is outside scope. Production execution
and activation are separate from implementing this local change.


<a id="adr-024"></a>
## ADR 024 — Keep ticker request details in logs rather than metric dimensions

**Accepted 2026-10-20; implemented locally, production activation pending.**
Supersedes the October 11 ticker and ticker/type `SecRequests` dimension sets.
Cost Explorer attributes essentially all current CloudWatch charges to EMF custom
metrics. On October 19, the 72-company ticker dimensions accounted for about 91%
of metric cost; hourly safety polls maintain both ticker-only and ticker/submissions
series, so the recurring expense grows with the universe.

Keep the original Service/Environment total and aggregate the four bounded
CallType series independently of ticker. Emit each nonempty ticker/type count as
ordinary JSON with `Event=sec_request_breakdown`, the shared millisecond `Timestamp`,
Service/Environment/Ticker/CallType and SecRequests. Omit `_aws` entirely from these
detail records. Preserve atomic snapshots, retries/redirects, UNKNOWN attribution
and empty-flush behavior. Use on-demand Logs Insights for company diagnostics;
metric filters must not reintroduce ticker cardinality. Query costs and retained
log volume still apply.

Use normal application delivery; no infrastructure, alarm or data-schema migration
is needed. Historical ticker metric points remain queryable; new image activation
ends their emission, and subsequent hours without points incur no custom metric
charge. Rollback to the previous emission code resumes those charges. Revisit only
if a measured operational need justifies budgeted ticker-specific metric series.


<a id="adr-025"></a>
## ADR 025 — Push main to validate and deploy with automated singleton handoff

**Accepted 2026-10-21; implemented locally, live GitHub configuration pending.**
The maintainer works directly on `main`. Routine application releases should need
one push, with no manual deployment toggle, CI wait, environment approval or ECS
shutdown. Keep one GitHub Actions workflow and one release helper rather than add
an orchestrator, persistent deploy service or distributed lease.

`ci.yml` runs offline application, infrastructure and workflow checks and builds/tests
one ARM64 image. A dependent, serialized production job transfers that exact image,
checks its image ID, publishes it under an immutable tag and deploys the resolved
digest. Validation has no AWS credentials; the main-only production job uses the
existing scoped OIDC role. Optional pull requests validate only. Manual dispatch
supports retries, compatible digest rollback and explicit activation of a stopped
service through the same validation gate. Remove the production environment's
routine reviewer/wait timer while retaining its main-only branch restriction and
one normally enabled emergency delivery flag. Initial readiness approval remains.

`release.py` absorbs the publication wrapper and keeps the existing STOPPED proof,
separate revision/count updates, health/digest verification and bounded restoration.
Preserve desired count zero for maintenance. Check current main before publication
and immediately before the first ECS mutation; superseded commits skip. Once a
handoff begins, finish or restore without cancellation. A newer successful push
follows; failed validation leaves the prior service running. A failed restoration
still requires operator intervention, and forced runner termination can interrupt
cleanup. This does not guarantee zero downtime or formal distributed exclusion.

Keep ADR 008's graceful admission/drain, 120-second ECS stop timeout, 150-second
startup quiet period and 300-second health startup allowance. Infrastructure,
incompatible configuration/schema migrations and recovery operations retain their
separate maintenance runbooks. Applying saved GitHub settings is a one-time rollout
step, separate from committing this code; no AWS infrastructure change is needed.


<a id="adr-026"></a>
## ADR 026 — Exclude optional complete-submission archives from enumeration

**Accepted 2026-12-07; implemented locally, production delivery pending.**
The SEC filing index may advertise a complete-submission ZIP absent from its
accession directory JSON. Requiring directory membership for that convenience
bundle can exhaust enumeration retries even when individual documents are present.

Recognize only the explicitly labelled `Complete submission files archive` row,
with blank sequence/type and one validated link naming this accession's exact
`.zip`. Keep SEC URL/accession/issuer and safe-filename validation before the
exception. Exclude that bundle from package documents and acquisition whether
present or absent in the directory. Do not exempt other ZIPs, hide a declared
primary or accept conflicting archive/document roles. Keep actual document
membership, supporting-image completeness and earnings admission unchanged.

No archive download/extraction path, new resources, selection-policy migration or
automatic checkpoint reopening is introduced. Use the normal application release
and separately reviewed failed-work retry/acknowledgment procedure. Revisit if a
future archival or acquisition requirement explicitly needs submission bundles.


## ADR 027 — Acquire all 6-K content for downstream interpretation

**Accepted; implementation prepared, deployment pending.** V4 supersedes the
6-K earnings-topic routing portions of ADR 018/023 and the v3 acquisition policy.
Admit 6-K and 6-K/A under the existing fixed cutoff, retain primary plus all
substantive SEC exhibits and supporting images, and let the existing downstream
LLM return qualifying EPS or no extracted EPS. Retain document identity/integrity,
format/size failure handling and immutable publication. Submission bundles,
XBRL/cover metadata and auxiliary resources are not independent content.

An audit of 33 skipped 6-Ks found six with actual period results/EPS. Narrow labels,
bounded release-only inspection and topic/approval vetoes caused misses. At the
observed volume the estimated model charges for complete packages were small.
Do not introduce more upstream financial keyword/classifier rules to repair them.

Historical blocked rows require explicit reviewed backfill. Already-admitted v3
work finishes with its old selector/frozen membership. No published snapshot is
rewritten. Keep historical earnings-satisfaction-v3 matches; broad v4 acquisition
is not evidence that expected earnings arrived and cannot stop earnings polling.

Deploy consumer capacity first, then the producer. The new stopped-service
backfill operator preserves original evidence and cumulative failures, conditionally
reopens explicitly selected unenumerated parents, and leaves publication and SQS
acknowledgment to their existing owners. See [SIX_K_BACKFILL](SIX_K_BACKFILL.md).
