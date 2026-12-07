"""Backfill is explicit, fenced, auditable and separate from failed-report deletion."""
from copy import deepcopy
from datetime import timedelta
import json
from types import SimpleNamespace

import boto3
from botocore.exceptions import ReadTimeoutError
from botocore.stub import Stubber
import pytest

from scripts import backfill_6k as ops
from scripts.failed_work import Target, load
from finbot_ingestion.domain import FilingCheckpoint
from finbot_ingestion.repositories.dynamodb.serialization import encode, record, decode, timestamp
from finbot_ingestion.repositories.errors import RepositoryDataError, RepositoryConflict
from tests.support.dynamodb import ACCESSION, NOW, make_filing

TARGET = Target('123456789012', 'us-east-1', 'finbot-prod')
DEPLOYMENT = dict(image='reviewed-image', task_definition='reviewed:38',
    policy=ops.POLICY_VERSION, cutoff=timestamp(NOW - timedelta(days=1)))


def row(accession=ACCESSION, decision='UNRESOLVED'):
    filing = make_filing(accession_number=accession, form_type='6-K', primary_document_name='Primary.htm')
    # Cleared terminal failure with cumulative failure observations retained.
    progress = FilingCheckpoint(accession_number=accession,
        selection_policy='earnings-acquisition-v3', selection_decision=decision,
        selection_reason='unresolved_6_k', selection_checked_at=NOW,
        enumeration_failures=3, failure_stage='ENUMERATE', failure_error='historical error', failure_at=NOW)
    return {**record(filing), **record(progress), 'revision': 6}


class FakeAWS:
    target = TARGET
    def __init__(self, rows=None):
        self.rows = rows or {ACCESSION: row()}
        self.ddb = self
        self.deployment = deepcopy(DEPLOYMENT)
        self.children = set()
        self.calls = []
        self.lost = False
        self.race = False
        self.audit = None
    def verify(self): return deepcopy(self.deployment)
    def artifact_accessions(self): return self.children.copy()
    def has_children(self, accession): return accession in self.children
    def get(self, accession): return deepcopy(self.rows[accession])
    def update_item(self, **request):
        assert self.audit and 'backfill_attempt' in self.audit.read_text()
        if self.race:
            raise RuntimeError('simulated conditional failure')
        self.calls.append(request)
        accession = request['Key']['accession_number']['S']
        current = self.rows[accession]
        names, values = request['ExpressionAttributeNames'], decode(request['ExpressionAttributeValues'])
        for assignment in request['UpdateExpression'].removeprefix('SET ').split(', '):
            key, val = assignment.split(' = ')
            current[names[key]] = values[val]
        if self.lost:
            self.lost = False
            raise ReadTimeoutError(endpoint_url='https://dynamodb.invalid')
        return {'Attributes': encode(current)}


def plan(aws, tmp_path):
    filename = tmp_path / 'plan.json'
    ops.preview(aws, list(aws.rows), filename)
    assert filename.stat().st_mode & 0o777 == 0o600
    return load(filename, ops.FORMAT)


@pytest.mark.parametrize('decision', ['UNRESOLVED', 'EXCLUDE'])
def test_preview_apply_preserves_original_evidence_and_resume_is_idempotent(tmp_path, decision):
    aws = FakeAWS({ACCESSION: row(decision=decision)})
    before = deepcopy(aws.rows)
    reviewed = plan(aws, tmp_path)
    assert aws.rows == before and not aws.calls
    aws.audit = tmp_path / 'audit.jsonl'
    result = ops.apply(aws, reviewed, aws.audit)
    assert result['queued_filings'] == [ACCESSION]
    after = aws.rows[ACCESSION]
    changed = {'revision','selection_policy','selection_decision','selection_reason',
               'selection_checked_at','pending_work_kind','pending_work_sort'}
    assert {k:v for k,v in before[ACCESSION].items() if k not in changed} == {
        k:v for k,v in after.items() if k not in changed}
    assert after['enumeration_failures'] == 3 and after['selection_policy'] == ops.POLICY_VERSION
    assert after['selection_decision'] == 'SELECT' and after['pending_work_kind'] == 'ENUMERATE'
    assert aws.audit.stat().st_mode & 0o777 == 0o600
    aws.audit = tmp_path / 'resume.jsonl'
    assert ops.apply(aws, reviewed, aws.audit)['already_reopened'] == [ACCESSION]
    assert len(aws.calls) == 1


def test_lost_update_acknowledgment_resumes_without_rewriting(tmp_path):
    aws = FakeAWS(); reviewed = plan(aws, tmp_path)
    aws.audit = tmp_path / 'lost.jsonl'; aws.lost = True
    with pytest.raises(ReadTimeoutError): ops.apply(aws, reviewed, aws.audit)
    aws.audit = tmp_path / 'resume.jsonl'
    assert ops.apply(aws, reviewed, aws.audit)['already_reopened'] == [ACCESSION]
    assert len(aws.calls) == 1


