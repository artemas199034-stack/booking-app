import os
import json
import threading
import urllib.request
import urllib.error
from flask import Flask, request, jsonify

try:
    import psycopg2
except ImportError:
    psycopg2 = None

app = Flask(__name__)

# Резервный путь к файлу (если DATABASE_URL не задан)
if os.path.exists('/var/data'):
    DATA_FILE = '/var/data/app_data.json'
elif os.path.exists('/content/drive/MyDrive'):
    DATA_FILE = '/content/drive/MyDrive/app_data.json'
else:
    DATA_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'app_data.json')

DATABASE_URL = os.environ.get("DATABASE_URL", "").strip()
MAX_API_URL = os.environ.get("MAX_API_URL", "https://platform-api2.max.ru/messages")
MAX_AUTH_PREFIX = os.environ.get("MAX_AUTH_PREFIX", "")
ADMIN_SECRET = os.environ.get("ADMIN_SECRET", "admin-9821")
ADMIN_TOKEN = os.environ.get("ADMIN_TOKEN", ADMIN_SECRET)


def get_default_data():
    return {
        "cities": [
            {"name": "Варна", "fee": 0, "travel_hours": 1, "service_ids": []},
            {"name": "Покровка", "fee": 300, "travel_hours": 1, "service_ids": []}
        ],
        "min_order": 1000,
        "coefficient": 1.5,
        "night_hours": [5, 6, 20, 21, 22, 23],
        "maxToken": "",
        "maxChatId": "",
        "coefficients": [
            {
                "id": "c1",
                "name": "Ночной тариф",
                "multiplier": 1.5,
                "color": "yellow",
                "hours": [5, 6, 20, 21, 22, 23],
                "days": [0, 1, 2, 3, 4, 5, 6]
            }
        ],
        "slot_statuses": [
            {"id": "st_busy", "label": "Занято", "color": "red"},
            {"id": "st_lunch", "label": "Обед", "color": "gray"},
            {"id": "st_work", "label": "Основная работа", "color": "blue"},
            {"id": "st_tech", "label": "Техника на ТО", "color": "orange"}
        ],
        "weekly_schedule": {},
        "services": [
            {
                "id": "snow",
                "name": "Уборка снега",
                "variants": [
                    {"id": "snow_loose", "name": "Рыхлый снег", "unit": "m3", "price": 300, "norm": 15},
                    {"id": "snow_wet", "name": "Мокрый снег", "unit": "m3", "price": 500, "norm": 8}
                ]
            },
            {
                "id": "grass",
                "name": "Покос травы",
                "variants": [
                    {"id": "grass_normal", "name": "Обычная трава", "unit": "m2", "price": 15, "norm": 300},
                    {"id": "grass_weed", "name": "Бурьян", "unit": "m2", "price": 25, "norm": 150}
                ]
            },
            {
                "id": "plow",
                "name": "Вспашка огорода",
                "variants": [
                    {"id": "plow_normal", "name": "Обычная земля", "unit": "m2", "price": 30, "norm": 200}
                ]
            },
            {
                "id": "saw",
                "name": "Работа с бензопилой",
                "variants": [
                    {"id": "saw_wood", "name": "Распил дров", "unit": "h", "price": 1000, "norm": 8}
                ]
            },
            {
                "id": "custom",
                "name": "Своя задача",
                "variants": [
                    {"id": "custom_hour", "name": "Почасовая работа", "unit": "h", "price": 800, "norm": 8}
                ]
            }
        ],
        "orders": [],
        "schedule": {},
        "service_templates": []
    }


def migrate_data(data):
    changed = False
    if data.get("cities") and isinstance(data["cities"][0], str):
        data["cities"] = [{"name": c, "fee": 0, "travel_hours": 1, "service_ids": []} for c in data["cities"]]
        changed = True
    for c in data.get("cities", []):
        if isinstance(c, dict):
            if "service_ids" not in c:
                c["service_ids"] = []
                changed = True
            if "fee" not in c:
                c["fee"] = 0
                changed = True
            if "travel_hours" not in c:
                c["travel_hours"] = 1
                changed = True
    if "coefficients" not in data:
        data["coefficients"] = get_default_data()["coefficients"]
        changed = True
    if "slot_statuses" not in data:
        data["slot_statuses"] = get_default_data()["slot_statuses"]
        changed = True
    if "weekly_schedule" not in data:
        data["weekly_schedule"] = {}
        changed = True
    if "maxToken" not in data:
        data["maxToken"] = ""
        changed = True
    if "maxChatId" not in data:
        data["maxChatId"] = ""
        changed = True
    if "service_templates" not in data:
        data["service_templates"] = []
        changed = True
    if "services" not in data:
        data["services"] = get_default_data()["services"]
        changed = True
    if data.get("schedule"):
        new_sched = {}
        for k, v in data["schedule"].items():
            if '|' in k:
                _, date_part = k.split('|', 1)
                if date_part not in new_sched:
                    new_sched[date_part] = {}
                for hk, hv in v.items():
                    new_sched[date_part][hk] = hv
            else:
                new_sched[k] = v
        if new_sched != data["schedule"]:
            data["schedule"] = new_sched
            changed = True
    for o in data.get("orders", []):
        if "city_fee" not in o: o["city_fee"] = 0; changed = True
        if "photos" not in o: o["photos"] = []; changed = True
        if "status" not in o: o["status"] = "confirmed"; changed = True
        if "task_desc" not in o: o["task_desc"] = ""; changed = True
        if "unknown_volume" not in o: o["unknown_volume"] = False; changed = True
        if "travel_hours" not in o:
            eh = o.get("end_hour", 8)
            o["travel_hours"] = 1
            o["travel_hour"] = eh if eh < 23 else None
            o["travel_end"] = min(eh + 1, 23) if eh < 23 else None
            changed = True
        if "travel_end" not in o:
            eh = o.get("end_hour", 8)
            th = o.get("travel_hours", 1)
            o["travel_end"] = min(eh + th, 23) if eh < 23 else None
            changed = True
    return changed, data


def get_db_conn():
    if not DATABASE_URL or psycopg2 is None:
        return None
    try:
        return psycopg2.connect(DATABASE_URL, sslmode='require')
    except Exception as e:
        print(f"[DB connect error] {e}")
        return None


def ensure_db_schema():
    conn = get_db_conn()
    if not conn:
        print("[DB] DATABASE_URL не задан или psycopg2 не установлен — используется файл")
        return
    try:
        with conn.cursor() as cur:
            cur.execute("""
                CREATE TABLE IF NOT EXISTS app_state (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    data JSONB NOT NULL,
                    updated_at TIMESTAMP DEFAULT NOW()
                )
            """)
            conn.commit()
        print("[DB] Схема готова")
    except Exception as e:
        print(f"[DB schema error] {e}")
    finally:
        conn.close()


def load_data():
    conn = get_db_conn()
    if conn:
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT data FROM app_state WHERE id = 1")
                row = cur.fetchone()
                if row:
                    data = row[0]
                    changed, data = migrate_data(data)
                    if changed:
                        save_data(data)
                    return data
                else:
                    data = get_default_data()
                    save_data(data)
                    return data
        except Exception as e:
            print(f"[load_data DB error] {e}")
        finally:
            conn.close()
    if os.path.exists(DATA_FILE):
        try:
            with open(DATA_FILE, 'r', encoding='utf-8') as f:
                data = json.load(f)
            changed, data = migrate_data(data)
            if changed:
                save_data(data)
            return data
        except Exception as e:
            print(f"[load_data file error] {e}")
    data = get_default_data()
    save_data(data)
    return data


