"""Capture, restore and resume review of the purchase invoice form for suspended drafts."""
from datetime import date

from PySide6.QtCore import QSignalBlocker

from morv.core import item_kinds
from morv.core.money import fmt
from morv.core.text import ltr
from morv.infra import items, settings, suppliers
from morv.infra.purchasing import FREIGHT_BASES
from morv.ui.draft_ui import (DraftHooks, SCHEMA, as_flag, as_list, as_map, as_text, as_whole, checked_payload,
                              flag_row, need, optional)
from morv.ui.notifications import route_message
from morv.ui.purchase_vat import VAT_MODES

MAX_ROWS = 300
ID_LIMIT = 2**62


def capture(form) -> dict:
    return {
        "schema": SCHEMA, "kind": "purchase", "request_key": form._request_key,
        "supplier": {"id": form._supplier_id, "name": form._supplier_name, "mobile": form._supplier_mobile,
                     "pending": form.sup_search.text().strip() if form.sup_search.pending else ""},
        "supplier_invoice_no": form.inv_no.text(), "invoice_date": form.inv_date.text(),
        "received_date": form._received_date, "notes": form.notes.text(), "details_open": form.extra_toggle.isChecked(),
        "rows": [{"item_id": r["item_id"], "kind": r["kind"], "name": r["name"], "qty": r["qty_spin"].value(),
                  "cost": r["cost_edit"].text(), "dot": r["dot_edit"].text(), "disc": r["disc_edit"].text(),
                  "disc_percent": r["disc_unit_btn"].isChecked(), "freight": r["freight_edit"].text(),
                  "vat_override": list(r["vat_override"]) if "vat_override" in r else None} for r in form._rows],
        "invoice_discount": form.disc_edit.text(), "invoice_discount_percent": form.disc_unit_btn.isChecked(),
        "freight": form.ship.text(), "freight_basis": form.freight_basis.currentData(),
        "paid": form.paid.text(), "pay_method": form.pay_method.currentData(),
        "vat": {"enabled": form._vat_enabled, "mode": form._vat_mode, "freight": form._vat_freight,
                "rate": settings.get(form.session.con, "tax.rate", "")},
    }


def _parse_row(raw) -> dict:
    raw = as_map(raw)
    kind = as_text(raw.get("kind"), 30)
    need(kind in item_kinds.BY_KEY)
    override = raw.get("vat_override")
    if override is not None:
        override = as_list(override, 2)
        need(len(override) == 2 and type(override[0]) in (int, type(None)) and type(override[1]) in (bool, type(None)))
        override = tuple(override)
    return {"item_id": as_whole(raw.get("item_id"), 1, ID_LIMIT), "kind": kind, "name": as_text(raw.get("name")),
            "qty": as_whole(raw.get("qty"), 1, 100000), "cost": as_text(raw.get("cost"), 30),
            "dot": as_text(raw.get("dot"), 10), "disc": as_text(raw.get("disc"), 30),
            "disc_percent": as_flag(raw.get("disc_percent")), "freight": as_text(raw.get("freight"), 30),
            "vat_override": override}


def _iso(value) -> str:
    text = as_text(value, 10)
    try:
        date.fromisoformat(text)
    except ValueError:
        need(False)
    return text


def parse(payload) -> dict:
    """Validate the whole payload before any widget is touched; a bad draft raises and changes nothing."""
    payload = checked_payload(payload, "purchase")
    supplier, vat = as_map(payload.get("supplier")), as_map(payload.get("vat"))
    basis = payload.get("freight_basis")
    need(basis in FREIGHT_BASES)
    mode = as_text(vat.get("mode"), 20)
    need(mode in VAT_MODES)
    return {
        "request_key": payload["request_key"],
        "supplier": {"id": optional(as_whole, supplier.get("id"), 1, ID_LIMIT), "name": as_text(supplier.get("name")),
                     "mobile": as_text(supplier.get("mobile"), 40), "pending": as_text(supplier.get("pending"))},
        "supplier_invoice_no": as_text(payload.get("supplier_invoice_no"), 100),
        "invoice_date": _iso(payload.get("invoice_date")), "received_date": _iso(payload.get("received_date")),
        "notes": as_text(payload.get("notes"), 1000), "details_open": as_flag(payload.get("details_open")),
        "rows": [_parse_row(r) for r in as_list(payload.get("rows"), MAX_ROWS)],
        "invoice_discount": as_text(payload.get("invoice_discount"), 30),
        "invoice_discount_percent": as_flag(payload.get("invoice_discount_percent")),
        "freight": as_text(payload.get("freight"), 30), "freight_basis": basis,
        "paid": as_text(payload.get("paid"), 30), "pay_method": optional(as_text, payload.get("pay_method"), 20),
        "vat": {"enabled": as_flag(vat.get("enabled")), "mode": mode, "freight": as_flag(vat.get("freight")),
                "rate": as_text(vat.get("rate"), 20)},
    }


def has_content(form) -> bool:
    return bool(form._rows or form._supplier_id is not None or form.sup_search.text().strip()
                or any(w.text().strip() for w in (form.inv_no, form.notes, form.ship, form.paid, form.disc_edit)))


def title(form) -> str:
    parts = [form._supplier_name or "بلا مورد", f"{ltr(str(len(form._rows)))} {'صنف' if len(form._rows) == 1 else 'أصناف'}"]
    if form._preview_payable:
        parts.append(f"{ltr(fmt(form._preview_payable))} ج.م")
    return " · ".join(parts)


