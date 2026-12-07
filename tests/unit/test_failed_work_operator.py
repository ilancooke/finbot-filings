"""Offline operator plans, races, bounded SQS handling and recovery evidence."""

from copy import deepcopy
from datetime import timedelta
import json
from types import SimpleNamespace

import boto3
from botocore.exceptions import ClientError
from botocore.stub import Stubber
import pytest

from scripts import failed_work as ops
from finbot_ingestion.domain import Artifact
from finbot_ingestion.domain.checkpoints import ArtifactCheckpoint, FilingCheckpoint
from finbot_ingestion.messaging.dead_letter import WorkFailure
from finbot_ingestion.repositories.dynamodb.serialization import decode, encode, pending_sort, record, restore, timestamp
from finbot_ingestion.selection.policy import POLICY_VERSION
from tests.support.dynamodb import ACCESSION, NOW, make_artifact, make_filing

TARGET = ops.Target('123456789012', 'us-east-1', 'finbot-test')
IMAGE = ACCESSION + '/page.jpg'


def records(*, resolved=False, kind='artifact', stage='ACQUIRE', count=1):
    selection = dict(selection_policy=POLICY_VERSION, selection_decision='SELECT',
                     selection_reason='supporting_content_image', selection_checked_at=NOW)
    terminal = dict(failure_stage=stage, failure_error='synthetic failure', failure_at=NOW,
        terminal_stage=stage, terminal_error='synthetic failure', terminal_error_type='SECDataError',
        terminal_at=NOW, dead_lettered_at=NOW + timedelta(seconds=1),
        **{ops.STAGE_COUNTERS[stage]: count})
    parent = {**record(make_filing()), **record(FilingCheckpoint(accession_number=ACCESSION,
        enumeration_completed_at=NOW, resolved_primary_document_name='Primary.htm', enumerated_artifact_count=2,
        selected_artifact_ids=(ACCESSION + '/Primary.htm', IMAGE), **selection)), 'revision': 4}
    parent.update(pending_work_kind='PUBLISH', pending_work_sort=pending_sort(NOW, ACCESSION))
    if kind == 'filing':
        checkpoint = FilingCheckpoint(accession_number=ACCESSION, **selection, **terminal)
        current = {**record(make_filing()), **record(checkpoint), 'revision': 3}
        source = make_filing()
    else:
        checkpoint = ArtifactCheckpoint(artifact_id=IMAGE, **selection, **terminal)
        source = make_artifact('page.jpg')
        if stage == 'PUBLISH':
            from dataclasses import replace
            source = replace(source, stored_at=NOW, s3_uri='s3://artifacts/page.jpg', size_bytes=12)
        current = {**record(source), **record(checkpoint), 'revision': 3, 'retry_count': count}
    failure = json.loads(WorkFailure.from_checkpoint(source, checkpoint).message)
    if resolved:
        for key in ops.TERMINAL_FIELDS:
            current.pop(key, None)
        parent.pop('pending_work_kind')
        parent.pop('pending_work_sort')
        parent.update(ready_snapshot_id='a' * 64, ready_published_at=timestamp(NOW + timedelta(seconds=3)))
        if kind == 'artifact':
            current.update(stored_at=timestamp(NOW + timedelta(seconds=2)),
                published_at=timestamp(NOW + timedelta(seconds=3)), s3_uri='s3://artifacts/page.jpg', size_bytes=12)
        else:
            current.update({k: v for k, v in parent.items() if k not in current})
            current.update(ready_snapshot_id='a' * 64, ready_published_at=timestamp(NOW + timedelta(seconds=3)))
    return failure, encode(current), encode(parent)


def message(failure, identifier='one'):
    return {'MessageId': identifier, 'ReceiptHandle': 'handle-' + identifier,
            'Body': ops.canonical(failure), 'Attributes': {'ApproximateReceiveCount': '1'}}


