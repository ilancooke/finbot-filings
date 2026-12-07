"""Complete 6-K acquisition, historical snapshots and scheduling across restart."""
from dataclasses import replace
from datetime import timedelta
import json

import pytest

from finbot_ingestion.domain.sec_items import FilingObservation, SECItemMetadata
from finbot_ingestion.domain.satisfaction import EventIdentity
from finbot_ingestion.ingestion.recovery_service import RecoveryService
from finbot_ingestion.sec.client import DownloadedDocument
from finbot_ingestion.sec.filing_index import FilingIndex, PackageDocument
from finbot_ingestion.sec.urls import document_url
from finbot_ingestion.selection.policy import AcquisitionPolicy, Decision, POLICY_VERSION
from tests.support.dynamodb import ACCESSION, NOW, make_filing, run
from finbot_ingestion.domain import Company
COMPANY = Company("AAPL", "320193", "Synthetic foreign issuer")
from tests.support.runtime import setup


def wire(worker, system, monkeypatch, *, primary=b'<p>Share buybacks</p>', form='6-K'):
    worker.discovery.selection = AcquisitionPolicy(NOW - timedelta(days=1))
    filing = make_filing(form_type=form, primary_document_name='Primary.htm')
    rows = [('Primary.htm', form, '6-K'), ('release.htm', 'EX-99.1', 'Quarterly Statement'),
        ('deck.htm', 'EX-99.2', 'Earnings presentation'), ('contract.htm', 'EX-1.1', 'Agreement'),
        ('scanned.htm', 'EX-99.3 CHARTER', 'Company statement'),
        ('logo.jpg', 'GRAPHIC', 'Logo'), ('page.png', 'GRAPHIC', ''),
        (ACCESSION + '.txt', None, 'Complete submission')]
    package = FilingIndex(tuple(PackageDocument(name, document_url(filing.company_cik, ACCESSION, name),
        kind, label) for name, kind, label in rows), 'Primary.htm')
    downloads = []
    def observations(company):
        return (FilingObservation(filing, SECItemMetadata(ACCESSION, COMPANY.cik)),)
    def download(url, *, max_bytes, context=None):
        name = url.rsplit('/', 1)[-1]
        assert name not in {'logo.jpg', ACCESSION + '.txt'}
        downloads.append(name)
        if name == 'Primary.htm': body = primary
        elif name == 'scanned.htm': body = b'<html><body><img src="page.png"></body></html>'
        elif name == 'page.png': body = b'\x89PNG\r\n\x1a\noriginal page image'
        else: body = b'<p>Original attachment</p>'
        return DownloadedDocument(body, 'image/png' if name.endswith('.png') else 'text/html', url)
    monkeypatch.setattr(system.sec, 'get_company_submissions_with_evidence', observations, raising=False)
    monkeypatch.setattr(system.sec, 'get_filing_index', lambda filing: package)
    monkeypatch.setattr(system.sec, 'download_document', download)
    return filing, observations(COMPANY), downloads


@pytest.mark.parametrize('form', ['6-K', '6-K/A'])
@pytest.mark.parametrize('primary', [b'<p>Share buybacks</p>', b'<p>Form 6-K</p>',
    b'<p>The Board approved the financial results for Q3 2026.</p>'])
def test_complete_content_publishes_once_and_restart_reuses_originals(system, monkeypatch, form, primary):
    worker = system.worker()
    filing, _, downloads = wire(worker, system, monkeypatch, form=form, primary=primary)
    async def scenario():
        assert await worker.discover_company(COMPANY) == (ACCESSION,)
        expected = {'Primary.htm', 'release.htm', 'deck.htm', 'contract.htm', 'scanned.htm', 'page.png'}
        assert set(downloads) == expected and len(downloads) == len(expected)
        parent = await system.db.filings.get_checkpoint(ACCESSION)
        assert (parent.selection_policy, parent.selection_reason) == (POLICY_VERSION, 'six_k_downstream_extraction')
        assert parent.enumerated_artifact_count == len(expected)
        assert len(system.s3.objects) == len(expected) and len(system.messages.events) == 1
        event = json.loads(system.messages.events[0][1]['Message'])
        assert {a['filename'] for a in event['artifacts']} == expected
        assert primary in [body for body, _ in system.s3.objects.values()]
        restarted = system.worker(); restarted.discovery.selection = worker.discovery.selection
        await RecoveryService(restarted).run_pass()
        assert len(downloads) == len(expected) and len(system.messages.events) == 1
    run(scenario())


