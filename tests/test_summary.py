import unittest

from summary import summarize


def row(type_, amount, account="กสิกร", category="x", date="05/12/2026", **more):
    return {"id": 1, "type": type_, "amount": amount, "account": account, "category": category, "date": date, **more}


class SummarizeTest(unittest.TestCase):
    def test_balances_and_month_totals(self):
        result = summarize([
            row("รายรับ", 1000), row("รายจ่าย", "200.50"), row("รายจ่าย", 100, date="5/11/2026"),
            row("ย้ายเงิน", 300, category="เงินสด"),
            row("ให้ยืมเงิน", 50, category="ต้น"), row("ได้คืนจากลูกหนี้", 20, category="ต้น"),
            row("รายจ่ายต้องชำระต่อเดือน", 70, status="ยังไม่จ่าย", date="01/11/2026"),
            row("รายจ่ายต้องชำระต่อเดือน", 30, status="จ่ายแล้ว"),
        ], "12/26")
        self.assertAlmostEqual(result["account_balances"]["กสิกร"], 339.5)
        self.assertEqual(result["account_balances"]["เงินสด"], 300)
        self.assertAlmostEqual(result["total_balance"], 639.5)
        self.assertAlmostEqual(result["total_expense"], 280.5)
        self.assertEqual(result["total_income"], 1020)
        self.assertEqual(result["debtors"], {"ต้น": 30})
        self.assertEqual(result["records"][-1]["status"], "ยังไม่จ่าย")
        self.assertEqual(len(result["records"]), 7)


if __name__ == "__main__":
    unittest.main()
