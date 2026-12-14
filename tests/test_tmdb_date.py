"""metadata.tmdb_date — a TMDB date at the precision TMDB actually has.

The rule (owner, 2026-12-14): full localized date when the day is known
(«16 de marzo de 2027»), month + year when it stops at the month («marzo
de 2027»), the bare year when it never leaves the year — and TMDB likes to
disguise a year-only date as 01-01, which must NOT be invented into «1 de
enero». Spanish joins with «de», English needs no preposition; unknown
languages ride the English pattern, same deal as the TMDB language chain."""
from vass.metadata import tmdb_date


def test_full_date_localized():
    assert tmdb_date("2027-03-16", "es") == "16 de marzo de 2027"
    assert tmdb_date("2027-03-16", "en") == "March 16, 2027"
    assert tmdb_date("2021-09-15", "es") == "15 de septiembre de 2021"
    # a region tag doesn't change the language
    assert tmdb_date("2027-03-16", "es-ES") == "16 de marzo de 2027"
    assert tmdb_date("2027-03-16", "en-US") == "March 16, 2027"
    # unknown languages ride the English pattern (as the TMDB chain does)
    assert tmdb_date("2027-03-16", "fr") == "March 16, 2027"
    assert tmdb_date("2027-03-16", "") == "March 16, 2027"


def test_month_and_year():
    assert tmdb_date("2027-03", "es") == "marzo de 2027"
    assert tmdb_date("2027-03", "en") == "March 2027"
    # a January that stops at the month is still a month, not a bare year
    assert tmdb_date("2027-01", "es") == "enero de 2027"


def test_year_disguised_as_january_first():
    # TMDB's habit: a year it couldn't refine arrives as 01-01 — the label
    # must not invent a New Year's premiere
    assert tmdb_date("2027-01-01", "es") == "2027"
    assert tmdb_date("2027-01-01", "en") == "2027"
    assert tmdb_date("2027", "es") == "2027"
    # a real January date (day known, not the 1st) keeps its precision
    assert tmdb_date("2027-01-16", "es") == "16 de enero de 2027"
    # and the 1st of any other month is a real day
    assert tmdb_date("2027-03-01", "es") == "1 de marzo de 2027"


def test_garbage_degrades_honestly():
    assert tmdb_date("", "es") == ""
    assert tmdb_date(None, "es") == ""
    assert tmdb_date("no hay fecha", "es") == ""
    # an impossible month falls back to the year, never to a fake date
    assert tmdb_date("2027-13-01", "es") == "2027"
