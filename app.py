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
        if "messages" not in o: o["messages"] = []; changed = True
        if "updated_at" not in o: o["updated_at"] = o.get("created", ""); changed = True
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
            return False
        url = f"{MAX_API_URL}?chat_id={chat_id}"
        payload = json.dumps({"text": text}).encode('utf-8')
        req = urllib.request.Request(
            url, data=payload,
            headers={"Content-Type": "application/json", "Authorization": f"{MAX_AUTH_PREFIX}{token}"},
            method="POST"
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            resp.read()
        return True
    except Exception as e:
        print(f"[MAX notify error] {e}")
        return False


def notify_async(text):
    t = threading.Thread(target=send_max_notification, args=(text,), daemon=True)
    t.start()


def render_page(is_admin):
    token = ADMIN_TOKEN if is_admin else ""
    manifest = "/manifest-admin.json" if is_admin else "/manifest.json"
    title = "Админ-панель" if is_admin else "Заказ услуг"
    html = HTML_PAGE.replace("__IS_ADMIN__", "true" if is_admin else "false")
    html = html.replace("__ADMIN_TOKEN__", token)
    html = html.replace("__MANIFEST__", manifest)
    html = html.replace("__TITLE__", title)
    return html


def is_admin_request():
    token = request.headers.get("X-Admin-Token", "")
    return token == ADMIN_TOKEN


def check_order_conflicts(data, date, start_hour, end_hour):
    if date in (data.get("schedule") or {}):
        sc = data["schedule"][date]
        for h in range(start_hour, end_hour):
            if sc.get(h) == 'closed' or (isinstance(sc.get(h), dict) and sc.get(h).get('statusId')):
                return f"Час {h}:00 закрыт в расписании"
    for o in data.get("orders", []):
        if o.get("date") != date:
            continue
        o_start = o.get("start_hour", 0)
        o_end = o.get("end_hour", 0)
        o_travel = o.get("travel_hours", 1) or 1
        if start_hour < o_end + o_travel and end_hour > o_start:
            return f"Время пересекается с заявкой #{o.get('number')}"
    return None


@app.route('/')
def index():
    return render_page(False)


@app.route('/' + ADMIN_SECRET)
def admin_route():
    return render_page(True)


@app.route('/manifest.json')
def manifest():
    return jsonify({
        "name": "Заказ услуг", "short_name": "Услуги", "start_url": "/",
        "display": "standalone", "background_color": "#F3F4F6", "theme_color": "#2563EB",
        "icons": [
            {"src": "/icon-192.png", "sizes": "192x192", "type": "image/svg+xml"},
            {"src": "/icon-512.png", "sizes": "512x512", "type": "image/svg+xml"}
        ]
    })


@app.route('/manifest-admin.json')
def manifest_admin():
    return jsonify({
        "name": "Админ-панель — Заказ услуг", "short_name": "Админка",
        "start_url": "/" + ADMIN_SECRET, "display": "standalone",
        "background_color": "#0F172A", "theme_color": "#2563EB",
        "icons": [
            {"src": "/icon-192.png", "sizes": "192x192", "type": "image/svg+xml"},
            {"src": "/icon-512.png", "sizes": "512x512", "type": "image/svg+xml"}
        ]
    })


@app.route('/sw.js')
def sw():
    js = (
        "self.addEventListener('install', e => self.skipWaiting());\n"
        "self.addEventListener('activate', e => self.clients.claim());\n"
        "self.addEventListener('fetch', e => {\n"
        "  if (e.request.method !== 'GET') return;\n"
        "  e.respondWith(fetch(e.request).catch(() => caches.match(e.request)));\n"
        "});\n"
    )
    return js, 200, {'Content-Type': 'application/javascript'}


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
        safe_orders = []
        for o in data.get("orders", []):
            safe_orders.append({
                "id": o.get("id"), "number": o.get("number"), "date": o.get("date"),
                "start_hour": o.get("start_hour"), "end_hour": o.get("end_hour"),
                "travel_hours": o.get("travel_hours", 1), "travel_end": o.get("travel_end"),
                "hours": o.get("hours"),
            })
        safe["orders_busy"] = safe_orders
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
            notify_async(f"🆕 Новая заявка #{o.get('number')} — {o.get('city')} / {o.get('service_name')}")
    return jsonify({"status": "ok"})


@app.route('/api/order', methods=['POST'])
def api_create_order():
    body = request.get_json() or {}
    data = load_data()
    city_name = body.get("city")
    city = next((c for c in data.get("cities", []) if c.get("name") == city_name), None)
    if not city:
        return jsonify({"error": "Неизвестное село"}), 400
    order = body.get("order") or {}
    tasks = order.get("tasks") or []
    if not tasks and order.get("service_id"):
        tasks = [order]
    if not tasks:
        return jsonify({"error": "Нет ни одной задачи"}), 400
    for t in tasks:
        sid = t.get("service_id")
        allowed = city.get("service_ids") or []
        if allowed and sid not in allowed:
            return jsonify({"error": "Услуга недоступна в этом селе"}), 400
    date = order.get("date")
    start_hour = order.get("start_hour")
    end_hour = order.get("end_hour")
    travel_hours = int(order.get("travel_hours") or city.get("travel_hours") or 1)
    if date is None or start_hour is None or end_hour is None:
        return jsonify({"error": "Не указаны дата или время"}), 400
    conflict = check_order_conflicts(data, date, start_hour, end_hour)
    if conflict:
        return jsonify({"error": "Это время уже занято: " + conflict + ". Обновите страницу."}), 409
    orders = data.get("orders", [])
    new_id = max([o.get("id", 0) for o in orders], default=0) + 1
    order["id"] = new_id
    order["number"] = new_id
    order["travel_hours"] = travel_hours
    if order.get("travel_end") is None:
        order["travel_end"] = min(end_hour + travel_hours, 23)
    order["messages"] = order.get("messages") or []
    order["updated_at"] = order.get("created") or ""
    orders.append(order)
    data["orders"] = orders
    save_data(data)
    print(f"[ORDER] Создана заявка #{new_id}")
    return jsonify({"status": "ok", "id": new_id, "number": new_id})


@app.route('/api/order-status/<int:order_id>', methods=['GET'])
def api_order_status(order_id):
    data = load_data()
    o = next((x for x in data.get("orders", []) if x.get("id") == order_id), None)
    if not o:
        return jsonify({"error": "not found"}), 404
    return jsonify({
        "id": o.get("id"), "number": o.get("number"),
        "date": o.get("date"), "start_hour": o.get("start_hour"),
        "end_hour": o.get("end_hour"), "travel_hours": o.get("travel_hours", 1),
        "hours": o.get("hours"), "status": o.get("status", "confirmed"),
        "updated_at": o.get("updated_at", ""),
        "messages": o.get("messages", [])
    })


@app.route('/api/order-message', methods=['POST'])
def api_order_message():
    body = request.get_json() or {}
    order_id = body.get("order_id")
    text = (body.get("text") or "").strip()
    sender = body.get("sender", "client")
    if not order_id or not text:
        return jsonify({"error": "Нет данных"}), 400
    data = load_data()
    o = next((x for x in data.get("orders", []) if x.get("id") == order_id), None)
    if not o:
        return jsonify({"error": "Заявка не найдена"}), 404
    if "messages" not in o:
        o["messages"] = []
    o["messages"].append({
        "sender": sender, "text": text[:2000],
        "time": os.popen('date -u +%Y-%m-%dT%H:%M:%SZ').read().strip() or ""
    })
    o["updated_at"] = o["messages"][-1]["time"]
    save_data(data)
    return jsonify({"status": "ok"})


@app.route('/api/test-max', methods=['POST'])
def api_test_max():
    if not is_admin_request():
        return jsonify({"ok": False, "error": "Forbidden"}), 403
    body = request.get_json() or {}
    token = (body.get("token") or "").strip()
    chat_id = (body.get("chatId") or "").strip()
    if not token or not chat_id:
        return jsonify({"ok": False, "error": "Заполните токен и ID чата"}), 400
    try:
        url = f"{MAX_API_URL}?chat_id={chat_id}"
        payload = json.dumps({"text": "✅ Тест"}).encode('utf-8')
        req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json", "Authorization": f"{MAX_AUTH_PREFIX}{token}"}, method="POST")
        with urllib.request.urlopen(req, timeout=10) as resp:
            resp.read()
        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 200


HTML_PAGE = r"""<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>__TITLE__</title>
<link rel="manifest" href="__MANIFEST__">
<meta name="theme-color" content="#2563EB">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-title" content="__TITLE__">
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<style>
:root {
  --bg: #F3F4F6; --card: #FFFFFF; --text: #111827; --text-muted: #6B7280;
  --border: #E5E7EB; --accent: #2563EB; --danger: #EF4444; --green: #D1FAE5;
  --green-text: #065F46; --red-bg: #FEE2E2; --red-text: #991B1B;
  --input-bg: #FFFFFF; --yellow: #FEF3C7; --yellow-text: #92400E;
  --shadow: 0 1px 3px rgba(0,0,0,0.1); --gray-bg: #E5E7EB; --gray-text: #6B7280;
}
[data-theme="dark"] {
  --bg: #0F172A; --card: #1E293B; --text: #F1F5F9; --text-muted: #94A3B8;
  --border: #334155; --accent: #3B82F6; --danger: #EF4444; --green: #064E3B;
  --green-text: #6EE7B7; --red-bg: #7F1D1D; --red-text: #FCA5A5;
  --input-bg: #0F172A; --yellow: #78350F; --yellow-text: #FDE68A;
  --shadow: 0 1px 3px rgba(0,0,0,0.4); --gray-bg: #334155; --gray-text: #94A3B8;
}
* { box-sizing: border-box; margin: 0; padding: 0; }
body { font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; background: var(--bg); color: var(--text); min-height: 100vh; transition: background 0.2s, color 0.2s; }
.topbar { position: sticky; top: 0; z-index: 100; background: var(--card); border-bottom: 1px solid var(--border); padding: 10px 12px; display: flex; gap: 8px; align-items: center; justify-content: space-between; }
.brand { font-size: 16px; font-weight: 700; color: var(--text); }
.theme-btn { width: 40px; height: 40px; border-radius: 10px; border: 1px solid var(--border); background: var(--card); color: var(--text); font-size: 18px; cursor: pointer; display: flex; align-items: center; justify-content: center; }
.container { max-width: 720px; margin: 0 auto; padding: 16px 12px 100px; }
.card { background: var(--card); border-radius: 14px; padding: 16px; margin-bottom: 14px; box-shadow: var(--shadow); border: 1px solid var(--border); }
.card h3 { font-size: 16px; margin-bottom: 12px; color: var(--text); }
.step-num { display: inline-flex; align-items: center; justify-content: center; width: 26px; height: 26px; border-radius: 50%; background: var(--accent); color: #fff; font-size: 13px; font-weight: 700; margin-right: 8px; }
label { display: block; font-size: 13px; color: var(--text-muted); margin-bottom: 6px; font-weight: 500; }
select, input[type="text"], input[type="number"], input[type="tel"], input[type="date"], textarea { width: 100%; padding: 11px 12px; border-radius: 10px; border: 1px solid var(--border); background: var(--input-bg); color: var(--text); font-size: 15px; outline: none; transition: border-color 0.2s; -webkit-appearance: none; appearance: none; font-family: inherit; }
textarea { resize: vertical; min-height: 70px; }
select:focus, input:focus, textarea:focus { border-color: var(--accent); }
.field { margin-bottom: 12px; }
.btn { padding: 11px 18px; border-radius: 10px; border: none; font-size: 15px; font-weight: 600; cursor: pointer; transition: opacity 0.2s; background: var(--accent); color: #fff; }
.btn:active { opacity: 0.8; }
.btn-sm { padding: 7px 12px; font-size: 13px; }
.btn-red { background: var(--danger); }
.btn-green { background: #10B981; }
.btn-gray { background: var(--text-muted); }
.btn-outline { background: var(--card); color: var(--text); border: 1px solid var(--border); }
.slots-grid { display: grid; grid-template-columns: repeat(4, 1fr); gap: 6px; }
.slot { position: relative; padding: 9px 2px; border-radius: 9px; border: 1px solid var(--border); background: var(--green); color: var(--green-text); font-size: 13px; font-weight: 600; cursor: pointer; text-align: center; transition: all 0.15s; user-select: none; min-height: 40px; display: flex; flex-direction: column; align-items: center; justify-content: center; }
.slot:hover { transform: translateY(-1px); }
.slot.busy { background: var(--red-bg); color: var(--red-text); cursor: not-allowed; opacity: 0.8; }
.slot.selected { background: var(--accent); color: #fff; border-color: var(--accent); }
.slot.travel-selected { background: #FDE68A; color: #78350F; border-color: #F59E0B; font-style: italic; }
[data-theme="dark"] .slot.travel-selected { background: #92400E; color: #FEF3C7; border-color: #F59E0B; }
.slot.closed { background: var(--red-bg); color: var(--red-text); cursor: not-allowed; opacity: 0.75; }
.slot.past { background: var(--gray-bg); color: var(--gray-text); cursor: not-allowed; opacity: 0.6; }
.slot.booked { background: var(--red-bg); color: var(--red-text); cursor: pointer; opacity: 0.9; border-color: var(--danger); }
.slot.travel { background: #FEF3C7; color: #92400E; cursor: pointer; border-color: #F59E0B; font-style: italic; }
[data-theme="dark"] .slot.travel { background: #78350F; color: #FDE68A; border-color: #F59E0B; }
.slot .badge { position: absolute; top: -5px; right: -3px; color: #fff; font-size: 9px; padding: 1px 5px; border-radius: 6px; font-weight: 700; }
.badge-yellow { background: #F59E0B; } .badge-orange { background: #EA580C; } .badge-purple { background: #7C3AED; } .badge-red { background: #DC2626; }
.slot .sub { font-size: 9px; font-weight: 500; opacity: 0.9; margin-top: 1px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; max-width: 100%; }
.slot.busy .badge, .slot.closed .badge, .slot.past .badge { display: none; }
.slot-closed-blue { background: #DBEAFE; color: #1E40AF; } .slot-closed-orange { background: #FFEDD5; color: #9A3412; } .slot-closed-gray { background: #E5E7EB; color: #374151; } .slot-closed-red { background: #FEE2E2; color: #991B1B; }
[data-theme="dark"] .slot-closed-blue { background: #1E3A8A; color: #BFDBFE; } [data-theme="dark"] .slot-closed-orange { background: #7C2D12; color: #FED7AA; } [data-theme="dark"] .slot-closed-gray { background: #334155; color: #CBD5E1; } [data-theme="dark"] .slot-closed-red { background: #7F1D1D; color: #FCA5A5; }
.info-box { background: var(--bg); border-radius: 10px; padding: 12px; margin-top: 10px; font-size: 14px; border: 1px solid var(--border); }
.info-row { display: flex; justify-content: space-between; padding: 4px 0; font-size: 14px; gap: 8px; }
.info-row span:last-child { text-align: right; }
.info-row.total { font-weight: 700; font-size: 16px; border-top: 1px solid var(--border); margin-top: 6px; padding-top: 10px; }
.hidden { display: none !important; }
.admin-tabs { display: flex; gap: 6px; overflow-x: auto; padding-bottom: 4px; margin-bottom: 14px; -webkit-overflow-scrolling: touch; }
.admin-tabs button { white-space: nowrap; padding: 9px 16px; border-radius: 10px; border: 1px solid var(--border); background: var(--card); color: var(--text-muted); font-size: 14px; font-weight: 600; cursor: pointer; flex-shrink: 0; }
.admin-tabs button.active { background: var(--accent); color: #fff; border-color: var(--accent); }
.order-card { background: var(--card); border-radius: 12px; padding: 14px; margin-bottom: 12px; border: 1px solid var(--border); box-shadow: var(--shadow); }
.order-head { display: flex; justify-content: space-between; align-items: flex-start; margin-bottom: 8px; gap: 8px; }
.order-num { font-weight: 700; font-size: 16px; color: var(--accent); }
.order-date { font-size: 12px; color: var(--text-muted); text-align: right; line-height: 1.4; }
.order-line { font-size: 14px; margin-bottom: 4px; }
.order-line b { font-weight: 600; }
.order-actions { display: flex; gap: 8px; margin-top: 10px; align-items: center; flex-wrap: wrap; }
.contact-btns { display: flex; gap: 6px; margin-top: 8px; flex-wrap: wrap; }
.contact-btns a { display: inline-flex; align-items: center; gap: 4px; padding: 7px 11px; border-radius: 8px; text-decoration: none; font-weight: 600; font-size: 13px; color: #fff; }
.contact-btns a.call { background: var(--accent); } .contact-btns a.max { background: #7C3AED; } .contact-btns a.maps { background: #16A34A; }
.status-badge { display: inline-block; padding: 3px 9px; border-radius: 6px; font-size: 11px; font-weight: 700; text-transform: uppercase; letter-spacing: 0.3px; }
.status-pending { background: #FEF3C7; color: #92400E; } .status-confirmed { background: #D1FAE5; color: #065F46; } .status-rejected { background: #FEE2E2; color: #991B1B; }
[data-theme="dark"] .status-pending { background: #78350F; color: #FDE68A; } [data-theme="dark"] .status-confirmed { background: #064E3B; color: #6EE7B7; } [data-theme="dark"] .status-rejected { background: #7F1D1D; color: #FCA5A5; }
.city-head { display: flex; align-items: center; gap: 8px; margin-bottom: 10px; }
.city-head h4 { flex: 1; font-size: 15px; }
.service-card { background: var(--card); border-radius: 12px; padding: 14px; margin-bottom: 12px; border: 1px solid var(--border); box-shadow: var(--shadow); }
.service-head { display: flex; justify-content: space-between; align-items: center; margin-bottom: 10px; }
.service-head h4 { font-size: 15px; }
.variant-row { display: grid; grid-template-columns: 1fr 80px 70px 70px 30px; gap: 6px; margin-bottom: 8px; align-items: center; }
.variant-row input, .variant-row select { padding: 7px 6px; font-size: 13px; }
.variant-row .del-btn { padding: 6px; border-radius: 8px; border: none; background: var(--danger); color: #fff; cursor: pointer; font-size: 14px; }
.row { display: flex; gap: 8px; align-items: center; }
.row input { flex: 1; }
.city-chip { display: flex; align-items: center; justify-content: space-between; gap: 8px; padding: 9px 12px; background: var(--bg); border-radius: 9px; margin-bottom: 6px; border: 1px solid var(--border); font-size: 14px; flex-wrap: wrap; }
.city-chip .city-name { flex: 1; min-width: 80px; }
.city-chip input.fee-input { width: 70px; padding: 6px 8px; font-size: 13px; border-radius: 8px; }
.city-chip .fee-suffix { font-size: 12px; color: var(--text-muted); }
.city-chip button { background: var(--danger); color: #fff; border: none; border-radius: 6px; width: 24px; height: 24px; cursor: pointer; font-size: 14px; flex-shrink: 0; }
.counter { display: flex; align-items: center; justify-content: center; gap: 12px; background: var(--bg); border-radius: 10px; padding: 10px; border: 1px solid var(--border); }
.counter button { width: 40px; height: 40px; border-radius: 10px; border: none; background: var(--accent); color: #fff; font-size: 20px; font-weight: 700; cursor: pointer; line-height: 1; }
.counter button:disabled { background: var(--gray-bg); color: var(--gray-text); cursor: not-allowed; opacity: 0.6; }
.counter .val { font-size: 18px; font-weight: 700; min-width: 60px; text-align: center; }
.toggle-label { display: flex; align-items: center; gap: 8px; padding: 10px 12px; background: var(--bg); border-radius: 10px; border: 1px solid var(--border); cursor: pointer; font-size: 14px; margin-bottom: 12px; user-select: none; }
.toggle-label input { width: 18px; height: 18px; flex-shrink: 0; }
.photo-btns { display: flex; gap: 8px; margin-top: 8px; flex-wrap: wrap; }
.photo-btns button { flex: 1; min-width: 130px; padding: 10px 12px; border-radius: 10px; border: 1px solid var(--border); background: var(--card); color: var(--text); font-size: 14px; font-weight: 600; cursor: pointer; }
.thumbs-grid { display: grid; grid-template-columns: repeat(5, 1fr); gap: 6px; margin-top: 10px; }
.thumb { position: relative; aspect-ratio: 1; border-radius: 8px; overflow: hidden; border: 1px solid var(--border); background: var(--bg); }
.thumb img { width: 100%; height: 100%; object-fit: cover; display: block; cursor: pointer; }
.thumb .del { position: absolute; top: 2px; right: 2px; width: 20px; height: 20px; border-radius: 50%; background: rgba(0,0,0,0.65); color: #fff; border: none; font-size: 13px; line-height: 1; cursor: pointer; display: flex; align-items: center; justify-content: center; }
.admin-photos { display: grid; grid-template-columns: repeat(4, 1fr); gap: 6px; margin-top: 8px; }
.admin-photos .thumb img { cursor: zoom-in; }
.lightbox { position: fixed; inset: 0; background: rgba(0,0,0,0.9); z-index: 1000; display: flex; align-items: center; justify-content: center; padding: 20px; cursor: zoom-out; }
.lightbox img { max-width: 100%; max-height: 100%; object-fit: contain; }
.modal-bg { position: fixed; inset: 0; background: rgba(0,0,0,0.6); z-index: 999; display: flex; align-items: center; justify-content: center; padding: 16px; overflow-y: auto; }
.modal { background: var(--card); border-radius: 14px; padding: 18px; max-width: 500px; width: 100%; max-height: 90vh; overflow-y: auto; border: 1px solid var(--border); }
.modal h3 { font-size: 16px; margin-bottom: 12px; }
.day-picker { display: flex; gap: 4px; margin-bottom: 8px; flex-wrap: wrap; }
.day-picker button { padding: 6px 10px; border-radius: 8px; border: 1px solid var(--border); background: var(--card); color: var(--text); font-size: 12px; font-weight: 600; cursor: pointer; flex: 1; min-width: 40px; }
.day-picker button.active { background: var(--accent); color: #fff; border-color: var(--accent); }
.color-pick { display: flex; gap: 6px; flex-wrap: wrap; margin-top: 4px; }
.color-pick button { width: 32px; height: 32px; border-radius: 8px; border: 2px solid transparent; cursor: pointer; padding: 0; }
.color-pick button.active { border-color: var(--text); }
.color-pick .c-yellow { background: #F59E0B; } .color-pick .c-orange { background: #EA580C; } .color-pick .c-purple { background: #7C3AED; } .color-pick .c-red { background: #DC2626; } .color-pick .c-blue { background: #3B82F6; } .color-pick .c-gray { background: #6B7280; }
.success-card { background: var(--card); border-radius: 16px; padding: 24px 18px; border: 2px solid var(--green); text-align: center; margin-bottom: 14px; }
.success-card h2 { font-size: 22px; margin-bottom: 12px; color: var(--green-text); }
.success-icon { font-size: 56px; margin-bottom: 8px; }
.success-details { text-align: left; background: var(--bg); border-radius: 12px; padding: 14px; margin: 16px 0; border: 1px solid var(--border); font-size: 14px; }
.success-details .row-item { padding: 5px 0; display: flex; justify-content: space-between; gap: 8px; }
.success-details .row-item b { text-align: right; }
.task-box { border: 1px solid var(--border); border-radius: 12px; padding: 12px; margin-bottom: 10px; background: var(--bg); }
.task-head { display: flex; justify-content: space-between; align-items: center; margin-bottom: 10px; gap: 8px; }
.task-head h4 { font-size: 14px; }
.task-head button { background: var(--danger); color: #fff; border: none; border-radius: 6px; padding: 4px 10px; cursor: pointer; font-size: 12px; }
.chat-box { border: 1px solid var(--border); border-radius: 12px; padding: 12px; margin-top: 12px; background: var(--bg); }
.chat-msgs { max-height: 260px; overflow-y: auto; margin-bottom: 8px; display: flex; flex-direction: column; gap: 6px; }
.chat-msg { padding: 8px 10px; border-radius: 10px; font-size: 13px; max-width: 85%; word-break: break-word; }
.chat-msg.client { background: var(--card); align-self: flex-start; border: 1px solid var(--border); }
.chat-msg.admin { background: var(--accent); color: #fff; align-self: flex-end; }
.chat-msg .who { font-size: 10px; opacity: 0.7; display: block; margin-bottom: 2px; }
.chat-input-row { display: flex; gap: 6px; }
.chat-input-row input { flex: 1; }
.notify-banner { position: fixed; top: 60px; left: 50%; transform: translateX(-50%); background: #10B981; color: #fff; padding: 12px 18px; border-radius: 12px; font-weight: 600; z-index: 2000; box-shadow: 0 4px 20px rgba(0,0,0,0.3); max-width: 90%; text-align: center; }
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
  <div class="brand" id="brandTitle">__TITLE__</div>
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
  city: '', date: '', startHour: null, selectedHours: [],
  name: '', phone: '', address: '',
  tasks: [{ serviceId: '', variantId: '', area: 0, thickness: 0, qty: 1, unknownVolume: false, manualHours: 1, taskDesc: '', photos: [] }]
};
let SUCCESS_ORDER = null;
let ADMIN = { tab: 'orders', scheduleDate: '', weeklyDay: 0, copyBuffer: null, pollTimer: null, lastIds: {} };
let MOVE_ORDER = null;
let CLIENT_POLL = null;

document.documentElement.setAttribute('data-theme', THEME);
function updateThemeBtn() { const b = document.getElementById('themeBtn'); if (b) b.textContent = THEME === 'dark' ? '☀️' : '🌙'; }
updateThemeBtn();
function toggleTheme() { THEME = THEME === 'dark' ? 'light' : 'dark'; document.documentElement.setAttribute('data-theme', THEME); localStorage.setItem('theme', THEME); updateThemeBtn(); }
function tomorrowStr() { const d = new Date(); d.setDate(d.getDate() + 1); return d.toISOString().split('T')[0]; }
function todayStr() { return new Date().toISOString().split('T')[0]; }
function fmtDate(s) { if (!s) return ''; const [y, m, d] = s.split('-'); return d + '.' + m + '.' + y; }
function dayOfWeek(dateStr) { const [y, m, d] = dateStr.split('-').map(Number); return new Date(y, m - 1, d).getDay(); }
function escapeHtml(s) { return String(s || '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])); }
function phoneDigits(p) { return (p || '').replace(/\D/g, ''); }

function beep() {
  try {
    const ctx = new (window.AudioContext || window.webkitAudioContext)();
    const o = ctx.createOscillator(); const g = ctx.createGain();
    o.connect(g); g.connect(ctx.destination);
    o.frequency.value = 880; o.type = 'sine';
    g.gain.setValueAtTime(0.3, ctx.currentTime);
    g.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + 0.4);
    o.start(ctx.currentTime); o.stop(ctx.currentTime + 0.4);
  } catch (e) {}
}
function showBanner(text, color) {
  const b = document.createElement('div');
  b.className = 'notify-banner';
  b.style.background = color || '#10B981';
  b.textContent = text;
  document.body.appendChild(b);
  setTimeout(() => b.remove(), 6000);
}
function askNotifyPermission() {
  if ('Notification' in window && Notification.permission === 'default') {
    Notification.requestPermission().catch(() => {});
  }
}
function sysNotify(title, body) {
  if ('Notification' in window && Notification.permission === 'granted') {
    try { new Notification(title, {body: body}); } catch (e) {}
  }
}

async function loadData() {
  const res = await fetch('/api/data', { headers: IS_ADMIN ? {'X-Admin-Token': ADMIN_TOKEN} : {} });
  const d = await res.json();
  if (!IS_ADMIN && d.orders_busy) d.orders = d.orders_busy;
  d.coefficients = d.coefficients || [];
  d.slot_statuses = d.slot_statuses || [];
  d.weekly_schedule = d.weekly_schedule || {};
  d.cities = d.cities || [];
  d.orders = d.orders || [];
  d.services = d.services || [];
  d.schedule = d.schedule || {};
  d.maxToken = d.maxToken || "";
  d.maxChatId = d.maxChatId || "";
  DATA = d;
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
    method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({ city: order.city, order: order })
  });
  return await res.json();
}
function getService(id) { return DATA.services.find(s => s.id === id); }
function getVariant(sid, vid) { const s = getService(sid); return s ? s.variants.find(v => v.id === vid) : null; }
function getCityObj(name) { return DATA.cities.find(c => c.name === name) || {name: name, fee: 0, travel_hours: 1, service_ids: []}; }
function getCityFee(name) { return getCityObj(name).fee || 0; }
function getTravelHours(cityName) { const c = DATA.cities.find(x => x.name === cityName); return (c && c.travel_hours) ? parseInt(c.travel_hours) || 1 : 1; }
function getAvailableServices(cityName) { const city = getCityObj(cityName); const ids = city.service_ids || []; if (!ids.length) return DATA.services; return DATA.services.filter(s => ids.includes(s.id)); }
function unitLabel(u) { return { m3: '₽/м³', m2: '₽/м²', h: '₽/ч', sht: '₽/шт' }[u] || u; }
function isUnknownVolumeMode(t) { const v = getVariant(t.serviceId, t.variantId); if (!v) return false; if (v.unit !== 'm3' && v.unit !== 'm2') return false; return t.unknownVolume; }
function isManualTaskMode(t) { const v = getVariant(t.serviceId, t.variantId); if (!v) return false; return v.unit === 'h' || v.unit === 'sht'; }
function isCustomTask(t) { return t.serviceId === 'custom'; }
function calcVolume(t) { const v = getVariant(t.serviceId, t.variantId); if (!v) return 0; if (v.unit === 'm3') return t.area * (t.thickness / 100); if (v.unit === 'm2') return t.area; return t.qty; }
function calcTaskHours(t) { const v = getVariant(t.serviceId, t.variantId); if (!v) return 1; if (isUnknownVolumeMode(t)) return t.manualHours; if (isManualTaskMode(t)) return t.manualHours; const vol = calcVolume(t); const norm = v.norm || 1; return Math.max(1, Math.ceil(vol / norm)); }
function calcHours() { let total = 0; CLIENT.tasks.forEach(t => { if (t.serviceId) total += calcTaskHours(t); }); return Math.max(1, total); }
function coefficientFor(hour, day) { const coefs = DATA.coefficients || []; for (const c of coefs) { const hours = c.hours || []; const days = c.days || []; if (hours.includes(hour) && days.includes(day)) return c; } return null; }
function multiplierFor(hour, day) { const c = coefficientFor(hour, day); return c ? (parseFloat(c.multiplier) || 1) : 1; }
function getSlotStatusById(id) { return (DATA.slot_statuses || []).find(s => s.id === id); }
function getDaySlots(date) {
  const day = dayOfWeek(date); const result = {};
  for (let h = 5; h <= 23; h++) result[h] = {type: 'free'};
  const wk = 'd' + day;
  if (DATA.weekly_schedule && DATA.weekly_schedule[wk]) {
    for (let h = 5; h <= 23; h++) if (DATA.weekly_schedule[wk][h]) result[h] = {type: 'closed', statusId: DATA.weekly_schedule[wk][h]};
  }
  if (DATA.schedule && DATA.schedule[date]) {
    const sc = DATA.schedule[date];
    for (let h = 5; h <= 23; h++) {
      if (sc[h] === 'closed') result[h] = {type: 'closed', statusId: sc[h + '_status'] || null};
      else if (sc[h] && sc[h].statusId) result[h] = {type: 'closed', statusId: sc[h].statusId};
    }
  }
  DATA.orders.forEach(o => {
    if (o.date === date) {
      for (let h = o.start_hour; h < o.end_hour; h++) result[h] = {type: 'busy', order: o};
      const travel = o.travel_hours || 1;
      for (let th = o.end_hour; th < o.end_hour + travel; th++) {
        if (th >= 5 && th <= 23 && (result[th].type === 'free' || result[th].type === 'closed')) result[th] = {type: 'travel', order: o};
      }
    }
  });
  if (date === todayStr()) {
    const nowHour = new Date().getHours();
    for (let h = 5; h <= 23; h++) if (h <= nowHour && result[h].type === 'free') result[h] = {type: 'past'};
  }
  return result;
}
function calcTotal() {
  const hours = calcHours(); const day = CLIENT.date ? dayOfWeek(CLIENT.date) : 0;
  let base = 0, coefAdd = 0, coefInfo = '';
  CLIENT.tasks.forEach(t => {
    if (!t.serviceId) return;
    const v = getVariant(t.serviceId, t.variantId); if (!v) return;
    if (v.unit === 'h') {
      let sum = 0; let usedCoef = null;
      if (CLIENT.startHour === null) sum = v.price * t.manualHours;
      else {
        let hOffset = 0;
        CLIENT.tasks.forEach(tt => {
          if (!tt.serviceId) return;
          const vv = getVariant(tt.serviceId, tt.variantId); if (!vv) return;
          const th = calcTaskHours(tt);
          if (tt === t) {
            for (let i = 0; i < th; i++) {
              const m = multiplierFor(CLIENT.startHour + hOffset + i, day);
              sum += vv.price * m;
              if (m > 1 && !usedCoef) usedCoef = coefficientFor(CLIENT.startHour + hOffset + i, day);
            }
          }
          hOffset += th;
        });
      }
      base += sum;
      if (usedCoef) coefInfo = usedCoef.name + ' ×' + usedCoef.multiplier;
    } else if (isUnknownVolumeMode(t)) { base += DATA.min_order; }
    else {
      const vol = calcVolume(t); const tb = vol * v.price; base += tb;
      if (CLIENT.startHour !== null) {
        let coefSum = 0; const th = calcTaskHours(t);
        for (let i = 0; i < th; i++) { const m = multiplierFor(CLIENT.startHour + i, day); coefSum += (m - 1); }
        if (coefSum > 0) coefAdd += tb * (coefSum / th);
      }
    }
  });
  let subtotal = base + coefAdd; let minApplied = false;
  if (DATA.min_order > 0 && subtotal < DATA.min_order) { subtotal = DATA.min_order; minApplied = true; }
  const fee = getCityFee(CLIENT.city);
  const total = Math.round(subtotal) + fee;
  return {base, coef: coefAdd, total, hours, minApplied, fee, coefInfo};
}
function findContiguousFree(slots, start, n) { if (start < 5 || start + n - 1 > 23) return false; for (let i = 0; i < n; i++) { if (slots[start + i].type !== 'free') return false; } return true; }
function formatPhone(raw) { let digits = (raw || '').replace(/\D/g, ''); if (digits.length === 0) return ''; if (digits[0] === '8') digits = '7' + digits.slice(1); if (digits[0] !== '7') digits = '7' + digits; digits = digits.slice(0, 11); let res = '+7'; if (digits.length > 1) res += ' (' + digits.slice(1, 4); if (digits.length >= 5) res += ') ' + digits.slice(4, 7); if (digits.length >= 8) res += '-' + digits.slice(7, 9); if (digits.length >= 10) res += '-' + digits.slice(9, 11); return res; }
function onPhoneInput(el) { const f = formatPhone(el.value); el.value = f; CLIENT.phone = f; }
function compressImage(file, maxW, quality) { return new Promise((resolve, reject) => { const reader = new FileReader(); reader.onload = e => { const img = new Image(); img.onload = () => { let w = img.width, h = img.height; if (w > maxW) { h = h * (maxW / w); w = maxW; } const canvas = document.createElement('canvas'); canvas.width = w; canvas.height = h; const ctx = canvas.getContext('2d'); ctx.drawImage(img, 0, 0, w, h); resolve(canvas.toDataURL('image/jpeg', quality)); }; img.onerror = reject; img.src = e.target.result; }; reader.onerror = reject; reader.readAsDataURL(file); }); }
async function handlePhotos(taskIdx, fileList) { const files = Array.from(fileList || []); const t = CLIENT.tasks[taskIdx]; for (const f of files) { if (t.photos.length >= 5) { alert('Максимум 5 фото'); break; } if (!f.type.startsWith('image/')) continue; try { t.photos.push(await compressImage(f, 1000, 0.7)); } catch (e) {} } renderClient(); }
function removePhoto(taskIdx, idx) { CLIENT.tasks[taskIdx].photos.splice(idx, 1); renderClient(); }
function triggerCamera(taskIdx) { const el = document.getElementById('cameraInput' + taskIdx); if (el) el.click(); }
function triggerGallery(taskIdx) { const el = document.getElementById('galleryInput' + taskIdx); if (el) el.click(); }
function openLightbox(src) { const lb = document.createElement('div'); lb.className = 'lightbox'; lb.onclick = () => lb.remove(); const img = document.createElement('img'); img.src = src; lb.appendChild(img); document.body.appendChild(lb); }
function addTask() { CLIENT.tasks.push({ serviceId: '', variantId: '', area: 0, thickness: 0, qty: 1, unknownVolume: false, manualHours: 1, taskDesc: '', photos: [] }); renderClient(); }
function removeTask(idx) { if (CLIENT.tasks.length <= 1) return; CLIENT.tasks.splice(idx, 1); CLIENT.startHour = null; CLIENT.selectedHours = []; renderClient(); }
function handleTaskService(taskIdx, val) { const t = CLIENT.tasks[taskIdx]; t.serviceId = val; const s = getService(val); if (s && s.variants.length) t.variantId = s.variants[0].id; t.unknownVolume = false; t.manualHours = 1; t.photos = []; CLIENT.startHour = null; CLIENT.selectedHours = []; renderClient(); }
function handleTaskVariant(taskIdx, val) { const t = CLIENT.tasks[taskIdx]; t.variantId = val; t.unknownVolume = false; t.manualHours = 1; CLIENT.startHour = null; CLIENT.selectedHours = []; renderClient(); }
function handleTaskArea(taskIdx, val) { CLIENT.tasks[taskIdx].area = parseFloat(val) || 0; CLIENT.startHour = null; renderClient(); }
function handleTaskThickness(taskIdx, val) { CLIENT.tasks[taskIdx].thickness = parseFloat(val) || 0; CLIENT.startHour = null; renderClient(); }
function handleTaskQty(taskIdx, val) { CLIENT.tasks[taskIdx].qty = parseFloat(val) || 1; CLIENT.startHour = null; renderClient(); }
function handleTaskUnknownVolume(taskIdx, checked) { const t = CLIENT.tasks[taskIdx]; t.unknownVolume = checked; t.manualHours = 1; CLIENT.startHour = null; CLIENT.selectedHours = []; renderClient(); }
function handleTaskTaskDesc(taskIdx, val) { CLIENT.tasks[taskIdx].taskDesc = val; }
function handleTaskManualHours(taskIdx, delta) { const t = CLIENT.tasks[taskIdx]; let nh = t.manualHours + delta; if (nh < 1) nh = 1; if (nh > 5) nh = 5; t.manualHours = nh; CLIENT.startHour = null; CLIENT.selectedHours = []; renderClient(); }
function handleCityChange(val) { CLIENT.city = val; CLIENT.startHour = null; CLIENT.selectedHours = []; renderClient(); }
function handleDateChange(val) { CLIENT.date = val; CLIENT.startHour = null; CLIENT.selectedHours = []; renderClient(); }
function handleNameChange(val) { CLIENT.name = val; }
function handleAddressChange(val) { CLIENT.address = val; }
function pickStartHour(h) {
  const slots = getDaySlots(CLIENT.date); if (slots[h].type !== 'free') return;
  const needed = calcHours(); const travel = getTravelHours(CLIENT.city);
  if (!findContiguousFree(slots, h, needed + travel)) { alert('Недоступно ' + needed + ' ч. работы + ' + travel + ' ч. дороги подряд'); return; }
  CLIENT.startHour = h; CLIENT.selectedHours = []; for (let i = 0; i < needed; i++) CLIENT.selectedHours.push(h + i); renderClient();
}
function renderSlotHtml(h, slots, selectedArr, day, options) {
  const st = slots[h]; const selected = selectedArr.includes(h); const coef = coefficientFor(h, day);
  let cls = 'slot', sub = '', badge = '', onclick = '';
  if (options.mode === 'client') {
    const needed = calcHours(); const travel = getTravelHours(CLIENT.city);
    let isTravelSelected = false; let isWorkSelected = selected;
    if (CLIENT.startHour !== null) { const travelStart = CLIENT.startHour + needed; const travelEnd = travelStart + travel; if (h >= travelStart && h < travelEnd) isTravelSelected = true; }
    if (st.type === 'busy' || st.type === 'past') cls += ' busy';
    if (st.type === 'closed') { cls += ' closed'; if (st.statusId) { const s = getSlotStatusById(st.statusId); if (s) { cls += ' slot-closed-' + s.color; sub = s.label; } } }
    if (st.type === 'travel') { cls += ' travel'; sub = '🚗 Дорога #' + st.order.number; }
    if (st.type === 'past') cls += ' past';
    if (isWorkSelected) cls += ' selected';
    if (isTravelSelected) { cls += ' travel-selected'; sub = '🚗 Дорога'; }
    onclick = 'pickStartHour(' + h + ')';
  } else {
    if (st.type === 'busy') { cls += ' busy booked'; const o = st.order; sub = '#' + o.number + ' ' + (o.city || ''); onclick = 'openMoveOrder(' + o.id + ')'; }
    else if (st.type === 'travel') { cls += ' travel'; const o = st.order; sub = '🚗 #' + o.number; onclick = 'openMoveOrder(' + o.id + ')'; }
    else if (st.type === 'closed') { cls += ' closed'; if (st.statusId) { const s = getSlotStatusById(st.statusId); if (s) { cls += ' slot-closed-' + s.color; sub = s.label; } } onclick = 'openSlotStatusMenu(' + h + ')'; }
    else if (st.type === 'past') { cls += ' past'; onclick = ''; }
    else onclick = 'toggleSlot(' + h + ')';
  }
  if (coef && (st.type === 'free' || st.type === 'busy' || st.type === 'travel')) badge = '<span class="badge badge-' + coef.color + '">×' + coef.multiplier + '</span>';
  return '<div class="' + cls + '" onclick="' + onclick + '">' + h + ':00' + badge + (sub ? '<div class="sub">' + escapeHtml(sub) + '</div>' : '') + '</div>';
}
function renderTaskCard(t, idx, avail, travelH) {
  const v0 = getVariant(t.serviceId, t.variantId);
  const isVolUnit = v0 && (v0.unit === 'm3' || v0.unit === 'm2');
  const service = getService(t.serviceId);
  let html = '<div class="task-box"><div class="task-head"><h4>Задача ' + (idx + 1) + '</h4>';
  if (CLIENT.tasks.length > 1) html += '<button onclick="removeTask(' + idx + ')">Удалить</button>';
  html += '</div><div class="field"><label>Услуга</label><select onchange="handleTaskService(' + idx + ', this.value)"><option value="">— выберите —</option>';
  avail.forEach(s => { html += '<option value="' + s.id + '"' + (s.id === t.serviceId ? ' selected' : '') + '>' + escapeHtml(s.name) + '</option>'; });
  html += '</select></div>';
  if (service && service.variants.length > 1) {
    html += '<div class="field"><label>Вариант</label><select onchange="handleTaskVariant(' + idx + ', this.value)">';
    service.variants.forEach(vr => { html += '<option value="' + vr.id + '"' + (vr.id === t.variantId ? ' selected' : '') + '>' + escapeHtml(vr.name) + ' — ' + vr.price + ' ' + unitLabel(vr.unit) + '</option>'; });
    html += '</select></div>';
  }
  const v = v0;
  if (v) {
    if (isVolUnit) html += '<label class="toggle-label"><input type="checkbox"' + (t.unknownVolume ? ' checked' : '') + ' onchange="handleTaskUnknownVolume(' + idx + ', this.checked)"><span>Не знаю точный объём</span></label>';
    if (isVolUnit && !t.unknownVolume) {
      if (v.unit === 'm3') {
        html += '<div class="field"><label>Площадь (м²)</label><input type="number" value="' + t.area + '" onchange="handleTaskArea(' + idx + ', this.value)"></div>';
        html += '<div class="field"><label>Толщина слоя (см)</label><input type="number" value="' + t.thickness + '" onchange="handleTaskThickness(' + idx + ', this.value)"></div>';
        html += '<div class="info-box">Объём: <b>' + calcVolume(t).toFixed(2) + ' м³</b>, время: <b>' + calcTaskHours(t) + ' ч.</b></div>';
      } else {
        html += '<div class="field"><label>Площадь (м²)</label><input type="number" value="' + t.area + '" onchange="handleTaskArea(' + idx + ', this.value)"></div>';
        html += '<div class="info-box">Время: <b>' + calcTaskHours(t) + ' ч.</b></div>';
      }
    } else if (isVolUnit && t.unknownVolume) {
      html += '<div class="field"><label>Время работы</label><div class="counter">';
      html += '<button onclick="handleTaskManualHours(' + idx + ', -1)"' + (t.manualHours <= 1 ? ' disabled' : '') + '>−</button>';
      html += '<div class="val">' + t.manualHours + ' ч.</div>';
      html += '<button onclick="handleTaskManualHours(' + idx + ', 1)"' + (t.manualHours >= 5 ? ' disabled' : '') + '>+</button>';
      html += '</div></div>';
    } else if (isManualTaskMode(t)) {
      if (v.unit === 'h') {
        html += '<div class="field"><label>Опишите задачу</label><textarea onchange="handleTaskTaskDesc(' + idx + ', this.value)">' + escapeHtml(t.taskDesc) + '</textarea></div>';
        html += '<div class="field"><label>Часов (1–5)</label><div class="counter">';
        html += '<button onclick="handleTaskManualHours(' + idx + ', -1)"' + (t.manualHours <= 1 ? ' disabled' : '') + '>−</button>';
        html += '<div class="val">' + t.manualHours + ' ч.</div>';
        html += '<button onclick="handleTaskManualHours(' + idx + ', 1)"' + (t.manualHours >= 5 ? ' disabled' : '') + '>+</button>';
        html += '</div></div>';
      } else {
        html += '<div class="field"><label>Опишите задачу</label><textarea onchange="handleTaskTaskDesc(' + idx + ', this.value)">' + escapeHtml(t.taskDesc) + '</textarea></div>';
        html += '<div class="field"><label>Количество (шт.)</label><input type="number" value="' + t.qty + '" onchange="handleTaskQty(' + idx + ', this.value)"></div>';
      }
    }
    if (isCustomTask(t)) {
      html += '<div class="field"><label>Фото (до 5)</label><div class="photo-btns">';
      html += '<button type="button" onclick="triggerCamera(' + idx + ')">📷 Фото</button><button type="button" onclick="triggerGallery(' + idx + ')">🖼️ Галерея</button>';
      html += '</div>';
      html += '<input type="file" id="cameraInput' + idx + '" accept="image/*" capture="environment" class="hidden" onchange="handlePhotos(' + idx + ', this.files); this.value=\'\';">';
      html += '<input type="file" id="galleryInput' + idx + '" accept="image/*" multiple class="hidden" onchange="handlePhotos(' + idx + ', this.files); this.value=\'\';">';
      html += '</div>';
      if (t.photos.length > 0) {
        html += '<div class="thumbs-grid">';
        t.photos.forEach((p, pi) => { html += '<div class="thumb"><img src="' + p + '" onclick="openLightbox(this.src)"><button class="del" onclick="removePhoto(' + idx + ', ' + pi + ')">×</button></div>'; });
        html += '</div>';
      }
    }
  }
  html += '</div>';
  return html;
}
function renderClient() {
  if (!DATA) return;
  if (SUCCESS_ORDER) { renderSuccessScreen(); return; }
  if (!CLIENT.city) CLIENT.city = DATA.cities[0]?.name || '';
  if (!CLIENT.date) CLIENT.date = tomorrowStr();
  const avail = getAvailableServices(CLIENT.city);
  CLIENT.tasks.forEach(t => { if (!t.serviceId) { const first = avail[0]; if (first) { t.serviceId = first.id; t.variantId = first.variants[0]?.id || ''; } } });
  const day = CLIENT.date ? dayOfWeek(CLIENT.date) : 0;
  const travelH = getTravelHours(CLIENT.city);
  let html = '<h2 style="margin-bottom:14px;font-size:18px;">Оформление заказа</h2>';
  html += '<div class="card"><h3><span class="step-num">1</span>Локация</h3><div class="field"><label>Населённый пункт</label><select onchange="handleCityChange(this.value)">';
  DATA.cities.forEach(c => { const label = c.fee > 0 ? (c.name + ' (+' + c.fee + ' ₽ выезд)') : c.name; html += '<option value="' + escapeHtml(c.name) + '"' + (c.name === CLIENT.city ? ' selected' : '') + '>' + escapeHtml(label) + '</option>'; });
  html += '</select></div></div>';
  html += '<div class="card"><h3><span class="step-num">2</span>Задачи</h3>';
  CLIENT.tasks.forEach((t, idx) => { html += renderTaskCard(t, idx, avail, travelH); });
  html += '<button class="btn btn-outline" style="width:100%;" onclick="addTask()">+ Добавить задачу</button>';
  const h = calcHours();
  html += '<div class="info-box" style="background:var(--accent);color:#fff;margin-top:12px;"><b>Расчётное время: ' + h + ' ч. (+' + travelH + ' ч. на дорогу)</b></div>';
  html += '</div>';
  html += '<div class="card"><h3><span class="step-num">3</span>Дата и время</h3><div class="field"><label>Дата</label><input type="date" value="' + CLIENT.date + '" onchange="handleDateChange(this.value)"></div>';
  const slots = getDaySlots(CLIENT.date); const neededHours = calcHours();
  html += '<div class="slots-grid">';
  for (let hh = 5; hh <= 23; hh++) html += renderSlotHtml(hh, slots, CLIENT.selectedHours, day, {mode: 'client'});
  html += '</div>';
  if (CLIENT.startHour !== null) html += '<div class="info-box">Выбрано: <b>' + CLIENT.startHour + ':00 – ' + (CLIENT.startHour + neededHours) + ':00</b> (' + neededHours + ' ч.), затем 🚗 дорога ' + travelH + ' ч.</div>';
  html += '</div>';
  const calc = calcTotal();
  html += '<div class="card"><h3><span class="step-num">4</span>Контакты</h3>';
  html += '<div class="field"><label>Имя *</label><input type="text" value="' + escapeHtml(CLIENT.name) + '" onchange="handleNameChange(this.value)"></div>';
  html += '<div class="field"><label>Телефон *</label><input type="tel" value="' + escapeHtml(CLIENT.phone) + '" oninput="onPhoneInput(this)" placeholder="+7 (999) 000-00-00"></div>';
  html += '<div class="field"><label>Адрес *</label><input type="text" value="' + escapeHtml(CLIENT.address) + '" onchange="handleAddressChange(this.value)"></div>';
  html += '<div class="info-box">';
  CLIENT.tasks.forEach((t, idx) => { if (!t.serviceId) return; const v = getVariant(t.serviceId, t.variantId); const s = getService(t.serviceId); html += '<div class="info-row"><span>Задача ' + (idx + 1) + '</span><span>' + (s ? escapeHtml(s.name) : '') + ' / ' + (v ? escapeHtml(v.name) : '') + '</span></div>'; });
  html += '<div class="info-row"><span>Время работы</span><span>' + calc.hours + ' ч. + ' + travelH + ' ч. дорога</span></div>';
  if (calc.minApplied) html += '<div class="info-row"><span>Применена минимальная сумма: ' + DATA.min_order + ' ₽</span><span></span></div>';
  if (calc.fee > 0) html += '<div class="info-row"><span>Выезд в ' + escapeHtml(CLIENT.city) + '</span><span>+' + calc.fee + ' ₽</span></div>';
  html += '<div class="info-row total"><span>Итого</span><span>' + calc.total + ' ₽</span></div></div>';
  html += '<button class="btn" style="width:100%;margin-top:12px;" onclick="submitOrder()">Оформить заявку</button>';
  html += '</div>';
  document.getElementById('clientView').innerHTML = html;
}
function renderSuccessScreen() {
  const o = SUCCESS_ORDER; if (!o) return;
  const day = dayOfWeek(o.date);
  const dayNames = ['Воскресенье', 'Понедельник', 'Вторник', 'Среда', 'Четверг', 'Пятница', 'Суббота'];
  let html = '<div class="success-card"><div class="success-icon">✅</div>';
  html += '<h2>Заявка #' + o.number + ' принята!</h2>';
  html += '<div style="color:var(--text-muted);margin-bottom:14px;">Мы свяжемся с вами</div>';
  html += '<div class="success-details">';
  const tasks = o.tasks || [];
  tasks.forEach((t, i) => { html += '<div class="row-item"><span>Задача ' + (i + 1) + '</span><b>' + escapeHtml(t.service_name) + ' / ' + escapeHtml(t.variant_name) + '</b></div>'; });
  html += '<div class="row-item"><span>Село</span><b>' + escapeHtml(o.city) + '</b></div>';
  if (o.address) html += '<div class="row-item"><span>Адрес</span><b>' + escapeHtml(o.address) + '</b></div>';
  html += '<div class="row-item"><span>Дата</span><b>' + fmtDate(o.date) + ' (' + dayNames[day] + ')</b></div>';
  html += '<div class="row-item"><span>Время</span><b id="succTime">' + o.start_hour + ':00 – ' + o.end_hour + ':00</b></div>';
  html += '<div class="row-item"><span>Дорога</span><b>+' + (o.travel_hours || 1) + ' ч.</b></div>';
  html += '<div class="row-item" style="border-top:1px solid var(--border);margin-top:8px;padding-top:10px;"><span>Итого</span><b style="color:var(--accent);font-size:17px;">' + o.total + ' ₽</b></div>';
  html += '</div>';
  html += '<div class="chat-box" id="clientChatBox">';
  html += '<h3 style="font-size:14px;margin-bottom:8px;">💬 Вопросы по заявке</h3>';
  html += '<div class="chat-msgs" id="clientChatMsgs"></div>';
  html += '<div class="chat-input-row"><input type="text" id="clientChatInput" placeholder="Напишите вопрос..."><button class="btn btn-sm" onclick="sendClientMsg()">Отправить</button></div>';
  html += '</div>';
  html += '<button class="btn btn-outline" style="width:100%;margin-top:12px;" onclick="newOrder()">Оформить ещё один заказ</button>';
  html += '</div>';
  document.getElementById('clientView').innerHTML = html;
  renderClientChatMsgs(o.messages || []);
  startClientPoll();
}
function renderClientChatMsgs(msgs) {
  const el = document.getElementById('clientChatMsgs'); if (!el) return;
  el.innerHTML = '';
  msgs.forEach(m => {
    const d = document.createElement('div');
    d.className = 'chat-msg ' + (m.sender === 'admin' ? 'admin' : 'client');
    d.innerHTML = '<span class="who">' + (m.sender === 'admin' ? 'Админ' : 'Вы') + '</span>' + escapeHtml(m.text);
    el.appendChild(d);
  });
  el.scrollTop = el.scrollHeight;
}
async function sendClientMsg() {
  const inp = document.getElementById('clientChatInput'); if (!inp) return;
  const text = inp.value.trim(); if (!text || !SUCCESS_ORDER) return;
  inp.value = '';
  await fetch('/api/order-message', {
    method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({order_id: SUCCESS_ORDER.id, text: text, sender: 'client'})
  });
  await refreshClientStatus(true);
}
async function refreshClientStatus(silent) {
  if (!SUCCESS_ORDER) return;
  try {
    const res = await fetch('/api/order-status/' + SUCCESS_ORDER.id);
    if (!res.ok) return;
    const st = await res.json();
    const oldStart = SUCCESS_ORDER.start_hour;
    const oldEnd = SUCCESS_ORDER.end_hour;
    const oldMsgs = (SUCCESS_ORDER.messages || []).length;
    SUCCESS_ORDER.start_hour = st.start_hour;
    SUCCESS_ORDER.end_hour = st.end_hour;
    SUCCESS_ORDER.status = st.status;
    SUCCESS_ORDER.messages = st.messages || [];
    if ((st.start_hour !== oldStart || st.end_hour !== oldEnd) && !silent) {
      showBanner('⏰ Время изменено: ' + st.start_hour + ':00–' + st.end_hour + ':00', '#F59E0B');
      beep();
      sysNotify('Заявка #' + SUCCESS_ORDER.number, 'Время изменено на ' + st.start_hour + ':00–' + st.end_hour + ':00');
    }
    if ((st.messages || []).length > oldMsgs) {
      const last = st.messages[st.messages.length - 1];
      if (last.sender === 'admin') { beep(); if (!silent) { showBanner('💬 Сообщение от администратора', '#3B82F6'); sysNotify('Сообщение от администратора', last.text); } }
    }
    const tEl = document.getElementById('succTime');
    if (tEl) tEl.textContent = st.start_hour + ':00 – ' + st.end_hour + ':00';
    renderClientChatMsgs(st.messages || []);
  } catch (e) {}
}
function startClientPoll() {
  if (CLIENT_POLL) clearInterval(CLIENT_POLL);
  CLIENT_POLL = setInterval(() => { if (SUCCESS_ORDER && !IS_ADMIN) refreshClientStatus(false); }, 15000);
}
function newOrder() {
  SUCCESS_ORDER = null; CLIENT.startHour = null; CLIENT.selectedHours = [];
  CLIENT.name = ''; CLIENT.phone = ''; CLIENT.address = '';
  CLIENT.tasks = [{ serviceId: '', variantId: '', area: 0, thickness: 0, qty: 1, unknownVolume: false, manualHours: 1, taskDesc: '', photos: [] }];
  if (CLIENT_POLL) { clearInterval(CLIENT_POLL); CLIENT_POLL = null; }
  renderClient();
}
async function submitOrder() {
  if (!CLIENT.name || CLIENT.name.trim().length < 2) { alert('Введите имя'); return; }
  if (phoneDigits(CLIENT.phone).length < 11) { alert('Введите полный телефон'); return; }
  if (!CLIENT.address || CLIENT.address.trim().length < 3) { alert('Введите адрес'); return; }
  if (CLIENT.startHour === null) { alert('Выберите время'); return; }
  for (const t of CLIENT.tasks) {
    const v = getVariant(t.serviceId, t.variantId);
    if (!v) { alert('Выберите услугу во всех задачах'); return; }
    const isVolUnit = v.unit === 'm3' || v.unit === 'm2';
    if (isVolUnit && !t.unknownVolume && calcVolume(t) <= 0) { alert('Укажите объём или включите «Не знаю точный объём»'); return; }
    if (isCustomTask(t) && (!t.taskDesc || !t.taskDesc.trim())) { alert('Опишите задачу'); return; }
  }
  const calc = calcTotal(); const hours = calc.hours;
  const endHour = CLIENT.startHour + hours;
  const travelH = getTravelHours(CLIENT.city);
  const travelEnd = Math.min(endHour + travelH, 23);
  const tasksPayload = CLIENT.tasks.map(t => {
    const v = getVariant(t.serviceId, t.variantId); const s = getService(t.serviceId);
    let detailsText = v.name;
    if (isUnknownVolumeMode(t)) detailsText = 'Объём не указан (бронь ' + t.manualHours + ' ч.)';
    else if (v.unit === 'm3') detailsText = v.name + ' (' + t.area + 'м²/' + t.thickness + 'см)';
    else if (v.unit === 'm2') detailsText = v.name + ' (' + t.area + 'м²)';
    else if (v.unit === 'h') detailsText = v.name + (t.taskDesc ? ' (' + t.taskDesc + ')' : '') + ' — ' + t.manualHours + ' ч.';
    else detailsText = v.name + ' (' + t.qty + ' ед.)';
    return { service_id: t.serviceId, variant_id: t.variantId, service_name: s.name, variant_name: v.name, params: {area: t.area, thickness: t.thickness, qty: t.qty}, volume: calcVolume(t), hours: calcTaskHours(t), task_desc: t.taskDesc || '', unknown_volume: isUnknownVolumeMode(t) || false, photos: t.photos.slice(), details: detailsText };
  });
  const first = tasksPayload[0];
  const order = {
    city: CLIENT.city, city_fee: calc.fee,
    service_id: first.service_id, variant_id: first.variant_id,
    service_name: first.service_name, variant_name: first.variant_name,
    params: first.params, volume: first.volume, hours: hours,
    date: CLIENT.date, start_hour: CLIENT.startHour, end_hour: endHour,
    travel_hour: endHour < 23 ? endHour : null, travel_hours: travelH,
    travel_end: endHour < 23 ? travelEnd : null,
    name: CLIENT.name.trim(), phone: CLIENT.phone, address: CLIENT.address,
    task_desc: first.task_desc, unknown_volume: first.unknown_volume,
    photos: first.photos,
    status: tasksPayload.some(t => t.service_id === 'custom') ? 'pending' : 'confirmed',
    total: calc.total,
    details: tasksPayload.map((t, i) => (i+1) + ') ' + t.details).join('; '),
    tasks: tasksPayload,
    messages: [],
    created: new Date().toISOString(),
    updated_at: new Date().toISOString()
  };
  try {
    const resp = await submitOrderApi(order);
    if (resp.error) { alert('Ошибка: ' + resp.error); await loadData(); renderClient(); return; }
    order.id = resp.id; order.number = resp.number;
    DATA.orders.push(order);
    SUCCESS_ORDER = order;
    renderClient();
  } catch (e) { alert('Ошибка сети: ' + e.message); }
}

function renderAdmin() {
  if (!DATA) return;
  if (!ADMIN.scheduleDate) ADMIN.scheduleDate = tomorrowStr();
  let html = '<h2 style="margin-bottom:14px;font-size:18px;">Админ-панель</h2>';
  html += '<div class="admin-tabs">';
  ['orders', 'schedule', 'services', 'settings'].forEach(t => {
    const labels = {orders: 'Заявки', schedule: 'Расписание', services: 'Услуги', settings: 'Настройки'};
    html += '<button class="' + (ADMIN.tab === t ? 'active' : '') + '" onclick="switchAdminTab(\'' + t + '\')">' + labels[t] + '</button>';
  });
  html += '<button onclick="manualRefresh()" style="margin-left:auto;">🔄</button>';
  html += '</div>';
  if (ADMIN.tab === 'orders') html += renderAdminOrders();
  else if (ADMIN.tab === 'schedule') html += renderAdminSchedule();
  else if (ADMIN.tab === 'services') html += renderAdminServices();
  else if (ADMIN.tab === 'settings') html += renderAdminSettings();
  document.getElementById('adminView').innerHTML = html;
  if (ADMIN.tab === 'orders') renderAdminChats();
}
async function manualRefresh() { await loadData(); renderAdmin(); }
function startAdminPoll() {
  if (ADMIN.pollTimer) clearInterval(ADMIN.pollTimer);
  ADMIN.pollTimer = setInterval(async () => {
    if (!IS_ADMIN || ADMIN.tab !== 'orders') return;
    try {
      const oldIds = new Set((DATA.orders || []).map(o => o.id));
      await loadData();
      const newOrders = (DATA.orders || []).filter(o => !oldIds.has(o.id));
      if (newOrders.length) {
        newOrders.forEach(o => {
          beep();
          showBanner('🆕 Новая заявка #' + o.number + ' — ' + (o.city || ''), '#10B981');
          sysNotify('Новая заявка #' + o.number, (o.city || '') + ' / ' + (o.service_name || ''));
        });
        renderAdmin();
      } else {
        const oldMsgCounts = ADMIN.lastMsgCounts || {};
        let hasNewMsg = false;
        (DATA.orders || []).forEach(o => {
          const c = (o.messages || []).length;
          if (oldMsgCounts[o.id] !== undefined && c > oldMsgCounts[o.id]) {
            hasNewMsg = true;
            const last = o.messages[c - 1];
            if (last.sender === 'client') { beep(); showBanner('💬 Сообщение от клиента #' + o.number, '#3B82F6'); sysNotify('Сообщение от клиента', last.text); }
          }
        });
        if (hasNewMsg) renderAdmin();
      }
      ADMIN.lastMsgCounts = {};
      (DATA.orders || []).forEach(o => { ADMIN.lastMsgCounts[o.id] = (o.messages || []).length; });
    } catch (e) {}
  }, 10000);
}
function switchAdminTab(t) { ADMIN.tab = t; renderAdmin(); }
function maxLink(phone) { let digits = phoneDigits(phone); if (digits.length === 11 && digits[0] === '8') digits = '7' + digits.slice(1); return 'https://max.ru/' + digits; }
function mapsLink(order) { const parts = [order.city || '', order.address || ''].filter(x => x && x.trim()); const q = parts.join(', '); if (!q) return ''; return 'https://www.google.com/maps/search/?api=1&query=' + encodeURIComponent(q); }
function statusBadge(status) { if (status === 'pending') return '<span class="status-badge status-pending">На проверке</span>'; if (status === 'confirmed') return '<span class="status-badge status-confirmed">Подтверждена</span>'; if (status === 'rejected') return '<span class="status-badge status-rejected">Отклонена</span>'; return ''; }
function renderAdminOrders() {
  let html = '';
  const orders = [...DATA.orders].sort((a, b) => b.id - a.id);
  if (!orders.length) return '<div class="card">Заявок пока нет</div>';
  orders.forEach(o => {
    const st = o.status || 'confirmed';
    let tasksHtml = '';
    const tasks = o.tasks || [];
    if (tasks.length > 1) {
      tasksHtml = '<div style="margin:6px 0;">';
      tasks.forEach((t, i) => { tasksHtml += '<div class="order-line">' + (i+1) + ') ' + escapeHtml(t.service_name) + ' — ' + escapeHtml(t.details) + '</div>'; if (t.task_desc) tasksHtml += '<div class="order-line" style="font-size:12px;color:var(--text-muted);">✏️ ' + escapeHtml(t.task_desc) + '</div>'; });
      tasksHtml += '</div>';
    }
    let photosHtml = ''; let allPhotos = [];
    if (tasks.length) tasks.forEach(t => { if (t.photos) allPhotos.push(...t.photos); });
    else if (o.photos) allPhotos = o.photos;
    if (allPhotos.length) { photosHtml = '<div class="admin-photos">'; allPhotos.forEach(p => { photosHtml += '<div class="thumb"><img src="' + p + '" onclick="openLightbox(this.src)"></div>'; }); photosHtml += '</div>'; }
    let actionsHtml = '<div class="order-actions">';
    if (st === 'pending') { actionsHtml += '<button class="btn btn-green btn-sm" onclick="confirmOrder(' + o.id + ')">✓ Подтвердить</button><button class="btn btn-red btn-sm" onclick="rejectOrder(' + o.id + ')">Отклонить</button>'; }
    else { actionsHtml += '<button class="btn btn-sm" onclick="openMoveOrder(' + o.id + ')">Перенести</button><button class="btn btn-red btn-sm" onclick="rejectOrder(' + o.id + ')">Отменить</button>'; }
    actionsHtml += '</div>';
    const mapUrl = mapsLink(o);
    let addressHtml = '';
    if (o.address) { addressHtml = '<div class="order-line">Адрес: <span style="color:var(--accent);">' + escapeHtml(o.address) + '</span></div>'; if (mapUrl) addressHtml += '<div style="margin-top:6px;"><a href="' + mapUrl + '" target="_blank" style="display:inline-flex;padding:7px 11px;border-radius:8px;font-weight:600;font-size:13px;color:#fff;background:#16A34A;text-decoration:none;">📍 Google Карты</a></div>'; }
    else addressHtml = '<div class="order-line">Адрес: —</div>';
    const travelH = o.travel_hours || 1;
    html += '<div class="order-card">';
    html += '<div class="order-head"><div class="order-num">#' + o.number + ' ' + statusBadge(st) + '</div><div class="order-date">' + fmtDate(o.date) + ' | ' + o.start_hour + ':00–' + o.end_hour + ':00 (' + o.hours + ' ч.) + 🚗 ' + travelH + ' ч.</div></div>';
    html += '<div class="order-line"><b>' + escapeHtml(o.city) + ' | ' + escapeHtml(o.service_name) + '</b></div>';
    html += '<div class="order-line">' + escapeHtml(o.details) + '</div>';
    html += tasksHtml + photosHtml;
    html += '<div class="order-line" style="margin-top:8px;">Клиент: <b>' + escapeHtml(o.name) + '</b></div>';
    html += '<div class="order-line">Телефон: <b>' + escapeHtml(o.phone) + '</b></div>';
    html += addressHtml;
    html += '<div class="contact-btns"><a class="call" href="tel:' + escapeHtml(o.phone) + '">📞 Позвонить</a><a class="max" href="' + maxLink(o.phone) + '" target="_blank">💬 MAX</a></div>';
    html += actionsHtml;
    html += '<div class="chat-box" id="adminChatBox' + o.id + '">';
    html += '<h3 style="font-size:13px;margin-bottom:6px;">💬 Чат с клиентом</h3>';
    html += '<div class="chat-msgs" id="adminChatMsgs' + o.id + '"></div>';
    html += '<div class="chat-input-row"><input type="text" id="adminChatInput' + o.id + '" placeholder="Ответить клиенту..."><button class="btn btn-sm" onclick="sendAdminMsg(' + o.id + ')">Отправить</button></div>';
    html += '</div>';
    html += '</div>';
  });
  return html;
}
function renderAdminChats() {
  (DATA.orders || []).forEach(o => {
    const el = document.getElementById('adminChatMsgs' + o.id);
    if (!el) return;
    el.innerHTML = '';
    (o.messages || []).forEach(m => {
      const d = document.createElement('div');
      d.className = 'chat-msg ' + (m.sender === 'admin' ? 'admin' : 'client');
      d.innerHTML = '<span class="who">' + (m.sender === 'admin' ? 'Вы' : 'Клиент') + '</span>' + escapeHtml(m.text);
      el.appendChild(d);
    });
    el.scrollTop = el.scrollHeight;
  });
}
async function sendAdminMsg(orderId) {
  const inp = document.getElementById('adminChatInput' + orderId); if (!inp) return;
  const text = inp.value.trim(); if (!text) return;
  inp.value = '';
  await fetch('/api/order-message', {
    method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({order_id: orderId, text: text, sender: 'admin'})
  });
  await loadData();
  renderAdmin();
}
async function confirmOrder(id) { const o = DATA.orders.find(x => x.id === id); if (!o) return; o.status = 'confirmed'; await saveData(); renderAdmin(); }
async function rejectOrder(id) { if (!confirm('Удалить заявку?')) return; DATA.orders = DATA.orders.filter(o => o.id !== id); await saveData(); renderAdmin(); }
function renderAdminSchedule() {
  let html = '<div class="card"><label>Дата</label><input type="date" value="' + ADMIN.scheduleDate + '" onchange="ADMIN.scheduleDate=this.value;renderAdmin()"></div>';
  html += '<div class="card" style="background:var(--yellow);color:var(--yellow-text);font-size:13px;">ℹ️ 🚗 Жёлтые плитки — время на дорогу.</div>';
  const day = dayOfWeek(ADMIN.scheduleDate); const slots = getDaySlots(ADMIN.scheduleDate);
  html += '<div class="card"><div class="city-head"><h4>Расписание на ' + fmtDate(ADMIN.scheduleDate) + '</h4>';
  html += '<button class="btn btn-sm" onclick="openAll()">Открыть</button><button class="btn btn-red btn-sm" onclick="closeAll()">Закрыть</button></div><div class="slots-grid">';
  for (let h = 5; h <= 23; h++) html += renderSlotHtml(h, slots, [], day, {mode: 'admin'});
  html += '</div></div>';
  return html;
}
async function toggleSlot(hour) {
  const dateKey = ADMIN.scheduleDate;
  if (!DATA.schedule) DATA.schedule = {};
  if (!DATA.schedule[dateKey]) DATA.schedule[dateKey] = {};
  const cur = DATA.schedule[dateKey][hour];
  if (cur === 'closed') { delete DATA.schedule[dateKey][hour]; delete DATA.schedule[dateKey][hour + '_status']; }
  else DATA.schedule[dateKey][hour] = 'closed';
  await saveData(); renderAdmin();
}
async function openAll() { if (!DATA.schedule) DATA.schedule = {}; DATA.schedule[ADMIN.scheduleDate] = {}; await saveData(); renderAdmin(); }
async function closeAll() { if (!DATA.schedule) DATA.schedule = {}; DATA.schedule[ADMIN.scheduleDate] = {}; for (let h = 5; h <= 23; h++) DATA.schedule[ADMIN.scheduleDate][h] = 'closed'; await saveData(); renderAdmin(); }
function openSlotStatusMenu(hour) {
  const statuses = DATA.slot_statuses || [];
  let html = '<div class="modal-bg" onclick="closeModal(event)"><div class="modal" onclick="event.stopPropagation()"><h3>Слот ' + hour + ':00</h3>';
  statuses.forEach(s => { html += '<button class="btn btn-outline" style="text-align:left;margin-bottom:6px;" onclick="applySlotStatus(' + hour + ', \'' + s.id + '\')">' + escapeHtml(s.label) + '</button>'; });
  html += '<button class="btn btn-gray" style="width:100%;margin-bottom:8px;" onclick="removeSlotStatus(' + hour + ')">Открыть</button><button class="btn btn-outline" style="width:100%;" onclick="closeModal()">Отмена</button></div></div>';
  document.getElementById('modalRoot').innerHTML = html;
}
async function applySlotStatus(hour, statusId) { if (!DATA.schedule) DATA.schedule = {}; if (!DATA.schedule[ADMIN.scheduleDate]) DATA.schedule[ADMIN.scheduleDate] = {}; DATA.schedule[ADMIN.scheduleDate][hour] = 'closed'; DATA.schedule[ADMIN.scheduleDate][hour + '_status'] = statusId; await saveData(); closeModal(); renderAdmin(); }
async function removeSlotStatus(hour) { if (DATA.schedule && DATA.schedule[ADMIN.scheduleDate]) { delete DATA.schedule[ADMIN.scheduleDate][hour]; delete DATA.schedule[ADMIN.scheduleDate][hour + '_status']; } await saveData(); closeModal(); renderAdmin(); }
function closeModal(e) { if (e && e.target !== e.currentTarget) return; document.getElementById('modalRoot').innerHTML = ''; }
function openMoveOrder(orderId) { const o = DATA.orders.find(x => x.id === orderId); if (!o) return; MOVE_ORDER = {orderId: orderId, date: o.date, city: o.city, startHour: o.start_hour}; renderMoveModal(); }
function renderMoveModal() {
  if (!MOVE_ORDER) return;
  const o = DATA.orders.find(x => x.id === MOVE_ORDER.orderId); if (!o) { closeModal(); return; }
  const slots = getDaySlots(MOVE_ORDER.date); const day = dayOfWeek(MOVE_ORDER.date);
  const needed = o.hours; const travel = getTravelHours(MOVE_ORDER.city);
  let html = '<div class="modal-bg" onclick="closeModal(event)"><div class="modal" onclick="event.stopPropagation()">';
  html += '<h3>Перенос заявки #' + o.number + '</h3>';
  html += '<div class="field"><label>Дата</label><input type="date" value="' + MOVE_ORDER.date + '" onchange="MOVE_ORDER.date=this.value;MOVE_ORDER.startHour=null;renderMoveModal()"></div>';
  html += '<div class="field"><label>Город</label><select onchange="MOVE_ORDER.city=this.value;MOVE_ORDER.startHour=null;renderMoveModal()">';
  DATA.cities.forEach(c => { html += '<option value="' + escapeHtml(c.name) + '"' + (c.name === MOVE_ORDER.city ? ' selected' : '') + '>' + escapeHtml(c.name) + '</option>'; });
  html += '</select></div>';
  html += '<div class="field"><label>Новый стартовый час (' + needed + ' ч. + 🚗 ' + travel + ' ч.)</label><div class="slots-grid">';
  for (let h = 5; h <= 23; h++) {
    const st = slots[h]; let eff = st.type === 'free';
    if ((st.type === 'busy' || st.type === 'travel') && st.order.id === o.id) eff = true;
    if (eff && findContiguousFreeExcluding(slots, h, needed + travel, o.id)) {
      const sel = MOVE_ORDER.startHour === h;
      html += '<div class="slot ' + (sel ? 'selected' : '') + '" onclick="MOVE_ORDER.startHour=' + h + ';renderMoveModal()">' + h + ':00</div>';
    } else html += '<div class="slot busy">' + h + ':00</div>';
  }
  html += '</div></div>';
  html += '<div style="display:flex;gap:8px;margin-top:12px;"><button class="btn" style="flex:1;" onclick="saveMove()"' + (MOVE_ORDER.startHour === null ? ' disabled' : '') + '>Сохранить</button><button class="btn btn-outline" style="flex:1;" onclick="closeModal()">Отмена</button></div>';
  html += '</div></div>';
  document.getElementById('modalRoot').innerHTML = html;
}
function findContiguousFreeExcluding(slots, start, n, excludeOrderId) {
  if (start < 5 || start + n - 1 > 23) return false;
  for (let i = 0; i < n; i++) { const st = slots[start + i]; if ((st.type === 'busy' || st.type === 'travel') && st.order.id === excludeOrderId) continue; if (st.type !== 'free') return false; }
  return true;
}
async function saveMove() {
  if (!MOVE_ORDER || MOVE_ORDER.startHour === null) return;
  const o = DATA.orders.find(x => x.id === MOVE_ORDER.orderId); if (!o) return;
  o.date = MOVE_ORDER.date; o.city = MOVE_ORDER.city;
  o.start_hour = MOVE_ORDER.startHour; o.end_hour = MOVE_ORDER.startHour + o.hours;
  o.travel_hours = getTravelHours(MOVE_ORDER.city);
  o.travel_end = Math.min(o.end_hour + o.travel_hours, 23);
  o.updated_at = new Date().toISOString();
  await saveData(); MOVE_ORDER = null; closeModal(); renderAdmin();
}
function renderAdminServices() {
  let html = '<div class="card"><h4>Новая услуга</h4><div class="row"><input type="text" id="newServiceName" placeholder="Название"><button class="btn" onclick="addService()">+</button></div></div>';
  DATA.services.forEach((s, si) => {
    html += '<div class="service-card"><div class="service-head"><h4>' + escapeHtml(s.name) + '</h4><button class="btn btn-red btn-sm" onclick="deleteService(' + si + ')">Удалить</button></div>';
    s.variants.forEach((v, vi) => {
      html += '<div class="variant-row">';
      html += '<input type="text" value="' + escapeHtml(v.name) + '" onchange="updateVariant(' + si + ',' + vi + ',\'name\',this.value)">';
      html += '<select onchange="updateVariant(' + si + ',' + vi + ',\'unit\',this.value)">';
      html += '<option value="m3"' + (v.unit==='m3'?' selected':'') + '>м³</option><option value="m2"' + (v.unit==='m2'?' selected':'') + '>м²</option><option value="h"' + (v.unit==='h'?' selected':'') + '>ч</option><option value="sht"' + (v.unit==='sht'?' selected':'') + '>шт</option></select>';
      html += '<input type="number" value="' + v.price + '" onchange="updateVariant(' + si + ',' + vi + ',\'price\',parseFloat(this.value)||0)">';
      html += '<input type="number" value="' + v.norm + '" onchange="updateVariant(' + si + ',' + vi + ',\'norm\',parseFloat(this.value)||1)">';
      html += '<button class="del-btn" onclick="deleteVariant(' + si + ',' + vi + ')">×</button></div>';
    });
    html += '<button class="btn btn-sm" onclick="addVariant(' + si + ')">+ Вариант</button></div>';
  });
  return html;
}
async function addService() { const el = document.getElementById('newServiceName'); const name = (el ? el.value : '').trim(); if (!name) return; DATA.services.push({ id: 's' + Date.now(), name: name, variants: [{id: 'v' + Date.now(), name: 'Базовый', unit: 'h', price: 500, norm: 8}] }); await saveData(); renderAdmin(); }
async function deleteService(si) { if (!confirm('Удалить услугу?')) return; const id = DATA.services[si].id; DATA.services.splice(si, 1); DATA.cities.forEach(c => { if (c.service_ids) c.service_ids = c.service_ids.filter(x => x !== id); }); await saveData(); renderAdmin(); }
async function updateVariant(si, vi, field, value) { DATA.services[si].variants[vi][field] = value; await saveData(); renderAdmin(); }
async function addVariant(si) { DATA.services[si].variants.push({id: 'v' + Date.now(), name: 'Новый', unit: 'h', price: 500, norm: 8}); await saveData(); renderAdmin(); }
async function deleteVariant(si, vi) { if (DATA.services[si].variants.length <= 1) return; DATA.services[si].variants.splice(vi, 1); await saveData(); renderAdmin(); }
function renderAdminSettings() {
  let html = '';
  html += '<div class="card"><h4>Минимальная сумма</h4><div class="field"><input type="number" value="' + DATA.min_order + '" onchange="DATA.min_order=parseFloat(this.value)||0;saveData()"></div></div>';
  html += '<div class="card"><h4>Города, выезд и часы дороги</h4>';
  html += '<div class="row" style="margin-bottom:10px;"><input type="text" id="newCityName" placeholder="Название"><input type="number" id="newCityFee" placeholder="Выезд ₽" value="0" style="max-width:100px;flex:0 0 100px;"><button class="btn" onclick="addCity()">+</button></div>';
  DATA.cities.forEach((c, i) => {
    html += '<div class="city-chip"><span class="city-name">' + escapeHtml(c.name) + '</span>';
    html += '<input type="number" class="fee-input" value="' + c.fee + '" onchange="DATA.cities[' + i + '].fee=parseFloat(this.value)||0;saveData()"><span class="fee-suffix">₽</span>';
    html += '<input type="number" class="fee-input" value="' + (c.travel_hours || 1) + '" min="1" onchange="DATA.cities[' + i + '].travel_hours=Math.max(1,parseInt(this.value)||1);saveData()"><span class="fee-suffix">ч.🚗</span>';
    html += '<button onclick="DATA.cities.splice(' + i + ',1);saveData();renderAdmin()">×</button></div>';
  });
  html += '</div>';
  html += '<div class="card"><h4>Уведомления MAX (необязательно)</h4>';
  html += '<div class="field"><label>Токен</label><input type="text" value="' + escapeHtml(DATA.maxToken || '') + '" onchange="DATA.maxToken=this.value;saveData()"></div>';
  html += '<div class="field"><label>Chat ID</label><input type="text" value="' + escapeHtml(DATA.maxChatId || '') + '" onchange="DATA.maxChatId=this.value;saveData()"></div>';
  html += '<button class="btn btn-sm" style="width:100%;" onclick="testMaxNotification()">📤 Тест</button></div>';
  return html;
}
async function addCity() { const nameEl = document.getElementById('newCityName'); const feeEl = document.getElementById('newCityFee'); if (!nameEl || !feeEl) return; const name = nameEl.value.trim(); const fee = parseFloat(feeEl.value) || 0; if (!name || DATA.cities.some(c => c.name === name)) return; DATA.cities.push({name: name, fee: fee, travel_hours: 1, service_ids: []}); await saveData(); renderAdmin(); }
async function testMaxNotification() { const res = await fetch('/api/test-max', { method: 'POST', headers: {'Content-Type': 'application/json', 'X-Admin-Token': ADMIN_TOKEN}, body: JSON.stringify({token: DATA.maxToken, chatId: DATA.maxChatId}) }); const j = await res.json(); alert(j.ok ? '✅ Отправлено' : '❌ Ошибка: ' + (j.error || 'неизвестно')); }
async function init() {
  askNotifyPermission();
  try { await loadData(); } catch (e) { console.error('Init error:', e); document.getElementById('clientView').innerHTML = '<div class="card">Ошибка загрузки. Обновите страницу.</div>'; return; }
  if (IS_ADMIN) {
    document.getElementById('brandTitle').textContent = 'Админ-панель';
    document.getElementById('clientView').classList.add('hidden');
    document.getElementById('adminView').classList.remove('hidden');
    (DATA.orders || []).forEach(o => { if (!ADMIN.lastMsgCounts) ADMIN.lastMsgCounts = {}; ADMIN.lastMsgCounts[o.id] = (o.messages || []).length; });
    renderAdmin();
    startAdminPoll();
  } else {
    document.getElementById('brandTitle').textContent = 'Заказ услуг';
    document.getElementById('adminView').classList.add('hidden');
    document.getElementById('clientView').classList.remove('hidden');
    renderClient();
    setInterval(async () => {
      if (IS_ADMIN || SUCCESS_ORDER) return;
      try {
        await loadData();
        if (CLIENT.startHour !== null) {
          const slots = getDaySlots(CLIENT.date);
          const needed = calcHours(); const travel = getTravelHours(CLIENT.city);
          if (!findContiguousFree(slots, CLIENT.startHour, needed + travel)) { CLIENT.startHour = null; CLIENT.selectedHours = []; alert('Выбранное время только что заняли. Выберите другое.'); }
        }
        renderClient();
      } catch (e) {}
    }, 15000);
  }
  if ('serviceWorker' in navigator) navigator.serviceWorker.register('/sw.js').catch(() => {});
}
init();
</script>
</body>
</html>
"""

ensure_db_schema()

if __name__ == '__main__':
    port = int(os.environ.get('PORT', 5000))
    app.run(host='0.0.0.0', port=port)
