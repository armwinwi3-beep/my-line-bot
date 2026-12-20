import os
import re
from decimal import Decimal, InvalidOperation
from flask import Flask, request, jsonify
from datetime import datetime, timezone, timedelta
from flask_cors import CORS
from auth import new_admin_session, verify_user
from db_pages import all_rows
from custom_categories import CUSTOM, add_custom, collect
from debtor_people import HIDDEN, rename_person, remove_person, set_hidden
from debts import WRITE_OFF, check_repay_link, split_repayment
from receipt_api import register_receipts
from finance_api import register_finance
from supabase import create_client, Client
from linebot import LineBotApi, WebhookHandler
from linebot.exceptions import InvalidSignatureError
from linebot.models import MessageEvent, TextMessage, TextSendMessage, ImageMessage

import tempfile
import requests
app = Flask(__name__)
CORS(app)

# 🔑 ตั้งค่าการเชื่อมต่อ Supabase (แทน Google Sheets)
# อย่าลืมเปลี่ยน URL และ Key ให้ตรงกับโปรเจกต์ของคุณใน Supabase
SUPABASE_URL = os.environ.get('SUPABASE_URL', '')
SUPABASE_KEY = os.environ.get('SUPABASE_KEY', '')
LINE_CHANNEL_ACCESS_TOKEN = os.environ.get('LINE_CHANNEL_ACCESS_TOKEN', '')
LINE_CHANNEL_SECRET = os.environ.get('LINE_CHANNEL_SECRET', '')
SLIPOK_API_KEY = os.environ.get('SLIPOK_API_KEY', '')
line_bot_api = LineBotApi(LINE_CHANNEL_ACCESS_TOKEN)
handler = WebhookHandler(LINE_CHANNEL_SECRET)
supabase: Client = create_client(SUPABASE_URL, SUPABASE_KEY)
register_finance(app, supabase, create_client, SUPABASE_URL)
cleanup_receipt = register_receipts(app, create_client, SUPABASE_URL)


TH_TZ = timezone(timedelta(hours=7))


@app.errorhandler(PermissionError)
def unauthorized(error):
    return jsonify({"status": "error", "message": str(error)}), 401

@app.route("/callback", methods=['POST'])
def callback():
    signature = request.headers['X-Line-Signature']
    body = request.get_data(as_text=True)
    try:
        handler.handle(body, signature)
    except InvalidSignatureError:
        return jsonify({"status": "error", "message": "Invalid signature"}), 400
    return 'OK'

# 💬 ฟังก์ชันตอบแชทข้อความทั่วไป
@handler.add(MessageEvent, message=TextMessage)
def handle_text_message(event):
    text = event.message.text
    # สามารถทำเมนูหรือคำสั่งพิมพ์ผ่านแชทได้ตรงนี้# 🧾 ฟังก์ชันรับรูปภาพ (สลิป) และส่งให้ SlipOK ตรวจสอบ
