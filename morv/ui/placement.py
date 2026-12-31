"""Frozen map of which section owns each feature; CI pins it to the shell navigation."""

# The application's sections, in navigation order. A new feature belongs to the section whose
# page already owns its documents and is built inside that page or a modal it opens, never as a
# new top-level entry. Adding or removing a section is a structural change the owner must approve,
# so CI pins this tuple to the shell's NAV (tests/test_ui_placement.py).
SECTIONS = (
    "home", "sales", "purchases", "inventory",
    "customers", "suppliers", "installments", "treasury", "reports", "settings",
)

# Each section's owning page class. CI pins this to the shell's page builders, so moving a
# section to a different page, or renaming its owner, also needs the owner's approval.
SECTION_OWNER = {
    "home": "DashboardPage",
    "sales": "SalesWorkspace",
    "purchases": "PurchasesPage",
    "inventory": "InventoryPage",
    "customers": "CustomersPage",
    "suppliers": "SuppliersPage",
    "installments": "InstallmentsPage",
    "treasury": "TreasuryPage",
    "reports": "ReportsPage",
    "settings": "SettingsPage",
}


# Feature IDs use the owning domain, not the page on which someone wants a shortcut.
DOMAIN_OWNER = {
    "home": "home", "pos": "sales", "sale": "sales", "purchase": "purchases",
    "inventory": "inventory", "customer": "customers", "supplier": "suppliers",
    "installment": "installments", "treasury": "treasury", "report": "reports",
    "settings": "settings",
}

SLOTS = (
    "page_actions", "record_actions", "invoice_fields", "invoice_footer",
    "dialog_fields", "dialog_footer", "report_filters", "report_export", "settings_fields",
)

# Placement decisions for the current costing phases; no feature is implemented by this data.
FEATURE_SLOT = {
    "sale.preview": "record_actions",
    "customer.edit": "record_actions",
    "customer.toggle": "record_actions",
    "customer.receipt.create": "record_actions",
    "customer.deposit.create": "record_actions",
    "customer.statement.view": "record_actions",
    "supplier.edit": "record_actions",
    "supplier.toggle": "record_actions",
    "supplier.return.create": "record_actions",
    "supplier.return.history": "record_actions",
    "supplier.statement.view": "record_actions",
    "inventory.item.edit": "record_actions",
    "inventory.item.toggle": "record_actions",
    "inventory.adjust.create": "record_actions",
    "inventory.adjust.history": "record_actions",
    "installment.collect": "record_actions",
    **{f"purchase.request.{name}": "record_actions" for name in ("edit", "print")},
    "purchase.request.suggested": "page_actions",
    "home.search.open": "page_actions",
    **{f"purchase.rfq.{name}": "record_actions" for name in ("edit", "quote", "compare", "receive", "withdraw", "cancel", "history", "documents")},
    "purchase.rfq.prices": "page_actions",
    "purchase.offers.clear": "page_actions",
    "purchase.offers.compare": "page_actions",
    **{f"purchase.offers.{name}": "record_actions" for name in ("edit","history","withdraw","availability","awards","documents")},
    "purchase.acquisition_cost.create": "record_actions",
    "purchase.acquisition_cost.history": "record_actions",
    "purchase.preview": "record_actions",
    "purchase.return.create": "record_actions",
    "purchase.qty_correction.create": "record_actions",
    "purchase.qty_correction.reverse": "record_actions",
    "sale.return.create": "record_actions",
    "sale.qty_correction.create": "record_actions",
    "sale.qty_correction.reverse": "record_actions",
    "sale.warranty.search": "page_actions",
    "sale.warranty.record": "record_actions",
    "sale.quote.edit": "record_actions",
    **{f"sale.quote.storage.{name}": "record_actions" for name in ("trash", "archive", "active")},
    **{f"sale.quote.{name}": "record_actions" for name in ("document", "history", "sent", "accepted", "rejected", "cancelled")},
    "purchase.return.history": "record_actions",
    "supplier.email.documents": "record_actions",
    "supplier.payment.documents": "record_actions",
    "installment.email.documents": "record_actions",
    "installment.contract.print": "record_actions",
    "installment.bundle.print": "record_actions",
    "installment.original_schedule.print": "record_actions",
    "installment.receipts.history": "record_actions",
    "installment.statement.print": "record_actions",
    "sale.whatsapp.returns": "record_actions",
    "customer.whatsapp.history": "record_actions",
    "supplier.whatsapp.history": "record_actions",
    "installment.whatsapp.reminder": "record_actions",
    "purchase.tax.apply": "invoice_fields",
    "pos.tax.apply": "invoice_fields",
    "settings.tax.configure": "settings_fields",
    "settings.sales.configure": "settings_fields",
    "settings.inventory_valuation.configure": "settings_fields",
    "inventory.valuation.create": "page_actions",
    "inventory.valuation.create_for_item": "record_actions",
    "inventory.valuation.history": "page_actions",
    "inventory.valuation.reverse": "record_actions",
    "inventory.reconcile": "page_actions",
    "inventory.lot_price.set": "record_actions",
    "inventory.lot_dot.correct": "record_actions",
    "report.document.print": "page_actions",
    "report.document.share": "page_actions",
    "report.document.xlsx": "page_actions",
    "report.document.pdf": "page_actions",
    "report.inventory_aging.view": "report_filters",
    "report.inventory_valuation.view": "report_filters",
    "treasury.acquisition_cost.pay": "page_actions",
    "treasury.personal_claims.view": "page_actions",
    "treasury.supplier_payment.document": "record_actions",
    "treasury.internal_voucher.document": "record_actions",
    "treasury.expense.reclassify": "record_actions",
    "treasury.expense.reclassify.reverse": "record_actions",
    "inventory.defective.history": "page_actions",
    "inventory.defective.classify": "record_actions",
    "inventory.defective.impair": "record_actions",
    "inventory.defective.recover": "record_actions",
    "inventory.defective.repair": "record_actions",
    "inventory.defective.sell": "record_actions",
    "inventory.defective.supplier_return": "record_actions",
    "inventory.old_goods.sell": "record_actions",
    "inventory.old_goods.history": "page_actions",
    "pos.trade_in.receive": "invoice_fields",
    "sale.return.old_goods": "dialog_fields",
}

