import unittest

from chat_text import parse_entry
from custom_categories import CUSTOM
from test_slip_bot import Base, buttons

ACCOUNTS = ["กสิกร", "กรุงไทย", "TrueMoney", "ShopeeWallet", "เงินสด", "SCB เงินเดือน"]
EXPENSE = ["อาหาร", "เดินทาง", "BTS", "ช้อปปิ้ง", "ทั่วไป", "แมว"]
INCOME = ["เงินเดือน", "จากพ่อ", "จากแม่", "อื่นๆ", "ขายของ"]


def parse(text):
    entry, problem = parse_entry(text, ACCOUNTS, EXPENSE, INCOME)
    return problem or (entry["type"], entry["amount"], entry["category"], entry["account"], entry["note"])


class ParseTest(unittest.TestCase):
    def check(self, cases):
        for text, expected in cases.items():
            with self.subTest(text):
                self.assertEqual(parse(text), expected)

    def test_expenses(self):
        out = "รายจ่าย"
        self.check({
            "ข้าว 50": (out, "50.00", "อาหาร", "เงินสด", "ข้าว"),
            "แท็กซี่ 120 กรุงไทย": (out, "120.00", "เดินทาง", "กรุงไทย", "แท็กซี่"),
            "50 ข้าว": (out, "50.00", "อาหาร", "เงินสด", "ข้าว"),
            "ข้าว50บาท": (out, "50.00", "อาหาร", "เงินสด", "ข้าว"),
            "กาแฟ 1,250.5 บาท": (out, "1250.50", "อาหาร", "เงินสด", "กาแฟ"),
            "ข้าว ๕๐": (out, "50.00", "อาหาร", "เงินสด", "ข้าว"),
            "7-11 45": (out, "45.00", "ทั่วไป", "เงินสด", "7-11"),
            "bts 44 truemoney": (out, "44.00", "BTS", "TrueMoney", "bts"),
            "ข้าวแมว 90 scb": (out, "90.00", "แมว", "SCB เงินเดือน", "ข้าวแมว"),
            "ข้าว 2 จาน 100 บาท": (out, "100.00", "อาหาร", "เงินสด", "ข้าว 2 จาน"),
            "ข้าว -50": (out, "50.00", "อาหาร", "เงินสด", "ข้าว"),
            "ของฝาก 80 scb เงินเดือน": (out, "80.00", "ทั่วไป", "SCB เงินเดือน", "ของฝาก"),
        })

    def test_income(self):
        got = "รายรับ"
        self.check({
            "+500 ค่าขนม": (got, "500.00", "อื่นๆ", "เงินสด", "ค่าขนม"),
            "+ 500 แม่ กสิกร": (got, "500.00", "จากแม่", "กสิกร", "แม่"),
            "เงินเดือน 15000 กสิกร": (got, "15000.00", "เงินเดือน", "กสิกร", "เงินเดือน"),
            "+90 ขายของมือสอง": (got, "90.00", "ขายของ", "เงินสด", "ขายของมือสอง"),
        })

    def test_unclear_text_is_never_saved(self):
        for text, words in {"สวัสดี": "ข้าว 50", "": "ข้าว 50", "50": "ชื่อรายการ", "50 กสิกร": "ชื่อรายการ",
                            "ข้าว 50 น้ำ 20": "ทีละรายการ", "ข้าว 50\nน้ำ 20": "ทีละรายการ",
                            "โทร 0812345678": "ข้าว 50", "ข้าว 0": "จำนวนเงิน", "บ้าน 99999999": "จำนวนเงิน",
                            "ต้นยืม 500": "ในเว็บ", "ย้ายเงิน 500 กสิกร": "ในเว็บ"}.items():
            with self.subTest(text):
                self.assertIn(words, parse(text))


class ChatTest(Base):
    def rows(self):
        return [r for r in self.db.rows if r["type"] in ("รายจ่าย", "รายรับ")]

    def test_saves_for_the_sender_and_can_be_edited(self):
        card = buttons(self.bot.on_text("U1", ("m1", "ข้าว 50")))
        [row] = self.rows()
        self.assertEqual((row["user_id"], row["date"], row["time"], row["status"]),
                         ("U1", "24/12/2026", "15:00:00", "จ่ายแล้ว"))
        self.assertEqual(list(card), ["เปลี่ยนบัญชี", "เปลี่ยนหมวด", "ยกเลิก"])
        self.bot.on_postback("U1", buttons(self.bot.on_postback("U1", card["เปลี่ยนหมวด"]))["แมว"])
        self.assertEqual(self.rows()[0]["category"], "แมว")
        self.assertNotIn("สลิป", self.bot.on_postback("U1", card["ยกเลิก"])["text"])
        self.assertEqual(self.rows(), [])

    def test_income_gets_income_categories(self):
        card = buttons(self.bot.on_text("U1", ("m1", "+500 ค่าขนม")))
        picks = buttons(self.bot.on_postback("U1", card["เปลี่ยนหมวด"]))
        self.assertIn("เงินเดือน", picks)
        self.assertNotIn("อาหาร", picks)

    def test_redelivered_message_is_saved_once_but_repeats_are_allowed(self):
        self.bot.on_text("U1", ("m1", "ข้าว 50"))
        self.assertIn("เคยบันทึก", self.bot.on_text("U1", ("m1", "ข้าว 50"))["alt"])
        self.bot.on_text("U1", ("m2", "ข้าว 50"))
        self.assertEqual(len(self.rows()), 2)

    def test_other_users_custom_names_are_not_used(self):
        self.bot.on_text("U2", ("m1", "แมว 50 scb"))
        self.assertEqual((self.rows()[0]["category"], self.rows()[0]["account"]), ("ทั่วไป", "เงินสด"))

    def test_unclear_text_answers_without_saving(self):
        self.assertIn("ข้าว 50", self.bot.on_text("U1", ("m1", "สวัสดี"))["text"])
        self.assertEqual(self.rows(), [])

    def test_balance(self):
        self.bot.on_text("U1", ("m1", "+500 ค่าขนม"))
        self.bot.on_text("U1", ("m2", "ข้าว 50"))
        self.bot.on_text("U2", ("m3", "ข้าว 999"))
        text = self.bot.on_text("U1", ("m4", " ยอด "))["text"]
        for words in ("เงินสด: 450.00", "รวม: 450.00", "รายจ่ายเดือนนี้: 50.00", "รายรับเดือนนี้: 500.00"):
            self.assertIn(words, text)
        self.assertEqual(len(self.rows()), 3)
        self.assertIn("ยังไม่มี", self.bot.on_text("U9", ("m5", "ยอด"))["text"])


if __name__ == "__main__":
    unittest.main()
