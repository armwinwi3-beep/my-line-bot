"""Balances, debts and month totals worked out from one user's rows."""
from custom_categories import CUSTOM, collect
from debtor_people import HIDDEN
from debts import WRITE_OFF


def summarize(rows, month_str):
    """month_str is "MM/YY". Totals and records cover that month; balances cover everything."""
    income_accounts_all = {}
    expense_accounts_all = {}
    monthly_accounts_all = {}
    transfer_in_all = {}
    transfer_out_all = {}
    debtors_all = {}
    debtor_people = set()
    hidden_debtors = set()
    custom_categories = collect(rows)

    total_expense = 0.0
    total_income = 0.0
    records = []
    unpaid_records = []

    for row in rows:
        try:
            if row.get('type') == 'บุคคลคนยืม':
                if row.get('category'):
                    debtor_people.add(row['category'].strip())
                    if row.get('status') == HIDDEN:
                        hidden_debtors.add(row['category'].strip())
                continue
            if row.get('type') == CUSTOM:
                continue
            amt = float(str(row.get('amount', 0)).replace(',', ''))
            record_type = row.get('type')
            if record_type in ('ให้ยืมเงิน', 'ได้คืนจากลูกหนี้', WRITE_OFF) and row.get('category'):
                debtor_people.add(row['category'].strip())
            date_val = row.get('date') # เช่น "28/08/2026"
            time_val = row.get('time') if row.get('time') else "-"
            account = row.get('account') if row.get('account') else "-"
            cat = row.get('category') if row.get('category') else "-"
            note = row.get('note') if row.get('note') else "-"
            status = row.get('status') if row.get('status') else "จ่ายแล้ว"

            # เช็คว่าอยู่ในเดือนที่กำลังเลือกดูอยู่หรือไม่ (จากวันที่ DD/MM/YYYY)
            # เช็คว่าอยู่ในเดือนที่กำลังเลือกดูอยู่หรือไม่ (รองรับทั้งแบบมีเลข 0 และไม่มี)
            is_target_month = False
            if date_val:
                parts = date_val.split('/')
                if len(parts) >= 3:
                    # แปลงเดือนและปีให้เป็นตัวเลขปรกติ เพื่อเทียบกันแบบชัวร์ๆ
                    try:
                        r_day = int(parts[0])
                        r_month = int(parts[1])
                        r_year = parts[2]
                        if len(r_year) == 4:
                            r_year = r_year[-2:] # เอาแค่ 2 ตัวท้าย เช่น "26"

                        row_m_y = f"{r_month:02d}/{r_year}"
                        if row_m_y == month_str:
                            is_target_month = True
                    except:
                        pass

            # คำนวณยอดสะสมแต่ละบัญชี
            # 🛠️ คำนวณยอดสะสมแต่ละบัญชีแบบรวบยอดและแม่นยำ (ไม่บวกซ้ำซ้อน)
            if record_type == "รายรับ":
                income_accounts_all[account] = income_accounts_all.get(account, 0) + amt
            elif record_type in ["รายจ่าย", "ให้ยืมเงิน"]:
                # ทั้งรายจ่ายและให้ยืมเงิน ถือเป็นการเอาเงินออกจากบัญชี
                expense_accounts_all[account] = expense_accounts_all.get(account, 0) + amt
                if record_type == "ให้ยืมเงิน":
                    debtors_all[cat] = debtors_all.get(cat, 0) + amt
            elif record_type == "รายจ่ายต้องชำระต่อเดือน":
                if status != "ยังไม่จ่าย" and status != "บิลค้างชำระ (เคลียร์แล้ว)":
                    if account != "-":
                        expense_accounts_all[account] = expense_accounts_all.get(account, 0) + amt
            elif record_type == "ย้ายเงิน":
                src_acc = account
                dst_acc = cat
                if src_acc != "-": 
                    transfer_out_all[src_acc] = transfer_out_all.get(src_acc, 0) + amt
                if dst_acc != "-": 
                    transfer_in_all[dst_acc] = transfer_in_all.get(dst_acc, 0) + amt
            elif record_type == "ได้คืนจากลูกหนี้":
                income_accounts_all[account] = income_accounts_all.get(account, 0) + amt
                # หักยอดลูกหนี้ตามเงินจริง และไม่ให้ยอดค้างติดลบ
                debtors_all[cat] = max(
                    0.0,
                    debtors_all.get(cat, 0.0) - amt
                )
            elif record_type == WRITE_OFF:
                # ตัดหนี้ (ไม่เอาคืนแล้ว): ลดยอดค้างของคนยืม แต่ไม่มีเงินเข้าบัญชี
                debtors_all[cat] = max(0.0, debtors_all.get(cat, 0.0) - amt)

            if is_target_month:
                if record_type in ["รายจ่าย", "ให้ยืมเงิน"] or (record_type == "รายจ่ายต้องชำระต่อเดือน" and status == "จ่ายแล้ว"):
                    total_expense += amt
                elif record_type in ["รายรับ", "ได้คืนจากลูกหนี้"]:
                    total_income += amt

                records.append({
                    "id": row.get('id'),
                    "date": date_val,
                    "time": time_val,
                    "type": record_type,
                    "amount": amt,
                    "category": cat,
                    "account": account,
                    "note": note,
                    "status": status,
                    "due_date": row.get('due_date')
                })
            else:
                # ดึงบิลค้างชำระข้ามเดือน
                if record_type == "รายจ่ายต้องชำระต่อเดือน" and status == "ยังไม่จ่าย":
                    unpaid_records.append({
                        "id": row.get('id'),
                        "date": date_val,
                        "time": time_val,
                        "type": "รายจ่ายต้องชำระต่อเดือน",
                        "amount": amt,
                        "category": cat,
                        "account": account,
                        "note": f"ยกยอดมา " + (note if note != "-" else ""),
                        "status": "ยังไม่จ่าย",
                        "due_date": row.get('due_date')
                    })
        except Exception as ex:
            print("Row Parse Error:", ex)
            pass

    records.extend(unpaid_records)

    # คำนวณยอดเงินคงเหลือสุทธิแต่ละบัญชี
    # คำนวณยอดเงินคงเหลือสุทธิแต่ละบัญชี
    all_accounts = set(income_accounts_all.keys()) | set(expense_accounts_all.keys()) | set(monthly_accounts_all.keys()) | set(transfer_in_all.keys()) | set(transfer_out_all.keys())
    balance_accounts = {}
    total_balance = 0.0

    for acc in all_accounts:
        if acc == "-" or acc == "รอระบุบัญชี": continue
        # สูตรคำนวณ: (รายรับ + ย้ายเงินเข้า + ได้คืน) - (รายจ่าย + บิลจ่าย + ย้ายเงินออก + ให้ยืม)
        bal = (income_accounts_all.get(acc, 0.0) 
               + transfer_in_all.get(acc, 0.0)
               - expense_accounts_all.get(acc, 0.0) 
               - monthly_accounts_all.get(acc, 0.0) 
               - transfer_out_all.get(acc, 0.0))
        balance_accounts[acc] = bal
        total_balance += bal

    return {
        "total_expense": total_expense, 
        "total_income": total_income, 
        "total_balance": total_balance,
        "account_balances": balance_accounts,
        "debtors": debtors_all,
        "debtor_people": sorted(debtor_people),
        "hidden_debtors": sorted(hidden_debtors),
        "custom_categories": custom_categories,
        "records": records
    }
