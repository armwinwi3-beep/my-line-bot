import unittest
from datetime import datetime

from custom_categories import CUSTOM, add_custom, collect
from test_debtor_people import DB


def rows():
    return [
        {"id": 1, "user_id": "U1", "type": CUSTOM, "category": "ค่าเลี้ยงแมว", "status": "expense"},
        {"id": 2, "user_id": "U1", "type": CUSTOM, "category": "SCB", "status": "account"},
        {"id": 3, "user_id": "U2", "type": CUSTOM, "category": "ออมสิน", "status": "account"},
        {"id": 4, "user_id": "U1", "type": "รายจ่าย", "category": "อาหาร", "status": "-"},
    ]


class CollectTest(unittest.TestCase):
    def test_groups_placeholder_rows_by_kind(self):
        lists = collect([r for r in rows() if r["user_id"] == "U1"])
        self.assertEqual(lists["expense"], [{"id": 1, "name": "ค่าเลี้ยงแมว"}])
        self.assertEqual(lists["account"], [{"id": 2, "name": "SCB"}])
        self.assertEqual(lists["income"], [])
        self.assertEqual(lists["bill"], [])

    def test_ignores_unknown_kind(self):
        self.assertEqual(collect([{"id": 9, "type": CUSTOM, "category": "x", "status": "??"}])["expense"], [])


class AddTest(unittest.TestCase):
    now = datetime(2026, 12, 14, 9, 30)

    def test_adds_for_that_user(self):
        db = DB(rows())
        made = add_custom(db, "U2", "account", " SCB ", self.now)
        self.assertEqual(made["name"], "SCB")
        row = db.rows[-1]
        self.assertEqual((row["user_id"], row["type"], row["status"], row["amount"]), ("U2", CUSTOM, "account", 0))

    def test_same_name_is_not_added_twice(self):
        db = DB(rows())
        self.assertEqual(add_custom(db, "U1", "account", "scb", self.now), {"id": 2, "name": "SCB"})
        self.assertEqual(len(db.rows), 4)

    def test_same_name_in_another_list_is_separate(self):
        db = DB(rows())
        add_custom(db, "U1", "bill", "SCB", self.now)
        self.assertEqual(len(db.rows), 5)

    def test_rejects_bad_input(self):
        for kind, name in (("nope", "x"), ("expense", " "), ("expense", "ก" * 61)):
            with self.assertRaises(ValueError):
                add_custom(DB(rows()), "U1", kind, name, self.now)


if __name__ == "__main__":
    unittest.main()