class FakeAWS:
    def __init__(self, failure, raw, parent):
        self.target = TARGET
        self.queue_url = 'https://sqs.us-east-1.amazonaws.com/123456789012/finbot-test-failed-work'
        self.failure = failure
        self.rows = {(failure['work_type'], failure['work_id']): raw}
        if failure['work_type'] == 'artifact':
            self.rows['filing', ACCESSION] = parent
        self.sqs = self.ddb = self
        self.batches, self.deleted, self.released, self.transactions, self.reads = [], [], [], [], []
        self.receives = self.verifications = 0
        self.audit = None
        self.race = False

    def verify(self):
        self.verifications += 1

    def get(self, kind, identity):
        self.reads.append((kind, identity))
        return deepcopy(self.rows.get((kind, identity)))

    def receive(self, count=10):
        self.receives += 1
        return self.batches.pop(0) if self.batches else []

    def release(self, handles):
        self.released.extend(handles)
        return []

    def delete_message(self, **kwargs):
        if self.audit is not None:
            assert 'acknowledgment_attempt' in self.audit.read_text()
        self.deleted.append(kwargs)

    def transact_write_items(self, **kwargs):
        if self.audit is not None:
            assert 'retry_attempt' in self.audit.read_text()
        self.transactions.append(deepcopy(kwargs))
        if self.race:
            raise ClientError({'Error': {'Code': 'TransactionCanceledException', 'Message': 'race'}}, 'TransactWriteItems')
        update = kwargs['TransactItems'][0]['Update']
        kind = 'artifact' if update['TableName'].endswith('-artifacts') else 'filing'
        key = next(iter(update['Key'].values()))['S']
        current = self.rows[kind, key]
        assert current['revision'] == update['ExpressionAttributeValues'][':revision']
        sets, removes = update['UpdateExpression'].split(' REMOVE ')
        for part in sets.removeprefix('SET ').split(', '):
            name, value = part.split(' = ')
            current[update['ExpressionAttributeNames'][name]] = update['ExpressionAttributeValues'][value]
        for name in removes.split(', '):
            current.pop(update['ExpressionAttributeNames'][name], None)


def setup(*, resolved=False, kind='artifact', stage='ACQUIRE', count=1):
    failure, raw, parent = records(resolved=resolved, kind=kind, stage=stage, count=count)
    aws = FakeAWS(failure, raw, parent)
    return aws, failure


def plan(aws, failure, tmp_path):
    captured = {'format': 'finbot-failed-work-capture', 'version': 1,
        'target': vars(TARGET), 'captured_at': timestamp(NOW), 'messages': [message(failure)]}
    return ops.preview(aws, captured, tmp_path / 'plan.json')


def before_selection(form='6-K'):
    failure, raw, parent = records(kind='filing', stage='ENUMERATE', count=3)
    row = decode(raw)
    for key in ops.SELECTION_FIELDS:
        row.pop(key)
    row['form_type'] = failure['form_type'] = form
    return FakeAWS(failure, encode(row), parent), failure


def excluded_after_retry():
    aws, failure = before_selection()
    row = decode(aws.rows['filing', ACCESSION])
    for key in ops.TERMINAL_FIELDS:
        row.pop(key)
    row.update(selection_policy=POLICY_VERSION, selection_decision='EXCLUDE',
               selection_reason='non_results_6_k',
               selection_checked_at=timestamp(NOW + timedelta(seconds=2)), revision=5)
    aws.rows['filing', ACCESSION] = encode(row)
    return aws, failure


