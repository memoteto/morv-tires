"""Posts a purchase invoice together with its immediate supplier payment as one atomic unit."""
from dataclasses import dataclass
from datetime import date

from morv.core.money import fmt
from morv.infra import purchase_originals, treasury
from morv.infra.db.connection import transaction
from morv.infra.purchasing import PostedInvoice, PurchaseError, PurchaseRequest, post_invoice_in_transaction
from morv.infra.treasury import PostedMovement

PAYMENT_KEY_SUFFIX = ":pay"


class PurchaseFundingRequired(PurchaseError):
    def __init__(self, error: treasury.FundingRequired):
        super().__init__(str(error))
        self.guidance = error.guidance
        self.funding_error = error


@dataclass(frozen=True)
class PostedPurchase:
    invoice: PostedInvoice
    payment: PostedMovement | None


def post_invoice_with_payment(con, by, request: PurchaseRequest, *, paid: int = 0, money_account: str | None = None,
                              confirmed: bool = False,
                              funding: treasury.SupplementalFunding | None = None,
                              original: purchase_originals.Original | None = None) -> PostedPurchase:
    """The invoice and its payment commit together or not at all; paid never exceeds the invoice total."""
    if type(paid) is not int or paid < 0:
        raise PurchaseError("المدفوع الآن عدد صحيح بالقرش لا يقل عن صفر")
    if paid == 0 and funding is not None:
        raise PurchaseError("لا تمويل تكميلي دون دفعة")
    pay_key = f"{(request.request_key or '').strip()}{PAYMENT_KEY_SUFFIX}"
    with transaction(con):
        invoice = post_invoice_in_transaction(con, by, request)
        purchase_originals.persist(con, by, invoice, original)
        earlier = con.execute("SELECT movement_date FROM treasury_movements WHERE request_key=?",
                              (pay_key,)).fetchone()
        if paid == 0:
            if earlier:
                raise PurchaseError("الفاتورة رُحِّلت سابقًا مع دفعة؛ أعد الطلب بالمبلغ نفسه")
            return PostedPurchase(invoice, None)
        if invoice.replayed and not earlier:
            raise PurchaseError("الفاتورة رُحِّلت سابقًا بلا دفعة")
        if paid > invoice.total:
            raise PurchaseError(f"المدفوع الآن لا يتجاوز إجمالي الفاتورة ({fmt(invoice.total)})")
        # A replay must reuse the original date, otherwise the payment payload hash would differ.
        pay_date = earlier[0] if earlier else date.today().isoformat()
        try:
            payment = treasury.post_supplier_payment_in_transaction(
                con, by, request_key=pay_key, amount=paid, memo=f"دفعة عند اعتماد فاتورة الشراء {invoice.number}",
                money_account=money_account, supplier_id=request.supplier_id, movement_date=pay_date,
                reference=invoice.number, confirmed=confirmed, funding=funding)
        except treasury.NeedsConfirmation:
            raise
        except treasury.FundingRequired as e:
            raise PurchaseFundingRequired(e) from e
        except treasury.TreasuryError as e:
            raise PurchaseError(str(e)) from e
        return PostedPurchase(invoice, payment)