def save_data(data):
    conn = get_db_conn()
    if conn:
        try:
            with conn.cursor() as cur:
                cur.execute("""
                    INSERT INTO app_state (id, data, updated_at)
                    VALUES (1, %s, NOW())
                    ON CONFLICT (id) DO UPDATE
                    SET data = EXCLUDED.data, updated_at = NOW()
                """, (json.dumps(data, ensure_ascii=False),))
            conn.commit()
        except Exception as e:
            print(f"[save_data DB error] {e}")
        finally:
            conn.close()
        return
    try:
        d = os.path.dirname(DATA_FILE)
        if d and not os.path.exists(d):
            os.makedirs(d, exist_ok=True)
        with open(DATA_FILE, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print(f"[save_data file error] {e}")


def send_max_notification(text):
    try:
        data = load_data()
        token = (data.get("maxToken") or "").strip()
        chat_id = (data.get("maxChatId") or "").strip()
        if not token or not chat_id:
            print("[MAX] token или chat_id не заданы — уведомление пропущено")
            return False
        url = f"{MAX_API_URL}?chat_id={chat_id}"
        payload = json.dumps({"text": text}).encode('utf-8')
        req = urllib.request.Request(
            url,
            data=payload,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"{MAX_AUTH_PREFIX}{token}"
            },
            method="POST"
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            body = resp.read().decode('utf-8', errors='replace')
            print(f"[MAX] OK: {body[:300]}")
        return True
    except urllib.error.HTTPError as e:
        err_body = e.read().decode('utf-8', errors='replace') if hasattr(e, 'read') else ''
        print(f"[MAX HTTP error] {e.code} {e.reason} — {err_body[:500]}")
        return False
    except Exception as e:
        print(f"[MAX notify error] {e}")
        return False


def notify_async(text):
    t = threading.Thread(target=send_max_notification, args=(text,), daemon=True)
    t.start()


def format_order_message(order):
    lines = [
        f"🆕 Новая заявка #{order.get('number')}",
        f"📍 Село: {order.get('city')}",
        f"🛠 Услуга: {order.get('service_name')} / {order.get('variant_name')}",
        f"📝 {order.get('details')}",
    ]
    if order.get('task_desc'):
        lines.append(f"✏️ Задача: {order.get('task_desc')}")
    lines.append(f"📅 Дата: {order.get('date')}")
    travel = order.get('travel_hours', 1)
    lines.append(f"⏰ Время: {order.get('start_hour')}:00 – {order.get('end_hour')}:00 ({order.get('hours')} ч.)")
    lines.append(f"🚗 Дорога: +{travel} ч. (до {order.get('travel_end', order.get('end_hour', 0) + travel)}:00)")
    if order.get('address'):
        lines.append(f"🏠 Адрес: {order.get('address')}")
    lines.append(f"👤 Клиент: {order.get('name')}")
    lines.append(f"📞 Телефон: {order.get('phone')}")
    lines.append(f"💰 Итого: {order.get('total')} ₽")
    return "\n".join(lines)


def render_page(is_admin):
    token = ADMIN_TOKEN if is_admin else ""
    return HTML_PAGE.replace("__IS_ADMIN__", "true" if is_admin else "false").replace("__ADMIN_TOKEN__", token)


def is_admin_request():
    token = request.headers.get("X-Admin-Token", "")
    return token == ADMIN_TOKEN


@app.route('/')
def index():
    return render_page(False)


@app.route('/' + ADMIN_SECRET)
def admin_route():
    return render_page(True)


@app.route('/manifest.json')
def manifest():
    return jsonify({
        "name": "Заказ услуг",
        "short_name": "Услуги",
        "start_url": "/",
        "display": "standalone",
        "background_color": "#F3F4F6",
        "theme_color": "#2563EB",
        "icons": [
            {"src": "/icon-192.png", "sizes": "192x192", "type": "image/svg+xml"},
            {"src": "/icon-512.png", "sizes": "512x512", "type": "image/svg+xml"}
        ]
    })


@app.route('/icon-192.png')
@app.route('/icon-512.png')
def icon():
    svg = '''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 192 192">
      <rect width="192" height="192" fill="#2563EB" rx="40"/>
      <text x="96" y="130" font-size="100" text-anchor="middle" fill="#fff" font-family="Arial">🏠</text>
    </svg>'''
    return svg, 200, {'Content-Type': 'image/svg+xml'}


@app.route('/api/data', methods=['GET'])
def api_get_data():
    data = load_data()
    if not is_admin_request():
        safe = {k: v for k, v in data.items() if k not in ("orders", "maxToken", "maxChatId")}
        return jsonify(safe)
    return jsonify(data)


@app.route('/api/data', methods=['POST'])
def api_post_data():
    if not is_admin_request():
        return jsonify({"error": "Forbidden"}), 403
    new_data = request.get_json()
    if not new_data:
        return jsonify({"error": "No data"}), 400
    old = load_data()
    old_ids = set(o.get("id") for o in old.get("orders", []))
    save_data(new_data)
    for o in new_data.get("orders", []):
        if o.get("id") not in old_ids:
            notify_async(format_order_message(o))
    return jsonify({"status": "ok"})


@app.route('/api/order', methods=['POST'])
def api_create_order():
    body = request.get_json() or {}
    data = load_data()
    city_name = body.get("city")
    service_id = body.get("service_id")
    city = next((c for c in data.get("cities", []) if c.get("name") == city_name), None)
    if not city:
        return jsonify({"error": "Неизвестное село"}), 400
    allowed = city.get("service_ids") or []
    if allowed and service_id not in allowed:
        return jsonify({"error": "Услуга недоступна в этом селе"}), 400
    orders = data.get("orders", [])
    new_id = max([o.get("id", 0) for o in orders], default=0) + 1
    order = body.get("order") or {}
    order["id"] = new_id
    order["number"] = new_id
    orders.append(order)
    data["orders"] = orders
    save_data(data)
    print(f"[ORDER] Создана заявка #{new_id}: {order.get('city')} / {order.get('service_name')}")
    notify_async(format_order_message(order))
    return jsonify({"status": "ok", "id": new_id, "number": new_id})


@app.route('/api/test-max', methods=['POST'])
def api_test_max():
    if not is_admin_request():
        return jsonify({"ok": False, "error": "Forbidden"}), 403
    body = request.get_json() or {}
    token = (body.get("token") or "").strip()
    chat_id = (body.get("chatId") or "").strip()
    if not token or not chat_id:
        return jsonify({"ok": False, "error": "Заполните токен и ID чата"}), 400
    text = "✅ Тестовое сообщение от приложения заказа услуг. Уведомления настроены!"
    try:
        url = f"{MAX_API_URL}?chat_id={chat_id}"
        payload = json.dumps({"text": text}).encode('utf-8')
        req = urllib.request.Request(
            url,
            data=payload,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"{MAX_AUTH_PREFIX}{token}"
            },
            method="POST"
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            resp_body = resp.read().decode('utf-8', errors='replace')
            print(f"[MAX test] OK: {resp_body[:300]}")
        return jsonify({"ok": True})
    except urllib.error.HTTPError as e:
        err_body = e.read().decode('utf-8', errors='replace') if hasattr(e, 'read') else ''
        print(f"[MAX test HTTP error] {e.code} {e.reason} — {err_body[:500]}")
        return jsonify({"ok": False, "error": f"HTTP {e.code}: {err_body[:200]}"}), 200
    except Exception as e:
        print(f"[MAX test error] {e}")
        return jsonify({"ok": False, "error": str(e)}), 200


HTML_PAGE = r"""<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Заказ услуг</title>
<link rel="manifest" href="/manifest.json">
<meta name="theme-color" content="#2563EB">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-title" content="Заказ услуг">
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<style>
:root {
  --bg: #F3F4F6;
  --card: #FFFFFF;
  --text: #111827;
  --text-muted: #6B7280;
  --border: #E5E7EB;
  --accent: #2563EB;
  --danger: #EF4444;
  --green: #D1FAE5;
  --green-text: #065F46;
  --red-bg: #FEE2E2;
  --red-text: #991B1B;
  --input-bg: #FFFFFF;
  --yellow: #FEF3C7;
  --yellow-text: #92400E;
  --shadow: 0 1px 3px rgba(0,0,0,0.1);
  --gray-bg: #E5E7EB;
  --gray-text: #6B7280;
}
[data-theme="dark"] {
  --bg: #0F172A;
  --card: #1E293B;
  --text: #F1F5F9;
  --text-muted: #94A3B8;
  --border: #334155;
  --accent: #3B82F6;
  --danger: #EF4444;
  --green: #064E3B;
  --green-text: #6EE7B7;
  --red-bg: #7F1D1D;
  --red-text: #FCA5A5;
  --input-bg: #0F172A;
  --yellow: #78350F;
  --yellow-text: #FDE68A;
  --shadow: 0 1px 3px rgba(0,0,0,0.4);
  --gray-bg: #334155;
  --gray-text: #94A3B8;
}
* { box-sizing: border-box; margin: 0; padding: 0; }
body {
  font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
  background: var(--bg);
  color: var(--text);
  min-height: 100vh;
  transition: background 0.2s, color 0.2s;
}
.topbar {
  position: sticky;
  top: 0;
  z-index: 100;
  background: var(--card);
  border-bottom: 1px solid var(--border);
  padding: 10px 12px;
  display: flex;
  gap: 8px;
  align-items: center;
  justify-content: space-between;
}
.brand {
  font-size: 16px;
  font-weight: 700;
  color: var(--text);
}
.theme-btn {
  width: 40px;
  height: 40px;
  border-radius: 10px;
  border: 1px solid var(--border);
  background: var(--card);
  color: var(--text);
  font-size: 18px;
  cursor: pointer;
  display: flex;
  align-items: center;
  justify-content: center;
}
.container {
  max-width: 720px;
  margin: 0 auto;
  padding: 16px 12px 100px;
}
.card {
  background: var(--card);
  border-radius: 14px;
  padding: 16px;
  margin-bottom: 14px;
  box-shadow: var(--shadow);
  border: 1px solid var(--border);
}
.card h3 {
  font-size: 16px;
  margin-bottom: 12px;
  color: var(--text);
}
.step-num {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 26px;
  height: 26px;
  border-radius: 50%;
  background: var(--accent);
  color: #fff;
  font-size: 13px;
  font-weight: 700;
  margin-right: 8px;
}
label {
  display: block;
  font-size: 13px;
  color: var(--text-muted);
  margin-bottom: 6px;
  font-weight: 500;
}
select, input[type="text"], input[type="number"], input[type="tel"], input[type="date"], textarea {
  width: 100%;
  padding: 11px 12px;
  border-radius: 10px;
  border: 1px solid var(--border);
  background: var(--input-bg);
  color: var(--text);
  font-size: 15px;
  outline: none;
  transition: border-color 0.2s;
  -webkit-appearance: none;
  appearance: none;
  font-family: inherit;
}
textarea { resize: vertical; min-height: 70px; }
select:focus, input:focus, textarea:focus { border-color: var(--accent); }
.field { margin-bottom: 12px; }
.btn {
  padding: 11px 18px;
  border-radius: 10px;
  border: none;
  font-size: 15px;
  font-weight: 600;
  cursor: pointer;
  transition: opacity 0.2s;
  background: var(--accent);
  color: #fff;
}
.btn:active { opacity: 0.8; }
.btn-sm { padding: 7px 12px; font-size: 13px; }
.btn-red { background: var(--danger); }
.btn-green { background: #10B981; }
.btn-gray { background: var(--text-muted); }
.btn-outline {
  background: var(--card);
  color: var(--text);
  border: 1px solid var(--border);
}
.slots-grid {
  display: grid;
  grid-template-columns: repeat(4, 1fr);
  gap: 6px;
}
.slot {
  position: relative;
  padding: 9px 2px;
  border-radius: 9px;
  border: 1px solid var(--border);
  background: var(--green);
  color: var(--green-text);
  font-size: 13px;
  font-weight: 600;
  cursor: pointer;
  text-align: center;
  transition: all 0.15s;
  user-select: none;
  min-height: 40px;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
}
.slot:hover { transform: translateY(-1px); }
.slot.busy { background: var(--red-bg); color: var(--red-text); cursor: not-allowed; opacity: 0.8; }
.slot.selected { background: var(--accent); color: #fff; border-color: var(--accent); }
.slot.closed { background: var(--red-bg); color: var(--red-text); cursor: not-allowed; opacity: 0.75; }
.slot.past { background: var(--gray-bg); color: var(--gray-text); cursor: not-allowed; opacity: 0.6; }
.slot.booked { background: var(--red-bg); color: var(--red-text); cursor: pointer; opacity: 0.9; border-color: var(--danger); }
.slot.travel { background: #FEF3C7; color: #92400E; cursor: pointer; border-color: #F59E0B; font-style: italic; }
[data-theme="dark"] .slot.travel { background: #78350F; color: #FDE68A; border-color: #F59E0B; }
.slot .badge {
  position: absolute; top: -5px; right: -3px; color: #fff;
  font-size: 9px; padding: 1px 5px; border-radius: 6px; font-weight: 700;
}
.badge-yellow { background: #F59E0B; }
.badge-orange { background: #EA580C; }
.badge-purple { background: #7C3AED; }
.badge-red { background: #DC2626; }
.slot .sub {
  font-size: 9px; font-weight: 500; opacity: 0.9; margin-top: 1px;
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis; max-width: 100%;
}
.slot.busy .badge, .slot.closed .badge, .slot.past .badge { display: none; }
.slot-closed-blue { background: #DBEAFE; color: #1E40AF; }
.slot-closed-orange { background: #FFEDD5; color: #9A3412; }
.slot-closed-gray { background: #E5E7EB; color: #374151; }
.slot-closed-red { background: #FEE2E2; color: #991B1B; }
[data-theme="dark"] .slot-closed-blue { background: #1E3A8A; color: #BFDBFE; }
[data-theme="dark"] .slot-closed-orange { background: #7C2D12; color: #FED7AA; }
[data-theme="dark"] .slot-closed-gray { background: #334155; color: #CBD5E1; }
[data-theme="dark"] .slot-closed-red { background: #7F1D1D; color: #FCA5A5; }
.info-box {
  background: var(--bg); border-radius: 10px; padding: 12px;
  margin-top: 10px; font-size: 14px; border: 1px solid var(--border);
}
.info-row {
  display: flex; justify-content: space-between; padding: 4px 0;
  font-size: 14px; gap: 8px;
}
.info-row span:last-child { text-align: right; }
.info-row.total {
  font-weight: 700; font-size: 16px; border-top: 1px solid var(--border);
  margin-top: 6px; padding-top: 10px;
}
.hidden { display: none !important; }
.admin-tabs {
  display: flex; gap: 6px; overflow-x: auto; padding-bottom: 4px;
  margin-bottom: 14px; -webkit-overflow-scrolling: touch;
}
.admin-tabs button {
  white-space: nowrap; padding: 9px 16px; border-radius: 10px;
  border: 1px solid var(--border); background: var(--card);
  color: var(--text-muted); font-size: 14px; font-weight: 600;
  cursor: pointer; flex-shrink: 0;
}
.admin-tabs button.active {
  background: var(--accent); color: #fff; border-color: var(--accent);
}
.order-card {
  background: var(--card); border-radius: 12px; padding: 14px;
  margin-bottom: 12px; border: 1px solid var(--border); box-shadow: var(--shadow);
}
.order-head {
  display: flex; justify-content: space-between; align-items: flex-start;
  margin-bottom: 8px; gap: 8px;
}
.order-num { font-weight: 700; font-size: 16px; color: var(--accent); }
.order-date { font-size: 12px; color: var(--text-muted); text-align: right; line-height: 1.4; }
.order-line { font-size: 14px; margin-bottom: 4px; }
.order-line b { font-weight: 600; }
.order-actions { display: flex; gap: 8px; margin-top: 10px; align-items: center; flex-wrap: wrap; }
.contact-btns { display: flex; gap: 6px; margin-top: 8px; flex-wrap: wrap; }
.contact-btns a {
  display: inline-flex; align-items: center; gap: 4px;
  padding: 7px 11px; border-radius: 8px; text-decoration: none;
  font-weight: 600; font-size: 13px; color: #fff;
}
.contact-btns a.call { background: var(--accent); }
.contact-btns a.max { background: #7C3AED; }
.contact-btns a.maps { background: #16A34A; }
.status-badge {
  display: inline-block; padding: 3px 9px; border-radius: 6px;
  font-size: 11px; font-weight: 700; text-transform: uppercase; letter-spacing: 0.3px;
}
.status-pending { background: #FEF3C7; color: #92400E; }
.status-confirmed { background: #D1FAE5; color: #065F46; }
.status-rejected { background: #FEE2E2; color: #991B1B; }
[data-theme="dark"] .status-pending { background: #78350F; color: #FDE68A; }
[data-theme="dark"] .status-confirmed { background: #064E3B; color: #6EE7B7; }
[data-theme="dark"] .status-rejected { background: #7F1D1D; color: #FCA5A5; }
.city-schedule { margin-bottom: 14px; }
.city-head { display: flex; align-items: center; gap: 8px; margin-bottom: 10px; }
.city-head h4 { flex: 1; font-size: 15px; }
.service-card {
  background: var(--card); border-radius: 12px; padding: 14px;
  margin-bottom: 12px; border: 1px solid var(--border); box-shadow: var(--shadow);
}
.service-head { display: flex; justify-content: space-between; align-items: center; margin-bottom: 10px; }
.service-head h4 { font-size: 15px; }
.variant-row {
  display: grid; grid-template-columns: 1fr 80px 70px 70px 30px;
  gap: 6px; margin-bottom: 8px; align-items: center;
}
.variant-row input, .variant-row select { padding: 7px 6px; font-size: 13px; }
.variant-row .del-btn {
  padding: 6px; border-radius: 8px; border: none;
  background: var(--danger); color: #fff; cursor: pointer; font-size: 14px;
}
.row { display: flex; gap: 8px; align-items: center; }
.row input { flex: 1; }
.city-chip {
  display: flex; align-items: center; justify-content: space-between;
  gap: 8px; padding: 9px 12px; background: var(--bg);
  border-radius: 9px; margin-bottom: 6px;
  border: 1px solid var(--border); font-size: 14px; flex-wrap: wrap;
}
.city-chip .city-name { flex: 1; min-width: 80px; }
.city-chip input.fee-input { width: 70px; padding: 6px 8px; font-size: 13px; border-radius: 8px; }
.city-chip .fee-suffix { font-size: 12px; color: var(--text-muted); }
.city-chip button {
  background: var(--danger); color: #fff; border: none;
  border-radius: 6px; width: 24px; height: 24px;
  cursor: pointer; font-size: 14px; flex-shrink: 0;
}
.city-chip button.svc-btn {
  background: var(--accent); width: auto; padding: 4px 8px; font-size: 12px; height: auto;
}
.city-chip button.copy-btn {
  background: var(--text-muted); width: auto; padding: 4px 8px; font-size: 12px; height: auto;
}
.hours-grid { display: grid; grid-template-columns: repeat(6, 1fr); gap: 5px; }
.hour-btn {
  padding: 8px 2px; border-radius: 8px; border: 1px solid var(--border);
  background: var(--card); color: var(--text); font-size: 12px; font-weight: 600;
  cursor: pointer; text-align: center;
}
.hour-btn.active { background: #F59E0B; color: #fff; border-color: #F59E0B; }
.counter {
  display: flex; align-items: center; justify-content: center; gap: 12px;
  background: var(--bg); border-radius: 10px; padding: 10px; border: 1px solid var(--border);
}
.counter button {
  width: 40px; height: 40px; border-radius: 10px; border: none;
  background: var(--accent); color: #fff; font-size: 20px; font-weight: 700;
  cursor: pointer; line-height: 1;
}
.counter button:disabled { background: var(--gray-bg); color: var(--gray-text); cursor: not-allowed; opacity: 0.6; }
.counter .val { font-size: 18px; font-weight: 700; min-width: 60px; text-align: center; }
.toggle-label {
  display: flex; align-items: center; gap: 8px; padding: 10px 12px;
  background: var(--bg); border-radius: 10px; border: 1px solid var(--border);
  cursor: pointer; font-size: 14px; margin-bottom: 12px; user-select: none;
}
.toggle-label input { width: 18px; height: 18px; flex-shrink: 0; }
.photo-btns { display: flex; gap: 8px; margin-top: 8px; flex-wrap: wrap; }
.photo-btns button {
  flex: 1; min-width: 130px; padding: 10px 12px; border-radius: 10px;
  border: 1px solid var(--border); background: var(--card); color: var(--text);
  font-size: 14px; font-weight: 600; cursor: pointer;
}
.thumbs-grid { display: grid; grid-template-columns: repeat(5, 1fr); gap: 6px; margin-top: 10px; }
.thumb {
  position: relative; aspect-ratio: 1; border-radius: 8px; overflow: hidden;
  border: 1px solid var(--border); background: var(--bg);
}
.thumb img { width: 100%; height: 100%; object-fit: cover; display: block; cursor: pointer; }
.thumb .del {
  position: absolute; top: 2px; right: 2px; width: 20px; height: 20px;
  border-radius: 50%; background: rgba(0,0,0,0.65); color: #fff; border: none;
  font-size: 13px; line-height: 1; cursor: pointer; display: flex;
  align-items: center; justify-content: center;
}
.admin-photos { display: grid; grid-template-columns: repeat(4, 1fr); gap: 6px; margin-top: 8px; }
.admin-photos .thumb img { cursor: zoom-in; }
.lightbox {
  position: fixed; inset: 0; background: rgba(0,0,0,0.9); z-index: 1000;
  display: flex; align-items: center; justify-content: center; padding: 20px; cursor: zoom-out;
}
.lightbox img { max-width: 100%; max-height: 100%; object-fit: contain; }
.modal-bg {
  position: fixed; inset: 0; background: rgba(0,0,0,0.6); z-index: 999;
  display: flex; align-items: center; justify-content: center;
  padding: 16px; overflow-y: auto;
}
.modal {
  background: var(--card); border-radius: 14px; padding: 18px;
  max-width: 500px; width: 100%; max-height: 90vh; overflow-y: auto;
  border: 1px solid var(--border);
}
.modal h3 { font-size: 16px; margin-bottom: 12px; }
.day-picker { display: flex; gap: 4px; margin-bottom: 8px; flex-wrap: wrap; }
.day-picker button {
  padding: 6px 10px; border-radius: 8px; border: 1px solid var(--border);
  background: var(--card); color: var(--text); font-size: 12px; font-weight: 600;
  cursor: pointer; flex: 1; min-width: 40px;
}
.day-picker button.active { background: var(--accent); color: #fff; border-color: var(--accent); }
.color-pick { display: flex; gap: 6px; flex-wrap: wrap; margin-top: 4px; }
.color-pick button {
  width: 32px; height: 32px; border-radius: 8px; border: 2px solid transparent;
  cursor: pointer; padding: 0;
}
.color-pick button.active { border-color: var(--text); }
.color-pick .c-yellow { background: #F59E0B; }
.color-pick .c-orange { background: #EA580C; }
.color-pick .c-purple { background: #7C3AED; }
.color-pick .c-red { background: #DC2626; }
.color-pick .c-blue { background: #3B82F6; }
.color-pick .c-gray { background: #6B7280; }
.coef-card {
  border: 1px solid var(--border); border-radius: 10px;
  padding: 12px; margin-bottom: 10px; background: var(--bg);
}
.coef-card .head { display: flex; gap: 8px; align-items: center; margin-bottom: 8px; }
.coef-card .head input.name { flex: 1; }
.coef-card .head input.mult { width: 70px; }
.coef-card .head button {
  background: var(--danger); color: #fff; border: none;
  border-radius: 6px; width: 24px; height: 24px; cursor: pointer; font-size: 14px;
}
.coef-card .sub-label { font-size: 12px; color: var(--text-muted); margin-top: 8px; margin-bottom: 4px; }
.status-card {
  border: 1px solid var(--border); border-radius: 10px;
  padding: 12px; margin-bottom: 10px; background: var(--bg);
}
.status-card .head { display: flex; gap: 8px; align-items: center; margin-bottom: 8px; }
.status-card .head input { flex: 1; }
.status-card .head button {
  background: var(--danger); color: #fff; border: none;
  border-radius: 6px; width: 24px; height: 24px; cursor: pointer; font-size: 14px;
}
.success-card {
  background: var(--card); border-radius: 16px; padding: 24px 18px;
  border: 2px solid var(--green); text-align: center; margin-bottom: 14px;
}
.success-card h2 { font-size: 22px; margin-bottom: 12px; color: var(--green-text); }
.success-icon { font-size: 56px; margin-bottom: 8px; }
.success-details {
  text-align: left; background: var(--bg); border-radius: 12px;
  padding: 14px; margin: 16px 0; border: 1px solid var(--border); font-size: 14px;
}
.success-details .row-item { padding: 5px 0; display: flex; justify-content: space-between; gap: 8px; }
.success-details .row-item b { text-align: right; }
@media (max-width: 480px) {
  .variant-row { grid-template-columns: 1fr 60px 55px 55px 26px; gap: 4px; }
  .variant-row input, .variant-row select { font-size: 12px; padding: 6px 4px; }
  .slots-grid { grid-template-columns: repeat(4, 1fr); gap: 5px; }
  .slot { font-size: 12px; padding: 6px 1px; min-height: 38px; }
  .slot .sub { font-size: 8px; }
  .thumbs-grid { grid-template-columns: repeat(4, 1fr); }
  .admin-photos { grid-template-columns: repeat(3, 1fr); }
}
</style>
</head>
<body>
<div class="topbar">
  <div class="brand" id="brandTitle">Заказ услуг</div>
  <button class="theme-btn" onclick="toggleTheme()" id="themeBtn">🌙</button>
</div>

<div class="container" id="clientView"></div>
<div class="container hidden" id="adminView"></div>
<div id="modalRoot"></div>

<script>
const IS_ADMIN = __IS_ADMIN__;
const ADMIN_TOKEN = "__ADMIN_TOKEN__";

let DATA = null;
let THEME = localStorage.getItem('theme') || 'light';
let CLIENT = {
  city: '', serviceId: '', variantId: '', area: 0, thickness: 0, qty: 1,
  date: '', startHour: null, selectedHours: [],
  name: '', phone: '', address: '',
  unknownVolume: false, manualHours: 1, taskDesc: '',
  photos: []
};
let SUCCESS_ORDER = null;
let ADMIN = {
  tab: 'orders', scheduleDate: '', serviceNewName: '',
  weeklyDay: 0, maxToken: '', maxChatId: '',
  copyBuffer: null, pollTimer: null, lastOrderCount: -1
};
let MOVE_ORDER = null;

document.documentElement.setAttribute('data-theme', THEME);
function updateThemeBtn() {
  const b = document.getElementById('themeBtn');
  if (b) b.textContent = THEME === 'dark' ? '☀️' : '🌙';
}
updateThemeBtn();

function toggleTheme() {
  THEME = THEME === 'dark' ? 'light' : 'dark';
  document.documentElement.setAttribute('data-theme', THEME);
  localStorage.setItem('theme', THEME);
  updateThemeBtn();
}

function tomorrowStr() {
  const d = new Date(); d.setDate(d.getDate() + 1);
  return d.toISOString().split('T')[0];
}
function todayStr() { return new Date().toISOString().split('T')[0]; }
function fmtDate(s) {
  if (!s) return '';
  const [y, m, d] = s.split('-');
  return d + '.' + m + '.' + y;
}
function dayOfWeek(dateStr) {
  const [y, m, d] = dateStr.split('-').map(Number);
  return new Date(y, m - 1, d).getDay();
}
function escapeHtml(s) {
  return String(s || '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
}
function phoneDigits(p) { return (p || '').replace(/\D/g, ''); }

async function loadData() {
  const res = await fetch('/api/data', {
    headers: IS_ADMIN ? {'X-Admin-Token': ADMIN_TOKEN} : {}
  });
  const d = await res.json();
  d.coefficients = d.coefficients || [];
  d.slot_statuses = d.slot_statuses || [];
  d.weekly_schedule = d.weekly_schedule || {};
  d.cities = d.cities || [];
  d.orders = d.orders || [];
  d.services = d.services || [];
  d.schedule = d.schedule || {};
  d.service_templates = d.service_templates || [];
  d.maxToken = d.maxToken || "";
  d.maxChatId = d.maxChatId || "";
  DATA = d;
  ADMIN.maxToken = d.maxToken;
  ADMIN.maxChatId = d.maxChatId;
}
async function saveData() {
  await fetch('/api/data', {
    method: 'POST',
    headers: {'Content-Type': 'application/json', 'X-Admin-Token': ADMIN_TOKEN},
    body: JSON.stringify(DATA)
  });
}
async function submitOrderApi(order) {
  const res = await fetch('/api/order', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({
      city: order.city,
      service_id: order.service_id,
      order: order
    })
  });
  return await res.json();
}

function getService(id) { return DATA.services.find(s => s.id === id); }
function getVariant(sid, vid) {
  const s = getService(sid);
  return s ? s.variants.find(v => v.id === vid) : null;
}
function getCityObj(name) {
  return DATA.cities.find(c => c.name === name) || {name: name, fee: 0, travel_hours: 1, service_ids: []};
}
function getCityFee(name) { return getCityObj(name).fee || 0; }
function getTravelHours(cityName) {
  const c = DATA.cities.find(x => x.name === cityName);
  return (c && c.travel_hours) ? parseInt(c.travel_hours) || 1 : 1;
}
function getAvailableServices(cityName) {
  const city = getCityObj(cityName);
  const ids = city.service_ids || [];
  if (!ids.length) return DATA.services;
  return DATA.services.filter(s => ids.includes(s.id));
}
function unitLabel(u) {
  return { m3: '₽/м³', m2: '₽/м²', h: '₽/ч', sht: '₽/шт' }[u] || u;
}
function isUnknownVolumeMode() {
  const v = getVariant(CLIENT.serviceId, CLIENT.variantId);
  if (!v) return false;
  if (v.unit !== 'm3' && v.unit !== 'm2') return false;
  return CLIENT.unknownVolume;
}
function isManualTaskMode() {
  const v = getVariant(CLIENT.serviceId, CLIENT.variantId);
  if (!v) return false;
  return v.unit === 'h' || v.unit === 'sht';
}
function isCustomTask() { return CLIENT.serviceId === 'custom'; }
function calcVolume() {
  const v = getVariant(CLIENT.serviceId, CLIENT.variantId);
  if (!v) return 0;
  if (v.unit === 'm3') return CLIENT.area * (CLIENT.thickness / 100);
  if (v.unit === 'm2') return CLIENT.area;
  return CLIENT.qty;
}
function calcHours() {
  const v = getVariant(CLIENT.serviceId, CLIENT.variantId);
  if (!v) return 1;
  if (isUnknownVolumeMode()) return CLIENT.manualHours;
  if (isManualTaskMode()) return CLIENT.manualHours;
  const vol = calcVolume();
  const norm = v.norm || 1;
  return Math.max(1, Math.ceil(vol / norm));
}
function coefficientFor(hour, day) {
  const coefs = DATA.coefficients || [];
  for (const c of coefs) {
    const hours = c.hours || [];
    const days = c.days || [];
    if (hours.includes(hour) && days.includes(day)) return c;
  }
  return null;
}
function multiplierFor(hour, day) {
  const c = coefficientFor(hour, day);
  return c ? (parseFloat(c.multiplier) || 1) : 1;
}
function getSlotStatusById(id) {
  return (DATA.slot_statuses || []).find(s => s.id === id);
}
function getDaySlots(date) {
  const day = dayOfWeek(date);
  const result = {};
  for (let h = 5; h <= 23; h++) result[h] = {type: 'free'};
  const wk = 'd' + day;
  if (DATA.weekly_schedule && DATA.weekly_schedule[wk]) {
    for (let h = 5; h <= 23; h++) {
      if (DATA.weekly_schedule[wk][h]) {
        result[h] = {type: 'closed', statusId: DATA.weekly_schedule[wk][h]};
      }
    }
  }
  if (DATA.schedule && DATA.schedule[date]) {
    const sc = DATA.schedule[date];
    for (let h = 5; h <= 23; h++) {
      if (sc[h] === 'closed') {
        result[h] = {type: 'closed', statusId: sc[h + '_status'] || null};
      } else if (sc[h] && sc[h].statusId) {
        result[h] = {type: 'closed', statusId: sc[h].statusId};
      }
    }
  }
  DATA.orders.forEach(o => {
    if (o.date === date) {
      for (let h = o.start_hour; h < o.end_hour; h++) {
        result[h] = {type: 'busy', order: o};
      }
      const travel = o.travel_hours || 1;
      for (let th = o.end_hour; th < o.end_hour + travel; th++) {
        if (th >= 5 && th <= 23 && (result[th].type === 'free' || result[th].type === 'closed')) {
          result[th] = {type: 'travel', order: o};
        }
      }
    }
  });
  if (date === todayStr()) {
    const nowHour = new Date().getHours();
    for (let h = 5; h <= 23; h++) {
      if (h <= nowHour && result[h].type === 'free') result[h] = {type: 'past'};
    }
  }
  return result;
}

function calcTotal() {
  const v = getVariant(CLIENT.serviceId, CLIENT.variantId);
  if (!v) return {base: 0, coef: 0, total: 0, hours: 1, volume: 0, nightApplied: false, minApplied: false, fee: 0, coefInfo: ''};
  const hours = calcHours();
  const day = CLIENT.date ? dayOfWeek(CLIENT.date) : 0;
  let base = 0, coefAdd = 0, nightApplied = false, coefInfo = '';

  if (v.unit === 'h') {
    if (CLIENT.startHour === null) {
      base = v.price * hours;
    } else {
      let sum = 0;
      let usedCoef = null;
      for (let i = 0; i < hours; i++) {
        const h = CLIENT.startHour + i;
        const m = multiplierFor(h, day);
        sum += v.price * m;
        if (m > 1) {
          nightApplied = true;
          if (!usedCoef) usedCoef = coefficientFor(h, day);
        }
      }
      base = sum;
      if (usedCoef) coefInfo = usedCoef.name + ' ×' + usedCoef.multiplier;
    }
  } else if (isUnknownVolumeMode()) {
    base = DATA.min_order;
    if (CLIENT.startHour !== null) {
      let coefSum = 0;
      for (let i = 0; i < hours; i++) {
        const h = CLIENT.startHour + i;
        const m = multiplierFor(h, day);
        coefSum += (m - 1);
      }
      if (coefSum > 0) {
        nightApplied = true;
        coefAdd = DATA.min_order * (coefSum / hours);
        const c = coefficientFor(CLIENT.startHour, day);
        if (c) coefInfo = c.name + ' ×' + c.multiplier;
      }
    }
  } else {
    const vol = calcVolume();
    base = vol * v.price;
    if (CLIENT.startHour !== null) {
      let coefSum = 0;
      let usedCoef = null;
      for (let i = 0; i < hours; i++) {
        const h = CLIENT.startHour + i;
        const m = multiplierFor(h, day);
        coefSum += (m - 1);
        if (m > 1 && !usedCoef) usedCoef = coefficientFor(h, day);
      }
      if (coefSum > 0) {
        nightApplied = true;
        coefAdd = base * (coefSum / hours);
        if (usedCoef) coefInfo = usedCoef.name + ' ×' + usedCoef.multiplier;
      }
    }
  }
  let subtotal = base + coefAdd;
  let minApplied = false;
  if (DATA.min_order > 0 && subtotal < DATA.min_order) {
    subtotal = DATA.min_order;
    minApplied = true;
  }
  const fee = getCityFee(CLIENT.city);
  const total = Math.round(subtotal) + fee;
  return {base, coef: coefAdd, total, hours, volume: calcVolume(), nightApplied, minApplied, fee, coefInfo};
}

function findContiguousFree(slots, start, n) {
  if (start < 5 || start + n - 1 > 23) return false;
  for (let i = 0; i < n; i++) {
    if (slots[start + i].type !== 'free') return false;
  }
  return true;
}

function formatPhone(raw) {
  let digits = (raw || '').replace(/\D/g, '');
  if (digits.length === 0) return '';
  if (digits[0] === '8') digits = '7' + digits.slice(1);
  if (digits[0] !== '7') digits = '7' + digits;
  digits = digits.slice(0, 11);
  let res = '+7';
  if (digits.length > 1) res += ' (' + digits.slice(1, 4);
  if (digits.length >= 5) res += ') ' + digits.slice(4, 7);
  if (digits.length >= 8) res += '-' + digits.slice(7, 9);
  if (digits.length >= 10) res += '-' + digits.slice(9, 11);
  return res;
}
function onPhoneInput(el) {
  const f = formatPhone(el.value);
  el.value = f;
  CLIENT.phone = f;
}

function compressImage(file, maxW, quality) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = e => {
      const img = new Image();
      img.onload = () => {
        let w = img.width, h = img.height;
        if (w > maxW) { h = h * (maxW / w); w = maxW; }
        const canvas = document.createElement('canvas');
        canvas.width = w; canvas.height = h;
        const ctx = canvas.getContext('2d');
        ctx.drawImage(img, 0, 0, w, h);
        resolve(canvas.toDataURL('image/jpeg', quality));
      };
      img.onerror = reject;
      img.src = e.target.result;
    };
    reader.onerror = reject;
    reader.readAsDataURL(file);
  });
}
async function handlePhotos(fileList) {
  const maxTotal = 5;
  const files = Array.from(fileList || []);
  for (const f of files) {
    if (CLIENT.photos.length >= maxTotal) { alert('Максимум 5 фото'); break; }
    if (!f.type.startsWith('image/')) continue;
    try {
      const dataUrl = await compressImage(f, 1000, 0.7);
      CLIENT.photos.push(dataUrl);
    } catch (e) { console.error(e); }
  }
  renderClient();
}
function removePhoto(idx) { CLIENT.photos.splice(idx, 1); renderClient(); }
function triggerCamera() { const el = document.getElementById('cameraInput'); if (el) el.click(); }
function triggerGallery() { const el = document.getElementById('galleryInput'); if (el) el.click(); }
function openLightbox(src) {
  const lb = document.createElement('div');
  lb.className = 'lightbox';
  lb.onclick = () => lb.remove();
  const img = document.createElement('img');
  img.src = src;
  lb.appendChild(img);
  document.body.appendChild(lb);
}

function handleServiceChange(val) {
  CLIENT.serviceId = val;
  const s = getService(val);
  if (s && s.variants.length) CLIENT.variantId = s.variants[0].id;
  CLIENT.startHour = null;
  CLIENT.selectedHours = [];
  CLIENT.unknownVolume = false;
  CLIENT.manualHours = 1;
  CLIENT.photos = [];
  renderClient();
}
function handleVariantChange(val) {
  CLIENT.variantId = val;
  CLIENT.startHour = null;
  CLIENT.selectedHours = [];
  CLIENT.unknownVolume = false;
  CLIENT.manualHours = 1;
  renderClient();
}
function handleCityChange(val) {
  CLIENT.city = val;
  CLIENT.startHour = null;
  CLIENT.selectedHours = [];
  renderClient();
}
function handleAreaChange(val) { CLIENT.area = parseFloat(val) || 0; CLIENT.startHour = null; renderClient(); }
function handleThicknessChange(val) { CLIENT.thickness = parseFloat(val) || 0; CLIENT.startHour = null; renderClient(); }
function handleQtyChange(val) { CLIENT.qty = parseFloat(val) || 1; CLIENT.startHour = null; renderClient(); }
function handleUnknownVolumeChange(checked) {
  CLIENT.unknownVolume = checked;
  CLIENT.startHour = null;
  CLIENT.selectedHours = [];
  CLIENT.manualHours = 1;
  renderClient();
}
function handleDateChange(val) {
  CLIENT.date = val;
  CLIENT.startHour = null;
  CLIENT.selectedHours = [];
  renderClient();
}
function handleTaskDescChange(val) { CLIENT.taskDesc = val; }
function handleNameChange(val) { CLIENT.name = val; }
function handleAddressChange(val) { CLIENT.address = val; }

function changeManualHours(delta) {
  let maxH = 5;
  let nh = CLIENT.manualHours + delta;
  if (nh < 1) nh = 1;
  if (nh > maxH) nh = maxH;
  CLIENT.manualHours = nh;
  CLIENT.startHour = null;
  CLIENT.selectedHours = [];
  renderClient();
}

function pickStartHour(h) {
  const slots = getDaySlots(CLIENT.date);
  if (slots[h].type !== 'free') return;
  const needed = calcHours();
  const travel = getTravelHours(CLIENT.city);
  if (!findContiguousFree(slots, h, needed + travel)) {
    alert(`Недоступно ${needed} ч. работы + ${travel} ч. дороги подряд (итого ${needed + travel} ч.), выберите другой стартовый час`);
    return;
  }
  CLIENT.startHour = h;
  CLIENT.selectedHours = [];
  for (let i = 0; i < needed; i++) CLIENT.selectedHours.push(h + i);
  renderClient();
}

function renderSlotHtml(h, slots, selectedArr, day, options) {
  const st = slots[h];
  const selected = selectedArr.includes(h);
  const coef = coefficientFor(h, day);
  let cls = 'slot';
  let sub = '';
  let badge = '';
  let onclick = '';
  if (options.mode === 'client') {
    if (st.type === 'busy' || st.type === 'past') cls += ' busy';
    if (st.type === 'closed') {
      cls += ' closed';
      if (st.statusId) {
        const s = getSlotStatusById(st.statusId);
        if (s) { cls += ' slot-closed-' + s.color; sub = s.label; }
      }
    }
    if (st.type === 'travel') {
      cls += ' travel';
      sub = '🚗 Дорога #' + st.order.number;
    }
    if (st.type === 'past') cls += ' past';
    if (selected) cls += ' selected';
    onclick = `pickStartHour(${h})`;
  } else {
    if (st.type === 'busy') {
      cls += ' busy booked';
      const o = st.order;
      sub = '#' + o.number + ' ' + (o.city || '');
      onclick = `openMoveOrder(${o.id})`;
    } else if (st.type === 'travel') {
      cls += ' travel';
      const o = st.order;
      sub = '🚗 #' + o.number;
      onclick = `openMoveOrder(${o.id})`;
    } else if (st.type === 'closed') {
      cls += ' closed';
      if (st.statusId) {
        const s = getSlotStatusById(st.statusId);
        if (s) { cls += ' slot-closed-' + s.color; sub = s.label; }
      }
      onclick = `openSlotStatusMenu(${h})`;
    } else if (st.type === 'past') {
      cls += ' past';
      onclick = '';
    } else {
      onclick = `toggleSlot(${h})`;
    }
  }
  if (coef && (st.type === 'free' || st.type === 'busy' || st.type === 'travel')) {
    badge = `<span class="badge badge-${coef.color}">×${coef.multiplier}</span>`;
  }
  return `<div class="${cls}" onclick="${onclick}">${h}:00${badge}${sub ? '<div class="sub">' + escapeHtml(sub) + '</div>' : ''}</div>`;
}

function renderClient() {
  if (!DATA) return;
  if (SUCCESS_ORDER) { renderSuccessScreen(); return; }
  if (!CLIENT.city) CLIENT.city = DATA.cities[0]?.name || '';
  if (!CLIENT.date) CLIENT.date = tomorrowStr();
  const avail = getAvailableServices(CLIENT.city);
  if (!avail.some(s => s.id === CLIENT.serviceId)) {
    CLIENT.serviceId = avail[0]?.id || '';
    CLIENT.variantId = getService(CLIENT.serviceId)?.variants[0]?.id || '';
    CLIENT.startHour = null;
    CLIENT.selectedHours = [];
  }
  if (!CLIENT.variantId) CLIENT.variantId = getService(CLIENT.serviceId)?.variants[0]?.id || '';

  const v = getVariant(CLIENT.serviceId, CLIENT.variantId);
  const service = getService(CLIENT.serviceId);
  const day = CLIENT.date ? dayOfWeek(CLIENT.date) : 0;
  const travelH = getTravelHours(CLIENT.city);

  let html = '<h2 style="margin-bottom:14px;font-size:18px;">Оформление заказа</h2>';

  html += '<div class="card"><h3><span class="step-num">1</span>Локация и услуга</h3>';
  html += '<div class="field"><label>Населённый пункт</label><select id="selCity" onchange="handleCityChange(this.value)">';
  DATA.cities.forEach(c => {
    const label = c.fee > 0 ? `${c.name} (+${c.fee} ₽ выезд)` : c.name;
    html += `<option value="${escapeHtml(c.name)}" ${c.name === CLIENT.city ? 'selected' : ''}>${escapeHtml(label)}</option>`;
  });
  html += '</select></div>';
  html += '<div class="field"><label>Категория услуги</label><select id="selService" onchange="handleServiceChange(this.value)">';
  avail.forEach(s => {
    html += `<option value="${s.id}" ${s.id === CLIENT.serviceId ? 'selected' : ''}>${escapeHtml(s.name)}</option>`;
  });
  html += '</select></div>';
  if (service && service.variants.length > 1) {
    html += '<div class="field"><label>Вариант</label><select id="selVariant" onchange="handleVariantChange(this.value)">';
    service.variants.forEach(vr => {
      html += `<option value="${vr.id}" ${vr.id === CLIENT.variantId ? 'selected' : ''}>${escapeHtml(vr.name)} — ${vr.price} ${unitLabel(vr.unit)}</option>`;
    });
    html += '</select></div>';
  } else if (service) {
    const vr = service.variants[0];
    let normText;
    if (vr.unit === 'h') normText = 'макс. 5 ч.';
    else if (vr.unit === 'sht') normText = 'ед./ч: ' + vr.norm;
    else normText = 'норма ' + vr.norm + ' ед./ч';
    html += `<div class="info-box">${escapeHtml(vr.name)} — <b>${vr.price} ${unitLabel(vr.unit)}</b>, ${normText}</div>`;
  }
  html += '</div>';

  if (v) {
    html += '<div class="card"><h3><span class="step-num">2</span>Параметры и объём</h3>';
    const isVolUnit = v.unit === 'm3' || v.unit === 'm2';
    const isManual = isManualTaskMode();

    if (isVolUnit) {
      html += `<label class="toggle-label">
        <input type="checkbox" ${CLIENT.unknownVolume ? 'checked' : ''} onchange="handleUnknownVolumeChange(this.checked)">
        <span>Не знаю точный объём (выбрать время вручную)</span>
      </label>`;
    }

    if (isVolUnit && !CLIENT.unknownVolume) {
      if (v.unit === 'm3') {
        html += `<div class="field"><label>Площадь (м²)</label><input type="number" id="inpArea" value="${CLIENT.area}" onchange="handleAreaChange(this.value)"></div>`;
        html += `<div class="field"><label>Толщина слоя (см)</label><input type="number" id="inpThick" value="${CLIENT.thickness}" onchange="handleThicknessChange(this.value)"></div>`;
        html += `<div class="info-box">Объём: <b>${calcVolume().toFixed(2)} м³</b></div>`;
      } else {
        html += `<div class="field"><label>Площадь (м²)</label><input type="number" id="inpArea" value="${CLIENT.area}" onchange="handleAreaChange(this.value)"></div>`;
      }
    } else if (isVolUnit && CLIENT.unknownVolume) {
      html += `<div class="info-box" style="background:var(--yellow);color:var(--yellow-text);border-color:var(--yellow);">Объём не указан — оценка на месте. Выберите примерное время работы (1–5 ч.)</div>`;
      html += `<div class="field" style="margin-top:12px;"><label>Время работы</label>
        <div class="counter">
          <button onclick="changeManualHours(-1)" ${CLIENT.manualHours <= 1 ? 'disabled' : ''}>−</button>
          <div class="val">${CLIENT.manualHours} ч.</div>
          <button onclick="changeManualHours(1)" ${CLIENT.manualHours >= 5 ? 'disabled' : ''}>+</button>
        </div>
      </div>`;
    } else if (isManual) {
      if (v.unit === 'h') {
        html += `<div class="field"><label>Опишите задачу</label><textarea id="taskDesc" placeholder="Например: распилить 2 кубометра дров..." onchange="handleTaskDescChange(this.value)">${escapeHtml(CLIENT.taskDesc)}</textarea></div>`;
        html += `<div class="field"><label>Количество часов (от 1 до 5 ч.)</label>
          <div class="counter">
            <button onclick="changeManualHours(-1)" ${CLIENT.manualHours <= 1 ? 'disabled' : ''}>−</button>
            <div class="val">${CLIENT.manualHours} ч.</div>
            <button onclick="changeManualHours(1)" ${CLIENT.manualHours >= 5 ? 'disabled' : ''}>+</button>
          </div>
        </div>`;
      } else {
        html += `<div class="field"><label>Опишите задачу</label><textarea id="taskDesc" onchange="handleTaskDescChange(this.value)">${escapeHtml(CLIENT.taskDesc)}</textarea></div>`;
        html += `<div class="field"><label>Количество (шт.)</label><input type="number" id="inpQty" value="${CLIENT.qty}" onchange="handleQtyChange(this.value)"></div>`;
      }
    }

    if (isCustomTask()) {
      html += `<div class="field" style="margin-top:8px;">
        <label>Фото (до 5 шт.)</label>
        <div class="photo-btns">
          <button type="button" onclick="triggerCamera()">📷 Сделать фото</button>
          <button type="button" onclick="triggerGallery()">🖼️ Из галереи</button>
        </div>
        <input type="file" id="cameraInput" accept="image/*" capture="environment" class="hidden" onchange="handlePhotos(this.files); this.value='';">
        <input type="file" id="galleryInput" accept="image/*" multiple class="hidden" onchange="handlePhotos(this.files); this.value='';">
      </div>`;
      if (CLIENT.photos.length > 0) {
        html += '<div class="thumbs-grid">';
        CLIENT.photos.forEach((p, i) => {
          html += `<div class="thumb"><img src="${p}" onclick="openLightbox(this.src)"><button class="del" onclick="removePhoto(${i})">×</button></div>`;
        });
        html += '</div>';
      }
    }

    const h = calcHours();
    let hoursLabel;
    if (isVolUnit && !CLIENT.unknownVolume) hoursLabel = `Расчётное время работы: ${h} ч. (+${travelH} ч. на дорогу)`;
    else if (isVolUnit && CLIENT.unknownVolume) hoursLabel = `Забронировано: ${h} ч. (+${travelH} ч. на дорогу)`;
    else hoursLabel = `Выбрано: ${h} ч. (+${travelH} ч. на дорогу)`;
    html += `<div class="info-box" style="background:var(--accent);color:#fff;margin-top:10px;"><b>${hoursLabel}</b></div>`;
    html += '</div>';
  }

  html += '<div class="card"><h3><span class="step-num">3</span>Дата и время</h3>';
  html += `<div class="field"><label>Дата</label><input type="date" id="inpDate" value="${CLIENT.date}" onchange="handleDateChange(this.value)"></div>`;
  const slots = getDaySlots(CLIENT.date);
  const neededHours = calcHours();
  html += '<div class="slots-grid">';
  for (let h = 5; h <= 23; h++) {
    html += renderSlotHtml(h, slots, CLIENT.selectedHours, day, {mode: 'client'});
  }
  html += '</div>';
  if (CLIENT.startHour !== null) {
    html += `<div class="info-box">Выбрано: <b>${CLIENT.startHour}:00 – ${CLIENT.startHour + neededHours}:00</b> (${neededHours} ч.), затем 🚗 дорога ${travelH} ч. (до ${Math.min(CLIENT.startHour + neededHours + travelH, 23)}:00)</div>`;
  }
  html += '</div>';

  const calc = calcTotal();
  html += '<div class="card"><h3><span class="step-num">4</span>Контакты и подтверждение</h3>';
  html += `<div class="field"><label>Ваше имя *</label><input type="text" id="inpName" value="${escapeHtml(CLIENT.name)}" onchange="handleNameChange(this.value)"></div>`;
  html += `<div class="field"><label>Телефон *</label><input type="tel" id="inpPhone" value="${escapeHtml(CLIENT.phone)}" oninput="onPhoneInput(this)" onchange="onPhoneInput(this)" placeholder="+7 (999) 000-00-00"></div>`;
  html += `<div class="field"><label>Адрес</label><input type="text" id="inpAddr" value="${escapeHtml(CLIENT.address)}" onchange="handleAddressChange(this.value)"></div>`;

  html += '<div class="info-box">';
  html += `<div class="info-row"><span>Услуга</span><span>${service ? escapeHtml(service.name) : ''} / ${v ? escapeHtml(v.name) : ''}</span></div>`;
  if (v) {
    if (isUnknownVolumeMode()) {
      html += `<div class="info-row"><span>Объём</span><span>Не указан (оценка на месте)</span></div>`;
    } else if (isManualTaskMode() && v.unit === 'h') {
      if (CLIENT.taskDesc) html += `<div class="info-row"><span>Задача</span><span>${escapeHtml(CLIENT.taskDesc)}</span></div>`;
    } else if (v.unit === 'm3') {
      html += `<div class="info-row"><span>Параметры</span><span>${CLIENT.area}м² / ${CLIENT.thickness}см</span></div>`;
    } else if (v.unit === 'm2') {
      html += `<div class="info-row"><span>Площадь</span><span>${CLIENT.area} м²</span></div>`;
    } else if (v.unit === 'sht') {
      html += `<div class="info-row"><span>Количество</span><span>${CLIENT.qty} шт.</span></div>`;
    }
  }
  html += `<div class="info-row"><span>Длительность</span><span>${calc.hours} ч. + ${travelH} ч. дорога</span></div>`;
  if (!isUnknownVolumeMode()) {
    html += `<div class="info-row"><span>Базовая стоимость</span><span>${Math.round(calc.base)} ₽</span></div>`;
  } else {
    html += `<div class="info-row"><span>Минимальная сумма заказа</span><span>${DATA.min_order} ₽</span></div>`;
  }
  if (calc.coef > 0) {
    html += `<div class="info-row"><span>Наценка (${calc.coefInfo || 'коэффициент'})</span><span>+${Math.round(calc.coef)} ₽</span></div>`;
  }
  if (calc.minApplied && !isUnknownVolumeMode()) {
    html += `<div class="info-row"><span>Применена минимальная сумма заказа: ${DATA.min_order} ₽</span><span></span></div>`;
  }
  if (calc.fee > 0) {
    html += `<div class="info-row"><span>Выезд в ${escapeHtml(CLIENT.city)}</span><span>+${calc.fee} ₽</span></div>`;
  }
  html += `<div class="info-row total"><span>Итого</span><span>${calc.total} ₽</span></div>`;
  html += '</div>';

  html += '<button class="btn" style="width:100%;margin-top:12px;" onclick="submitOrder()">Оформить заявку</button>';
  html += '</div>';

  document.getElementById('clientView').innerHTML = html;
}

function renderSuccessScreen() {
  const o = SUCCESS_ORDER;
  if (!o) return;
  const day = dayOfWeek(o.date);
  const dayNames = ['Воскресенье', 'Понедельник', 'Вторник', 'Среда', 'Четверг', 'Пятница', 'Суббота'];
  let html = '<div class="success-card">';
  html += '<div class="success-icon">✅</div>';
  html += `<h2>Заявка #${o.number} принята!</h2>`;
  html += '<div style="color:var(--text-muted);margin-bottom:14px;">Мы свяжемся с вами для подтверждения</div>';
  html += '<div class="success-details">';
  html += `<div class="row-item"><span>Услуга</span><b>${escapeHtml(o.service_name)} / ${escapeHtml(o.variant_name)}</b></div>`;
  html += `<div class="row-item"><span>Село</span><b>${escapeHtml(o.city)}</b></div>`;
  if (o.address) html += `<div class="row-item"><span>Адрес</span><b>${escapeHtml(o.address)}</b></div>`;
  html += `<div class="row-item"><span>Дата</span><b>${fmtDate(o.date)} (${dayNames[day]})</b></div>`;
  html += `<div class="row-item"><span>Время визита</span><b>${o.start_hour}:00 – ${o.end_hour}:00</b></div>`;
  html += `<div class="row-item"><span>Дорога</span><b>+${o.travel_hours || 1} ч. (до ${o.travel_end || (o.end_hour + (o.travel_hours || 1))}:00)</b></div>`;
  if (o.task_desc) html += `<div class="row-item"><span>Задача</span><b>${escapeHtml(o.task_desc)}</b></div>`;
  html += `<div class="row-item" style="border-top:1px solid var(--border);margin-top:8px;padding-top:10px;"><span>Итого</span><b style="color:var(--accent);font-size:17px;">${o.total} ₽</b></div>`;
  html += '</div>';
  html += '<button class="btn" style="width:100%;margin-bottom:8px;" id="copyBtn" onclick="copyOrderToClipboard()">📋 Скопировать данные заявки</button>';
  html += '<button class="btn btn-outline" style="width:100%;" onclick="newOrder()">Оформить ещё один заказ</button>';
  html += '</div>';
  document.getElementById('clientView').innerHTML = html;
}

function copyOrderToClipboard() {
  const o = SUCCESS_ORDER;
  if (!o) return;
  const day = dayOfWeek(o.date);
  const dayNames = ['Воскресенье', 'Понедельник', 'Вторник', 'Среда', 'Четверг', 'Пятница', 'Суббота'];
  const text = `Заявка #${o.number}\n` +
    `Услуга: ${o.service_name} / ${o.variant_name}\n` +
    `Село: ${o.city}\n` +
    (o.address ? `Адрес: ${o.address}\n` : '') +
    `Дата: ${fmtDate(o.date)} (${dayNames[day]})\n` +
    `Время визита: ${o.start_hour}:00 – ${o.end_hour}:00\n` +
    `Дорога: +${o.travel_hours || 1} ч.\n` +
    (o.task_desc ? `Задача: ${o.task_desc}\n` : '') +
    `Итого: ${o.total} ₽`;
  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(text).then(() => {
      const btn = document.getElementById('copyBtn');
      if (btn) {
        btn.textContent = '✅ Скопировано в буфер';
        setTimeout(() => { if (btn) btn.textContent = '📋 Скопировать данные заявки'; }, 2000);
      }
    }).catch(() => { alert('Не удалось скопировать. Текст:\n\n' + text); });
  } else {
    alert('Текст заказа:\n\n' + text);
  }
}

function newOrder() {
  SUCCESS_ORDER = null;
  CLIENT.startHour = null;
  CLIENT.selectedHours = [];
  CLIENT.name = ''; CLIENT.phone = ''; CLIENT.address = '';
  CLIENT.taskDesc = ''; CLIENT.unknownVolume = false; CLIENT.manualHours = 1;
  CLIENT.photos = [];
  renderClient();
}

async function submitOrder() {
  if (!CLIENT.name || CLIENT.name.trim().length < 2) { alert('Введите имя (минимум 2 символа)'); return; }
  if (phoneDigits(CLIENT.phone).length < 11) { alert('Введите полный номер телефона'); return; }
  if (CLIENT.startHour === null) { alert('Выберите время'); return; }
  const v = getVariant(CLIENT.serviceId, CLIENT.variantId);
  if (!v) return;
  const isVolUnit = v.unit === 'm3' || v.unit === 'm2';
  if (isVolUnit && !CLIENT.unknownVolume) {
    if (calcVolume() <= 0) { alert('Укажите объём или включите «Не знаю точный объём»'); return; }
  }
  if (isCustomTask() && (!CLIENT.taskDesc || !CLIENT.taskDesc.trim())) {
    alert('Опишите задачу'); return;
  }
  const service = getService(CLIENT.serviceId);
  const calc = calcTotal();
  const hours = calc.hours;

  let detailsText;
  if (isUnknownVolumeMode()) {
    detailsText = `Объём не указан (оценка на месте, бронь ${hours} ч.) — ${calc.total} ₽`;
  } else if (isManualTaskMode() && v.unit === 'h') {
    detailsText = `${v.name}${CLIENT.taskDesc ? ' (' + CLIENT.taskDesc + ')' : ''} — ${hours} ч. — ${calc.total} ₽`;
  } else if (v.unit === 'm3') {
    detailsText = `${v.name} (${CLIENT.area}м²/${CLIENT.thickness}см) — ${calc.total} ₽`;
  } else if (v.unit === 'm2') {
    detailsText = `${v.name} (${CLIENT.area}м²) — ${calc.total} ₽`;
  } else {
    detailsText = `${v.name} (${CLIENT.qty} ед.) — ${calc.total} ₽`;
  }
  if (calc.fee > 0) detailsText += ` + выезд ${CLIENT.city} ${calc.fee} ₽`;

  const status = isCustomTask() ? 'pending' : 'confirmed';
  const endHour = CLIENT.startHour + hours;
  const travelH = getTravelHours(CLIENT.city);
  const travelEnd = Math.min(endHour + travelH, 23);

  const order = {
    city: CLIENT.city, city_fee: calc.fee,
    service_id: CLIENT.serviceId, variant_id: CLIENT.variantId,
    service_name: service.name, variant_name: v.name,
    params: {area: CLIENT.area, thickness: CLIENT.thickness, qty: CLIENT.qty},
    volume: calc.volume, hours: hours,
    date: CLIENT.date, start_hour: CLIENT.startHour, end_hour: endHour,
    travel_hour: endHour < 23 ? endHour : null,
    travel_hours: travelH,
    travel_end: endHour < 23 ? travelEnd : null,
    name: CLIENT.name.trim(), phone: CLIENT.phone, address: CLIENT.address,
    task_desc: CLIENT.taskDesc || '',
    unknown_volume: isUnknownVolumeMode() || false,
    photos: CLIENT.photos.slice(),
    status: status,
    total: calc.total, details: detailsText,
    created: new Date().toISOString()
  };
  try {
    const resp = await submitOrderApi(order);
    if (resp.error) { alert('Ошибка: ' + resp.error); return; }
    order.id = resp.id;
    order.number = resp.number;
    DATA.orders.push(order);
    SUCCESS_ORDER = order;
    renderClient();
  } catch (e) {
    alert('Ошибка сети: ' + e.message);
  }
}

function renderAdmin() {
  if (!DATA) return;
  if (!ADMIN.scheduleDate) ADMIN.scheduleDate = tomorrowStr();
  let html = '<h2 style="margin-bottom:14px;font-size:18px;">Админ-панель</h2>';
  html += '<div class="admin-tabs">';
  ['orders', 'schedule', 'services', 'settings'].forEach(t => {
    const labels = {orders: 'Заявки', schedule: 'Расписание', services: 'Услуги', settings: 'Настройки'};
    html += `<button class="${ADMIN.tab === t ? 'active' : ''}" onclick="switchAdminTab('${t}')">${labels[t]}</button>`;
  });
  html += `<button onclick="manualRefresh()" title="Обновить заявки" style="margin-left:auto;">🔄</button>`;
  html += '</div>';
  if (ADMIN.tab === 'orders') html += renderAdminOrders();
  else if (ADMIN.tab === 'schedule') html += renderAdminSchedule();
  else if (ADMIN.tab === 'services') html += renderAdminServices();
  else if (ADMIN.tab === 'settings') html += renderAdminSettings();
  document.getElementById('adminView').innerHTML = html;
}

async function manualRefresh() {
  await loadData();
  renderAdmin();
}

function startAdminPoll() {
  if (ADMIN.pollTimer) clearInterval(ADMIN.pollTimer);
  ADMIN.pollTimer = setInterval(async () => {
    if (!IS_ADMIN || ADMIN.tab !== 'orders') return;
    try {
      const oldCount = (DATA.orders || []).length;
      await loadData();
      const newCount = (DATA.orders || []).length;
      if (newCount !== oldCount) {
        renderAdmin();
      }
    } catch (e) { /* ignore */ }
  }, 10000);
}

function switchAdminTab(t) { ADMIN.tab = t; renderAdmin(); }

function maxLink(phone) {
  let digits = phoneDigits(phone);
  if (digits.length === 11 && digits[0] === '8') digits = '7' + digits.slice(1);
  return 'https://max.ru/' + digits;
}
function mapsLink(order) {
  const parts = [order.city || '', order.address || ''].filter(x => x && x.trim());
  const q = parts.join(', ');
  if (!q) return '';
  return 'https://www.google.com/maps/search/?api=1&query=' + encodeURIComponent(q);
}
function statusBadge(status) {
  if (status === 'pending') return '<span class="status-badge status-pending">На проверке</span>';
  if (status === 'confirmed') return '<span class="status-badge status-confirmed">Подтверждена</span>';
  if (status === 'rejected') return '<span class="status-badge status-rejected">Отклонена</span>';
  return '';
}

function renderAdminOrders() {
  let html = '';
  const orders = [...DATA.orders].sort((a, b) => b.id - a.id);
  if (!orders.length) return '<div class="card">Заявок пока нет</div>';
  orders.forEach(o => {
    const st = o.status || 'confirmed';
    let extra = '';
    if (o.unknown_volume) {
      extra += `<div class="order-line" style="color:var(--yellow-text);background:var(--yellow);padding:6px 10px;border-radius:8px;margin-top:6px;font-size:13px;">⚠ Объём не указан — оценка на месте (бронь ${o.hours} ч.)</div>`;
    }
    if (o.task_desc) {
      extra += `<div class="order-line" style="margin-top:6px;"><b>Задача:</b> ${escapeHtml(o.task_desc)}</div>`;
    }
    const feeLine = o.city_fee > 0 ? `<div class="order-line" style="color:var(--text-muted);font-size:13px;">Выезд: +${o.city_fee} ₽</div>` : '';
    let photosHtml = '';
    if (o.photos && o.photos.length > 0) {
      photosHtml = '<div class="admin-photos">';
      o.photos.forEach(p => {
        photosHtml += `<div class="thumb"><img src="${p}" onclick="openLightbox(this.src)"></div>`;
      });
      photosHtml += '</div>';
    }
    let actionsHtml = '<div class="order-actions">';
    if (st === 'pending') {
      actionsHtml += `<button class="btn btn-green btn-sm" onclick="confirmOrder(${o.id})">✓ Подтвердить</button>`;
      actionsHtml += `<button class="btn btn-red btn-sm" onclick="rejectOrder(${o.id})">Отклонить</button>`;
    } else {
      actionsHtml += `<button class="btn btn-sm" onclick="openMoveOrder(${o.id})">Перенести</button>`;
      actionsHtml += `<button class="btn btn-red btn-sm" onclick="rejectOrder(${o.id})">Отменить</button>`;
    }
    actionsHtml += '</div>';
    const mapUrl = mapsLink(o);
    let addressHtml = '';
    if (o.address) {
      addressHtml = `<div class="order-line">Адрес: <span style="color:var(--accent);">${escapeHtml(o.address)}</span></div>`;
      if (mapUrl) {
        addressHtml += `<div style="margin-top:6px;"><a class="maps" style="display:inline-flex;align-items:center;gap:4px;padding:7px 11px;border-radius:8px;text-decoration:none;font-weight:600;font-size:13px;color:#fff;background:#16A34A;" href="${mapUrl}" target="_blank" rel="noopener">📍 Google Карты</a></div>`;
      }
    } else {
      addressHtml = `<div class="order-line">Адрес: <span style="color:var(--text-muted);">—</span></div>`;
    }
    const travelH = o.travel_hours || 1;
    html += `<div class="order-card">
      <div class="order-head">
        <div class="order-num">#${o.number} ${statusBadge(st)}</div>
        <div class="order-date">${fmtDate(o.date)} | ${o.start_hour}:00–${o.end_hour}:00 (${o.hours} ч.) + 🚗 ${travelH} ч.</div>
      </div>
      <div class="order-line"><b>${escapeHtml(o.city)} | ${escapeHtml(o.service_name)}</b></div>
      <div class="order-line">${escapeHtml(o.details)}</div>
      ${feeLine}
      ${extra}
      ${photosHtml}
      <div class="order-line" style="margin-top:8px;">Клиент: <b>${escapeHtml(o.name)}</b></div>
      <div class="order-line">Телефон: <b>${escapeHtml(o.phone)}</b></div>
      ${addressHtml}
      <div class="contact-btns">
        <a class="call" href="tel:${escapeHtml(o.phone)}">📞 Позвонить</a>
        <a class="max" href="${maxLink(o.phone)}" target="_blank" rel="noopener">💬 Написать в MAX</a>
      </div>
      ${actionsHtml}
    </div>`;
  });
  return html;
}

async function confirmOrder(id) {
  const o = DATA.orders.find(x => x.id === id);
  if (!o) return;
  o.status = 'confirmed';
  await saveData();
  renderAdmin();
}
async function rejectOrder(id) {
  if (!confirm('Вы уверены, что хотите отклонить и удалить эту заявку? Выбранные часы снова станут свободными.')) return;
  DATA.orders = DATA.orders.filter(o => o.id !== id);
  await saveData();
  renderAdmin();
}

function renderAdminSchedule() {
  let html = `<div class="card"><label>Дата</label><input type="date" value="${ADMIN.scheduleDate}" onchange="handleScheduleDateChange(this.value)"></div>`;
  html += `<div class="card" style="background:var(--yellow);color:var(--yellow-text);border-color:var(--yellow);font-size:13px;">ℹ️ К каждой заявке добавляется время на дорогу согласно настройке села (🚗 жёлтые плитки).</div>`;
  const day = dayOfWeek(ADMIN.scheduleDate);
  const slots = getDaySlots(ADMIN.scheduleDate);
  html += `<div class="card">
    <div class="city-head">
      <h4>Общее расписание на ${fmtDate(ADMIN.scheduleDate)}</h4>
      <button class="btn btn-sm" onclick="openAll()">Открыть</button>
      <button class="btn btn-red btn-sm" onclick="closeAll()">Закрыть</button>
    </div>
    <div class="slots-grid">`;
  for (let h = 5; h <= 23; h++) {
    html += renderSlotHtml(h, slots, [], day, {mode: 'admin'});
  }
  html += `</div></div>`;
  return html;
}
function handleScheduleDateChange(val) { ADMIN.scheduleDate = val; renderAdmin(); }

async function toggleSlot(hour) {
  const dateKey = ADMIN.scheduleDate;
  if (!DATA.schedule) DATA.schedule = {};
  if (!DATA.schedule[dateKey]) DATA.schedule[dateKey] = {};
  const cur = DATA.schedule[dateKey][hour];
  if (cur === 'closed') {
    delete DATA.schedule[dateKey][hour];
    delete DATA.schedule[dateKey][hour + '_status'];
  } else {
    DATA.schedule[dateKey][hour] = 'closed';
  }
  await saveData();
  renderAdmin();
}
async function openAll() {
  const dateKey = ADMIN.scheduleDate;
  if (!DATA.schedule) DATA.schedule = {};
  DATA.schedule[dateKey] = {};
  await saveData();
  renderAdmin();
}
async function closeAll() {
  const dateKey = ADMIN.scheduleDate;
  if (!DATA.schedule) DATA.schedule = {};
  DATA.schedule[dateKey] = {};
  for (let h = 5; h <= 23; h++) DATA.schedule[dateKey][h] = 'closed';
  await saveData();
  renderAdmin();
}

function openSlotStatusMenu(hour) {
  const statuses = DATA.slot_statuses || [];
  let html = '<div class="modal-bg" onclick="closeModal(event)"><div class="modal" onclick="event.stopPropagation()">';
  html += `<h3>Слот ${hour}:00 (${fmtDate(ADMIN.scheduleDate)})</h3>`;
  html += '<div style="display:flex;flex-direction:column;gap:6px;margin-bottom:10px;">';
  statuses.forEach(s => {
    html += `<button class="btn btn-outline" style="text-align:left;" onclick="applySlotStatus(${hour}, '${s.id}')">${escapeHtml(s.label)}</button>`;
  });
  html += '</div>';
  html += `<button class="btn btn-gray" style="width:100%;margin-bottom:8px;" onclick="removeSlotStatus(${hour})">Открыть слот (сделать свободным)</button>`;
  html += `<button class="btn btn-outline" style="width:100%;" onclick="closeModal()">Отмена</button>`;
  html += '</div></div>';
  document.getElementById('modalRoot').innerHTML = html;
}
async function applySlotStatus(hour, statusId) {
  const dateKey = ADMIN.scheduleDate;
  if (!DATA.schedule) DATA.schedule = {};
  if (!DATA.schedule[dateKey]) DATA.schedule[dateKey] = {};
  DATA.schedule[dateKey][hour] = 'closed';
  DATA.schedule[dateKey][hour + '_status'] = statusId;
  await saveData();
  closeModal();
  renderAdmin();
}
async function removeSlotStatus(hour) {
  const dateKey = ADMIN.scheduleDate;
  if (DATA.schedule && DATA.schedule[dateKey]) {
    delete DATA.schedule[dateKey][hour];
    delete DATA.schedule[dateKey][hour + '_status'];
  }
  await saveData();
  closeModal();
  renderAdmin();
}
function closeModal(e) {
  if (e && e.target !== e.currentTarget) return;
  document.getElementById('modalRoot').innerHTML = '';
}

function openMoveOrder(orderId) {
  const o = DATA.orders.find(x => x.id === orderId);
  if (!o) return;
  MOVE_ORDER = {orderId: orderId, date: o.date, city: o.city, startHour: o.start_hour};
  renderMoveModal();
}
function renderMoveModal() {
  if (!MOVE_ORDER) return;
  const o = DATA.orders.find(x => x.id === MOVE_ORDER.orderId);
  if (!o) { closeModal(); return; }
  const slots = getDaySlots(MOVE_ORDER.date);
  const day = dayOfWeek(MOVE_ORDER.date);
  const needed = o.hours;
  const travel = getTravelHours(MOVE_ORDER.city);
  let html = '<div class="modal-bg" onclick="closeModal(event)"><div class="modal" onclick="event.stopPropagation()">';
  html += `<h3>Перенос заявки #${o.number}</h3>`;
  html += '<div class="field"><label>Новая дата</label>';
  html += `<input type="date" value="${MOVE_ORDER.date}" onchange="handleMoveDateChange(this.value)"></div>`;
  html += '<div class="field"><label>Город</label><select onchange="handleMoveCityChange(this.value)">';
  DATA.cities.forEach(c => {
    html += `<option value="${escapeHtml(c.name)}" ${c.name === MOVE_ORDER.city ? 'selected' : ''}>${escapeHtml(c.name)}</option>`;
  });
  html += '</select></div>';
  html += '<div class="field"><label>Новый стартовый час (нужно ' + needed + ' ч. + 🚗 ' + travel + ' ч. дороги)</label>';
  html += '<div class="slots-grid">';
  for (let h = 5; h <= 23; h++) {
    const st = slots[h];
    let effectivelyFree = st.type === 'free';
    if ((st.type === 'busy' || st.type === 'travel') && st.order.id === o.id) effectivelyFree = true;
    if (effectivelyFree && findContiguousFreeExcluding(slots, h, needed + travel, o.id)) {
      const selected = MOVE_ORDER.startHour === h;
      const coef = coefficientFor(h, day);
      const badge = coef ? `<span class="badge badge-${coef.color}">×${coef.multiplier}</span>` : '';
      html += `<div class="slot ${selected ? 'selected' : ''}" onclick="pickMoveHour(${h})">${h}:00${badge}</div>`;
    } else {
      html += `<div class="slot busy">${h}:00</div>`;
    }
  }
  html += '</div></div>';
  html += '<div style="display:flex;gap:8px;margin-top:12px;">';
  html += `<button class="btn" style="flex:1;" onclick="saveMove()" ${MOVE_ORDER.startHour === null ? 'disabled' : ''}>Сохранить перенос</button>`;
  html += `<button class="btn btn-outline" style="flex:1;" onclick="closeModal()">Отмена</button>`;
  html += '</div></div></div>';
  document.getElementById('modalRoot').innerHTML = html;
}
function findContiguousFreeExcluding(slots, start, n, excludeOrderId) {
  if (start < 5 || start + n - 1 > 23) return false;
  for (let i = 0; i < n; i++) {
    const st = slots[start + i];
    if ((st.type === 'busy' || st.type === 'travel') && st.order.id === excludeOrderId) continue;
    if (st.type !== 'free') return false;
  }
  return true;
}
function handleMoveDateChange(val) { MOVE_ORDER.date = val; MOVE_ORDER.startHour = null; renderMoveModal(); }
function handleMoveCityChange(val) { MOVE_ORDER.city = val; MOVE_ORDER.startHour = null; renderMoveModal(); }
function pickMoveHour(h) { MOVE_ORDER.startHour = h; renderMoveModal(); }

async function saveMove() {
  if (!MOVE_ORDER || MOVE_ORDER.startHour === null) return;
  const o = DATA.orders.find(x => x.id === MOVE_ORDER.orderId);
  if (!o) return;
  const day = dayOfWeek(MOVE_ORDER.date);
  const hours = o.hours;
  let coefSum = 0;
  let coefInfo = '';
  let usedCoef = null;
  for (let i = 0; i < hours; i++) {
    const h = MOVE_ORDER.startHour + i;
    const m = multiplierFor(h, day);
    coefSum += (m - 1);
    if (m > 1 && !usedCoef) usedCoef = coefficientFor(h, day);
  }
  if (usedCoef) coefInfo = usedCoef.name + ' ×' + usedCoef.multiplier;
  const v = getVariant(o.service_id, o.variant_id);
  let base = 0;
  if (v) {
    if (v.unit === 'h') {
      let sum = 0;
      for (let i = 0; i < hours; i++) {
        const h = MOVE_ORDER.startHour + i;
        sum += v.price * multiplierFor(h, day);
      }
      base = sum;
    } else if (o.unknown_volume) {
      base = DATA.min_order;
    } else if (v.unit === 'm3' || v.unit === 'm2') {
      base = (o.volume || 0) * v.price;
    } else {
      base = (o.params && o.params.qty ? o.params.qty : 1) * v.price;
    }
  }
  let coefAdd = 0;
  if (v && v.unit !== 'h' && coefSum > 0) {
    coefAdd = base * (coefSum / hours);
  }
  let subtotal = base + coefAdd;
  if (DATA.min_order > 0 && subtotal < DATA.min_order) subtotal = DATA.min_order;
  const cityFee = getCityFee(MOVE_ORDER.city);
  const newTotal = Math.round(subtotal) + cityFee;
  const travelH = getTravelHours(MOVE_ORDER.city);
  o.date = MOVE_ORDER.date;
  o.city = MOVE_ORDER.city;
  o.city_fee = cityFee;
  o.start_hour = MOVE_ORDER.startHour;
  o.end_hour = MOVE_ORDER.startHour + hours;
  o.travel_hour = (o.end_hour < 23) ? o.end_hour : null;
  o.travel_hours = travelH;
  o.travel_end = (o.end_hour < 23) ? Math.min(o.end_hour + travelH, 23) : null;
  o.total = newTotal;
  let detailsText;
  if (o.unknown_volume) {
    detailsText = `Объём не указан (оценка на месте, бронь ${hours} ч.) — ${newTotal} ₽`;
  } else if (v && v.unit === 'h') {
    detailsText = `${o.variant_name}${o.task_desc ? ' (' + o.task_desc + ')' : ''} — ${hours} ч. — ${newTotal} ₽`;
  } else if (v && v.unit === 'm3') {
    detailsText = `${o.variant_name} (${o.params.area}м²/${o.params.thickness}см) — ${newTotal} ₽`;
  } else if (v && v.unit === 'm2') {
    detailsText = `${o.variant_name} (${o.params.area}м²) — ${newTotal} ₽`;
  } else {
    detailsText = `${o.variant_name} (${o.params.qty} ед.) — ${newTotal} ₽`;
  }
  if (cityFee > 0) detailsText += ` + выезд ${o.city} ${cityFee} ₽`;
  o.details = detailsText;
  await saveData();
  MOVE_ORDER = null;
  closeModal();
  renderAdmin();
}

function handleServiceNewName(val) { ADMIN.serviceNewName = val; }
function renderAdminServices() {
  let html = `<div class="card">
    <h4 style="margin-bottom:10px;">Новая услуга</h4>
    <div class="row">
      <input type="text" id="newServiceName" placeholder="Название" value="${escapeHtml(ADMIN.serviceNewName)}" onchange="handleServiceNewName(this.value)">
      <button class="btn" onclick="addService()">+</button>
    </div>
  </div>`;
  DATA.services.forEach((s, si) => {
    html += `<div class="service-card">
      <div class="service-head">
        <h4>${escapeHtml(s.name)}</h4>
        <button class="btn btn-red btn-sm" onclick="deleteService(${si})">Удалить</button>
      </div>
      <div style="display:grid;grid-template-columns:1fr 80px 70px 70px 30px;gap:6px;margin-bottom:6px;font-size:11px;color:var(--text-muted);font-weight:600;">
        <span>Вариант</span><span>Ед.</span><span>Цена</span><span>Норма</span><span></span>
      </div>`;
    s.variants.forEach((v, vi) => {
      html += `<div class="variant-row">
        <input type="text" value="${escapeHtml(v.name)}" onchange="updateVariant(${si},${vi},'name',this.value)">
        <select onchange="updateVariant(${si},${vi},'unit',this.value)">
          <option value="m3" ${v.unit==='m3'?'selected':''}>м³</option>
          <option value="m2" ${v.unit==='m2'?'selected':''}>м²</option>
          <option value="h" ${v.unit==='h'?'selected':''}>ч</option>
          <option value="sht" ${v.unit==='sht'?'selected':''}>шт</option>
        </select>
        <input type="number" value="${v.price}" onchange="updateVariant(${si},${vi},'price',parseFloat(this.value)||0)">
        <input type="number" value="${v.norm}" onchange="updateVariant(${si},${vi},'norm',parseFloat(this.value)||1)">
        <button class="del-btn" onclick="deleteVariant(${si},${vi})">×</button>
      </div>`;
    });
    html += `<button class="btn btn-sm" onclick="addVariant(${si})">+ Вариант</button>
    </div>`;
  });
  return html;
}

async function addService() {
  const name = (ADMIN.serviceNewName || '').trim();
  if (!name) return;
  DATA.services.push({
    id: 's' + Date.now(), name: name,
    variants: [{id: 'v' + Date.now(), name: 'Базовый', unit: 'h', price: 500, norm: 8}]
  });
  ADMIN.serviceNewName = '';
  await saveData();
  renderAdmin();
}
async function deleteService(si) {
  if (!confirm('Удалить услугу?')) return;
  const id = DATA.services[si].id;
  DATA.services.splice(si, 1);
  DATA.cities.forEach(c => {
    if (c.service_ids) c.service_ids = c.service_ids.filter(x => x !== id);
  });
  await saveData();
  renderAdmin();
}
async function updateVariant(si, vi, field, value) {
  DATA.services[si].variants[vi][field] = value;
  await saveData();
  renderAdmin();
}
async function addVariant(si) {
  DATA.services[si].variants.push({id: 'v' + Date.now(), name: 'Новый', unit: 'h', price: 500, norm: 8});
  await saveData();
  renderAdmin();
}
async function deleteVariant(si, vi) {
  if (DATA.services[si].variants.length <= 1) return;
  DATA.services[si].variants.splice(vi, 1);
  await saveData();
  renderAdmin();
}

function renderAdminSettings() {
  let html = '';
  html += `<div class="card">
    <h4 style="margin-bottom:10px;">Минимальная сумма заказа</h4>
    <div class="field"><label>Сумма (₽), 0 — отключить</label>
    <input type="number" value="${DATA.min_order}" onchange="handleMinOrderChange(this.value)"></div>
  </div>`;

  html += `<div class="card">
    <h4 style="margin-bottom:10px;">Города, выезд и часы дороги</h4>
    <div class="row" style="margin-bottom:10px;">
      <input type="text" id="newCityName" placeholder="Название">
      <input type="number" id="newCityFee" placeholder="Выезд ₽" value="0" style="max-width:100px;flex:0 0 100px;">
      <button class="btn" onclick="addCity()">+</button>
    </div>`;
  DATA.cities.forEach((c, i) => {
    const ids = c.service_ids || [];
    const label = ids.length ? `${ids.length} услуг` : 'все услуги';
    html += `<div class="city-chip">
      <span class="city-name">${escapeHtml(c.name)}</span>
      <input type="number" class="fee-input" value="${c.fee}" onchange="updateCityFee(${i}, this.value)" title="Стоимость выезда, ₽">
      <span class="fee-suffix">₽</span>
      <input type="number" class="fee-input" value="${c.travel_hours || 1}" min="1" max="10" onchange="updateCityTravel(${i}, this.value)" title="Часов на дорогу">
      <span class="fee-suffix">ч.🚗</span>
      <button class="svc-btn" onclick="openCityServicesModal(${i})">🛠 ${label}</button>
      <button class="copy-btn" onclick="copyCityServices(${i})">📋</button>
      <button onclick="deleteCity(${i})">×</button>
    </div>`;
  });
  html += '</div>';

  html += `<div class="card">
    <h4 style="margin-bottom:10px;">Уведомления в MAX</h4>
    <div class="field"><label>Токен бота MAX</label>
      <input type="text" id="inpMaxToken" value="${escapeHtml(DATA.maxToken || '')}" onchange="handleMaxTokenChange(this.value)" placeholder="Например: 1234:ABCDEF...">
    </div>
    <div class="field"><label>Ваш ID чата (user_id / chat_id)</label>
      <input type="text" id="inpMaxChatId" value="${escapeHtml(DATA.maxChatId || '')}" onchange="handleMaxChatIdChange(this.value)" placeholder="Например: 123456789">
    </div>
    <button class="btn btn-sm" style="width:100%;" onclick="testMaxNotification()">📤 Отправить тестовое сообщение</button>
    <div style="font-size:12px;color:var(--text-muted);margin-top:8px;">Уведомления приходят при каждой новой заявке от клиента.</div>
  </div>`;

  html += `<div class="card">
    <h4 style="margin-bottom:10px;">Коэффициенты (правила)</h4>`;
  (DATA.coefficients || []).forEach((c, ci) => {
    html += renderCoefCard(c, ci);
  });
  html += `<button class="btn" style="width:100%;" onclick="addCoefficient()">+ Добавить коэффициент</button>
  </div>`;

  html += `<div class="card">
    <h4 style="margin-bottom:10px;">Статусы закрытых слотов (подписи для клиента)</h4>`;
  (DATA.slot_statuses || []).forEach((s, si) => {
    html += `<div class="status-card">
      <div class="head">
        <input type="text" value="${escapeHtml(s.label)}" onchange="updateStatusLabel(${si}, this.value)">
        <button onclick="deleteStatus(${si})">×</button>
      </div>
      <div class="color-pick">`;
    ['red', 'gray', 'blue', 'orange'].forEach(col => {
      html += `<button class="c-${col} ${s.color === col ? 'active' : ''}" onclick="updateStatusColor(${si}, '${col}')"></button>`;
    });
    html += `</div>
    </div>`;
  });
  html += `<button class="btn" style="width:100%;" onclick="addStatus()">+ Добавить статус</button>
  </div>`;

  html += `<div class="card">
    <h4 style="margin-bottom:10px;">Постоянный график занятости (по дням недели)</h4>
    <label>Выберите день недели</label>
    <div class="day-picker">`;
  const dayNames = ['Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Вс'];
  const dayOrder = [1, 2, 3, 4, 5, 6, 0];
  dayOrder.forEach((dn, idx) => {
    html += `<button class="${ADMIN.weeklyDay === dn ? 'active' : ''}" onclick="selectWeeklyDay(${dn})">${dayNames[idx]}</button>`;
  });
  html += `</div>`;
  html += `<div class="slots-grid">`;
  const wkKey = 'd' + ADMIN.weeklyDay;
  const wk = DATA.weekly_schedule[wkKey] || {};
  const statuses = DATA.slot_statuses || [];
  for (let h = 5; h <= 23; h++) {
    const cur = wk[h];
    const st = cur ? statuses.find(s => s.id === cur) : null;
    let cls = 'slot';
    if (cur) {
      cls += ' closed';
      if (st) {
        const colorMap = {red: 'red', gray: 'gray', blue: 'blue', orange: 'orange'};
        cls += ' slot-closed-' + (colorMap[st.color] || 'red');
      }
    }
    html += `<div class="${cls}" onclick="toggleWeeklyHour(${h})">${h}:00${st ? '<div class="sub">' + escapeHtml(st.label) + '</div>' : ''}</div>`;
  }
  html += `</div>`;
  html += `<button class="btn btn-sm" style="margin-top:10px;" onclick="clearWeeklyDay()">Очистить этот день</button>`;
  html += `</div>`;

  html += `<div class="card">
    <button class="btn btn-red" style="width:100%;" onclick="resetData()">Сбросить данные к исходным</button>
  </div>`;
  return html;
}

function renderCoefCard(c, ci) {
  let html = `<div class="coef-card">
    <div class="head">
      <input class="name" type="text" value="${escapeHtml(c.name)}" placeholder="Название" onchange="updateCoefField(${ci}, 'name', this.value)">
      <input class="mult" type="number" step="0.1" value="${c.multiplier}" onchange="updateCoefField(${ci}, 'multiplier', parseFloat(this.value) || 1)">
      <button onclick="deleteCoefficient(${ci})">×</button>
    </div>
    <div class="sub-label">Цвет бейджа</div>
    <div class="color-pick">`;
  ['yellow', 'orange', 'purple', 'red'].forEach(col => {
    html += `<button class="c-${col} ${c.color === col ? 'active' : ''}" onclick="updateCoefColor(${ci}, '${col}')"></button>`;
  });
  html += `</div>
    <div class="sub-label">Часы действия</div>
    <div class="hours-grid">`;
  const hours = c.hours || [];
  for (let h = 5; h <= 23; h++) {
    const active = hours.includes(h);
    html += `<div class="hour-btn ${active ? 'active' : ''}" onclick="toggleCoefHour(${ci}, ${h})">${h}:00</div>`;
  }
  html += `</div>
    <div class="sub-label">Дни недели</div>
    <div class="day-picker">`;
  const dayNamesShort = ['Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Вс'];
  const dayOrder = [1, 2, 3, 4, 5, 6, 0];
  dayOrder.forEach((dn, idx) => {
    const active = (c.days || []).includes(dn);
    html += `<button class="${active ? 'active' : ''}" onclick="toggleCoefDay(${ci}, ${dn})">${dayNamesShort[idx]}</button>`;
  });
  html += `</div></div>`;
  return html;
}

async function handleMinOrderChange(val) {
  DATA.min_order = parseFloat(val) || 0;
  await saveData();
  renderAdmin();
}
async function handleMaxTokenChange(val) {
  DATA.maxToken = val;
  await saveData();
}
async function handleMaxChatIdChange(val) {
  DATA.maxChatId = val;
  await saveData();
}
async function testMaxNotification() {
  const tokenEl = document.getElementById('inpMaxToken');
  const chatEl = document.getElementById('inpMaxChatId');
  const token = (tokenEl ? tokenEl.value : DATA.maxToken || '').trim();
  const chatId = (chatEl ? chatEl.value : DATA.maxChatId || '').trim();
  if (!token || !chatId) { alert('Заполните токен и ID чата'); return; }
  try {
    const res = await fetch('/api/test-max', {
      method: 'POST',
      headers: {'Content-Type': 'application/json', 'X-Admin-Token': ADMIN_TOKEN},
      body: JSON.stringify({token: token, chatId: chatId})
    });
    const j = await res.json();
    if (j.ok) alert('✅ Тестовое сообщение отправлено');
    else alert('❌ Ошибка: ' + (j.error || 'неизвестно'));
  } catch (e) {
    alert('❌ Ошибка сети: ' + e.message);
  }
}

async function addCity() {
  const nameEl = document.getElementById('newCityName');
  const feeEl = document.getElementById('newCityFee');
  if (!nameEl || !feeEl) return;
  const name = nameEl.value.trim();
  const fee = parseFloat(feeEl.value) || 0;
  if (!name || DATA.cities.some(c => c.name === name)) return;
  DATA.cities.push({name: name, fee: fee, travel_hours: 1, service_ids: []});
  await saveData();
  renderAdmin();
}
async function updateCityFee(i, val) {
  DATA.cities[i].fee = parseFloat(val) || 0;
  await saveData();
  renderAdmin();
}
async function updateCityTravel(i, val) {
  DATA.cities[i].travel_hours = Math.max(1, parseInt(val) || 1);
  await saveData();
  renderAdmin();
}
async function deleteCity(i) {
  if (DATA.cities.length <= 1) return;
  DATA.cities.splice(i, 1);
  await saveData();
  renderAdmin();
}

function openCityServicesModal(ci) {
  const city = DATA.cities[ci];
  if (!city) return;
  const selected = new Set(city.service_ids || []);
  let html = '<div class="modal-bg" onclick="closeModal(event)"><div class="modal" onclick="event.stopPropagation()">';
  html += `<h3>Услуги для «${escapeHtml(city.name)}»</h3>`;
  html += '<div style="font-size:12px;color:var(--text-muted);margin-bottom:8px;">Если ничего не выбрано — доступны все услуги.</div>';

  if (ADMIN.copyBuffer) {
    html += `<button class="btn btn-sm" style="width:100%;margin-bottom:10px;" onclick="pasteCityServices(${ci})">📋 Вставить набор: ${escapeHtml(ADMIN.copyBuffer.fromName)}</button>`;
  }

  html += '<div style="display:flex;flex-direction:column;gap:6px;margin-bottom:12px;">';
  DATA.services.forEach(s => {
    const checked = selected.has(s.id);
    html += `<label class="toggle-label" style="margin-bottom:0;">
      <input type="checkbox" ${checked ? 'checked' : ''} onchange="toggleCityService(${ci}, '${s.id}', this.checked)">
      <span>${escapeHtml(s.name)}</span>
    </label>`;
  });
  html += '</div>';
  html += `<button class="btn" style="width:100%;" onclick="closeModal()">Готово</button>`;
  html += '</div></div>';
  document.getElementById('modalRoot').innerHTML = html;
}
async function toggleCityService(ci, serviceId, checked) {
  const city = DATA.cities[ci];
  if (!city.service_ids) city.service_ids = [];
  const idx = city.service_ids.indexOf(serviceId);
  if (checked && idx < 0) city.service_ids.push(serviceId);
  if (!checked && idx >= 0) city.service_ids.splice(idx, 1);
  await saveData();
  openCityServicesModal(ci);
}
function copyCityServices(ci) {
  const city = DATA.cities[ci];
  if (!city) return;
  ADMIN.copyBuffer = {
    fromName: city.name,
    service_ids: (city.service_ids || []).slice()
  };
  alert(`Набор услуг из «${city.name}» скопирован. Откройте другой город → «🛠» и нажмите «Вставить набор».`);
}
async function pasteCityServices(ci) {
  const city = DATA.cities[ci];
  if (!city || !ADMIN.copyBuffer) return;
  city.service_ids = ADMIN.copyBuffer.service_ids.slice();
  await saveData();
  openCityServicesModal(ci);
}

async function addCoefficient() {
  if (!DATA.coefficients) DATA.coefficients = [];
  DATA.coefficients.push({
    id: 'c' + Date.now(),
    name: 'Новый тариф',
    multiplier: 1.5,
    color: 'yellow',
    hours: [5, 6, 20, 21, 22, 23],
    days: [0, 1, 2, 3, 4, 5, 6]
  });
  await saveData();
  renderAdmin();
}
async function updateCoefField(ci, field, val) {
  DATA.coefficients[ci][field] = val;
  await saveData();
  renderAdmin();
}
async function updateCoefColor(ci, color) {
  DATA.coefficients[ci].color = color;
  await saveData();
  renderAdmin();
}
async function toggleCoefHour(ci, h) {
  const c = DATA.coefficients[ci];
  if (!c.hours) c.hours = [];
  const idx = c.hours.indexOf(h);
  if (idx >= 0) c.hours.splice(idx, 1);
  else c.hours.push(h);
  await saveData();
  renderAdmin();
}
async function toggleCoefDay(ci, d) {
  const c = DATA.coefficients[ci];
  if (!c.days) c.days = [];
  const idx = c.days.indexOf(d);
  if (idx >= 0) c.days.splice(idx, 1);
  else c.days.push(d);
  await saveData();
  renderAdmin();
}
async function deleteCoefficient(ci) {
  if (!confirm('Удалить коэффициент?')) return;
  DATA.coefficients.splice(ci, 1);
  await saveData();
  renderAdmin();
}

async function addStatus() {
  if (!DATA.slot_statuses) DATA.slot_statuses = [];
  DATA.slot_statuses.push({
    id: 'st_' + Date.now(),
    label: 'Новый статус',
    color: 'red'
  });
  await saveData();
  renderAdmin();
}
async function updateStatusLabel(si, val) {
  DATA.slot_statuses[si].label = val;
  await saveData();
  renderAdmin();
}
async function updateStatusColor(si, color) {
  DATA.slot_statuses[si].color = color;
  await saveData();
  renderAdmin();
}
async function deleteStatus(si) {
  if (!confirm('Удалить статус? Слоты с этим статусом останутся закрытыми, но без подписи.')) return;
  const statusId = DATA.slot_statuses[si].id;
  DATA.slot_statuses.splice(si, 1);
  if (DATA.weekly_schedule) {
    for (const k in DATA.weekly_schedule) {
      for (const h in DATA.weekly_schedule[k]) {
        if (DATA.weekly_schedule[k][h] === statusId) DATA.weekly_schedule[k][h] = 'closed';
      }
    }
  }
  if (DATA.schedule) {
    for (const k in DATA.schedule) {
      for (const h in DATA.schedule[k]) {
        if (DATA.schedule[k][h + '_status'] === statusId) delete DATA.schedule[k][h + '_status'];
      }
    }
  }
  await saveData();
  renderAdmin();
}

function selectWeeklyDay(dn) { ADMIN.weeklyDay = dn; renderAdmin(); }
async function toggleWeeklyHour(h) {
  const wkKey = 'd' + ADMIN.weeklyDay;
  if (!DATA.weekly_schedule) DATA.weekly_schedule = {};
  if (!DATA.weekly_schedule[wkKey]) DATA.weekly_schedule[wkKey] = {};
  const cur = DATA.weekly_schedule[wkKey][h];
  if (cur) {
    delete DATA.weekly_schedule[wkKey][h];
  } else {
    const defaultStatus = (DATA.slot_statuses || [])[0];
    DATA.weekly_schedule[wkKey][h] = defaultStatus ? defaultStatus.id : 'closed';
  }
  await saveData();
  renderAdmin();
}
async function clearWeeklyDay() {
  const wkKey = 'd' + ADMIN.weeklyDay;
  if (!DATA.weekly_schedule) DATA.weekly_schedule = {};
  DATA.weekly_schedule[wkKey] = {};
  await saveData();
  renderAdmin();
}

async function resetData() {
  if (!confirm('Сбросить все данные?')) return;
  DATA = getDefaultData();
  await saveData();
  renderAdmin();
}
function getDefaultData() {
  return {
    "cities": [
      {"name": "Варна", "fee": 0, "travel_hours": 1, "service_ids": []},
      {"name": "Покровка", "fee": 300, "travel_hours": 1, "service_ids": []}
    ],
    "min_order": 1000,
    "coefficient": 1.5,
    "night_hours": [5, 6, 20, 21, 22, 23],
    "maxToken": "",
    "maxChatId": "",
    "coefficients": [
      {"id": "c1", "name": "Ночной тариф", "multiplier": 1.5, "color": "yellow", "hours": [5, 6, 20, 21, 22, 23], "days": [0, 1, 2, 3, 4, 5, 6]}
    ],
    "slot_statuses": [
      {"id": "st_busy", "label": "Занято", "color": "red"},
      {"id": "st_lunch", "label": "Обед", "color": "gray"},
      {"id": "st_work", "label": "Основная работа", "color": "blue"},
      {"id": "st_tech", "label": "Техника на ТО", "color": "orange"}
    ],
    "weekly_schedule": {},
    "services": [
      {"id": "snow", "name": "Уборка снега", "variants": [
        {"id": "snow_loose", "name": "Рыхлый снег", "unit": "m3", "price": 300, "norm": 15},
        {"id": "snow_wet", "name": "Мокрый снег", "unit": "m3", "price": 500, "norm": 8}
      ]},
      {"id": "grass", "name": "Покос травы", "variants": [
        {"id": "grass_normal", "name": "Обычная трава", "unit": "m2", "price": 15, "norm": 300},
        {"id": "grass_weed", "name": "Бурьян", "unit": "m2", "price": 25, "norm": 150}
      ]},
      {"id": "plow", "name": "Вспашка огорода", "variants": [
        {"id": "plow_normal", "name": "Обычная земля", "unit": "m2", "price": 30, "norm": 200}
      ]},
      {"id": "saw", "name": "Работа с бензопилой", "variants": [
        {"id": "saw_wood", "name": "Распил дров", "unit": "h", "price": 1000, "norm": 8}
      ]},
      {"id": "custom", "name": "Своя задача", "variants": [
        {"id": "custom_hour", "name": "Почасовая работа", "unit": "h", "price": 800, "norm": 8}
      ]}
    ],
    "orders": [],
    "schedule": {},
    "service_templates": []
  };
}

async function init() {
  await loadData();
  if (IS_ADMIN) {
    document.getElementById('brandTitle').textContent = 'Админ-панель';
    document.getElementById('clientView').classList.add('hidden');
    document.getElementById('adminView').classList.remove('hidden');
    renderAdmin();
    startAdminPoll();
  } else {
    document.getElementById('brandTitle').textContent = 'Заказ услуг';
    document.getElementById('adminView').classList.add('hidden');
    document.getElementById('clientView').classList.remove('hidden');
    renderClient();
  }
}
init();
</script>
</body>
</html>
"""

# Инициализируем таблицу в БД при старте (в том числе под gunicorn)
ensure_db_schema()

if __name__ == '__main__':
    port = int(os.environ.get('PORT', 5000))
    app.run(host='0.0.0.0', port=port)
