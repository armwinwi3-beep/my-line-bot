import unittest
from types import SimpleNamespace

from debtor_people import rename_person, remove_person


class Query:
    def __init__(self, db):
        self.db, self.filters, self.action, self.payload = db, [], "select", None

    def select(self, *_): return self
    def order(self, *_): return self
    def range(self, start, end): self.window = (start, end); return self
    def eq(self, key, value): self.filters.append((key, lambda v, x=value: v == x)); return self
    def in_(self, key, values): self.filters.append((key, lambda v, xs=tuple(values): v in xs)); return self
    def update(self, payload): self.action, self.payload = "update", payload; return self
    def delete(self): self.action = "delete"; return self

    def execute(self):
        hit = [r for r in self.db.rows if all(test(r.get(k)) for k, test in self.filters)]
        if self.action == "update":
            for row in hit: row.update(self.payload)
        elif self.action == "delete":
            self.db.rows = [r for r in self.db.rows if r not in hit]
        else:
            start, end = getattr(self, "window", (0, len(hit)))
            hit = hit[start:end + 1]
        return SimpleNamespace(data=hit)


class DB:
    def __init__(self, rows): self.rows = rows
    def table(self, name): assert name == "transactions"; return Query(self)


def rows():
    return [
        {"id": 1, "user_id": "U1", "type": "บุคคลคนยืม", "category": "Dd"},
        {"id": 2, "user_id": "U1", "type": "ให้ยืมเงิน", "category": "Dd "},
        {"id": 3, "user_id": "U1", "type": "ได้คืนจากลูกหนี้", "category": "Dd"},
        {"id": 4, "user_id": "U1", "type": "ตัดหนี้สูญ", "category": "Dd"},
        {"id": 5, "user_id": "U1", "type": "รายจ่าย", "category": "Dd"},
        {"id": 6, "user_id": "U2", "type": "ให้ยืมเงิน", "category": "Dd"},
        {"id": 7, "user_id": "U1", "type": "บุคคลคนยืม", "category": "พิมพ์ผิด"},
    ]


class RenameTest(unittest.TestCase):
    def test_renames_every_debt_row_of_that_user_only(self):
        db = DB(rows())
        self.assertEqual(rename_person(db, "U1", "Dd", "ดีดี"), 4)
        names = {r["id"]: r["category"] for r in db.rows}
        self.assertEqual([names[i] for i in (1, 2, 3, 4)], ["ดีดี"] * 4)
        self.assertEqual(names[5], "Dd")  # an expense that happens to use the same text
        self.assertEqual(names[6], "Dd")  # another user

    def test_bad_names(self):
        with self.assertRaisesRegex(ValueError, "120"):
            rename_person(DB(rows()), "U1", "Dd", "  ")
        with self.assertRaisesRegex(ValueError, "ไม่พบ"):
            rename_person(DB(rows()), "U1", "ไม่มี", "x")
        self.assertEqual(rename_person(DB(rows()), "U1", "Dd", " Dd "), 0)


class RemoveTest(unittest.TestCase):
    def test_removes_a_name_without_history(self):
        db = DB(rows())
        self.assertEqual(remove_person(db, "U1", "พิมพ์ผิด"), 1)
        self.assertNotIn(7, [r["id"] for r in db.rows])

    def test_refuses_a_name_with_loans(self):
        with self.assertRaisesRegex(ValueError, "แก้ชื่อแทน"):
            remove_person(DB(rows()), "U1", "Dd")


if __name__ == "__main__":
    unittest.main()