@pytest.mark.parametrize('change', ['revision','source','decision','policy','deployment','children','plan'])
def test_stale_or_tampered_preview_aborts_before_any_write(tmp_path, change):
    aws = FakeAWS(); reviewed = plan(aws, tmp_path)
    if change == 'revision': aws.rows[ACCESSION]['revision'] += 1
    elif change == 'source': aws.rows[ACCESSION]['ticker'] = 'OTHER'
    elif change == 'decision': aws.rows[ACCESSION]['selection_decision'] = 'SELECT'
    elif change == 'policy': aws.rows[ACCESSION]['selection_policy'] = 'unknown'
    elif change == 'deployment': aws.deployment['image'] = 'different'
    elif change == 'children': aws.children.add(ACCESSION)
    else: reviewed['entries'][0]['after']['enumeration_failures'] = 0
    aws.audit = tmp_path / 'refused.jsonl'
    with pytest.raises(ValueError): ops.apply(aws, reviewed, aws.audit)
    assert not aws.calls


@pytest.mark.parametrize('field,value', [('form_type','8-K'), ('selection_decision','SELECT'),
    ('selection_policy','unknown'), ('terminal_at',timestamp(NOW)),
    ('enumeration_completed_at',timestamp(NOW)), ('ready_snapshot_id','a'*64)])
def test_preview_refuses_ineligible_work(tmp_path, field, value):
    aws = FakeAWS(); aws.rows[ACCESSION][field] = value
    with pytest.raises((ValueError, RepositoryDataError, RepositoryConflict)): plan(aws, tmp_path)
    assert not aws.calls


def test_every_selected_record_checked_before_first_mutation(tmp_path):
    second='0000320193-26-000002'; aws=FakeAWS({ACCESSION:row(),second:row(second)})
    reviewed=plan(aws,tmp_path); aws.rows[second]['revision']+=1
    aws.audit=tmp_path/'refused.jsonl'
    with pytest.raises(ValueError):ops.apply(aws,reviewed,aws.audit)
    assert not aws.calls


@pytest.mark.parametrize('value',[[],[ACCESSION,ACCESSION],['bad'],[None]])
def test_explicit_unique_accession_scope_required(value):
    with pytest.raises(ValueError):ops.accession_list(value)


def test_real_sdk_accepts_conditional_update_shape(tmp_path):
    aws=FakeAWS(); reviewed=plan(aws,tmp_path); entry=reviewed['entries'][0]
    request=ops.update_request(TARGET,entry['before'],entry['after'])
    client=boto3.client('dynamodb',region_name='us-east-1')
    with Stubber(client) as stubber:
        stubber.add_response('update_item',{'Attributes':encode(entry['after'])},request)
        client.update_item(**request)
    assert 'ConditionExpression' in request and 'REMOVE' not in request['UpdateExpression']


def test_running_service_refuses_before_data_reads():
    aws=object.__new__(ops.AWS); aws.target=TARGET; aws.expected_image='reviewed'
    aws.sts=SimpleNamespace(get_caller_identity=lambda:{'Account':TARGET.account})
    aws.ecs=SimpleNamespace(describe_services=lambda **kw:{'services':[dict(
        desiredCount=1,runningCount=1,pendingCount=0,taskDefinition='reviewed')]})
    with pytest.raises(RuntimeError,match='stopped'):aws.verify()


def test_conditional_revision_conflict_keeps_evidence_and_does_not_retry(tmp_path):
    aws=FakeAWS(); reviewed=plan(aws,tmp_path); entry=reviewed['entries'][0]
    before=deepcopy(aws.rows)
    request=ops.update_request(TARGET,entry['before'],entry['after'])
    client=boto3.client('dynamodb',region_name='us-east-1'); aws.ddb=client
    aws.audit=tmp_path/'conflict.jsonl'
    with Stubber(client) as stubber:
        stubber.add_client_error('update_item',service_error_code='ConditionalCheckFailedException',
            expected_params=request)
        with pytest.raises(client.exceptions.ConditionalCheckFailedException):
            ops.apply(aws,reviewed,aws.audit)
        stubber.assert_no_pending_responses()
    assert aws.rows==before
    assert 'backfill_attempt' in aws.audit.read_text()
    assert 'backfill_queued' not in aws.audit.read_text()


def test_partial_batch_resumes_only_unapplied_records(tmp_path):
    second='0000320193-26-000002'; aws=FakeAWS({ACCESSION:row(),second:row(second)})
    reviewed=plan(aws,tmp_path); update=aws.update_item
    def partial(**request):
        if request['Key']['accession_number']['S']==second:
            raise RuntimeError('interrupted before second update')
        return update(**request)
    aws.ddb=SimpleNamespace(update_item=partial); aws.audit=tmp_path/'partial.jsonl'
    with pytest.raises(RuntimeError):ops.apply(aws,reviewed,aws.audit)
    assert aws.rows[ACCESSION]['selection_decision']=='SELECT'
    assert aws.rows[second]['selection_decision']=='UNRESOLVED'
    aws.ddb=aws; aws.audit=tmp_path/'resume.jsonl'
    result=ops.apply(aws,reviewed,aws.audit)
    assert result['queued_filings']==[second] and result['already_reopened']==[ACCESSION]
    assert len(aws.calls)==2
