"""Read one typed line such as "ข้าว 50" or "+500 ค่าขนม กสิกร" into an entry.

Anything unclear returns a hint instead of an entry: a wrong amount in the
ledger is worse than asking the user to type it again.
"""
import re
from decimal import Decimal

DEFAULT_ACCOUNT = "เงินสด"
DEFAULT_EXPENSE = "ทั่วไป"
DEFAULT_INCOME = "อื่นๆ"
MAX_AMOUNT = Decimal("9999999.99")
MAX_NOTE = 200

HELP = ("พิมพ์รายการแบบนี้ได้เลย\n"
        "• ข้าว 50\n• แท็กซี่ 120 กรุงไทย\n• +500 ค่าขนม (รายรับ)\n"
        "• ยอด (ดูยอดคงเหลือ)\nหรือส่งรูปสลิปโอนเงินมาก็ได้")
USE_WEB = "รายการยืม คืนเงิน และย้ายเงิน ยังจดในแชทไม่ได้ กรุณาจดในเว็บ"
WEB_WORDS = ("ยืม", "คืนเงิน", "ย้ายเงิน")

NUMBER = r"(?:\d{1,3}(?:,\d{3})+|0|[1-9]\d*)(?:\.\d{1,2})?"
WHOLE = re.compile(rf"([+-]?)฿?({NUMBER})(?:บาท|฿|\.-)?")
GLUED = re.compile(rf"(?<![\d.,])({NUMBER})(?![\d.,]*\d)(?:บาท|฿)?")

ACCOUNT_WORDS = {"สด": "เงินสด", "ทรูมันนี่": "TrueMoney", "true": "TrueMoney", "กสิกรไทย": "กสิกร"}

# Checked top to bottom, after the user's own category names.
EXPENSE_WORDS = (
    ("BTS", ("บีทีเอส",)),
    ("อาหาร", ("ข้าว", "กาแฟ", "ก๋วยเตี๋ยว", "ขนม", "น้ำดื่ม", "น้ำเปล่า", "น้ำแข็ง", "ชานม", "ชาเย็น", "ชาเขียว",
               "ชาบู", "หมูกระทะ", "หมูปิ้ง", "ส้มตำ", "บะหมี่", "มาม่า", "ผลไม้", "ไก่ทอด", "พิซซ่า", "ของกิน",
               "มื้อเช้า", "มื้อเที่ยง", "มื้อเย็น", "นมสด", "grabfood", "lineman", "foodpanda")),
    ("เดินทาง", ("แท็กซี่", "แท๊กซี่", "taxi", "grab", "bolt", "น้ำมัน", "มอไซ", "มอเตอร์ไซ", "รถเมล์", "รถตู้", "รถไฟ",
                 "ค่ารถ", "ทางด่วน", "ที่จอดรถ", "mrt")),
    ("ช้อปปิ้ง", ("ช็อปปิ้ง", "เสื้อ", "กางเกง", "รองเท้า", "กระเป๋า", "เครื่องสำอาง", "shopee", "lazada")),
)
INCOME_WORDS = (("เงินเดือน", ("salary",)), ("จากพ่อ", ("พ่อ",)), ("จากแม่", ("แม่",)))


def _take_amount(tokens):
    """Return (sign, amount, remaining tokens); amount is None when missing, "many" when unclear."""
    whole = [(i, m) for i, m in ((i, WHOLE.fullmatch(t)) for i, t in enumerate(tokens)) if m]
    if len(whole) > 1:
        # "ข้าว 2 จาน 100 บาท": the number written with บาท is the price
        baht = [(i, m) for i, m in whole if m[0].endswith(("บาท", "฿")) or tokens[i + 1:i + 2] == ["บาท"]]
        whole = baht if len(baht) == 1 else whole
    if len(whole) > 1:
        return "", "many", tokens
    if whole:
        index, match = whole[0]
        rest = tokens[:index] + tokens[index + 1:]
        if rest[index:index + 1] == ["บาท"]:
            del rest[index]
        return match[1], match[2], rest
    text = " ".join(tokens)
    glued = list(GLUED.finditer(text))
    if len(glued) != 1:
        return "", "many" if glued else None, tokens
    match = glued[0]
    return "", match[1], (text[:match.start()] + " " + text[match.end():]).split()


def _take_account(tokens, accounts, bank_words):
    lowered = [t.casefold() for t in tokens]
    for account in sorted(accounts, key=len, reverse=True):
        words = account.casefold().split()
        for i in range(len(tokens) - len(words) + 1):
            if words and lowered[i:i + len(words)] == words:
                return account, tokens[:i] + tokens[i + len(words):]
    for i, word in enumerate(lowered):
        account = ACCOUNT_WORDS.get(word)
        if not account:
            names = next((names for names in bank_words if word in names), ())
            account = next((a for a in accounts if any(n in a.casefold() for n in names)), None)
        if account:
            return account, tokens[:i] + tokens[i + 1:]
    return DEFAULT_ACCOUNT, tokens


def _category(text, names, words, default):
    text = text.casefold()
    for name in sorted(names, key=len, reverse=True):
        if name.casefold() in text:
            return name
    return next((name for name, keys in words if any(k in text for k in keys)), default)


def parse_entry(text, accounts, expense_names, income_names, bank_words=None):
    """Return (entry, None), or (None, hint) when nothing should be saved."""
    if bank_words is None:
        from slip_bot import BANKS
        bank_words = BANKS.values()
    text = "".join(str(int(c)) if "๐" <= c <= "๙" else c for c in str(text or ""))
    text = re.sub(r"^\s*([+-])\s+(?=[\d฿])", r"\1", text)
    sign, number, tokens = _take_amount(text.split())
    if number is None:
        return None, HELP
    if any(word in text for word in WEB_WORDS):
        return None, USE_WEB
    if number == "many":
        return None, "มีตัวเลขหลายตัว ไม่แน่ใจว่ายอดไหน พิมพ์ทีละรายการ เช่น ข้าว 50 หรือใส่คำว่า บาท หลังยอดเงิน"
    amount = Decimal(number.replace(",", ""))
    if not 0 < amount <= MAX_AMOUNT:
        return None, "จำนวนเงินไม่ถูกต้อง ลองพิมพ์ใหม่ เช่น ข้าว 50"
    account, tokens = _take_account(tokens, accounts, bank_words)
    note = " ".join(tokens)[:MAX_NOTE]
    if not note:
        return None, "พิมพ์ชื่อรายการด้วย เช่น ข้าว 50"
    first = tokens[0].casefold()
    income = sign == "+" or (sign != "-" and (first.startswith("เงินเดือน") or first in ("รายรับ", "รับเงิน")
                                              or first in {n.casefold() for n in income_names}))
    return {
        "type": "รายรับ" if income else "รายจ่าย", "amount": f"{amount:.2f}", "account": account, "note": note,
        "category": (_category(note, income_names, INCOME_WORDS, DEFAULT_INCOME) if income
                     else _category(note, expense_names, EXPENSE_WORDS, DEFAULT_EXPENSE)),
    }, None
