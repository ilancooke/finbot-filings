"""Preview/reopen explicitly listed, unenumerated historical 6-Ks.

Stop ingestion for preview and execution. This script only updates filing
checkpoints; restart the verified deployment to acquire, extract and notify.
"""
import argparse
from datetime import datetime, timezone
from decimal import Decimal
import json
import re

import boto3
from boto3.dynamodb.conditions import Attr, ConditionExpressionBuilder
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from scripts.failed_work import (Target, digest, load, private_file,
    sync_write, timestamp, write_document)
from scripts.recover_earnings_attachments import stopped
from finbot_ingestion.domain.identity import normalize_accession_number
from finbot_ingestion.repositories.dynamodb.filings import DynamoDBFilingRepository
from finbot_ingestion.repositories.dynamodb.serialization import decode, encode, pending_sort
from finbot_ingestion.selection.policy import AcquisitionPolicy, POLICY_VERSION
from finbot_ingestion.repositories.errors import RepositoryDataError, RepositoryConflict


def plain(value):
    if isinstance(value, Decimal):
        if value != value.to_integral_value():
            raise ValueError('unexpected noninteger checkpoint value')
        return int(value)
    if isinstance(value, dict):
        return {key: plain(item) for key, item in value.items()}
    if isinstance(value, list):
        return [plain(item) for item in value]
    return value


FORMAT = 'finbot-six-k-backfill'
LEGACY_POLICY = 'earnings-acquisition-v3'


def accession_list(value):
    if (not isinstance(value, list) or not 1 <= len(value) <= 100
            or any(not isinstance(a, str) or normalize_accession_number(a) != a for a in value)
            or len(set(value)) != len(value)):
        raise ValueError('supply 1–100 unique canonical accession numbers')
    return sorted(value)


class AWS:
    def __init__(self, target, expected_image, *, session):
        self.target, self.expected_image = target, expected_image
        if target.prefix != 'finbot-prod':
            raise ValueError('this operation is scoped to finbot-prod')
        if not re.fullmatch(rf'{target.account}\.dkr\.ecr\.{target.region}\.amazonaws\.com/finbot-prod-ingestion@sha256:[0-9a-f]{{64}}', expected_image):
            raise ValueError('supply the verified deployed production image digest')
        config = Config(connect_timeout=3, read_timeout=10,
                        retries={'total_max_attempts': 1, 'mode': 'standard'})
        self.sts, self.ecs, self.ddb = [session.client(s, region_name=target.region, config=config)
                                      for s in ('sts', 'ecs', 'dynamodb')]

    def verify(self):
        if self.sts.get_caller_identity()['Account'] != self.target.account:
            raise ValueError('wrong AWS account')
        task = stopped(self.ecs)
        prefix = f'arn:aws:ecs:{self.target.region}:{self.target.account}:task-definition/finbot-prod-ingestion:'
        if not task.startswith(prefix):
            raise ValueError('unexpected production task definition')
        definition = self.ecs.describe_task_definition(taskDefinition=task)['taskDefinition']
        containers = definition['containerDefinitions']
        if (len(containers) != 1 or containers[0]['name'] != 'ingestion'
                or containers[0]['image'] != self.expected_image):
            raise ValueError('deployment differs from the verified image')
        env = {v['name']: v['value'] for v in containers[0].get('environment', [])}
        if (env.get('FILINGS_TABLE') != 'finbot-prod-filings'
                or env.get('ARTIFACTS_TABLE') != 'finbot-prod-artifacts'
                or env.get('AWS_REGION') != self.target.region
                or not env.get('LIVE_INGESTION_START_AT')):
            raise ValueError('unexpected production environment')
        cutoff = AcquisitionPolicy.from_env(env).live_start_at
        return dict(task_definition=task, image=self.expected_image, policy=POLICY_VERSION,
                    cutoff=timestamp(cutoff))

    def get(self, accession):
        raw = self.ddb.get_item(TableName=self.target.table('filing'),
            Key=encode({'accession_number': accession}), ConsistentRead=True).get('Item')
        if raw is None:
            raise ValueError(f'{accession}: filing missing')
        return plain(decode(raw))

    def has_children(self, accession):
        # The runtime is stopped. An eventually consistent GSI is a first guard;
        # execution additionally scans canonical artifact records with strong reads.
        response = self.ddb.query(TableName=self.target.table('artifact'),
            IndexName='ArtifactsByAccession', KeyConditionExpression='#a = :a',
            ExpressionAttributeNames={'#a': 'accession_number'},
            ExpressionAttributeValues=encode({':a': accession}), Limit=1)
        return bool(response.get('Items'))

    def artifact_accessions(self):
        found = set()
        pages = self.ddb.get_paginator('scan').paginate(TableName=self.target.table('artifact'),
            ConsistentRead=True, ProjectionExpression='accession_number')
        for page in pages:
            found.update(i['accession_number']['S'] for i in page.get('Items', []))
        return found


