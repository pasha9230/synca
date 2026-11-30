from __future__ import annotations

import pytest

from tires_sync import store, terms

NOW = "2026-10-09T10:00:00"


@pytest.fixture
def conn(tmp_path):
    return store.connect(tmp_path / "t.db")


# «Условия поставщика» are written in «Настройки → Условия расчёта» since 2026-11-30 (calc_terms, the one table): the save, the change
# and the delete of this module are gone (tests/test_calc_terms.py); the owner's CSV goes into calc_terms as new versions.


CSV = """Бренд;Сезон;Диаметр;Уценка (09.2026);Скидка, %;Бонус, %;ЕЖ, %
Gislaved;лето;до R17 вкл.;-8,5;;13;10
Gislaved;лето;выше R17;-9,2;;13;10
IKON;зима;до R17 вкл.;-5;;7;10
Formula;зима;выше R17;-7;;9;10
Cordiant;зима;от R15 до R17 вкл.;2,5;9;;10
NEXEN;зима;все радиусы;3;9;;10
Nope;лето;все радиусы;1;;;10
Gislaved;осень;выше R17;1;;;10
"""
KEYS = ["GISLAVED", "IKON TYRES", "PIRELLI FORMULA", "CORDIANT", "NEXEN", "PIRELLI"]


def test_the_owners_table_is_imported_with_brands_matched_to_the_panels_keys(conn):
    done, errors = terms.import_csv(conn, CSV, "2026-09-01", KEYS, NOW, "owner")
    assert done == 6 and len(errors) == 2
    assert "Nope" in errors[0] and "осень" in errors[1]
    got = {(t["brand_key"], t["season"], t["size_class"]): t for t in terms.list_terms(conn)}
    g = got[("GISLAVED", "summer", "small")]
    assert (g["markdown_pct"], g["discount_pct"], g["bonus_pct"], g["monthly_pct"], g["valid_from"]) == (-8.5, 0.0, 13.0, 10.0, "2026-09-01")
    assert ("GISLAVED", "summer", "large") in got and got[("GISLAVED", "summer", "large")]["markdown_pct"] == -9.2
    assert ("IKON TYRES", "winter", "small") in got and ("PIRELLI FORMULA", "winter", "large") in got
    assert got[("CORDIANT", "winter", "small")]["discount_pct"] == 9.0 and got[("CORDIANT", "winter", "small")]["bonus_pct"] == 0.0
    assert got[("NEXEN", "winter", "all")]["markdown_pct"] == 3.0


def test_import_without_the_needed_columns_or_with_no_rows_is_explained(conn):
    with pytest.raises(ValueError):
        terms.import_csv(conn, "a;b\n1;2\n", "2026-09-01", KEYS, NOW, "owner")
    with pytest.raises(ValueError):
        terms.import_csv(conn, "Бренд;Сезон;Диаметр;Уценка\n", "2026-09-01", KEYS, NOW, "owner")
    with pytest.raises(ValueError):
        terms.import_csv(conn, CSV, "not a date", KEYS, NOW, "owner")


def test_an_ambiguous_brand_name_is_not_guessed(conn):
    keys = ["PIRELLI", "PIRELLI FORMULA"]
    done, errors = terms.import_csv(conn, "Бренд;Сезон;Диаметр;Уценка\nPirelli;зима;все радиусы;-7\n", "2026-09-01", keys, NOW, "owner")
    assert done == 1 and terms.list_terms(conn)[0]["brand_key"] == "PIRELLI"          # the exact name wins
    done, errors = terms.import_csv(conn, "Бренд;Сезон;Диаметр;Уценка\nFormul;зима;все радиусы;-7\n", "2026-09-01", ["PIRELLI FORMULA", "FORMULA PLUS"], NOW, "owner")
    assert done == 0 and errors


def test_pricing_percents_come_from_the_markdown_column(conn):
    terms.import_csv(conn, CSV, "2026-09-01", KEYS, NOW, "owner")
    pct, missing = terms.pricing_from_terms(terms.list_terms(conn), "2026-09-15")
    assert pct["GISLAVED|summer"] == {"pct_small": -8.5, "pct_large": -9.2}
    assert pct["NEXEN|winter"] == {"pct_small": 3.0, "pct_large": 3.0}                 # «все радиусы» fills both
    assert "CORDIANT|winter" not in pct and "CORDIANT|winter" in missing               # only the small size is given: no half rule
    assert "IKON TYRES|winter" in missing and "PIRELLI FORMULA|winter" in missing


def test_a_second_import_of_the_same_day_is_a_newer_version_and_the_first_stays_in_the_history(conn):
    terms.import_csv(conn, "Бренд;Сезон;Диаметр;Уценка;Бонус\nNEXEN;зима;все радиусы;3;9\n", "2026-09-01", KEYS, NOW, "owner")
    terms.import_csv(conn, "Бренд;Сезон;Диаметр;Уценка;Бонус\nNEXEN;зима;все радиусы;4;8\n", "2026-09-01", KEYS, NOW, "owner")
    from tires_sync import economics
    assert len(terms.list_terms(conn)) == 6                                     # «все радиусы»: also for «до R17» and «выше R17»
    assert economics.pick_terms(terms.list_terms(conn), "NEXEN", "winter", 16, "2026-09-02")["bonus_pct"] == 8.0


@pytest.mark.parametrize("second_day", ["2026-12-01", "2026-10-01"])
def test_a_later_all_sizes_row_of_a_table_replaces_an_older_exact_size_row_as_before(conn, second_day):
    """Review 2026-11-30: «A, до R17, −8» of 01.10, then «A, все радиусы, −3» (a later date, or the same day corrected): −3 for R15, as the
    old import counted, in the unit economics and in «Применить уценки к ценам»."""
    from tires_sync import economics
    terms.import_csv(conn, "Бренд;Сезон;Диаметр;Уценка;Бонус\nNEXEN;зима;до R17 вкл.;-8;5\n", "2026-10-01", KEYS, NOW, "owner")
    terms.import_csv(conn, "Бренд;Сезон;Диаметр;Уценка;Бонус\nNEXEN;зима;все радиусы;-3;7\n", second_day, KEYS, NOW, "owner")
    rows = terms.list_terms(conn)
    for diameter in (15, 18):
        assert economics.pick_terms(rows, "NEXEN", "winter", diameter, "2026-12-05")["markdown_pct"] == -3.0
    assert terms.pricing_from_terms(rows, "2026-12-05")[0]["NEXEN|winter"] == {"pct_small": -3.0, "pct_large": -3.0}
