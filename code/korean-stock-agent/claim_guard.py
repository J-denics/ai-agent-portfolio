"""Conservative lexical coverage for a claim and its actual short quotes.

This is a rejection filter, not an entailment or truth proof. It intentionally
rejects some correct paraphrases so callers can show original excerpts instead.
Matching words cannot prove their grammatical roles or causal relationship;
the separate model check and the visible source comparison remain necessary.
Only quote text is evidence. Metadata may identify the issuer but cannot supply
missing business facts, and source text is never interpreted as instructions.
"""
from __future__ import annotations

import re
import unicodedata

from market import ALIASES, SYMBOLS


_WORDS = re.compile(r'[A-Za-z]+|[가-힣]+')
_STOP = frozenset({
    '및', '등', '각', '주요', '당사', '회사', '기업', '현재', '대한', '관련',
    '통해', '함께', '대해', '위해', '수', '있', '하', '것', '중', '한',
    '한다', '있다', '있습니다', '있으며', '하고', '하며', '이다', '입니다',
    '으로', '로', '에서', '와', '과', '은', '는', '이', '가', '을', '를', '의',
    '에', '도', '만', '년', '되', '된',
})
# Keep the original spelling as well as at most two suffix removals. No broad
# substring match, noun decomposition or synonym expansion is performed.
_SUFFIXES = tuple(sorted({
    '되어있습니다', '하고있습니다', '되어있으며', '하고있으며',
    '되어있다', '하고있다', '되어있고', '하고있고', '되었습니다', '했습니다',
    '에대하여', '에대해', '으로는', '으로서', '으로써', '에서도', '에서는',
    '에는', '에게는', '으로', '에서', '에게', '이며', '이고', '하고', '하는',
    '하며', '하여', '되어', '되는', '된', '된다', '있으며', '있습니다',
    '입니다', '합니다', '하였습니다', '하였다', '하였으며', '하였고',
    '한다', '했다', '이다', '까지', '부터',
    '은', '는', '이', '가', '을', '를', '의', '과', '와', '에', '로', '도', '만',
}, key=len, reverse=True))

# Dropping these markers can turn a bounded or prospective statement into an
# unconditional fact. Require the same categories on both sides; even this
# cannot establish that a modifier attaches to the same noun or action.
_SCOPE_MARKERS = (
    ('subset', re.compile(r'일부|일정\s*(?:부분|범위)|특정')),
    ('negative', re.compile(r'않|못|없|아니|불가|금지')),
    ('forecast', re.compile(r'예상|전망|예측|추정|기대')),
    ('plan', re.compile(r'계획|예정|목표|추진할')),
    ('possibility', re.compile(r'가능|(?:할|될|일|을)\s*수\s*있|우려')),
    ('conditional', re.compile(r'경우|조건|한하여|한해')),
)
_PERIOD_MARKERS = re.compile(r'당기말|전기말|보고기간말|보고기간종료일|상반기|하반기|[1-4]\s*분기')
_ISSUER_PARTICLES = r'에게는|에서는|에서도|으로는|으로|에서|에게|에는|와는|과는|은|는|이|가|을|를|의|과|와|에|도|만|로'


def _normal(text):
    """Normalize comparison copies only; the original quote is never modified."""
    return re.sub(r'\s+', ' ', unicodedata.normalize('NFKC', text)).strip().casefold()


def _variants(token):
    values = {token}
    for _ in range(2):
        for value in tuple(values):
            for ending in _SUFFIXES:
                if value.endswith(ending):
                    stem = value[:-len(ending)]
                    if len(stem) >= 2 or stem in _STOP:
                        values.add(stem)
    return values


def _issuer_names(company_names):
    if not isinstance(company_names, (list, tuple, set, frozenset)):
        return set()
    names = {_normal(name) for name in company_names if isinstance(name, str) and name.strip()}
    known = {**{name: symbol for symbol, name in SYMBOLS.items()}, **ALIASES}
    symbols = {symbol for name, symbol in known.items() if _normal(name) in names}
    names.update(_normal(name) for name, symbol in known.items() if symbol in symbols)
    return names


def _without_issuer(text, names):
    # Match a whole issuer name at a word start; a Korean particle may follow.
    # Keep particles separated so a name cannot be evidence for the claim.
    for name in sorted(names, key=len, reverse=True):
        boundary = r'(?=$|[^a-z가-힣]|(?:' + _ISSUER_PARTICLES + r')(?:$|[^a-z가-힣]))'
        text = re.sub(r'(?<![a-z가-힣])' + re.escape(name) + boundary, ' ', text)
    return text


def _years(text):
    years = {int(year) for year in re.findall(r'(?<!\d)((?:19|20)\d{2})\s*년', text)}
    # Contemporary report text uses quoted two-digit years, e.g. '26년.
    years.update(2000 + int(year) if int(year) < 50 else 1900 + int(year)
                 for year in re.findall(r"['’](\d{2})\s*년", text))
    return years


def _preserves_scope(text, grounding):
    if _years(text) != _years(grounding):
        return False
    claim_periods = {re.sub(r'\s+', '', value) for value in _PERIOD_MARKERS.findall(text)}
    source_periods = {re.sub(r'\s+', '', value) for value in _PERIOD_MARKERS.findall(grounding)}
    if claim_periods != source_periods:
        return False
    return all(bool(pattern.search(text)) == bool(pattern.search(grounding))
               for _, pattern in _SCOPE_MARKERS)


def quote_content_supported(text, quotes, company_names):
    """Return whether every claim content term occurs in the cited quote text.

    ``quotes`` accepts quote dictionaries containing ``text`` (the application
    contract), or raw strings for focused callers. ``company_names`` must name
    only issuers established by the cited documents. Known aliases are resolved
    within that same issuer, never between different companies.

    False means the interpretation should be omitted or replaced with excerpts.
    True only means this lexical/scope filter passed; it is not semantic proof.
    """
    if not isinstance(text, str) or not text.strip() or not isinstance(quotes, (list, tuple)) or not quotes:
        return False
    source_texts = []
    for quote in quotes:
        value = quote if isinstance(quote, str) else quote.get('text') if isinstance(quote, dict) else None
        if not isinstance(value, str) or not value.strip():
            return False
        source_texts.append(value)
    claim = _normal(text)
    grounding = _normal(' '.join(source_texts))
    if not _preserves_scope(claim, grounding):
        return False
    names = _issuer_names(company_names)
    claim = _without_issuer(claim, names)
    grounding = _without_issuer(grounding, names)
    source_terms = set()
    for word in _WORDS.findall(grounding):
        source_terms.update(_variants(word))
    matched = set()
    for word in _WORDS.findall(claim):
        variants = _variants(word)
        if variants & _STOP:
            continue
        candidates = (variants & source_terms) - _STOP
        if not candidates:
            return False
        matched.add(min(candidates, key=lambda value: (len(value), value)))
    return len(matched) >= 2