# 🧾 ฟังก์ชันรับรูปภาพ (สลิป) และส่งให้ SlipOK ตรวจสอบ
# 🧾 ฟังก์ชันรับรูปภาพ (สลิป) และส่งให้ SlipOK ตรวจสอบ
@handler.add(MessageEvent, message=ImageMessage)
def handle_image_message(event):
    message_id = event.message.id
    user_id = event.source.user_id 
    
    try:
        # 1. ดึงไฟล์รูปภาพสลิปแบบปลอดภัย
        message_content = line_bot_api.get_message_content(message_id)
        image_bytes = b""
        for chunk in message_content.iter_content():
            image_bytes += chunk

        # 2. ตั้งค่า SlipOK
        SLIPOK_BRANCH_ID = "72439" 
        slipok_url = f"https://api.slipok.com/api/line/apikey/{SLIPOK_BRANCH_ID}"
        headers = {
            'x-authorization': SLIPOK_API_KEY
        }
        files = {
            'files': ('slip.jpg', image_bytes, 'image/jpeg')
        }
        
        response = requests.post(slipok_url, headers=headers, files=files)
        
        if response.status_code != 200:
            print(f"SlipOK Error API: {response.text}")
            line_bot_api.reply_message(
                event.reply_token,
                TextSendMessage(text=f"❌ SlipOK ขัดข้อง (Code: {response.status_code})")
            )
            return

        result = response.json()

        # 3. ตรวจสอบผลลัพธ์
        if result.get('success'):
            data = result.get('data', {})
            raw_amount = data.get('amount', 0)
            
            # 🛡️ บังคับให้จำนวนเงินเป็นบวกเสมอ (ป้องกันติดลบ)
            amount = abs(float(raw_amount))
            
            receiver_name = data.get('receiver', {}).get('displayName', 'ไม่ทราบชื่อ')
            
            # 💡 กำหนดบัญชีเริ่มต้นอัตโนมัติเมื่อโยนสลิป (เช่น "กสิกร" เพื่อให้หักจากยอดเงินคงเหลือทันที)
            default_account = "กสิกร" 
            
            # บันทึกลง Supabase
            now = datetime.now(TH_TZ)
            date_str = now.strftime("%d/%m/%Y")
            time_str = now.strftime("%H:%M:%S")

            supabase.table("transactions").insert({
                "user_id": user_id, 
                "date": date_str, 
                "time": time_str,
                "type": "รายจ่าย", 
                "amount": amount, 
                "category": "โอนเงิน",
                "account": default_account, # บันทึกหักออกจากบัญชีนี้ทันที
                "note": f"โอนให้ {receiver_name} (สลิป)", 
                "status": "จ่ายแล้ว"
            }).execute()

            reply_text = f"✅ ตรวจสอบสลิปสำเร็จ!\nโอนให้: {receiver_name}\nยอดเงิน: {amount:,.2f} บาท\n🏦 หักจากบัญชี: {default_account}\nบันทึกลงบัญชีเรียบร้อยครับ"
        else:
            reply_text = "❌ ไม่สามารถอ่านข้อมูลจากสลิปนี้ได้ครับ หรือไม่ใช่สลิปโอนเงิน"

        line_bot_api.reply_message(event.reply_token, TextSendMessage(text=reply_text))

    except Exception as e:
        print("Slip Error Detail:", e)
        line_bot_api.reply_message(
            event.reply_token,
            TextSendMessage(text=f"❌ ระบบขัดข้อง: {str(e)}")
        )

@app.route("/")
def home():
    return "Bot is awake and connected to Supabase!", 200

# 🔐 จำเครื่องแอดมิน: ใส่ PIN ถูกแล้วออกโทเคนให้ใช้แทน PIN ในครั้งต่อไป
@app.route("/api/admin/session", methods=["POST"])
def api_admin_session():
    data = request.get_json(silent=True) or {}
    verify_user(request, data.get('user_id'))
    token, expires = new_admin_session(request)
    if not token:
        return jsonify({"status": "error", "message": "เซิร์ฟเวอร์ยังไม่รองรับการจำเครื่อง"}), 503
    return jsonify({"status": "success", "session": token, "expires": expires})

# 📊 API ดึงข้อมูลรายรับ-รายจ่าย (แยกตาม user_id และเดือน)
@app.route("/api/data", methods=["GET"])
def api_data():
    month_str = request.args.get('month') # รูปแบบเช่น "08/26"
    user_id = verify_user(request, request.args.get('user_id'))
    
    try:
        # ดึงข้อมูลจากตาราง transactions ใน Supabase
        # อ่านเป็นหน้า ๆ: Supabase ส่งได้ครั้งละไม่เกิน 1,000 แถว ถ้าไม่แบ่งรายการใหม่ ๆ จะหายไป
        rows = all_rows(lambda: supabase.table("transactions").select("*").eq("user_id", user_id))
        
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
                        "status": status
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
                            "status": "ยังไม่จ่าย"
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

        return jsonify({
            "total_expense": total_expense, 
            "total_income": total_income, 
            "total_balance": total_balance,
            "account_balances": balance_accounts,
            "debtors": debtors_all,
            "debtor_people": sorted(debtor_people),
            "hidden_debtors": sorted(hidden_debtors),
            "custom_categories": custom_categories,
            "records": records
        })
    except Exception as e:
        print("API Data Error:", str(e))
        return jsonify({"status": "error", "message": str(e)}), 500

