"""Operator capture, read-only preview, guarded retry and resolved-report acknowledgment.

No runtime consumer or infrastructure changes. Capture and apply are explicit
queue/database operations; only preview is read-only. Private audit files retain
failure evidence before any acknowledgment or checkpoint change.
"""

import argparse
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from finbot_ingestion.domain.checkpoints import ArtifactCheckpoint, FilingCheckpoint, STAGE_COUNTERS
from finbot_ingestion.domain.identity import artifact_identity, normalize_accession_number
from finbot_ingestion.domain.validation import utc_text
from finbot_ingestion.messaging.dead_letter import WorkFailure
from finbot_ingestion.repositories.dynamodb.artifacts import DynamoDBArtifactRepository
from finbot_ingestion.repositories.dynamodb.filings import DynamoDBFilingRepository
from finbot_ingestion.repositories.dynamodb.serialization import decode, encode, pending_sort, restore, timestamp
from finbot_ingestion.repositories.errors import RepositoryConflict, RepositoryDataError
from finbot_ingestion.selection.policy import POLICY_VERSION

VERSION = 1
MAX_MESSAGES = 100
MAX_FILE_BYTES = 64 * 1024 * 1024
VISIBILITY_SECONDS = 120
TERMINAL_FIELDS = ('terminal_stage', 'terminal_error', 'terminal_error_type', 'terminal_at', 'dead_lettered_at')
SELECTION_FIELDS = ('selection_policy', 'selection_decision', 'selection_reason', 'selection_checked_at')


def now():
    return datetime.now(timezone.utc)


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=True, allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate JSON key')
        result[key] = value
    return result


def parse_json(text):
    return json.loads(text, object_pairs_hook=unique,
                      parse_constant=lambda _: (_ for _ in ()).throw(ValueError('nonfinite JSON')))


def envelope(document):
    return {**document, 'sha256': digest(document)}


def load(path, kind):
    path = Path(path)
    if path.stat().st_size > MAX_FILE_BYTES:
        raise ValueError('operator file exceeds size bound')
    value = parse_json(path.read_text())
    checksum = value.pop('sha256', None)
    if value.get('format') != kind or value.get('version') != VERSION or checksum != digest(value):
        raise ValueError('invalid or changed operator file')
    Target(**value['target'])
    return value


