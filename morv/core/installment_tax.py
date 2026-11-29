"""Installment-interest VAT: simple-interest reference limit, taxable excess and tax, in piasters."""
from dataclasses import dataclass

BEFORE_TAX, AFTER_TAX = "before_tax", "after_tax"
BASES = (BEFORE_TAX, AFTER_TAX)
UPFRONT, MONTHLY = "upfront", "monthly"
COLLECTIONS = (UPFRONT, MONTHLY)


class InterestTaxError(ValueError):
    """Interest tax cannot be computed, with a message fit to show."""


@dataclass(frozen=True)
class InterestTax:
    method: str
    reference_bp: int
    rate_bp: int
    base: int
    reference_interest: int
    taxable_interest: int
    tax: int


def _half_up(numerator: int, denominator: int) -> int:
    return (numerator * 2 + denominator) // (denominator * 2)


def split_monthly(tax: int, months: int) -> tuple[int, ...]:
    """Equal shares of the tax per instalment; the last one carries the piaster difference."""
    if tax < 0 or months < 1:
        raise InterestTaxError("بيانات توزيع ضريبة الفوائد غير صالحة")
    share = tax // months
    return (*([share] * (months - 1)), tax - share * (months - 1))


def customer_figures(down: int, tax: int, contract_total: int, collection: str) -> tuple[int, int]:
    """(due at signing, everything the customer pays); the tax is paid at signing only when upfront."""
    return down + (tax if collection == UPFRONT else 0), contract_total + tax


def financing_base(method: str, financed: int, gross: int, goods_tax: int) -> int:
    """Financed amount the reference limit is measured on; before-tax strips the goods VAT share pro rata."""
    if method not in BASES:
        raise InterestTaxError("أساس حساب الحد المعفى غير معروف")
    if method == AFTER_TAX or not goods_tax:
        return financed
    return _half_up(financed * (gross - goods_tax), gross)


def compute(method: str, financed: int, gross: int, goods_tax: int, markup: int, months: int,
            reference_bp: int, rate_bp: int) -> InterestTax:
    """Tax only on contract interest above reference_bp (annual, simple) over the contract months."""
    if min(financed, gross, goods_tax, markup, reference_bp, rate_bp) < 0 or months < 1 or goods_tax > gross:
        raise InterestTaxError("بيانات حساب ضريبة الفوائد غير صالحة")
    base = financing_base(method, financed, gross, goods_tax)
    reference = _half_up(base * reference_bp * months, 10_000 * 12)
    taxable = max(0, markup - reference)
    return InterestTax(method, reference_bp, rate_bp, base, reference, taxable, _half_up(taxable * rate_bp, 10_000))