def reopened(before, at, cutoff):
    filing = DynamoDBFilingRepository._validate(before)
    if (filing.form_type not in {'6-K', '6-K/A'} or filing.filed_at < timestamp_value(cutoff)
            or before.get('selection_policy') != LEGACY_POLICY
            or before.get('selection_decision') not in {'EXCLUDE', 'UNRESOLVED'}
            or any(name in before for name in ('terminal_at', 'dead_lettered_at',
                'enumeration_completed_at', 'resolved_primary_document_name',
                'enumerated_artifact_count', 'selected_artifact_ids',
                'ready_snapshot_id', 'ready_published_at'))):
        raise ValueError(f'{filing.accession_number}: not an eligible unenumerated historical 6-K')
    after = {**before, 'revision': before['revision'] + 1,
        'selection_policy': POLICY_VERSION, 'selection_decision': 'SELECT',
        'selection_reason': 'six_k_downstream_extraction', 'selection_checked_at': at,
        'pending_work_kind': 'ENUMERATE',
        'pending_work_sort': pending_sort(filing.discovered_at, filing.accession_number)}
    DynamoDBFilingRepository._validate(after)
    return after


def timestamp_value(value):
    return datetime.fromisoformat(value)


def preview(aws, accessions, output):
    accessions = accession_list(accessions)
    deployment = aws.verify()
    children = aws.artifact_accessions()
    at = timestamp(datetime.now(timezone.utc))
    entries = []
    for accession in accessions:
        if accession in children or aws.has_children(accession):
            raise ValueError(f'{accession}: artifacts already exist')
        before = aws.get(accession)
        entries.append(dict(accession=accession, before=before,
            after=reopened(before, at, deployment['cutoff'])))
    if aws.verify() != deployment:
        raise ValueError('deployment changed during preview')
    plan = dict(format=FORMAT, version=1, target=vars(aws.target), deployment=deployment,
                created_at=at, entries=entries)
    with private_file(output) as file:
        write_document(file, plan)
    return {'plan': str(output), 'filings': [dict(accession=e['accession'],
        ticker=e['before']['ticker'], prior_decision=e['before']['selection_decision']) for e in entries]}


def update_request(target, before, after):
    condition = Attr('accession_number').exists() & Attr('revision').eq(before['revision'])
    condition &= Attr('selection_policy').eq(before['selection_policy'])
    condition &= Attr('selection_decision').eq(before['selection_decision'])
    for name in ('terminal_at', 'enumeration_completed_at', 'selected_artifact_ids', 'ready_snapshot_id'):
        condition &= Attr(name).not_exists()
    built = ConditionExpressionBuilder().build_expression(condition)
    names, values = built.attribute_name_placeholders, built.attribute_value_placeholders
    changes = []
    for index, (key, value) in enumerate(after.items()):
        if before.get(key) == value:
            continue
        names[f'#u{index}'], values[f':u{index}'] = key, value
        changes.append(f'#u{index} = :u{index}')
    return dict(TableName=target.table('filing'), Key=encode({'accession_number': before['accession_number']}),
        UpdateExpression='SET ' + ', '.join(changes), ConditionExpression=built.condition_expression,
        ExpressionAttributeNames=names, ExpressionAttributeValues=encode(values), ReturnValues='ALL_NEW')