def private_file(path):
    """Exclusive creation avoids overwriting earlier evidence; never log credentials."""
    return os.fdopen(os.open(Path(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'w')


def sync_write(file, value):
    file.write(canonical(value) + '\n')
    file.flush()
    os.fsync(file.fileno())


def write_document(file, value):
    if len(canonical(value).encode()) > MAX_FILE_BYTES:
        raise ValueError('operator file exceeds size bound')
    sync_write(file, envelope(value))


@dataclass(frozen=True)
class Target:
    account: str
    region: str
    prefix: str

    def __post_init__(self):
        if (not re.fullmatch(r'[0-9]{12}', self.account)
                or not re.fullmatch(r'[a-z]{2}-[a-z]+-[0-9]', self.region)
                or not re.fullmatch(r'[a-z][a-z0-9-]{0,79}', self.prefix)):
            raise ValueError('explicit valid account, region and resource prefix are required')

    @property
    def queue_name(self):
        return self.prefix + '-failed-work'

    @property
    def queue_arn(self):
        return f'arn:aws:sqs:{self.region}:{self.account}:{self.queue_name}'

    def table(self, kind):
        suffix = 'artifacts' if kind == 'artifact' else 'filings'
        return f'arn:aws:dynamodb:{self.region}:{self.account}:table/{self.prefix}-{suffix}'


class AWS:
    def __init__(self, target, *, session=None):
        self.target = target
        session = session or boto3.Session(region_name=target.region)
        # Explicit operator actions must not hide repeated receives or writes.
        config = Config(connect_timeout=3, read_timeout=10, retries={'total_max_attempts': 1, 'mode': 'standard'})
        self.sts = session.client('sts', region_name=target.region, config=config)
        self.ddb = session.client('dynamodb', region_name=target.region, config=config)
        self.sqs = session.client('sqs', region_name=target.region, config=config)
        self.queue_url = None

    def verify(self):
        if self.sts.get_caller_identity()['Account'] != self.target.account:
            raise ValueError('AWS caller account differs from reviewed target')
        self.queue_url = self.sqs.get_queue_url(QueueName=self.target.queue_name,
            QueueOwnerAWSAccountId=self.target.account)['QueueUrl']
        attrs = self.sqs.get_queue_attributes(QueueUrl=self.queue_url,
            AttributeNames=['QueueArn', 'RedrivePolicy'])['Attributes']
        if attrs['QueueArn'] != self.target.queue_arn:
            raise ValueError('queue ARN differs from reviewed target')
        if attrs.get('RedrivePolicy'):
            raise ValueError('this operator requires the custom failure inbox without a redrive policy')

    def get(self, kind, identity):
        key = 'artifact_id' if kind == 'artifact' else 'accession_number'
        return self.ddb.get_item(TableName=self.target.table(kind), Key=encode({key: identity}),
                                 ConsistentRead=True).get('Item')

    def receive(self, count=10):
        return self.sqs.receive_message(QueueUrl=self.queue_url, MaxNumberOfMessages=count,
            VisibilityTimeout=VISIBILITY_SECONDS, WaitTimeSeconds=1,
            MessageSystemAttributeNames=['ApproximateReceiveCount', 'SentTimestamp']).get('Messages', [])

    def release(self, handles):
        failures = []
        for handle in handles:
            try:
                self.sqs.change_message_visibility(QueueUrl=self.queue_url, ReceiptHandle=handle, VisibilityTimeout=0)
            except ClientError as exc:
                # The original message remains recoverable when its visibility expires.
                failures.append(exc.response['Error']['Code'])
        return failures


def capture(aws, output, *, limit=50):
    if type(limit) is not int or not 1 <= limit <= MAX_MESSAGES:
        raise ValueError('capture limit must be between 1 and 100')
    handles, messages = [], []
    # Reserve the private output before receiving anything. A crash can leave an
    # incomplete file, but never deletes evidence from SQS; load() rejects it.
    with private_file(output) as file:
        aws.verify()
        try:
            for _ in range((limit + 9) // 10 + 2):
                batch = aws.receive(min(10, limit - len(messages)))
                if not batch:
                    break
                for message in batch:
                    handles.append(message['ReceiptHandle'])
                    messages.append({k: message[k] for k in ('MessageId', 'Body', 'Attributes') if k in message})
                if len(messages) >= limit:
                    break
            document = {'format': 'finbot-failed-work-capture', 'version': VERSION,
                'target': vars(aws.target), 'captured_at': timestamp(now()), 'messages': messages}
            write_document(file, document)
        finally:
            released = aws.release(handles)
    return {'captured_messages': len(messages), 'visibility_restore_errors': released,
            'complete_queue_inventory': False}


def parse_failure(body):
    if not isinstance(body, str) or len(body.encode()) > 256 * 1024:
        raise ValueError('invalid failure envelope size')
    value = parse_json(body)
    fields = {'event_type', 'schema_version', 'failure_id', 'work_type', 'work_id', 'stage', 'terminal_at',
              'error_type', 'error', 'failed_attempts', 'cik', 'ticker', 'form_type', 'accession_number', 'source_url', 's3_uri'}
    if (not isinstance(value, dict) or set(value) != fields or value['event_type'] != 'ingestion.work_failed'
            or value['schema_version'] != '1.0' or value['work_type'] not in ('filing', 'artifact')
            or value['stage'] not in STAGE_COUNTERS or type(value['failed_attempts']) is not int
            or value['failed_attempts'] < 1):
        raise ValueError('unsupported failure envelope')
    if (any(not isinstance(value[k], str) for k in ('work_id', 'terminal_at', 'failure_id', 'cik',
            'ticker', 'form_type', 'accession_number', 'source_url'))
            or value['s3_uri'] is not None and not isinstance(value['s3_uri'], str)):
        raise ValueError('invalid failure envelope fields')
    accession = normalize_accession_number(value['accession_number'])
    if value['work_type'] == 'filing':
        if value['work_id'] != accession:
            raise ValueError('filing identity mismatch')
    else:
        parts = value['work_id'].split('/')
        if len(parts) != 2 or artifact_identity(*parts) != value['work_id'] or parts[0] != accession:
            raise ValueError('artifact identity mismatch')
    at = utc_text(datetime.fromisoformat(value['terminal_at']))
    expected = f"{value['work_type']}/{value['work_id']}/{value['stage']}/{at}"
    if at != value['terminal_at'] or value['failure_id'] != expected:
        raise ValueError('failure identity mismatch')
    if any(not isinstance(value[k], str) or not 1 <= len(value[k]) <= 2048 for k in ('error', 'error_type')):
        raise ValueError('invalid failure detail')
    return value


def validate_record(kind, raw):
    row = decode(raw)
    repository, checkpoint = ((DynamoDBArtifactRepository, ArtifactCheckpoint) if kind == 'artifact'
                              else (DynamoDBFilingRepository, FilingCheckpoint))
    source = repository._validate(row)
    return row, source, restore(checkpoint, row)


def inspect_work(aws, failure):
    """Strong reads only; no queue receives or writes during preview."""
    raw = aws.get(failure['work_type'], failure['work_id'])
    evidence = {'work': raw, 'parent': None}
    result = {'failure': failure, 'classification': 'review', 'reason': 'missing_work', 'evidence': evidence}
    if raw is None:
        return result
    row, source, checkpoint = validate_record(failure['work_type'], raw)
    if (source.accession_number, source.company_cik, source.ticker, source.form_type) != (
            failure['accession_number'], failure['cik'], failure['ticker'], failure['form_type']):
        result['reason'] = 'source_identity_changed'
        return result
    expected_url = source.sec_url if failure['work_type'] == 'artifact' else source.filing_index_url
    if expected_url != failure['source_url']:
        result['reason'] = 'source_url_changed'
        return result
    parent_row = None
    if failure['work_type'] == 'artifact':
        parent = aws.get('filing', source.accession_number)
        evidence['parent'] = parent
        if parent is None:
            result['reason'] = 'missing_parent'
            return result
        parent_row, parent_source, parent_checkpoint = validate_record('filing', parent)
        if (parent_source.company_cik != source.company_cik or parent_source.ticker != source.ticker
                or parent_source.form_type != source.form_type):
            result['reason'] = 'parent_identity_changed'
            return result
        if (parent_checkpoint.terminal_at is not None or parent_checkpoint.selection_blocked
                or parent_row.get('selection_decision') != 'SELECT'
                or parent_checkpoint.enumeration_completed_at is None
                or source.artifact_id not in (parent_checkpoint.selected_artifact_ids or ())):
            result['reason'] = 'parent_not_ready'
            return result
    if checkpoint.terminal_at is None:
        if (failure['work_type'] == 'filing' and failure['stage'] == 'ENUMERATE'
                and checkpoint.selection_decision == 'EXCLUDE'):
            # Normal routing may resolve a pre-selection failure without ever
            # producing artifacts or an earnings event. Preserve its evidence.
            excluded_after_failure = (
                checkpoint.selection_policy == POLICY_VERSION
                and checkpoint.selection_checked_at > datetime.fromisoformat(failure['terminal_at'])
                and checkpoint.enumeration_completed_at is None
                and checkpoint.failure_stage == failure['stage']
                and checkpoint.failure_at == datetime.fromisoformat(failure['terminal_at'])
                and checkpoint.failure_error == failure['error']
                and checkpoint.failures(failure['stage']) == failure['failed_attempts'])
            result.update(classification='resolved' if excluded_after_failure else 'review',
                          reason='upstream_filing_excluded' if excluded_after_failure else 'exclusion_does_not_resolve_report')
            return result
        complete = (row.get('published_at') is not None and parent_row.get('ready_published_at') is not None
                    if parent_row is not None else row.get('ready_published_at') is not None)
        completed_at = row.get('published_at') if parent_row is not None else row.get('ready_published_at')
        if complete and (datetime.fromisoformat(completed_at) < datetime.fromisoformat(failure['terminal_at'])
                         or checkpoint.failures(failure['stage']) < failure['failed_attempts']):
            result['reason'] = 'completion_does_not_resolve_report'
            return result
        result.update(classification='resolved' if complete else 'pending',
                      reason='upstream_filing_published' if complete else 'not_yet_complete')
        return result
    # Reconstruct the exact durable envelope; a newer failure cannot be retried
    # using an old report, even when the work ID happens to be the same.
    current = parse_json(WorkFailure.from_checkpoint(source, checkpoint).message)
    if current != failure:
        result['reason'] = 'terminal_failure_changed'
    elif checkpoint.dead_lettered_at is None:
        result['reason'] = 'failure_report_not_checkpointed'
    elif (failure['work_type'] == 'filing' and failure['stage'] == 'ENUMERATE'
            and all(field not in row for field in SELECTION_FIELDS)):
        # Enumeration supplies the evidence needed for routing some forms (6-K
        # in particular). Resume that stage without inventing a SELECT decision.
        result.update(classification='retryable', reason='enumeration_before_selection')
    elif row.get('selection_decision') != 'SELECT' or checkpoint.selection_policy != POLICY_VERSION:
        result['reason'] = 'selection_requires_review'
    elif failure['stage'] == 'PUBLISH':
        result['reason'] = 'publication_requires_review'
    elif (failure['work_type'], failure['stage']) in (('artifact', 'ACQUIRE'), ('filing', 'ENUMERATE')):
        result.update(classification='retryable', reason='explicit_retry_after_fix')
    else:
        result['reason'] = 'unsupported_retry_stage'
    return result


def classify(aws, failure):
    try:
        return inspect_work(aws, failure)
    except (RepositoryConflict, RepositoryDataError):
        return {'failure': failure, 'classification': 'review', 'reason': 'invalid_work_metadata', 'evidence': {}}


def preview(aws, captured, output):
    if captured['target'] != vars(aws.target):
        raise ValueError('capture target changed')
    messages = captured.get('messages', [])
    if not isinstance(messages, list) or len(messages) > MAX_MESSAGES:
        raise ValueError('capture count exceeds bound')
    aws.verify()
    entries, invalid = {}, 0
    for message in messages:
        try:
            failure = parse_failure(message['Body'])
        except (ValueError, TypeError, KeyError):
            invalid += 1
            continue
        identity = failure['failure_id']
        if identity in entries:
            if entries[identity]['failure'] != failure:
                raise ValueError('failure identity reused with changed content')
            continue
        entries[identity] = classify(aws, failure)
    plan = {'format': 'finbot-failed-work-plan', 'version': VERSION, 'target': vars(aws.target),
            'created_at': timestamp(now()), 'capture_sha256': digest(captured),
            'invalid_messages': invalid, 'entries': list(entries.values())}
    with private_file(output) as file:
        write_document(file, plan)
    return plan


def guarded_check(target, kind, raw):
    key = 'artifact_id' if kind == 'artifact' else 'accession_number'
    return {'TableName': target.table(kind), 'Key': {key: raw[key]},
        'ConditionExpression': 'attribute_exists(#key) AND #revision = :revision',
        'ExpressionAttributeNames': {'#key': key, '#revision': 'revision'},
        'ExpressionAttributeValues': {':revision': raw['revision']}}


def retry_request(target, entry):
    failure = entry['failure']
    raw = entry['evidence']['work']
    row = decode(raw)
    stage = failure['stage']
    sets = {'revision': int(row['revision']) + 1, 'pending_work_kind': stage,
            'pending_work_sort': pending_sort(datetime.fromisoformat(row['discovered_at']), failure['work_id'])}
    after = {**row, **sets}
    for name in TERMINAL_FIELDS:
        after.pop(name, None)
    validate_record(failure['work_type'], encode(after))
    update = guarded_check(target, failure['work_type'], raw)
    names, values = update['ExpressionAttributeNames'], update['ExpressionAttributeValues']
    names.update({'#terminal': 'terminal_at', '#error': 'terminal_error'})
    values.update({':terminal': raw['terminal_at'], ':error': raw['terminal_error']})
    update['ConditionExpression'] += ' AND #terminal = :terminal AND #error = :error'
    for i, (name, value) in enumerate(encode(sets).items()):
        names[f'#s{i}'], values[f':s{i}'] = name, value
    for i, name in enumerate(TERMINAL_FIELDS):
        names[f'#r{i}'] = name
    update['UpdateExpression'] = ('SET ' + ', '.join(f'#s{i} = :s{i}' for i in range(len(sets)))
        + ' REMOVE ' + ', '.join(f'#r{i}' for i in range(len(TERMINAL_FIELDS))))
    actions = [{'Update': update}]
    if entry['evidence']['parent'] is not None:
        actions.append({'ConditionCheck': guarded_check(target, 'filing', entry['evidence']['parent'])})
    return {'TransactItems': actions, 'ClientRequestToken': digest(entry)[:32]}


def select_entries(plan, failure_ids, all_resolved, action):
    for entry in plan['entries']:
        parse_failure(canonical(entry['failure']))
    entries = {e['failure']['failure_id']: e for e in plan['entries']}
    if len(entries) != len(plan['entries']) or len(entries) > MAX_MESSAGES:
        raise ValueError('invalid plan identities or count')
    if all_resolved:
        if action != 'acknowledge' or failure_ids:
            raise ValueError('--all-resolved is exclusive to acknowledgment without selected IDs')
        failure_ids = [key for key, entry in entries.items() if entry['classification'] == 'resolved']
    if not failure_ids or len(set(failure_ids)) != len(failure_ids) or any(key not in entries for key in failure_ids):
        raise ValueError('select unique failure IDs from the reviewed plan')
    expected = 'resolved' if action == 'acknowledge' else 'retryable'
    selected = {key: entries[key] for key in failure_ids}
    if any(entry['classification'] != expected for entry in selected.values()):
        raise ValueError('selected action does not match the reviewed classification')
    return selected


def recheck(aws, entry):
    latest = classify(aws, entry['failure'])
    if digest(latest) != digest(entry):
        raise ValueError('work changed since preview; capture/preview again')


def acknowledge(aws, selected, audit):
    held, deleted, observed = {}, 0, set()
    received = 0
    try:
        # Bounded best-effort pass; SQS short batches/duplicates can leave reports
        # unseen. Keep unmatched reports invisible until the end of this pass.
        for _ in range((MAX_MESSAGES + 9) // 10 + 2):
            batch = aws.receive(min(10, MAX_MESSAGES - received))
            if not batch:
                break
            received += len(batch)
            held.update({message['ReceiptHandle']: True for message in batch})
            for message in batch:
                handle = message['ReceiptHandle']
                try:
                    failure = parse_failure(message['Body'])
                except (ValueError, TypeError, KeyError):
                    continue
                entry = selected.get(failure['failure_id'])
                if entry is None or entry['failure'] != failure:
                    continue
                recheck(aws, entry)
                sync_write(audit, {'event': 'acknowledgment_attempt', 'at': timestamp(now()),
                    'failure': failure, 'message_id': message['MessageId'], 'evidence': entry['evidence']})
                aws.sqs.delete_message(QueueUrl=aws.queue_url, ReceiptHandle=handle)
                held.pop(handle)
                deleted += 1
                observed.add(failure['failure_id'])
                sync_write(audit, {'event': 'acknowledged', 'at': timestamp(now()),
                    'failure_id': failure['failure_id'], 'message_id': message['MessageId']})
            if received >= MAX_MESSAGES:
                break
    finally:
        errors = aws.release(list(held))
        sync_write(audit, {'event': 'visibility_restored', 'errors': errors})
    return {'deleted_messages': deleted, 'resolved_failure_ids_seen': sorted(observed),
            'selected_failure_ids_not_seen': sorted(set(selected) - observed),
            'visibility_restore_errors': errors, 'complete_queue_inventory': False}


def apply(aws, plan, action, audit_path, *, failure_ids=(), all_resolved=False, reason=''):
    if plan['target'] != vars(aws.target):
        raise ValueError('plan target changed')
    if action not in ('retry', 'acknowledge'):
        raise ValueError('invalid recovery action')
    selected = select_entries(plan, list(failure_ids), all_resolved, action)
    if action == 'retry' and not 8 <= len(reason) <= 500:
        raise ValueError('retry requires a brief --reason describing the deployed fix')
    with private_file(audit_path) as audit:
        aws.verify()
        sync_write(audit, {'event': 'started', 'at': timestamp(now()), 'action': action,
            'target': plan['target'], 'plan_sha256': digest(plan), 'failure_ids': list(selected), 'reason': reason})
        # Fail before the first mutation if any selected work has changed.
        for entry in selected.values():
            recheck(aws, entry)
        if action == 'acknowledge':
            result = acknowledge(aws, selected, audit)
        else:
            completed = []
            for identity, entry in selected.items():
                request = retry_request(aws.target, entry)
                sync_write(audit, {'event': 'retry_attempt', 'at': timestamp(now()),
                    'failure': entry['failure'], 'evidence': entry['evidence'], 'request': request})
                aws.ddb.transact_write_items(**request)
                completed.append(identity)
                sync_write(audit, {'event': 'retry_queued', 'at': timestamp(now()), 'failure_id': identity})
            result = {'retry_queued': completed, 'failure_counters_preserved': True}
        sync_write(audit, {'event': 'finished', 'at': timestamp(now()), 'result': result})
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('capture', 'preview', 'retry', 'acknowledge'), nargs='?', default='preview')
    parser.add_argument('--account')
    parser.add_argument('--region', default='us-east-1')
    parser.add_argument('--prefix', default='finbot-prod')
    parser.add_argument('--profile')
    parser.add_argument('--capture', type=Path)
    parser.add_argument('--plan', type=Path)
    parser.add_argument('--output', type=Path)
    parser.add_argument('--audit', type=Path)
    parser.add_argument('--limit', type=int, default=50)
    parser.add_argument('--failure-id', action='append', default=[])
    parser.add_argument('--all-resolved', action='store_true')
    parser.add_argument('--reason', default='')
    parser.add_argument('--execute', action='store_true', help='Explicitly apply the selected retry/acknowledgment action')
    args = parser.parse_args(argv)
    try:
        if args.action == 'capture':
            if not args.account or args.output is None:
                parser.error('capture requires --account and --output (temporarily changes SQS visibility/receive counts)')
            target = Target(args.account, args.region, args.prefix)
            document = None
        else:
            source = args.capture if args.action == 'preview' else args.plan
            if source is None or (args.action == 'preview' and args.output is None):
                parser.error('preview requires --capture and --output; apply actions require --plan and --audit')
            document = load(source, 'finbot-failed-work-capture' if args.action == 'preview' else 'finbot-failed-work-plan')
            target = Target(**document['target'])
            if args.action != 'preview' and (not args.execute or args.audit is None):
                parser.error('retry/acknowledge require --execute and a new --audit path')
        session = boto3.Session(profile_name=args.profile, region_name=target.region)
        aws = AWS(target, session=session)
        if args.action == 'capture':
            result = capture(aws, args.output, limit=args.limit)
        elif args.action == 'preview':
            plan = preview(aws, document, args.output)
            result = {'invalid_messages': plan['invalid_messages'], 'entries': [
                {'failure_id': e['failure']['failure_id'], 'ticker': e['failure']['ticker'],
                 'classification': e['classification'], 'reason': e['reason']} for e in plan['entries']]}
        else:
            result = apply(aws, document, args.action, args.audit, failure_ids=args.failure_id,
                           all_resolved=args.all_resolved, reason=args.reason)
        print(json.dumps(result, indent=2))
        return 2 if result.get('selected_failure_ids_not_seen') or result.get('visibility_restore_errors') else 0
    except ClientError as exc:
        # AWS messages can include request data; return only the safe service code.
        print(json.dumps({'error': 'AWS operation failed', 'code': exc.response['Error']['Code']}))
        return 1
    except BotoCoreError as exc:
        print(json.dumps({'error': 'AWS transport failed; inspect the private audit before retrying', 'code': type(exc).__name__}))
        return 1
    except ValueError as exc:
        print(json.dumps({'error': 'Operation refused', 'detail': str(exc)}))
        return 1
    except (KeyError, TypeError, OSError) as exc:
        print(json.dumps({'error': type(exc).__name__, 'detail': 'Operation refused or incomplete; inspect the private capture/plan/audit and create a fresh preview.'}))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
