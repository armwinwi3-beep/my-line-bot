import json
import unittest
from datetime import datetime

from custom_categories import CUSTOM
from slip_bot import SlipBot, SlipError, read_slipok
from test_debtor_people import DB

NOW = datetime(2026, 12, 24, 15, 0, 0)


def slip(**changes):
    data = {"transRef": "015358abc12345", "transDate": "20261223", "transTime": "14:05:09",
            "amount": 250, "sendingBank": "006", "receiver": {"displayName": "นาย ก"}}
    data.update(changes)
    return data


def buttons(message):
    """Every postback in a card as {label: data}."""
    found = {}

    def walk(node):
        if isinstance(node, dict):
            if node.get("type") == "postback":
                found[node["label"]] = node["data"]
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)
    walk(message.get("bubble"))
    return found


class Base(unittest.TestCase):
    def setUp(self):
        self.db = DB([
            {"id": 1, "user_id": "U1", "type": CUSTOM, "category": "SCB เงินเดือน", "status": "account"},
            {"id": 2, "user_id": "U1", "type": CUSTOM, "category": "แมว", "status": "expense"},
            {"id": 3, "user_id": "U2", "type": CUSTOM, "category": "กรุงเทพ", "status": "account"},
        ])
        self.slip = slip()
        self.attached, self.cleaned = [], []
        self.bot = SlipBot(self.db, lambda image: self.slip, lambda message_id: b"img-" + message_id.encode(),
                           lambda *args: self.attached.append(args), lambda *args: self.cleaned.append(args),
                           lambda: NOW)

    def saved(self):
        return [r for r in self.db.rows if r["type"] == "รายจ่าย"]


class ImageTest(Base):
    def test_saves_to_the_sender_with_real_date_bank_and_picture(self):
        message = self.bot.on_image("U1", "m1")
        [row] = self.saved()
        self.assertEqual((row["user_id"], row["date"], row["time"], row["amount"], row["account"]),
                         ("U1", "23/12/2026", "14:05:09", "250.00", "กรุงไทย"))
        self.assertEqual(row["slip_reference"], "015358ABC12345")
        self.assertEqual(row["note"], "โอนให้ นาย ก (สลิป)")
        self.assertEqual(self.attached, [("U1", row["id"], b"img-m1")])
        self.assertEqual(list(buttons(message)), ["เปลี่ยนบัญชี", "เปลี่ยนหมวด", "ยกเลิก"])

    def test_same_slip_is_saved_once_per_user(self):
        self.bot.on_image("U1", "m1")
        self.assertIn("เคยบันทึก", self.bot.on_image("U1", "m2")["alt"])
        self.assertEqual(len(self.saved()), 1)
        self.bot.on_image("U2", "m3")
        self.assertEqual(len(self.saved()), 2)

    def test_two_deliveries_at_once_report_a_duplicate(self):
        self.bot.on_image("U1", "m1")
        real, calls = self.bot._find, []

        def miss_first(*args):
            calls.append(args)
            return None if len(calls) == 1 else real(*args)
        self.bot._find = miss_first
        table = self.db.table

        def unique(name):
            query = table(name)

            def refuse(payload):
                raise RuntimeError("duplicate key")
            query.insert = refuse
            return query
        self.db.table = unique
        self.assertIn("เคยบันทึก", self.bot.on_image("U1", "m2")["alt"])

    def test_bank_matches_the_users_own_account(self):
        self.slip = slip(sendingBank="014")
        self.bot.on_image("U1", "m1")
        self.assertEqual(self.saved()[0]["account"], "SCB เงินเดือน")

    def test_failed_picture_keeps_the_record(self):
        def fail(*_):
            raise RuntimeError("storage down")
        self.bot.attach = fail
        self.assertIn("แนบรูป", json.dumps(self.bot.on_image("U1", "m1"), ensure_ascii=False))
        self.assertEqual(len(self.saved()), 1)

    def test_bad_slips_are_refused(self):
        for bad in (slip(amount=0), slip(amount="x"), slip(amount=None), slip(transRef="")):
            self.slip = bad
            with self.assertRaises(SlipError):
                self.bot.on_image("U1", "m1")
        self.assertEqual(self.saved(), [])

    def test_missing_date_uses_now_and_missing_name_is_readable(self):
        self.slip = slip(transDate="", receiver=None)
        self.bot.on_image("U1", "m1")
        self.assertEqual((self.saved()[0]["date"], self.saved()[0]["time"]), ("24/12/2026", "15:00:00"))
        self.assertIn("ไม่ทราบชื่อ", self.saved()[0]["note"])


