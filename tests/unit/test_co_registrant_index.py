"""Small SEC-shaped regressions for all eleven audited co-filer path failures."""
from datetime import datetime, timezone
from html import escape

import pytest

from finbot_ingestion.domain import Filing
from finbot_ingestion.sec.errors import SECDataError
from finbot_ingestion.sec.filing_index import _link_name, parse_filing_index
from finbot_ingestion.sec.urls import accession_directory_url, document_url, filing_index_url

CASES = [
    ('CEG', '1868275', '1168165', '0001868275-26-000116', '8-K', 'ceg-20261109.htm'),
    ('CEG', '1868275', '1168165', '0001868275-26-000119', '10-Q', 'ceg-20260930.htm'),
    ('DUK', '1326160', '17797', '0001326160-26-000051', '10-Q', 'duk-20260930.htm'),
    ('NEE', '753308', '37634', '0000753308-26-000077', '8-K', 'nee-20261021.htm'),
    ('NEE', '753308', '37634', '0000753308-26-000081', '10-Q', 'nee-20260930.htm'),
    ('SO', '92122', '3153', '0000092122-26-000069', '10-Q', 'so-20260930.htm'),
    ('SO', '92122', '3153', '0000092122-26-000071', '8-K', 'so-20261105.htm'),
    ('SPG', '1063761', '1022344', '0001104659-26-123591', '10-Q', 'spg-20260930x10q.htm'),
    ('URI', '1067701', '1047166', '0001067701-26-000034', '10-Q', 'uri-20260930.htm'),
    ('URI', '1067701', '1047166', '0001067701-26-000036', '8-K', 'uri-20261021.htm'),
    ('WMB', '107263', '99250', '0000107263-26-000036', '10-Q', 'wmb-20260930.htm'),
]
NOW = datetime(2026, 12, 5, tzinfo=timezone.utc)


def inputs(case=CASES[5], *, href=None, registrants=None, directory_name=True):
    ticker, issuer, linked, accession, form, name = case
    filing = Filing(ticker=ticker, company_cik=issuer, accession_number=accession,
        form_type=form, filed_at=NOW, discovered_at=NOW, primary_document_name=name,
        filing_index_url=filing_index_url(issuer, accession))
    identity = ''.join('<div class="companyInfo"><span class="companyName">Company (Filer) '
        f'CIK: {str(cik).zfill(10)}</span></div>' for cik in
        ((issuer, linked) if registrants is None else registrants))
    link = href if href is not None else '/ix?doc=' + document_url(linked, accession, name)
    html = (identity + '<table><tr><th>Document</th><th>Type</th></tr>'
        f'<tr><td><a href="{escape(link, quote=True)}">{name}</a></td><td>{form}</td></tr></table>').encode()
    directory = {'directory': {'item': [{'name': name}]}}
    if directory_name:
        directory['directory']['name'] = accession_directory_url(issuer, accession).removeprefix('https://www.sec.gov')
    return filing, html, directory


@pytest.mark.parametrize('case', CASES, ids=[c[0] + '-' + c[3][-6:] for c in CASES])
def test_audited_co_filer_shapes_keep_issuer_identity_and_canonical_downloads(case):
    filing, html, directory = inputs(case)
    package = parse_filing_index(filing, html, directory)
    assert package.documents[0].sec_url == document_url(filing.company_cik, filing.accession_number, case[-1])
    artifact = package.artifacts(filing, discovered_at=NOW)[0]
    assert artifact.company_cik == filing.company_cik and artifact.ticker == case[0]
    with pytest.raises(SECDataError):
        _link_name(document_url(case[2], case[3], case[-1]), filing)


@pytest.mark.parametrize('registrants', [[], ['92122'], ['3153'], ['92122', '99999']])
def test_alternate_path_requires_both_named_filers(registrants):
    with pytest.raises(SECDataError, match='co-registrant'):
        parse_filing_index(*inputs(registrants=registrants))


def test_unlabelled_cik_mentions_do_not_authorize_an_alias():
    filing, html, directory = inputs()
    html = html.replace(b'(Filer)', b'(Reporting Owner)')
    with pytest.raises(SECDataError, match='co-registrant'):
        parse_filing_index(filing, html, directory)


def test_alias_requires_directory_identity_not_only_filename_membership():
    with pytest.raises(SECDataError, match='co-registrant'):
        parse_filing_index(*inputs(directory_name=False))


@pytest.mark.parametrize('href', [
    'https://evil.test/Archives/edgar/data/3153/000009212226000069/so-20260930.htm',
    'http://www.sec.gov/Archives/edgar/data/3153/000009212226000069/so-20260930.htm',
    'https://www.sec.gov.evil.test/Archives/edgar/data/3153/000009212226000069/so-20260930.htm',
    'https://user@www.sec.gov/Archives/edgar/data/3153/000009212226000069/so-20260930.htm',
    'https://www.sec.gov:444/Archives/edgar/data/3153/000009212226000069/so-20260930.htm',
    'https://www.sec.gov:bad/Archives/edgar/data/3153/000009212226000069/so-20260930.htm',
    '/Archives/edgar/data/3153/000009212226000070/so-20260930.htm',
    '/Archives/edgar/data/99999/000009212226000069/so-20260930.htm',
    '/Archives/edgar/data/3153/000009212226000069/unlisted.htm',
    '/Archives/edgar/data/3153/000009212226000069/sub/so-20260930.htm',
    '/Archives/edgar/data/3153/000009212226000069/%2e%2e%2fso-20260930.htm',
    '/Archives/edgar/data/3153/000009212226000069/%252e%252e%252fso-20260930.htm',
    '/Archives/edgar/data/3153/000009212226000069/so-20260930.htm?download=1',
    '/Archives/edgar/data/3153/000009212226000069/so-20260930.htm#fragment',
    '/ix?doc=https://evil.test/so-20260930.htm',
    '/ix?doc=a&doc=b', '/ix?doc=', '/ix?doc=a&extra=1',
    '/ix?doc=/ix%3Fdoc%3D/ix%253Fdoc%253D/ix%25253Fdoc%25253D/ix%2525253Fdoc%2525253Dx',
])
def test_alias_does_not_allow_other_locations_or_unsafe_filenames(href):
    with pytest.raises(SECDataError):
        parse_filing_index(*inputs(href=href))


def test_zero_padded_same_cik_path_needs_no_co_filer_exception():
    filing, html, directory = inputs(href='/Archives/edgar/data/0000092122/000009212226000069/so-20260930.htm', registrants=[])
    assert parse_filing_index(filing, html, directory).documents[0].sec_url == document_url('92122', filing.accession_number, filing.primary_document_name)
