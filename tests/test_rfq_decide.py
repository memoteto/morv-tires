"""Pure decision tests for the supplier-offer comparison that need no Qt or database."""
import unittest
from types import SimpleNamespace

from morv.core.rfq_decide import decide


def _run(operation, wanted, advisory):
    data = SimpleNamespace(needs=[], offers=[], today=None)
    return decide(data, operation=operation, picks={}, wanted=wanted, selection=(), advisory=advisory,
                  price=None, cancelled=lambda: False)


class DecideTest(unittest.TestCase):
    def test_no_wanted_quantities_gives_entry_note(self):
        ranking, plan, note, method, cells, eligible, found = _run('manual', False, False)
        self.assertIsNone(plan)
        self.assertIsNone(found)
        self.assertEqual(method, 'manual')
        self.assertEqual((ranking, cells, eligible), ({}, {}, {}))
        self.assertTrue(note.startswith('أدخل الكميات'))

    def test_empty_needs_keeps_note_blank_when_wanted(self):
        result = _run('suggestion', True, True)
        self.assertIsNone(result[1])
        self.assertEqual(result[2], '')


if __name__ == '__main__':
    unittest.main()