# 📝 API เพิ่มข้อมูลลง Supabase
# 📝 API เพิ่มข้อมูลลง Supabase (บังคับวันที่ให้เป็นรูปแบบ DD/MM/YYYY เสมอ)
@app.route('/api/debtor-people', methods=['POST'])
def api_add_debtor_person():
    data = request.get_json(silent=True) or {}
    name = str(data.get('name') or '').strip()
    user_id = verify_user(request, data.get('user_id'))
    if not name or len(name) > 120 or not user_id:
        return jsonify({'status': 'error', 'message': 'กรุณาระบุชื่อไม่เกิน 120 ตัวอักษร'}), 400
    try:
        existing = all_rows(lambda: supabase.table('transactions').select('id,category').eq('user_id', user_id).in_('type', ['บุคคลคนยืม', 'ให้ยืมเงิน', 'ได้คืนจากลูกหนี้', WRITE_OFF]))
        if any((row.get('category') or '').strip().casefold() == name.casefold() for row in existing):
            return jsonify({'status': 'success', 'name': name})
        now = datetime.now(TH_TZ)
        supabase.table('transactions').insert({
            'user_id': user_id, 'date': now.strftime('%d/%m/%Y'),
            'time': now.strftime('%H:%M:%S'), 'type': 'บุคคลคนยืม',
            'amount': 0, 'category': name, 'account': '-',
            'note': '-', 'status': '-'
        }).execute()
        return jsonify({'status': 'success', 'name': name})
    except Exception as e:
        print('API Debtor Person Error:', str(e))
        return jsonify({'status': 'error', 'message': str(e)}), 500

@app.route('/api/custom-categories', methods=['POST'])
def api_add_custom_category():
    data = request.get_json(silent=True) or {}
    user_id = verify_user(request, data.get('user_id'))
    try:
        made = add_custom(supabase, user_id, data.get('kind'), data.get('name'), datetime.now(TH_TZ))
        return jsonify({'status': 'success', **made})
    except ValueError as e:
        return jsonify({'status': 'error', 'message': str(e)}), 400
    except Exception as e:
        print('API Custom Category Error:', str(e))
        return jsonify({'status': 'error', 'message': str(e)}), 500

@app.route('/api/debtor-people/rename', methods=['POST'])
def api_rename_debtor_person():
    data = request.get_json(silent=True) or {}
    user_id = verify_user(request, data.get('user_id'))
    try:
        changed = rename_person(supabase, user_id, data.get('old_name'), data.get('new_name'))
        return jsonify({'status': 'success', 'name': str(data.get('new_name') or '').strip(), 'changed': changed})
    except ValueError as error:
        return jsonify({'status': 'error', 'message': str(error)}), 400
    except Exception as e:
        print('API Rename Debtor Error:', str(e))
        return jsonify({'status': 'error', 'message': str(e)}), 500

@app.route('/api/debtor-people/hide', methods=['POST'])
def api_hide_debtor_person():
    data = request.get_json(silent=True) or {}
    user_id = verify_user(request, data.get('user_id'))
    try:
        now = datetime.now(TH_TZ)
        set_hidden(supabase, user_id, data.get('name'), bool(data.get('hidden', True)),
                   now.strftime('%d/%m/%Y'), now.strftime('%H:%M:%S'))
        return jsonify({'status': 'success'})
    except ValueError as error:
        return jsonify({'status': 'error', 'message': str(error)}), 400
    except Exception as e:
        print('API Hide Debtor Error:', str(e))
        return jsonify({'status': 'error', 'message': str(e)}), 500

@app.route('/api/debtor-people/remove', methods=['POST'])
def api_remove_debtor_person():
    data = request.get_json(silent=True) or {}
    user_id = verify_user(request, data.get('user_id'))
    try:
        remove_person(supabase, user_id, data.get('name'))
        return jsonify({'status': 'success'})
    except ValueError as error:
        return jsonify({'status': 'error', 'message': str(error)}), 400
    except Exception as e:
        print('API Remove Debtor Error:', str(e))
        return jsonify({'status': 'error', 'message': str(e)}), 500

