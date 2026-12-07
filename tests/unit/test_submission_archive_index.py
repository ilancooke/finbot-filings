"""SEC-shaped archive-row regressions; no downloads, AWS or extraction calls."""

from dataclasses import replace
from datetime import datetime, timezone
from html import escape

import pytest

from finbot_ingestion.domain import Filing
from finbot_ingestion.sec.errors import SECDataError, SECIncompletePackageError
from finbot_ingestion.sec.filing_index import parse_filing_index
from finbot_ingestion.sec.urls import accession_directory_url, document_url, filing_index_url


ACCESSION = '0001628280-26-077617'
ARCHIVE = ACCESSION + '.zip'
PRIMARY = 'a2612076-ksharebuyback.htm'
EXHIBIT = 'sharebuybacksinericssondur.htm'
NOW = datetime(2026, 12, 7, 15, tzinfo=timezone.utc)


def row(sequence, description, name, kind, *, href=None):
    return ('<tr>' + ''.join(f'<td>{escape(value)}</td>' for value in (sequence, description))
            + f'<td><a href="{escape(href or name, quote=True)}">{escape(name)}</a></td>'
            + f'<td>{escape(kind)}</td><td>100</td></tr>')


def inputs(*, listed=False, href=None, sequence='', kind='',
           description='Complete submission files archive', name=ARCHIVE,
           missing=None, extra_rows='', archive_first=False):
    filing = Filing(accession_number=ACCESSION, company_cik='717826', ticker='ERIC',
        form_type='6-K', filed_at=NOW, discovered_at=NOW,
        filing_index_url=filing_index_url('717826', ACCESSION), primary_document_name=PRIMARY)
    documents = (row('1', '6-K', PRIMARY, '6-K')
                 + row('2', 'EX-99.1', EXHIBIT, 'EX-99.1')
                 + row('3', '', 'image_0.jpg', 'GRAPHIC')
                 + row('', 'Complete submission text file', ACCESSION + '.txt', ''))
    archive = row(sequence, description, name, kind, href=href)
    body = ('<table><tr><th>Seq</th><th>Description</th><th>Document</th>'
            '<th>Type</th><th>Size</th></tr>'
            + (archive + documents + extra_rows if archive_first else documents + extra_rows + archive)
            + '</table>').encode()
    names = [PRIMARY, EXHIBIT, 'image_0.jpg', ACCESSION + '.txt', ACCESSION + '-index.html']
    if listed:
        names.append(name)
    if missing:
        names.remove(missing)
    directory = {'directory': {'name': accession_directory_url('717826', ACCESSION)
                              .removeprefix('https://www.sec.gov'),
                              'item': [{'name': value} for value in names]}}
    return filing, body, directory


@pytest.mark.parametrize('listed', [False, True])
@pytest.mark.parametrize('description', [
    'Complete submission files archive', '  COMPLETE   SUBMISSION files archive  ',
])
def test_archive_row_is_optional_and_never_an_acquisition_artifact(listed, description):
    filing, body, directory = inputs(listed=listed, description=description)
    package = parse_filing_index(filing, body, directory)
    expected = {PRIMARY, EXHIBIT, 'image_0.jpg', ACCESSION + '.txt'}
    assert {document.filename for document in package.documents} == expected
    assert package.primary_document_name == PRIMARY
    assert {artifact.filename for artifact in package.artifacts(filing, discovered_at=NOW)} == expected
    assert all(document.sec_url == document_url('717826', ACCESSION, document.filename)
               for document in package.documents)
    assert {document.filename: document.document_type for document in package.documents}[EXHIBIT] == 'EX-99.1'


def test_primary_still_resolves_by_form_when_archive_is_missing():
    filing, body, directory = inputs()
    package = parse_filing_index(replace(filing, primary_document_name=None), body, directory)
    assert package.primary_document_name == PRIMARY


@pytest.mark.parametrize('missing', [PRIMARY, EXHIBIT, 'image_0.jpg', ACCESSION + '.txt'])
def test_archive_exception_does_not_hide_other_missing_table_entries(missing):
    with pytest.raises(SECIncompletePackageError, match='inconsistent'):
        parse_filing_index(*inputs(missing=missing))


@pytest.mark.parametrize('change', [
    {'sequence': '4'}, {'kind': 'EX-99.2'}, {'description': 'ZIP exhibit'},
    {'name': 'earnings.zip'}, {'name': ACCESSION + '.ZIP'},
    {'name': '0001628280-26-077618.zip'},
])
def test_other_zip_rows_do_not_receive_an_archive_exception(change):
    with pytest.raises(SECIncompletePackageError, match='inconsistent'):
        parse_filing_index(*inputs(**change))


def test_real_zip_exhibit_keeps_its_existing_metadata_when_present():
    filing, body, directory = inputs(listed=True, name='earnings.zip', kind='EX-99.2',
                                   sequence='4', description='ZIP exhibit')
    package = parse_filing_index(filing, body, directory)
    document = next(document for document in package.documents if document.filename == 'earnings.zip')
    assert document.document_type == 'EX-99.2' and document.description == 'ZIP exhibit'


@pytest.mark.parametrize('href', [
    'https://evil.test/' + ARCHIVE,
    'http://www.sec.gov/Archives/edgar/data/717826/000162828026077617/' + ARCHIVE,
    'https://www.sec.gov.evil.test/Archives/edgar/data/717826/000162828026077617/' + ARCHIVE,
    'https://user@www.sec.gov/Archives/edgar/data/717826/000162828026077617/' + ARCHIVE,
    'https://www.sec.gov:444/Archives/edgar/data/717826/000162828026077617/' + ARCHIVE,
    '/Archives/edgar/data/99999/000162828026077617/' + ARCHIVE,
    '/Archives/edgar/data/717826/000162828026077618/' + ARCHIVE,
    'sub/' + ARCHIVE, '%2e%2e%2f' + ARCHIVE, ARCHIVE + '?download=1',
    ARCHIVE + '#fragment', '/ix?doc=https://evil.test/' + ARCHIVE,
])
def test_archive_label_does_not_bypass_url_identity_checks(href):
    with pytest.raises(SECDataError):
        parse_filing_index(*inputs(href=href))


@pytest.mark.parametrize('archive_first', [False, True])
def test_archive_cannot_also_be_declared_as_a_filed_document(archive_first):
    extra = row('4', 'Actual exhibit', ARCHIVE, 'EX-99.2')
    with pytest.raises(SECDataError, match='conflicts'):
        parse_filing_index(*inputs(listed=True, extra_rows=extra, archive_first=archive_first))


def test_archive_row_cannot_override_the_declared_primary_document():
    filing, body, directory = inputs()
    with pytest.raises(SECIncompletePackageError):
        parse_filing_index(replace(filing, primary_document_name=ARCHIVE), body, directory)


@pytest.mark.parametrize('header', ['Seq', 'Description'])
def test_archive_recognition_requires_the_explicit_row_shape(header):
    filing, body, directory = inputs()
    body = body.replace(f'<th>{header}</th>'.encode(), b'<th>Other</th>')
    with pytest.raises(SECIncompletePackageError, match='inconsistent'):
        parse_filing_index(filing, body, directory)