def _restore_supplier(form, state: dict, notes: list) -> None:
    saved = state["supplier"]
    if saved["id"] is not None:
        try:
            supplier = suppliers.get(form.session.con, saved["id"])
        except suppliers.SupplierError:
            form._supplier_id, form._supplier_name, form._supplier_mobile = saved["id"], saved["name"], saved["mobile"]
            form.sup_search.commit_text(saved["name"])
            notes.append(f"المورد «{saved['name']}» لم يعد موجودًا؛ سيرفض الاعتماد حتى تختار موردًا آخر.")
        else:
            form._pick_supplier(saved["id"], supplier.name, supplier.mobile)
            if not supplier.active:
                notes.append(f"المورد «{supplier.name}» موقوف الآن.")
    if saved["pending"]:
        with QSignalBlocker(form.sup_search):
            form.sup_search.setText(saved["pending"])
        form.sup_search.pending = True


def _restore_rows(form, state: dict, notes: list) -> None:
    con = form.session.con
    for saved in state["rows"]:
        form._add_row(saved["item_id"], saved["kind"], saved["name"])
        row = form._rows[-1]
        row["qty_spin"].setValue(saved["qty"])
        row["cost_edit"].setText(saved["cost"])
        row["dot_edit"].setText(saved["dot"])
        row["disc_unit_btn"].setChecked(saved["disc_percent"])
        row["disc_edit"].setText(saved["disc"])
        row["freight_edit"].setText(saved["freight"])
        if saved["vat_override"] is not None:
            row["vat_override"] = saved["vat_override"]
        try:
            item = items.get(con, saved["item_id"])
        except items.ItemError:
            text = f"الصنف «{saved['name']}» لم يعد موجودًا؛ سيرفض الاعتماد حتى تحذف الصنف."
        else:
            text = "" if item.active else f"الصنف «{saved['name']}» موقوف الآن؛ سيرفض الاعتماد حتى تحذف الصنف."
        if text:
            notes.append(text)
            flag_row(row, text)


def _restore_vat(form, state: dict, notes: list) -> None:
    saved = state["vat"]
    if saved["enabled"] != form._vat_enabled:
        notes.append("تغيّر إعداد ضريبة القيمة المضافة منذ التعليق؛ راجع معاملة الضريبة قبل الاعتماد." if
                     form._vat_enabled else "عُطّلت الضريبة منذ التعليق؛ أُهملت إعدادات الضريبة المحفوظة.")
        return
    if not form._vat_enabled:
        return
    if saved["rate"] != settings.get(form.session.con, "tax.rate", ""):
        notes.append("تغيّرت نسبة الضريبة منذ التعليق؛ راجع الضريبة قبل الاعتماد.")
    if form._supplier_id is not None and saved["mode"] != form._vat_mode:
        notes.append(f"معاملة ضريبة المورد الحالية ({VAT_MODES[form._vat_mode]}) تختلف عن المحفوظة "
                     f"({VAT_MODES[saved['mode']]}) وقد استُرجعت المحفوظة؛ راجعها.")
    form._set_vat_mode(saved["mode"])
    form._vat_freight = saved["freight"] and form._has_positive_freight()
    form._refresh_vat_costs()


def _restore_payment(form, state: dict, notes: list) -> None:
    if not form.paid.isEnabled():
        if state["paid"].strip():
            notes.append("لا تملك الآن صلاحية الدفع عند الشراء؛ أُهمل المبلغ المدفوع المحفوظ.")
        return
    form.paid.setText(state["paid"])
    code = state["pay_method"]
    index = form.pay_method.findData(code)
    if index >= 0:
        form.pay_method.setCurrentIndex(index)
    elif code is not None:
        notes.append("حساب الدفع المحفوظ لم يعد متاحًا؛ اختر الحساب من جديد.")


def restore(form, payload: dict) -> list:
    """Fill a new empty purchase form from a draft and return the Arabic notes on what changed."""
    state = parse(payload)
    notes: list = []
    form.restamp_received()
    form._request_key = state["request_key"]
    form.ship.setText(state["freight"])
    form.freight_basis.setCurrentIndex(max(form.freight_basis.findData(state["freight_basis"]), 0))
    _restore_supplier(form, state, notes)
    _restore_rows(form, state, notes)
    _restore_vat(form, state, notes)
    form.inv_no.setText(state["supplier_invoice_no"])
    form.inv_date.setText(state["invoice_date"])
    form.notes.setText(state["notes"])
    form.disc_unit_btn.setChecked(state["invoice_discount_percent"])
    form.disc_edit.setText(state["invoice_discount"])
    _restore_payment(form, state, notes)
    form.party_tabs.show_details(state["details_open"])
    if state["received_date"] != form._received_date:
        notes.append(f"تاريخ الاستلام صار اليوم ({ltr(form._received_date)}) بدل {ltr(state['received_date'])}.")
        form.recv_date.setToolTip(f"تاريخ الاستلام اليوم؛ كان {ltr(state['received_date'])} عند تعليق المسودة")
    form._on_row_changed()
    return notes


def hooks(form) -> DraftHooks:
    def clear(message: str):
        return form.stack.fresh_form(message)

    return DraftHooks(capture=lambda: capture(form), validate=parse, restore=lambda payload: restore(form, payload),
                      has_content=lambda: has_content(form), clear=clear, title=lambda: title(form),
                      busy=lambda: form._busy, say=lambda text, level: route_message(form.notice, text, level))

