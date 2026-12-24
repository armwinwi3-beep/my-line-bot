"""Save what a LINE user sends in the chat (a slip picture or a typed line) to their own ledger.

Nothing here touches the LINE SDK, SlipOK or storage directly; app.py passes those in.
Replies are plain dicts: {"text": ...} or {"alt": ..., "bubble": <Flex bubble>}.

A slip waiting for the user to pick an account is carried inside the buttons
themselves (LINE signs every webhook and only the bot can create postbacks), so
there is no pending state to store.
"""
import json
import re
from datetime import datetime
from decimal import Decimal, InvalidOperation

from chat_text import parse_entry
from custom_categories import collect, CUSTOM
from db_pages import all_rows
from summary import summarize

ACCOUNTS = ("กสิกร", "กรุงไทย", "TrueMoney", "ShopeeWallet", "เงินสด")
CATEGORIES = ("อาหาร", "เดินทาง", "BTS", "ช้อปปิ้ง", "ทั่วไป")
INCOME_CATEGORIES = ("เงินเดือน", "จากพ่อ", "จากแม่", "อื่นๆ")
BALANCE_WORDS = ("ยอด", "ยอดเงิน", "ยอดคงเหลือ", "สรุป")
TEXT_REF = "LINEMSG"  # slip_reference of a typed entry, so a redelivered message is saved once
DEFAULT_CATEGORY = "โอนเงิน"
NOTE_END = " (สลิป)"
MAX_CHOICES = 20
MAX_NAME = 60
MAX_LABEL = 20  # LINE's limit for a button label

# Bank of Thailand codes -> words that identify the bank in an account name.
BANKS = {
    "002": ("กรุงเทพ", "bbl", "bangkok bank"),
    "004": ("กสิกร", "kbank", "k+", "kplus"),
    "006": ("กรุงไทย", "ktb", "krungthai"),
    "011": ("ttb", "ทีทีบี", "ทหารไทย", "ธนชาต"),
    "014": ("ไทยพาณิชย์", "scb"),
    "022": ("cimb", "ซีไอเอ็มบี"),
    "024": ("uob", "ยูโอบี"),
    "025": ("กรุงศรี", "krungsri"),
    "030": ("ออมสิน", "gsb", "mymo"),
    "033": ("ธอส", "อาคารสงเคราะห์", "ghb"),
    "034": ("ธกส", "ธ.ก.ส", "baac"),
    "067": ("ทิสโก้", "tisco"),
    "069": ("เกียรตินาคิน", "kkp"),
    "073": ("แลนด์แอนด์เฮ้าส์", "lh bank", "lhbank"),
}

SLIPOK_REASONS = {
    1003: "แพ็กเกจ SlipOK หมดอายุ กรุณาแจ้งผู้ดูแล",
    1004: "โควตาตรวจสลิปเดือนนี้หมดแล้ว กรุณาจดในเว็บแทน",
    1005: "ไฟล์นี้ไม่ใช่รูปที่รองรับ ลองส่งเป็นรูปภาพ",
    1006: "รูปนี้เปิดไม่ได้ ลองส่งใหม่",
    1007: "ไม่พบ QR ในรูปนี้ ส่งรูปสลิปเต็มใบที่เห็น QR ชัด ๆ",
    1008: "QR ในรูปนี้ไม่ใช่ QR ของสลิปโอนเงิน",
    1009: "ข้อมูลธนาคารขัดข้องชั่วคราว ลองส่งใหม่ในอีก 15 นาที",
    1010: "ธนาคารยังไม่อัปเดตรายการนี้ รอสักครู่แล้วส่งสลิปใหม่",
    1011: "QR หมดอายุ หรือไม่พบรายการโอนนี้ในระบบธนาคาร",
}


class SlipError(Exception):
    """The slip cannot be saved; the message is safe to show to the user."""


def read_slipok(body):
    """Return the slip data from a SlipOK response body, or raise SlipError."""
    if isinstance(body, dict):
        if body.get("success") and isinstance(body.get("data"), dict):
            return body["data"]
        reason = SLIPOK_REASONS.get(body.get("code"))
        if reason:
            raise SlipError(reason)
    raise SlipError("ตรวจสลิปไม่สำเร็จ กรุณาลองใหม่ภายหลัง")


def _account_for(bank, accounts):
    words = BANKS.get(str(bank or ""), ())
    return next((a for a in accounts if any(w in a.casefold() for w in words)), None)


def _text(text, **style):
    return {"type": "text", "text": text, "wrap": True, **style}


def _button(label, *data):
    return {"type": "button", "height": "sm", "style": "secondary", "action": {
        "type": "postback", "label": label[:MAX_LABEL],
        "data": json.dumps(data, ensure_ascii=False, separators=(",", ":")),
    }}


def _card(alt, lines, buttons):
    title, *rest = lines
    return {"alt": alt, "bubble": {
        "type": "bubble",
        "body": {"type": "box", "layout": "vertical", "spacing": "sm",
                 "contents": [_text(title, weight="bold", size="lg")] + [_text(line, size="sm") for line in rest]},
        "footer": {"type": "box", "layout": "vertical", "spacing": "sm", "contents": buttons},
    }}


