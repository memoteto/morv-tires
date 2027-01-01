"""Capture, restore and resume review of the point-of-sale invoice for suspended drafts."""
from PySide6.QtCore import QSignalBlocker

from morv.core import item_kinds
from morv.core import old_goods as old_rules
from morv.core.money import MoneyError, allocate, fmt, parse_money
from morv.core.text import ltr
from morv.infra import customer_receipts, customers, items, lot_prices, sales, settings, users
from morv.ui import warranty_dialogs
from morv.ui.draft_ui import (DraftHooks, SCHEMA, as_flag, as_list, as_map, as_text, as_whole, checked_payload,
                              flag_row, need, optional)
from morv.ui.notifications import route_message
from morv.ui.sales_presentation import TIER_LABELS

MAX_ROWS = 300
WARRANTY_KEYS = ("serial", "start", "end", "terms", "source")
ID_LIMIT = 2**62


def money_text(cents: int) -> str:
    return f"{cents // 100}.{cents % 100:02d}"


def _old_row(row) -> dict:
    return {"category": row.category, "description": row.description.text(), "qty": row.qty.text(),
            "unit": row.unit_value.text()}


def capture(page) -> dict:
    customer = page._customer
    return {
        "schema": SCHEMA, "kind": "sale", "request_key": page._request_key, "tier": page.tier,
        "customer": {"id": customer[0], "name": customer[1], "mobile": customer[2] or "",
                     "pending": page.customer.text().strip() if page.customer.pending else ""},
        "rows": [{"item_id": r["item_id"], "kind": r["kind"], "name": r["name"], "qty": r["qty_spin"].value(),
                  "price": r["price_edit"].text(), "auto_price": r["auto_price"], "disc": r["disc_edit"].text(),
                  "lot": r["lot"], "lot_id": r["lot_id"], "reason": r["reason"], "dot": r.get("dot_shown"),
                  "warranty": [dict(e) for e in r.get("warranty", [])]} for r in page._rows],
        "invoice_discount": page.invoice_disc.text(),
        "tax": {"enabled": page._tax_enabled, "inclusive": page.tax_inclusive.isChecked(),
                "rate": settings.get(page.session.con, "tax.rate", "")},
        "notes": page.note.text(), "odometer": page.odometer.text(), "plate": page.plate.text(),
        "details_open": page.extra_toggle.isChecked(),
        "payment": {"first": page.pay1_method.currentData(), "second": page.pay2_method.currentData(),
                    "split": page.split_btn.isChecked(), "amount1": page.pay1_amount.text(),
                    "amount2": page.pay2_amount.text(), "ref1": page.pay1_ref.text(), "ref2": page.pay2_ref.text(),
                    "received": page.pay1_received.text()},
        "old": {"rows": [_old_row(row) for row in page.old_rows]},
    }


def _parse_row(raw) -> dict:
    raw = as_map(raw)
    kind = as_text(raw.get("kind"), 30)
    need(kind in item_kinds.BY_KEY)
    entries = []
    for entry in as_list(raw.get("warranty"), 100):
        entry = as_map(entry)
        clean = {key: as_text(entry.get(key, ""), 300) for key in WARRANTY_KEYS if key in entry}
        need({"serial", "start", "end"} <= set(clean))
        if entry.get("replaces_id") is not None:
            clean["replaces_id"] = as_whole(entry["replaces_id"], 1, ID_LIMIT)
        entries.append(clean)
    return {"item_id": as_whole(raw.get("item_id"), 1, ID_LIMIT), "kind": kind, "name": as_text(raw.get("name")),
            "qty": as_whole(raw.get("qty"), 1, 100000), "price": as_text(raw.get("price"), 30),
            "auto_price": as_text(raw.get("auto_price"), 30), "disc": as_text(raw.get("disc"), 30),
            "lot": optional(as_whole, raw.get("lot"), 1, ID_LIMIT),
            "lot_id": optional(as_whole, raw.get("lot_id"), 1, ID_LIMIT),
            "reason": optional(as_text, raw.get("reason"), 300), "dot": optional(as_text, raw.get("dot"), 4),
            "warranty": entries}


def _parse_old(raw) -> dict:
    raw = as_map(raw)
    category = as_text(raw.get("category"), 20) or "battery"
    need(category in old_rules.CATEGORIES)
    return {"category": category, "description": as_text(raw.get("description"), 120),
            "qty": as_text(raw.get("qty"), 10), "unit": as_text(raw.get("unit"), 30)}


