"""Structured historical identity and date checks. No inference or provider I/O."""
from datetime import date
from uuid import UUID
from urllib.parse import unquote, urlsplit
from history_dates import subject_dates, role_from_lead, role_descriptor


def norm(value):
    return ' '.join(str(value or '').replace('_', ' ').casefold().split())


def valid_id(value):
    try:
        return isinstance(value, str) and str(UUID(value)) == value.lower()
    except (ValueError, TypeError, AttributeError):
        return False


def wiki_identity(url, title):
    if not isinstance(url, str):
        return False
    try:
        parsed = urlsplit(url)
    except ValueError:
        return False
    return (parsed.scheme == 'https' and parsed.netloc == 'en.wikipedia.org'
            and parsed.path.startswith('/wiki/') and not parsed.query and not parsed.fragment
            and norm(unquote(parsed.path[len('/wiki/'):])) == norm(title))


def names(row):
    """Only canonical and explicit artist/legal name aliases, not search hints."""
    values = [row.get('name')]
    aliases = row.get('aliases')
    for alias in aliases if isinstance(aliases, list) else []:
        if isinstance(alias, dict) and alias.get('type') in {'Artist name', 'Legal name'}:
            values.append(alias.get('name'))
    return [v for v in values if isinstance(v, str) and v.strip()]


def full_date(value):
    if not isinstance(value, str) or len(value) != 10:
        return None
    try:
        parsed = date.fromisoformat(value)
        return parsed if parsed.isoformat() == value else None
    except ValueError:
        return None


def lifespan(row):
    span = row.get('life_span')
    if not isinstance(span, dict):
        return None, None
    birth, death = full_date(span.get('begin')), full_date(span.get('end'))
    if birth and death and birth > death or death and span.get('ended') is False:
        return None, None
    return birth, death


def observed_dates(texts, approved_names):
    """Recognized subject-bound dates only, not arbitrary dates in prose."""
    births, deaths = set(), set()
    for text in texts:
        for name in approved_names:
            birth, death = subject_dates(text, name)
            if birth:
                births.add(birth)
            if death:
                deaths.add(death)
    return births, deaths


def resolve_artist(rows, title, events, texts, *, already_verified, limit):
    """Resolve exact names/aliases with positive date evidence when necessary.

    Do not use score, fuzzy similarity, partial dates, or an alias alone to
    resolve ambiguity. A recognized conflicting biography date vetoes a row.
    Keep legacy catalog identity bookkeeping separate from historical certification.
    Metadata-free exact-name rows can establish a catalog-only match; they
    never supply historical dates or resolve ambiguous identities.
    """
    if type(limit) is not int or limit < 5:
        return None, 'insufficient_search_limit', set()
    if not isinstance(rows, list):
        return None, 'no_verified_identity', set()
    exact, supported, compatible = {}, {}, {}
    for row in rows:
        if not isinstance(row, dict) or not valid_id(row.get('mbid')):
            continue
        official = names(row)
        if norm(title) not in {norm(n) for n in official}:
            continue
        mid = row['mbid'].lower()
        if row.get('type') not in (None, '', 'Person'):
            continue
        if mid in exact and exact[mid] != row:
            return None, 'conflicting_artist_rows', set(exact)
        exact[mid] = row
        birth, death = lifespan(row)
        span = row.get('life_span')
        if isinstance(span, dict):
            conflict = False
            for kind, wanted in events:
                value = span.get('begin' if kind == 'births' else 'end')
                # Partial dates cannot certify the event, but a differing
                # known year/month can contradict it.
                if isinstance(value, str) and len(value) in (4, 7, 10):
                    if not wanted.isoformat().startswith(value):
                        conflict = True
            if conflict or any(kind == 'deaths' for kind, _ in events) and span.get('ended') is False:
                continue
        known = {'births': birth, 'deaths': death}
        bio_births, bio_deaths = observed_dates(texts, [title, *official])
        if (birth and bio_births and bio_births != {birth}) or (death and bio_deaths and bio_deaths != {death}):
            continue
        if any(known[kind] is not None and known[kind] != wanted for kind, wanted in events):
            continue
        if any((bio_births if kind == 'births' else bio_deaths) - {wanted} for kind, wanted in events):
            continue
        compatible[mid] = row
        if row.get('type') == 'Person' and any(known[kind] == wanted for kind, wanted in events):
            supported[mid] = row
    if len(supported) == 1:
        return next(iter(supported.values())), 'structured_lifespan_match', set(exact)
    if len(supported) > 1:
        return None, 'ambiguous_structured_lifespan', set(exact)
    if len(exact) == 1 and len(compatible) == 1:
        row = next(iter(compatible.values()))
        legacy = not row.get('type') and not row.get('life_span') and not row.get('aliases')
        if norm(row.get('name')) == norm(title) and (already_verified or legacy):
            return row, 'unique_within_returned_results', set(exact)
    return None, 'ambiguous' if len(exact) > 1 else 'no_verified_identity', set(exact)


def structured_event(row, title, wanted, kind, texts, description=None):
    """Structured person dates plus independently checked article identity.

    Musical-role evidence is still separate; neither a Person type nor a feed
    announcement is sufficient to certify a musician.
    """
    if row.get('type') != 'Person':
        return False, False, False
    birth, death = lifespan(row)
    if (birth if kind == 'births' else death) != wanted:
        return False, False, False
    approved = [title, *names(row)]
    bs, ds = observed_dates(texts, approved)
    if (bs and birth and bs != {birth}) or (ds and death and ds != {death}):
        return False, False, False
    role = any(role_from_lead(text, name) for text in texts for name in approved)
    jazz = any(role_from_lead(text, name, jazz=True) for text in texts for name in approved)
    if isinstance(description, str) and description.strip():
        # Wikipedia article description is attached to the same verified
        # page identity, not the feed's free-form historical announcement.
        role = role or role_descriptor('was ' + description)
        jazz = jazz or role_descriptor('was ' + description, jazz=True)
    return True, role, jazz


def band_links(data, parent):
    """Only forward member-of-band edges scoped to the requested person."""
    if not isinstance(data, dict) or data.get('artist_mbid') != parent:
        return {}
    result = {}
    rows = data.get('relationships')
    if not isinstance(rows, list):
        return {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        target = row.get('artist_mbid')
        if (row.get('relationship_type') == 'member of band' and row.get('direction') == 'forward'
                and valid_id(target) and target != parent and isinstance(row.get('artist_name'), str)
                and row['artist_name'].strip()):
            result[target] = row['artist_name']
    return result