class SlipBot:
    def __init__(self, db, check_slip, get_image, attach, cleanup, now):
        self.db = db
        self.check_slip = check_slip  # image bytes -> SlipOK data, or raises SlipError
        self.get_image = get_image    # LINE message id -> image bytes
        self.attach = attach          # user, record id, image bytes
        self.cleanup = cleanup        # user, record id
        self.now = now
        self.actions = {"new": self._new, "accounts": self._pick_account, "account": self._set_account,
                        "categories": self._pick_category, "category": self._set_category,
                        "cancel": self._cancel}

    # --- entry points -----------------------------------------------------

    def on_image(self, user, message_id):
        image = self.get_image(message_id)
        ref, when, amount, name, bank = self._read(self.check_slip(image))
        existing = self._find(user, "slip_reference", ref)
        if existing:
            return self._duplicate(existing)
        accounts = self._choices(user, ACCOUNTS, "account")
        account = _account_for(bank, accounts)
        if account:
            return self._save(user, ref, when, amount, name, account, image)
        return _card(f"เลือกบัญชีสำหรับสลิป {amount} บาท", [
            f"{Decimal(amount):,.2f} บาท หักจากบัญชีไหน?", f"โอนให้ {name}", "ยังไม่ได้บันทึก แตะเลือกบัญชีก่อน",
        ], [_button(a, "new", message_id, ref, when, amount, name, a) for a in accounts])

    def on_text(self, user, message):
        message_id, text = message
        if text.strip() in BALANCE_WORDS:
            return self._balance(user)
        custom = self._custom(user)
        entry, hint = parse_entry(text, self._merge(ACCOUNTS, custom["account"]),
                                  self._merge(CATEGORIES, custom["expense"]),
                                  self._merge(INCOME_CATEGORIES, custom["income"]))
        if hint:
            return {"text": hint}
        ref = f"{TEXT_REF}{message_id}"
        existing = self._find(user, "slip_reference", ref)
        if existing:
            return self._duplicate(existing)
        now = self.now()
        row, duplicate = self._insert({
            "user_id": user, "date": now.strftime("%d/%m/%Y"), "time": now.strftime("%H:%M:%S"),
            **entry, "status": "จ่ายแล้ว", "slip_reference": ref,
        })
        return self._duplicate(row) if duplicate else self._record_card("✅ บันทึกแล้ว", row)

    def on_postback(self, user, data):
        try:
            action, *args = json.loads(data)
            handler = self.actions[action]
        except (ValueError, TypeError, KeyError):
            return None  # not one of our buttons
        return handler(user, *args)

    # --- slip -------------------------------------------------------------

    def _read(self, data):
        ref = re.sub(r"[^A-Z0-9]", "", str(data.get("transRef") or "").upper())
        if not 8 <= len(ref) <= 40:
            raise SlipError("ไม่พบเลขอ้างอิงในสลิปนี้ กรุณาจดในเว็บแทน")
        try:
            amount = Decimal(str(data.get("amount"))).quantize(Decimal("0.01"))
        except InvalidOperation:
            amount = Decimal(0)
        if not amount.is_finite() or amount <= 0:
            raise SlipError("อ่านยอดเงินจากสลิปนี้ไม่ได้ กรุณาจดในเว็บแทน")
        when = f"{data.get('transDate') or ''}{str(data.get('transTime') or '').replace(':', '')}"
        try:
            datetime.strptime(when, "%Y%m%d%H%M%S")
        except ValueError:
            when = self.now().strftime("%Y%m%d%H%M%S")
        receiver = data.get("receiver") or {}
        name = re.sub(r'["\\\s]+', " ", str(receiver.get("displayName") or receiver.get("name") or "")).strip()
        return ref, when, str(amount), name[:MAX_NAME] or "ไม่ทราบชื่อ", data.get("sendingBank")

    def _new(self, user, message_id, ref, when, amount, name, account):
        existing = self._find(user, "slip_reference", ref)
        if existing:
            return self._duplicate(existing)
        try:
            image = self.get_image(message_id)
        except Exception as error:
            print("Slip image reload failed:", type(error).__name__)
            image = None
        return self._save(user, ref, when, amount, name, account, image)

    def _save(self, user, ref, when, amount, name, account, image):
        moment = datetime.strptime(when, "%Y%m%d%H%M%S")
        row, duplicate = self._insert({
            "user_id": user, "date": moment.strftime("%d/%m/%Y"), "time": moment.strftime("%H:%M:%S"),
            "type": "รายจ่าย", "amount": amount, "category": DEFAULT_CATEGORY, "account": account,
            "note": f"โอนให้ {name}{NOTE_END}", "status": "จ่ายแล้ว", "slip_reference": ref,
        })
        if duplicate:
            return self._duplicate(row)
        warning = None
        try:
            if image is None:
                raise ValueError("no image")
            self.attach(user, row["id"], image)
        except Exception as error:
            print("Slip image attach failed:", type(error).__name__)
            warning = "⚠️ บันทึกยอดแล้ว แต่แนบรูปสลิปไม่สำเร็จ"
        return self._record_card("✅ บันทึกแล้ว", row, warning)

    def _insert(self, values):
        """Return (row, False), or (the row already there, True)."""
        try:
            return self.db.table("transactions").insert(values).execute().data[0], False
        except Exception:
            # The unique index refuses a second copy when LINE delivers the same message twice at once.
            existing = self._find(values["user_id"], "slip_reference", values["slip_reference"])
            if existing:
                return existing, True
            raise

    def _balance(self, user):
        rows = all_rows(lambda: self.db.table("transactions").select("*").eq("user_id", user))
        result = summarize(rows, self.now().strftime("%m/%y"))
        balances = result["account_balances"]
        if not balances:
            return {"text": "ยังไม่มีรายการ ลองพิมพ์ ข้าว 50 หรือส่งรูปสลิปมาได้เลย"}
        lines = ["💰 ยอดคงเหลือ"] + [f"{name}: {balances[name]:,.2f}" for name in sorted(balances)]
        lines += [f"รวม: {result['total_balance']:,.2f}", "",
                  f"รายรับเดือนนี้: {result['total_income']:,.2f}", f"รายจ่ายเดือนนี้: {result['total_expense']:,.2f}"]
        return {"text": "\n".join(lines)[:5000]}

    # --- buttons ----------------------------------------------------------

    def _pick_account(self, user, record_id):
        return self._picker(user, record_id, "เลือกบัญชี", "account")

    def _pick_category(self, user, record_id):
        return self._picker(user, record_id, "เลือกหมวด", "category")

    def _picker(self, user, record_id, title, action):
        row = self._find(user, "id", record_id)
        if not row:
            return self._missing()
        if action == "account":
            base, kind = ACCOUNTS, "account"
        elif row.get("type") == "รายรับ":
            base, kind = INCOME_CATEGORIES, "income"
        else:
            base, kind = CATEGORIES, "expense"
        return _card(title, [title, f"รายการ {float(row['amount']):,.2f} บาท"],
                     [_button(name, action, record_id, name) for name in self._choices(user, base, kind)])

    def _set_account(self, user, record_id, name):
        return self._change(user, record_id, {"account": name})

    def _set_category(self, user, record_id, name):
        return self._change(user, record_id, {"category": name})

    def _change(self, user, record_id, values):
        self.db.table("transactions").update(values).eq("id", record_id).eq("user_id", user).execute()
        row = self._find(user, "id", record_id)
        return self._record_card("✅ แก้ไขแล้ว", row) if row else self._missing()

    def _cancel(self, user, record_id):
        row = self._find(user, "id", record_id)
        if not row:
            return self._missing()
        self.db.table("transactions").delete().eq("id", record_id).eq("user_id", user).execute()
        try:
            self.cleanup(user, record_id)
        except Exception as error:
            print("Slip image cleanup failed:", type(error).__name__)
        again = "" if self._typed(row) else " ถ้าต้องการบันทึกอีกครั้ง ส่งสลิปเดิมมาได้เลย"
        return {"text": f"🗑️ ยกเลิกรายการ {float(row['amount']):,.2f} บาทแล้ว{again}"}

    # --- helpers ----------------------------------------------------------

    def _find(self, user, column, value):
        rows = self.db.table("transactions").select("*").eq("user_id", user).eq(column, value).execute().data or []
        return rows[0] if rows else None

    def _custom(self, user):
        return collect(all_rows(lambda: self.db.table("transactions").select("id,type,category,status")
                                .eq("user_id", user).eq("type", CUSTOM)))

    def _merge(self, base, items):
        names = list(base)
        for item in items:
            if item["name"].casefold() not in {n.casefold() for n in names}:
                names.append(item["name"])
        return names

    def _choices(self, user, base, kind):
        return self._merge(base, self._custom(user)[kind])[:MAX_CHOICES]

    def _typed(self, row):
        return str(row.get("slip_reference") or "").startswith(TEXT_REF)

    def _duplicate(self, row):
        return self._record_card("เคยบันทึกแล้ว" if self._typed(row) else "สลิปนี้เคยบันทึกแล้ว", row)

    def _missing(self):
        return {"text": "ไม่พบรายการนี้ อาจถูกลบไปแล้ว"}

    def _record_card(self, title, row, warning=None):
        income = "รายรับ " if row.get("type") == "รายรับ" else ""
        heading = f"{title} {income}{float(row['amount']):,.2f} บาท"
        lines = [heading, str(row.get("note") or "-").removesuffix(NOTE_END),
                 f"วันที่ {row.get('date')} {str(row.get('time') or '')[:5]}",
                 f"{'เข้าบัญชี' if row.get('type') == 'รายรับ' else 'หักจาก'}: {row.get('account') or '-'}", f"หมวด: {row.get('category') or '-'}"]
        if warning:
            lines.append(warning)
        return _card(heading, lines, [
            _button("เปลี่ยนบัญชี", "accounts", row["id"]),
            _button("เปลี่ยนหมวด", "categories", row["id"]),
            _button("ยกเลิก", "cancel", row["id"]),
        ])