def _pieces_by_value(qty: int, value: int) -> list[tuple[int, int]]:
    """(unit value, pieces) pairs: exact count and total, rounding spread by the central allocator."""
    shares = allocate([1] * qty, value)
    return [(unit, shares.count(unit)) for unit in sorted(set(shares), reverse=True)]


def _legacy_old(old: dict) -> list:
    """Drafts saved before old goods became table rows: dialog lines plus the two fixed rows, now all rows."""
    rows = []
    for raw in as_list(old.get("items"), old_rules.MAX_LINES):
        raw = as_map(raw)
        category, qty, value = as_text(raw.get("category"), 20), as_whole(raw.get("qty"), 1, 1000), \
            as_whole(raw.get("value"), 0, 10**12)
        need(category in old_rules.CATEGORIES)
        description = as_text(raw.get("description"), 120)
        for unit, pieces in _pieces_by_value(qty, value):
            rows.append({"category": category, "description": description, "qty": str(pieces),
                         "unit": money_text(unit)})
    for category in ("battery", "tire"):
        saved = _parse_old({**as_map(old.get(category)), "category": category})
        if saved["description"].strip() or saved["unit"].strip() or saved["qty"].strip() not in ("", "1"):
            rows.append(saved)
    return rows


def parse(payload) -> dict:
    """Validate the whole payload before any widget is touched; a bad draft raises and changes nothing."""
    payload = checked_payload(payload, "sale")
    customer, tax, pay, old = (as_map(payload.get(k)) for k in ("customer", "tax", "payment", "old"))
    old_rows = ([_parse_old(r) for r in as_list(old.get("rows"), old_rules.MAX_LINES)] if "rows" in old
                else _legacy_old(old))
    need(len(old_rows) <= old_rules.MAX_LINES)
    tier = as_text(payload.get("tier"), 20)
    need(tier in TIER_LABELS)
    return {
        "request_key": payload["request_key"], "tier": tier,
        "customer": {"id": optional(as_whole, customer.get("id"), 1, ID_LIMIT), "name": as_text(customer.get("name")),
                     "mobile": as_text(customer.get("mobile"), 40), "pending": as_text(customer.get("pending"))},
        "rows": [_parse_row(r) for r in as_list(payload.get("rows"), MAX_ROWS)],
        "invoice_discount": as_text(payload.get("invoice_discount"), 30),
        "tax": {"enabled": as_flag(tax.get("enabled")), "inclusive": as_flag(tax.get("inclusive")),
                "rate": as_text(tax.get("rate"), 20)},
        "notes": as_text(payload.get("notes"), 1000), "odometer": as_text(payload.get("odometer"), 30),
        "plate": as_text(payload.get("plate"), 60), "details_open": as_flag(payload.get("details_open")),
        "payment": {"first": optional(as_text, pay.get("first"), 20),
                    "second": optional(as_text, pay.get("second"), 20),
                    "split": as_flag(pay.get("split")), "amount1": as_text(pay.get("amount1"), 30),
                    "amount2": as_text(pay.get("amount2"), 30), "ref1": as_text(pay.get("ref1"), 100),
                    "ref2": as_text(pay.get("ref2"), 100), "received": as_text(pay.get("received"), 30)},
        "old": {"rows": old_rows},
    }


def has_content(page) -> bool:
    return bool(page._rows or page._has_old_goods() or page._customer[0] is not None or page.customer.pending
                or any(w.text().strip() for w in (page.note, page.plate, page.odometer, page.invoice_disc,
                                                  page.pay1_received, page.pay1_amount, page.pay2_amount,
                                                  page.pay1_ref, page.pay2_ref)))


def title(page) -> str:
    name = page._customer[1] if page._customer[0] is not None else "عميل نقدي"
    parts = [name, f"{ltr(str(len(page._rows)))} {'صنف' if len(page._rows) == 1 else 'أصناف'}"]
    total = page._total_or_zero()
    if total > 0:
        parts.append(f"{ltr(fmt(total))} ج.م")
    return " · ".join(parts)


def _cents(text: str) -> int | None:
    try:
        return parse_money(text)
    except MoneyError:
        return None


def _shown(text: str) -> str:
    cents = _cents(text)
    return ltr(fmt(cents)) if cents is not None else ltr(text)


