"""Quote arithmetic (ARCHITECTURE §5.5) — pure functions, integer IDR, Decimal round-half-up.

::

    line_total      = round(qty · unit_price)                       (already on every BOM line)
    subtotal        = Σ line_total
    package         : lines whose item (and variant, when the package names one) is in the package;
                      package.price replaces their total when lower  → package_discount = matched − price
                      else package.discount_pct on them             → package_discount = round(matched · pct / 100)
    discounts[]     : {label, type: pct|fixed, value} applied in order on the running amount after the package
                      discount; each is capped at the running amount, so discount_total ≤ subtotal
    fees[]          : {label, amount} — not discountable
    taxable_base    = subtotal − package_discount − discount_total + fees_total
    tax_amount      = round(taxable_base · tax_rate_bp / 10000)      (0 when the organization is not PKP)
    total           = taxable_base + tax_amount
    deposit_amount  = round(total · deposit_pct / 100)
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any

from app.services.quotes.money import bp_of, pct_of, to_decimal


@dataclass(frozen=True)
class PricedLine:
    """The part of a BOM line the quote needs."""

    id: str
    catalog_item_id: str | None
    variant_id: str | None
    line_total: int


@dataclass(frozen=True)
class PackageTerms:
    """``price`` (replaces the matched total when lower) or ``discount_pct``; ``items`` = (item_id, variant_id|None)."""

    price: int | None
    discount_pct: float | None
    items: tuple[tuple[str, str | None], ...]

    def matches(self, line: PricedLine) -> bool:
        if not line.catalog_item_id:
            return False
        return any(
            item_id == line.catalog_item_id and (variant_id is None or variant_id == line.variant_id)
            for item_id, variant_id in self.items
        )


@dataclass(frozen=True)
class Discount:
    label: str
    type: str  # pct | fixed
    value: float


@dataclass(frozen=True)
class Fee:
    label: str
    amount: int


@dataclass
class QuoteTotals:
    subtotal: int = 0
    matched_line_ids: list[str] = field(default_factory=list)
    matched_total: int = 0
    package_discount: int = 0
    discounts: list[dict[str, Any]] = field(default_factory=list)
    discount_total: int = 0
    fees: list[dict[str, Any]] = field(default_factory=list)
    fees_total: int = 0
    taxable_base: int = 0
    tax_rate_bp: int = 0
    tax_amount: int = 0
    total: int = 0
    deposit_pct: float = 0.0
    deposit_amount: int = 0


def compute_quote(
    lines: Sequence[PricedLine],
    *,
    package: PackageTerms | None = None,
    discounts: Iterable[Discount] = (),
    fees: Iterable[Fee] = (),
    tax_rate_bp: int = 0,
    is_pkp: bool = True,
    deposit_pct: float = 0.0,
) -> QuoteTotals:
    """Every amount of a quote from its BOM lines and terms (see module docs)."""
    out = QuoteTotals()
    out.subtotal = sum(max(0, int(line.line_total)) for line in lines)

    if package is not None:
        matched = [line for line in lines if package.matches(line)]
        out.matched_line_ids = [line.id for line in matched]
        out.matched_total = sum(max(0, int(line.line_total)) for line in matched)
        if out.matched_total > 0:
            if package.price is not None:
                out.package_discount = max(0, out.matched_total - max(0, int(package.price)))
            elif package.discount_pct:
                pct = min(max(float(package.discount_pct), 0.0), 100.0)
                out.package_discount = min(out.matched_total, pct_of(out.matched_total, pct))
        out.package_discount = min(out.package_discount, out.subtotal)

    running = out.subtotal - out.package_discount
    for discount in discounts:
        if discount.type == "pct":
            pct = min(max(float(discount.value), 0.0), 100.0)
            amount = pct_of(running, pct)
        else:
            amount = max(0, int(to_decimal(discount.value)))
        amount = min(amount, running)
        running -= amount
        out.discounts.append({"label": discount.label, "type": discount.type, "value": discount.value, "amount": amount})
    out.discount_total = min(sum(d["amount"] for d in out.discounts), out.subtotal)

    for fee in fees:
        amount = max(0, int(fee.amount))
        out.fees.append({"label": fee.label, "amount": amount})
    out.fees_total = sum(f["amount"] for f in out.fees)

    out.taxable_base = out.subtotal - out.package_discount - out.discount_total + out.fees_total
    out.tax_rate_bp = max(0, int(tax_rate_bp)) if is_pkp else 0
    out.tax_amount = bp_of(out.taxable_base, out.tax_rate_bp) if out.tax_rate_bp else 0
    out.total = out.taxable_base + out.tax_amount
    out.deposit_pct = min(max(float(deposit_pct), 0.0), 100.0)
    out.deposit_amount = pct_of(out.total, out.deposit_pct)
    return out


def quote_number(year: int, value: int) -> str:
    """``Q-2027-0042`` (more digits after 9999)."""
    return f"Q-{int(year):04d}-{int(value):04d}"


__all__ = ["Discount", "Fee", "PackageTerms", "PricedLine", "QuoteTotals", "compute_quote", "quote_number"]
