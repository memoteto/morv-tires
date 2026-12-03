"""Check exact audit additions while preserving all other persisted data."""
from collections import Counter


def assert_contact_additions(test, con, before, actions):
    old, new = Counter(before), Counter(con.iterdump())
    test.assertFalse(old - new)
    added = list((new - old).elements())
    test.assertEqual(len(added), len(actions))
    test.assertTrue(all(line.startswith('INSERT INTO "audit_log"') for line in added), added)
    actual = con.execute("SELECT action FROM audit_log ORDER BY id DESC LIMIT ?", (len(actions),)).fetchall()
    test.assertEqual(tuple(row[0] for row in reversed(actual)), tuple("whatsapp.contact." + x for x in actions))