def audit_lines(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def test_capture_preserves_payload_without_receipt_handles_and_restores_visibility(tmp_path):
    aws, failure = setup()
    aws.batches = [[message(failure)]]
    output = tmp_path / 'capture.json'
    report = ops.capture(aws, output)
    captured = ops.load(output, 'finbot-failed-work-capture')
    assert captured['messages'][0]['Body'] == ops.canonical(failure)
    assert 'ReceiptHandle' not in captured['messages'][0]
    assert output.stat().st_mode & 0o777 == 0o600
    assert report['captured_messages'] == 1 and report['complete_queue_inventory'] is False
    assert aws.released == ['handle-one'] and not aws.deleted and not aws.transactions


def test_capture_existing_output_refuses_before_receive(tmp_path):
    aws, _ = setup()
    output = tmp_path / 'existing.json'
    output.write_text('keep')
    with pytest.raises(FileExistsError):
        ops.capture(aws, output)
    assert aws.receives == 0 and output.read_text() == 'keep'


@pytest.mark.parametrize('limit', [0, 101, True])
def test_capture_is_bounded(tmp_path, limit):
    aws, _ = setup()
    with pytest.raises(ValueError):
        ops.capture(aws, tmp_path / 'capture.json', limit=limit)
    assert aws.receives == 0


def test_capture_crash_retains_queue_messages_and_releases_receipts(tmp_path, monkeypatch):
    aws, failure = setup()
    aws.batches = [[message(failure)]]
    monkeypatch.setattr(ops, 'write_document', lambda *a: (_ for _ in ()).throw(OSError('disk full')))
    with pytest.raises(OSError):
        ops.capture(aws, tmp_path / 'capture.json')
    assert aws.released == ['handle-one'] and not aws.deleted


@pytest.mark.parametrize('resolved,expected', [(False, 'retryable'), (True, 'resolved')])
def test_preview_is_read_only_and_deduplicates_failure_ids(tmp_path, resolved, expected):
    aws, failure = setup(resolved=resolved)
    captured = {'target': vars(TARGET), 'messages': [message(failure), message(failure, 'duplicate')]}
    result = ops.preview(aws, captured, tmp_path / 'plan.json')
    assert len(result['entries']) == 1 and result['entries'][0]['classification'] == expected
    assert aws.receives == 0 and not aws.deleted and not aws.transactions
    assert ops.load(tmp_path / 'plan.json', 'finbot-failed-work-plan') == result


def test_operator_file_tampering_is_rejected(tmp_path):
    aws, failure = setup()
    plan(aws, failure, tmp_path)
    p = tmp_path / 'plan.json'
    value = json.loads(p.read_text())
    value['entries'][0]['classification'] = 'resolved'
    p.write_text(json.dumps(value))
    with pytest.raises(ValueError, match='changed'):
        ops.load(p, 'finbot-failed-work-plan')


@pytest.mark.parametrize('kind,stage', [('artifact', 'ACQUIRE'), ('filing', 'ENUMERATE')])
@pytest.mark.parametrize('count', [1, 3])
def test_retry_preserves_counts_and_error_history_and_uses_guarded_transaction(tmp_path, kind, stage, count):
    aws, failure = setup(kind=kind, stage=stage, count=count)
    reviewed = plan(aws, failure, tmp_path)
    before = decode(aws.rows[kind, failure['work_id']])
    audit = aws.audit = tmp_path / 'audit.jsonl'
    result = ops.apply(aws, reviewed, 'retry', audit, failure_ids=[failure['failure_id']], reason='deployed tested source fix')
    after = decode(aws.rows[kind, failure['work_id']])
    assert result['retry_queued'] == [failure['failure_id']]
    assert after[ops.STAGE_COUNTERS[stage]] == count and after['retry_count'] == before['retry_count']
    assert after['failure_error'] == before['failure_error'] and after['failure_at'] == before['failure_at']
    assert not any(k in after for k in ops.TERMINAL_FIELDS)
    assert after['pending_work_kind'] == stage and after['revision'] == before['revision'] + 1
    ops.validate_record(kind, aws.rows[kind, failure['work_id']])
    request = aws.transactions[0]
    update = request['TransactItems'][0]['Update']
    assert '#revision = :revision' in update['ConditionExpression'] and '#terminal = :terminal' in update['ConditionExpression']
    assert len(request['TransactItems']) == (2 if kind == 'artifact' else 1)
    assert not aws.deleted
    assert audit_lines(audit)[1]['event'] == 'retry_attempt'


@pytest.mark.parametrize('form', ['6-K', '6-K/A', '8-K', '10-Q'])
def test_enumeration_can_resume_before_any_selection_without_forcing_eligibility(tmp_path, form):
    aws, failure = before_selection(form)
    reviewed = plan(aws, failure, tmp_path)
    entry = reviewed['entries'][0]
    assert (entry['classification'], entry['reason']) == ('retryable', 'enumeration_before_selection')
    before = decode(aws.rows['filing', ACCESSION])
    audit = aws.audit = tmp_path / 'retry-audit'
    result = ops.apply(aws, reviewed, 'retry', audit, failure_ids=[failure['failure_id']],
                       reason='deployed optional submission archive fix')
    after = decode(aws.rows['filing', ACCESSION])
    assert result['retry_queued'] == [failure['failure_id']]
    assert after['pending_work_kind'] == 'ENUMERATE' and after['revision'] == before['revision'] + 1
    assert not any(key in after for key in ops.SELECTION_FIELDS + ops.TERMINAL_FIELDS)
    for key, value in before.items():
        if key not in ops.TERMINAL_FIELDS + ('revision',):
            assert after[key] == value
    ops.validate_record('filing', aws.rows['filing', ACCESSION])
    assert len(aws.transactions) == 1 and not aws.deleted
    update = aws.transactions[0]['TransactItems'][0]['Update']
    assert '#revision = :revision' in update['ConditionExpression']
    assert '#terminal = :terminal' in update['ConditionExpression']
    assert audit_lines(audit)[1]['evidence']['work'] == encode(before)


@pytest.mark.parametrize('decision,policy', [
    ('EXCLUDE', POLICY_VERSION), ('UNRESOLVED', POLICY_VERSION), ('SELECT', 'old-policy'),
])
def test_preselection_retry_does_not_reopen_recorded_selection(decision, policy):
    aws, failure = setup(kind='filing', stage='ENUMERATE')
    aws.rows['filing', ACCESSION].update(encode({'selection_decision': decision, 'selection_policy': policy}))
    assert ops.classify(aws, failure)['reason'] == 'selection_requires_review'
    assert not aws.transactions and not aws.deleted


@pytest.mark.parametrize('field', ops.SELECTION_FIELDS)
def test_partial_or_null_selection_is_not_treated_as_unrecorded(field):
    aws, failure = before_selection()
    aws.rows['filing', ACCESSION][field] = {'NULL': True}
    assert ops.classify(aws, failure)['classification'] == 'review'
    assert not aws.transactions


def test_preselection_exception_does_not_apply_to_artifact_acquisition():
    aws, failure = setup()
    for field in ops.SELECTION_FIELDS:
        aws.rows['artifact', IMAGE].pop(field)
    assert ops.classify(aws, failure)['reason'] == 'selection_requires_review'


def test_selection_recorded_after_preview_invalidates_preselection_retry(tmp_path):
    aws, failure = before_selection()
    reviewed = plan(aws, failure, tmp_path)
    aws.rows['filing', ACCESSION].update(encode(dict(selection_policy=POLICY_VERSION,
        selection_decision='EXCLUDE', selection_reason='non_results_6_k',
        selection_checked_at=timestamp(NOW + timedelta(seconds=1)), revision=4)))
    with pytest.raises(ValueError, match='changed since preview'):
        ops.apply(aws, reviewed, 'retry', tmp_path / 'audit', failure_ids=[failure['failure_id']],
                  reason='deployed optional submission archive fix')
    assert not aws.transactions and not aws.deleted


def test_changed_work_after_preview_prevents_retry(tmp_path):
    aws, failure = setup()
    reviewed = plan(aws, failure, tmp_path)
    aws.rows['artifact', IMAGE]['revision']['N'] = '99'
    with pytest.raises(ValueError, match='changed since preview'):
        ops.apply(aws, reviewed, 'retry', tmp_path / 'audit', failure_ids=[failure['failure_id']], reason='deployed source fix')
    assert not aws.transactions


def test_conditional_race_does_not_blindly_reset_or_retry(tmp_path):
    aws, failure = setup()
    reviewed = plan(aws, failure, tmp_path)
    before = deepcopy(aws.rows)
    aws.race = True
    with pytest.raises(ClientError):
        ops.apply(aws, reviewed, 'retry', tmp_path / 'audit', failure_ids=[failure['failure_id']], reason='deployed source fix')
    assert len(aws.transactions) == 1 and aws.rows == before and not aws.deleted
    assert audit_lines(tmp_path / 'audit')[-1]['event'] == 'retry_attempt'


def test_completed_work_cannot_be_retried(tmp_path):
    aws, failure = setup(resolved=True)
    reviewed = plan(aws, failure, tmp_path)
    with pytest.raises(ValueError, match='classification'):
        ops.apply(aws, reviewed, 'retry', tmp_path / 'audit', failure_ids=[failure['failure_id']], reason='do not rerun accepted work')
    assert not aws.transactions


def test_publication_failures_are_review_only():
    aws, failure = setup(stage='PUBLISH')
    result = ops.classify(aws, failure)
    assert result['classification'] == 'review' and result['reason'] == 'publication_requires_review'


def test_failure_report_not_checkpointed_is_not_retried():
    aws, failure = setup()
    aws.rows['artifact', IMAGE].pop('dead_lettered_at')
    aws.rows['artifact', IMAGE].update(encode({'pending_work_kind': 'DEAD_LETTER', 'pending_work_sort': pending_sort(NOW, IMAGE)}))
    assert ops.classify(aws, failure)['reason'] == 'failure_report_not_checkpointed'


@pytest.mark.parametrize('change', ['new_terminal', 'source', 'parent', 'missing', 'invalid'])
def test_unknown_or_changed_failures_require_review(change):
    aws, failure = setup()
    if change == 'new_terminal':
        row = aws.rows['artifact', IMAGE]
        for k in ('failure_at', 'terminal_at'):
            row[k] = {'S': timestamp(NOW + timedelta(seconds=1))}
    elif change == 'source':
        failure['ticker'] = 'MSFT'
    elif change == 'parent':
        aws.rows.pop(('filing', ACCESSION))
    elif change == 'missing':
        aws.rows.pop(('artifact', IMAGE))
    else:
        aws.rows['artifact', IMAGE]['repository_schema_version'] = {'N': '999'}
    assert ops.classify(aws, failure)['classification'] == 'review'


def test_acknowledgment_deletes_only_selected_resolved_reports_and_handles_duplicates(tmp_path):
    aws, failure = setup(resolved=True)
    reviewed = plan(aws, failure, tmp_path)
    other = deepcopy(failure)
    other['terminal_at'] = timestamp(NOW - timedelta(seconds=1))
    other['failure_id'] = f"artifact/{IMAGE}/ACQUIRE/{other['terminal_at']}"
    bad = {'MessageId': 'bad', 'ReceiptHandle': 'bad-handle', 'Body': 'invalid'}
    aws.batches = [[message(failure), message(other, 'unselected'), bad, message(failure, 'duplicate')]]
    audit = aws.audit = tmp_path / 'audit'
    result = ops.apply(aws, reviewed, 'acknowledge', audit, all_resolved=True)
    assert result['deleted_messages'] == 2 and result['selected_failure_ids_not_seen'] == []
    assert {x['ReceiptHandle'] for x in aws.deleted} == {'handle-one', 'handle-duplicate'}
    assert set(aws.released) == {'handle-unselected', 'bad-handle'}
    assert not aws.transactions
    assert sum(x['event'] == 'acknowledged' for x in audit_lines(audit)) == 2


def test_normal_exclusion_after_recovery_resolves_only_the_old_enumeration_report(tmp_path):
    aws, failure = excluded_after_retry()
    before = deepcopy(aws.rows)
    reviewed = plan(aws, failure, tmp_path)
    entry = reviewed['entries'][0]
    assert (entry['classification'], entry['reason']) == ('resolved', 'upstream_filing_excluded')
    aws.batches = [[message(failure)]]
    audit = aws.audit = tmp_path / 'ack-audit'
    result = ops.apply(aws, reviewed, 'acknowledge', audit, all_resolved=True)
    assert result['deleted_messages'] == 1 and aws.rows == before
    assert not aws.transactions
    assert audit_lines(audit)[1]['evidence']['work'] == before['filing', ACCESSION]


@pytest.mark.parametrize('change', [
    'unresolved', 'old_policy', 'earlier_exclusion', 'same_time_exclusion',
    'changed_error', 'changed_failure_time', 'more_failures', 'fewer_failures',
])
def test_exclusion_without_matching_recovery_proof_cannot_acknowledge(tmp_path, change):
    aws, failure = excluded_after_retry()
    row = decode(aws.rows['filing', ACCESSION])
    if change == 'unresolved':
        row['selection_decision'] = 'UNRESOLVED'
    elif change == 'old_policy':
        row['selection_policy'] = 'old-policy'
    elif change == 'earlier_exclusion':
        row['selection_checked_at'] = timestamp(NOW - timedelta(seconds=1))
    elif change == 'same_time_exclusion':
        row['selection_checked_at'] = timestamp(NOW)
    elif change == 'changed_error':
        row['failure_error'] = 'another failure'
    elif change == 'changed_failure_time':
        row['failure_at'] = timestamp(NOW + timedelta(seconds=1))
    elif change == 'more_failures':
        row['enumeration_failures'] += 1
    else:
        row['enumeration_failures'] -= 1
    aws.rows['filing', ACCESSION] = encode(row)
    reviewed = plan(aws, failure, tmp_path)
    assert reviewed['entries'][0]['classification'] != 'resolved'
    with pytest.raises(ValueError):
        ops.apply(aws, reviewed, 'acknowledge', tmp_path / 'audit', failure_ids=[failure['failure_id']])
    assert not aws.deleted and aws.receives == 0


def test_exclusion_is_rechecked_after_receiving_before_any_acknowledgment(tmp_path):
    aws, failure = excluded_after_retry()
    reviewed = plan(aws, failure, tmp_path)
    def raced(count=10):
        aws.rows['filing', ACCESSION].update(encode({'selection_decision': 'UNRESOLVED', 'revision': 6}))
        return [message(failure)]
    aws.receive = raced
    with pytest.raises(ValueError, match='changed since preview'):
        ops.apply(aws, reviewed, 'acknowledge', tmp_path / 'audit', all_resolved=True)
    assert not aws.deleted and aws.released == ['handle-one']


def test_acknowledgment_unseen_reports_are_reported_without_claiming_queue_empty(tmp_path):
    aws, failure = setup(resolved=True)
    reviewed = plan(aws, failure, tmp_path)
    result = ops.apply(aws, reviewed, 'acknowledge', tmp_path / 'audit', all_resolved=True)
    assert result['deleted_messages'] == 0
    assert result['selected_failure_ids_not_seen'] == [failure['failure_id']]
    assert result['complete_queue_inventory'] is False


def test_acknowledgment_cannot_delete_unresolved_work(tmp_path):
    aws, failure = setup()
    reviewed = plan(aws, failure, tmp_path)
    with pytest.raises(ValueError):
        ops.apply(aws, reviewed, 'acknowledge', tmp_path / 'audit', failure_ids=[failure['failure_id']])
    assert not aws.deleted and aws.receives == 0


def test_changed_work_during_receive_stops_acknowledgment_and_releases_entire_batch(tmp_path):
    aws, failure = setup(resolved=True)
    reviewed = plan(aws, failure, tmp_path)
    def raced(count=10):
        aws.rows['artifact', IMAGE]['revision']['N'] = '99'
        return [message(failure), message(failure, 'two')]
    aws.receive = raced
    with pytest.raises(ValueError, match='changed since preview'):
        ops.apply(aws, reviewed, 'acknowledge', tmp_path / 'audit', all_resolved=True)
    assert not aws.deleted and set(aws.released) == {'handle-one', 'handle-two'}


@pytest.mark.parametrize('mutate', [lambda x: x.update(failed_attempts=True),
    lambda x: x.update(failure_id='wrong'), lambda x: x.update(event_type='other'),
    lambda x: x.update(work_id='../../wrong'), lambda x: x.update(extra='unknown'),
    lambda x: x.update(terminal_at='2026-10-08T20:00:00')])
def test_invalid_failure_envelopes_are_rejected(mutate):
    _, failure = setup()
    mutate(failure)
    with pytest.raises((ValueError, TypeError)):
        ops.parse_failure(json.dumps(failure))


def test_duplicate_json_keys_are_rejected():
    with pytest.raises(ValueError):
        ops.parse_failure('{"event_type":"one","event_type":"two"}')


def test_preview_retains_invalid_messages_for_operator_review(tmp_path):
    aws, failure = setup()
    result = ops.preview(aws, {'target': vars(TARGET), 'messages': [{'Body': 'bad'}, message(failure)]}, tmp_path / 'plan')
    assert result['invalid_messages'] == 1 and len(result['entries']) == 1
    assert not aws.deleted


@pytest.mark.parametrize('wrong', ['account', 'queue'])
def test_aws_identity_is_verified_before_processing(wrong):
    aws = object.__new__(ops.AWS)
    aws.target = TARGET
    aws.sts = SimpleNamespace(get_caller_identity=lambda: {'Account': '999999999999' if wrong == 'account' else TARGET.account})
    aws.sqs = SimpleNamespace(get_queue_url=lambda **kw: {'QueueUrl': 'queue'},
        get_queue_attributes=lambda **kw: {'Attributes': {'QueueArn': 'wrong' if wrong == 'queue' else TARGET.queue_arn}})
    with pytest.raises(ValueError):
        aws.verify()


def test_execute_flag_is_required_before_creating_clients(tmp_path, monkeypatch):
    aws, failure = setup(resolved=True)
    plan(aws, failure, tmp_path)
    monkeypatch.setattr(ops.boto3, 'Session', lambda **kw: pytest.fail('created AWS session'))
    with pytest.raises(SystemExit):
        ops.main(['acknowledge', '--plan', str(tmp_path / 'plan.json'), '--audit', str(tmp_path / 'audit'), '--all-resolved'])


def test_existing_audit_refuses_before_any_mutation(tmp_path):
    aws, failure = setup(resolved=True)
    reviewed = plan(aws, failure, tmp_path)
    audit = tmp_path / 'audit'
    audit.write_text('prior evidence')
    with pytest.raises(FileExistsError):
        ops.apply(aws, reviewed, 'acknowledge', audit, all_resolved=True)
    assert not aws.deleted and aws.receives == 0 and audit.read_text() == 'prior evidence'


def test_real_sdk_preview_uses_verified_target_and_strong_reads_only(tmp_path):
    aws = ops.AWS(TARGET, session=boto3.Session(region_name=TARGET.region))
    failure, raw, parent = records(resolved=True)
    queue = 'https://sqs.us-east-1.amazonaws.com/123456789012/finbot-test-failed-work'
    with Stubber(aws.sts) as sts, Stubber(aws.sqs) as sqs, Stubber(aws.ddb) as ddb:
        sts.add_response('get_caller_identity', {'Account': TARGET.account}, {})
        sqs.add_response('get_queue_url', {'QueueUrl': queue}, {'QueueName': TARGET.queue_name,
                         'QueueOwnerAWSAccountId': TARGET.account})
        sqs.add_response('get_queue_attributes', {'Attributes': {'QueueArn': TARGET.queue_arn}},
                         {'QueueUrl': queue, 'AttributeNames': ['QueueArn', 'RedrivePolicy']})
        ddb.add_response('get_item', {'Item': raw}, {'TableName': TARGET.table('artifact'),
                         'Key': {'artifact_id': {'S': IMAGE}}, 'ConsistentRead': True})
        ddb.add_response('get_item', {'Item': parent}, {'TableName': TARGET.table('filing'),
                         'Key': {'accession_number': {'S': ACCESSION}}, 'ConsistentRead': True})
        result = ops.preview(aws, {'target': vars(TARGET), 'messages': [message(failure)]}, tmp_path / 'plan')
        assert result['entries'][0]['classification'] == 'resolved'
        sts.assert_no_pending_responses()
        sqs.assert_no_pending_responses()
        ddb.assert_no_pending_responses()


@pytest.mark.parametrize('preselection', [False, True])
def test_retry_request_passes_sdk_wire_validation(tmp_path, preselection):
    from botocore.session import get_session
    from botocore.validate import validate_parameters
    aws, failure = before_selection() if preselection else setup()
    entry = plan(aws, failure, tmp_path)['entries'][0]
    request = ops.retry_request(TARGET, entry)
    shape = get_session().get_service_model('dynamodb').operation_model('TransactWriteItems').input_shape
    validate_parameters(request, shape)


def test_real_sdk_capture_receives_then_releases_without_deleting(tmp_path):
    aws = ops.AWS(TARGET, session=boto3.Session(region_name=TARGET.region))
    _, failure = setup()
    queue = 'https://sqs.us-east-1.amazonaws.com/123456789012/finbot-test-failed-work'
    received = message(failure)
    with Stubber(aws.sts) as sts, Stubber(aws.sqs) as sqs:
        sts.add_response('get_caller_identity', {'Account': TARGET.account}, {})
        sqs.add_response('get_queue_url', {'QueueUrl': queue}, {'QueueName': TARGET.queue_name,
                         'QueueOwnerAWSAccountId': TARGET.account})
        sqs.add_response('get_queue_attributes', {'Attributes': {'QueueArn': TARGET.queue_arn}},
                         {'QueueUrl': queue, 'AttributeNames': ['QueueArn', 'RedrivePolicy']})
        receive = dict(QueueUrl=queue, MaxNumberOfMessages=10, VisibilityTimeout=120,
                       WaitTimeSeconds=1, MessageSystemAttributeNames=['ApproximateReceiveCount', 'SentTimestamp'])
        sqs.add_response('receive_message', {'Messages': [received]}, receive)
        sqs.add_response('receive_message', {}, receive)
        sqs.add_response('change_message_visibility', {}, dict(QueueUrl=queue,
                         ReceiptHandle='handle-one', VisibilityTimeout=0))
        assert ops.capture(aws, tmp_path / 'capture')['captured_messages'] == 1
        sts.assert_no_pending_responses()
        sqs.assert_no_pending_responses()


def test_failure_identity_payload_conflicts_refuse_preview(tmp_path):
    aws, failure = setup()
    other = deepcopy(failure)
    other['error'] = 'different content under the same failure ID'
    with pytest.raises(ValueError, match='identity reused'):
        ops.preview(aws, {'target': vars(TARGET), 'messages': [message(failure), message(other)]}, tmp_path / 'plan')
    assert not aws.deleted and not (tmp_path / 'plan').exists()


def test_acknowledgment_has_a_hard_receive_bound(tmp_path):
    aws, failure = setup(resolved=True)
    reviewed = plan(aws, failure, tmp_path)
    def receive(count=10):
        aws.receives += 1
        return [{'MessageId': str(aws.receives) + '-' + str(i),
                 'ReceiptHandle': str(aws.receives) + '-' + str(i), 'Body': 'unknown'} for i in range(count)]
    aws.receive = receive
    result = ops.apply(aws, reviewed, 'acknowledge', tmp_path / 'audit', all_resolved=True)
    assert aws.receives == 10 and len(aws.released) == 100 and not aws.deleted
    assert result['selected_failure_ids_not_seen'] == [failure['failure_id']]


@pytest.mark.parametrize('key,value', [('work_id', None), ('terminal_at', None), ('s3_uri', []), ('source_url', {})])
def test_malformed_envelope_field_types_are_rejected(key, value):
    _, failure = setup()
    failure[key] = value
    with pytest.raises(ValueError):
        ops.parse_failure(json.dumps(failure))


def test_completed_record_cannot_resolve_a_later_failure():
    aws, failure = setup(resolved=True)
    failure['terminal_at'] = timestamp(NOW + timedelta(days=1))
    assert ops.classify(aws, failure)['reason'] == 'completion_does_not_resolve_report'


def test_completion_preserves_unresolved_parent_guard():
    aws, failure = setup(resolved=True)
    parent = aws.rows['filing', ACCESSION]
    parent.pop('ready_published_at')
    parent.pop('ready_snapshot_id')
    parent.update(encode({'pending_work_kind': 'PUBLISH', 'pending_work_sort': pending_sort(NOW, ACCESSION)}))
    assert ops.classify(aws, failure)['classification'] == 'pending'


def test_existing_native_redrive_policy_is_rejected():
    aws = object.__new__(ops.AWS)
    aws.target = TARGET
    aws.sts = SimpleNamespace(get_caller_identity=lambda: {'Account': TARGET.account})
    aws.sqs = SimpleNamespace(get_queue_url=lambda **kw: {'QueueUrl': 'queue'},
        get_queue_attributes=lambda **kw: {'Attributes': {'QueueArn': TARGET.queue_arn, 'RedrivePolicy': '{}'}})
    with pytest.raises(ValueError, match='without a redrive policy'):
        aws.verify()
