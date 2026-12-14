"""Categories, bills and accounts that each user adds for themselves.

Each one is a placeholder row in `transactions` (amount 0) whose `type` is
CUSTOM and whose `status` says which list it belongs to, the same way the
debtor list keeps its people. Deleting the row removes it from the list only;
records that already use the name keep it.
"""
from datetime import datetime

from db_pages import all_rows

CUSTOM = "หมวดหมู่ผู้ใช้"
KINDS = ("expense", "income", "bill", "account")
MAX_NAME = 60


def collect(rows):
    """Group a user's placeholder rows into {kind: [{id, name}]}."""
    lists = {kind: [] for kind in KINDS}
    for row in rows:
        name = str(row.get("category") or "").strip()
        if row.get("type") == CUSTOM and row.get("status") in lists and name:
            lists[row["status"]].append({"id": row.get("id"), "name": name})
    return lists


def add_custom(db, user_id, kind, name, now: datetime):
    """Add name to the user's kind list, or return the one already there."""
    if kind not in KINDS:
        raise ValueError("ประเภทหมวดหมู่ไม่ถูกต้อง")
    name = str(name or "").strip()
    if not name or len(name) > MAX_NAME:
        raise ValueError(f"กรุณาระบุชื่อไม่เกิน {MAX_NAME} ตัวอักษร")
    existing = all_rows(lambda: db.table("transactions").select("id,category")
                        .eq("user_id", user_id).eq("type", CUSTOM).eq("status", kind))
    for row in existing:
        if str(row.get("category") or "").strip().casefold() == name.casefold():
            return {"id": row.get("id"), "name": row["category"].strip()}
    inserted = db.table("transactions").insert({
        "user_id": user_id, "date": now.strftime("%d/%m/%Y"),
        "time": now.strftime("%H:%M:%S"), "type": CUSTOM,
        "amount": 0, "category": name, "account": "-",
        "note": "-", "status": kind,
    }).execute().data or []
    return {"id": inserted[0].get("id") if inserted else None, "name": name}
