"""Rename or remove a person in the debtor list.

A person is just the `category` text on their placeholder row and on every
loan, repayment and write-off, so renaming updates all of those rows.
"""
from db_pages import all_rows
from debts import LEND, REPAY, WRITE_OFF

PERSON = "บุคคลคนยืม"
# Status on the placeholder row that hides a person from the debtor page.
HIDDEN = "ซ่อน"
PERSON_TYPES = [PERSON, LEND, REPAY, WRITE_OFF]
MAX_NAME = 120


def _clean(name):
    name = str(name or "").strip()
    if not name or len(name) > MAX_NAME:
        raise ValueError(f"กรุณาระบุชื่อไม่เกิน {MAX_NAME} ตัวอักษร")
    return name


def _rows_for(db, user_id, name):
    rows = all_rows(lambda: db.table("transactions").select("id,type,category")
                    .eq("user_id", user_id).in_("type", PERSON_TYPES))
    return [row for row in rows if str(row.get("category") or "").strip() == name]


def rename_person(db, user_id, old_name, new_name):
    """Give every row of old_name the new name. Returns how many rows changed.

    If new_name is already someone in the list, the two become one person.
    """
    old_name, new_name = _clean(old_name), _clean(new_name)
    if old_name == new_name:
        return 0
    ids = [row["id"] for row in _rows_for(db, user_id, old_name)]
    if not ids:
        raise ValueError("ไม่พบชื่อนี้ในรายการคนยืม")
    for start in range(0, len(ids), 200):
        (db.table("transactions").update({"category": new_name})
         .eq("user_id", user_id).in_("id", ids[start:start + 200]).execute())
    return len(ids)


def remove_person(db, user_id, name):
    """Remove a name that has no loans, repayments or write-offs."""
    name = _clean(name)
    rows = _rows_for(db, user_id, name)
    if not rows:
        raise ValueError("ไม่พบชื่อนี้ในรายการคนยืม")
    if any(row.get("type") != PERSON for row in rows):
        raise ValueError("ลบไม่ได้ เพราะมีรายการยืมหรือคืนอยู่ ให้แก้ชื่อแทน")
    (db.table("transactions").delete().eq("user_id", user_id)
     .in_("id", [row["id"] for row in rows]).execute())
    return len(rows)


def set_hidden(db, user_id, name, hidden, now_date, now_time):
    """Hide or show a person. Their loans and repayments are kept as they are.

    The flag lives on the person's placeholder row; one is added if missing.
    """
    name = _clean(name)
    rows = _rows_for(db, user_id, name)
    if not rows:
        raise ValueError("ไม่พบชื่อนี้ในรายการคนยืม")
    status = HIDDEN if hidden else "-"
    placeholders = [row["id"] for row in rows if row.get("type") == PERSON]
    if placeholders:
        (db.table("transactions").update({"status": status})
         .eq("user_id", user_id).in_("id", placeholders).execute())
    else:
        db.table("transactions").insert({
            "user_id": user_id, "date": now_date, "time": now_time, "type": PERSON,
            "amount": 0, "category": name, "account": "-", "note": "-", "status": status,
        }).execute()
