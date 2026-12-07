"""6-K admission is independent of financial vocabulary and exhibit role."""
from dataclasses import replace

import pytest

from finbot_ingestion.selection.policy import AcquisitionPolicy
from finbot_ingestion.selection.six_k import select_six_k
from finbot_ingestion.sec.filing_index import FilingIndex, PackageDocument
from finbot_ingestion.sec.urls import document_url
from tests.support.dynamodb import NOW, ACCESSION, make_filing


@pytest.mark.parametrize('form', ['6-K', '6-K/A'])
@pytest.mark.parametrize('label', ['Share buybacks', 'Q3 2026 Update', 'Quarterly Statement',
    'Financial Report Q3 2026', 'Standards adopted by ROC', 'Outcome of Board Meeting',
    'Company statement', 'Earnings presentation', '', 'Clinical trial results'])
def test_all_topics_and_exhibit_kinds_are_acquired(form, label):
    filing = make_filing(form_type=form, primary_document_name='primary.htm')
    rows = [('primary.htm', form), ('report.htm', 'EX-99.1'), ('contract.htm', 'EX-1.1'),
        ('scanned.htm', 'EX-99.1 CHARTER'), ('report.pdf', 'EX-99.2'), ('data.txt', 'EX-99.3'),
        ('unsupported.doc', 'EX-99.4'), ('cover.xhtml', 'EX-99.5'),
        ('image.jpg', 'GRAPHIC'), ('data.xml', 'EX-101.INS'), ('cover.htm', 'EX-104'),
        (ACCESSION + '.txt', None)]
    package = FilingIndex(tuple(PackageDocument(name, document_url(filing.company_cik, ACCESSION, name),
        kind, label) for name, kind in rows), 'primary.htm')
    decision, documents = select_six_k(filing, package)
    assert decision.selected and decision.reason == 'six_k_downstream_extraction'
    assert {n for n, d in documents.items() if d.selected} == {name for name, _ in rows[:8]}
    assert AcquisitionPolicy(NOW).filing(replace(filing, filed_at=NOW)).selected


def test_live_cutoff_still_applies():
    assert AcquisitionPolicy(NOW).filing(make_filing(form_type='6-K')).reason == 'before_live_cutoff'