@pytest.mark.parametrize('decision', ['EXCLUDE', 'UNRESOLVED'])
def test_deployment_does_not_reopen_historical_blocked_filings(system, monkeypatch, decision):
    worker = system.worker(); filing, _, downloads = wire(worker, system, monkeypatch)
    async def scenario():
        await system.db.filings.create_if_absent(filing)
        await system.db.filings.record_selection(ACCESSION, Decision(decision, 'historical_reason'), NOW,
            policy_version='earnings-acquisition-v3')
        before = system.db.memory.tables['filings'][(ACCESSION,)].copy()
        assert await worker.discover_company(COMPANY) == ()
        await RecoveryService(worker).run_pass()
        assert system.db.memory.tables['filings'][(ACCESSION,)] == before
        assert not downloads and not system.messages.events
    run(scenario())


def test_new_six_k_does_not_satisfy_expected_earnings_window(system, monkeypatch, tmp_path):
    async def scenario():
        app, expected = await setup(system, tmp_path, form='6-K', status='absent', items=())
        _, observations, _ = wire(app.worker, system, monkeypatch)
        await app.worker.discover_company(COMPANY)
        await app.reload(); await app.satisfy(observations)
        assert await app.satisfaction.get(EventIdentity.from_event(expected)) is None
        assert len(system.messages.events) == 1
    run(scenario())


def test_cutoff_still_excludes_before_any_sec_download(system, monkeypatch):
    worker = system.worker(); _, _, downloads = wire(worker, system, monkeypatch)
    worker.discovery.selection = AcquisitionPolicy(NOW + timedelta(seconds=1))
    async def scenario():
        assert await worker.discover_company(COMPANY) == ()
        assert not downloads and not system.db.memory.tables['filings']
    run(scenario())


def test_historical_v3_frozen_image_resumes_without_v4_expansion(system, monkeypatch):
    from tests.support.six_k import wire_captures, CASES
    filings, _, downloads = wire_captures(system, monkeypatch)
    filing = filings[CASES['generic_release'].accession]
    worker = system.worker(); worker.discovery.selection = AcquisitionPolicy.from_env({})
    async def scenario():
        await system.db.filings.create_if_absent(filing)
        await system.db.filings.record_selection(filing.accession_number,
            Decision('SELECT', 'earnings_6_k'), NOW, policy_version='earnings-acquisition-v3')
        await worker.discovery.enumerate_filing(filing.accession_number)
        parent = await system.db.filings.get_checkpoint(filing.accession_number)
        assert parent.selection_policy == 'earnings-acquisition-v3'
        assert len(parent.selected_artifact_ids) == 3
        image_id = filing.accession_number + '/image_1.jpg'
        # Interrupted after membership commit but before the child selection write.
        raw = system.db.memory.tables['artifacts'][(image_id,)]
        for field in ('selection_policy','selection_decision','selection_reason','selection_checked_at'):
            raw.pop(field, None)
        monkeypatch.setattr(system.sec, 'get_filing_index', lambda **kwargs: pytest.fail('rerouted frozen package'))
        restarted = system.worker(); restarted.discovery.selection = worker.discovery.selection
        await restarted.process_artifact(image_id)
        after = await system.db.filings.get_checkpoint(filing.accession_number)
        assert after.selected_artifact_ids == parent.selected_artifact_ids
        assert after.selection_policy == 'earnings-acquisition-v3' and after.ready_published_at
        assert len(downloads) == 3
    run(scenario())