def _restore_customer(page, state: dict, notes: list) -> None:
    saved = state["customer"]
    if saved["id"] is not None:
        row = customers.get_search_row(page.session.con, saved["id"])
        if row is None:
            row = (saved["id"], saved["name"], saved["mobile"], "retail", "individual", "", 0)
            notes.append(f"العميل «{saved['name']}» لم يعد موجودًا؛ سيرفض الاعتماد حتى تختار عميلًا آخر.")
        elif not row[6]:
            notes.append(f"العميل «{row[1]}» موقوف الآن.")
        page._customer = row
        page.customer.commit_text(row[1])
    page._on_customer_changed()
    if saved["pending"]:
        with QSignalBlocker(page.customer):
            page.customer.setText(saved["pending"])
        page.customer.pending = True


def _restore_tier(page, state: dict, notes: list) -> None:
    saved = state["tier"]
    if page.tier_combo.isEnabled():
        page._set_tier(saved)
    if page.tier != saved:
        notes.append(f"فئة السعر المحفوظة «{TIER_LABELS[saved]}» لا تنطبق الآن؛ الفئة الحالية «{TIER_LABELS[page.tier]}».")


def _restore_methods(page, state: dict, notes: list) -> None:
    pay, options = state["payment"], page._sales_options
    first, second, split = pay["first"], pay["second"], pay["split"]
    if first not in options.payment_methods:
        notes.append("وسيلة الدفع المحفوظة لم تعد مفعّلة؛ اختر وسيلة دفع من جديد وراجع المبالغ.")
        first = options.payment_methods[0]
    if split and (not options.can_split or first == "installment"):
        notes.append("تقسيم الدفع غير متاح الآن؛ أُلغي التقسيم، راجع المبالغ.")
        split = False
    if split and second not in options.payment_methods:
        notes.append("وسيلة الدفع الثانية لم تعد مفعّلة؛ اختر وسيلة أخرى.")
        second = None
    page.split_btn.setChecked(split)
    for combo, method in ((page.pay1_method, first), (page.pay2_method, second if split else None)):
        combo.blockSignals(True)
        combo.setCurrentIndex(max(combo.findData(method), 0))
        combo.blockSignals(False)
    page._previous_methods = (first, second if split else None)
    page._on_method_changed()


def _restore_rows(page, state: dict, notes: list) -> None:
    groups, free_before = {}, {}
    for saved in state["rows"]:
        row = page._add_row(saved["item_id"], saved["kind"], saved["name"], qty=saved["qty"], settle=False)
        row["price_edit"].setText(saved["price"])
        row["disc_edit"].setText(saved["disc"])
        row["auto_price"] = saved["auto_price"]
        row["lot"], row["lot_id"], row["reason"] = saved["lot"], saved["lot_id"], saved["reason"]
        if saved["warranty"]:
            page.set_row_warranty(row, saved["warranty"])
        groups.setdefault(saved["item_id"], []).append(saved)
        free_before.setdefault(saved["item_id"], {lot[0]: lot[4] for lot in page._lots_for(saved["item_id"])})
    for item_id, group in groups.items():
        _review_item(page, item_id, group, free_before[item_id], notes)
    for item_id in groups:
        page._settle(item_id, refresh=False)
    page._renumber()
    page._on_row_changed()
    for item_id, group in groups.items():
        _review_after_settle(page, item_id, group, notes)


def _review_item(page, item_id: int, group: list, free: dict, notes: list) -> None:
    name = group[0]["name"]
    rows = [r for r in page._rows if r["item_id"] == item_id]
    try:
        item = items.get(page.session.con, item_id)
    except items.ItemError:
        text = f"الصنف «{name}» لم يعد موجودًا؛ سيرفض الاعتماد حتى تحذف الصنف."
    else:
        text = "" if item.active else f"الصنف «{name}» موقوف الآن؛ سيرفض الاعتماد حتى تحذف الصنف."
    if text:
        notes.append(text)
        for row in rows:
            flag_row(row, text)
        return
    if group[0]["kind"] not in item_kinds.STOCKED:
        return
    for saved, row in zip(group, rows, strict=False):
        if saved["lot_id"] is not None and free.get(saved["lot_id"], 0) <= 0:
            text = f"الدفعة التي اخترتها للصنف «{name}» لم تعد متاحة؛ سيُصرف من الأقدم تصنيعًا."
            notes.append(text)
            flag_row(row, text)
    wanted, held = sum(s["qty"] for s in group), sum(free.values())
    if wanted > held:
        text = (f"رصيد الصنف «{name}» الآن {ltr(str(held))} وهو أقل من الكمية المطلوبة {ltr(str(wanted))}؛ "
                "سيرفض الاعتماد حتى تخفّض الكمية.")
        notes.append(text)
        for row in rows:
            flag_row(row, text)


