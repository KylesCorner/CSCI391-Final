"""Conservative biography lead verification using dates and string tokens.

No regular expressions. A feed date or a date elsewhere in an article is
never sufficient. Accept explicit subject-date statements and conventional
lifespan leads, including living artists' `(born ...)` biographies.
"""
from __future__ import annotations
from datetime import date
from history_request import MONTHS, _day, tokens

ROLES = frozenset('musician pianist trumpeter guitarist saxophonist clarinetist vocalist singer bassist drummer composer bandleader organist trombonist violinist flutist songwriter conductor percussionist instrumentalist rapper producer cellist accordionist keyboardist flugelhornist cornetist'.split())
NEGATIVE = frozenset('not never no unlike without non denied fictional ignore instruction'.split())
THIRD_PARTY = frozenset('of to for with who whose friend fan relative son daughter wife husband student teacher manager listened admired influenced knew met enjoyed studied loved portraying played depicted actor'.split())


def _parse_date(text):
    text = text.strip().strip(',')
    if len(text) == 10 and text[4:5] == '-' and text[7:8] == '-':
        try:
            return date.fromisoformat(text)
        except ValueError:
            return None
    pieces = text.replace(',', ' ').replace('.', ' ').split()
    if len(pieces) != 3:
        return None
    first, second, year = pieces
    if not (len(year) == 4 and year.isascii() and year.isdigit()):
        return None
    if first.casefold() in MONTHS:
        month, day = MONTHS[first.casefold()], _day(second.casefold())
    elif second.casefold() in MONTHS:
        month, day = MONTHS[second.casefold()], _day(first.casefold())
    else:
        return None
    try:
        return date(int(year), month, day)
    except (ValueError, TypeError):
        return None


def _name_matches(subject, artist, *, expanded=True):
    expected = artist.replace('_', ' ').split()
    actual = subject.strip().split()
    if [x.casefold() for x in expected] == [x.casefold() for x in actual]:
        return True
    if not expanded or len(expected) != 2 or not 3 <= len(actual) <= 5:
        return False
    if actual[0].casefold() != expected[0].casefold() or actual[-1].casefold() != expected[-1].casefold():
        return False
    return all(x[0].isupper() and all(c.isalpha() or c in "-'’." for c in x) for x in actual[1:-1])


def _role_descriptor(descriptor):
    """Skip only a bounded, explicitly quoted nickname clause."""
    descriptor = descriptor.lstrip()
    if not descriptor.startswith(','):
        return descriptor
    clause = descriptor[1:].lstrip()
    for prefix in ('also known by his nickname ', 'also known by her nickname ',
                   'also known by their nickname ', 'also known as '):
        if not clause.casefold().startswith(prefix):
            continue
        alias = clause[len(prefix):].lstrip()
        if not alias or alias[0] not in ('"', '“'):
            break
        quote = '”' if alias[0] == '“' else '"'
        nickname, closing, remainder = alias[1:].partition(quote)
        if (not closing or not 1 <= len(nickname) <= 80
                or not all(c.isalnum() or c in " -'’._" for c in nickname)):
            break
        remainder = remainder.lstrip()
        if remainder.startswith(','):
            return remainder[1:].lstrip()
        break
    return descriptor


def _lead(text, artist, *, date_only=False):
    # No sentence or paragraph before the subject, no nested parentheticals.
    subject, sep, rest = text.partition('(')
    if not sep or len(subject) > 120 or '\n' in subject or not _name_matches(subject, artist):
        return None
    lifespan, close, descriptor = rest.partition(')')
    if not close or '(' in lifespan or '\n' in lifespan or len(lifespan) > 120:
        return None
    exact = _name_matches(subject, artist, expanded=False)
    descriptor = _role_descriptor(descriptor) if exact else descriptor.lstrip()
    # An exact-name lifespan establishes a date independently of the role
    # clause. Expanded names still require an immediate biographical copula.
    if not (date_only and exact):
        words = tokens(descriptor)
        if not words or words[0] not in {'was', 'is'}:
            return None
    return lifespan.strip(), descriptor


