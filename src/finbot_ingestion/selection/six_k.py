"""Acquire 6-K content without deciding whether it reports earnings."""

import re
from pathlib import PurePosixPath

from .policy import Decision, GRAPHIC_SUFFIXES

SIX_K_FORMS = frozenset({'6-K', '6-K/A'})


def select_six_k(filing, package):
    """The LLM owns interpretation; SEC metadata establishes membership.

    Include all exhibits, even formats unsupported downstream. The consumer
    must fail explicitly rather than lose a member here. Graphics are acquired
    as dependencies of selected HTML; submission bundles and XBRL are metadata.
    """
    if filing.form_type not in SIX_K_FORMS:
        raise ValueError('6-K selection requires 6-K or 6-K/A')
    decisions = {}
    for document in package.documents:
        name = document.filename
        kind = (document.document_type or '').upper().strip()
        if name.lower() == filing.accession_number + '.txt':
            decision = Decision('EXCLUDE', 'submission_bundle')
        elif name == package.primary_document_name:
            decision = Decision('SELECT', 'primary_report')
        elif PurePosixPath(name).suffix.lower() in GRAPHIC_SUFFIXES:
            decision = Decision('EXCLUDE', 'standalone_graphic')
        elif re.match(r'^EX-\d+(?:\.\d+)?(?:\s|$)', kind) and not re.match(r'^EX-10[14](?:\.|\s|$)', kind):
            decision = Decision('SELECT', 'six_k_exhibit')
        else:
            decision = Decision('EXCLUDE', 'auxiliary_file')
        decisions[name] = decision
    return Decision('SELECT', 'six_k_downstream_extraction'), decisions
