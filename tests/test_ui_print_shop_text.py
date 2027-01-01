"""Shop texts saved in the settings are printed as typed, even when they look like markup."""
import unittest

from tests.qt_app import get_app, require_qt

TEXTS = {
    "name": "إطارات <الأمانة> وأولاده",
    "activity": "بيع & تركيب <خصم>",
    "thanks": "شكرًا <3 لثقتكم",
    "policy": "الاستبدال خلال <14 يومًا بشرط إحضار الفاتورة",
    "address": "المنصورة <بجوار البنك> شارع & 5",
    "hours": "من 9 ص <الجمعة إجازة>",
}


@require_qt()
class ShopTextPrintTest(unittest.TestCase):
    def test_every_shop_text_survives_both_paper_shapes(self):
        from morv.infra.shop import Shop
        from morv.ui import print_doc
        from morv.ui.print_doc import SHAPES
        get_app()
        shop = Shop(name="محل", phone="01000000099", show_policy=True, show_hours=True, **{
            key: value for key, value in TEXTS.items() if key != "name"})
        shop.name = TEXTS["name"]
        doc = print_doc.sample_document()
        for key in ("a4", "r80"):
            printed = print_doc.render(shop, doc, SHAPES[key]).toPlainText()
            for field, value in TEXTS.items():
                with self.subTest(shape=key, field=field):
                    self.assertIn(value, printed)


if __name__ == "__main__":
    unittest.main()