def _review_after_settle(page, item_id: int, group: list, notes: list) -> None:
    con = page.session.con
    now = [r for r in page._rows if r["item_id"] == item_id]
    name = group[0]["name"]
    for saved, row in zip(group, now, strict=False):
        was_auto = saved["price"] == saved["auto_price"]
        current = row["price_edit"].text()
        if was_auto and current != saved["price"]:
            text = f"سعر الصنف «{name}» تغيّر من {_shown(saved['price'])} إلى {_shown(current)}؛ طُبّق السعر الحالي."
        elif not was_auto:
            cents = lot_prices.tier_price(con, item_id, row["lot"], page.tier)
            if cents <= 0 or money_text(cents) == saved["auto_price"]:
                continue
            text = (f"سعر قائمة الصنف «{name}» تغيّر من {_shown(saved['auto_price'])} إلى {ltr(fmt(cents))}؛ "
                    f"سعرك المكتوب {_shown(saved['price'])} محفوظ كما أدخلته.")
        else:
            continue
        notes.append(text)
        flag_row(row, text)
    for saved, row in zip(group, now, strict=False):
        if saved["dot"] and saved["lot"] == row["lot"] and row.get("dot_shown") not in (None, saved["dot"]):
            text = (f"رمز DOT للدفعة المختارة لـ«{name}» صُحّح من {ltr(saved['dot'])} إلى {ltr(row['dot_shown'])}؛ "
                    "راجع الصنف قبل الاعتماد.")
            notes.append(text)
            flag_row(row, text)
    if len(now) != len(group) or [r["lot"] for r in now] != [s["lot"] for s in group]:
        covered = (f"الدفعة التي اخترتها للصنف «{name}»", f"رصيد الصنف «{name}»")
        if not any(n.startswith(covered) for n in notes):
            text = f"تغيّر توزيع دفعات الصنف «{name}» حسب الرصيد الحالي."
            notes.append(text)
            for row in now:
                flag_row(row, text)


def _restore_old_goods(page, state: dict) -> None:
    page._sync_trade_in_right()
    for row in page.old_rows:
        page._drop_old_row(row)
    for saved in state["old"]["rows"]:
        # A saved row is restored even when the right was revoked since: the review note says the post will refuse
        allowed, page._can_trade_in = page._can_trade_in, True
        try:
            row = page.add_old_row(saved["category"], focus=False)
        finally:
            page._can_trade_in = allowed
        if row is not None:
            row.description.setText(saved["description"])
            row.qty.setText(saved["qty"])
            row.unit_value.setText(saved["unit"])
    page._place_old_goods_rows()


def _review_rights(page, notes: list) -> None:
    con, user = page.session.con, page.session.user
    discount = page._line_discount_minor() + (_cents(page.invoice_disc.text() or "0") or 0)
    if discount:
        cap = users.permission_limit(con, user, "sales.discount")
        if not page.session.can("sales.discount"):
            notes.append("لا تملك الآن صلاحية منح خصم؛ سيرفض الاعتماد الخصم المحفوظ.")
        elif cap is not None and discount * 100 > cap * page.subtotal_minor():
            notes.append(f"الخصم المحفوظ يتجاوز حدك الحالي ({ltr(str(cap))}%)؛ سيرفض الاعتماد.")
    if not page.session.can("sales.price_override"):
        for row in page._rows:
            allowed = lot_prices.allowed_prices(con, row["item_id"], (row["lot"],) if row["lot"] is not None else ())
            if allowed is not None and _cents(row["price_edit"].text()) not in allowed:
                text = f"لا تملك الآن صلاحية تعديل السعر؛ سيرفض الاعتماد سعر «{row['name']}» المكتوب."
                notes.append(text)
                flag_row(row, text)
    if page._has_old_goods() and not page._read_trade_in_right():
        notes.append("لا تملك الآن صلاحية تقييم القديم أو حدّها لا يكفي؛ سيرفض الاعتماد القديم المحفوظ.")


def _review_tax(page, state: dict, notes: list) -> None:
    saved = state["tax"]
    if saved["enabled"] != page._tax_enabled:
        notes.append("تغيّر إعداد ضريبة القيمة المضافة منذ التعليق؛ راجع الإجمالي والضريبة قبل الاعتماد.")
    elif page._tax_enabled and saved["rate"] != settings.get(page.session.con, "tax.rate", ""):
        notes.append("تغيّرت نسبة الضريبة منذ التعليق؛ راجع الإجمالي والضريبة قبل الاعتماد.")