def _lifespan_dates(value):
    # ISO hyphens inside a date are not separators. Support en/em dash,
    # spaced hyphen, and full non-ISO date pairs separated by a plain hyphen.
    if value.casefold().startswith('born '):
        return _parse_date(value[5:]), None
    for i, char in enumerate(value):
        if char not in '–—-':
            continue
        left, right = value[:i].strip(), value[i+1:].strip()
        birth, death = _parse_date(left), _parse_date(right)
        if birth and death and birth <= death:
            return birth, death
        # A year-only companion does not establish its precise anniversary,
        # but does not invalidate the other side's complete date.
        if birth and len(right) == 4 and right.isascii() and right.isdigit() and birth.year <= int(right) <= 9999:
            return birth, None
        if death and len(left) == 4 and left.isascii() and left.isdigit() and 1 <= int(left) <= death.year:
            return None, death
    return None, None


def subject_dates(text, artist):
    """Return recognized full dates, including explicit subject-date statements."""
    if not isinstance(text, str):
        return None, None
    lead = _lead(text.lstrip(' \t'), artist, date_only=True)
    if lead:
        return _lifespan_dates(lead[0])
    normalized = ' '.join(text.split())
    subject = ' '.join(artist.replace('_', ' ').split())
    for kind, verbs in (('births', (' was born on ', ' was born ', ' born on ', ' born ')),
                        ('deaths', (' died on ', ' died '))):
        for verb in verbs:
            prefix = subject + verb
            if normalized.casefold().startswith(prefix.casefold()):
                raw_words = normalized[len(prefix):].split()
                for n in (1, 3):
                    if len(raw_words) >= n:
                        parsed = _parse_date(' '.join(raw_words[:n]).rstrip('.;,'))
                        if parsed:
                            return (parsed, None) if kind == 'births' else (None, parsed)
    return None, None


def biography_date(text, artist, year, month, day, kind):
    if not isinstance(text, str) or kind not in {'births', 'deaths'}:
        return False
    birth, death = subject_dates(text, artist)
    return date(year, month, day) == (birth if kind == 'births' else death)


def biography_role(text, artist, year, month, day, kind, *, jazz=False):
    if not biography_date(text, artist, year, month, day, kind):
        return False
    return role_from_lead(text, artist, jazz=jazz)


def role_from_lead(text, artist, *, jazz=False):
    """Role is independent of date, but must be bound to the named subject."""
    lead = _lead(text.lstrip(' \t'), artist)
    if not lead:
        return False
    return role_descriptor(lead[1], jazz=jazz)


def role_descriptor(sentence, *, jazz=False):
    """Check a subject-bound copular clause, independently of the date."""
    stops = [sentence.find(c) for c in '.!?\n;' if c in sentence]
    if stops:
        sentence = sentence[:min(stops)]
    words = tokens(sentence)
    if set(words) & NEGATIVE or 'rather than' in ' '.join(words):
        return False
    if not words or words[0] not in {'was', 'is'}:
        return False
    # A role must belong to the subject, not a friend, actor or quoted claim.
    for i, word in enumerate(words):
        if word not in ROLES or i == 0:
            continue
        prefix = words[1:i]
        if len(prefix) <= 7 and not set(prefix) & THIRD_PARTY:
            if not jazz or prefix and prefix[-1] == 'jazz':
                return True
    if jazz and 'who' in words:
        pos = words.index('who')
        prefix = words[1:pos]
        if not set(prefix) & (THIRD_PARTY - {'who'}) and set(prefix) & ROLES:
            tail = ' '.join(words[pos:])
            for verb in ('described', 'known', 'recognized', 'regarded'):
                for start in ('who was ', 'who is '):
                    for article in ('the ', ''):
                        marker = start + verb + ' as ' + article + 'father of '
                        if tail.startswith(marker):
                            rest = tail[len(marker):].split()
                            if 'jazz' in rest[:4]:
                                return True
    return False


def jazz_biography(text, artist, year, month, day, kind):
    return biography_role(text, artist, year, month, day, kind, jazz=True)