class AskAccountTest(Base):
    def test_unknown_bank_asks_first_then_saves(self):
        # U2's own account must not be offered to U1
        self.slip = slip(sendingBank="002", receiver={"name": "ก" * 200})
        choices = buttons(self.bot.on_image("U1", "123456789012345678"))
        self.assertEqual(self.saved(), [])
        self.assertIn("SCB เงินเดือน", choices)
        self.assertNotIn("กรุงเทพ", choices)
        self.assertTrue(all(len(data) <= 300 for data in choices.values()))
        self.bot.on_postback("U1", choices["เงินสด"])
        [row] = self.saved()
        self.assertEqual((row["account"], row["date"], row["amount"]), ("เงินสด", "23/12/2026", "250.00"))
        self.assertEqual(self.attached[0][2], b"img-123456789012345678")
        self.assertIn("เคยบันทึก", self.bot.on_postback("U1", choices["กสิกร"])["alt"])
        self.assertEqual(len(self.saved()), 1)

    def test_long_account_names_still_fit(self):
        self.db.rows.append({"id": 9, "user_id": "U1", "type": CUSTOM, "category": "ย" * 60, "status": "account"})
        self.slip = slip(sendingBank="", transRef="A" * 25, receiver={"name": "ก\"" * 100})
        choices = buttons(self.bot.on_image("U1", "123456789012345678"))
        self.assertTrue(all(len(data) <= 300 for data in choices.values()))
        self.assertTrue(all(len(label) <= 20 for label in choices))

    def test_picture_gone_still_saves(self):
        self.slip = slip(sendingBank="")
        choices = buttons(self.bot.on_image("U1", "m1"))

        def gone(_):
            raise RuntimeError("404")
        self.bot.get_image = gone
        self.bot.on_postback("U1", choices["เงินสด"])
        self.assertEqual(len(self.saved()), 1)


class ButtonTest(Base):
    def setUp(self):
        super().setUp()
        self.card = buttons(self.bot.on_image("U1", "m1"))

    def test_change_account_and_category(self):
        picks = buttons(self.bot.on_postback("U1", self.card["เปลี่ยนบัญชี"]))
        self.bot.on_postback("U1", picks["TrueMoney"])
        picks = buttons(self.bot.on_postback("U1", self.card["เปลี่ยนหมวด"]))
        self.bot.on_postback("U1", picks["แมว"])
        self.assertEqual((self.saved()[0]["account"], self.saved()[0]["category"]), ("TrueMoney", "แมว"))

    def test_cancel_removes_record_and_picture_then_slip_can_be_sent_again(self):
        record_id = self.saved()[0]["id"]
        self.assertIn("ยกเลิก", self.bot.on_postback("U1", self.card["ยกเลิก"])["text"])
        self.assertEqual(self.saved(), [])
        self.assertEqual(self.cleaned, [("U1", record_id)])
        self.assertIn("ไม่พบ", self.bot.on_postback("U1", self.card["ยกเลิก"])["text"])
        self.bot.on_image("U1", "m2")
        self.assertEqual(len(self.saved()), 1)

    def test_other_users_cannot_touch_it(self):
        picks = buttons(self.bot.on_postback("U1", self.card["เปลี่ยนบัญชี"]))
        for data in (self.card["ยกเลิก"], self.card["เปลี่ยนบัญชี"], picks["TrueMoney"]):
            self.assertIn("ไม่พบ", self.bot.on_postback("U2", data)["text"])
        self.assertEqual(self.saved()[0]["account"], "กรุงไทย")

    def test_unrelated_postbacks_are_ignored(self):
        for data in ("", "menu=1", "[]", "{}", '{"do":"nope"}'):
            self.assertIsNone(self.bot.on_postback("U1", data))


class SlipOkTest(unittest.TestCase):
    def test_success_returns_data(self):
        self.assertEqual(read_slipok({"success": True, "data": {"amount": 1}}), {"amount": 1})

    def test_reasons_are_explained(self):
        for code, words in ((1004, "โควตา"), (1007, "QR"), (1009, "15 นาที"), (1010, "รอ"), (1011, "ไม่พบ")):
            with self.assertRaisesRegex(SlipError, words):
                read_slipok({"code": code, "message": "x"})

    def test_strange_bodies(self):
        for body in (None, [], {}, {"success": True}, {"success": False, "code": "??"}):
            with self.assertRaises(SlipError):
                read_slipok(body)


if __name__ == "__main__":
    unittest.main()
