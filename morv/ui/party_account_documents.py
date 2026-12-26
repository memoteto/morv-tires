"""Open selected party records through the existing document rendering and authorization paths."""
from morv.infra import installment_view, party_account, purchase_view, sale_view, shared_documents, shop, whatsapp_returns
from morv.infra.db.connection import read_snapshot
from morv.infra.email_documents import Ref
from morv.ui import print_doc, printing
from morv.ui.whatsapp_documents import return_table

_CONTRACT_KINDS = ("installment_contract", "installment_original_schedule", "installment_bundle",
                   "installment_schedule")


def open_record(parent, session, party, party_id, record, *, contract_kind="installment_bundle"):
    current = party_account.record(session.con, session.user, party, party_id, record.key)
    if current != record or not party_account.can_preview(session.con, session.user, party, current):
        raise ValueError("تغير المستند أو صلاحية عرضه؛ حدّث الحساب")
    kind, identity = record.key
    if kind in ("customer_receipt", "customer_deposit"):
        from morv.ui.deposit_dialogs import open_customer_document
        source = "receipt" if kind == "customer_receipt" else "deposit"
        open_customer_document(parent, session, party_id, source, identity)
        return
    if kind in ("supplier_payment", "supplier_direct"):
        from morv.ui.purchase_return_dialogs import open_supplier_payment_document
        code = ("payment_reversal" if kind == "supplier_payment" else "supplier_direct_reversal"
                ) if record.variant == "reversal" else kind
        open_supplier_payment_document(parent, session, party_id, code, identity)
        return
    if kind == "installment_contract":
        if contract_kind not in _CONTRACT_KINDS:
            raise ValueError("نوع مستند التقسيط غير صالح")

        def validate():
            fresh = party_account.record(session.con, session.user, party, party_id, record.key)
            if fresh != record or not party_account.can_preview(session.con, session.user, party, fresh):
                raise ValueError("تغير المستند أو صلاحية عرضه؛ حدّث الحساب")

        if contract_kind != "installment_schedule":
            printing.open_installment_documents(parent, session, identity, initial=contract_kind, validate=validate)
            return
        from morv.ui.whatsapp_receipt_dialogs import InstallmentReceiptsDialog
        validate()
        dialog = InstallmentReceiptsDialog(session, identity, parent)
        try:
            dialog.exec()
        finally:
            dialog.deleteLater()
        return

    def load():
        with read_snapshot(session.con):
            fresh = party_account.record(session.con, session.user, party, party_id, record.key)
            if fresh != record or not party_account.can_preview(session.con, session.user, party, fresh):
                raise ValueError("تغير المستند أو صلاحية عرضه؛ حدّث الحساب")
            shop_data = shop.load(session.con)
            if kind == "sale":
                return printing.sale_document(sale_view.get_sale(session.con, identity), shop_data), shop_data
            if kind == "purchase_invoice":
                _, _, table = purchase_view.invoice_document(session.con, identity, include_returns=True)
                return table, print_doc.a4_identity(shop_data)
            if kind in ("sale_return", "purchase_return"):
                doc = whatsapp_returns.local_document(session.con, session.user, kind, identity)
                if doc.party_id != party_id:
                    raise ValueError("المستند لا يخص هذا الحساب")
                return return_table(doc), print_doc.a4_identity(shop_data)
            if kind == "installment_receipt_reversal":
                doc = installment_view.payment_reversal_receipt(session.con, session.user, identity)
                if doc.customer_id != party_id:
                    raise ValueError("المستند لا يخص هذا الحساب")
                return printing.receipt_document(doc), print_doc.receipt_identity(shop_data)
            if kind == "installment_receipt":
                doc = installment_view.payment_receipt(session.con, session.user, identity)
                if doc.customer_id != party_id:
                    raise ValueError("المستند لا يخص هذا الحساب")
                return printing.receipt_document(doc), print_doc.receipt_identity(shop_data)
            if kind == "opening_balance":
                data = party_account.page(session.con, session.user, party, party_id, limit=1)
                table = shared_documents.party_opening_table(fresh, data.name)
                return table, print_doc.a4_identity(shop_data)
            raise ValueError("نوع المستند غير مدعوم")

    link = None
    if kind == "installment_receipt_reversal" or (kind == "installment_receipt" and record.reversed):
        ref = None
        if kind == "installment_receipt":
            link = ("فتح مستند العكس", lambda: _open_reversal(parent, session, party, party_id, identity))
    elif kind == "opening_balance":
        ref = (None if record.reversed or record.variant == "reversal" else
               Ref(f"{party}_opening_balance", shared_documents.opening_identity(
                   session.con, party, party_id, identity)))
    else:
        ref = Ref(kind, identity)
    wa_ref = ((kind, identity, party_id)
              if kind in ("sale_return", "purchase_return") or (kind == "installment_receipt" and not record.reversed)
              else None)
    printing.open_reviewed_document(parent, session, load, email_ref=ref, whatsapp_ref=wa_ref, link=link)


def _open_reversal(parent, session, party, party_id, payment_id):
    """Open the collection-reversal document of a reversed instalment receipt through the same path."""
    try:
        reversal_id = installment_view.payment_receipt(session.con, session.user, payment_id).reversal_id
        reversal = party_account.record(session.con, session.user, party, party_id,
                                        ("installment_receipt_reversal", reversal_id))
        open_record(parent, session, party, party_id, reversal)
    except (installment_view.ReceiptError, ValueError) as error:
        notice = getattr(parent, "notice", None)
        if notice is not None:
            notice.show_message(str(error))
