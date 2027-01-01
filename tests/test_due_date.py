import sys
import unittest
from unittest.mock import MagicMock, patch

from finance_domain import optional_date
from summary import summarize
from test_debtor_people import DB

# app.py connects to Supabase and LINE on import; stand-ins keep the routes offline.
with patch.dict(sys.modules, {name: MagicMock() for name in
                              ("flask_cors", "supabase", "linebot", "linebot.exceptions", "linebot.models")}):
    import app as web

BILL = "รายจ่ายต้องชำระต่อเดือน"


class DueDateTest(unittest.TestCase):
    def setUp(self):
        self.db = DB([
            {"id": 1, "user_id": "U1", "type": BILL, "amount": 100, "category": "Internet",
             "date": "01/01/2027", "status": "ยังไม่จ่าย", "due_date": "2027-01-05"},
            {"id": 2, "user_id": "U2", "type": BILL, "amount": 100, "due_date": None},
        ])
        for target in (patch.object(web, "supabase", self.db),
                       patch.object(web, "verify_user", lambda _, user: user)):
            target.start()
            self.addCleanup(target.stop)
        self.client = web.app.test_client()

    def post(self, path, **body):
        return self.client.post(path, json={"user_id": "U1", **body})

    def test_optional_date(self):
        self.assertIsNone(optional_date(None))
        self.assertIsNone(optional_date(""))
        self.assertEqual(optional_date("2027-02-28"), "2027-02-28")
        for bad in ("2027-02-30", "05/01/2027", 5):
            with self.assertRaises(ValueError):
                optional_date(bad)

    def test_add_bill_with_due_date(self):
        result = self.post("/api/add", type=BILL, amount=5, category="x", status="ยังไม่จ่าย", due_date="2027-02-03")
        self.assertEqual(result.status_code, 200)
        self.assertEqual(self.db.rows[-1]["due_date"], "2027-02-03")

    def test_add_without_due_date_leaves_the_column_out(self):
        self.post("/api/add", type=BILL, amount=5, category="x", status="ยังไม่จ่าย")
        self.assertNotIn("due_date", self.db.rows[-1])
        self.post("/api/add", type="expense", amount=5, category="x", due_date="2027-02-03")
        self.assertNotIn("due_date", self.db.rows[-1])

    def test_bad_due_date_saves_nothing(self):
        self.assertEqual(self.post("/api/add", type=BILL, amount=5, category="x", due_date="2027-02-30").status_code, 400)
        self.assertEqual(self.post("/api/update", id=1, due_date="nope").status_code, 400)
        self.assertEqual(len(self.db.rows), 2)
        self.assertEqual(self.db.rows[0]["due_date"], "2027-01-05")

    def test_update_changes_clears_and_keeps(self):
        self.post("/api/update", id=1, due_date="2027-01-09")
        self.assertEqual(self.db.rows[0]["due_date"], "2027-01-09")
        self.post("/api/update", id=1, status="จ่ายแล้ว")
        self.assertEqual(self.db.rows[0]["due_date"], "2027-01-09")
        self.post("/api/update", id=1, due_date=None)
        self.assertIsNone(self.db.rows[0]["due_date"])
        self.post("/api/update", id=2, due_date="2027-01-09")  # another user's bill
        self.assertIsNone(self.db.rows[1]["due_date"])

    def test_summary_returns_it_this_month_and_carried_over(self):
        for month in ("01/27", "02/27"):
            self.assertEqual(summarize(self.db.rows[:1], month)["records"][0]["due_date"], "2027-01-05")


if __name__ == "__main__":
    unittest.main()
