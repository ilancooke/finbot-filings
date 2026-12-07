"""Pure filing-package enumeration; no XBRL prerequisites or interpretation."""
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
import re
from urllib.parse import parse_qs, unquote, urljoin, urlsplit

from bs4 import BeautifulSoup

from finbot_ingestion.domain import Artifact, Filing
from finbot_ingestion.domain.identity import validate_filename
from .errors import SECDataError, SECIncompletePackageError
from .urls import accession_directory_url, document_url


@dataclass(frozen=True)
class PackageDocument:
    filename: str
    sec_url: str
    document_type: str | None
    description: str | None = None


@dataclass(frozen=True)
class FilingIndex:
    documents: tuple[PackageDocument, ...]
    primary_document_name: str
    items: tuple[str, ...] = ()
    item_status: str = "absent"

    def artifacts(self, filing: Filing, *, discovered_at: datetime) -> tuple[Artifact, ...]:
        return tuple(Artifact(
            accession_number=filing.accession_number, company_cik=filing.company_cik,
            ticker=filing.ticker, form_type=filing.form_type,
            filename=d.filename, sec_url=d.sec_url, document_type=d.document_type,
            discovered_at=discovered_at,
        ) for d in self.documents)


def _filename(value):
    try:
        return validate_filename(value)
    except (ValueError, TypeError) as exc:
        raise SECDataError("unsafe or invalid package filename") from exc


def _link_name(href, filing):
    url = urlsplit(urljoin(filing.filing_index_url, href))
    if url.scheme != 'https' or url.hostname != 'www.sec.gov' or url.port not in (None, 443) or url.username or url.password:
        raise SECDataError("package link must remain on SEC archives")
    if url.path in ('/ixviewer/doc/action', '/ixviewer/ix.html', '/ix', '/ix.html'):
        values = parse_qs(url.query).get('doc', [])
        if len(values) != 1:
            raise SECDataError("invalid inline viewer document link")
        return _link_name(values[0], filing)
    prefix = urlsplit(accession_directory_url(filing.company_cik, filing.accession_number)).path + '/'
    if not url.path.startswith(prefix) or url.query:
        raise SECDataError("document link is outside expected accession")
    return _filename(unquote(url.path[len(prefix):]))


def _index_link_name(href, filing, *, registrants, directory_verified):
    """Recognize co-filer aliases only in verified SEC index document tables.

    Return a basename, never an alternate download location. The caller checks
    directory membership after recognizing submission-archive infrastructure.
    Document/image routing continues to use the issuer-bound `_link_name` above.
    """
    url = urlsplit(urljoin(filing.filing_index_url, href))
    for _ in range(5):
        if (url.scheme != 'https' or url.hostname != 'www.sec.gov'
                or url.port not in (None, 443) or url.username or url.password or url.fragment):
            raise SECDataError("package link must remain on SEC archives")
        if url.path not in ('/ixviewer/doc/action', '/ixviewer/ix.html', '/ix', '/ix.html'):
            break
        query = parse_qs(url.query, keep_blank_values=True)
        if set(query) != {'doc'} or len(query['doc']) != 1 or not query['doc'][0]:
            raise SECDataError("invalid inline viewer document link")
        url = urlsplit(urljoin(filing.filing_index_url, query['doc'][0]))
    else:
        raise SECDataError("nested inline viewer document link")
    match = re.fullmatch(r'/Archives/edgar/data/([0-9]{1,10})/([0-9]{18})/([^/]+)', url.path)
    if not match or match[2] != filing.accession_number.replace('-', '') or url.query:
        raise SECDataError("document link is outside expected accession")
    issuer, linked = int(filing.company_cik), int(match[1])
    if linked != issuer and not (directory_verified and {issuer, linked} <= registrants):
        raise SECDataError("document link CIK is not a verified co-registrant")
    return _filename(unquote(match[3]))


def _registrant_ciks(soup):
    """Read only explicitly labelled filer identity blocks, not arbitrary CIK text."""
    registrants = set()
    for block in soup.select('.companyInfo .companyName'):
        text = block.get_text(' ', strip=True)
        if '(Filer)' not in text:
            continue
        match = re.search(r'\bCIK\s*:\s*([0-9]{1,10})\b', text)
        if match and int(match[1]):
            registrants.add(int(match[1]))
    return registrants