@app.route("/api/add", methods=["POST"])
def api_add():
    data = request.get_json(silent=True) or {}
    user_id = verify_user(request, data.get('user_id'))
    slip_reference = data.get('slipReference')
    if slip_reference is None and str(data.get('note') or '').startswith('จากสลิป'):
        if 'อ้างอิง ' not in data['note']:
            return jsonify({"status": "error", "message": "อ่านเลขอ้างอิงสลิปไม่ถูกต้อง"}), 400
        slip_reference = data['note'].rsplit('อ้างอิง ', 1)[1].strip()
    if slip_reference is not None:
        slip_reference = str(slip_reference).strip().upper()
        if not re.fullmatch(r'[A-Za-z0-9]{8,40}', slip_reference):
            return jsonify({"status": "error", "message": "เลขอ้างอิงสลิปไม่ถูกต้อง"}), 400
        existing = (supabase.table("transactions").select("id")
                    .eq("user_id", user_id).eq("slip_reference", slip_reference)
                    .limit(1).execute().data or [])
        if not existing:
            existing = (supabase.table("transactions").select("id")
                        .eq("user_id", user_id).ilike("note", f"%อ้างอิง {slip_reference}")
                        .limit(1).execute().data or [])
        if existing:
            return jsonify({"status": "success", "duplicate": True, "id": existing[0]["id"]})
    
    now = datetime.now(TH_TZ)
    date_str = now.strftime("%d/%m/%Y") # เช่น "26/08/2026" มีเลข 0 นำหน้าเสมอ วันที่กลุ่มจะไม่แตกแยกอีก
    time_str = now.strftime("%H:%M:%S")
    
    record_type = data.get('type')
    amount = data.get('amount')
    note = data.get('note', '-')
    status = data.get('status', 'จ่ายแล้ว')
    
    try:
        if record_type == 'transfer':
            source_acc = data.get('sourceAccount')
            dest_acc = data.get('destinationAccount')
            try:
                transfer_amount = Decimal(str(amount))
                fee = Decimal(str(data.get('fee') or '0'))
            except InvalidOperation:
                return jsonify({"status": "error", "message": "จำนวนเงินหรือค่าธรรมเนียมไม่ถูกต้อง"}), 400
            if (not source_acc or not dest_acc or source_acc == dest_acc
                    or not transfer_amount.is_finite() or transfer_amount <= 0
                    or not fee.is_finite() or fee < 0 or fee.as_tuple().exponent < -2):
                return jsonify({"status": "error", "message": "ข้อมูลการย้ายเงินหรือค่าธรรมเนียมไม่ถูกต้อง"}), 400

            entries = [{
                "user_id": user_id, "date": date_str, "time": time_str,
                "type": "ย้ายเงิน", "amount": str(transfer_amount), "category": dest_acc,
                "account": source_acc, "note": note, "status": "จ่ายแล้ว"
            }]
            if fee > 0:
                entries.append({
                    "user_id": user_id, "date": date_str, "time": time_str,
                    "type": "รายจ่าย", "amount": str(fee),
                    "category": "ค่าธรรมเนียมย้ายเงิน", "account": source_acc,
                    "note": f"ย้ายเงินไป {dest_acc}", "status": "จ่ายแล้ว"
                })
            if slip_reference:
                entries[0]["slip_reference"] = slip_reference
            inserted = supabase.table("transactions").insert(entries).execute().data or []
        elif record_type == 'writeoff':
            # ตัดหนี้: ต้องเลือกรายการยืมเสมอ แยกหนึ่งแถวต่อหนึ่งรายการยืม ไม่ผูกกับบัญชีใด
            try:
                parts = split_repayment(supabase, user_id, data.get('repays'), data.get('category'), amount)
            except ValueError as error:
                return jsonify({"status": "error", "message": str(error)}), 400
            entries = [{
                "user_id": user_id, "date": date_str, "time": time_str,
                "type": WRITE_OFF, "amount": float(part), "category": data.get('category'),
                "account": "-", "note": note if note and note != '-' else "ไม่เอาคืนแล้ว",
                "status": "-", "repays_id": loan_id
            } for loan_id, part in parts]
            inserted = supabase.table("transactions").insert(entries).execute().data or []
        # รองรับทั้งค่าที่ Frontend ใช้แบบอังกฤษ และค่าภาษาไทย
        # สำคัญ: "ได้คืนจากลูกหนี้" ต้องถูกบันทึกเป็นรายรับ/คืนหนี้
        # ห้ามตกไปเข้า else เพราะจะถูกบันทึกเป็น "รายจ่าย"
        elif record_type in ['lend', 'repay', 'ให้ยืมเงิน', 'ได้คืนจากลูกหนี้']:
            if record_type in ['lend', 'ให้ยืมเงิน']:
                t_type = "ให้ยืมเงิน"
            else:
                t_type = "ได้คืนจากลูกหนี้"

            entry = {
                "user_id": user_id, "date": date_str, "time": time_str,
                "type": t_type,
                "amount": abs(float(amount or 0)),
                "category": data.get('category'),
                "account": data.get('account'),
                "note": note,
                "status": "-"
            }
            entries = [entry]
            # ยอดคืนที่เลือกรายการยืมไว้ จะหักรายการนั้นโดยตรง
            # เลือกหลายรายการได้: แยกเป็นหนึ่งแถวต่อหนึ่งรายการยืม แล้วบันทึกพร้อมกัน
            try:
                if t_type == "ได้คืนจากลูกหนี้" and data.get('repays'):
                    parts = split_repayment(supabase, user_id, data.get('repays'), data.get('category'), amount)
                    entries = [dict(entry, amount=float(part), repays_id=loan_id) for loan_id, part in parts]
                elif t_type == "ได้คืนจากลูกหนี้" and data.get('repaysId') not in (None, ''):
                    entry["repays_id"] = check_repay_link(supabase, user_id, data.get('repaysId'), data.get('category'), amount)
            except ValueError as error:
                return jsonify({"status": "error", "message": str(error)}), 400
            inserted = supabase.table("transactions").insert(entries if len(entries) > 1 else entries[0]).execute().data or []
        else:
            entry = {
                "user_id": user_id, "date": date_str, "time": time_str,
                "type": "รายรับ" if record_type == 'income' else ("รายจ่ายต้องชำระต่อเดือน" if record_type in ['bill', 'รายจ่ายต้องชำระต่อเดือน'] else "รายจ่าย"),
                "amount": amount, "category": data.get('category'),
                "account": data.get('account', '-'), "note": note, "status": status
            }
            if slip_reference:
                entry["slip_reference"] = slip_reference
            inserted = supabase.table("transactions").insert(entry).execute().data or []
            
        return jsonify({"status": "success", "id": inserted[0]["id"] if inserted else None})
    except Exception as e:
        if slip_reference:
            try:
                existing = (supabase.table("transactions").select("id")
                            .eq("user_id", user_id).eq("slip_reference", slip_reference)
                            .limit(1).execute().data or [])
                if existing:
                    return jsonify({"status": "success", "duplicate": True, "id": existing[0]["id"]})
            except Exception:
                pass
        print("API Add Error:", str(e))
        return jsonify({"status": "error", "message": str(e)}), 500

