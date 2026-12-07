"""Regression coverage for exact-name lifespan and quoted nickname clauses."""
from pathlib import Path
import sys
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src/code'))
from history_dates import biography_date, biography_role, jazz_biography

ARTIST = 'Gladstone Anderson'
LEAD = 'Gladstone Anderson (18 June 1934 –  3 December 2015)'

@pytest.mark.parametrize('suffix', [
    ', also known by his nickname "Gladdy", was a Jamaican pianist.',
    ', also known as “Gladdy”, was a Jamaican pianist.',
    ' was a Jamaican pianist.',
    ', a Jamaican pianist.',
    '',
])
def test_exact_name_date_independent_of_role(suffix):
    assert biography_date(LEAD + suffix, ARTIST, 2015, 12, 3, 'deaths')
    assert biography_date(LEAD + suffix, ARTIST, 1934, 6, 18, 'births')
    assert not biography_date(LEAD + suffix, ARTIST, 2015, 12, 3, 'births')
    assert not biography_date(LEAD + suffix, ARTIST, 2015, 12, 4, 'deaths')

@pytest.mark.parametrize('suffix,expected', [
    (', also known by his nickname "Gladdy", was a Jamaican pianist.', True),
    (', also known as “Gladdy”, was a pianist.', True),
    (', also known as "Gladdy", was not a musician.', False),
    (', also known as "Gladdy", was a friend of a pianist.', False),
    (', also known as "Gladdy", was a person portraying a pianist.', False),
    (', a friend of a pianist, was a businessman.', False),
    (', also known as "Gladdy, was a pianist.', False),
])
def test_role_remains_separately_verified(suffix, expected):
    assert biography_role(LEAD + suffix, ARTIST, 2015, 12, 3, 'deaths') is expected

def test_genre_still_requires_positive_role_evidence():
    assert jazz_biography(LEAD + ', also known as "Gladdy", was a jazz pianist.', ARTIST, 2015, 12, 3, 'deaths')
    assert not jazz_biography(LEAD + ', also known as "Gladdy", was a Jamaican pianist.', ARTIST, 2015, 12, 3, 'deaths')

def test_reject_unrelated_subject_and_expanded_name_without_copula():
    assert not biography_date('Other Artist (18 June 1934 – 3 December 2015) was a pianist.', ARTIST, 2015, 12, 3, 'deaths')
    assert not biography_date('Gladstone Example Anderson (18 June 1934 – 3 December 2015), a pianist.', ARTIST, 2015, 12, 3, 'deaths')