def parse_filing_index(filing: Filing, html: bytes, directory_payload) -> FilingIndex:
    """Require consistent HTML document tables and directory snapshot.

    Observe all directory files except recognized index infrastructure. Acquisition
    selection belongs to the caller, not this metadata parser.
    Completeness describes this snapshot, not a guarantee against later SEC additions.
    """
    if not isinstance(directory_payload, Mapping):
        raise SECDataError("directory must be an object")
    directory = directory_payload.get('directory')
    if not isinstance(directory, Mapping) or not isinstance(directory.get('item'), list):
        raise SECIncompletePackageError("missing directory items")
    expected_path = urlsplit(accession_directory_url(filing.company_cik, filing.accession_number)).path
    if 'name' in directory and directory['name'] != expected_path:
        raise SECDataError("directory identity does not match filing")
    names = set()
    for item in directory['item']:
        if not isinstance(item, Mapping):
            raise SECDataError("invalid directory item")
        names.add(_filename(item.get('name')))
    soup = BeautifulSoup(html, 'html.parser')
    registrants = _registrant_ciks(soup)
    types = {}
    descriptions = {}
    submission_archives = set()
    table_count = 0
    for table in soup.find_all('table'):
        headers = [h.get_text(' ', strip=True).lower() for h in table.find_all('th')]
        if 'document' not in headers or 'type' not in headers:
            continue
        table_count += 1
        for row in table.find_all('tr'):
            cells = row.find_all('td', recursive=False)
            if not cells:
                continue
            if len(cells) != len(headers):
                raise SECIncompletePackageError("incomplete document table row")
            cell = cells[headers.index('document')]
            links = cell.find_all('a', href=True)
            if not links:
                raise SECIncompletePackageError("document row has no link")
            document_type = cells[headers.index('type')].get_text(' ', strip=True) or None
            description = (cells[headers.index('description')].get_text(' ', strip=True) or None
                           if 'description' in headers else None)
            row_names = []
            for link in links:
                try:
                    row_names.append(_index_link_name(link['href'], filing, registrants=registrants,
                        directory_verified=directory.get('name') == expected_path))
                except SECDataError:
                    raise
                except (ValueError, TypeError) as exc:
                    raise SECDataError("invalid document table link") from exc
            sequence = cells[headers.index('seq')].get_text(' ', strip=True) if 'seq' in headers else None
            archive = f'{filing.accession_number}.zip'
            if (sequence == '' and document_type is None
                    and ' '.join((description or '').split()).casefold() == 'complete submission files archive'
                    and row_names == [archive] and archive != filing.primary_document_name):
                submission_archives.add(archive)
                continue
            for name in row_names:
                if name not in names:
                    raise SECIncompletePackageError("document tables and directory are inconsistent")
                if name in types and types[name] != document_type:
                    raise SECDataError("conflicting document types")
                types[name] = document_type
                if name in descriptions and descriptions[name] != description:
                    raise SECDataError("conflicting document descriptions")
                descriptions[name] = description
    if submission_archives & set(types):
        raise SECDataError("submission archive conflicts with a document row")
    if not table_count or not types:
        raise SECIncompletePackageError("missing document tables")
    if not set(types) <= names:
        raise SECIncompletePackageError("document tables and directory are inconsistent")
    primary = filing.primary_document_name
    if primary is None:
        candidates = [name for name, kind in types.items() if kind == filing.form_type]
        if len(candidates) != 1:
            raise SECIncompletePackageError("primary document cannot be resolved")
        primary = candidates[0]
    if primary not in names or primary not in types:
        raise SECIncompletePackageError("primary document not yet listed")
    excluded = {'index.json', 'index.xml', 'index.html',
                f'{filing.accession_number}-index.html', f'{filing.accession_number}-index.htm',
                f'{filing.accession_number}-index-headers.html'}
    if excluded & set(types):
        raise SECDataError("document table references index infrastructure")
    documents = tuple(PackageDocument(name, document_url(filing.company_cik, filing.accession_number, name), types.get(name), descriptions.get(name))
                      for name in sorted(names - excluded - submission_archives))
    item_sets = []
    item_status = "absent"
    for label in soup.find_all(class_='infoHead'):
        if label.get_text(' ', strip=True).rstrip(':').lower() != 'items':
            continue
        value = label.find_next_sibling(class_='info')
        codes = tuple(sorted(set(re.findall(r'\bItem\s+([1-9]\.[0-9]{2})\b',
                      value.get_text(' ', strip=True) if value else '', re.I))))
        item_sets.append(codes)
    if item_sets:
        item_status = "known" if item_sets[0] and all(codes == item_sets[0] for codes in item_sets) else "ambiguous"
    return FilingIndex(documents, primary, item_sets[0] if item_status == "known" else (), item_status)
