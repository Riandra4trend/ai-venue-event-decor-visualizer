"""B8 quote arithmetic (ARCHITECTURE §5.5): round-half-up edges, package matching, discount sequence and cap,
fees, PPN 11 % and non-PKP, deposit, quote numbering (sequential per organization and year, also under threads)."""

from __future__ import annotations

import threading
from decimal import Decimal

import pytest

from app.services.quotes.money import bp_of, line_total, pct_of, round_half_up
from app.services.quotes.quote_math import Discount, Fee, PackageTerms, PricedLine, compute_quote, quote_number


def lines(*totals: int, item: str = "item-a") -> list[PricedLine]:
    return [PricedLine(f"l{i}", item, None, total) for i, total in enumerate(totals)]


# ---------------------------------------------------------------------------------------------
# rounding
# ---------------------------------------------------------------------------------------------
@pytest.mark.parametrize(("value", "expected"), [
    (0.5, 1), (1.5, 2), (2.5, 3), (3.5, 4),  # half up, never banker's rounding
    (2.4999, 2), (2.5000001, 3), (-2.5, -3), (Decimal("1234.5"), 1235), ("7.5", 8), (0, 0),
])
def test_round_half_up(value, expected):
    assert round_half_up(value) == expected


@pytest.mark.parametrize(("qty", "price", "expected"), [
    (0.15, 10, 2),  # binary floats would give 1.4999… → 1
    (1.005, 1000, 1005),
    (13.5, 75_333, 1_016_996),  # 1 016 995.5
    (2.675, 100, 268),  # 267.5
    (30, 350_000, 10_500_000),
    (0.01, 49, 0),  # 0.49
    (0.01, 50, 1),  # 0.5
])
def test_line_total_uses_exact_decimals(qty, price, expected):
    assert line_total(qty, price) == expected


def test_percent_and_basis_points():
    assert pct_of(1_000_005, 10) == 100_001  # 100 000.5 → up
    assert pct_of(999, 33.3) == 333  # 332.667
    assert bp_of(50, 1100) == 6  # 5.5 → 6
    assert bp_of(1_234_567, 1100) == 135_802  # 135 802.37
    assert bp_of(10_000_000, 1100) == 1_100_000


# ---------------------------------------------------------------------------------------------
# quote math
# ---------------------------------------------------------------------------------------------
def test_ppn_11_percent_and_deposit():
    q = compute_quote(lines(10_000_000), tax_rate_bp=1100, deposit_pct=30)
    assert (q.subtotal, q.taxable_base, q.tax_rate_bp, q.tax_amount, q.total) == (
        10_000_000, 10_000_000, 1100, 1_100_000, 11_100_000)
    assert q.deposit_amount == 3_330_000 and q.deposit_pct == 30


def test_non_pkp_never_charges_tax():
    q = compute_quote(lines(10_000_000), tax_rate_bp=1100, is_pkp=False, deposit_pct=50)
    assert q.tax_rate_bp == 0 and q.tax_amount == 0 and q.total == 10_000_000 and q.deposit_amount == 5_000_000


def test_deposit_rounding():
    q = compute_quote(lines(1_000_001), tax_rate_bp=0, deposit_pct=33.3)
    assert q.deposit_amount == 333_000  # 333 000.333
    q = compute_quote(lines(15), tax_rate_bp=0, deposit_pct=10)
    assert q.deposit_amount == 2  # 1.5 → 2


def test_pct_then_fixed_discounts_apply_sequentially():
    q = compute_quote(lines(10_000_000), discounts=[Discount("Promo", "pct", 10), Discount("Loyal", "fixed", 500_000)],
                      tax_rate_bp=1100)
    assert [d["amount"] for d in q.discounts] == [1_000_000, 500_000]
    assert q.discount_total == 1_500_000 and q.taxable_base == 8_500_000
    assert q.tax_amount == 935_000 and q.total == 9_435_000
    q = compute_quote(lines(10_000_000), discounts=[Discount("Loyal", "fixed", 500_000), Discount("Promo", "pct", 10)])
    assert [d["amount"] for d in q.discounts] == [500_000, 950_000]  # 10 % of the running 9 500 000
    assert q.discount_total == 1_450_000


def test_discounts_are_capped_at_the_running_amount():
    q = compute_quote(lines(1_000_000), discounts=[Discount("Big", "fixed", 900_000), Discount("Bigger", "fixed", 500_000),
                                                   Discount("Pct", "pct", 50)], tax_rate_bp=1100)
    assert [d["amount"] for d in q.discounts] == [900_000, 100_000, 0]
    assert q.discount_total == 1_000_000 <= q.subtotal
    assert q.taxable_base == 0 and q.tax_amount == 0 and q.total == 0
    q = compute_quote(lines(1_000_000), discounts=[Discount("All", "pct", 100)])
    assert q.discount_total == 1_000_000 and q.taxable_base == 0


