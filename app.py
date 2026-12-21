# ============================================================================
# Заказ услуг — Flask + PWA
# ----------------------------------------------------------------------------
# ВРЕМЯ: сетка 5:00…23:00 с шагом 0.5; travel_hours — одно поле, до и после;
#        старт 5:00 разрешён (дорога до может быть < 5:00); end + T <= 23;
#        дорога — резерв (не оплачивается); в смете про дорогу не пишем;
#        выезд (city.fee) — оплачивается отдельно.
# ============================================================================

import os, json, io, time, secrets, threading, datetime
from functools import wraps
from flask import Flask, request, jsonify, redirect, make_response

try:
    import psycopg2
except ImportError:
    psycopg2 = None

try:
    from PIL import Image, ImageDraw
    HAS_PIL = True
except ImportError:
    HAS_PIL = False

app = Flask(__name__)

if os.path.exists('/var/data'):
    DATA_FILE = '/var/data/app_data.json'
elif os.path.exists('/content/drive/MyDrive'):
    DATA_FILE = '/content/drive/MyDrive/app_data.json'
else:
    DATA_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'app_data.json')

DATABASE_URL = os.environ.get("DATABASE_URL", "").strip()
ADMIN_SECRET = os.environ.get("ADMIN_SECRET", "admin-9821")
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", ADMIN_SECRET)

_DATA_LOCK = threading.RLock()
_ICON_CACHE = {}
SESSION_COOKIE = "admin_session"
SESSION_TTL = 30 * 24 * 3600


def get_default_data():
    return {
        "cities": [
            {"name": "Варна", "fee": 0, "travel_hours": 0.5, "service_ids": []},
            {"name": "Покровка", "fee": 300, "travel_hours": 1, "service_ids": []}
        ],
        "min_order": 1000,
        "coefficients": [
            {"id": "c1", "name": "Ночной тариф", "multiplier": 1.5, "color": "yellow",
             "hours": [5, 6, 20, 21, 22, 23], "days": [0, 1, 2, 3, 4, 5, 6]}
        ],
        "date_coefficients": [],
        "slot_statuses": [
            {"id": "st_busy", "label": "Занято", "color": "red"},
            {"id": "st_lunch", "label": "Обед", "color": "gray"},
            {"id": "st_work", "label": "Основная работа", "color": "blue"},
            {"id": "st_tech", "label": "Техника на ТО", "color": "orange"}
        ],
        "weekly_schedule": {},
        "city_schedule": {},
        "services": [
            {"id": "snow", "name": "Уборка снега", "icon": "❄️", "active": True, "variants": [
                {"id": "snow_loose", "name": "Рыхлый снег", "unit": "m3", "price": 300, "norm": 15},
                {"id": "snow_wet", "name": "Мокрый снег", "unit": "m3", "price": 500, "norm": 8}
            ]},
            {"id": "grass", "name": "Покос травы", "icon": "🌿", "active": True, "variants": [
                {"id": "grass_normal", "name": "Обычная трава", "unit": "m2", "price": 15, "norm": 300},
                {"id": "grass_weed", "name": "Бурьян", "unit": "m2", "price": 25, "norm": 150}
            ]},
            {"id": "plow", "name": "Вспашка огорода", "icon": "🚜", "active": True, "variants": [
                {"id": "plow_normal", "name": "Обычная земля", "unit": "m2", "price": 30, "norm": 200}
            ]},
            {"id": "saw", "name": "Работа с бензопилой", "icon": "🪚", "active": True, "variants": [
                {"id": "saw_wood", "name": "Распил дров", "unit": "h", "price": 1000, "norm": 8}
            ]},
            {"id": "custom", "name": "Своя задача", "icon": "✏️", "active": True, "variants": [
                {"id": "custom_hour", "name": "Почасовая работа", "unit": "h", "price": 800, "norm": 8}
            ]}
        ],
        "orders": [],
        "schedule": {},
        "chats": {},
        "reviews": [],
        "audit": [],
        "admin_sessions": [],
        "settings": {
            "show_reviews": True,
            "show_address_comment": True,
            "show_payment": True,
            "show_call_button": True,
            "show_reminder": True,
            "autosave_service": True,
            "phone_for_call": "",
            "payment_options": "Наличные, Перевод",
            "city_schedule_enabled": False
        }
    }


def migrate_data(data):
    changed = False
    if data.get("cities") and isinstance(data["cities"][0], str):
        data["cities"] = [{"name": c, "fee": 0, "travel_hours": 0.5, "service_ids": []} for c in data["cities"]]
        changed = True
    for c in data.get("cities", []):
        if isinstance(c, dict):
            if "service_ids" not in c: c["service_ids"] = []; changed = True
            if "fee" not in c: c["fee"] = 0; changed = True
            if "travel_hours" not in c: c["travel_hours"] = 0.5; changed = True
            try: c["travel_hours"] = float(c["travel_hours"])
            except Exception: c["travel_hours"] = 0.5
    if "coefficients" not in data: data["coefficients"] = get_default_data()["coefficients"]; changed = True
    if "date_coefficients" not in data: data["date_coefficients"] = []; changed = True
    if "slot_statuses" not in data: data["slot_statuses"] = get_default_data()["slot_statuses"]; changed = True
    if "weekly_schedule" not in data: data["weekly_schedule"] = {}; changed = True
    if "city_schedule" not in data: data["city_schedule"] = {}; changed = True
    if "services" not in data: data["services"] = get_default_data()["services"]; changed = True
    if "chats" not in data: data["chats"] = {}; changed = True
    if "reviews" not in data: data["reviews"] = []; changed = True
    if "audit" not in data: data["audit"] = []; changed = True
    if "admin_sessions" not in data: data["admin_sessions"] = []; changed = True
    if "settings" not in data: data["settings"] = get_default_data()["settings"]; changed = True
    else:
        default_s = get_default_data()["settings"]
        for k, v in default_s.items():
            if k not in data["settings"]: data["settings"][k] = v; changed = True
    for s in data.get("services", []):
        if "icon" not in s: s["icon"] = "🔧"; changed = True
        if "active" not in s: s["active"] = True; changed = True
    for o in data.get("orders", []):
        if "city_fee" not in o: o["city_fee"] = 0; changed = True
        if "photos" not in o: o["photos"] = []; changed = True
        if "status" not in o: o["status"] = "confirmed"; changed = True
        if "active" not in o: o["active"] = o.get("status") not in ("done", "rejected"); changed = True
        if "task_desc" not in o: o["task_desc"] = ""; changed = True
        if "address_comment" not in o: o["address_comment"] = ""; changed = True
        if "payment" not in o: o["payment"] = ""; changed = True
        if "unknown_volume" not in o: o["unknown_volume"] = False; changed = True
        if "updated_at" not in o: o["updated_at"] = o.get("created", ""); changed = True
        if "change_log" not in o: o["change_log"] = []; changed = True
        if "read_by_admin" not in o: o["read_by_admin"] = True; changed = True
        if "client_id" not in o: o["client_id"] = ""; changed = True
        for k in ("start_hour", "end_hour", "travel_hours", "hours"):
            if k in o and o[k] is not None:
                try: o[k] = float(o[k])
                except Exception: pass
        if "travel_before" not in o:
            try: o["travel_before"] = max(0.0, float(o.get("start_hour", 8)) - float(o.get("travel_hours", 0.5)))
            except Exception: o["travel_before"] = 0.0
            changed = True
        if "travel_end" not in o:
            try: o["travel_end"] = float(o.get("end_hour", 8)) + float(o.get("travel_hours", 0.5))
            except Exception: o["travel_end"] = None
            changed = True
    return changed, data


def get_db_conn():
    if not DATABASE_URL or psycopg2 is None: return None
    try: return psycopg2.connect(DATABASE_URL, sslmode='require')
    except Exception as e:
        print(f"[DB connect error] {e}"); return None


def ensure_db_schema():
    conn = get_db_conn()
    if not conn:
        print("[DB] используется файл"); return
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
    with _DATA_LOCK:
        conn = get_db_conn()
        if conn:
            try:
                with conn.cursor() as cur:
                    cur.execute("SELECT data FROM app_state WHERE id = 1")
                    row = cur.fetchone()
                    if row:
                        data = row[0]
                        changed, data = migrate_data(data)
                        if changed: save_data(data)
                        return data
                    else:
                        data = get_default_data(); save_data(data); return data
            except Exception as e:
                print(f"[load_data DB error] {e}")
            finally:
                conn.close()
        if os.path.exists(DATA_FILE):
            try:
                with open(DATA_FILE, 'r', encoding='utf-8') as f: data = json.load(f)
                changed, data = migrate_data(data)
                if changed: save_data(data)
                return data
            except Exception as e:
                print(f"[load_data file error] {e}")
        data = get_default_data(); save_data(data); return data


def save_data(data):
    with _DATA_LOCK:
        conn = get_db_conn()
        if conn:
            try:
                with conn.cursor() as cur:
                    cur.execute("""
                        INSERT INTO app_state (id, data, updated_at)
                        VALUES (1, %s, NOW())
                        ON CONFLICT (id) DO UPDATE SET data = EXCLUDED.data, updated_at = NOW()
                    """, (json.dumps(data, ensure_ascii=False),))
                conn.commit()
            except Exception as e:
                print(f"[save_data DB error] {e}")
            finally:
                conn.close()
            return
        try:
            d = os.path.dirname(DATA_FILE)
            if d and not os.path.exists(d): os.makedirs(d, exist_ok=True)
            tmp = DATA_FILE + ".tmp"
            with open(tmp, 'w', encoding='utf-8') as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            os.replace(tmp, DATA_FILE)
        except Exception as e:
            print(f"[save_data file error] {e}")


def now_iso():
    return datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")


def fmt_time(h):
    try: v = float(h)
    except Exception: return "—"
    whole = int(v); frac = v - whole
    return f"{whole}:{'30' if frac >= 0.5 else '00'}"


def audit_log(data, action, order_id=None, extra=""):
    try:
        data.setdefault("audit", []).append({
            "time": now_iso(), "by": "admin",
            "action": action, "order_id": order_id, "extra": extra,
        })
        if len(data["audit"]) > 500:
            data["audit"] = data["audit"][-500:]
    except Exception:
        pass


def _cleanup_sessions(data):
    now = time.time()
    sessions = data.get("admin_sessions") or []
    alive = [s for s in sessions if s.get("exp", 0) > now]
    if len(alive) != len(sessions):
        data["admin_sessions"] = alive; return True
    return False


def _create_session(data):
    _cleanup_sessions(data)
    token = secrets.token_urlsafe(32)
    data.setdefault("admin_sessions", []).append({"token": token, "exp": time.time() + SESSION_TTL})
    return token


def _session_valid(data, token):
    if not token: return False
    now = time.time()
    for s in data.get("admin_sessions") or []:
        if s.get("token") == token and s.get("exp", 0) > now: return True
    return False


def is_admin_request():
    token = request.cookies.get(SESSION_COOKIE, "")
    if not token: return False
    data = load_data()
    return _session_valid(data, token)


def admin_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not is_admin_request():
            return jsonify({"error": "Unauthorized"}), 401
        return fn(*args, **kwargs)
    return wrapper


