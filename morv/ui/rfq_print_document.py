"""Convert a reviewed supplier projection to the approved commercial document template."""
from dataclasses import replace

from morv.core.money import fmt
from morv.infra.reports import MONEY
from morv.ui import print_doc


def identity(branding):
    return replace(branding, paper="a4", show_policy=False)


def document(table):
    # The reviewed projection is the only source; never compute hypothetical offer totals.
    layouts = {
        "email_supplier_offer": ("تأكيد بيانات العرض", "تأكيد بيانات عرض ", (36, 12, 17, 20, 15)),
        "email_award": ("بيان الاعتماد", "بيان اعتماد مورد ", (30, 10, 10, 10, 10, 10, 20)),
    }
    if table.key not in layouts:
        raise ValueError("نوع مستند المورد غير مدعوم")
    title, prefix, widths = layouts[table.key]
    if not table.title.startswith(prefix) or len(table.headers) != len(widths):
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
    return print_doc.Document(title, table.title.removeprefix(prefix), "", grid=grid,
                              intro=table.subtitle, contact_in_header=True)