def apply(aws, plan, audit):
    entries = plan['entries']
    accession_list([e['accession'] for e in entries])
    if plan['format'] != FORMAT or plan['version'] != 1 or plan['target'] != vars(aws.target):
        raise ValueError('plan target differs')
    if aws.verify() != plan['deployment'] or plan['deployment']['policy'] != POLICY_VERSION:
        raise ValueError('deployment differs from preview')
    # Validate the whole plan/current state before the first mutation.
    children = aws.artifact_accessions()
    for e in entries:
        if (e['accession'] != e['before'].get('accession_number')
                or e['after'] != reopened(e['before'], plan['created_at'], plan['deployment']['cutoff'])
                or e['accession'] in children or aws.has_children(e['accession'])
                or aws.get(e['accession']) not in (e['before'], e['after'])):
            raise ValueError('plan or checkpoint changed; create a fresh preview')
    queued, resumed = [], []
    with private_file(audit) as file:
        sync_write(file, dict(action='backfill_start', plan_sha256=digest(plan), plan=plan))
        for e in entries:
            if aws.verify() != plan['deployment']:
                raise ValueError('deployment changed; inspect the partial audit')
            current = aws.get(e['accession'])
            if current == e['after']:
                resumed.append(e['accession'])
                sync_write(file, dict(action='already_reopened', accession=e['accession']))
                continue
            if current != e['before'] or aws.has_children(e['accession']):
                raise ValueError('checkpoint changed; inspect the partial audit')
            request = update_request(aws.target, e['before'], e['after'])
            sync_write(file, dict(action='backfill_attempt', accession=e['accession'], before=current,
                                 after=e['after']))
            response = aws.ddb.update_item(**request)
            if decode(response['Attributes']) != e['after']:
                raise ValueError('unexpected post-write state; inspect audit')
            queued.append(e['accession'])
            sync_write(file, dict(action='backfill_queued', accession=e['accession']))
    return dict(queued_filings=queued, already_reopened=resumed, failure_counters_preserved=True,
                next='Restart the verified ingestion deployment; extraction and normal email delivery may follow.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['preview', 'apply'])
    parser.add_argument('--account', required=True)
    parser.add_argument('--region', default='us-east-1')
    parser.add_argument('--profile', default='default')
    parser.add_argument('--image', required=True, help='Verified deployed ECR image URI including sha256 digest')
    parser.add_argument('--accessions', help='JSON array of explicitly reviewed accessions (preview)')
    parser.add_argument('--output', help='New private plan filename (preview)')
    parser.add_argument('--plan', help='Saved preview filename (apply)')
    parser.add_argument('--audit', help='New private audit filename (apply)')
    parser.add_argument('--execute', action='store_true')
    args = parser.parse_args()
    try:
        aws = AWS(Target(args.account, args.region, 'finbot-prod'), args.image,
                  session=boto3.Session(profile_name=args.profile, region_name=args.region))
        if args.action == 'preview':
            if not args.accessions or not args.output or args.execute or args.plan or args.audit:
                raise ValueError('preview requires --accessions and --output only')
            from pathlib import Path
            result = preview(aws, json.loads(Path(args.accessions).read_text()), args.output)
        else:
            if not args.plan or not args.audit or not args.execute or args.accessions or args.output:
                raise ValueError('apply requires --plan, --audit and --execute')
            result = apply(aws, load(args.plan, FORMAT), args.audit)
        print(json.dumps(result, indent=2))
        return 0
    except (ValueError, KeyError, OSError, RuntimeError, RepositoryDataError, RepositoryConflict, BotoCoreError, ClientError) as error:
        print(json.dumps({'error_type': type(error).__name__, 'detail':
            str(error) if isinstance(error, ValueError) else 'Operation failed; inspect any private audit before retrying.'}))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