# 🗑️ API ลบข้อมูล (รองรับการลบด้วย ID)
@app.route("/api/delete", methods=["POST"])
def api_delete():
    data = request.get_json(silent=True) or {}
    record_id = data.get('id')
    user_id = verify_user(request, data.get('user_id'))
    
    try:
        if record_id:
            supabase.table("transactions").delete().eq("id", record_id).eq("user_id", user_id).execute()
            try:
                cleanup_receipt(user_id, record_id)
            except Exception as cleanup_error:
                app.logger.warning("Receipt cleanup failed: %s", type(cleanup_error).__name__)
            return jsonify({"status": "success"})
        else:
            return jsonify({"status": "error", "message": "Missing record ID"}), 400
    except Exception as e:
        print("API Delete Error:", str(e))
        return jsonify({"status": "error", "message": str(e)}), 500

# 🔄 API อัปเดตข้อมูล (เช่น เปลี่ยนสถานะบิลเมื่อกดชำระ)
@app.route("/api/update", methods=["POST"])
def api_update():
    data = request.get_json(silent=True) or {}
    record_id = data.get('id')
    user_id = verify_user(request, data.get('user_id'))
    
    try:
        if record_id:
            # ดักจับค่าที่หน้าเว็บส่งมาเพื่ออัปเดต
            update_data = {}
            if 'status' in data: update_data['status'] = data['status']
            if 'account' in data: update_data['account'] = data['account']
            if 'amount' in data: update_data['amount'] = data['amount']
            if 'note' in data: update_data['note'] = data['note']
            
            # อัปเดตลง Supabase
            supabase.table("transactions").update(update_data).eq("id", record_id).eq("user_id", user_id).execute()
            return jsonify({"status": "success"})
        else:
            return jsonify({"status": "error", "message": "Missing record ID"}), 400
    except Exception as e:
        print("API Update Error:", str(e))
        return jsonify({"status": "error", "message": str(e)}), 500

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8080, debug=True)