# ListPage subclasses, including the actual owners inside stacked and tabbed sections.
LIST_HOSTS = {
    ("purchase_requests_page", "PurchaseRequestsPage"): "purchases",
    ("rfq_page", "RfqPage"): "purchases",
    ("purchases_page", "PurchasesListPage"): "purchases",
    ("sales_page", "SalesPage"): "sales",
    ("sale_quotes_page", "SaleQuotesPage"): "sales",
    ("inventory_page", "ItemsPage"): "inventory",
    ("stock_pages", "LotsPage"): "inventory",
    ("stock_pages", "StockPage"): "inventory",
    ("defective_page", "DefectivePage"): "inventory",
    ("old_goods_page", "OldGoodsPage"): "inventory",
    ("customers_page", "CustomersPage"): "customers",
    ("suppliers_page", "SuppliersPage"): "suppliers",
    ("installments_page", "ContractsPage"): "installments",
    ("treasury_page", "TreasuryPage"): "treasury",
    ("reports_page", "ReportsPage"): "reports",
}

FEATURE_HOST = {
    "sale.preview": ("sales_page", "SalesPage"),
    "sale.warranty.search": ("sales_page", "SalesPage"),
    "sale.warranty.record": ("sales_page", "SalesPage"),
    "sale.qty_correction.create": ("sales_page", "SalesPage"),
    "sale.qty_correction.reverse": ("sales_page", "SalesPage"),
    "customer.edit": ("customers_page", "CustomersPage"),
    "customer.toggle": ("customers_page", "CustomersPage"),
    "customer.receipt.create": ("customers_page", "CustomersPage"),
    "customer.deposit.create": ("customers_page", "CustomersPage"),
    "customer.statement.view": ("customers_page", "CustomersPage"),
    "supplier.edit": ("suppliers_page", "SuppliersPage"),
    "supplier.toggle": ("suppliers_page", "SuppliersPage"),
    "supplier.return.create": ("suppliers_page", "SuppliersPage"),
    "supplier.return.history": ("suppliers_page", "SuppliersPage"),
    "supplier.statement.view": ("suppliers_page", "SuppliersPage"),
    "inventory.item.edit": ("inventory_page", "ItemsPage"),
    "inventory.item.toggle": ("inventory_page", "ItemsPage"),
    "inventory.adjust.create": ("stock_pages", "StockPage"),
    "inventory.adjust.history": ("stock_pages", "StockPage"),
    "installment.collect": ("installments_page", "ContractsPage"),
    **{f"purchase.request.{name}": ("purchase_requests_page", "PurchaseRequestsPage")
       for name in ("edit", "print", "suggested")},
    "purchase.preview": ("purchases_page", "PurchasesListPage"),
    "purchase.return.history": ("purchases_page", "PurchasesListPage"),
    "purchase.qty_correction.create": ("purchases_page", "PurchasesListPage"),
    "purchase.qty_correction.reverse": ("purchases_page", "PurchasesListPage"),
    "supplier.email.documents": ("suppliers_page", "SuppliersPage"),
    "supplier.payment.documents": ("suppliers_page", "SuppliersPage"),
    "installment.email.documents": ("installments_page", "ContractsPage"),
    "installment.contract.print": ("installments_page", "ContractsPage"),
    "installment.bundle.print": ("installments_page", "ContractsPage"),
    "installment.original_schedule.print": ("installments_page", "ContractsPage"),
    "installment.receipts.history": ("installments_page", "ContractsPage"),
    "installment.statement.print": ("installments_page", "ContractsPage"),
    "sale.quote.edit": ("sale_quotes_page", "SaleQuotesPage"),
    **{f"sale.quote.storage.{name}": ("sale_quotes_page", "SaleQuotesPage")
       for name in ("trash", "archive", "active")},
    **{f"sale.quote.{name}": ("sale_quotes_page", "SaleQuotesPage")
       for name in ("document", "history", "sent", "accepted", "rejected", "cancelled")},
    "purchase.acquisition_cost.create": ("purchases_page", "PurchasesListPage"),
    "purchase.acquisition_cost.history": ("purchases_page", "PurchasesListPage"),
    "inventory.valuation.create": ("stock_pages", "StockPage"),
    "inventory.valuation.create_for_item": ("stock_pages", "StockPage"),
    "inventory.valuation.history": ("stock_pages", "StockPage"),
    "inventory.lot_price.set": ("stock_pages", "LotsPage"),
    "inventory.lot_dot.correct": ("stock_pages", "LotsPage"),
    "treasury.personal_claims.view": ("treasury_page", "TreasuryPage"),
    "treasury.supplier_payment.document": ("treasury_page", "TreasuryPage"),
    "treasury.internal_voucher.document": ("treasury_page", "TreasuryPage"),
    "treasury.expense.reclassify": ("treasury_page", "TreasuryPage"),
    "treasury.expense.reclassify.reverse": ("treasury_page", "TreasuryPage"),
    "report.document.print": ("reports_page", "ReportsPage"),
    "report.document.share": ("reports_page", "ReportsPage"),
    "report.document.xlsx": ("reports_page", "ReportsPage"),
    "report.document.pdf": ("reports_page", "ReportsPage"),
    **{f"inventory.defective.{name}": ("defective_page", "DefectivePage")
       for name in ("history", "classify", "impair", "recover", "repair", "sell", "supplier_return")},
}