def _make_png_icon(size, bg, emoji_text):
    key = (size, bg, emoji_text)
    if key in _ICON_CACHE: return _ICON_CACHE[key]
    img = Image.new("RGB", (size, size), bg)
    draw = ImageDraw.Draw(img)
    pad = int(size * 0.25)
    draw.rounded_rectangle([pad, pad, size - pad, size - pad], radius=int(size * 0.12),
                           outline="#FFFFFF", width=max(4, size // 40))
    try: draw.text((size // 2, size // 2), emoji_text, fill="#FFFFFF", anchor="mm")
    except Exception: pass
    buf = io.BytesIO(); img.save(buf, format="PNG")
    val = buf.getvalue(); _ICON_CACHE[key] = val
    return val


@app.route('/manifest.json')
def manifest():
    if HAS_PIL:
        icons = [
            {"src": "/icon-client-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any maskable"},
            {"src": "/icon-client-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any maskable"},
        ]
    else:
        icons = [{"src": "/icon-client.svg", "sizes": "any", "type": "image/svg+xml", "purpose": "any maskable"}]
    return jsonify({
        "id": "/", "name": "Заказ услуг", "short_name": "Услуги",
        "start_url": "/", "scope": "/", "display": "standalone",
        "background_color": "#F3F4F6", "theme_color": "#2563EB", "icons": icons
    })


@app.route('/manifest-admin.json')
def manifest_admin():
    if HAS_PIL:
        icons = [
            {"src": "/icon-admin-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any maskable"},
            {"src": "/icon-admin-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any maskable"},
        ]
    else:
        icons = [{"src": "/icon-admin.svg", "sizes": "any", "type": "image/svg+xml", "purpose": "any maskable"}]
    return jsonify({
        "id": "/admin", "name": "Админ-панель — Заказ услуг", "short_name": "Админка",
        "start_url": "/admin", "scope": "/admin", "display": "standalone",
        "background_color": "#0F172A", "theme_color": "#2563EB", "icons": icons
    })


@app.route('/sw.js')
def sw():
    js = (
        "const CACHE = 'app-v3';\n"
        "self.addEventListener('install', e => {\n"
        "  e.waitUntil(caches.open(CACHE).then(c => c.addAll(['/', '/manifest.json', '/icon-client.svg']).catch(()=>{})));\n"
        "  self.skipWaiting();\n"
        "});\n"
        "self.addEventListener('activate', e => {\n"
        "  e.waitUntil(caches.keys().then(ks => Promise.all(ks.filter(k => k !== CACHE).map(k => caches.delete(k)))));\n"
        "  self.clients.claim();\n"
        "});\n"
        "self.addEventListener('fetch', e => {\n"
        "  if (e.request.method !== 'GET') return;\n"
        "  const url = new URL(e.request.url);\n"
        "  if (url.pathname.startsWith('/api/')) return;\n"
        "  e.respondWith(\n"
        "    fetch(e.request).then(r => {\n"
        "      const copy = r.clone();\n"
        "      caches.open(CACHE).then(c => c.put(e.request, copy)).catch(()=>{});\n"
        "      return r;\n"
        "    }).catch(() => caches.match(e.request))\n"
        "  );\n"
        "});\n"
    )
    return js, 200, {'Content-Type': 'application/javascript'}


def _svg_icon(bg, char):
    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 192 192">
      <rect width="192" height="192" fill="{bg}" rx="40"/>
      <text x="96" y="130" font-size="100" text-anchor="middle" fill="#fff" font-family="Arial">{char}</text>
    </svg>'''


@app.route('/icon-client.svg')
def icon_client_svg(): return _svg_icon("#2563EB", "🏠"), 200, {'Content-Type': 'image/svg+xml'}
@app.route('/icon-admin.svg')
def icon_admin_svg(): return _svg_icon("#0F172A", "⚙️"), 200, {'Content-Type': 'image/svg+xml'}
@app.route('/icon-client-192.png')
def icon_client_192(): return (_make_png_icon(192, "#2563EB", "🏠"), 200, {'Content-Type': 'image/png'}) if HAS_PIL else icon_client_svg()
@app.route('/icon-client-512.png')
def icon_client_512(): return (_make_png_icon(512, "#2563EB", "🏠"), 200, {'Content-Type': 'image/png'}) if HAS_PIL else icon_client_svg()
@app.route('/icon-admin-192.png')
def icon_admin_192(): return (_make_png_icon(192, "#0F172A", "⚙️"), 200, {'Content-Type': 'image/png'}) if HAS_PIL else icon_admin_svg()
@app.route('/icon-admin-512.png')
def icon_admin_512(): return (_make_png_icon(512, "#0F172A", "⚙️"), 200, {'Content-Type': 'image/png'}) if HAS_PIL else icon_admin_svg()


def _admin_headers(resp):
    resp.headers['Referrer-Policy'] = 'no-referrer'
    resp.headers['X-Robots-Tag'] = 'noindex, nofollow'
    resp.headers['Cache-Control'] = 'no-store'
    return resp


@app.route('/')
def index():
    html = HTML_PAGE.replace("__IS_ADMIN__", "false").replace("__MANIFEST__", "/manifest.json")
    html = html.replace("__TITLE__", "Заказ услуг").replace("__PAGE_MODE__", "client")
    return html


@app.route('/admin')
def admin_page():
    if is_admin_request():
        html = HTML_PAGE.replace("__IS_ADMIN__", "true").replace("__MANIFEST__", "/manifest-admin.json")
        html = html.replace("__TITLE__", "Админ-панель").replace("__PAGE_MODE__", "admin")
        return _admin_headers(make_response(html))
    html = LOGIN_PAGE.replace("__MANIFEST__", "/manifest-admin.json")
    return _admin_headers(make_response(html))


@app.route('/' + ADMIN_SECRET)
def legacy_admin_redirect(): return redirect('/admin', code=302)


@app.route('/api/admin/check', methods=['GET'])
def api_admin_check(): return jsonify({"admin": is_admin_request()})


@app.route('/api/admin/login', methods=['POST'])
def api_admin_login():
    body = request.get_json(silent=True) or {}
    pwd = body.get("password", "")
    if not secrets.compare_digest(str(pwd), str(ADMIN_PASSWORD)):
        return jsonify({"error": "Неверный пароль"}), 401
    data = load_data()
    token = _create_session(data)
    save_data(data)
    resp = make_response(jsonify({"ok": True}))
    secure = request.is_secure or request.headers.get('X-Forwarded-Proto', '') == 'https'
    resp.set_cookie(SESSION_COOKIE, token, max_age=SESSION_TTL, httponly=True,
                    samesite='Lax', secure=bool(secure), path='/')
    return _admin_headers(resp)


@app.route('/api/admin/logout', methods=['POST'])
def api_admin_logout():
    token = request.cookies.get(SESSION_COOKIE, "")
    if token:
        data = load_data()
        data["admin_sessions"] = [s for s in data.get("admin_sessions", []) if s.get("token") != token]
        save_data(data)
    resp = make_response(jsonify({"ok": True}))
    resp.delete_cookie(SESSION_COOKIE, path='/')
    return _admin_headers(resp)


@app.route('/api/data', methods=['GET'])
def api_get_data():
    data = load_data()
    if not is_admin_request():
        safe = {k: v for k, v in data.items() if k not in ("orders", "chats", "admin_sessions", "audit")}
        safe_orders = []
        for o in data.get("orders", []):
            if not o.get("active", True): continue
            safe_orders.append({
                "id": o.get("id"), "number": o.get("number"), "date": o.get("date"),
                "start_hour": o.get("start_hour"), "end_hour": o.get("end_hour"),
                "travel_hours": o.get("travel_hours", 0.5),
                "travel_before": o.get("travel_before"), "travel_end": o.get("travel_end"),
                "hours": o.get("hours"), "city": o.get("city"),
                "name": o.get("name"), "phone": o.get("phone")
            })
        safe["orders_busy"] = safe_orders
        return jsonify(safe)
    return jsonify(data)


@app.route('/api/data', methods=['POST'])
@admin_required
def api_post_data():
    new_data = request.get_json()
    if not new_data: return jsonify({"error": "No data"}), 400
    save_data(new_data)
    return jsonify({"status": "ok"})


@app.route('/api/my-orders', methods=['GET'])
def api_my_orders():
    cid = (request.args.get("client_id") or "").strip()
    phone = (request.args.get("phone") or "").strip()
    if not cid and not phone: return jsonify({"orders": []})
    data = load_data()
    res = []
    digits = "".join(ch for ch in phone if ch.isdigit())
    for o in data.get("orders", []):
        match = (cid and o.get("client_id") == cid) or \
                (digits and "".join(ch for ch in (o.get("phone") or "") if ch.isdigit()) == digits)
        if not match: continue
        res.append({
            "id": o.get("id"), "number": o.get("number"), "date": o.get("date"),
            "start_hour": o.get("start_hour"), "end_hour": o.get("end_hour"),
            "hours": o.get("hours"), "city": o.get("city"),
            "service_name": o.get("service_name"), "details": o.get("details"),
            "total": o.get("total"), "status": o.get("status"),
            "active": o.get("active", True), "tasks": o.get("tasks", []),
            "address": o.get("address"), "address_comment": o.get("address_comment", ""),
            "payment": o.get("payment", ""), "name": o.get("name", ""), "phone": o.get("phone", ""),
        })
    res.sort(key=lambda x: x.get("id", 0), reverse=True)
    return jsonify({"orders": res})


def _is_half_step(x):
    try: v = float(x)
    except Exception: return False
    return abs((v * 2) - round(v * 2)) < 1e-6


def _validate_order_payload(data, city, order):
    phone = (order.get("phone") or "").strip()
    digits = "".join(ch for ch in phone if ch.isdigit())
    if len(digits) < 11: return "Введите полный телефон"
    name = (order.get("name") or "").strip()
    if len(name) < 2: return "Введите имя"
    address = (order.get("address") or "").strip()
    if len(address) < 3: return "Введите адрес"
    tasks = order.get("tasks") or []
    if not tasks: return "Нет задач"
    for t in tasks:
        sid = t.get("service_id")
        svc = next((s for s in data.get("services", []) if s.get("id") == sid), None)
        if not svc or svc.get("active") is False: return "Услуга недоступна (скрыта)"
        allowed = city.get("service_ids") or []
        if allowed and sid not in allowed: return "Услуга недоступна в этом селе"
        photos = t.get("photos") or []
        if len(photos) > 10: return "Слишком много фото в задаче (макс. 10)"
    total_photos_bytes = 0
    for t in tasks:
        for p in (t.get("photos") or []):
            if isinstance(p, str): total_photos_bytes += len(p)
    if total_photos_bytes > 4 * 1024 * 1024: return "Слишком большой объём фото в заявке"
    try: total = float(order.get("total") or 0)
    except Exception: total = 0
    min_total = float(data.get("min_order") or 0) + float(city.get("fee") or 0)
    if total + 0.01 < min_total: return f"Сумма ниже минимальной ({min_total:.0f} ₽)"
    sh = order.get("start_hour"); eh = order.get("end_hour"); th = order.get("travel_hours")
    if sh is None or eh is None: return "Не указаны дата/время"
    if not (_is_half_step(sh) and _is_half_step(eh)): return "Время должно быть кратно 30 минутам"
    try:
        sh = float(sh); eh = float(eh)
        th = float(th if th is not None else (city.get("travel_hours") or 0.5))
    except Exception: return "Некорректное время"
    if not _is_half_step(th): return "Дорога должна быть кратна 30 минутам"
    if th < 0: return "Дорога не может быть отрицательной"
    if eh <= sh: return "Конец раньше начала"
    if eh + th > 23.0001: return "Заявка выходит за 23:00 (с учётом дороги после)"
    return None


def _order_interval(o):
    sh = float(o.get("start_hour", 0)); eh = float(o.get("end_hour", 0))
    th = float(o.get("travel_hours") or 0)
    return (sh - th, eh + th)


def check_order_conflicts(data, date, start_hour, end_hour, travel_hours=0, exclude_id=None):
    if date in (data.get("schedule") or {}):
        sc = data["schedule"][date]
        h = float(start_hour)
        while h < float(end_hour) - 1e-9:
            key = str(h) if h != int(h) else str(int(h))
            if sc.get(key) == 'closed' or (isinstance(sc.get(key), dict) and sc.get(key).get('statusId')):
                return f"Час {fmt_time(h)} закрыт в расписании"
            h += 0.5
    new_lo = float(start_hour) - float(travel_hours)
    new_hi = float(end_hour) + float(travel_hours)
    for o in data.get("orders", []):
        if exclude_id is not None and o.get("id") == exclude_id: continue
        if o.get("date") != date or not o.get("active", True): continue
        lo, hi = _order_interval(o)
        if new_lo < hi - 1e-9 and new_hi > lo + 1e-9:
            return f"Время пересекается с заявкой #{o.get('number')}"
    return None


@app.route('/api/order', methods=['POST'])
def api_create_order():
    body = request.get_json() or {}
    data = load_data()
    city_name = body.get("city")
    city = next((c for c in data.get("cities", []) if c.get("name") == city_name), None)
    if not city: return jsonify({"error": "Неизвестное село"}), 400
    order = body.get("order") or {}
    order.setdefault("travel_hours", city.get("travel_hours", 0.5))
    err = _validate_order_payload(data, city, order)
    if err: return jsonify({"error": err}), 400
    date = order.get("date")
    start_hour = float(order.get("start_hour")); end_hour = float(order.get("end_hour"))
    travel_hours = float(order.get("travel_hours") or city.get("travel_hours") or 0.5)
    conflict = check_order_conflicts(data, date, start_hour, end_hour, travel_hours)
    if conflict: return jsonify({"error": "Время занято: " + conflict}), 409
    orders = data.get("orders", [])
    new_id = max([o.get("id", 0) for o in orders], default=0) + 1
    order["id"] = new_id; order["number"] = new_id
    order["start_hour"] = start_hour; order["end_hour"] = end_hour
    order["travel_hours"] = travel_hours
    order["travel_before"] = start_hour - travel_hours
    order["travel_end"] = end_hour + travel_hours
    order["status"] = order.get("status", "confirmed"); order["active"] = True
    order["change_log"] = []; order["read_by_admin"] = False
    order["created"] = now_iso(); order["updated_at"] = now_iso()
    order["client_id"] = (body.get("client_id") or order.get("client_id") or "").strip()
    orders.append(order); data["orders"] = orders
    save_data(data)
    return jsonify({"status": "ok", "id": new_id, "number": new_id})


@app.route('/api/order/<int:order_id>', methods=['PUT'])
def api_update_order(order_id):
    body = request.get_json() or {}
    data = load_data()
    o = next((x for x in data.get("orders", []) if x.get("id") == order_id), None)
    if not o: return jsonify({"error": "Заявка не найдена"}), 404
    if not o.get("active", True): return jsonify({"error": "Заявка уже закрыта"}), 400
    new_date = body.get("date"); new_start = body.get("start_hour"); new_end = body.get("end_hour")
    if new_date is None or new_start is None or new_end is None:
        return jsonify({"error": "Не указаны дата/время"}), 400
    city_name = body.get("city") or o.get("city")
    city = next((c for c in data.get("cities", []) if c.get("name") == city_name), None)
    if not city: return jsonify({"error": "Неизвестное село"}), 400
    body.setdefault("travel_hours", city.get("travel_hours", 0.5))
    err = _validate_order_payload(data, city, body)
    if err: return jsonify({"error": err}), 400
    new_start = float(new_start); new_end = float(new_end)
    new_travel = float(body.get("travel_hours") or o.get("travel_hours") or 0.5)
    conflict = check_order_conflicts(data, new_date, new_start, new_end, new_travel, exclude_id=order_id)
    if conflict: return jsonify({"error": "Время занято: " + conflict}), 409
    changes = []
    if (o.get("date") != new_date or float(o.get("start_hour", 0)) != new_start
            or float(o.get("end_hour", 0)) != new_end):
        changes.append(f"Время: {o.get('date')} {fmt_time(o.get('start_hour'))}–{fmt_time(o.get('end_hour'))} → "
                       f"{new_date} {fmt_time(new_start)}–{fmt_time(new_end)}")
        o["date"] = new_date; o["start_hour"] = new_start; o["end_hour"] = new_end
        o["travel_hours"] = new_travel
        o["travel_before"] = new_start - new_travel
        o["travel_end"] = new_end + new_travel
    if body.get("address") and body.get("address") != o.get("address"):
        changes.append(f"Адрес: «{o.get('address')}» → «{body.get('address')}»")
        o["address"] = body.get("address")
    if body.get("tasks"):
        o["tasks"] = body["tasks"]
        o["details"] = body.get("details", o.get("details"))
        o["total"] = body.get("total", o.get("total"))
        changes.append("Изменены задачи/стоимость")
    if changes:
        o["updated_at"] = now_iso(); o["read_by_admin"] = False
        o["change_log"] = o.get("change_log", []) + [{"time": o["updated_at"], "text": "; ".join(changes), "by": "client"}]
        save_data(data)
    return jsonify({"status": "ok", "changes": changes})


@app.route('/api/order/<int:order_id>/cancel', methods=['POST'])
def api_cancel_order(order_id):
    data = load_data()
    o = next((x for x in data.get("orders", []) if x.get("id") == order_id), None)
    if not o: return jsonify({"error": "Заявка не найдена"}), 404
    if not o.get("active", True): return jsonify({"error": "Заявка уже закрыта"}), 400
    o["status"] = "rejected"; o["active"] = False
    o["updated_at"] = now_iso(); o["read_by_admin"] = False
    o["change_log"] = o.get("change_log", []) + [{"time": o["updated_at"], "text": "Клиент отменил заявку", "by": "client"}]
    save_data(data)
    return jsonify({"status": "ok"})


@app.route('/api/order/<int:order_id>/read', methods=['POST'])
@admin_required
def api_order_read(order_id):
    data = load_data()
    o = next((x for x in data.get("orders", []) if x.get("id") == order_id), None)
    if not o: return jsonify({"error": "Заявка не найдена"}), 404
    o["read_by_admin"] = True
    save_data(data)
    return jsonify({"status": "ok"})


@app.route('/api/order-status/<int:order_id>', methods=['GET'])
def api_order_status(order_id):
    data = load_data()
    o = next((x for x in data.get("orders", []) if x.get("id") == order_id), None)
    if not o: return jsonify({"error": "not found"}), 404
    return jsonify({
        "id": o.get("id"), "number": o.get("number"), "date": o.get("date"),
        "start_hour": o.get("start_hour"), "end_hour": o.get("end_hour"),
        "travel_hours": o.get("travel_hours", 0.5),
        "travel_before": o.get("travel_before"), "travel_end": o.get("travel_end"),
        "hours": o.get("hours"), "status": o.get("status"), "active": o.get("active", True),
        "updated_at": o.get("updated_at", ""), "address": o.get("address"),
        "total": o.get("total"), "details": o.get("details"), "city": o.get("city"),
        "name": o.get("name"), "phone": o.get("phone"), "tasks": o.get("tasks", []),
        "service_name": o.get("service_name"), "variant_name": o.get("variant_name"),
        "change_log": o.get("change_log", [])
    })


@app.route('/api/support/send', methods=['POST'])
def api_support_send():
    body = request.get_json() or {}
    client_id = (body.get("client_id") or "").strip()
    text = (body.get("text") or "").strip()
    sender = body.get("sender", "client")
    name = (body.get("name") or "").strip(); phone = (body.get("phone") or "").strip()
    if not client_id or not text: return jsonify({"error": "Нет данных"}), 400
    if sender == "admin" and not is_admin_request(): return jsonify({"error": "Unauthorized"}), 401
    data = load_data(); chats = data.get("chats", {})
    if client_id not in chats:
        chats[client_id] = {"client_id": client_id, "name": name, "phone": phone, "messages": [], "read_by_admin": True}
    c = chats[client_id]
    if name: c["name"] = name
    if phone: c["phone"] = phone
    c["messages"].append({"sender": sender, "text": text[:2000], "time": now_iso()})
    if sender == "client": c["read_by_admin"] = False
    c["updated_at"] = now_iso(); data["chats"] = chats
    save_data(data); return jsonify({"status": "ok"})


@app.route('/api/support/<client_id>', methods=['GET'])
def api_support_get(client_id):
    data = load_data(); c = (data.get("chats") or {}).get(client_id)
    if not c: return jsonify({"messages": []})
    return jsonify({"messages": c.get("messages", []), "name": c.get("name", ""), "phone": c.get("phone", "")})


@app.route('/api/support', methods=['GET'])
@admin_required
def api_support_list():
    data = load_data(); chats = data.get("chats", {}); orders = data.get("orders", [])
    result = []
    for cid, c in chats.items():
        client_orders = [o for o in orders if o.get("active", True) and o.get("phone") == c.get("phone")]
        result.append({
            "client_id": cid, "name": c.get("name", ""), "phone": c.get("phone", ""),
            "messages": c.get("messages", []), "read_by_admin": c.get("read_by_admin", True),
            "updated_at": c.get("updated_at", ""),
            "active_order": client_orders[0] if client_orders else None
        })
    result.sort(key=lambda x: x.get("updated_at", ""), reverse=True)
    return jsonify({"chats": result})


@app.route('/api/support/read', methods=['POST'])
@admin_required
def api_support_read():
    body = request.get_json() or {}; client_id = body.get("client_id")
    data = load_data(); chats = data.get("chats", {})
    if client_id and client_id in chats:
        chats[client_id]["read_by_admin"] = True; data["chats"] = chats; save_data(data)
    return jsonify({"status": "ok"})


@app.route('/api/reviews', methods=['GET'])
def api_reviews_list():
    data = load_data(); return jsonify({"reviews": data.get("reviews", [])})


@app.route('/api/review', methods=['POST'])
def api_review_add():
    body = request.get_json() or {}
    order_id = body.get("order_id"); rating = int(body.get("rating") or 0)
    text = (body.get("text") or "").strip()[:1000]; photos = body.get("photos") or []
    if not order_id or rating < 1 or rating > 5: return jsonify({"error": "Нужна оценка 1–5"}), 400
    if len(photos) > 3: photos = photos[:3]
    data = load_data()
    o = next((x for x in data.get("orders", []) if x.get("id") == order_id), None)
    if not o: return jsonify({"error": "Заявка не найдена"}), 404
    if o.get("status") != "done": return jsonify({"error": "Отзыв только после выполнения"}), 400
    if any(r.get("order_id") == order_id for r in data.get("reviews", [])):
        return jsonify({"error": "Отзыв уже оставлен"}), 400
    rev = {"id": max([r.get("id", 0) for r in data.get("reviews", [])], default=0) + 1,
           "order_id": order_id, "order_number": o.get("number"),
           "rating": rating, "text": text, "photos": photos,
           "name": o.get("name", ""), "city": o.get("city", ""),
           "service": o.get("service_name", ""), "created": now_iso()}
    data.setdefault("reviews", []).append(rev); save_data(data)
    return jsonify({"status": "ok", "id": rev["id"]})


@app.route('/api/review/<int:rev_id>', methods=['DELETE'])
@admin_required
def api_review_delete(rev_id):
    data = load_data()
    data["reviews"] = [r for r in data.get("reviews", []) if r.get("id") != rev_id]
    save_data(data); return jsonify({"status": "ok"})


@app.route('/api/stats', methods=['GET'])
@admin_required
def api_stats():
    data = load_data(); orders = data.get("orders", []); reviews = data.get("reviews", [])
    by_city = {}; by_hour = {}; by_month = {}
    total_orders = 0; total_sum = 0
    for o in orders:
        if o.get("status") == "rejected": continue
        total_orders += 1; total_sum += float(o.get("total") or 0)
        c = o.get("city", ""); by_city[c] = by_city.get(c, 0) + 1
        h = int(float(o.get("start_hour", 0))); by_hour[h] = by_hour.get(h, 0) + 1
        created = o.get("created", "")[:7]
        if created: by_month[created] = by_month.get(created, 0) + float(o.get("total") or 0)
    avg_rating = round(sum(r.get("rating", 0) for r in reviews) / len(reviews), 2) if reviews else 0
    return jsonify({"total_orders": total_orders, "total_sum": round(total_sum),
                    "by_city": by_city, "by_hour": by_hour, "by_month": by_month,
                    "reviews_count": len(reviews), "avg_rating": avg_rating})


@app.route('/api/settings/export', methods=['GET'])
@admin_required
def api_settings_export():
    data = load_data()
    return jsonify({"cities": data.get("cities", []), "services": data.get("services", []),
                    "coefficients": data.get("coefficients", []),
                    "date_coefficients": data.get("date_coefficients", []),
                    "slot_statuses": data.get("slot_statuses", []),
                    "weekly_schedule": data.get("weekly_schedule", {}),
                    "city_schedule": data.get("city_schedule", {}),
                    "settings": data.get("settings", {}), "min_order": data.get("min_order", 0)})


@app.route('/api/settings/import', methods=['POST'])
@admin_required
def api_settings_import():
    body = request.get_json() or {}
    if not isinstance(body, dict): return jsonify({"error": "Неверный формат"}), 400
    data = load_data()
    keys = ["cities", "services", "coefficients", "date_coefficients",
            "slot_statuses", "weekly_schedule", "city_schedule", "settings", "min_order"]
    applied = []
    for k in keys:
        if k in body: data[k] = body[k]; applied.append(k)
    if not applied: return jsonify({"error": "В файле нет настроек"}), 400
    changed, data = migrate_data(data); save_data(data)
    return jsonify({"status": "ok", "applied": applied})


@app.route('/api/backup/export', methods=['GET'])
@admin_required
def api_backup_export():
    data = load_data()
    return jsonify({k: v for k, v in data.items() if k != "admin_sessions"})


@app.route('/api/backup/import', methods=['POST'])
@admin_required
def api_backup_import():
    body = request.get_json() or {}
    if not isinstance(body, dict): return jsonify({"error": "Неверный формат"}), 400
    data = load_data()
    keep_sessions = data.get("admin_sessions", [])
    new_data = body; new_data["admin_sessions"] = keep_sessions
    changed, new_data = migrate_data(new_data); save_data(new_data)
    return jsonify({"status": "ok"})


@app.route('/healthz')
def healthz(): return jsonify({"ok": True})


LOGIN_PAGE = r"""<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Вход в админ-панель</title>
<link rel="manifest" href="__MANIFEST__">
<meta name="theme-color" content="#2563EB">
<style>
:root { --bg:#0F172A; --card:#1E293B; --text:#F1F5F9; --muted:#94A3B8; --border:#334155; --accent:#3B82F6; }
* { box-sizing:border-box; margin:0; padding:0; }
body { font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif; background:var(--bg); color:var(--text); min-height:100vh; display:flex; align-items:center; justify-content:center; padding:20px; }
.card { background:var(--card); border:1px solid var(--border); border-radius:18px; padding:28px 22px; width:100%; max-width:380px; box-shadow:0 10px 40px rgba(0,0,0,.5); }
h1 { font-size:20px; margin-bottom:6px; text-align:center; }
.sub { color:var(--muted); font-size:13px; text-align:center; margin-bottom:22px; }
input { width:100%; padding:13px 14px; border-radius:10px; border:1px solid var(--border); background:#0F172A; color:var(--text); font-size:16px; outline:none; margin-bottom:14px; }
input:focus { border-color:var(--accent); }
button { width:100%; padding:13px; border-radius:10px; border:none; background:var(--accent); color:#fff; font-size:16px; font-weight:600; cursor:pointer; }
button:disabled { opacity:.5; cursor:not-allowed; }
.err { color:#FCA5A5; font-size:13px; text-align:center; margin-top:12px; min-height:18px; }
</style>
</head>
<body>
<div class="card">
  <h1>🔐 Админ-панель</h1>
  <div class="sub">Введите пароль для входа</div>
  <input type="password" id="pwd" placeholder="Пароль" autocomplete="current-password" autofocus onkeydown="if(event.key==='Enter')doLogin()">
  <button id="btn" onclick="doLogin()">Войти</button>
  <div class="err" id="err"></div>
</div>
<script>
async function doLogin() {
  const pwd = document.getElementById('pwd').value;
  const btn = document.getElementById('btn');
  const err = document.getElementById('err');
  if (!pwd) { err.textContent = 'Введите пароль'; return; }
  btn.disabled = true; err.textContent = '';
  try {
    const res = await fetch('/api/admin/login', { method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({password: pwd}) });
    const j = await res.json();
    if (!res.ok) { err.textContent = j.error || 'Ошибка'; btn.disabled = false; return; }
    location.reload();
  } catch (e) { err.textContent = 'Ошибка сети'; btn.disabled = false; }
}
</script>
</body>
</html>
"""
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
ADMIN_SECRET = os.environ.get("ADMIN_SECRET", "admin-9821")
ADMIN_TOKEN = os.environ.get("ADMIN_TOKEN", ADMIN_SECRET)


def get_default_data():
    return {
        "cities": [
            {"name": "Варна", "fee": 0, "travel_hours": 1, "service_ids": []},
            {"name": "Покровка", "fee": 300, "travel_hours": 1, "service_ids": []}
        ],
        "min_order": 1000,
        "coefficients": [
            {"id": "c1", "name": "Ночной тариф", "multiplier": 1.5, "color": "yellow",
             "hours": [5, 6, 20, 21, 22, 23], "days": [0, 1, 2, 3, 4, 5, 6]}
        ],
        "date_coefficients": [],
        "slot_statuses": [
            {"id": "st_busy", "label": "Занято", "color": "red"},
            {"id": "st_lunch", "label": "Обед", "color": "gray"},
            {"id": "st_work", "label": "Основная работа", "color": "blue"},
            {"id": "st_tech", "label": "Техника на ТО", "color": "orange"}
        ],
        "weekly_schedule": {},
        "city_schedule": {},
        "services": [
            {"id": "snow", "name": "Уборка снега", "icon": "❄️", "variants": [
                {"id": "snow_loose", "name": "Рыхлый снег", "unit": "m3", "price": 300, "norm": 15},
                {"id": "snow_wet", "name": "Мокрый снег", "unit": "m3", "price": 500, "norm": 8}
            ]},
            {"id": "grass", "name": "Покос травы", "icon": "🌿", "variants": [
                {"id": "grass_normal", "name": "Обычная трава", "unit": "m2", "price": 15, "norm": 300},
                {"id": "grass_weed", "name": "Бурьян", "unit": "m2", "price": 25, "norm": 150}
            ]},
            {"id": "plow", "name": "Вспашка огорода", "icon": "🚜", "variants": [
                {"id": "plow_normal", "name": "Обычная земля", "unit": "m2", "price": 30, "norm": 200}
            ]},
            {"id": "saw", "name": "Работа с бензопилой", "icon": "🪚", "variants": [
                {"id": "saw_wood", "name": "Распил дров", "unit": "h", "price": 1000, "norm": 8}
            ]},
            {"id": "custom", "name": "Своя задача", "icon": "✏️", "variants": [
                {"id": "custom_hour", "name": "Почасовая работа", "unit": "h", "price": 800, "norm": 8}
            ]}
        ],
        "orders": [],
        "schedule": {},
        "chats": {},
        "reviews": [],
        "settings": {
            "show_reviews": True,
            "show_address_comment": True,
            "show_payment": True,
            "show_call_button": True,
            "show_reminder": True,
            "autosave_service": True,
            "phone_for_call": "",
            "payment_options": "Наличные, Перевод",
            "city_schedule_enabled": False
        }
    }


def migrate_data(data):
    changed = False
    if data.get("cities") and isinstance(data["cities"][0], str):
        data["cities"] = [{"name": c, "fee": 0, "travel_hours": 1, "service_ids": []} for c in data["cities"]]
        changed = True
    for c in data.get("cities", []):
        if isinstance(c, dict):
            if "service_ids" not in c: c["service_ids"] = []; changed = True
            if "fee" not in c: c["fee"] = 0; changed = True
            if "travel_hours" not in c: c["travel_hours"] = 1; changed = True
    if "coefficients" not in data: data["coefficients"] = get_default_data()["coefficients"]; changed = True
    if "date_coefficients" not in data: data["date_coefficients"] = []; changed = True
    if "slot_statuses" not in data: data["slot_statuses"] = get_default_data()["slot_statuses"]; changed = True
    if "weekly_schedule" not in data: data["weekly_schedule"] = {}; changed = True
    if "city_schedule" not in data: data["city_schedule"] = {}; changed = True
    if "services" not in data: data["services"] = get_default_data()["services"]; changed = True
    if "chats" not in data: data["chats"] = {}; changed = True
    if "reviews" not in data: data["reviews"] = []; changed = True
    if "settings" not in data: data["settings"] = get_default_data()["settings"]; changed = True
    else:
        default_s = get_default_data()["settings"]
        for k, v in default_s.items():
            if k not in data["settings"]: data["settings"][k] = v; changed = True
    for s in data.get("services", []):
        if "icon" not in s: s["icon"] = "🔧"; changed = True
    for o in data.get("orders", []):
        if "city_fee" not in o: o["city_fee"] = 0; changed = True
        if "photos" not in o: o["photos"] = []; changed = True
        if "status" not in o: o["status"] = "confirmed"; changed = True
        if "active" not in o: o["active"] = o.get("status") not in ("done", "rejected"); changed = True
        if "task_desc" not in o: o["task_desc"] = ""; changed = True
        if "address_comment" not in o: o["address_comment"] = ""; changed = True
        if "payment" not in o: o["payment"] = ""; changed = True
        if "unknown_volume" not in o: o["unknown_volume"] = False; changed = True
        if "updated_at" not in o: o["updated_at"] = o.get("created", ""); changed = True
        if "change_log" not in o: o["change_log"] = []; changed = True
        if "read_by_admin" not in o: o["read_by_admin"] = True; changed = True
        if "travel_hours" not in o:
            eh = o.get("end_hour", 8)
            o["travel_hours"] = 1
            o["travel_hour"] = eh if eh < 23 else None
            o["travel_end"] = min(eh + 1, 23) if eh < 23 else None
            changed = True
        if "travel_end" not in o:
            eh = o.get("end_hour", 8); th = o.get("travel_hours", 1)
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
        print("[DB] используется файл")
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
                    if changed: save_data(data)
                    return data
                else:
                    data = get_default_data(); save_data(data); return data
        except Exception as e:
            print(f"[load_data DB error] {e}")
        finally:
            conn.close()
    if os.path.exists(DATA_FILE):
        try:
            with open(DATA_FILE, 'r', encoding='utf-8') as f: data = json.load(f)
            changed, data = migrate_data(data)
            if changed: save_data(data)
            return data
        except Exception as e:
            print(f"[load_data file error] {e}")
    data = get_default_data(); save_data(data); return data


def save_data(data):
    conn = get_db_conn()
    if conn:
        try:
            with conn.cursor() as cur:
                cur.execute("""
                    INSERT INTO app_state (id, data, updated_at)
                    VALUES (1, %s, NOW())
                    ON CONFLICT (id) DO UPDATE SET data = EXCLUDED.data, updated_at = NOW()
                """, (json.dumps(data, ensure_ascii=False),))
            conn.commit()
        except Exception as e:
            print(f"[save_data DB error] {e}")
        finally:
            conn.close()
        return
    try:
        d = os.path.dirname(DATA_FILE)
        if d and not os.path.exists(d): os.makedirs(d, exist_ok=True)
        with open(DATA_FILE, 'w', encoding='utf-8') as f: json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print(f"[save_data file error] {e}")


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
    return request.headers.get("X-Admin-Token", "") == ADMIN_TOKEN


def check_order_conflicts(data, date, start_hour, end_hour, exclude_id=None):
    if date in (data.get("schedule") or {}):
        sc = data["schedule"][date]
        for h in range(start_hour, end_hour):
            if sc.get(h) == 'closed' or (isinstance(sc.get(h), dict) and sc.get(h).get('statusId')):
                return f"Час {h}:00 закрыт в расписании"
    for o in data.get("orders", []):
        if exclude_id is not None and o.get("id") == exclude_id: continue
        if o.get("date") != date or not o.get("active", True): continue
        o_start = o.get("start_hour", 0); o_end = o.get("end_hour", 0); o_travel = o.get("travel_hours", 1) or 1
        if start_hour < o_end + o_travel and end_hour > o_start:
            return f"Время пересекается с заявкой #{o.get('number')}"
    return None


def now_iso():
    import datetime
    return datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")


@app.route('/')
def index(): return render_page(False)

@app.route('/' + ADMIN_SECRET)
def admin_route(): return render_page(True)

@app.route('/manifest.json')
def manifest():
    return jsonify({
        "name": "Заказ услуг", "short_name": "Услуги", "start_url": "/",
        "display": "standalone", "background_color": "#F3F4F6", "theme_color": "#2563EB",
        "icons": [
            {"src": "/icon-client-192.png", "sizes": "192x192", "type": "image/svg+xml"},
            {"src": "/icon-client-512.png", "sizes": "512x512", "type": "image/svg+xml"}
        ]
    })

@app.route('/manifest-admin.json')
def manifest_admin():
    return jsonify({
        "name": "Админ-панель — Заказ услуг", "short_name": "Админка",
        "start_url": "/" + ADMIN_SECRET, "display": "standalone",
        "background_color": "#0F172A", "theme_color": "#2563EB",
        "icons": [
            {"src": "/icon-admin-192.png", "sizes": "192x192", "type": "image/svg+xml"},
            {"src": "/icon-admin-512.png", "sizes": "512x512", "type": "image/svg+xml"}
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

@app.route('/icon-client-192.png')
@app.route('/icon-client-512.png')
def icon_client():
    svg = '''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 192 192">
      <rect width="192" height="192" fill="#2563EB" rx="40"/>
      <text x="96" y="130" font-size="100" text-anchor="middle" fill="#fff" font-family="Arial">🏠</text>
    </svg>'''
    return svg, 200, {'Content-Type': 'image/svg+xml'}

@app.route('/icon-admin-192.png')
@app.route('/icon-admin-512.png')
def icon_admin():
    svg = '''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 192 192">
      <rect width="192" height="192" fill="#0F172A" rx="40"/>
      <text x="96" y="130" font-size="100" text-anchor="middle" fill="#F59E0B" font-family="Arial">⚙️</text>
    </svg>'''
    return svg, 200, {'Content-Type': 'image/svg+xml'}


@app.route('/api/data', methods=['GET'])
def api_get_data():
    data = load_data()
    if not is_admin_request():
        safe = {k: v for k, v in data.items() if k not in ("orders", "chats")}
        safe_orders = []
        for o in data.get("orders", []):
            if not o.get("active", True): continue
            safe_orders.append({
                "id": o.get("id"), "number": o.get("number"), "date": o.get("date"),
                "start_hour": o.get("start_hour"), "end_hour": o.get("end_hour"),
                "travel_hours": o.get("travel_hours", 1), "travel_end": o.get("travel_end"),
                "hours": o.get("hours"), "city": o.get("city"), "name": o.get("name"),
                "phone": o.get("phone")
            })
        safe["orders_busy"] = safe_orders
        return jsonify(safe)
    return jsonify(data)


@app.route('/api/data', methods=['POST'])
def api_post_data():
    if not is_admin_request(): return jsonify({"error": "Forbidden"}), 403
    new_data = request.get_json()
    if not new_data: return jsonify({"error": "No data"}), 400
    save_data(new_data)
    return jsonify({"status": "ok"})


@app.route('/api/order', methods=['POST'])
def api_create_order():
    body = request.get_json() or {}
    data = load_data()
    city_name = body.get("city")
    city = next((c for c in data.get("cities", []) if c.get("name") == city_name), None)
    if not city: return jsonify({"error": "Неизвестное село"}), 400
    order = body.get("order") or {}
    tasks = order.get("tasks") or []
    if not tasks: return jsonify({"error": "Нет задач"}), 400
    for t in tasks:
        sid = t.get("service_id")
        allowed = city.get("service_ids") or []
        if allowed and sid not in allowed:
            return jsonify({"error": "Услуга недоступна"}), 400
    date = order.get("date"); start_hour = order.get("start_hour"); end_hour = order.get("end_hour")
    travel_hours = int(order.get("travel_hours") or city.get("travel_hours") or 1)
    if date is None or start_hour is None or end_hour is None:
        return jsonify({"error": "Не указаны дата/время"}), 400
    conflict = check_order_conflicts(data, date, start_hour, end_hour)
    if conflict: return jsonify({"error": "Время занято: " + conflict}), 409
    orders = data.get("orders", [])
    new_id = max([o.get("id", 0) for o in orders], default=0) + 1
    order["id"] = new_id; order["number"] = new_id
    order["travel_hours"] = travel_hours
    order["travel_end"] = min(end_hour + travel_hours, 23)
    order["status"] = order.get("status", "confirmed")
    order["active"] = True
    order["change_log"] = []
    order["read_by_admin"] = False
    order["created"] = now_iso()
    order["updated_at"] = now_iso()
    orders.append(order)
    data["orders"] = orders
    save_data(data)
    return jsonify({"status": "ok", "id": new_id, "number": new_id})


@app.route('/api/order/<int:order_id>', methods=['PUT'])
def api_update_order(order_id):
    body = request.get_json() or {}
    data = load_data()
    o = next((x for x in data.get("orders", []) if x.get("id") == order_id), None)
    if not o: return jsonify({"error": "Заявка не найдена"}), 404
    if not o.get("active", True): return jsonify({"error": "Заявка уже закрыта"}), 400
    new_date = body.get("date"); new_start = body.get("start_hour"); new_end = body.get("end_hour")
    new_travel = int(body.get("travel_hours") or o.get("travel_hours") or 1)
    if new_date is None or new_start is None or new_end is None:
        return jsonify({"error": "Не указаны дата/время"}), 400
    conflict = check_order_conflicts(data, new_date, new_start, new_end, exclude_id=order_id)
    if conflict: return jsonify({"error": "Время занято: " + conflict}), 409
    changes = []
    if o.get("date") != new_date or o.get("start_hour") != new_start or o.get("end_hour") != new_end:
        changes.append(f"Время: {o.get('date')} {o.get('start_hour')}:00–{o.get('end_hour')}:00 → {new_date} {new_start}:00–{new_end}:00")
        o["date"] = new_date; o["start_hour"] = new_start; o["end_hour"] = new_end
        o["travel_hours"] = new_travel
        o["travel_end"] = min(new_end + new_travel, 23)
    if body.get("address") and body.get("address") != o.get("address"):
        changes.append(f"Адрес: «{o.get('address')}» → «{body.get('address')}»")
        o["address"] = body.get("address")
    if body.get("tasks"):
        o["tasks"] = body["tasks"]
        o["details"] = body.get("details", o.get("details"))
        o["total"] = body.get("total", o.get("total"))
        changes.append("Изменены задачи/стоимость")
    if changes:
        o["updated_at"] = now_iso()
        o["read_by_admin"] = False
        o["change_log"] = o.get("change_log", []) + [{"time": o["updated_at"], "text": "; ".join(changes), "by": "client"}]
        save_data(data)
    return jsonify({"status": "ok", "changes": changes})


@app.route('/api/order/<int:order_id>/cancel', methods=['POST'])
def api_cancel_order(order_id):
    data = load_data()
    o = next((x for x in data.get("orders", []) if x.get("id") == order_id), None)
    if not o: return jsonify({"error": "Заявка не найдена"}), 404
    if not o.get("active", True): return jsonify({"error": "Заявка уже закрыта"}), 400
    o["status"] = "rejected"
    o["active"] = False
    o["updated_at"] = now_iso()
    o["read_by_admin"] = False
    o["change_log"] = o.get("change_log", []) + [{"time": o["updated_at"], "text": "Клиент отменил заявку", "by": "client"}]
    save_data(data)
    return jsonify({"status": "ok"})


@app.route('/api/order-status/<int:order_id>', methods=['GET'])
def api_order_status(order_id):
    data = load_data()
    o = next((x for x in data.get("orders", []) if x.get("id") == order_id), None)
    if not o: return jsonify({"error": "not found"}), 404
    return jsonify({
        "id": o.get("id"), "number": o.get("number"), "date": o.get("date"),
        "start_hour": o.get("start_hour"), "end_hour": o.get("end_hour"),
        "travel_hours": o.get("travel_hours", 1), "hours": o.get("hours"),
        "status": o.get("status"), "active": o.get("active", True),
        "updated_at": o.get("updated_at", ""),
        "address": o.get("address"), "total": o.get("total"),
        "details": o.get("details"), "city": o.get("city"),
        "name": o.get("name"), "phone": o.get("phone"),
        "tasks": o.get("tasks", []),
        "service_name": o.get("service_name"), "variant_name": o.get("variant_name"),
        "change_log": o.get("change_log", [])
    })


@app.route('/api/support/send', methods=['POST'])
def api_support_send():
    body = request.get_json() or {}
    client_id = (body.get("client_id") or "").strip()
    text = (body.get("text") or "").strip()
    sender = body.get("sender", "client")
    name = (body.get("name") or "").strip()
    phone = (body.get("phone") or "").strip()
    if not client_id or not text: return jsonify({"error": "Нет данных"}), 400
    data = load_data()
    chats = data.get("chats", {})
    if client_id not in chats:
        chats[client_id] = {"client_id": client_id, "name": name, "phone": phone, "messages": [], "read_by_admin": True}
    c = chats[client_id]
    if name: c["name"] = name
    if phone: c["phone"] = phone
    c["messages"].append({"sender": sender, "text": text[:2000], "time": now_iso()})
    if sender == "client": c["read_by_admin"] = False
    c["updated_at"] = now_iso()
    data["chats"] = chats
    save_data(data)
    return jsonify({"status": "ok"})


@app.route('/api/support/<client_id>', methods=['GET'])
def api_support_get(client_id):
    data = load_data()
    c = (data.get("chats") or {}).get(client_id)
    if not c: return jsonify({"messages": []})
    return jsonify({"messages": c.get("messages", []), "name": c.get("name", ""), "phone": c.get("phone", "")})


@app.route('/api/support', methods=['GET'])
def api_support_list():
    if not is_admin_request(): return jsonify({"error": "Forbidden"}), 403
    data = load_data()
    chats = data.get("chats", {})
    orders = data.get("orders", [])
    result = []
    for cid, c in chats.items():
        client_orders = [o for o in orders if o.get("active", True) and o.get("phone") == c.get("phone")]
        result.append({
            "client_id": cid, "name": c.get("name", ""), "phone": c.get("phone", ""),
            "messages": c.get("messages", []),
            "read_by_admin": c.get("read_by_admin", True),
            "updated_at": c.get("updated_at", ""),
            "active_order": client_orders[0] if client_orders else None
        })
    result.sort(key=lambda x: x.get("updated_at", ""), reverse=True)
    return jsonify({"chats": result})


@app.route('/api/support/read', methods=['POST'])
def api_support_read():
    if not is_admin_request(): return jsonify({"error": "Forbidden"}), 403
    body = request.get_json() or {}
    client_id = body.get("client_id")
    data = load_data()
    chats = data.get("chats", {})
    if client_id and client_id in chats:
        chats[client_id]["read_by_admin"] = True
        data["chats"] = chats
        save_data(data)
    return jsonify({"status": "ok"})


@app.route('/api/reviews', methods=['GET'])
def api_reviews_list():
    data = load_data()
    return jsonify({"reviews": data.get("reviews", [])})


@app.route('/api/review', methods=['POST'])
def api_review_add():
    body = request.get_json() or {}
    order_id = body.get("order_id")
    rating = int(body.get("rating") or 0)
    text = (body.get("text") or "").strip()[:1000]
    photos = body.get("photos") or []
    if not order_id or rating < 1 or rating > 5:
        return jsonify({"error": "Нужна оценка 1–5"}), 400
    if len(photos) > 3: photos = photos[:3]
    data = load_data()
    o = next((x for x in data.get("orders", []) if x.get("id") == order_id), None)
    if not o: return jsonify({"error": "Заявка не найдена"}), 404
    if o.get("status") != "done": return jsonify({"error": "Отзыв только после выполнения"}), 400
    if any(r.get("order_id") == order_id for r in data.get("reviews", [])):
        return jsonify({"error": "Отзыв уже оставлен"}), 400
    rev = {
        "id": max([r.get("id", 0) for r in data.get("reviews", [])], default=0) + 1,
        "order_id": order_id, "order_number": o.get("number"),
        "rating": rating, "text": text, "photos": photos,
        "name": o.get("name", ""), "city": o.get("city", ""),
        "service": o.get("service_name", ""),
        "created": now_iso()
    }
    data.setdefault("reviews", []).append(rev)
    save_data(data)
    return jsonify({"status": "ok", "id": rev["id"]})


@app.route('/api/review/<int:rev_id>', methods=['DELETE'])
def api_review_delete(rev_id):
    if not is_admin_request(): return jsonify({"error": "Forbidden"}), 403
    data = load_data()
    data["reviews"] = [r for r in data.get("reviews", []) if r.get("id") != rev_id]
    save_data(data)
    return jsonify({"status": "ok"})


@app.route('/api/stats', methods=['GET'])
def api_stats():
    if not is_admin_request(): return jsonify({"error": "Forbidden"}), 403
    data = load_data()
    orders = data.get("orders", [])
    reviews = data.get("reviews", [])
    by_city = {}; by_hour = {}; by_month = {}
    total_orders = 0; total_sum = 0
    for o in orders:
        if o.get("status") == "rejected": continue
        total_orders += 1
        total_sum += float(o.get("total") or 0)
        c = o.get("city", ""); by_city[c] = by_city.get(c, 0) + 1
        h = o.get("start_hour", 0); by_hour[h] = by_hour.get(h, 0) + 1
        created = o.get("created", "")[:7]
        if created: by_month[created] = by_month.get(created, 0) + float(o.get("total") or 0)
    avg_rating = round(sum(r.get("rating", 0) for r in reviews) / len(reviews), 2) if reviews else 0
    return jsonify({
        "total_orders": total_orders, "total_sum": round(total_sum),
        "by_city": by_city, "by_hour": by_hour, "by_month": by_month,
        "reviews_count": len(reviews), "avg_rating": avg_rating
    })


@app.route('/api/settings/export', methods=['GET'])
def api_settings_export():
    if not is_admin_request():
        return jsonify({"error": "Forbidden"}), 403
    data = load_data()
    export = {
        "cities": data.get("cities", []),
        "services": data.get("services", []),
        "coefficients": data.get("coefficients", []),
        "date_coefficients": data.get("date_coefficients", []),
        "slot_statuses": data.get("slot_statuses", []),
        "weekly_schedule": data.get("weekly_schedule", {}),
        "city_schedule": data.get("city_schedule", {}),
        "settings": data.get("settings", {}),
        "min_order": data.get("min_order", 0)
    }
    return jsonify(export)


@app.route('/api/settings/import', methods=['POST'])
def api_settings_import():
    if not is_admin_request():
        return jsonify({"error": "Forbidden"}), 403
    body = request.get_json() or {}
    if not isinstance(body, dict):
        return jsonify({"error": "Неверный формат"}), 400
    data = load_data()
    keys = ["cities", "services", "coefficients", "date_coefficients",
            "slot_statuses", "weekly_schedule", "city_schedule", "settings", "min_order"]
    applied = []
    for k in keys:
        if k in body:
            data[k] = body[k]
            applied.append(k)
    if not applied:
        return jsonify({"error": "В файле нет настроек"}), 400
    changed, data = migrate_data(data)
    save_data(data)
    return jsonify({"status": "ok", "applied": applied})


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
:root { --bg: #F3F4F6; --card: #FFFFFF; --text: #111827; --text-muted: #6B7280; --border: #E5E7EB; --accent: #2563EB; --danger: #EF4444; --green: #D1FAE5; --green-text: #065F46; --red-bg: #FEE2E2; --red-text: #991B1B; --input-bg: #FFFFFF; --yellow: #FEF3C7; --yellow-text: #92400E; --shadow: 0 2px 8px rgba(0,0,0,0.08); --gray-bg: #E5E7EB; --gray-text: #6B7280; }
[data-theme="dark"] { --bg: #0F172A; --card: #1E293B; --text: #F1F5F9; --text-muted: #94A3B8; --border: #334155; --accent: #3B82F6; --danger: #EF4444; --green: #064E3B; --green-text: #6EE7B7; --red-bg: #7F1D1D; --red-text: #FCA5A5; --input-bg: #0F172A; --yellow: #78350F; --yellow-text: #FDE68A; --shadow: 0 2px 8px rgba(0,0,0,0.4); --gray-bg: #334155; --gray-text: #94A3B8; }
* { box-sizing: border-box; margin: 0; padding: 0; }
body { font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; background: var(--bg); color: var(--text); min-height: 100vh; transition: background 0.2s, color 0.2s; }
.topbar { position: sticky; top: 0; z-index: 100; background: var(--card); border-bottom: 1px solid var(--border); padding: 10px 12px; display: flex; gap: 8px; align-items: center; justify-content: space-between; }
.brand { font-size: 16px; font-weight: 700; color: var(--text); }
.theme-btn { width: 40px; height: 40px; border-radius: 10px; border: 1px solid var(--border); background: var(--card); color: var(--text); font-size: 18px; cursor: pointer; display: flex; align-items: center; justify-content: center; }
.container { max-width: 720px; margin: 0 auto; padding: 16px 12px 100px; }
.card { background: var(--card); border-radius: 16px; padding: 16px; margin-bottom: 14px; box-shadow: var(--shadow); border: 1px solid var(--border); }
.card h3 { font-size: 16px; margin-bottom: 12px; color: var(--text); }
.step-num { display: inline-flex; align-items: center; justify-content: center; width: 26px; height: 26px; border-radius: 50%; background: var(--accent); color: #fff; font-size: 13px; font-weight: 700; margin-right: 8px; }
label { display: block; font-size: 13px; color: var(--text-muted); margin-bottom: 6px; font-weight: 500; }
select, input[type="text"], input[type="number"], input[type="tel"], input[type="date"], input[type="time"], textarea { width: 100%; padding: 11px 12px; border-radius: 10px; border: 1px solid var(--border); background: var(--input-bg); color: var(--text); font-size: 15px; outline: none; transition: border-color 0.2s; -webkit-appearance: none; appearance: none; font-family: inherit; }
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
.slot { position: relative; padding: 9px 2px; border-radius: 10px; border: 1px solid var(--border); background: var(--green); color: var(--green-text); font-size: 13px; font-weight: 600; cursor: pointer; text-align: center; transition: all 0.15s; user-select: none; min-height: 40px; display: flex; flex-direction: column; align-items: center; justify-content: center; }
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
.order-card { background: var(--card); border-radius: 14px; padding: 14px; margin-bottom: 12px; border: 1px solid var(--border); box-shadow: var(--shadow); }
.order-head { display: flex; justify-content: space-between; align-items: flex-start; margin-bottom: 8px; gap: 8px; }
.order-num { font-weight: 700; font-size: 16px; color: var(--accent); }
.order-date { font-size: 12px; color: var(--text-muted); text-align: right; line-height: 1.4; }
.order-line { font-size: 14px; margin-bottom: 4px; }
.order-line b { font-weight: 600; }
.order-actions { display: flex; gap: 8px; margin-top: 10px; align-items: center; flex-wrap: wrap; }
.status-badge { display: inline-block; padding: 3px 9px; border-radius: 6px; font-size: 11px; font-weight: 700; text-transform: uppercase; letter-spacing: 0.3px; }
.status-pending { background: #FEF3C7; color: #92400E; } .status-confirmed { background: #D1FAE5; color: #065F46; } .status-rejected { background: #FEE2E2; color: #991B1B; } .status-done { background: #DBEAFE; color: #1E40AF; }
[data-theme="dark"] .status-pending { background: #78350F; color: #FDE68A; } [data-theme="dark"] .status-confirmed { background: #064E3B; color: #6EE7B7; } [data-theme="dark"] .status-rejected { background: #7F1D1D; color: #FCA5A5; } [data-theme="dark"] .status-done { background: #1E3A8A; color: #BFDBFE; }
.service-card { background: var(--card); border-radius: 14px; padding: 14px; margin-bottom: 12px; border: 1px solid var(--border); box-shadow: var(--shadow); }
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
.city-chip button.svc-btn { background: var(--accent); width: auto; padding: 4px 8px; font-size: 12px; height: auto; }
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
.chat-msgs { max-height: 300px; overflow-y: auto; margin-bottom: 8px; display: flex; flex-direction: column; gap: 6px; }
.chat-msg { padding: 8px 10px; border-radius: 10px; font-size: 13px; max-width: 85%; word-break: break-word; }
.chat-msg.client { background: var(--card); align-self: flex-start; border: 1px solid var(--border); }
.chat-msg.admin { background: var(--accent); color: #fff; align-self: flex-end; }
.chat-msg .who { font-size: 10px; opacity: 0.7; display: block; margin-bottom: 2px; }
.chat-input-row { display: flex; gap: 6px; }
.chat-input-row input { flex: 1; }
.notify-banner { position: fixed; top: 60px; left: 50%; transform: translateX(-50%); background: #10B981; color: #fff; padding: 12px 18px; border-radius: 12px; font-weight: 600; z-index: 2000; box-shadow: 0 4px 20px rgba(0,0,0,0.3); max-width: 90%; text-align: center; }
.support-fab { position: fixed; bottom: 20px; right: 20px; z-index: 500; background: var(--accent); color: #fff; border: none; border-radius: 50%; width: 56px; height: 56px; font-size: 26px; cursor: pointer; box-shadow: 0 4px 12px rgba(0,0,0,0.3); }
.change-item { background: var(--yellow); color: var(--yellow-text); padding: 6px 10px; border-radius: 8px; margin-top: 6px; font-size: 13px; }
.read-btn { background: #F59E0B; color: #fff; border: none; padding: 4px 10px; border-radius: 6px; font-size: 12px; font-weight: 600; cursor: pointer; margin-left: 8px; }
.search-bar { display: flex; gap: 6px; margin-bottom: 10px; }
.search-bar input { flex: 1; padding: 9px 12px; border-radius: 10px; border: 1px solid var(--border); background: var(--input-bg); color: var(--text); font-size: 14px; }
.filter-row { display: flex; gap: 6px; overflow-x: auto; margin-bottom: 10px; padding-bottom: 4px; }
.filter-row button { white-space: nowrap; padding: 6px 12px; border-radius: 8px; border: 1px solid var(--border); background: var(--card); color: var(--text-muted); font-size: 12px; font-weight: 600; cursor: pointer; }
.filter-row button.active { background: var(--accent); color: #fff; border-color: var(--accent); }
.stat-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; margin-bottom: 14px; }
.stat-box { background: var(--card); border-radius: 12px; padding: 12px; border: 1px solid var(--border); text-align: center; }
.stat-box .num { font-size: 22px; font-weight: 700; color: var(--accent); }
.stat-box .lbl { font-size: 12px; color: var(--text-muted); margin-top: 4px; }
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
<button class="support-fab hidden" id="supportFab" onclick="openClientSupport()">💬</button>
<div id="modalRoot"></div>
<script>
const IS_ADMIN = __IS_ADMIN__;
const ADMIN_TOKEN = "__ADMIN_TOKEN__";
let DATA = null;
let THEME = localStorage.getItem('theme') || 'light';
let CLIENT = {
  city: '', date: '', startHour: null, selectedHours: [],
  name: '', phone: '', address: '', addressComment: '', payment: '',
  tasks: [{ serviceId: '', variantId: '', area: 0, thickness: 0, qty: 1, unknownVolume: false, manualHours: 1, taskDesc: '', photos: [] }]
};
let SUCCESS_ORDER = null;
let EDITING_ORDER = null;
let ADMIN = { tab: 'orders', scheduleDate: '', weeklyDay: 1, copyBuffer: null, pollTimer: null, search: '', filterStatus: 'all', citySchedCity: '', citySchedDay: 1 };
let MOVE_ORDER = null;
let CLIENT_POLL = null;
let SUPPORT_POLL = null;
let REVIEW_STAR = 0;
let REVIEW_PHOTOS = [];

function getClientId() { let cid = localStorage.getItem('clientId'); if (!cid) { cid = 'c_' + Date.now() + '_' + Math.random().toString(36).slice(2, 8); localStorage.setItem('clientId', cid); } return cid; }
const CLIENT_ID = getClientId();

function saveClientProfile() { try { localStorage.setItem('clientProfile', JSON.stringify({ name: CLIENT.name, phone: CLIENT.phone, address: CLIENT.address, city: CLIENT.city, addressComment: CLIENT.addressComment, payment: CLIENT.payment })); } catch (e) {} }
function loadClientProfile() { try { const p = JSON.parse(localStorage.getItem('clientProfile') || '{}'); if (p.name && !CLIENT.name) CLIENT.name = p.name; if (p.phone && !CLIENT.phone) CLIENT.phone = p.phone; if (p.address && !CLIENT.address) CLIENT.address = p.address; if (p.city && !CLIENT.city) CLIENT.city = p.city; if (p.addressComment && !CLIENT.addressComment) CLIENT.addressComment = p.addressComment; if (p.payment && !CLIENT.payment) CLIENT.payment = p.payment; } catch (e) {} }
function saveDraft() { if (SUCCESS_ORDER || EDITING_ORDER) return; try { localStorage.setItem('clientDraft', JSON.stringify(CLIENT)); } catch (e) {} }
function loadDraft() { try { const d = JSON.parse(localStorage.getItem('clientDraft') || 'null'); if (d && d.tasks && d.tasks.length) CLIENT = Object.assign(CLIENT, d); } catch (e) {} }
function clearDraft() { try { localStorage.removeItem('clientDraft'); } catch (e) {} }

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
function beep() { try { const ctx = new (window.AudioContext || window.webkitAudioContext)(); const o = ctx.createOscillator(); const g = ctx.createGain(); o.connect(g); g.connect(ctx.destination); o.frequency.value = 880; o.type = 'sine'; g.gain.setValueAtTime(0.3, ctx.currentTime); g.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + 0.4); o.start(ctx.currentTime); o.stop(ctx.currentTime + 0.4); } catch (e) {} }
function showBanner(text, color) { const b = document.createElement('div'); b.className = 'notify-banner'; b.style.background = color || '#10B981'; b.textContent = text; document.body.appendChild(b); setTimeout(() => b.remove(), 6000); }
function askNotifyPermission() { if ('Notification' in window && Notification.permission === 'default') Notification.requestPermission().catch(() => {}); }
function sysNotify(title, body) { if ('Notification' in window && Notification.permission === 'granted') { try { new Notification(title, {body: body}); } catch (e) {} } }

async function loadData() {
  const res = await fetch('/api/data', { headers: IS_ADMIN ? {'X-Admin-Token': ADMIN_TOKEN} : {} });
  const d = await res.json();
  if (!IS_ADMIN && d.orders_busy) d.orders = d.orders_busy;
  d.coefficients = d.coefficients || []; d.date_coefficients = d.date_coefficients || [];
  d.slot_statuses = d.slot_statuses || []; d.weekly_schedule = d.weekly_schedule || {};
  d.city_schedule = d.city_schedule || {}; d.cities = d.cities || [];
  d.orders = d.orders || []; d.services = d.services || []; d.schedule = d.schedule || {};
  d.chats = d.chats || {}; d.reviews = d.reviews || [];
  d.settings = d.settings || {};
  DATA = d;
}
async function saveData() { await fetch('/api/data', { method: 'POST', headers: {'Content-Type': 'application/json', 'X-Admin-Token': ADMIN_TOKEN}, body: JSON.stringify(DATA) }); }
async function submitOrderApi(order) {
  if (EDITING_ORDER) { const res = await fetch('/api/order/' + EDITING_ORDER.id, { method: 'PUT', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(order) }); return await res.json(); }
  const res = await fetch('/api/order', { method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({ city: order.city, order: order }) });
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
function dateCoefficientFor(date) { const dcs = DATA.date_coefficients || []; for (const c of dcs) { if (c.from && c.to && date >= c.from && date <= c.to) return c; } return null; }
function multiplierFor(hour, day, date) {
  const c = coefficientFor(hour, day);
  let m = c ? (parseFloat(c.multiplier) || 1) : 1;
  const dc = date ? dateCoefficientFor(date) : null;
  if (dc) m *= (parseFloat(dc.multiplier) || 1);
  return m;
}
function getSlotStatusById(id) { return (DATA.slot_statuses || []).find(s => s.id === id); }
function isCityScheduleBlocked(date, hour, clientCity) {
  const s = DATA.settings || {};
  if (!s.city_schedule_enabled) return false;
  const cs = DATA.city_schedule || {};
  const key = 'd' + dayOfWeek(date);
  const clientHours = (cs[clientCity] || {})[key] || [];
  const anyMarked = Object.keys(cs).some(c => ((cs[c] || {})[key] || []).length > 0);
  if (!anyMarked) return false;
  if (clientHours.length > 0) return !clientHours.includes(hour);
  return true;
}
function getDaySlots(date, clientCity) {
  const day = dayOfWeek(date); const result = {};
  for (let h = 5; h <= 23; h++) result[h] = {type: 'free'};
  const wk = 'd' + day;
  if (DATA.weekly_schedule && DATA.weekly_schedule[wk]) { for (let h = 5; h <= 23; h++) if (DATA.weekly_schedule[wk][h]) result[h] = {type: 'closed', statusId: DATA.weekly_schedule[wk][h]}; }
  if (DATA.schedule && DATA.schedule[date]) {
    const sc = DATA.schedule[date];
    for (let h = 5; h <= 23; h++) { if (sc[h] === 'closed') result[h] = {type: 'closed', statusId: sc[h + '_status'] || null}; else if (sc[h] && sc[h].statusId) result[h] = {type: 'closed', statusId: sc[h].statusId}; }
  }
  if (clientCity) { for (let h = 5; h <= 23; h++) { if (result[h].type === 'free' && isCityScheduleBlocked(date, h, clientCity)) result[h] = {type: 'closed', statusId: null}; } }
  DATA.orders.forEach(o => {
    if (o.date === date && o.id !== (EDITING_ORDER ? EDITING_ORDER.id : -1)) {
      for (let h = o.start_hour; h < o.end_hour; h++) result[h] = {type: 'busy', order: o};
      const travel = o.travel_hours || 1;
      for (let th = o.end_hour; th < o.end_hour + travel; th++) { if (th >= 5 && th <= 23 && (result[th].type === 'free' || result[th].type === 'closed')) result[th] = {type: 'travel', order: o}; }
    }
  });
  if (date === todayStr()) { const nowHour = new Date().getHours(); for (let h = 5; h <= 23; h++) if (h <= nowHour && result[h].type === 'free') result[h] = {type: 'past'}; }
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
      else { let hOffset = 0; CLIENT.tasks.forEach(tt => { if (!tt.serviceId) return; const vv = getVariant(tt.serviceId, tt.variantId); if (!vv) return; const th = calcTaskHours(tt); if (tt === t) { for (let i = 0; i < th; i++) { const m = multiplierFor(CLIENT.startHour + hOffset + i, day, CLIENT.date); sum += vv.price * m; if (m > 1 && !usedCoef) usedCoef = coefficientFor(CLIENT.startHour + hOffset + i, day); } } hOffset += th; }); }
      base += sum; if (usedCoef) coefInfo = usedCoef.name + ' ×' + usedCoef.multiplier;
    } else if (isUnknownVolumeMode(t)) base += DATA.min_order;
    else { const vol = calcVolume(t); const tb = vol * v.price; base += tb; if (CLIENT.startHour !== null) { let coefSum = 0; const th = calcTaskHours(t); for (let i = 0; i < th; i++) { const m = multiplierFor(CLIENT.startHour + i, day, CLIENT.date); coefSum += (m - 1); } if (coefSum > 0) coefAdd += tb * (coefSum / th); } }
  });
  let subtotal = base + coefAdd; let minApplied = false;
  if (DATA.min_order > 0 && subtotal < DATA.min_order) { subtotal = DATA.min_order; minApplied = true; }
  const fee = getCityFee(CLIENT.city); const total = Math.round(subtotal) + fee;
  return {base, coef: coefAdd, total, hours, minApplied, fee, coefInfo};
}
function findContiguousFree(slots, start, n) { if (start < 5 || start + n - 1 > 23) return false; for (let i = 0; i < n; i++) if (slots[start + i].type !== 'free') return false; return true; }
function formatPhone(raw) { let digits = (raw || '').replace(/\D/g, ''); if (!digits) return ''; if (digits[0] === '8') digits = '7' + digits.slice(1); if (digits[0] !== '7') digits = '7' + digits; digits = digits.slice(0, 11); let res = '+7'; if (digits.length > 1) res += ' (' + digits.slice(1, 4); if (digits.length >= 5) res += ') ' + digits.slice(4, 7); if (digits.length >= 8) res += '-' + digits.slice(7, 9); if (digits.length >= 10) res += '-' + digits.slice(9, 11); return res; }
function onPhoneInput(el) { const f = formatPhone(el.value); el.value = f; CLIENT.phone = f; saveClientProfile(); }
function compressImage(file, maxW, quality) { return new Promise((resolve, reject) => { const reader = new FileReader(); reader.onload = e => { const img = new Image(); img.onload = () => { let w = img.width, h = img.height; if (w > maxW) { h = h * (maxW / w); w = maxW; } const canvas = document.createElement('canvas'); canvas.width = w; canvas.height = h; const ctx = canvas.getContext('2d'); ctx.drawImage(img, 0, 0, w, h); resolve(canvas.toDataURL('image/jpeg', quality)); }; img.onerror = reject; img.src = e.target.result; }; reader.onerror = reject; reader.readAsDataURL(file); }); }
async function handlePhotos(taskIdx, fileList) { const files = Array.from(fileList || []); const t = CLIENT.tasks[taskIdx]; for (const f of files) { if (t.photos.length >= 5) { alert('Максимум 5 фото'); break; } if (!f.type.startsWith('image/')) continue; try { t.photos.push(await compressImage(f, 1000, 0.7)); } catch (e) {} } renderClient(); }
function removePhoto(taskIdx, idx) { CLIENT.tasks[taskIdx].photos.splice(idx, 1); renderClient(); }
function triggerCamera(taskIdx) { const el = document.getElementById('cameraInput' + taskIdx); if (el) el.click(); }
function triggerGallery(taskIdx) { const el = document.getElementById('galleryInput' + taskIdx); if (el) el.click(); }
function openLightbox(src) { const lb = document.createElement('div'); lb.className = 'lightbox'; lb.onclick = () => lb.remove(); const img = document.createElement('img'); img.src = src; lb.appendChild(img); document.body.appendChild(lb); }
function addTask() { CLIENT.tasks.push({ serviceId: '', variantId: '', area: 0, thickness: 0, qty: 1, unknownVolume: false, manualHours: 1, taskDesc: '', photos: [] }); renderClient(); }
function removeTask(idx) { if (CLIENT.tasks.length <= 1) return; CLIENT.tasks.splice(idx, 1); CLIENT.startHour = null; CLIENT.selectedHours = []; renderClient(); }
function handleTaskService(taskIdx, val) { const t = CLIENT.tasks[taskIdx]; t.serviceId = val; const s = getService(val); if (s && s.variants.length) t.variantId = s.variants[0].id; t.unknownVolume = false; t.manualHours = 1; t.photos = []; CLIENT.startHour = null; CLIENT.selectedHours = []; if ((DATA.settings || {}).autosave_service) saveClientProfile(); renderClient(); }
function handleTaskVariant(taskIdx, val) { const t = CLIENT.tasks[taskIdx]; t.variantId = val; t.unknownVolume = false; t.manualHours = 1; CLIENT.startHour = null; CLIENT.selectedHours = []; renderClient(); }
function handleTaskArea(taskIdx, val) { CLIENT.tasks[taskIdx].area = parseFloat(val) || 0; CLIENT.startHour = null; renderClient(); }
function handleTaskThickness(taskIdx, val) { CLIENT.tasks[taskIdx].thickness = parseFloat(val) || 0; CLIENT.startHour = null; renderClient(); }
function handleTaskQty(taskIdx, val) { CLIENT.tasks[taskIdx].qty = parseFloat(val) || 1; CLIENT.startHour = null; renderClient(); }
function handleTaskUnknownVolume(taskIdx, checked) { const t = CLIENT.tasks[taskIdx]; t.unknownVolume = checked; t.manualHours = 1; CLIENT.startHour = null; CLIENT.selectedHours = []; renderClient(); }
function handleTaskTaskDesc(taskIdx, val) { CLIENT.tasks[taskIdx].taskDesc = val; }
function handleTaskManualHours(taskIdx, delta) { const t = CLIENT.tasks[taskIdx]; let nh = t.manualHours + delta; if (nh < 1) nh = 1; if (nh > 5) nh = 5; t.manualHours = nh; CLIENT.startHour = null; CLIENT.selectedHours = []; renderClient(); }
function handleCityChange(val) { CLIENT.city = val; CLIENT.startHour = null; CLIENT.selectedHours = []; saveClientProfile(); renderClient(); }
function handleDateChange(val) { CLIENT.date = val; CLIENT.startHour = null; CLIENT.selectedHours = []; renderClient(); }
function handleNameChange(val) { CLIENT.name = val; saveClientProfile(); }
function handleAddressChange(val) { CLIENT.address = val; saveClientProfile(); }
function handleAddressComment(val) { CLIENT.addressComment = val; saveClientProfile(); }
function handlePayment(val) { CLIENT.payment = val; saveClientProfile(); }
function pickStartHour(h) {
  const slots = getDaySlots(CLIENT.date, CLIENT.city); if (slots[h].type !== 'free') return;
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
    if (st.type === 'travel') { cls += ' travel'; sub = '🚗 #' + st.order.number + ' ' + (st.order.city || ''); }
    if (st.type === 'past') cls += ' past';
    if (isWorkSelected) cls += ' selected';
    if (isTravelSelected) { cls += ' travel-selected'; sub = '🚗 Дорога'; }
    onclick = 'pickStartHour(' + h + ')';
  } else {
    if (st.type === 'busy') { cls += ' busy booked'; const o = st.order; sub = '#' + o.number + ' ' + (o.city || ''); onclick = 'openMoveOrder(' + o.id + ')'; }
    else if (st.type === 'travel') { cls += ' travel'; const o = st.order; sub = '🚗 #' + o.number + ' ' + (o.city || ''); onclick = 'openMoveOrder(' + o.id + ')'; }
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
  avail.forEach(s => { const ic = s.icon || '🔧'; html += '<option value="' + s.id + '"' + (s.id === t.serviceId ? ' selected' : '') + '>' + ic + ' ' + escapeHtml(s.name) + '</option>'; });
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
      html += '<div class="info-box" style="background:var(--yellow);color:var(--yellow-text);border-color:var(--yellow);font-size:13px;">⚠ Объём будет перепроверен исполнителем. Если замеры клиента не совпадут с фактическими, итоговая сумма может измениться.</div>';
    } else if (isVolUnit && t.unknownVolume) {
      html += '<div class="field"><label>Время работы</label><div class="counter">';
      html += '<button onclick="handleTaskManualHours(' + idx + ', -1)"' + (t.manualHours <= 1 ? ' disabled' : '') + '>−</button><div class="val">' + t.manualHours + ' ч.</div><button onclick="handleTaskManualHours(' + idx + ', 1)"' + (t.manualHours >= 5 ? ' disabled' : '') + '>+</button></div></div>';
      html += '<div class="info-box" style="background:var(--yellow);color:var(--yellow-text);border-color:var(--yellow);font-size:13px;">⚠ Объём будет определён на месте исполнителем. Итоговая сумма может измениться.</div>';
    } else if (isManualTaskMode(t)) {
      if (v.unit === 'h') {
        html += '<div class="field"><label>Опишите задачу</label><textarea onchange="handleTaskTaskDesc(' + idx + ', this.value)">' + escapeHtml(t.taskDesc) + '</textarea></div>';
        html += '<div class="field"><label>Часов (1–5)</label><div class="counter">';
        html += '<button onclick="handleTaskManualHours(' + idx + ', -1)"' + (t.manualHours <= 1 ? ' disabled' : '') + '>−</button><div class="val">' + t.manualHours + ' ч.</div><button onclick="handleTaskManualHours(' + idx + ', 1)"' + (t.manualHours >= 5 ? ' disabled' : '') + '>+</button></div></div>';
      } else {
        html += '<div class="field"><label>Опишите задачу</label><textarea onchange="handleTaskTaskDesc(' + idx + ', this.value)">' + escapeHtml(t.taskDesc) + '</textarea></div>';
        html += '<div class="field"><label>Количество (шт.)</label><input type="number" value="' + t.qty + '" onchange="handleTaskQty(' + idx + ', this.value)"></div>';
      }
    }
    if (isCustomTask(t)) {
      html += '<div class="field"><label>Фото (до 5)</label><div class="photo-btns"><button type="button" onclick="triggerCamera(' + idx + ')">📷 Фото</button><button type="button" onclick="triggerGallery(' + idx + ')">🖼️ Галерея</button></div>';
      html += '<input type="file" id="cameraInput' + idx + '" accept="image/*" capture="environment" class="hidden" onchange="handlePhotos(' + idx + ', this.files); this.value=\'\';">';
      html += '<input type="file" id="galleryInput' + idx + '" accept="image/*" multiple class="hidden" onchange="handlePhotos(' + idx + ', this.files); this.value=\'\';"></div>';
      if (t.photos.length > 0) { html += '<div class="thumbs-grid">'; t.photos.forEach((p, pi) => { html += '<div class="thumb"><img src="' + p + '" onclick="openLightbox(this.src)"><button class="del" onclick="removePhoto(' + idx + ', ' + pi + ')">×</button></div>'; }); html += '</div>'; }
    }
  }
  html += '</div>';
  return html;
}
function renderReviewsBlock() {
  const s = DATA.settings || {};
  if (s.show_reviews === false) return '';
  const revs = [...(DATA.reviews || [])].sort((a, b) => (b.created || '').localeCompare(a.created || '')).slice(0, 5);
  if (!revs.length) return '';
  const avg = (revs.reduce((s2, r) => s2 + (r.rating || 0), 0) / revs.length).toFixed(1);
  let html = '<div class="card" style="margin-top:14px;"><h3>⭐ Отзывы клиентов — ' + avg + '</h3>';
  revs.forEach(r => {
    html += '<div style="border-top:1px solid var(--border);padding:8px 0;">';
    html += '<div>' + '★'.repeat(r.rating) + '☆'.repeat(5 - r.rating) + ' <b>' + escapeHtml(r.name || 'Клиент') + '</b></div>';
    if (r.text) html += '<div style="font-size:14px;margin-top:4px;">' + escapeHtml(r.text) + '</div>';
    if (r.photos && r.photos.length) { html += '<div class="thumbs-grid" style="margin-top:6px;">'; r.photos.forEach(p => { html += '<div class="thumb"><img src="' + p + '" onclick="openLightbox(this.src)"></div>'; }); html += '</div>'; }
    html += '</div>';
  });
  html += '</div>';
  return html;
}
function renderClient() {
  if (!DATA) return;
  if (SUCCESS_ORDER) { renderSuccessScreen(); return; }
  loadClientProfile();
  if (!CLIENT.city) CLIENT.city = DATA.cities[0]?.name || '';
  if (!CLIENT.date) CLIENT.date = tomorrowStr();
  const avail = getAvailableServices(CLIENT.city);
  CLIENT.tasks.forEach(t => { if (!t.serviceId) { const first = avail[0]; if (first) { t.serviceId = first.id; t.variantId = first.variants[0]?.id || ''; } } });
  const day = CLIENT.date ? dayOfWeek(CLIENT.date) : 0;
  const travelH = getTravelHours(CLIENT.city);
  const s = DATA.settings || {};
  let html = '<h2 style="margin-bottom:14px;font-size:18px;">' + (EDITING_ORDER ? 'Редактирование заявки #' + EDITING_ORDER.number : 'Оформление заказа') + '</h2>';
  html += '<div class="card"><h3><span class="step-num">1</span>Локация</h3><div class="field"><label>Населённый пункт</label><select onchange="handleCityChange(this.value)">';
  DATA.cities.forEach(c => { const label = c.fee > 0 ? (c.name + ' (+' + c.fee + ' ₽ выезд)') : c.name; html += '<option value="' + escapeHtml(c.name) + '"' + (c.name === CLIENT.city ? ' selected' : '') + '>' + escapeHtml(label) + '</option>'; });
  html += '</select></div></div>';
  html += '<div class="card"><h3><span class="step-num">2</span>Задачи</h3>';
  CLIENT.tasks.forEach((t, idx) => { html += renderTaskCard(t, idx, avail, travelH); });
  html += '<button class="btn btn-outline" style="width:100%;" onclick="addTask()">+ Добавить задачу</button>';
  const h = calcHours();
  html += '<div class="info-box" style="background:var(--accent);color:#fff;margin-top:12px;"><b>Расчётное время: ' + h + ' ч. (+' + travelH + ' ч. на дорогу)</b></div></div>';
  html += '<div class="card"><h3><span class="step-num">3</span>Дата и время</h3><div class="field"><label>Дата</label><input type="date" value="' + CLIENT.date + '" onchange="handleDateChange(this.value)"></div>';
  const slots = getDaySlots(CLIENT.date, CLIENT.city); const neededHours = calcHours();
  html += '<div class="slots-grid">';
  for (let hh = 5; hh <= 23; hh++) html += renderSlotHtml(hh, slots, CLIENT.selectedHours, day, {mode: 'client'});
  html += '</div>';
  if (CLIENT.startHour !== null) {
    html += '<div class="info-box">Выбрано: <b>' + CLIENT.startHour + ':00 – ' + (CLIENT.startHour + neededHours) + ':00</b> (' + neededHours + ' ч.), затем 🚗 дорога ' + travelH + ' ч.</div>';
    const coef = coefficientFor(CLIENT.startHour, day);
    const dc = dateCoefficientFor(CLIENT.date);
    if (coef) html += '<div class="info-box" style="background:var(--yellow);color:var(--yellow-text);border-color:var(--yellow);"><b>⚠ В выбранное время действует наценка: ' + escapeHtml(coef.name) + ' ×' + coef.multiplier + '</b></div>';
    if (dc) html += '<div class="info-box" style="background:var(--yellow);color:var(--yellow-text);border-color:var(--yellow);"><b>⚠ На эту дату действует коэффициент: ' + escapeHtml(dc.name || 'сезонный') + ' ×' + dc.multiplier + '</b></div>';
  }
  html += '</div>';
  const calc = calcTotal();
  html += '<div class="card"><h3><span class="step-num">4</span>Контакты</h3>';
  html += '<div class="field"><label>Имя *</label><input type="text" value="' + escapeHtml(CLIENT.name) + '" onchange="handleNameChange(this.value)"></div>';
  html += '<div class="field"><label>Телефон *</label><input type="tel" value="' + escapeHtml(CLIENT.phone) + '" oninput="onPhoneInput(this)" placeholder="+7 (999) 000-00-00"></div>';
  html += '<div class="field"><label>Адрес *</label><input type="text" value="' + escapeHtml(CLIENT.address) + '" onchange="handleAddressChange(this.value)"></div>';
  if (s.show_address_comment) html += '<div class="field"><label>Комментарий к адресу</label><input type="text" value="' + escapeHtml(CLIENT.addressComment) + '" onchange="handleAddressComment(this.value)" placeholder="Код на калитке, как найти дом..."></div>';
  if (s.show_payment) {
    const opts = (s.payment_options || 'Наличные, Перевод').split(',').map(x => x.trim()).filter(Boolean);
    html += '<div class="field"><label>Способ оплаты</label><select onchange="handlePayment(this.value)"><option value="">— выберите —</option>';
    opts.forEach(o => { html += '<option value="' + escapeHtml(o) + '"' + (CLIENT.payment === o ? ' selected' : '') + '>' + escapeHtml(o) + '</option>'; });
    html += '</select></div>';
  }
  if (s.show_call_button && s.phone_for_call) html += '<div class="field"><a class="btn btn-outline" style="display:block;text-align:center;text-decoration:none;" href="tel:' + escapeHtml(s.phone_for_call) + '">📞 Позвонить</a></div>';
  html += '<div class="info-box">';
  CLIENT.tasks.forEach((t, idx) => { if (!t.serviceId) return; const v = getVariant(t.serviceId, t.variantId); const sv = getService(t.serviceId); html += '<div class="info-row"><span>Задача ' + (idx + 1) + '</span><span>' + (sv ? escapeHtml(sv.name) : '') + ' / ' + (v ? escapeHtml(v.name) : '') + '</span></div>'; });
  html += '<div class="info-row"><span>Время работы</span><span>' + calc.hours + ' ч. + ' + travelH + ' ч. дорога</span></div>';
  html += '<div class="info-row"><span>Базовая стоимость</span><span>' + Math.round(calc.base) + ' ₽</span></div>';
  if (calc.coef > 0) html += '<div class="info-row"><span>Наценка (' + (calc.coefInfo || 'коэффициент') + ')</span><span>+' + Math.round(calc.coef) + ' ₽</span></div>';
  if (calc.minApplied) html += '<div class="info-row"><span>Применена минимальная сумма: ' + DATA.min_order + ' ₽</span><span></span></div>';
  if (calc.fee > 0) html += '<div class="info-row"><span>Выезд в ' + escapeHtml(CLIENT.city) + '</span><span>+' + calc.fee + ' ₽</span></div>';
  html += '<div class="info-row total"><span>Итого</span><span>' + calc.total + ' ₽</span></div></div>';
  html += '<button class="btn" style="width:100%;margin-top:12px;" onclick="submitOrder()">' + (EDITING_ORDER ? 'Сохранить изменения' : 'Оформить заявку') + '</button>';
  if (EDITING_ORDER) html += '<button class="btn btn-outline" style="width:100%;margin-top:8px;" onclick="cancelEdit()">Отмена</button>';
  html += '</div>';
  html += renderReviewsBlock();
  document.getElementById('clientView').innerHTML = html;
  saveDraft();
}
function renderSuccessScreen() {
  const o = SUCCESS_ORDER; if (!o) return;
  const day = dayOfWeek(o.date);
  const dayNames = ['Воскресенье', 'Понедельник', 'Вторник', 'Среда', 'Четверг', 'Пятница', 'Суббота'];
  const s = DATA.settings || {};
  let html = '<div class="success-card"><div class="success-icon">✅</div>';
  html += '<h2>Заявка #' + o.number + ' принята!</h2>';
  html += '<div style="color:var(--text-muted);margin-bottom:14px;">Мы свяжемся с вами</div>';
  html += '<div class="success-details">';
  const tasks = o.tasks || [];
  tasks.forEach((t, i) => { html += '<div class="row-item"><span>Задача ' + (i + 1) + '</span><b>' + escapeHtml(t.service_name) + ' / ' + escapeHtml(t.variant_name) + '</b></div>'; });
  html += '<div class="row-item"><span>Село</span><b>' + escapeHtml(o.city) + '</b></div>';
  if (o.address) html += '<div class="row-item"><span>Адрес</span><b>' + escapeHtml(o.address) + '</b></div>';
  if (o.address_comment) html += '<div class="row-item"><span>Комментарий</span><b>' + escapeHtml(o.address_comment) + '</b></div>';
  if (o.payment) html += '<div class="row-item"><span>Оплата</span><b>' + escapeHtml(o.payment) + '</b></div>';
  html += '<div class="row-item"><span>Дата</span><b>' + fmtDate(o.date) + ' (' + dayNames[day] + ')</b></div>';
  html += '<div class="row-item"><span>Время</span><b id="succTime">' + o.start_hour + ':00 – ' + o.end_hour + ':00</b></div>';
  html += '<div class="row-item"><span>Дорога</span><b>+' + (o.travel_hours || 1) + ' ч.</b></div>';
  html += '<div class="row-item" style="border-top:1px solid var(--border);margin-top:8px;padding-top:10px;"><span>Итого</span><b style="color:var(--accent);font-size:17px;">' + o.total + ' ₽</b></div>';
  html += '</div>';
  html += '<div style="display:flex;gap:8px;margin-top:12px;">';
  html += '<button class="btn btn-outline" style="flex:1;" onclick="editOrder()">✏️ Изменить</button>';
  html += '<button class="btn btn-red" style="flex:1;" onclick="cancelOrder()">❌ Отменить заявку</button>';
  html += '</div>';
  if (o.status === 'done' || o.status === 'rejected') {
    html += '<button class="btn btn-outline" style="width:100%;margin-top:12px;" onclick="newOrder()">Оформить ещё один заказ</button>';
  } else {
    html += '<div style="text-align:center;color:var(--text-muted);font-size:13px;margin-top:12px;">Заявка активна. Дождитесь выполнения или отмены администратором.</div>';
  }
  if (s.show_call_button && s.phone_for_call) html += '<div class="field" style="margin-top:12px;"><a class="btn btn-outline" style="display:block;text-align:center;text-decoration:none;" href="tel:' + escapeHtml(s.phone_for_call) + '">📞 Позвонить</a></div>';
  if (o.status === 'done') {
    const already = (DATA.reviews || []).some(r => r.order_id === o.id);
    if (!already) {
      html += '<div class="chat-box" style="margin-top:12px;">';
      html += '<h3 style="font-size:14px;margin-bottom:8px;">⭐ Оцените работу</h3>';
      html += '<div style="font-size:30px;margin-bottom:8px;" id="revStars">';
      for (let st = 1; st <= 5; st++) html += '<span onclick="setReviewStar(' + st + ')" style="cursor:pointer;color:#9CA3AF;" data-star="' + st + '">★</span>';
      html += '</div>';
      html += '<div class="field"><textarea id="revText" placeholder="Комментарий (необязательно)" style="min-height:60px;"></textarea></div>';
      html += '<div class="field"><label>Фото (до 3, необязательно)</label><input type="file" id="revPhotoInput" accept="image/*" multiple onchange="handleRevPhotos(this.files)"><div class="thumbs-grid" id="revPhotos"></div></div>';
      html += '<button class="btn btn-sm" onclick="submitReview(' + o.id + ')">Отправить отзыв</button>';
      html += '</div>';
    } else {
      html += '<div class="info-box" style="margin-top:12px;">Спасибо за отзыв! ⭐</div>';
    }
  }
  html += '</div>';
  document.getElementById('clientView').innerHTML = html;
  startClientPoll();
}
function setReviewStar(n) { REVIEW_STAR = n; document.querySelectorAll('#revStars span').forEach(el => { const s = parseInt(el.getAttribute('data-star')); el.style.color = s <= n ? '#F59E0B' : '#9CA3AF'; }); }
async function handleRevPhotos(files) { for (const f of Array.from(files || [])) { if (REVIEW_PHOTOS.length >= 3) { alert('Максимум 3 фото'); break; } if (!f.type.startsWith('image/')) continue; try { REVIEW_PHOTOS.push(await compressImage(f, 1000, 0.7)); } catch (e) {} } const el = document.getElementById('revPhotos'); if (el) { el.innerHTML = ''; REVIEW_PHOTOS.forEach((p, i) => { el.innerHTML += '<div class="thumb"><img src="' + p + '"><button class="del" onclick="REVIEW_PHOTOS.splice(' + i + ',1);handleRevPhotos([])">×</button></div>'; }); } }
async function submitReview(orderId) { if (REVIEW_STAR < 1) { alert('Поставьте оценку'); return; } const text = (document.getElementById('revText') || {}).value || ''; const res = await fetch('/api/review', { method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({order_id: orderId, rating: REVIEW_STAR, text: text, photos: REVIEW_PHOTOS}) }); const j = await res.json(); if (j.error) { alert(j.error); return; } showBanner('✅ Спасибо за отзыв!', '#10B981'); REVIEW_STAR = 0; REVIEW_PHOTOS = []; await loadData(); renderSuccessScreen(); }
async function editOrder() {
  if (!SUCCESS_ORDER) return;
  const o = SUCCESS_ORDER;
  EDITING_ORDER = o;
  CLIENT.city = o.city; CLIENT.date = o.date; CLIENT.startHour = o.start_hour; CLIENT.selectedHours = [];
  CLIENT.name = o.name; CLIENT.phone = o.phone; CLIENT.address = o.address; CLIENT.addressComment = o.address_comment || ''; CLIENT.payment = o.payment || '';
  CLIENT.tasks = (o.tasks || []).map(t => ({ serviceId: t.service_id, variantId: t.variant_id, area: t.params?.area || 0, thickness: t.params?.thickness || 0, qty: t.params?.qty || 1, unknownVolume: t.unknown_volume || false, manualHours: t.hours || 1, taskDesc: t.task_desc || '', photos: t.photos || [] }));
  if (!CLIENT.tasks.length) CLIENT.tasks = [{ serviceId: '', variantId: '', area: 0, thickness: 0, qty: 1, unknownVolume: false, manualHours: 1, taskDesc: '', photos: [] }];
  SUCCESS_ORDER = null;
  renderClient();
}
function cancelEdit() { EDITING_ORDER = null; SUCCESS_ORDER = null; renderClient(); }
async function cancelOrder() { if (!SUCCESS_ORDER) return; if (!confirm('Отменить заявку?')) return; const res = await fetch('/api/order/' + SUCCESS_ORDER.id + '/cancel', { method: 'POST' }); const j = await res.json(); if (j.error) { alert(j.error); return; } showBanner('Заявка отменена', '#EF4444'); localStorage.removeItem('activeOrderId'); SUCCESS_ORDER = null; renderClient(); }
async function refreshClientStatus(silent) {
  if (!SUCCESS_ORDER) return;
  try {
    const res = await fetch('/api/order-status/' + SUCCESS_ORDER.id);
    if (!res.ok) return;
    const st = await res.json();
    const oldStart = SUCCESS_ORDER.start_hour; const oldEnd = SUCCESS_ORDER.end_hour;
    SUCCESS_ORDER.start_hour = st.start_hour; SUCCESS_ORDER.end_hour = st.end_hour;
    SUCCESS_ORDER.status = st.status;
    if ((st.start_hour !== oldStart || st.end_hour !== oldEnd) && !silent) { showBanner('⏰ Время изменено: ' + st.start_hour + ':00–' + st.end_hour + ':00', '#F59E0B'); beep(); sysNotify('Заявка #' + SUCCESS_ORDER.number, 'Время изменено'); }
    const tEl = document.getElementById('succTime'); if (tEl) tEl.textContent = st.start_hour + ':00 – ' + st.end_hour + ':00';
    if ((st.status === 'done' || st.status === 'rejected') && SUCCESS_ORDER.status !== st.status) {
      SUCCESS_ORDER.status = st.status;
      showBanner(st.status === 'done' ? '✅ Заявка выполнена' : '❌ Заявка отменена', st.status === 'done' ? '#10B981' : '#EF4444');
      beep(); sysNotify('Заявка #' + SUCCESS_ORDER.number, st.status === 'done' ? 'Выполнена' : 'Отменена');
      localStorage.removeItem('activeOrderId');
      renderSuccessScreen();
    }
    if ((DATA.settings || {}).show_reminder && st.start_hour !== null) {
      const now = new Date(); const today = todayStr();
      if (SUCCESS_ORDER.date === today) {
        const nowH = now.getHours();
        if (st.start_hour - nowH === 2 && !SUCCESS_ORDER._reminded) {
          SUCCESS_ORDER._reminded = true;
          showBanner('⏰ Напоминание: через 2 часа заявка #' + SUCCESS_ORDER.number, '#F59E0B');
          beep();
        }
      }
    }
  } catch (e) {}
}
function startClientPoll() { if (CLIENT_POLL) clearInterval(CLIENT_POLL); CLIENT_POLL = setInterval(() => { if (SUCCESS_ORDER && !IS_ADMIN) refreshClientStatus(false); }, 15000); }
function newOrder() { SUCCESS_ORDER = null; EDITING_ORDER = null; CLIENT.startHour = null; CLIENT.selectedHours = []; CLIENT.tasks = [{ serviceId: '', variantId: '', area: 0, thickness: 0, qty: 1, unknownVolume: false, manualHours: 1, taskDesc: '', photos: [] }]; if (CLIENT_POLL) { clearInterval(CLIENT_POLL); CLIENT_POLL = null; } renderClient(); }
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
    const v = getVariant(t.serviceId, t.variantId); const sv = getService(t.serviceId);
    let detailsText = v.name;
    if (isUnknownVolumeMode(t)) detailsText = 'Объём не указан (бронь ' + t.manualHours + ' ч.)';
    else if (v.unit === 'm3') detailsText = v.name + ' (' + t.area + 'м²/' + t.thickness + 'см)';
    else if (v.unit === 'm2') detailsText = v.name + ' (' + t.area + 'м²)';
    else if (v.unit === 'h') detailsText = v.name + (t.taskDesc ? ' (' + t.taskDesc + ')' : '') + ' — ' + t.manualHours + ' ч.';
    else detailsText = v.name + ' (' + t.qty + ' ед.)';
    return { service_id: t.serviceId, variant_id: t.variantId, service_name: sv.name, variant_name: v.name, params: {area: t.area, thickness: t.thickness, qty: t.qty}, volume: calcVolume(t), hours: calcTaskHours(t), task_desc: t.taskDesc || '', unknown_volume: isUnknownVolumeMode(t) || false, photos: t.photos.slice(), details: detailsText };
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
    address_comment: CLIENT.addressComment || '', payment: CLIENT.payment || '',
    task_desc: first.task_desc, unknown_volume: first.unknown_volume,
    photos: first.photos,
    status: tasksPayload.some(t => t.service_id === 'custom') ? 'pending' : 'confirmed',
    total: calc.total,
    details: tasksPayload.map((t, i) => (i+1) + ') ' + t.details).join('; '),
    tasks: tasksPayload, change_log: [], read_by_admin: false
  };
  try {
    const resp = await submitOrderApi(order);
    if (resp.error) { alert('Ошибка: ' + resp.error); await loadData(); renderClient(); return; }
    clearDraft();
    if (EDITING_ORDER) {
      showBanner('✅ Заявка изменена', '#10B981');
      const editId = EDITING_ORDER.id;
      EDITING_ORDER = null;
      await loadData();
      const res2 = await fetch('/api/order-status/' + editId);
      const st = await res2.json();
      SUCCESS_ORDER = { id: st.id, number: st.number, date: st.date, start_hour: st.start_hour, end_hour: st.end_hour, hours: st.hours, travel_hours: st.travel_hours, status: st.status, active: st.active, city: st.city, address: st.address, name: st.name, phone: st.phone, tasks: st.tasks || [], total: st.total, details: st.details, service_name: st.service_name, variant_name: st.variant_name };
      localStorage.setItem('activeOrderId', SUCCESS_ORDER.id);
      renderClient();
    } else {
      order.id = resp.id; order.number = resp.number;
      SUCCESS_ORDER = order;
      localStorage.setItem('activeOrderId', order.id);
      renderClient();
    }
  } catch (e) { alert('Ошибка сети: ' + e.message); }
}

// ===== Админка =====
function renderAdmin() {
  if (!DATA) return;
  if (!ADMIN.scheduleDate) ADMIN.scheduleDate = tomorrowStr();
  let html = '<h2 style="margin-bottom:14px;font-size:18px;">Админ-панель</h2>';
  html += '<div class="admin-tabs">';
  ['orders', 'schedule', 'city_schedule', 'services', 'chat', 'reviews', 'stats', 'settings'].forEach(t => {
    const labels = {orders: 'Заявки', schedule: 'Расписание', city_schedule: 'По сёлам', services: 'Услуги', chat: 'Чат', reviews: 'Отзывы', stats: 'Статистика', settings: 'Настройки'};
    html += '<button class="' + (ADMIN.tab === t ? 'active' : '') + '" onclick="switchAdminTab(\'' + t + '\')">' + labels[t] + '</button>';
  });
  html += '<button onclick="manualRefresh()" style="margin-left:auto;">🔄</button></div>';
  if (ADMIN.tab === 'orders') html += renderAdminOrders();
  else if (ADMIN.tab === 'schedule') html += renderAdminSchedule();
  else if (ADMIN.tab === 'city_schedule') html += renderAdminCitySchedule();
  else if (ADMIN.tab === 'services') html += renderAdminServices();
  else if (ADMIN.tab === 'chat') html += renderAdminChatsTab();
  else if (ADMIN.tab === 'reviews') html += renderAdminReviews();
  else if (ADMIN.tab === 'stats') html += renderAdminStats();
  else if (ADMIN.tab === 'settings') html += renderAdminSettings();
  document.getElementById('adminView').innerHTML = html;
  if (ADMIN.tab === 'chat') renderAdminChatsMsgs();
}
async function manualRefresh() { await loadData(); renderAdmin(); }
function startAdminPoll() {
  if (ADMIN.pollTimer) clearInterval(ADMIN.pollTimer);
  ADMIN.pollTimer = setInterval(async () => {
    if (!IS_ADMIN) return;
    try {
      const oldIds = new Set((DATA.orders || []).map(o => o.id));
      const oldReads = {}; (DATA.orders || []).forEach(o => oldReads[o.id] = o.read_by_admin);
      const oldChats = JSON.parse(JSON.stringify(DATA.chats || {}));
      await loadData();
      const newOrders = (DATA.orders || []).filter(o => !oldIds.has(o.id));
      if (newOrders.length) { newOrders.forEach(o => { beep(); showBanner('🆕 Новая заявка #' + o.number + ' — ' + (o.city || ''), '#10B981'); sysNotify('Новая заявка #' + o.number, (o.city || '') + ' / ' + (o.service_name || '')); }); renderAdmin(); }
      else {
        let needRender = false;
        (DATA.orders || []).forEach(o => { if (oldReads[o.id] === true && o.read_by_admin === false) { needRender = true; beep(); showBanner('✏️ Заявка #' + o.number + ' изменена клиентом', '#F59E0B'); sysNotify('Заявка #' + o.number, 'Изменена клиентом'); } });
        Object.keys(DATA.chats || {}).forEach(cid => {
          const oldC = oldChats[cid]; const newC = DATA.chats[cid];
          const oldLen = oldC ? (oldC.messages || []).length : 0;
          const newLen = (newC.messages || []).length;
          if (newLen > oldLen && (newC.messages[newLen - 1] || {}).sender === 'client') { needRender = true; beep(); showBanner('💬 Новое сообщение в чате', '#3B82F6'); sysNotify('Новое сообщение', newC.messages[newLen - 1].text); }
        });
        if (needRender) renderAdmin();
      }
    } catch (e) {}
  }, 10000);
}
function switchAdminTab(t) { ADMIN.tab = t; renderAdmin(); }
function statusBadge(status) { if (status === 'pending') return '<span class="status-badge status-pending">На проверке</span>'; if (status === 'confirmed') return '<span class="status-badge status-confirmed">Подтверждена</span>'; if (status === 'rejected') return '<span class="status-badge status-rejected">Отменена</span>'; if (status === 'done') return '<span class="status-badge status-done">Выполнена</span>'; return ''; }
function renderAdminOrders() {
  let html = '';
  const now = new Date();
  const monthOrders = (DATA.orders || []).filter(o => { if (!o.created) return false; const d = new Date(o.created); return d.getMonth() === now.getMonth() && d.getFullYear() === now.getFullYear(); });
  const monthSum = monthOrders.reduce((s, o) => s + (parseFloat(o.total) || 0), 0);
  html += '<div class="stat-grid"><div class="stat-box"><div class="num">' + monthOrders.length + '</div><div class="lbl">Заявок за месяц</div></div><div class="stat-box"><div class="num">' + Math.round(monthSum) + ' ₽</div><div class="lbl">Сумма за месяц</div></div></div>';
  html += '<div class="card"><h4>Калькулятор</h4><div class="field"><label>Сумма (₽)</label><input type="number" id="calcAmount" value="0" oninput="document.getElementById(\'calcTotal\').textContent=(parseFloat(this.value)||0).toFixed(0)+\' ₽\'"></div><div class="info-row total"><span>Итого</span><span id="calcTotal">0 ₽</span></div></div>';
  html += '<div class="search-bar"><input type="text" placeholder="🔍 Поиск: имя, телефон, село, номер..." value="' + escapeHtml(ADMIN.search) + '" oninput="ADMIN.search=this.value;renderAdmin()"></div>';
  html += '<div class="filter-row">';
  [['all', 'Все'], ['confirmed', 'Подтверждённые'], ['pending', 'На проверке'], ['done', 'Выполненные'], ['rejected', 'Отменённые']].forEach(([val, lbl]) => {
    html += '<button class="' + (ADMIN.filterStatus === val ? 'active' : '') + '" onclick="ADMIN.filterStatus=\'' + val + '\';renderAdmin()">' + lbl + '</button>';
  });
  html += '</div>';
  let orders = [...DATA.orders].sort((a, b) => b.id - a.id);
  if (ADMIN.filterStatus !== 'all') orders = orders.filter(o => (o.status || 'confirmed') === ADMIN.filterStatus);
  if (ADMIN.search) { const q = ADMIN.search.toLowerCase(); orders = orders.filter(o => ((o.name || '') + ' ' + (o.phone || '') + ' ' + (o.city || '') + ' ' + (o.number || '') + ' ' + (o.address || '')).toLowerCase().includes(q)); }
  if (!orders.length) return html + '<div class="card">Заявок не найдено</div>';
  orders.forEach(o => {
    const st = o.status || 'confirmed';
    const unread = o.read_by_admin === false;
    let changesHtml = '';
    if (o.change_log && o.change_log.length) { changesHtml = '<div style="margin-top:6px;">'; o.change_log.forEach(c => { changesHtml += '<div class="change-item">⚠ ' + escapeHtml(c.text) + ' <span style="opacity:0.7;font-size:11px;">(' + (c.by === 'client' ? 'клиент' : 'админ') + ')</span></div>'; }); changesHtml += '</div>'; }
    const tasks = o.tasks || [];
    let tasksHtml = '';
    if (tasks.length > 1) { tasksHtml = '<div style="margin:6px 0;">'; tasks.forEach((t, i) => { tasksHtml += '<div class="order-line">' + (i+1) + ') ' + escapeHtml(t.service_name) + ' — ' + escapeHtml(t.details) + '</div>'; }); tasksHtml += '</div>'; }
    let photosHtml = ''; let allPhotos = [];
    if (tasks.length) tasks.forEach(t => { if (t.photos) allPhotos.push(...t.photos); }); else if (o.photos) allPhotos = o.photos;
    if (allPhotos.length) { photosHtml = '<div class="admin-photos">'; allPhotos.forEach(p => { photosHtml += '<div class="thumb"><img src="' + p + '" onclick="openLightbox(this.src)"></div>'; }); photosHtml += '</div>'; }
    let actionsHtml = '<div class="order-actions">';
    if (st === 'pending') { actionsHtml += '<button class="btn btn-green btn-sm" onclick="confirmOrder(' + o.id + ')">✓ Подтвердить</button><button class="btn btn-red btn-sm" onclick="rejectOrder(' + o.id + ')">Отклонить</button>'; }
    else if (st === 'confirmed') { actionsHtml += '<button class="btn btn-green btn-sm" onclick="markDone(' + o.id + ')">✓ Выполнено</button><button class="btn btn-sm" onclick="openMoveOrder(' + o.id + ')">Перенести</button><button class="btn btn-red btn-sm" onclick="rejectOrder(' + o.id + ')">Отменить</button>'; }
    else { actionsHtml += '<button class="btn btn-red btn-sm" onclick="rejectOrder(' + o.id + ')">Удалить</button>'; }
    actionsHtml += '</div>';
    const travelH = o.travel_hours || 1;
    html += '<div class="order-card">';
    html += '<div class="order-head"><div class="order-num">#' + o.number + ' ' + statusBadge(st) + (unread ? '<span style="background:#EF4444;color:#fff;font-size:10px;padding:2px 6px;border-radius:6px;margin-left:6px;">НОВОЕ</span>' : '') + '</div><div class="order-date">' + fmtDate(o.date) + ' | ' + o.start_hour + ':00–' + o.end_hour + ':00 (' + o.hours + ' ч.) + 🚗 ' + travelH + ' ч.</div></div>';
    html += '<div class="order-line"><b>' + escapeHtml(o.city) + ' | ' + escapeHtml(o.service_name) + '</b></div>';
    html += '<div class="order-line">' + escapeHtml(o.details) + '</div>';
    html += tasksHtml + changesHtml + photosHtml;
    html += '<div class="order-line" style="margin-top:8px;">Клиент: <b>' + escapeHtml(o.name) + '</b></div>';
    html += '<div class="order-line">Телефон: <b>' + escapeHtml(o.phone) + '</b></div>';
    html += '<div class="order-line">Адрес: <span style="color:var(--accent);">' + escapeHtml(o.address || '—') + '</span></div>';
    if (o.address_comment) html += '<div class="order-line">Комментарий: ' + escapeHtml(o.address_comment) + '</div>';
    if (o.payment) html += '<div class="order-line">Оплата: ' + escapeHtml(o.payment) + '</div>';
    html += actionsHtml;
    if (unread) html += '<div style="margin-top:8px;"><button class="read-btn" onclick="markRead(' + o.id + ')">✓ Прочитано</button></div>';
    html += '</div>';
  });
  return html;
}
function renderAdminCitySchedule() {
  const cs = DATA.city_schedule || {};
  let html = '<div class="card"><h4>Расписание по сёлам</h4>';
  html += '<div style="font-size:13px;color:var(--text-muted);margin-bottom:10px;">Отметьте часы, когда вы работаете <b>в этом селе</b>. Клиенты этого села смогут выбрать только эти часы. Для клиентов других сёл эти часы будут закрыты. Если у села ничего не отмечено — при включённом ограничении все часы для него закрыты.</div>';
  html += '<label class="toggle-label"><input type="checkbox"' + ((DATA.settings || {}).city_schedule_enabled ? ' checked' : '') + ' onchange="DATA.settings.city_schedule_enabled=this.checked;saveData()"><span>Включить ограничение по сёлам</span></label>';
  html += '<div class="field"><label>Село</label><select onchange="ADMIN.citySchedCity=this.value;renderAdmin()">';
  DATA.cities.forEach(c => { html += '<option value="' + escapeHtml(c.name) + '"' + (c.name === ADMIN.citySchedCity ? ' selected' : '') + '>' + escapeHtml(c.name) + '</option>'; });
  html += '</select></div>';
  html += '<div class="day-picker">';
  const dayNames = ['Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Вс'];
  const dayOrder = [1, 2, 3, 4, 5, 6, 0];
  dayOrder.forEach((dn, idx) => {
    html += '<button class="' + (ADMIN.citySchedDay === dn ? 'active' : '') + '" onclick="ADMIN.citySchedDay=' + dn + ';renderAdmin()">' + dayNames[idx] + '</button>';
  });
  html += '</div><div class="slots-grid">';
  const key = ADMIN.citySchedCity || (DATA.cities[0]?.name || '');
  const cityDays = cs[key] || {};
  const hours = cityDays['d' + ADMIN.citySchedDay] || [];
  for (let h = 5; h <= 23; h++) {
    const active = hours.includes(h);
    html += '<div class="slot ' + (active ? 'selected' : '') + '" onclick="toggleCitySchedule(\'' + escapeHtml(key) + '\',' + ADMIN.citySchedDay + ',' + h + ')">' + h + ':00</div>';
  }
  html += '</div></div>';
  return html;
}
async function toggleCitySchedule(cityName, day, hour) {
  if (!DATA.city_schedule) DATA.city_schedule = {};
  if (!DATA.city_schedule[cityName]) DATA.city_schedule[cityName] = {};
  const k = 'd' + day;
  if (!DATA.city_schedule[cityName][k]) DATA.city_schedule[cityName][k] = [];
  const arr = DATA.city_schedule[cityName][k];
  const idx = arr.indexOf(hour);
  if (idx >= 0) arr.splice(idx, 1); else arr.push(hour);
  await saveData(); renderAdmin();
}
function renderAdminStats() {
  if (!ADMIN.stats) { fetch('/api/stats', {headers: {'X-Admin-Token': ADMIN_TOKEN}}).then(r => r.json()).then(s => { ADMIN.stats = s; renderAdmin(); }); return '<div class="card">Загрузка...</div>'; }
  const s = ADMIN.stats;
  let html = '<div class="stat-grid"><div class="stat-box"><div class="num">' + s.total_orders + '</div><div class="lbl">Всего заявок</div></div><div class="stat-box"><div class="num">' + s.total_sum + ' ₽</div><div class="lbl">Общая сумма</div></div><div class="stat-box"><div class="num">' + s.avg_rating + ' ⭐</div><div class="lbl">Средний рейтинг</div></div><div class="stat-box"><div class="num">' + s.reviews_count + '</div><div class="lbl">Отзывов</div></div></div>';
  html += '<div class="card"><h4>По сёлам</h4>';
  Object.keys(s.by_city || {}).forEach(c => { html += '<div class="info-row"><span>' + escapeHtml(c) + '</span><span>' + s.by_city[c] + '</span></div>'; });
  html += '</div>';
  html += '<div class="card"><h4>По часам (популярность)</h4>';
  const hours = Object.keys(s.by_hour || {}).sort((a,b) => a - b);
  hours.forEach(h => { html += '<div class="info-row"><span>' + h + ':00</span><span>' + s.by_hour[h] + '</span></div>'; });
  html += '</div>';
  return html;
}
function renderAdminReviews() {
  const revs = [...(DATA.reviews || [])].sort((a, b) => (b.created || '').localeCompare(a.created || ''));
  let html = '<div class="card"><h4>Отзывы</h4>';
  if (!revs.length) return html + '<div class="order-line">Отзывов пока нет</div></div>';
  revs.forEach(r => {
    html += '<div class="order-card" style="margin-top:10px;">';
    html += '<div class="order-head"><div class="order-num">' + '★'.repeat(r.rating) + '☆'.repeat(5 - r.rating) + '</div>';
    html += '<div class="order-date">' + (r.name || '') + ' | ' + (r.city || '') + ' | заявка #' + (r.order_number || '') + '</div></div>';
    if (r.text) html += '<div class="order-line">' + escapeHtml(r.text) + '</div>';
    if (r.photos && r.photos.length) { html += '<div class="admin-photos">'; r.photos.forEach(p => { html += '<div class="thumb"><img src="' + p + '" onclick="openLightbox(this.src)"></div>'; }); html += '</div>'; }
    html += '<div class="order-actions"><button class="btn btn-red btn-sm" onclick="deleteReview(' + r.id + ')">Удалить</button></div>';
    html += '</div>';
  });
  html += '</div>';
  return html;
}
async function deleteReview(id) { if (!confirm('Удалить отзыв?')) return; await fetch('/api/review/' + id, {method: 'DELETE', headers: {'X-Admin-Token': ADMIN_TOKEN}}); await loadData(); renderAdmin(); }
async function markRead(id) { await fetch('/api/order/' + id + '/read', { method: 'POST', headers: {'X-Admin-Token': ADMIN_TOKEN} }); await loadData(); renderAdmin(); }
async function confirmOrder(id) { const o = DATA.orders.find(x => x.id === id); if (!o) return; o.status = 'confirmed'; await saveData(); renderAdmin(); }
async function markDone(id) { const o = DATA.orders.find(x => x.id === id); if (!o) return; o.status = 'done'; o.active = false; o.updated_at = new Date().toISOString(); await saveData(); renderAdmin(); }
async function rejectOrder(id) { if (!confirm('Удалить заявку?')) return; DATA.orders = DATA.orders.filter(o => o.id !== id); await saveData(); renderAdmin(); }
function renderAdminSchedule() {
  let html = '<div class="card"><label>Дата</label><input type="date" value="' + ADMIN.scheduleDate + '" onchange="ADMIN.scheduleDate=this.value;renderAdmin()"></div>';
  html += '<div class="card" style="background:var(--yellow);color:var(--yellow-text);font-size:13px;">ℹ️ 🚗 Жёлтые плитки — время на дорогу. На плитках указано село.</div>';
  const day = dayOfWeek(ADMIN.scheduleDate); const slots = getDaySlots(ADMIN.scheduleDate);
  html += '<div class="card"><div class="city-head"><h4>Расписание на ' + fmtDate(ADMIN.scheduleDate) + '</h4>';
  html += '<button class="btn btn-sm" onclick="openAll()">Открыть</button><button class="btn btn-red btn-sm" onclick="closeAll()">Закрыть</button></div><div class="slots-grid">';
  for (let h = 5; h <= 23; h++) html += renderSlotHtml(h, slots, [], day, {mode: 'admin'});
  html += '</div></div>';
  return html;
}
async function toggleSlot(hour) { const dateKey = ADMIN.scheduleDate; if (!DATA.schedule) DATA.schedule = {}; if (!DATA.schedule[dateKey]) DATA.schedule[dateKey] = {}; const cur = DATA.schedule[dateKey][hour]; if (cur === 'closed') { delete DATA.schedule[dateKey][hour]; delete DATA.schedule[dateKey][hour + '_status']; } else DATA.schedule[dateKey][hour] = 'closed'; await saveData(); renderAdmin(); }
async function openAll() { if (!DATA.schedule) DATA.schedule = {}; DATA.schedule[ADMIN.scheduleDate] = {}; await saveData(); renderAdmin(); }
async function closeAll() { if (!DATA.schedule) DATA.schedule = {}; DATA.schedule[ADMIN.scheduleDate] = {}; for (let h = 5; h <= 23; h++) DATA.schedule[ADMIN.scheduleDate][h] = 'closed'; await saveData(); renderAdmin(); }
function openSlotStatusMenu(hour) { const statuses = DATA.slot_statuses || []; let html = '<div class="modal-bg" onclick="closeModal(event)"><div class="modal" onclick="event.stopPropagation()"><h3>Слот ' + hour + ':00</h3>'; statuses.forEach(s => { html += '<button class="btn btn-outline" style="text-align:left;margin-bottom:6px;" onclick="applySlotStatus(' + hour + ', \'' + s.id + '\')">' + escapeHtml(s.label) + '</button>'; }); html += '<button class="btn btn-gray" style="width:100%;margin-bottom:8px;" onclick="removeSlotStatus(' + hour + ')">Открыть</button><button class="btn btn-outline" style="width:100%;" onclick="closeModal()">Отмена</button></div></div>'; document.getElementById('modalRoot').innerHTML = html; }
async function applySlotStatus(hour, statusId) { if (!DATA.schedule) DATA.schedule = {}; if (!DATA.schedule[ADMIN.scheduleDate]) DATA.schedule[ADMIN.scheduleDate] = {}; DATA.schedule[ADMIN.scheduleDate][hour] = 'closed'; DATA.schedule[ADMIN.scheduleDate][hour + '_status'] = statusId; await saveData(); closeModal(); renderAdmin(); }
async function removeSlotStatus(hour) { if (DATA.schedule && DATA.schedule[ADMIN.scheduleDate]) { delete DATA.schedule[ADMIN.scheduleDate][hour]; delete DATA.schedule[ADMIN.scheduleDate][hour + '_status']; } await saveData(); closeModal(); renderAdmin(); }
function closeModal(e) { if (e && e.target !== e.currentTarget) return; document.getElementById('modalRoot').innerHTML = ''; }
function openMoveOrder(orderId) { const o = DATA.orders.find(x => x.id === orderId); if (!o) return; MOVE_ORDER = {orderId: orderId, date: o.date, city: o.city, startHour: o.start_hour}; renderMoveModal(); }
function renderMoveModal() {
  if (!MOVE_ORDER) return;
  const o = DATA.orders.find(x => x.id === MOVE_ORDER.orderId); if (!o) { closeModal(); return; }
  const slots = getDaySlots(MOVE_ORDER.date); const day = dayOfWeek(MOVE_ORDER.date);
  const needed = o.hours; const travel = getTravelHours(MOVE_ORDER.city);
  let html = '<div class="modal-bg" onclick="closeModal(event)"><div class="modal" onclick="event.stopPropagation()"><h3>Перенос заявки #' + o.number + '</h3>';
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
  html += '<div style="display:flex;gap:8px;margin-top:12px;"><button class="btn" style="flex:1;" onclick="saveMove()"' + (MOVE_ORDER.startHour === null ? ' disabled' : '') + '>Сохранить</button><button class="btn btn-outline" style="flex:1;" onclick="closeModal()">Отмена</button></div></div></div>';
  document.getElementById('modalRoot').innerHTML = html;
}
function findContiguousFreeExcluding(slots, start, n, excludeOrderId) { if (start < 5 || start + n - 1 > 23) return false; for (let i = 0; i < n; i++) { const st = slots[start + i]; if ((st.type === 'busy' || st.type === 'travel') && st.order.id === excludeOrderId) continue; if (st.type !== 'free') return false; } return true; }
async function saveMove() { if (!MOVE_ORDER || MOVE_ORDER.startHour === null) return; const o = DATA.orders.find(x => x.id === MOVE_ORDER.orderId); if (!o) return; o.date = MOVE_ORDER.date; o.city = MOVE_ORDER.city; o.start_hour = MOVE_ORDER.startHour; o.end_hour = MOVE_ORDER.startHour + o.hours; o.travel_hours = getTravelHours(MOVE_ORDER.city); o.travel_end = Math.min(o.end_hour + o.travel_hours, 23); o.updated_at = new Date().toISOString(); await saveData(); MOVE_ORDER = null; closeModal(); renderAdmin(); }
function renderAdminChatsTab() {
  let html = '<div class="card"><h4>Чаты с клиентами</h4>';
  const chats = DATA.chats || {};
  const list = Object.values(chats).sort((a, b) => (b.updated_at || '').localeCompare(a.updated_at || ''));
  if (!list.length) return html + '<div class="order-line">Пока нет сообщений</div></div>';
  list.forEach(c => {
    const unread = c.read_by_admin === false;
    const clientOrders = (DATA.orders || []).filter(o => o.active && o.phone === c.phone);
    const order = clientOrders[0];
    html += '<div class="order-card" style="margin-top:10px;">';
    html += '<div style="display:flex;justify-content:space-between;align-items:center;gap:8px;"><b>' + escapeHtml(c.name || 'Клиент') + '</b>' + (unread ? '<span style="background:#EF4444;color:#fff;font-size:10px;padding:2px 6px;border-radius:6px;">НОВОЕ</span>' : '') + '</div>';
    html += '<div class="order-line" style="font-size:12px;color:var(--text-muted);">Тел: ' + escapeHtml(c.phone || '—') + '</div>';
    if (order) html += '<div class="change-item">📋 Заявка #' + order.number + ': ' + fmtDate(order.date) + ' ' + order.start_hour + ':00–' + order.end_hour + ':00 (' + order.status + ')</div>';
    html += '<div class="chat-box"><div class="chat-msgs" id="chatMsgs_' + c.client_id + '"></div>';
    html += '<div class="chat-input-row"><input type="text" id="chatInput_' + c.client_id + '" placeholder="Ответить..."><button class="btn btn-sm" onclick="sendAdminSupportMsg(\'' + c.client_id + '\')">Отправить</button></div></div>';
    html += '</div>';
  });
  html += '</div>';
  return html;
}
function renderAdminChatsMsgs() {
  const chats = DATA.chats || {};
  Object.values(chats).forEach(c => {
    const el = document.getElementById('chatMsgs_' + c.client_id); if (!el) return;
    el.innerHTML = '';
    (c.messages || []).forEach(m => { const d = document.createElement('div'); d.className = 'chat-msg ' + (m.sender === 'admin' ? 'admin' : 'client'); d.innerHTML = '<span class="who">' + (m.sender === 'admin' ? 'Вы' : 'Клиент') + '</span>' + escapeHtml(m.text); el.appendChild(d); });
    el.scrollTop = el.scrollHeight;
  });
}
async function sendAdminSupportMsg(clientId) { const inp = document.getElementById('chatInput_' + clientId); if (!inp) return; const text = inp.value.trim(); if (!text) return; inp.value = ''; await fetch('/api/support/send', { method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({client_id: clientId, text: text, sender: 'admin'}) }); await loadData(); renderAdmin(); }
function renderAdminServices() {
  let html = '<div class="card"><h4>Новая услуга</h4><div class="row"><input type="text" id="newServiceName" placeholder="Название"><button class="btn" onclick="addService()">+</button></div></div>';
  DATA.services.forEach((s, si) => {
    html += '<div class="service-card"><div class="service-head"><h4>' + (s.icon || '🔧') + ' ' + escapeHtml(s.name) + '</h4><button class="btn btn-red btn-sm" onclick="deleteService(' + si + ')">Удалить</button></div>';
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
async function addService() { const el = document.getElementById('newServiceName'); const name = (el ? el.value : '').trim(); if (!name) return; DATA.services.push({ id: 's' + Date.now(), name: name, icon: '🔧', variants: [{id: 'v' + Date.now(), name: 'Базовый', unit: 'h', price: 500, norm: 8}] }); await saveData(); renderAdmin(); }
async function deleteService(si) { if (!confirm('Удалить услугу?')) return; const id = DATA.services[si].id; DATA.services.splice(si, 1); DATA.cities.forEach(c => { if (c.service_ids) c.service_ids = c.service_ids.filter(x => x !== id); }); await saveData(); renderAdmin(); }
async function updateVariant(si, vi, field, value) { DATA.services[si].variants[vi][field] = value; await saveData(); renderAdmin(); }
async function addVariant(si) { DATA.services[si].variants.push({id: 'v' + Date.now(), name: 'Новый', unit: 'h', price: 500, norm: 8}); await saveData(); renderAdmin(); }
async function deleteVariant(si, vi) { if (DATA.services[si].variants.length <= 1) return; DATA.services[si].variants.splice(vi, 1); await saveData(); renderAdmin(); }
function renderAdminSettings() {
  const s = DATA.settings || {};
  let html = '';
  html += '<div class="card"><h4>Резервная копия настроек</h4>';
  html += '<div style="font-size:12px;color:var(--text-muted);margin-bottom:10px;">Выгрузите настройки (услуги, города, коэффициенты, статусы, график) в JSON — на случай сброса. Загрузить можно обратно тем же файлом.</div>';
  html += '<div style="display:flex;gap:8px;flex-wrap:wrap;">';
  html += '<button class="btn btn-sm" onclick="exportSettings()">⬇️ Выгрузить настройки</button>';
  html += '<label class="btn btn-sm btn-outline" style="display:inline-flex;align-items:center;gap:6px;cursor:pointer;margin:0;">⬆️ Загрузить настройки<input type="file" accept="application/json" style="display:none;" onchange="importSettings(this.files[0]); this.value=\'\';"></label>';
  html += '</div></div>';
  html += '<div class="card"><h4>Минимальная сумма</h4><div class="field"><input type="number" value="' + DATA.min_order + '" onchange="DATA.min_order=parseFloat(this.value)||0;saveData()"></div></div>';
  html += '<div class="card"><h4>Города, выезд и часы дороги</h4>';
  html += '<div class="row" style="margin-bottom:10px;"><input type="text" id="newCityName" placeholder="Название"><input type="number" id="newCityFee" placeholder="Выезд ₽" value="0" style="max-width:100px;flex:0 0 100px;"><button class="btn" onclick="addCity()">+</button></div>';
  DATA.cities.forEach((c, i) => {
    html += '<div class="city-chip"><span class="city-name">' + escapeHtml(c.name) + '</span>';
    html += '<input type="number" class="fee-input" value="' + c.fee + '" onchange="DATA.cities[' + i + '].fee=parseFloat(this.value)||0;saveData()"><span class="fee-suffix">₽</span>';
    html += '<input type="number" class="fee-input" value="' + (c.travel_hours || 1) + '" min="1" onchange="DATA.cities[' + i + '].travel_hours=Math.max(1,parseInt(this.value)||1);saveData()"><span class="fee-suffix">ч.🚗</span>';
    html += '<button class="svc-btn" onclick="openCityServicesModal(' + i + ')">🛠</button>';
    html += '<button onclick="DATA.cities.splice(' + i + ',1);saveData();renderAdmin()">×</button></div>';
  });
  html += '</div>';
  html += '<div class="card"><h4>Функции у клиента</h4>';
  const features = [
    ['show_reviews', 'Показывать отзывы'],
    ['show_address_comment', 'Комментарий к адресу'],
    ['show_payment', 'Способ оплаты'],
    ['show_call_button', 'Кнопка «Позвонить»'],
    ['show_reminder', 'Напоминание за 2 часа'],
    ['autosave_service', 'Автосохранение последней услуги']
  ];
  features.forEach(([key, label]) => {
    html += '<label class="toggle-label"><input type="checkbox"' + (s[key] ? ' checked' : '') + ' onchange="DATA.settings.' + key + '=this.checked;saveData()"><span>' + label + '</span></label>';
  });
  html += '<div class="field"><label>Телефон для звонка</label><input type="text" value="' + escapeHtml(s.phone_for_call || '') + '" onchange="DATA.settings.phone_for_call=this.value;saveData()"></div>';
  html += '<div class="field"><label>Способы оплаты (через запятую)</label><input type="text" value="' + escapeHtml(s.payment_options || '') + '" onchange="DATA.settings.payment_options=this.value;saveData()"></div>';
  html += '</div>';
  html += '<div class="card"><h4>Статусы слотов (подписи для клиента)</h4>';
  (DATA.slot_statuses || []).forEach((st, si) => {
    html += '<div class="city-chip"><input type="text" value="' + escapeHtml(st.label) + '" onchange="DATA.slot_statuses[' + si + '].label=this.value;saveData();renderAdmin()" style="flex:1;">';
    html += '<select onchange="DATA.slot_statuses[' + si + '].color=this.value;saveData();renderAdmin()">';
    ['red','gray','blue','orange'].forEach(col => { html += '<option value="' + col + '"' + (st.color === col ? ' selected' : '') + '>' + col + '</option>'; });
    html += '</select>';
    html += '<button onclick="DATA.slot_statuses.splice(' + si + ',1);saveData();renderAdmin()">×</button></div>';
  });
  html += '<button class="btn btn-sm" onclick="addStatus()">+ Добавить статус</button>';
  html += '</div>';
  html += '<div class="card"><h4>Постоянный график (по дням недели)</h4>';
  html += '<div class="day-picker">';
  const dayNames = ['Пн','Вт','Ср','Чт','Пт','Сб','Вс'];
  const dayOrder = [1,2,3,4,5,6,0];
  dayOrder.forEach((dn, idx) => {
    html += '<button class="' + (ADMIN.weeklyDay === dn ? 'active' : '') + '" onclick="ADMIN.weeklyDay=' + dn + ';renderAdmin()">' + dayNames[idx] + '</button>';
  });
  html += '</div><div class="slots-grid">';
  const wkKey = 'd' + ADMIN.weeklyDay;
  const wk = DATA.weekly_schedule[wkKey] || {};
  for (let h = 5; h <= 23; h++) {
    const cur = wk[h];
    const st = cur ? (DATA.slot_statuses || []).find(x => x.id === cur) : null;
    let cls = 'slot';
    if (cur) { cls += ' closed'; if (st) cls += ' slot-closed-' + (st.color || 'red'); }
    html += '<div class="' + cls + '" onclick="toggleWeeklyHour(' + h + ')">' + h + ':00' + (st ? '<div class="sub">' + escapeHtml(st.label) + '</div>' : '') + '</div>';
  }
  html += '</div><button class="btn btn-sm" style="margin-top:8px;" onclick="clearWeeklyDay()">Очистить день</button></div>';
  html += '<div class="card"><h4>Дата-коэффициенты (сезонные)</h4>';
  (DATA.date_coefficients || []).forEach((c, ci) => {
    html += '<div class="city-chip"><span class="city-name">' + escapeHtml(c.name || '') + '</span>';
    html += '<input type="date" value="' + (c.from || '') + '" onchange="DATA.date_coefficients[' + ci + '].from=this.value;saveData()">';
    html += '<input type="date" value="' + (c.to || '') + '" onchange="DATA.date_coefficients[' + ci + '].to=this.value;saveData()">';
    html += '<input type="number" step="0.1" value="' + (c.multiplier || 1) + '" onchange="DATA.date_coefficients[' + ci + '].multiplier=parseFloat(this.value)||1;saveData()">';
    html += '<button onclick="DATA.date_coefficients.splice(' + ci + ',1);saveData();renderAdmin()">×</button></div>';
  });
  html += '<button class="btn btn-sm" onclick="addDateCoef()">+ Добавить</button>';
  html += '</div>';
  return html;
}
async function addStatus() { if (!DATA.slot_statuses) DATA.slot_statuses = []; DATA.slot_statuses.push({id: 'st_' + Date.now(), label: 'Новый статус', color: 'red'}); await saveData(); renderAdmin(); }
async function toggleWeeklyHour(h) {
  const wkKey = 'd' + ADMIN.weeklyDay;
  if (!DATA.weekly_schedule) DATA.weekly_schedule = {};
  if (!DATA.weekly_schedule[wkKey]) DATA.weekly_schedule[wkKey] = {};
  const cur = DATA.weekly_schedule[wkKey][h];
  if (cur) delete DATA.weekly_schedule[wkKey][h];
  else { const def = (DATA.slot_statuses || [])[0]; DATA.weekly_schedule[wkKey][h] = def ? def.id : 'closed'; }
  await saveData(); renderAdmin();
}
async function clearWeeklyDay() {
  const wkKey = 'd' + ADMIN.weeklyDay;
  if (!DATA.weekly_schedule) DATA.weekly_schedule = {};
  DATA.weekly_schedule[wkKey] = {};
  await saveData(); renderAdmin();
}
function addDateCoef() { if (!DATA.date_coefficients) DATA.date_coefficients = []; DATA.date_coefficients.push({id: 'dc' + Date.now(), name: 'Праздники', from: todayStr(), to: todayStr(), multiplier: 1.3}); saveData(); renderAdmin(); }
function openCityServicesModal(ci) {
  const city = DATA.cities[ci]; if (!city) return;
  const selected = new Set(city.service_ids || []);
  let html = '<div class="modal-bg" onclick="closeModal(event)"><div class="modal" onclick="event.stopPropagation()"><h3>Услуги для «' + escapeHtml(city.name) + '»</h3>';
  html += '<div style="font-size:12px;color:var(--text-muted);margin-bottom:8px;">Если ничего не выбрано — доступны все услуги.</div><div style="display:flex;flex-direction:column;gap:6px;margin-bottom:12px;">';
  DATA.services.forEach(s => { const checked = selected.has(s.id); html += '<label class="toggle-label" style="margin-bottom:0;"><input type="checkbox"' + (checked ? ' checked' : '') + ' onchange="toggleCityService(' + ci + ', \'' + s.id + '\', this.checked)"><span>' + (s.icon || '🔧') + ' ' + escapeHtml(s.name) + '</span></label>'; });
  html += '</div><button class="btn" style="width:100%;" onclick="closeModal()">Готово</button></div></div>';
  document.getElementById('modalRoot').innerHTML = html;
}
async function toggleCityService(ci, serviceId, checked) { const city = DATA.cities[ci]; if (!city) return; if (!city.service_ids) city.service_ids = []; const idx = city.service_ids.indexOf(serviceId); if (checked && idx < 0) city.service_ids.push(serviceId); if (!checked && idx >= 0) city.service_ids.splice(idx, 1); await saveData(); openCityServicesModal(ci); }
async function addCity() { const nameEl = document.getElementById('newCityName'); const feeEl = document.getElementById('newCityFee'); if (!nameEl || !feeEl) return; const name = nameEl.value.trim(); const fee = parseFloat(feeEl.value) || 0; if (!name || DATA.cities.some(c => c.name === name)) return; DATA.cities.push({name: name, fee: fee, travel_hours: 1, service_ids: []}); await saveData(); renderAdmin(); }
function openClientSupport() {
  let html = '<div class="modal-bg" onclick="closeModal(event)"><div class="modal" onclick="event.stopPropagation()"><h3>💬 Поддержка</h3>';
  html += '<div id="supportChatMsgs" class="chat-msgs" style="max-height:300px;margin-bottom:10px;"></div>';
  html += '<div class="chat-input-row"><input type="text" id="supportInput" placeholder="Напишите вопрос..."><button class="btn btn-sm" onclick="sendSupportMsg()">Отправить</button></div>';
  html += '<button class="btn btn-outline" style="width:100%;margin-top:10px;" onclick="closeModal()">Закрыть</button></div></div>';
  document.getElementById('modalRoot').innerHTML = html;
  loadSupportMsgs(); startSupportPoll();
}
async function loadSupportMsgs() {
  const el = document.getElementById('supportChatMsgs'); if (!el) return;
  try {
    const res = await fetch('/api/support/' + CLIENT_ID);
    const d = await res.json();
    const oldCount = el.children.length;
    el.innerHTML = '';
    (d.messages || []).forEach(m => { const div = document.createElement('div'); div.className = 'chat-msg ' + (m.sender === 'admin' ? 'admin' : 'client'); div.innerHTML = '<span class="who">' + (m.sender === 'admin' ? 'Поддержка' : 'Вы') + '</span>' + escapeHtml(m.text); el.appendChild(div); });
    el.scrollTop = el.scrollHeight;
    if ((d.messages || []).length > oldCount && oldCount > 0) { const last = d.messages[d.messages.length - 1]; if (last.sender === 'admin') { beep(); showBanner('💬 Ответ поддержки', '#3B82F6'); sysNotify('Ответ поддержки', last.text); } }
  } catch (e) {}
}
async function sendSupportMsg() { const inp = document.getElementById('supportInput'); if (!inp) return; const text = inp.value.trim(); if (!text) return; inp.value = ''; await fetch('/api/support/send', { method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({client_id: CLIENT_ID, text: text, sender: 'client', name: CLIENT.name || '', phone: CLIENT.phone || ''}) }); await loadSupportMsgs(); }
function startSupportPoll() { if (SUPPORT_POLL) clearInterval(SUPPORT_POLL); SUPPORT_POLL = setInterval(() => { if (!IS_ADMIN && document.getElementById('supportChatMsgs')) loadSupportMsgs(); }, 5000); }

async function exportSettings() {
  try {
    const res = await fetch('/api/settings/export', { headers: {'X-Admin-Token': ADMIN_TOKEN} });
    if (!res.ok) { alert('Ошибка выгрузки: ' + res.status); return; }
    const data = await res.json();
    const blob = new Blob([JSON.stringify(data, null, 2)], {type: 'application/json'});
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    const d = new Date();
    const name = 'settings_' + d.getFullYear() + '-' + String(d.getMonth()+1).padStart(2,'0') + '-' + String(d.getDate()).padStart(2,'0') + '.json';
    a.href = url; a.download = name;
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 2000);
    showBanner('✅ Настройки выгружены', '#10B981');
  } catch (e) { alert('Ошибка: ' + e.message); }
}

async function importSettings(file) {
  if (!file) return;
  if (!confirm('Заменить текущие настройки данными из файла? Заявки и отзывы не затрагиваются.')) return;
  try {
    const text = await file.text();
    const data = JSON.parse(text);
    const res = await fetch('/api/settings/import', {
      method: 'POST',
      headers: {'Content-Type': 'application/json', 'X-Admin-Token': ADMIN_TOKEN},
      body: JSON.stringify(data)
    });
    const j = await res.json();
    if (j.error) { alert('Ошибка: ' + j.error); return; }
    await loadData();
    renderAdmin();
    showBanner('✅ Настройки загружены', '#10B981');
  } catch (e) { alert('Ошибка чтения файла: ' + e.message); }
}

async function init() {
  askNotifyPermission();
  try { await loadData(); } catch (e) { console.error(e); return; }
  if (IS_ADMIN) {
    document.getElementById('brandTitle').textContent = 'Админ-панель';
    document.getElementById('clientView').classList.add('hidden');
    document.getElementById('adminView').classList.remove('hidden');
    document.getElementById('supportFab').classList.add('hidden');
    renderAdmin();
    startAdminPoll();
  } else {
    document.getElementById('brandTitle').textContent = 'Заказ услуг';
    document.getElementById('adminView').classList.add('hidden');
    document.getElementById('clientView').classList.remove('hidden');
    document.getElementById('supportFab').classList.remove('hidden');
    loadClientProfile();
    loadDraft();
    const savedId = localStorage.getItem('activeOrderId');
    if (savedId) {
      try {
        const res = await fetch('/api/order-status/' + savedId);
        if (res.ok) {
          const st = await res.json();
          if (st.active) {
            SUCCESS_ORDER = { id: st.id, number: st.number, date: st.date, start_hour: st.start_hour, end_hour: st.end_hour, hours: st.hours, travel_hours: st.travel_hours, status: st.status, active: st.active, city: st.city, address: st.address, name: st.name, phone: st.phone, tasks: st.tasks || [], total: st.total, details: st.details, service_name: st.service_name, variant_name: st.variant_name };
          } else {
            localStorage.removeItem('activeOrderId');
          }
        }
      } catch (e) {}
    }
    renderClient();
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
