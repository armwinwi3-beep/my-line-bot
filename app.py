import os
import re
from decimal import Decimal, InvalidOperation
from flask import Flask, request, jsonify
from datetime import datetime, timezone, timedelta
from flask_cors import CORS
from auth import new_admin_session, verify_user
from db_pages import all_rows
from custom_categories import add_custom
from debtor_people import rename_person, remove_person, set_hidden
from debts import WRITE_OFF, check_repay_link, split_repayment
from receipt_api import register_receipts
from finance_api import register_finance
from finance_domain import optional_date
from supabase import create_client, Client
from linebot import LineBotApi, WebhookHandler
from linebot.exceptions import InvalidSignatureError
from linebot.models import MessageEvent, PostbackEvent, TextMessage, TextSendMessage, FlexSendMessage, ImageMessage
from summary import summarize
from slip_bot import SlipBot, SlipError, read_slipok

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
cleanup_receipt, attach_receipt = register_receipts(app, create_client, SUPABASE_URL)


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

# 🧾 รับรูปสลิปในแชท ตรวจกับ SlipOK แล้วบันทึกเข้าบัญชีของ LINE ที่ส่ง (ตรรกะอยู่ใน slip_bot.py)
SLIPOK_URL = "https://api.slipok.com/api/line/apikey/72439"


def check_slip(image_bytes):
    try:
        response = requests.post(SLIPOK_URL, headers={"x-authorization": SLIPOK_API_KEY},
                                 files={"files": ("slip.jpg", image_bytes, "image/jpeg")}, timeout=25)
        body = response.json()
    except (requests.RequestException, ValueError) as error:
        print("SlipOK request failed:", type(error).__name__)
        raise SlipError("ติดต่อระบบตรวจสลิปไม่ได้ กรุณาลองใหม่")
    if not (isinstance(body, dict) and body.get("success")):
        print("SlipOK refused:", response.status_code, body.get("code") if isinstance(body, dict) else None)
    return read_slipok(body)


slip_bot = SlipBot(supabase, check_slip, lambda message_id: line_bot_api.get_message_content(message_id).content,
                   attach_receipt, cleanup_receipt, lambda: datetime.now(TH_TZ))


def answer_chat(event, action, value):
    # ในกลุ่มไม่ตอบ: ยอดเงินของแต่ละคนไม่ควรไปโผล่ให้คนอื่นเห็น
    if event.source.type != "user":
        return
    try:
        message = action(event.source.user_id, value)
    except SlipError as error:
        message = {"text": f"❌ {error}"}
    except Exception as error:
        print("Chat Error:", type(error).__name__, error)
        message = {"text": "❌ ระบบขัดข้อง กรุณาเช็กในเว็บก่อนส่งใหม่"}
    if not message:
        return
    if "bubble" in message:
        reply = FlexSendMessage(alt_text=message["alt"], contents=message["bubble"])
    else:
        reply = TextSendMessage(text=message["text"])
    try:
        line_bot_api.reply_message(event.reply_token, reply)
    except Exception as error:
        print("LINE reply failed:", type(error).__name__, error)


# 💬 พิมพ์ "ข้าว 50" เพื่อบันทึก หรือ "ยอด" เพื่อดูยอดคงเหลือ
@handler.add(MessageEvent, message=TextMessage)
def handle_text_message(event):
    answer_chat(event, slip_bot.on_text, (event.message.id, event.message.text))


@handler.add(MessageEvent, message=ImageMessage)
def handle_image_message(event):
    answer_chat(event, slip_bot.on_image, event.message.id)


@handler.add(PostbackEvent)
def handle_postback(event):
    answer_chat(event, slip_bot.on_postback, event.postback.data)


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
        
        return jsonify(summarize(rows, month_str))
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
            # วันที่ต้องจ่าย (ไม่บังคับ) มีเฉพาะบิล
            if entry["type"] == "รายจ่ายต้องชำระต่อเดือน" and data.get('due_date'):
                try:
                    entry["due_date"] = optional_date(data['due_date'])
                except ValueError as error:
                    return jsonify({"status": "error", "message": str(error)}), 400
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
            if 'due_date' in data:
                try:
                    update_data['due_date'] = optional_date(data['due_date'])
                except ValueError as error:
                    return jsonify({"status": "error", "message": str(error)}), 400
            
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
