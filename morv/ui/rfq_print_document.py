"""Convert a reviewed supplier projection to the approved commercial document template."""
from dataclasses import replace

from morv.core.money import fmt
from morv.infra.reports import MONEY
from morv.infra.rfq_documents import SupplierDocument
from morv.ui import print_doc


def identity(branding):
    return replace(branding, paper="a4", show_policy=False)


def document(table):
    # All fields come from the same reviewed, supplier-only data projection.
    layouts = {
        "email_supplier_offer": ("تأكيد بيانات العرض", "تأكيد بيانات عرض ", (30, 10, 12, 17, 12, 19)),
        "email_award": ("بيان الاعتماد", "بيان اعتماد مورد ", (30, 10, 10, 10, 10, 10, 20)),
    }
    if not isinstance(table, SupplierDocument) or table.key not in layouts:
        raise ValueError("نوع مستند المورد غير مدعوم")
    title, prefix, widths = layouts[table.key]
    if not table.title.startswith(prefix) or len(table.headers) != len(widths) or not table.document_date:
        raise ValueError("بيانات مستند المورد غير صالحة")
    rows = []
    for kind, cells in table.rows:
        if kind != "line":
            raise ValueError("صف مستند المورد غير صالح")
        rows.append(tuple(
            ("غير مقدم" if col == MONEY else "غير محدد") if value is None or value == ""
            else fmt(value) if col == MONEY and type(value) is int else str(value)
            for col, value in zip(table.kinds, cells, strict=True)))
    grid = print_doc.DocumentGrid(table.headers, widths, tuple(rows))
    return print_doc.Document(title, table.title.removeprefix(prefix), table.document_date,
                              info=list(table.info), grid=grid, totals=list(table.totals),
                              payment_details=list(table.payment_details), note=table.subtitle,
                              contact_in_header=True)