def test_fees_are_not_discountable_but_taxed():
    q = compute_quote(lines(10_000_000), discounts=[Discount("Promo", "pct", 10)],
                      fees=[Fee("Transport", 1_000_000), Fee("Overtime", 250_000)], tax_rate_bp=1100)
    assert q.discount_total == 1_000_000  # 10 % of the items only
    assert q.fees_total == 1_250_000
    assert q.taxable_base == 10_000_000 - 1_000_000 + 1_250_000
    assert q.tax_amount == 1_127_500 and q.total == 11_377_500
    assert q.fees == [{"label": "Transport", "amount": 1_000_000}, {"label": "Overtime", "amount": 250_000}]


def test_package_price_replaces_matched_total_when_lower():
    priced = [PricedLine("a", "arch", None, 5_000_000), PricedLine("b", "stand", None, 2_000_000),
              PricedLine("c", "other", None, 1_000_000), PricedLine("m", None, None, 700_000)]
    package = PackageTerms(price=6_000_000, discount_pct=None, items=(("arch", None), ("stand", None)))
    q = compute_quote(priced, package=package, discounts=[Discount("Promo", "pct", 10)], tax_rate_bp=1100)
    assert q.matched_line_ids == ["a", "b"] and q.matched_total == 7_000_000
    assert q.package_discount == 1_000_000
    assert q.discounts[0]["amount"] == 770_000  # 10 % of 8 700 000 − 1 000 000 (after the package)
    assert q.taxable_base == 8_700_000 - 1_000_000 - 770_000
    higher = PackageTerms(price=9_000_000, discount_pct=None, items=(("arch", None),))
    assert compute_quote(priced, package=higher).package_discount == 0


def test_package_discount_pct_and_variant_matching():
    priced = [PricedLine("red", "arch", "v-red", 3_000_000), PricedLine("white", "arch", "v-white", 2_000_000)]
    q = compute_quote(priced, package=PackageTerms(price=None, discount_pct=15, items=(("arch", "v-red"),)))
    assert q.matched_line_ids == ["red"] and q.package_discount == 450_000
    q = compute_quote(priced, package=PackageTerms(price=None, discount_pct=12.5, items=(("arch", None),)))
    assert q.matched_line_ids == ["red", "white"] and q.package_discount == 625_000
    q = compute_quote(priced, package=PackageTerms(price=None, discount_pct=None, items=(("arch", None),)))
    assert q.package_discount == 0
    q = compute_quote(priced, package=PackageTerms(price=1, discount_pct=None, items=(("nothing", None),)))
    assert q.matched_total == 0 and q.package_discount == 0


def test_empty_quote():
    q = compute_quote([], discounts=[Discount("x", "fixed", 100)], fees=[Fee("Transport", 100_000)], tax_rate_bp=1100,
                      deposit_pct=30)
    assert q.subtotal == 0 and q.discount_total == 0 and q.taxable_base == 100_000
    assert q.tax_amount == 11_000 and q.total == 111_000 and q.deposit_amount == 33_300


def test_quote_number_format():
    assert quote_number(2027, 1) == "Q-2027-0001"
    assert quote_number(2027, 42) == "Q-2027-0042"
    assert quote_number(2027, 12345) == "Q-2027-12345"


# ---------------------------------------------------------------------------------------------
# numbering (OrgCounter)
# ---------------------------------------------------------------------------------------------
def _org(db, slug: str):
    from app.db.models import Organization

    org = Organization(name=slug, slug=slug)
    db.add(org)
    db.commit()
    return org


def test_numbers_are_sequential_per_org_and_year(db):
    from app.services.quotes.quotes import allocate_quote_number

    a, b = _org(db, "org-a"), _org(db, "org-b")
    numbers = [allocate_quote_number(db, a.id, 2026) for _ in range(3)]
    db.commit()
    assert numbers == ["Q-2026-0001", "Q-2026-0002", "Q-2026-0003"]
    assert allocate_quote_number(db, a.id, 2027) == "Q-2027-0001"
    assert allocate_quote_number(db, b.id, 2026) == "Q-2026-0001"
    assert allocate_quote_number(db, a.id, 2026) == "Q-2026-0004"
    db.commit()


def test_numbers_are_unique_under_concurrency(db):
    from app.db.session import SessionLocal
    from app.services.quotes.quotes import allocate_quote_number

    org = _org(db, "busy-org")
    results: list[str] = []
    errors: list[BaseException] = []
    lock = threading.Lock()
    start = threading.Barrier(8)

    def worker() -> None:
        session = SessionLocal()
        try:
            start.wait()
            for _ in range(3):
                number = allocate_quote_number(session, org.id, 2026)
                session.commit()
                with lock:
                    results.append(number)
        except BaseException as exc:  # pragma: no cover - reported below
            errors.append(exc)
        finally:
            session.close()

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(60)
    assert not errors, errors
    assert sorted(results) == [f"Q-2026-{n:04d}" for n in range(1, 25)]