# Header actions of the invoice screens (not ListPages): feature -> the one form class allowed to host it.
FORM_ACTION_HOST = {
    "pos.draft.suspend": ("pos_page", "PosPage"), "pos.draft.list": ("pos_page", "PosPage"),
    "purchase.draft.suspend": ("purchases_page", "PurchaseForm"),
    "purchase.draft.list": ("purchases_page", "PurchaseForm"),
}


def validate_form_action(feature: str, module: str, page: str) -> None:
    if FORM_ACTION_HOST.get(feature) != (module, page):
        raise ValueError(f"Unapproved form action placement: {feature} at {module}.{page}")


def list_action_host(cls) -> tuple[str, str]:
    """Resolve an inherited action to the nearest registered ListPage owner."""
    for base in cls.__mro__:
        host = (base.__module__.rsplit(".", 1)[-1], base.__name__)
        if host in LIST_HOSTS:
            return host
    raise ValueError(f"Unapproved list host: {cls.__module__}.{cls.__name__}")


def validate_list_action(feature: str, module: str, page: str, slot: str) -> None:
    domain, _, _ = feature.partition(".")
    owner = DOMAIN_OWNER.get(domain)
    host = (module, page)
    if (owner is None or LIST_HOSTS.get(host) != owner
            or slot not in ("page_actions", "record_actions") or FEATURE_SLOT.get(feature) != slot
            or FEATURE_HOST.get(feature, host) != host):
        raise ValueError(f"Unapproved action placement: {feature} at {module}.{page}/{slot}")