def _review_credit(page, notes: list) -> None:
    methods = {m for m in page._selected_methods() if m}
    if page._has_old_goods() and {"credit", "installment"} & methods:
        notes.append("الآجل والتقسيط لا يُجمعان مع القديم المستلم؛ سيرفض الاعتماد.")
    if not {"credit", "installment"} & methods:
        return
    con, cid = page.session.con, page._customer[0]
    if cid is None:
        notes.append("البيع الآجل يحتاج عميلًا مسجلًا.")
        return
    try:
        customer = customers.get(con, cid)
        amount = sum(a for m, a in page._payment_parts(page.total_minor()) if m in ("credit", "installment"))
    except Exception:                                          # noqa: BLE001 - missing party or unfinished payment
        return
    room = customer_receipts.credit_capacity(con, cid, customer.credit_limit)
    debt = customer_receipts.credit_exposure(con, cid)
    if room <= 0 or debt + amount > room:
        notes.append(f"يتجاوز الآجل حد ائتمان العميل الحالي (المتاح {ltr(fmt(max(0, room - debt)))} ج.م)؛ "
                     "سيرفض الاعتماد.")


def _review_warranties(page, notes: list) -> None:
    usable = {i for i, _label in warranty_dialogs.replace_choices(page.session.con, page._customer[0])}
    for row in page._rows:
        if any(e.get("replaces_id") is not None and e["replaces_id"] not in usable for e in row["warranty"]):
            text = f"ضمان الاستبدال المسجّل على «{row['name']}» لم يعد متاحًا؛ راجع زر الضمان."
            notes.append(text)
            flag_row(row, text)


def _review_below_cost(page, notes: list) -> None:
    """Flag lines the engine would refuse as below cost; prices stay, cost shows to its viewers only."""
    lines, error = page._validate_lines()
    if error or not page._rows:
        return
    try:
        found = sales.below_cost_lines(
            page.session.con, page.session.user, lines, _cents(page.invoice_disc.text() or "0") or 0,
            prices_tax_inclusive=page.tax_inclusive.isChecked() if page._tax_enabled else None)
    except sales.SaleError:
        return
    for hit in found:
        row = page._rows[hit.line_no - 1]
        if page.session.can_see_cost():
            text = (f"صافي بيع «{row['name']}» {ltr(fmt(hit.revenue))} أقل من تكلفته الحالية {ltr(fmt(hit.cost))}؛ "
                    "سيرفض الاعتماد حتى ترفع السعر أو يعتمده من يملك صلاحية البيع بأقل من التكلفة.")
        else:
            text = (f"سعر «{row['name']}» أقل من الحد المسموح الآن؛ سيرفض الاعتماد حتى ترفع السعر "
                    "أو يعتمده من يملك صلاحية البيع بأقل من التكلفة.")
        notes.append(text)
        flag_row(row, text)


def restore(page, payload: dict) -> list:
    """Rebuild the invoice from a draft and return, in Arabic, what differs from the day it was suspended."""
    state = parse(payload)
    notes: list = []
    page._reset_after_post()
    page._refresh_total()
    page._request_key = state["request_key"]
    _restore_customer(page, state, notes)
    _restore_tier(page, state, notes)
    _restore_methods(page, state, notes)
    _restore_rows(page, state, notes)
    _restore_old_goods(page, state)
    pay = state["payment"]
    for widget, key in ((page.pay1_amount, "amount1"), (page.pay2_amount, "amount2"), (page.pay1_ref, "ref1"),
                        (page.pay2_ref, "ref2"), (page.pay1_received, "received")):
        widget.setText(pay[key])
    page.invoice_disc.setText(state["invoice_discount"])
    if page._tax_enabled:
        page.tax_inclusive.setChecked(state["tax"]["inclusive"])
    for widget, key in ((page.note, "notes"), (page.odometer, "odometer"), (page.plate, "plate")):
        widget.setText(state[key])
    page.party_tabs.show_details(state["details_open"])
    page._refresh_total()
    _review_tax(page, state, notes)
    _review_rights(page, notes)
    _review_below_cost(page, notes)
    _review_credit(page, notes)
    _review_warranties(page, notes)
    return notes


def hooks(page) -> DraftHooks:
    def clear(message: str):
        page._reset_after_post()
        route_message(page.notice, message, "success")
        return page.drafts

    return DraftHooks(capture=lambda: capture(page), validate=parse, restore=lambda payload: restore(page, payload),
                      has_content=lambda: has_content(page), clear=clear, title=lambda: title(page),
                      busy=lambda: page._busy, say=lambda text, level: route_message(page.notice, text, level))
