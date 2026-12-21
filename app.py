# ============================================================================
# Заказ услуг — Flask + PWA (полный файл)
# ----------------------------------------------------------------------------
# ВРЕМЯ: сетка 5:00…23:00 шаг 0.5; travel_hours — одно поле, до и после;
#        старт 5:00 разрешён; end + T <= 23; дорога — резерв (не оплачивается);
#        в смете про дорогу не пишем; выезд (city.fee) — оплачивается отдельно.
# ПРИГЛАШЕНИЯ: /?invite=ТОКЕН; max_uses; вкладка «Приглашения».
# ДОСТУП: settings.public_access; иначе — экран «Доступ только по приглашению».
# БЛОКИРОВКА: по телефону (blocked).
# ПО СЁЛАМ: по умолчанию всё ЗАКРЫТО (красное), клик → ОТКРЫТО (синее);
#           получасы (0.5); пусто у села = всё закрыто (при вкл. ограничении).
# ДАТА ПОВЕРХ НЕДЕЛЬНОГО ГРАФИКА: 'open' в schedule[date] перебивает
#           weekly_schedule и city_schedule (но не заявки).
# УСТАНОВКА: баннер + постоянная кнопка «📲 Установить» в админке.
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


def _digits(s):
    return "".join(ch for ch in (s or "") if ch.isdigit())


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
        "invites": [],
        "blocked": [],
        "settings": {
            "show_reviews": True,
            "show_address_comment": True,
            "show_payment": True,
            "show_call_button": True,
            "show_reminder": True,
            "autosave_service": True,
            "phone_for_call": "",
            "payment_options": "Наличные, Перевод",
            "city_schedule_enabled": False,
            "public_access": True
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
    if "invites" not in data: data["invites"] = []; changed = True
    if "blocked" not in data: data["blocked"] = []; changed = True
    if "settings" not in data: data["settings"] = get_default_data()["settings"]; changed = True
    else:
        default_s = get_default_data()["settings"]
        for k, v in default_s.items():
            if k not in data["settings"]: data["settings"][k] = v; changed = True
    for inv in data.get("invites", []):
        if "max_uses" not in inv: inv["max_uses"] = 1; changed = True
        if "uses" not in inv:
            inv["uses"] = 1 if inv.get("used") else 0; changed = True
        if "used_client_ids" not in inv:
            inv["used_client_ids"] = ([inv.get("used_client_id")] if inv.get("used_client_id") else []); changed = True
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


# ---------------------------------------------------------------------------
# Блокировки (по телефону)
# ---------------------------------------------------------------------------

def _is_blocked(data, phone):
    d = _digits(phone)
    if not d: return None
    for b in data.get("blocked", []) or []:
        if _digits(b.get("phone")) == d:
            return b
    return None


def _block_phone(data, phone, name="", reason=""):
    d = _digits(phone)
    if not d: return None
    existing = _is_blocked(data, phone)
    if existing: return existing
    b = {"id": (max([x.get("id", 0) for x in data.get("blocked", [])] or [0]) + 1),
         "phone": phone, "name": name, "reason": reason, "created": now_iso()}
    data.setdefault("blocked", []).append(b)
    return b


def _unblock_phone(data, phone):
    d = _digits(phone)
    before = len(data.get("blocked", []))
    data["blocked"] = [b for b in data.get("blocked", []) if _digits(b.get("phone")) != d]
    return len(data["blocked"]) != before


# ---------------------------------------------------------------------------
# Сессии админа
# ---------------------------------------------------------------------------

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


# ---------------------------------------------------------------------------
# PWA
# ---------------------------------------------------------------------------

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
        "const CACHE = 'app-v7';\n"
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
        safe = {k: v for k, v in data.items() if k not in ("orders", "chats", "admin_sessions", "audit", "invites", "blocked")}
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


@app.route('/api/check-blocked', methods=['GET'])
def api_check_blocked():
    phone = request.args.get("phone", "")
    data = load_data()
    b = _is_blocked(data, phone)
    if b:
        return jsonify({"blocked": True, "reason": b.get("reason", "")})
    return jsonify({"blocked": False})


@app.route('/api/check-access', methods=['GET'])
def api_check_access():
    data = load_data()
    s = data.get("settings") or {}
    if s.get("public_access", True):
        return jsonify({"allowed": True, "reason": "public"})
    invite_token = (request.args.get("invite") or "").strip()
    client_id = (request.args.get("client_id") or "").strip()
    phone = (request.args.get("phone") or "").strip()
    if invite_token:
        inv = next((x for x in data.get("invites", []) if x.get("token") == invite_token), None)
        if inv:
            used_ids = inv.get("used_client_ids") or []
            uses = int(inv.get("uses") or 0)
            max_uses = int(inv.get("max_uses") or 1)
            if client_id and client_id in used_ids:
                return jsonify({"allowed": True, "reason": "invite-repeat"})
            if uses < max_uses:
                return jsonify({"allowed": True, "reason": "invite"})
    d = _digits(phone)
    for o in data.get("orders", []):
        if client_id and o.get("client_id") == client_id:
            return jsonify({"allowed": True, "reason": "existing-client"})
        if d and _digits(o.get("phone")) == d:
            return jsonify({"allowed": True, "reason": "existing-phone"})
    return jsonify({"allowed": False, "reason": "no-invite"})


@app.route('/api/my-orders', methods=['GET'])
def api_my_orders():
    cid = (request.args.get("client_id") or "").strip()
    phone = (request.args.get("phone") or "").strip()
    if not cid and not phone: return jsonify({"orders": []})
    data = load_data()
    res = []
    digits = _digits(phone)
    for o in data.get("orders", []):
        match = (cid and o.get("client_id") == cid) or \
                (digits and _digits(o.get("phone")) == digits)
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


# ---------------------------------------------------------------------------
# Приглашения
# ---------------------------------------------------------------------------

@app.route('/api/invites', methods=['GET'])
@admin_required
def api_invites_list():
    data = load_data()
    return jsonify({"invites": data.get("invites", [])})


@app.route('/api/invites', methods=['POST'])
@admin_required
def api_invites_create():
    body = request.get_json(silent=True) or {}
    note = (body.get("note") or "").strip()[:100]
    try:
        max_uses = int(body.get("max_uses") or 1)
    except Exception:
        max_uses = 1
    if max_uses < 1: max_uses = 1
    if max_uses > 10000: max_uses = 10000
    data = load_data()
    inv = {"token": secrets.token_urlsafe(12), "note": note,
           "max_uses": max_uses, "uses": 0, "used_client_ids": [],
           "used": False, "created": now_iso(), "used_at": ""}
    data.setdefault("invites", []).append(inv)
    save_data(data)
    return jsonify({"status": "ok", "invite": inv})


@app.route('/api/invites/<token>/revoke', methods=['POST'])
@admin_required
def api_invites_revoke(token):
    data = load_data()
    invites = data.get("invites", [])
    found = False
    for inv in invites:
        if inv.get("token") == token:
            inv["used"] = True
            inv["uses"] = int(inv.get("max_uses") or 1)
            inv["used_at"] = now_iso()
            found = True
            break
    if not found: return jsonify({"error": "Не найдено"}), 404
    data["invites"] = invites
    save_data(data)
    return jsonify({"status": "ok"})


@app.route('/api/invite/activate', methods=['POST'])
def api_invite_activate():
    body = request.get_json(silent=True) or {}
    token = (body.get("token") or "").strip()
    client_id = (body.get("client_id") or "").strip()
    if not token or not client_id: return jsonify({"error": "Нет данных"}), 400
    data = load_data()
    invites = data.get("invites", [])
    inv = next((x for x in invites if x.get("token") == token), None)
    if not inv: return jsonify({"error": "Приглашение не найдено"}), 404
    used_ids = inv.get("used_client_ids") or []
    max_uses = int(inv.get("max_uses") or 1)
    uses = int(inv.get("uses") or 0)
    if client_id in used_ids:
        return jsonify({"status": "ok", "already": True})
    if uses >= max_uses:
        return jsonify({"error": "Приглашение уже использовано"}), 409
    inv.setdefault("used_client_ids", []).append(client_id)
    inv["uses"] = uses + 1
    if inv["uses"] >= max_uses:
        inv["used"] = True
        inv["used_at"] = now_iso()
    data["invites"] = invites
    save_data(data)
    return jsonify({"status": "ok", "uses": inv["uses"], "max_uses": max_uses})


# ---------------------------------------------------------------------------
# Блокировки: API
# ---------------------------------------------------------------------------

@app.route('/api/blocked', methods=['GET'])
@admin_required
def api_blocked_list():
    data = load_data()
    return jsonify({"blocked": data.get("blocked", [])})


@app.route('/api/blocked', methods=['POST'])
@admin_required
def api_blocked_add():
    body = request.get_json(silent=True) or {}
    phone = (body.get("phone") or "").strip()
    name = (body.get("name") or "").strip()
    reason = (body.get("reason") or "").strip()[:200]
    if len(_digits(phone)) < 5:
        return jsonify({"error": "Некорректный телефон"}), 400
    data = load_data()
    b = _block_phone(data, phone, name, reason)
    audit_log(data, "block_phone", None, _digits(phone))
    save_data(data)
    return jsonify({"status": "ok", "blocked": b})


@app.route('/api/blocked/remove', methods=['POST'])
@admin_required
def api_blocked_remove():
    body = request.get_json(silent=True) or {}
    phone = (body.get("phone") or "").strip()
    data = load_data()
    ok = _unblock_phone(data, phone)
    audit_log(data, "unblock_phone", None, _digits(phone))
    save_data(data)
    return jsonify({"status": "ok" if ok else "not_found"})


# ---------------------------------------------------------------------------
# Валидация и заказы
# ---------------------------------------------------------------------------

def _is_half_step(x):
    try: v = float(x)
    except Exception: return False
    return abs((v * 2) - round(v * 2)) < 1e-6


def _validate_order_payload(data, city, order):
    phone = (order.get("phone") or "").strip()
    digits = _digits(phone)
    if len(digits) < 11: return "Введите полный телефон"
    b = _is_blocked(data, phone)
    if b:
        return "Вы заблокированы. Причина: " + (b.get("reason") or "нарушение правил")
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


def _access_allowed_for_order(data, body, order):
    s = data.get("settings") or {}
    if s.get("public_access", True):
        return True, None
    invite_token = (body.get("invite_token") or "").strip()
    client_id = (body.get("client_id") or order.get("client_id") or "").strip()
    phone = order.get("phone") or ""
    if invite_token:
        inv = next((x for x in data.get("invites", []) if x.get("token") == invite_token), None)
        if inv:
            used_ids = inv.get("used_client_ids") or []
            if client_id and client_id in used_ids:
                return True, None
            if int(inv.get("uses") or 0) < int(inv.get("max_uses") or 1):
                return True, None
    d = _digits(phone)
    for o in data.get("orders", []):
        if client_id and o.get("client_id") == client_id:
            return True, None
        if d and _digits(o.get("phone")) == d:
            return True, None
    return False, "Доступ только по приглашению"


@app.route('/api/order', methods=['POST'])
def api_create_order():
    body = request.get_json() or {}
    data = load_data()
    city_name = body.get("city")
    city = next((c for c in data.get("cities", []) if c.get("name") == city_name), None)
    if not city: return jsonify({"error": "Неизвестное село"}), 400
    order = body.get("order") or {}
    order.setdefault("travel_hours", city.get("travel_hours", 0.5))
    b = _is_blocked(data, order.get("phone"))
    if b:
        return jsonify({"error": "Вы заблокированы. Причина: " + (b.get("reason") or "нарушение правил")}), 403
    allowed, err_access = _access_allowed_for_order(data, body, order)
    if not allowed:
        return jsonify({"error": err_access}), 403
    invite_token = (body.get("invite_token") or "").strip()
    if invite_token:
        inv = next((x for x in data.get("invites", []) if x.get("token") == invite_token), None)
        if not inv:
            return jsonify({"error": "Приглашение не найдено"}), 400
        cid = (body.get("client_id") or "").strip()
        used_ids = inv.get("used_client_ids") or []
        if cid and cid not in used_ids and int(inv.get("uses") or 0) >= int(inv.get("max_uses") or 1):
            return jsonify({"error": "Приглашение уже использовано"}), 409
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
    b = _is_blocked(data, body.get("phone") or o.get("phone"))
    if b:
        return jsonify({"error": "Вы заблокированы. Причина: " + (b.get("reason") or "нарушение правил")}), 403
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
    data = load_data()
    if sender == "client":
        b = _is_blocked(data, phone)
        if b:
            return jsonify({"error": "Вы заблокированы. Причина: " + (b.get("reason") or "нарушение правил")}), 403
    chats = data.get("chats", {})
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
    b = _is_blocked(data, o.get("phone"))
    if b:
        return jsonify({"error": "Вы заблокированы. Причина: " + (b.get("reason") or "нарушение правил")}), 403
    if o.get("status") != "done": return jsonify({"error": "Отзыв только после выполнения"}), 400
    if any(r.get("order_id") == order_id for r in data.get("reviews", [])):
        return jsonify({"error": "Отзыв уже оставлен"}), 400
    rev = {"id": max([r.get("id", 0) for r in data.get("reviews", [])], default=0) + 1,
           "order_id": order_id, "order_number": o.get("number"),
           "rating": rating, "text": text, "photos": photos,
           "name": o.get("name", ""), "city": o.get("city", ""),
           "phone": o.get("phone", ""),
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
:root { --bg:#F3F4F6; --card:#FFFFFF; --text:#111827; --text-muted:#6B7280; --border:#E5E7EB; --accent:#2563EB; --danger:#EF4444; --green:#D1FAE5; --green-text:#065F46; --red-bg:#FEE2E2; --red-text:#991B1B; --input-bg:#FFFFFF; --yellow:#FEF3C7; --yellow-text:#92400E; --shadow:0 2px 8px rgba(0,0,0,0.08); --gray-bg:#E5E7EB; --gray-text:#6B7280; --sidebar:#111827; --sidebar-text:#F1F5F9; --sidebar-muted:#94A3B8; --sidebar-active:#2563EB; }
[data-theme="dark"] { --bg:#0F172A; --card:#1E293B; --text:#F1F5F9; --text-muted:#94A3B8; --border:#334155; --accent:#3B82F6; --danger:#EF4444; --green:#064E3B; --green-text:#6EE7B7; --red-bg:#7F1D1D; --red-text:#FCA5A5; --input-bg:#0F172A; --yellow:#78350F; --yellow-text:#FDE68A; --shadow:0 2px 8px rgba(0,0,0,0.4); --gray-bg:#334155; --gray-text:#94A3B8; --sidebar:#0B1120; --sidebar-text:#F1F5F9; --sidebar-muted:#94A3B8; --sidebar-active:#3B82F6; }
* { box-sizing:border-box; margin:0; padding:0; }
body { font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif; background:var(--bg); color:var(--text); min-height:100vh; transition:background .2s, color .2s; }
.topbar { position:sticky; top:0; z-index:100; background:var(--card); border-bottom:1px solid var(--border); padding:10px 12px; display:flex; gap:8px; align-items:center; justify-content:space-between; }
.brand { font-size:16px; font-weight:700; color:var(--text); }
.topbar-btns { display:flex; gap:8px; align-items:center; }
.theme-btn { width:40px; height:40px; border-radius:10px; border:1px solid var(--border); background:var(--card); color:var(--text); font-size:18px; cursor:pointer; display:flex; align-items:center; justify-content:center; }
.menu-btn { display:none; width:40px; height:40px; border-radius:10px; border:1px solid var(--border); background:var(--card); color:var(--text); font-size:20px; cursor:pointer; align-items:center; justify-content:center; }
.container { max-width:720px; margin:0 auto; padding:16px 12px 100px; }
.card { background:var(--card); border-radius:16px; padding:16px; margin-bottom:14px; box-shadow:var(--shadow); border:1px solid var(--border); }
.card h3 { font-size:16px; margin-bottom:12px; color:var(--text); }
.step-num { display:inline-flex; align-items:center; justify-content:center; width:26px; height:26px; border-radius:50%; background:var(--accent); color:#fff; font-size:13px; font-weight:700; margin-right:8px; }
label { display:block; font-size:13px; color:var(--text-muted); margin-bottom:6px; font-weight:500; }
select, input[type="text"], input[type="number"], input[type="tel"], input[type="date"], input[type="time"], textarea { width:100%; padding:11px 12px; border-radius:10px; border:1px solid var(--border); background:var(--input-bg); color:var(--text); font-size:15px; outline:none; transition:border-color .2s; -webkit-appearance:none; appearance:none; font-family:inherit; }
textarea { resize:vertical; min-height:70px; }
select:focus, input:focus, textarea:focus { border-color:var(--accent); }
.field { margin-bottom:12px; }
.btn { padding:11px 18px; border-radius:10px; border:none; font-size:15px; font-weight:600; cursor:pointer; transition:opacity .2s; background:var(--accent); color:#fff; }
.btn:active { opacity:.8; }
.btn:disabled { opacity:.5; cursor:not-allowed; }
.btn-sm { padding:7px 12px; font-size:13px; }
.btn-red { background:var(--danger); }
.btn-green { background:#10B981; }
.btn-gray { background:var(--text-muted); }
.btn-outline { background:var(--card); color:var(--text); border:1px solid var(--border); }
.slots-grid { display:grid; grid-template-columns:repeat(4,1fr); gap:5px; }
.slot { position:relative; padding:6px 2px; border-radius:9px; border:1px solid var(--border); background:var(--green); color:var(--green-text); font-size:12px; font-weight:600; cursor:pointer; text-align:center; transition:all .15s; user-select:none; min-height:36px; display:flex; flex-direction:column; align-items:center; justify-content:center; }
.slot:hover { transform:translateY(-1px); }
.slot.busy { background:var(--red-bg); color:var(--red-text); cursor:not-allowed; opacity:.8; }
.slot.selected { background:var(--accent); color:#fff; border-color:var(--accent); }
.slot.travel-selected { background:#FDE68A; color:#78350F; border-color:#F59E0B; font-style:italic; }
[data-theme="dark"] .slot.travel-selected { background:#92400E; color:#FEF3C7; border-color:#F59E0B; }
.slot.travel-before-selected { background:#FEF3C7; color:#78350F; border-color:#F59E0B; font-style:italic; }
.slot.closed { background:var(--red-bg); color:var(--red-text); cursor:not-allowed; opacity:.75; }
.slot.past { background:var(--gray-bg); color:var(--gray-text); cursor:not-allowed; opacity:.6; }
.slot.booked { background:var(--red-bg); color:var(--red-text); cursor:pointer; opacity:.9; border-color:var(--danger); }
.slot.travel { background:#FEF3C7; color:#92400E; cursor:pointer; border-color:#F59E0B; font-style:italic; }
[data-theme="dark"] .slot.travel { background:#78350F; color:#FDE68A; border-color:#F59E0B; }
.slot .badge { position:absolute; top:-5px; right:-3px; color:#fff; font-size:9px; padding:1px 5px; border-radius:6px; font-weight:700; }
.badge-yellow { background:#F59E0B; } .badge-orange { background:#EA580C; } .badge-purple { background:#7C3AED; } .badge-red { background:#DC2626; }
.slot .sub { font-size:8px; font-weight:500; opacity:.9; margin-top:1px; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; max-width:100%; }
.slot.busy .badge, .slot.closed .badge, .slot.past .badge { display:none; }
.slot-closed-blue { background:#DBEAFE; color:#1E40AF; } .slot-closed-orange { background:#FFEDD5; color:#9A3412; } .slot-closed-gray { background:#E5E7EB; color:#374151; } .slot-closed-red { background:#FEE2E2; color:#991B1B; }
[data-theme="dark"] .slot-closed-blue { background:#1E3A8A; color:#BFDBFE; } [data-theme="dark"] .slot-closed-orange { background:#7C2D12; color:#FED7AA; } [data-theme="dark"] .slot-closed-gray { background:#334155; color:#CBD5E1; } [data-theme="dark"] .slot-closed-red { background:#7F1D1D; color:#FCA5A5; }
.info-box { background:var(--bg); border-radius:10px; padding:12px; margin-top:10px; font-size:14px; border:1px solid var(--border); }
.info-row { display:flex; justify-content:space-between; padding:4px 0; font-size:14px; gap:8px; }
.info-row span:last-child { text-align:right; }
.info-row.total { font-weight:700; font-size:16px; border-top:1px solid var(--border); margin-top:6px; padding-top:10px; }
.hidden { display:none !important; }
.order-card { background:var(--card); border-radius:14px; padding:14px; margin-bottom:12px; border:1px solid var(--border); box-shadow:var(--shadow); }
.order-head { display:flex; justify-content:space-between; align-items:flex-start; margin-bottom:8px; gap:8px; }
.order-num { font-weight:700; font-size:16px; color:var(--accent); }
.order-date { font-size:12px; color:var(--text-muted); text-align:right; line-height:1.4; }
.order-line { font-size:14px; margin-bottom:4px; }
.order-line b { font-weight:600; }
.order-actions { display:flex; gap:8px; margin-top:10px; align-items:center; flex-wrap:wrap; }
.status-badge { display:inline-block; padding:3px 9px; border-radius:6px; font-size:11px; font-weight:700; text-transform:uppercase; letter-spacing:.3px; }
.status-pending { background:#FEF3C7; color:#92400E; } .status-confirmed { background:#D1FAE5; color:#065F46; } .status-rejected { background:#FEE2E2; color:#991B1B; } .status-done { background:#DBEAFE; color:#1E40AF; }
[data-theme="dark"] .status-pending { background:#78350F; color:#FDE68A; } [data-theme="dark"] .status-confirmed { background:#064E3B; color:#6EE7B7; } [data-theme="dark"] .status-rejected { background:#7F1D1D; color:#FCA5A5; } [data-theme="dark"] .status-done { background:#1E3A8A; color:#BFDBFE; }
.service-card { background:var(--card); border-radius:14px; padding:14px; margin-bottom:12px; border:1px solid var(--border); box-shadow:var(--shadow); }
.service-card.is-hidden { opacity:.55; }
.service-head { display:flex; justify-content:space-between; align-items:center; margin-bottom:10px; gap:8px; flex-wrap:wrap; }
.service-head h4 { font-size:15px; }
.service-head-btns { display:flex; gap:6px; }
.variant-row { display:grid; grid-template-columns:1fr 80px 70px 70px 30px; gap:6px; margin-bottom:8px; align-items:center; }
.variant-row input, .variant-row select { padding:7px 6px; font-size:13px; }
.variant-row .del-btn { padding:6px; border-radius:8px; border:none; background:var(--danger); color:#fff; cursor:pointer; font-size:14px; }
.row { display:flex; gap:8px; align-items:center; }
.row input { flex:1; }
.city-chip { display:flex; align-items:center; justify-content:space-between; gap:8px; padding:9px 12px; background:var(--bg); border-radius:9px; margin-bottom:6px; border:1px solid var(--border); font-size:14px; flex-wrap:wrap; }
.city-chip .city-name { flex:1; min-width:80px; }
.city-chip input.fee-input { width:70px; padding:6px 8px; font-size:13px; border-radius:8px; }
.city-chip .fee-suffix { font-size:12px; color:var(--text-muted); }
.city-chip button { background:var(--danger); color:#fff; border:none; border-radius:6px; width:24px; height:24px; cursor:pointer; font-size:14px; flex-shrink:0; }
.city-chip button.svc-btn { background:var(--accent); width:auto; padding:4px 8px; font-size:12px; height:auto; }
.counter { display:flex; align-items:center; justify-content:center; gap:12px; background:var(--bg); border-radius:10px; padding:10px; border:1px solid var(--border); }
.counter button { width:40px; height:40px; border-radius:10px; border:none; background:var(--accent); color:#fff; font-size:20px; font-weight:700; cursor:pointer; line-height:1; }
.counter button:disabled { background:var(--gray-bg); color:var(--gray-text); cursor:not-allowed; opacity:.6; }
.counter .val { font-size:18px; font-weight:700; min-width:70px; text-align:center; }
.toggle-label { display:flex; align-items:center; gap:8px; padding:10px 12px; background:var(--bg); border-radius:10px; border:1px solid var(--border); cursor:pointer; font-size:14px; margin-bottom:12px; user-select:none; }
.toggle-label input { width:18px; height:18px; flex-shrink:0; }
.photo-btns { display:flex; gap:8px; margin-top:8px; flex-wrap:wrap; }
.photo-btns button { flex:1; min-width:130px; padding:10px 12px; border-radius:10px; border:1px solid var(--border); background:var(--card); color:var(--text); font-size:14px; font-weight:600; cursor:pointer; }
.thumbs-grid { display:grid; grid-template-columns:repeat(5,1fr); gap:6px; margin-top:10px; }
.thumb { position:relative; aspect-ratio:1; border-radius:8px; overflow:hidden; border:1px solid var(--border); background:var(--bg); }
.thumb img { width:100%; height:100%; object-fit:cover; display:block; cursor:pointer; }
.thumb .del { position:absolute; top:2px; right:2px; width:20px; height:20px; border-radius:50%; background:rgba(0,0,0,.65); color:#fff; border:none; font-size:13px; line-height:1; cursor:pointer; display:flex; align-items:center; justify-content:center; }
.admin-photos { display:grid; grid-template-columns:repeat(4,1fr); gap:6px; margin-top:8px; }
.admin-photos .thumb img { cursor:zoom-in; }
.lightbox { position:fixed; inset:0; background:rgba(0,0,0,.9); z-index:1000; display:flex; align-items:center; justify-content:center; padding:20px; cursor:zoom-out; }
.lightbox img { max-width:100%; max-height:100%; object-fit:contain; }
.modal-bg { position:fixed; inset:0; background:rgba(0,0,0,.6); z-index:999; display:flex; align-items:center; justify-content:center; padding:16px; overflow-y:auto; }
.modal { background:var(--card); border-radius:14px; padding:18px; max-width:500px; width:100%; max-height:90vh; overflow-y:auto; border:1px solid var(--border); }
.modal h3 { font-size:16px; margin-bottom:12px; }
.day-picker { display:flex; gap:4px; margin-bottom:8px; flex-wrap:wrap; }
.day-picker button { padding:6px 10px; border-radius:8px; border:1px solid var(--border); background:var(--card); color:var(--text); font-size:12px; font-weight:600; cursor:pointer; flex:1; min-width:40px; }
.day-picker button.active { background:var(--accent); color:#fff; border-color:var(--accent); }
.color-pick { display:flex; gap:6px; flex-wrap:wrap; margin-top:4px; }
.color-pick button { width:32px; height:32px; border-radius:8px; border:2px solid transparent; cursor:pointer; padding:0; }
.color-pick button.active { border-color:var(--text); }
.color-pick .c-yellow { background:#F59E0B; } .color-pick .c-orange { background:#EA580C; } .color-pick .c-purple { background:#7C3AED; } .color-pick .c-red { background:#DC2626; } .color-pick .c-blue { background:#3B82F6; } .color-pick .c-gray { background:#6B7280; }
.success-card { background:var(--card); border-radius:16px; padding:24px 18px; border:2px solid var(--green); text-align:center; margin-bottom:14px; }
.success-card h2 { font-size:22px; margin-bottom:12px; color:var(--green-text); }
.success-icon { font-size:56px; margin-bottom:8px; }
.success-details { text-align:left; background:var(--bg); border-radius:12px; padding:14px; margin:16px 0; border:1px solid var(--border); font-size:14px; }
.success-details .row-item { padding:5px 0; display:flex; justify-content:space-between; gap:8px; }
.success-details .row-item b { text-align:right; }
.task-box { border:1px solid var(--border); border-radius:12px; padding:12px; margin-bottom:10px; background:var(--bg); }
.task-head { display:flex; justify-content:space-between; align-items:center; margin-bottom:10px; gap:8px; }
.task-head h4 { font-size:14px; }
.task-head button { background:var(--danger); color:#fff; border:none; border-radius:6px; padding:4px 10px; cursor:pointer; font-size:12px; }
.chat-box { border:1px solid var(--border); border-radius:12px; padding:12px; margin-top:12px; background:var(--bg); }
.chat-msgs { max-height:300px; overflow-y:auto; margin-bottom:8px; display:flex; flex-direction:column; gap:6px; }
.chat-msg { padding:8px 10px; border-radius:10px; font-size:13px; max-width:85%; word-break:break-word; }
.chat-msg.client { background:var(--card); align-self:flex-start; border:1px solid var(--border); }
.chat-msg.admin { background:var(--accent); color:#fff; align-self:flex-end; }
.chat-msg .who { font-size:10px; opacity:.7; display:block; margin-bottom:2px; }
.chat-input-row { display:flex; gap:6px; }
.chat-input-row input { flex:1; }
.notify-banner { position:fixed; top:60px; left:50%; transform:translateX(-50%); background:#10B981; color:#fff; padding:12px 18px; border-radius:12px; font-weight:600; z-index:2000; box-shadow:0 4px 20px rgba(0,0,0,.3); max-width:90%; text-align:center; }
.support-fab { position:fixed; bottom:20px; right:20px; z-index:500; background:var(--accent); color:#fff; border:none; border-radius:50%; width:56px; height:56px; font-size:26px; cursor:pointer; box-shadow:0 4px 12px rgba(0,0,0,.3); }
.change-item { background:var(--yellow); color:var(--yellow-text); padding:6px 10px; border-radius:8px; margin-top:6px; font-size:13px; }
.read-btn { background:#F59E0B; color:#fff; border:none; padding:4px 10px; border-radius:6px; font-size:12px; font-weight:600; cursor:pointer; margin-left:8px; }
.search-bar { display:flex; gap:6px; margin-bottom:10px; }
.search-bar input { flex:1; padding:9px 12px; border-radius:10px; border:1px solid var(--border); background:var(--input-bg); color:var(--text); font-size:14px; }
.filter-row { display:flex; gap:6px; overflow-x:auto; margin-bottom:10px; padding-bottom:4px; }
.filter-row button { white-space:nowrap; padding:6px 12px; border-radius:8px; border:1px solid var(--border); background:var(--card); color:var(--text-muted); font-size:12px; font-weight:600; cursor:pointer; }
.filter-row button.active { background:var(--accent); color:#fff; border-color:var(--accent); }
.stat-grid { display:grid; grid-template-columns:1fr 1fr; gap:10px; margin-bottom:14px; }
.stat-box { background:var(--card); border-radius:12px; padding:12px; border:1px solid var(--border); text-align:center; }
.stat-box .num { font-size:22px; font-weight:700; color:var(--accent); }
.stat-box .lbl { font-size:12px; color:var(--text-muted); margin-top:4px; }
.install-banner { position:fixed; left:12px; right:12px; bottom:84px; z-index:1500; background:var(--card); border:2px solid var(--accent); border-radius:16px; padding:14px; display:flex; gap:12px; align-items:center; box-shadow:0 8px 28px rgba(0,0,0,.25); animation:slideUp .35s ease-out; }
@keyframes slideUp { from { transform:translateY(30px); opacity:0; } to { transform:translateY(0); opacity:1; } }
.install-banner-icon { font-size:32px; flex-shrink:0; }
.install-banner-text { flex:1; min-width:0; display:flex; flex-direction:column; gap:2px; }
.install-banner-text b { font-size:15px; }
.install-banner-text span { font-size:12px; color:var(--text-muted); line-height:1.35; }
.install-banner-actions { display:flex; flex-direction:column; gap:6px; flex-shrink:0; }
.admin-layout { display:flex; min-height:100vh; }
.sidebar { width:220px; flex-shrink:0; background:var(--sidebar); color:var(--sidebar-text); padding:16px 10px; display:flex; flex-direction:column; gap:4px; position:sticky; top:0; height:100vh; overflow-y:auto; }
.sidebar .sb-title { font-size:13px; color:var(--sidebar-muted); padding:0 10px 10px; text-transform:uppercase; letter-spacing:.5px; }
.sidebar button { text-align:left; padding:11px 12px; border-radius:10px; border:none; background:transparent; color:var(--sidebar-text); font-size:14px; font-weight:600; cursor:pointer; display:flex; gap:10px; align-items:center; }
.sidebar button:hover { background:rgba(255,255,255,.08); }
.sidebar button.active { background:var(--sidebar-active); color:#fff; }
.sidebar .sb-logout { margin-top:auto; color:#FCA5A5; }
.admin-main { flex:1; min-width:0; }
.admin-wrap { max-width:900px; margin:0 auto; padding:16px 12px 100px; }
.drawer-bg { position:fixed; inset:0; background:rgba(0,0,0,.55); z-index:900; }
.drawer { position:fixed; top:0; left:0; bottom:0; width:260px; background:var(--sidebar); color:var(--sidebar-text); padding:16px 10px; display:flex; flex-direction:column; gap:4px; z-index:901; overflow-y:auto; }
.drawer button { text-align:left; padding:12px 12px; border-radius:10px; border:none; background:transparent; color:var(--sidebar-text); font-size:15px; font-weight:600; cursor:pointer; display:flex; gap:10px; align-items:center; }
.drawer button.active { background:var(--sidebar-active); color:#fff; }
.drawer .sb-logout { margin-top:auto; color:#FCA5A5; }
.bottom-nav { display:none; position:fixed; bottom:0; left:0; right:0; background:var(--card); border-top:1px solid var(--border); z-index:800; padding:6px 4px; }
.bottom-nav .bn-row { display:flex; justify-content:space-around; }
.bottom-nav button { background:transparent; border:none; color:var(--text-muted); font-size:11px; font-weight:600; padding:6px 4px; display:flex; flex-direction:column; align-items:center; gap:2px; cursor:pointer; min-width:56px; }
.bottom-nav button .ic { font-size:18px; }
.bottom-nav button.active { color:var(--accent); }
.legend-row { display:flex; flex-wrap:wrap; gap:10px; font-size:12px; color:var(--text-muted); margin:8px 0; }
.legend-row span { display:inline-flex; align-items:center; gap:4px; }
.legend-dot { width:12px; height:12px; border-radius:3px; display:inline-block; }
.ld-free { background:#A7F3D0; } .ld-busy { background:#FCA5A5; } .ld-travel { background:#FDE68A; } .ld-closed { background:#E5E7EB; } .ld-past { background:#9CA3AF; }
.admin-install-btn { display:flex; gap:8px; align-items:center; padding:10px 12px; border-radius:10px; border:1px solid var(--border); background:var(--card); color:var(--text); font-size:14px; font-weight:600; cursor:pointer; text-align:left; }
.admin-install-btn:hover { background:var(--bg); }
@media (max-width: 859px) {
  .sidebar { display:none; }
  .menu-btn { display:flex; }
  .bottom-nav { display:block; }
  .admin-wrap { padding-bottom:86px; }
}
@media (min-width: 860px) {
  .admin-layout .topbar { display:none; }
}
@media (max-width: 480px) {
  .variant-row { grid-template-columns:1fr 60px 55px 55px 26px; gap:4px; }
  .variant-row input, .variant-row select { font-size:12px; padding:6px 4px; }
  .slots-grid { grid-template-columns:repeat(4,1fr); gap:4px; }
  .slot { font-size:11px; padding:5px 1px; min-height:34px; }
  .slot .sub { font-size:7px; }
  .thumbs-grid { grid-template-columns:repeat(4,1fr); }
  .admin-photos { grid-template-columns:repeat(3,1fr); }
  .install-banner { left:8px; right:8px; bottom:78px; padding:12px; gap:8px; flex-wrap:wrap; }
  .install-banner-actions { flex-direction:row; width:100%; }
  .install-banner-actions .btn { flex:1; }
}
</style>
</head>
<body>
<div class="topbar" id="topbar">
  <button class="menu-btn" id="menuBtn" onclick="openAdminDrawer()">☰</button>
  <div class="brand" id="brandTitle">__TITLE__</div>
  <div class="topbar-btns">
    <button class="theme-btn" onclick="toggleTheme()" id="themeBtn">🌙</button>
  </div>
</div>
<div class="admin-layout" id="adminLayout">
  <aside class="sidebar" id="sidebar"></aside>
  <div class="admin-main">
    <div class="container" id="clientView"></div>
    <div class="admin-wrap hidden" id="adminView"></div>
  </div>
</div>
<nav class="bottom-nav" id="bottomNav"></nav>
<button class="support-fab hidden" id="supportFab" onclick="openClientSupport()">💬</button>
<div id="modalRoot"></div>
<script>
const IS_ADMIN = __IS_ADMIN__;
const PAGE_MODE = "__PAGE_MODE__";
const SLOT_START = 5.0;
const SLOT_END = 23.0;
const SLOT_STEP = 0.5;
const SLOT_KEYS = [];
for (let h = SLOT_START; h <= SLOT_END + 1e-9; h += SLOT_STEP) SLOT_KEYS.push(Math.round(h * 2) / 2);

let DATA = null;
let THEME = localStorage.getItem('theme') || 'light';
let CLIENT = {
  city: '', date: '', startHour: null, selectedHours: [],
  name: '', phone: '', address: '', addressComment: '', payment: '',
  tasks: [{ serviceId: '', variantId: '', area: 0, thickness: 0, qty: 1, unknownVolume: false, manualHours: 1, taskDesc: '', photos: [] }]
};
let SUCCESS_ORDER = null;
let EDITING_ORDER = null;
let ADMIN = { tab: 'orders', scheduleDate: '', weeklyDay: 1, pollTimer: null, search: '', filterStatus: 'all', filterDate: 'all', citySchedCity: '', citySchedDay: 1, stats: null, drawerOpen: false };
let MOVE_ORDER = null;
let CLIENT_POLL = null;
let SUPPORT_POLL = null;
let REVIEW_STAR = 0;
let REVIEW_PHOTOS = [];
let DEFERRED_INSTALL_PROMPT = null;
let INVITE_TOKEN = '';
let INVITE_ACTIVATED = false;
let ADMIN_INVITES = null;
let ADMIN_BLOCKED = null;
let ACCESS_ALLOWED = true;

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
function fmtTime(h) { if (h === null || h === undefined) return '—'; const v = parseFloat(h); if (isNaN(v)) return '—'; const whole = Math.floor(v); const frac = v - whole; return whole + ':' + (frac >= 0.5 ? '30' : '00'); }
function dayOfWeek(dateStr) { const [y, m, d] = dateStr.split('-').map(Number); return new Date(y, m - 1, d).getDay(); }
function escapeHtml(s) { return String(s || '').replace(/[&<>"'`\\]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;','`':'&#96;','\\':'&#92;'}[c])); }
function phoneDigits(p) { return (p || '').replace(/\D/g, ''); }
function beep() { try { const ctx = new (window.AudioContext || window.webkitAudioContext)(); const o = ctx.createOscillator(); const g = ctx.createGain(); o.connect(g); g.connect(ctx.destination); o.frequency.value = 880; o.type = 'sine'; g.gain.setValueAtTime(0.3, ctx.currentTime); g.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + 0.4); o.start(ctx.currentTime); o.stop(ctx.currentTime + 0.4); } catch (e) {} }
function showBanner(text, color) { const b = document.createElement('div'); b.className = 'notify-banner'; b.style.background = color || '#10B981'; b.textContent = text; document.body.appendChild(b); setTimeout(() => b.remove(), 6000); }
function askNotifyPermission() { if ('Notification' in window && Notification.permission === 'default') Notification.requestPermission().catch(() => {}); }
function sysNotify(title, body) { if ('Notification' in window && Notification.permission === 'granted') { try { new Notification(title, {body: body}); } catch (e) {} } }

// ===== Приглашения =====
function initInvite() {
  try {
    const url = new URL(location.href);
    const t = url.searchParams.get('invite');
    if (t) {
      INVITE_TOKEN = t;
      localStorage.setItem('inviteToken', t);
      return fetch('/api/invite/activate', { method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({token: t, client_id: CLIENT_ID}) })
        .then(r => r.json()).then(j => {
          if (j && j.error) { showBanner('⚠ ' + j.error, '#EF4444'); try { localStorage.removeItem('inviteToken'); } catch (e) {} INVITE_TOKEN = ''; }
          else { INVITE_ACTIVATED = true; showBanner('✅ Приглашение активировано', '#10B981'); }
          try { url.searchParams.delete('invite'); history.replaceState(null, '', url.toString()); } catch (e) {}
        }).catch(() => {});
    }
    const saved = localStorage.getItem('inviteToken');
    if (saved) INVITE_TOKEN = saved;
    return Promise.resolve();
  } catch (e) { return Promise.resolve(); }
}

// ===== PWA install: баннер-предложение =====
function isStandaloneMode() { return window.matchMedia('(display-mode: standalone)').matches || window.navigator.standalone === true; }
function isIOS() { return /iPad|iPhone|iPod/.test(navigator.userAgent) && !window.MSStream; }
function installBannerDismissed() {
  try { return localStorage.getItem('installBannerDismissed_' + PAGE_MODE) === '1'; } catch (e) { return false; }
}
function hideInstallBanner() { const b = document.getElementById('installBanner'); if (b) b.remove(); }
function dismissInstallBanner() { try { localStorage.setItem('installBannerDismissed_' + PAGE_MODE, '1'); } catch (e) {} hideInstallBanner(); }
function showInstallBanner(mode) {
  if (isStandaloneMode()) return;
  if (installBannerDismissed()) return;
  if (document.getElementById('installBanner')) return;
  const isIos = mode === 'ios';
  const div = document.createElement('div');
  div.id = 'installBanner';
  div.className = 'install-banner';
  div.innerHTML = '<div class="install-banner-icon">📲</div>' +
    '<div class="install-banner-text"><b>Установить приложение?</b><span>' +
      (isIos ? 'Нажмите «Поделиться» → «На экран „Домой“»' : 'Быстрый доступ с экрана телефона, без браузера') +
    '</span></div><div class="install-banner-actions">' +
      (isIos ? '<button class="btn btn-sm btn-outline" onclick="dismissInstallBanner()">Понятно</button>'
             : '<button class="btn btn-sm" onclick="promptInstall()">Установить</button><button class="btn btn-sm btn-outline" onclick="dismissInstallBanner()">Позже</button>') +
    '</div>';
  document.body.appendChild(div);
}
window.addEventListener('beforeinstallprompt', (e) => { e.preventDefault(); DEFERRED_INSTALL_PROMPT = e; showInstallBanner('prompt'); });
window.addEventListener('appinstalled', () => { DEFERRED_INSTALL_PROMPT = null; try { localStorage.setItem('installBannerDismissed_' + PAGE_MODE, '1'); } catch (e) {} hideInstallBanner(); showBanner('✅ Приложение установлено', '#10B981'); });
function installHintText() {
  if (isIOS()) return 'Чтобы установить приложение на iPhone:\n\n1. Нажмите «Поделиться» (квадрат со стрелкой вверх)\n2. Выберите «На экран „Домой“»\n3. Нажмите «Добавить»';
  if (/Android/i.test(navigator.userAgent)) return 'Чтобы установить приложение:\n\n1. Нажмите меню браузера ⋮ (справа вверху)\n2. Выберите «Установить приложение» (или «Добавить на главный экран»)\n3. Подтвердите';
  return 'Установка: в адресной строке браузера справа нажмите значок «Установить» (или меню ⋮ → «Установить приложение»).';
}
async function promptInstall() {
  if (isStandaloneMode()) { alert('✅ Приложение уже установлено (открыто как PWA).'); return; }
  if (DEFERRED_INSTALL_PROMPT) {
    DEFERRED_INSTALL_PROMPT.prompt();
    try { const res = await DEFERRED_INSTALL_PROMPT.userChoice; if (res.outcome === 'accepted') { DEFERRED_INSTALL_PROMPT = null; hideInstallBanner(); showBanner('✅ Установлено', '#10B981'); } } catch (e) {}
    return;
  }
  alert(installHintText());
}
async function adminInstall() {
  if (isStandaloneMode()) { alert('✅ Админка уже установлена (открыто как PWA).'); return; }
  if (DEFERRED_INSTALL_PROMPT) {
    DEFERRED_INSTALL_PROMPT.prompt();
    try { const res = await DEFERRED_INSTALL_PROMPT.userChoice; if (res.outcome === 'accepted') { DEFERRED_INSTALL_PROMPT = null; showBanner('✅ Установлено', '#10B981'); } } catch (e) {}
    return;
  }
  alert(installHintText());
}

// ===== Очередь saveData =====
let _saveChain = Promise.resolve();
function saveData() {
  _saveChain = _saveChain.then(() =>
    fetch('/api/data', { method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(DATA) })
      .catch(e => console.warn('saveData', e))
  );
  return _saveChain;
}

async function loadData() {
  const res = await fetch('/api/data');
  if (res.status === 401 && IS_ADMIN) { location.href = '/admin'; return; }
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
async function submitOrderApi(order) {
  if (EDITING_ORDER) { const res = await fetch('/api/order/' + EDITING_ORDER.id, { method: 'PUT', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(order) }); return await res.json(); }
  const res = await fetch('/api/order', { method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({ city: order.city, order: order, client_id: CLIENT_ID, invite_token: INVITE_TOKEN || '' }) });
  return await res.json();
}
function getService(id) { return DATA.services.find(s => s.id === id); }
function getVariant(sid, vid) { const s = getService(sid); return s ? s.variants.find(v => v.id === vid) : null; }
function getCityObj(name) { return DATA.cities.find(c => c.name === name) || {name: name, fee: 0, travel_hours: 0.5, service_ids: []}; }
function getCityFee(name) { return getCityObj(name).fee || 0; }
function getTravelHours(cityName) { const c = DATA.cities.find(x => x.name === cityName); return (c && c.travel_hours != null) ? (parseFloat(c.travel_hours) || 0) : 0.5; }
function getAvailableServices(cityName) {
  const city = getCityObj(cityName);
  const ids = city.service_ids || [];
  const active = (DATA.services || []).filter(s => s.active !== false);
  if (!ids.length) return active;
  return active.filter(s => ids.includes(s.id));
}
function unitLabel(u) { return { m3: '₽/м³', m2: '₽/м²', h: '₽/ч', sht: '₽/шт' }[u] || u; }
function isUnknownVolumeMode(t) { const v = getVariant(t.serviceId, t.variantId); if (!v) return false; if (v.unit !== 'm3' && v.unit !== 'm2') return false; return t.unknownVolume; }
function isManualTaskMode(t) { const v = getVariant(t.serviceId, t.variantId); if (!v) return false; return v.unit === 'h' || v.unit === 'sht'; }
function isCustomTask(t) { return t.serviceId === 'custom'; }
function calcVolume(t) { const v = getVariant(t.serviceId, t.variantId); if (!v) return 0; if (v.unit === 'm3') return t.area * (t.thickness / 100); if (v.unit === 'm2') return t.area; return t.qty; }
function calcTaskHours(t) {
  const v = getVariant(t.serviceId, t.variantId); if (!v) return 0.5;
  if (isUnknownVolumeMode(t)) return t.manualHours;
  if (isManualTaskMode(t)) return t.manualHours;
  const vol = calcVolume(t); const norm = v.norm || 1;
  const raw = vol / norm;
  const rounded = Math.ceil(raw * 2) / 2;
  return Math.max(0.5, rounded);
}
function calcHours() { let total = 0; CLIENT.tasks.forEach(t => { if (t.serviceId) total += calcTaskHours(t); }); total = Math.round(total * 2) / 2; return Math.max(0.5, total); }
function coefficientFor(hour, day) { const coefs = DATA.coefficients || []; const hInt = Math.floor(hour); for (const c of coefs) { const hours = c.hours || []; const days = c.days || []; if (hours.includes(hInt) && days.includes(day)) return c; } return null; }
function dateCoefficientFor(date) { const dcs = DATA.date_coefficients || []; for (const c of dcs) { if (c.from && c.to && date >= c.from && date <= c.to) return c; } return null; }
function multiplierFor(hour, day, date) {
  const c = coefficientFor(hour, day);
  let m = c ? (parseFloat(c.multiplier) || 1) : 1;
  const dc = date ? dateCoefficientFor(date) : null;
  if (dc) m *= (parseFloat(dc.multiplier) || 1);
  return m;
}
function getSlotStatusById(id) { return (DATA.slot_statuses || []).find(s => s.id === id); }
// По сёлам: по умолчанию всё ЗАКРЫТО (красное), отмеченные часы — ОТКРЫТЫ (синие).
function isCityScheduleBlocked(date, hour, clientCity) {
  const s = DATA.settings || {};
  if (!s.city_schedule_enabled) return false;
  const cs = DATA.city_schedule || {};
  const key = 'd' + dayOfWeek(date);
  const h = Math.round(hour * 2) / 2;
  const clientHours = (cs[clientCity] || {})[key] || [];
  return !clientHours.includes(h);
}
function orderInterval(o) {
  const sh = parseFloat(o.start_hour || 0), eh = parseFloat(o.end_hour || 0);
  const th = parseFloat(o.travel_hours || 0);
  return { lo: sh - th, hi: eh + th, workStart: sh, workEnd: eh, travel: th };
}
function getDaySlots(date, clientCity) {
  const day = dayOfWeek(date); const result = {};
  for (const h of SLOT_KEYS) result[h] = {type: 'free'};
  // 1) постоянный график (недельный) — база
  const wk = 'd' + day;
  if (DATA.weekly_schedule && DATA.weekly_schedule[wk]) {
    for (const h of SLOT_KEYS) {
      const hh = Math.floor(h);
      if (DATA.weekly_schedule[wk][hh] || DATA.weekly_schedule[wk][String(hh)]) {
        result[h] = {type: 'closed', statusId: DATA.weekly_schedule[wk][hh]};
      }
    }
  }
  // 2) дата перебивает недельный график ('closed' — закрыть, 'open' — открыть)
  if (DATA.schedule && DATA.schedule[date]) {
    const sc = DATA.schedule[date];
    for (const h of SLOT_KEYS) {
      const intH = Math.floor(h);
      const keyExact = (h === intH) ? String(intH) : String(h);
      const v = sc[keyExact] !== undefined ? sc[keyExact] : sc[intH];
      if (v === 'open') {
        result[h] = {type: 'free'};
      } else if (v === 'closed') {
        result[h] = {type: 'closed', statusId: sc[intH + '_status'] || null};
      } else if (v && v.statusId) {
        result[h] = {type: 'closed', statusId: v.statusId};
      }
    }
  }
  // 3) по сёлам — только для не перебитых датой как 'open'
  if (clientCity) {
    for (const h of SLOT_KEYS) {
      if (result[h].type === 'free' && isCityScheduleBlocked(date, h, clientCity)) {
        result[h] = {type: 'closed', statusId: null};
      }
    }
  }
  // 4) заявки — всегда поверх
  (DATA.orders || []).forEach(o => {
    if (o.date === date && o.id !== (EDITING_ORDER ? EDITING_ORDER.id : -1)) {
      const iv = orderInterval(o);
      for (const h of SLOT_KEYS) {
        if (h >= iv.workStart - 1e-9 && h < iv.workEnd - 1e-9) result[h] = {type: 'busy', order: o};
      }
      for (const h of SLOT_KEYS) {
        if (h >= iv.lo - 1e-9 && h < iv.workStart - 1e-9 && (result[h].type === 'free' || result[h].type === 'closed')) result[h] = {type: 'travel-before', order: o};
        if (h >= iv.workEnd - 1e-9 && h < iv.hi - 1e-9 && (result[h].type === 'free' || result[h].type === 'closed')) result[h] = {type: 'travel-after', order: o};
      }
    }
  });
  if (date === todayStr()) {
    const now = new Date(); const nowH = now.getHours() + now.getMinutes() / 60;
    for (const h of SLOT_KEYS) {
      if (h <= nowH && result[h].type === 'free') result[h] = {type: 'past'};
    }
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
            const steps = Math.round(th * 2);
            for (let i = 0; i < steps; i++) {
              const hh = CLIENT.startHour + hOffset + i * 0.5;
              const m = multiplierFor(hh, day, CLIENT.date);
              sum += (vv.price * 0.5) * m;
              if (m > 1 && !usedCoef) usedCoef = coefficientFor(hh, day);
            }
          }
          hOffset += th;
        });
      }
      base += sum; if (usedCoef) coefInfo = usedCoef.name + ' ×' + usedCoef.multiplier;
    } else if (isUnknownVolumeMode(t)) base += DATA.min_order;
    else {
      const vol = calcVolume(t); const tb = vol * v.price; base += tb;
      if (CLIENT.startHour !== null) {
        let coefSum = 0;
        const th = calcTaskHours(t);
        const steps = Math.round(th * 2);
        for (let i = 0; i < steps; i++) {
          const hh = CLIENT.startHour + i * 0.5;
          const m = multiplierFor(hh, day, CLIENT.date);
          coefSum += (m - 1);
        }
        if (coefSum > 0 && steps > 0) coefAdd += tb * (coefSum / steps);
      }
    }
  });
  let subtotal = base + coefAdd;
  let minApplied = false;
  if (DATA.min_order > 0 && subtotal < DATA.min_order) { subtotal = DATA.min_order; minApplied = true; }
  let minCoefAdd = 0;
  if (minApplied && CLIENT.startHour !== null) {
    const th = Math.max(0.5, hours);
    const steps = Math.round(th * 2);
    let coefSum = 0;
    for (let i = 0; i < steps; i++) {
      const hh = CLIENT.startHour + i * 0.5;
      const m = multiplierFor(hh, day, CLIENT.date);
      coefSum += (m - 1);
    }
    if (coefSum > 0 && steps > 0) minCoefAdd = subtotal * (coefSum / steps);
  }
  subtotal += minCoefAdd;
  const fee = getCityFee(CLIENT.city); const total = Math.round(subtotal) + fee;
  return {base, coef: coefAdd + minCoefAdd, total, hours, minApplied, fee, coefInfo};
}

function findContiguousFree(slots, start, n) {
  if (start < SLOT_START - 1e-9) return false;
  const end = start + n;
  if (end > SLOT_END + 1e-9) return false;
  const steps = Math.round(n * 2);
  for (let i = 0; i < steps; i++) {
    const h = Math.round((start + i * 0.5) * 2) / 2;
    if (!slots[h] || slots[h].type !== 'free') return false;
  }
  return true;
}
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
function handleTaskManualHours(taskIdx, delta) { const t = CLIENT.tasks[taskIdx]; let nh = Math.round((t.manualHours + delta) * 2) / 2; if (nh < 0.5) nh = 0.5; if (nh > 5) nh = 5; t.manualHours = nh; CLIENT.startHour = null; CLIENT.selectedHours = []; renderClient(); }
function handleCityChange(val) { CLIENT.city = val; CLIENT.startHour = null; CLIENT.selectedHours = []; saveClientProfile(); renderClient(); }
function handleDateChange(val) { CLIENT.date = val; CLIENT.startHour = null; CLIENT.selectedHours = []; renderClient(); }
function handleNameChange(val) { CLIENT.name = val; saveClientProfile(); }
function handleAddressChange(val) { CLIENT.address = val; saveClientProfile(); }
function handleAddressComment(val) { CLIENT.addressComment = val; saveClientProfile(); }
function handlePayment(val) { CLIENT.payment = val; saveClientProfile(); }
function pickStartHour(h) {
  const slots = getDaySlots(CLIENT.date, CLIENT.city);
  if (!slots[h] || slots[h].type !== 'free') return;
  const needed = calcHours(); const travel = getTravelHours(CLIENT.city);
  const totalBlock = needed + 2 * travel;
  if (!findContiguousFree(slots, h - travel, totalBlock)) {
    alert('На это время нельзя оформить заказ: нужно ' + needed + ' ч. на работу и по ' + travel + ' ч. на дорогу до и после. Выберите другое время или другое село.');
    return;
  }
  CLIENT.startHour = h;
  CLIENT.selectedHours = [];
  for (let i = 0; i < Math.round(needed * 2); i++) CLIENT.selectedHours.push(Math.round((h + i * 0.5) * 2) / 2);
  renderClient();
}
function renderSlotHtml(h, slots, selectedArr, day, options) {
  const st = slots[h]; const selected = selectedArr.includes(h); const coef = coefficientFor(h, day);
  let cls = 'slot', sub = '', badge = '', onclick = '';
  if (options.mode === 'client') {
    const needed = calcHours(); const travel = getTravelHours(CLIENT.city);
    let isWorkSelected = selected;
    let isTravelBefore = false, isTravelAfter = false;
    if (CLIENT.startHour !== null) {
      const wb = CLIENT.startHour - travel; const we = CLIENT.startHour + needed + travel;
      if (h >= wb - 1e-9 && h < CLIENT.startHour - 1e-9) isTravelBefore = true;
      if (h >= CLIENT.startHour + needed - 1e-9 && h < we - 1e-9) isTravelAfter = true;
    }
    if (st.type === 'busy') cls += ' busy';
    if (st.type === 'closed') { cls += ' closed'; if (st.statusId) { const s = getSlotStatusById(st.statusId); if (s) { cls += ' slot-closed-' + s.color; sub = s.label; } } }
    if (st.type === 'travel-before' || st.type === 'travel-after') { cls += ' travel'; sub = '🚗 #' + st.order.number + ' ' + (st.order.city || ''); }
    if (st.type === 'past') cls += ' past';
    if (isWorkSelected) cls += ' selected';
    if (isTravelBefore) { cls += ' travel-before-selected'; sub = '🚗 до'; }
    if (isTravelAfter) { cls += ' travel-selected'; sub = '🚗 после'; }
    onclick = 'pickStartHour(' + h + ')';
  } else {
    if (st.type === 'busy') { cls += ' busy booked'; const o = st.order; sub = '#' + o.number + ' ' + (o.city || ''); onclick = 'openMoveOrder(' + o.id + ')'; }
    else if (st.type === 'travel-before' || st.type === 'travel-after') { cls += ' travel'; const o = st.order; sub = '🚗 #' + o.number + ' ' + (o.city || ''); onclick = 'openMoveOrder(' + o.id + ')'; }
    else if (st.type === 'closed') { cls += ' closed'; if (st.statusId) { const s = getSlotStatusById(st.statusId); if (s) { cls += ' slot-closed-' + s.color; sub = s.label; } } onclick = 'openSlotStatusMenu(' + h + ')'; }
    else if (st.type === 'past') { cls += ' past'; onclick = ''; }
    else onclick = 'toggleSlot(' + h + ')';
  }
  if (coef && (st.type === 'free' || st.type === 'busy' || st.type === 'travel-before' || st.type === 'travel-after')) badge = '<span class="badge badge-' + coef.color + '">×' + coef.multiplier + '</span>';
  return '<div class="' + cls + '" onclick="' + onclick + '">' + fmtTime(h) + badge + (sub ? '<div class="sub">' + escapeHtml(sub) + '</div>' : '') + '</div>';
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
      html += '<button onclick="handleTaskManualHours(' + idx + ', -0.5)"' + (t.manualHours <= 0.5 ? ' disabled' : '') + '>−</button><div class="val">' + t.manualHours + ' ч.</div><button onclick="handleTaskManualHours(' + idx + ', 0.5)"' + (t.manualHours >= 5 ? ' disabled' : '') + '>+</button></div></div>';
      html += '<div class="info-box" style="background:var(--yellow);color:var(--yellow-text);border-color:var(--yellow);font-size:13px;">⚠ Объём будет определён на месте исполнителем. Итоговая сумма может измениться.</div>';
    } else if (isManualTaskMode(t)) {
      if (v.unit === 'h') {
        html += '<div class="field"><label>Опишите задачу</label><textarea onchange="handleTaskTaskDesc(' + idx + ', this.value)">' + escapeHtml(t.taskDesc) + '</textarea></div>';
        html += '<div class="field"><label>Часов (0.5–5, шаг 0.5)</label><div class="counter">';
        html += '<button onclick="handleTaskManualHours(' + idx + ', -0.5)"' + (t.manualHours <= 0.5 ? ' disabled' : '') + '>−</button><div class="val">' + t.manualHours + ' ч.</div><button onclick="handleTaskManualHours(' + idx + ', 0.5)"' + (t.manualHours >= 5 ? ' disabled' : '') + '>+</button></div></div>';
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

function renderAccessDenied() {
  const html = '<div class="card" style="text-align:center;margin-top:40px;">' +
    '<h3 style="font-size:18px;">🔒 Доступ только по приглашению</h3>' +
    '<div style="font-size:14px;color:var(--text-muted);margin:10px 0;">' +
    'Чтобы оформить заказ, откройте персональную ссылку-приглашение, которую вам прислали.' +
    '</div>' +
    '<button class="btn btn-outline" onclick="location.reload()">Обновить</button>' +
    '</div>';
  document.getElementById('clientView').innerHTML = html;
}

function renderClient() {
  if (!DATA) return;
  if (!ACCESS_ALLOWED) { renderAccessDenied(); return; }
  if (SUCCESS_ORDER) { renderSuccessScreen(); return; }
  loadClientProfile();
  if (!CLIENT.city) CLIENT.city = DATA.cities[0]?.name || '';
  if (!CLIENT.date) CLIENT.date = tomorrowStr();
  const avail = getAvailableServices(CLIENT.city);
  CLIENT.tasks.forEach(t => {
    if (t.serviceId && !avail.some(s => s.id === t.serviceId)) { t.serviceId = ''; t.variantId = ''; }
    if (!t.serviceId) { const first = avail[0]; if (first) { t.serviceId = first.id; t.variantId = first.variants[0]?.id || ''; } }
  });
  const day = CLIENT.date ? dayOfWeek(CLIENT.date) : 0;
  const travelH = getTravelHours(CLIENT.city);
  const s = DATA.settings || {};
  let html = '<h2 style="margin-bottom:14px;font-size:18px;">' + (EDITING_ORDER ? 'Редактирование заявки #' + EDITING_ORDER.number : 'Оформление заказа') + '</h2>';
  html += '<div class="card"><h3><span class="step-num">1</span>Локация</h3><div class="field"><label>Населённый пункт</label><select onchange="handleCityChange(this.value)">';
  DATA.cities.forEach(c => { const label = c.fee > 0 ? (c.name + ' (+' + c.fee + ' ₽ выезд)') : c.name; html += '<option value="' + escapeHtml(c.name) + '"' + (c.name === CLIENT.city ? ' selected' : '') + '>' + escapeHtml(label) + '</option>'; });
  html += '</select></div></div>';
  html += '<div class="card"><h3><span class="step-num">2</span>Задачи</h3>';
  if (!avail.length) html += '<div class="info-box">Сейчас нет доступных услуг для этого населённого пункта.</div>';
  CLIENT.tasks.forEach((t, idx) => { html += renderTaskCard(t, idx, avail, travelH); });
  html += '<button class="btn btn-outline" style="width:100%;" onclick="addTask()">+ Добавить задачу</button>';
  const h = calcHours();
  html += '<div class="info-box" style="background:var(--accent);color:#fff;margin-top:12px;"><b>Расчётное время работы: ' + h + ' ч.</b></div></div>';
  html += '<div class="card"><h3><span class="step-num">3</span>Дата и время</h3><div class="field"><label>Дата</label><input type="date" value="' + CLIENT.date + '" onchange="handleDateChange(this.value)"></div>';
  const slots = getDaySlots(CLIENT.date, CLIENT.city); const neededHours = calcHours();
  html += '<div class="legend-row"><span><i class="legend-dot ld-free"></i>свободно</span><span><i class="legend-dot ld-busy"></i>занято</span><span><i class="legend-dot ld-travel"></i>дорога</span><span><i class="legend-dot ld-closed"></i>закрыто</span><span><i class="legend-dot ld-past"></i>прошло</span></div>';
  html += '<div class="slots-grid">';
  for (const hh of SLOT_KEYS) html += renderSlotHtml(hh, slots, CLIENT.selectedHours, day, {mode: 'client'});
  html += '</div>';
  html += '<div class="info-box" style="font-size:13px;">После работы резервируется ' + travelH + ' ч. на дорогу (время, не оплачивается).</div>';
  if (CLIENT.startHour !== null) {
    const wb = CLIENT.startHour - travelH; const we = CLIENT.startHour + neededHours; const ae = we + travelH;
    html += '<div class="info-box">';
    html += '<div>🛠 Работа: <b>' + fmtTime(CLIENT.startHour) + ' – ' + fmtTime(we) + '</b> (' + neededHours + ' ч.)</div>';
    html += '<div>🚗 Дорога: <b>' + fmtTime(wb) + ' – ' + fmtTime(CLIENT.startHour) + '</b> и <b>' + fmtTime(we) + ' – ' + fmtTime(ae) + '</b> (резерв)</div>';
    html += '</div>';
    const coef = coefficientFor(CLIENT.startHour, day);
    const dc = dateCoefficientFor(CLIENT.date);
    if (coef) html += '<div class="info-box" style="background:var(--yellow);color:var(--yellow-text);border-color:var(--yellow);"><b>⚠ В выбранное время действует наценка: ' + escapeHtml(coef.name) + ' ×' + coef.multiplier + '</b></div>';
    if (dc) html += '<div class="info-box" style="background:var(--yellow);color:var(--yellow-text);border-color:var(--yellow);"><b>⚠ На эту дату действует коэффициент: ' + escapeHtml(dc.name || 'сезонный') + ' ×' + dc.multiplier + '</b></div>';
  }
  html += '</div>';
  const calc = calcTotal();
  html += '<div class="card"><h3><span class="step-num">4</span>Контакты</h3>';
  html += '<div class="field"><label>Имя *</label><input type="text" value="' + escapeHtml(CLIENT.name) + '" onchange="handleNameChange(this.value)"></div>';
  html += '<div class="field"><label>Телефон *</label><input type="tel" value="' + escapeHtml(CLIENT.phone) + '" oninput="onPhoneInput(this)" onchange="checkBlockedAndShow()" placeholder="+7 (999) 000-00-00"></div>';
  html += '<div class="field"><label>Адрес *</label><input type="text" list="addrList" value="' + escapeHtml(CLIENT.address) + '" onchange="handleAddressChange(this.value)"><datalist id="addrList"></datalist></div>';
  html += renderAddressDatalist();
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
  html += '<div class="info-row"><span>Время работы</span><span>' + calc.hours + ' ч.</span></div>';
  html += '<div class="info-row"><span>Базовая стоимость</span><span>' + Math.round(calc.base) + ' ₽</span></div>';
  if (calc.coef > 0) {
    const coefLabel = calc.minApplied ? 'коэфф, в т.ч. на минималку' : (calc.coefInfo || 'коэффициент');
    html += '<div class="info-row"><span>Наценка (' + coefLabel + ')</span><span>+' + Math.round(calc.coef) + ' ₽</span></div>';
  }
  if (calc.minApplied) html += '<div class="info-row"><span>Применена минимальная сумма: ' + DATA.min_order + ' ₽</span><span></span></div>';
  if (calc.fee > 0) html += '<div class="info-row"><span>Выезд в ' + escapeHtml(CLIENT.city) + '</span><span>+' + calc.fee + ' ₽</span></div>';
  html += '<div class="info-row total"><span>Итого</span><span>' + calc.total + ' ₽</span></div></div>';
  html += '<div id="blockedNotice" class="info-box" style="display:none;background:var(--red-bg);color:var(--red-text);"></div>';
  html += '<button class="btn" style="width:100%;margin-top:12px;" onclick="submitOrder()">' + (EDITING_ORDER ? 'Сохранить изменения' : 'Оформить заявку') + '</button>';
  if (EDITING_ORDER) html += '<button class="btn btn-outline" style="width:100%;margin-top:8px;" onclick="cancelEdit()">Отмена</button>';
  html += '</div>';
  html += renderReviewsBlock();
  html += '<div class="card" id="myOrdersCard"><h3>📜 Мои заказы</h3><div id="myOrdersList"><div class="order-line" style="color:var(--text-muted);">Загрузка...</div></div></div>';
  document.getElementById('clientView').innerHTML = html;
  saveDraft();
  loadMyOrders();
  checkBlockedAndShow();
}
async function checkBlockedAndShow() {
  const el = document.getElementById('blockedNotice'); if (!el) return;
  const phone = CLIENT.phone || '';
  if (phoneDigits(phone).length < 5) { el.style.display = 'none'; return; }
  try {
    const res = await fetch('/api/check-blocked?phone=' + encodeURIComponent(phone));
    const j = await res.json();
    if (j.blocked) { el.style.display = 'block'; el.innerHTML = '🚫 <b>Вы заблокированы.</b> Причина: ' + escapeHtml(j.reason || 'нарушение правил'); }
    else el.style.display = 'none';
  } catch (e) {}
}
function renderAddressDatalist() {
  try {
    const list = JSON.parse(localStorage.getItem('lastAddresses') || '[]');
    return list.map(a => '<option value="' + escapeHtml(a) + '">').join('');
  } catch (e) { return ''; }
}
function rememberAddress(addr) {
  try {
    let list = JSON.parse(localStorage.getItem('lastAddresses') || '[]');
    list = [addr].concat(list.filter(x => x !== addr)).slice(0, 5);
    localStorage.setItem('lastAddresses', JSON.stringify(list));
  } catch (e) {}
}
async function loadMyOrders() {
  const el = document.getElementById('myOrdersList'); if (!el) return;
  try {
    const res = await fetch('/api/my-orders?client_id=' + encodeURIComponent(CLIENT_ID) + '&phone=' + encodeURIComponent(CLIENT.phone || ''));
    const d = await res.json();
    const orders = d.orders || [];
    if (!orders.length) { el.innerHTML = '<div class="order-line" style="color:var(--text-muted);">Пока нет заказов</div>'; return; }
    el.innerHTML = '';
    orders.slice(0, 10).forEach(o => {
      const div = document.createElement('div');
      div.className = 'order-card';
      div.innerHTML = '<div class="order-head"><div class="order-num">#' + o.number + ' ' + statusBadge(o.status) + '</div>' +
        '<div class="order-date">' + fmtDate(o.date) + ' ' + fmtTime(o.start_hour) + '–' + fmtTime(o.end_hour) + '</div></div>' +
        '<div class="order-line"><b>' + escapeHtml(o.city) + ' | ' + escapeHtml(o.service_name || '') + '</b></div>' +
        '<div class="order-line">' + escapeHtml(o.details || '') + '</div>' +
        '<div class="order-line">Сумма: <b>' + (o.total || 0) + ' ₽</b></div>' +
        '<div class="order-actions"><button class="btn btn-outline btn-sm" onclick="repeatOrder(' + o.id + ')">🔁 Повторить</button></div>';
      el.appendChild(div);
    });
  } catch (e) {}
}
async function repeatOrder(orderId) {
  try {
    const res = await fetch('/api/my-orders?client_id=' + encodeURIComponent(CLIENT_ID) + '&phone=' + encodeURIComponent(CLIENT.phone || ''));
    const d = await res.json();
    const o = (d.orders || []).find(x => x.id === orderId);
    if (!o) { alert('Заказ не найден'); return; }
    CLIENT.city = o.city; CLIENT.date = tomorrowStr(); CLIENT.startHour = null; CLIENT.selectedHours = [];
    CLIENT.name = o.name || CLIENT.name; CLIENT.phone = o.phone || CLIENT.phone;
    CLIENT.address = o.address || ''; CLIENT.addressComment = o.address_comment || ''; CLIENT.payment = o.payment || '';
    CLIENT.tasks = (o.tasks || []).map(t => ({ serviceId: t.service_id, variantId: t.variant_id, area: t.params?.area || 0, thickness: t.params?.thickness || 0, qty: t.params?.qty || 1, unknownVolume: t.unknown_volume || false, manualHours: t.hours || 1, taskDesc: t.task_desc || '', photos: [] }));
    if (!CLIENT.tasks.length) CLIENT.tasks = [{ serviceId: '', variantId: '', area: 0, thickness: 0, qty: 1, unknownVolume: false, manualHours: 1, taskDesc: '', photos: [] }];
    showBanner('✅ Данные подставлены — выберите время', '#10B981');
    renderClient();
    window.scrollTo({top: 0, behavior: 'smooth'});
  } catch (e) { alert('Ошибка: ' + e.message); }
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
  html += '<div class="row-item"><span>Время</span><b id="succTime">' + fmtTime(o.start_hour) + ' – ' + fmtTime(o.end_hour) + '</b></div>';
  html += '<div class="row-item" style="border-top:1px solid var(--border);margin-top:8px;padding-top:10px;"><span>Итого</span><b id="succTotal" style="color:var(--accent);font-size:17px;">' + o.total + ' ₽</b></div>';
  html += '</div>';
  html += '<div id="countdownBox" class="info-box" style="margin-top:8px;text-align:center;font-size:14px;"></div>';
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
  updateCountdown();
}
let _countdownTimer = null;
function updateCountdown() {
  const box = document.getElementById('countdownBox'); if (!box || !SUCCESS_ORDER) return;
  const o = SUCCESS_ORDER;
  if (o.status === 'done' || o.status === 'rejected') { box.style.display = 'none'; return; }
  const target = new Date(o.date + 'T' + String(Math.floor(o.start_hour)).padStart(2, '0') + ':' + ((o.start_hour % 1) >= 0.5 ? '30' : '00') + ':00');
  const now = new Date();
  const diff = target - now;
  if (diff <= 0) { box.textContent = '⏰ Время заявки наступило'; return; }
  const days = Math.floor(diff / 86400000);
  const hrs = Math.floor((diff % 86400000) / 3600000);
  const mins = Math.floor((diff % 3600000) / 60000);
  let txt = '⏳ До заявки: ';
  if (days > 0) txt += days + ' д ';
  txt += hrs + ' ч ' + mins + ' мин';
  box.textContent = txt;
  if (_countdownTimer) clearInterval(_countdownTimer);
  _countdownTimer = setInterval(updateCountdown, 60000);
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
    const oldStatus = SUCCESS_ORDER.status;
    SUCCESS_ORDER.start_hour = st.start_hour; SUCCESS_ORDER.end_hour = st.end_hour;
    SUCCESS_ORDER.status = st.status;
    if ((st.start_hour !== oldStart || st.end_hour !== oldEnd) && !silent) { showBanner('⏰ Время изменено: ' + fmtTime(st.start_hour) + '–' + fmtTime(st.end_hour), '#F59E0B'); beep(); sysNotify('Заявка #' + SUCCESS_ORDER.number, 'Время изменено'); }
    const tEl = document.getElementById('succTime'); if (tEl) tEl.textContent = fmtTime(st.start_hour) + ' – ' + fmtTime(st.end_hour);
    if (st.total != null && st.total !== SUCCESS_ORDER.total) {
      SUCCESS_ORDER.total = st.total;
      const totEl = document.getElementById('succTotal'); if (totEl) totEl.textContent = st.total + ' ₽';
      if (!silent) { showBanner('💰 Сумма изменена: ' + st.total + ' ₽', '#F59E0B'); beep(); }
    }
    if (st.address && st.address !== SUCCESS_ORDER.address) {
      SUCCESS_ORDER.address = st.address;
      if (!silent) { showBanner('📍 Адрес изменён: ' + st.address, '#F59E0B'); beep(); }
      renderSuccessScreen(); return;
    }
    if (st.tasks && JSON.stringify(st.tasks) !== JSON.stringify(SUCCESS_ORDER.tasks || [])) {
      SUCCESS_ORDER.tasks = st.tasks;
      if (!silent) { showBanner('📝 Состав заявки изменён', '#F59E0B'); beep(); }
      renderSuccessScreen(); return;
    }
    if ((st.status === 'done' || st.status === 'rejected') && oldStatus !== st.status) {
      SUCCESS_ORDER.status = st.status;
      showBanner(st.status === 'done' ? '✅ Заявка выполнена' : '❌ Заявка отменена администратором', st.status === 'done' ? '#10B981' : '#EF4444');
      beep(); sysNotify('Заявка #' + SUCCESS_ORDER.number, st.status === 'done' ? 'Выполнена' : 'Отменена администратором');
      localStorage.removeItem('activeOrderId');
      renderSuccessScreen(); return;
    }
    if ((DATA.settings || {}).show_reminder && st.start_hour != null) {
      const now = new Date(); const today = todayStr();
      if (SUCCESS_ORDER.date === today) {
        const nowH = now.getHours() + now.getMinutes() / 60;
        if (Math.abs(parseFloat(st.start_hour) - nowH - 2) < 0.05 && !SUCCESS_ORDER._reminded) {
          SUCCESS_ORDER._reminded = true;
          showBanner('⏰ Напоминание: через 2 часа заявка #' + SUCCESS_ORDER.number, '#F59E0B');
          beep();
        }
      }
    }
    updateCountdown();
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
  const endHour = Math.round((CLIENT.startHour + hours) * 2) / 2;
  const travelH = getTravelHours(CLIENT.city);
  const travelEnd = Math.round((endHour + travelH) * 2) / 2;
  const travelBefore = Math.round((CLIENT.startHour - travelH) * 2) / 2;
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
    travel_before: travelBefore, travel_end: travelEnd,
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
    rememberAddress(CLIENT.address);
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
const ADMIN_TABS = [
  {id: 'orders', label: 'Заявки', icon: '📋', primary: true},
  {id: 'schedule', label: 'Расписание', icon: '🗓️', primary: true},
  {id: 'chat', label: 'Чат', icon: '💬', primary: true},
  {id: 'services', label: 'Услуги', icon: '🛠️', primary: true},
  {id: 'city_schedule', label: 'По сёлам', icon: '📍', primary: false},
  {id: 'reviews', label: 'Отзывы', icon: '⭐', primary: false},
  {id: 'stats', label: 'Статистика', icon: '📊', primary: false},
  {id: 'invites', label: 'Приглашения', icon: '🔗', primary: false},
  {id: 'blocked', label: 'Блокировки', icon: '🚫', primary: false},
  {id: 'settings', label: 'Настройки', icon: '⚙️', primary: false},
];
function renderAdminMenu() {
  const sidebar = document.getElementById('sidebar');
  const bottom = document.getElementById('bottomNav');
  const drawer = document.getElementById('adminDrawer');
  const tabHtml = (t) => '<button class="' + (ADMIN.tab === t.id ? 'active' : '') + '" onclick="switchAdminTab(\'' + t.id + '\')"><span>' + t.icon + '</span><span>' + t.label + '</span></button>';
  const installBtn = '<button class="admin-install-btn" onclick="adminInstall()" title="Установить приложение"><span>📲</span><span>Установить приложение</span></button>';
  if (sidebar) sidebar.innerHTML = '<div class="sb-title">Админ-панель</div>' + ADMIN_TABS.map(tabHtml).join('') +
    installBtn +
    '<button class="sb-logout" onclick="adminLogout()"><span>🚪</span><span>Выйти</span></button>';
  if (drawer) {
    drawer.innerHTML = '<div style="display:flex;justify-content:space-between;align-items:center;padding:4px 8px 12px;"><b>Меню</b><button style="background:none;border:none;color:var(--sidebar-text);font-size:22px;cursor:pointer;" onclick="closeAdminDrawer()">×</button></div>' +
      ADMIN_TABS.map(tabHtml).join('') +
      installBtn +
      '<button class="sb-logout" onclick="adminLogout()"><span>🚪</span><span>Выйти</span></button>';
  }
  if (bottom) {
    const prim = ADMIN_TABS.filter(t => t.primary);
    bottom.innerHTML = '<div class="bn-row">' +
      prim.map(t => '<button class="' + (ADMIN.tab === t.id ? 'active' : '') + '" onclick="switchAdminTab(\'' + t.id + '\')"><span class="ic">' + t.icon + '</span><span>' + t.label + '</span></button>').join('') +
      '<button class="' + (ADMIN_TABS.find(x => !x.primary && x.id === ADMIN.tab) ? 'active' : '') + '" onclick="openAdminDrawer()"><span class="ic">☰</span><span>Ещё</span></button>' +
      '</div>';
  }
}
function openAdminDrawer() {
  closeAdminDrawer();
  const bg = document.createElement('div'); bg.className = 'drawer-bg'; bg.id = 'adminDrawerBg'; bg.onclick = closeAdminDrawer;
  const dr = document.createElement('div'); dr.className = 'drawer'; dr.id = 'adminDrawer';
  document.body.appendChild(bg); document.body.appendChild(dr);
  renderAdminMenu();
  ADMIN.drawerOpen = true;
}
function closeAdminDrawer() {
  const bg = document.getElementById('adminDrawerBg'); if (bg) bg.remove();
  const dr = document.getElementById('adminDrawer'); if (dr) dr.remove();
  ADMIN.drawerOpen = false;
}
async function adminLogout() {
  try { await fetch('/api/admin/logout', {method: 'POST'}); } catch (e) {}
  location.href = '/admin';
}

function renderAdmin() {
  if (!DATA) return;
  if (!ADMIN.scheduleDate) ADMIN.scheduleDate = tomorrowStr();
  renderAdminMenu();
  let html = '';
  if (ADMIN.tab === 'orders') html += renderAdminOrders();
  else if (ADMIN.tab === 'schedule') html += renderAdminSchedule();
  else if (ADMIN.tab === 'city_schedule') html += renderAdminCitySchedule();
  else if (ADMIN.tab === 'services') html += renderAdminServices();
  else if (ADMIN.tab === 'chat') html += renderAdminChatsTab();
  else if (ADMIN.tab === 'reviews') html += renderAdminReviews();
  else if (ADMIN.tab === 'stats') html += renderAdminStats();
  else if (ADMIN.tab === 'invites') html += renderAdminInvites();
  else if (ADMIN.tab === 'blocked') html += renderAdminBlocked();
  else if (ADMIN.tab === 'settings') html += renderAdminSettings();
  document.getElementById('adminView').innerHTML = html;
  if (ADMIN.tab === 'chat') renderAdminChatsMsgs();
}
async function manualRefresh() { ADMIN.stats = null; ADMIN_INVITES = null; ADMIN_BLOCKED = null; await loadData(); renderAdmin(); }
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
      if (newOrders.length) {
        newOrders.forEach(o => { beep(); showBanner('🆕 Новая заявка #' + o.number + ' — ' + (o.city || ''), '#10B981'); sysNotify('Новая заявка #' + o.number, (o.city || '') + ' / ' + (o.service_name || '')); });
        ADMIN.stats = null; renderAdmin();
      } else {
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
function switchAdminTab(t) { ADMIN.tab = t; closeAdminDrawer(); renderAdmin(); }
function statusBadge(status) { if (status === 'pending') return '<span class="status-badge status-pending">На проверке</span>'; if (status === 'confirmed') return '<span class="status-badge status-confirmed">Подтверждена</span>'; if (status === 'rejected') return '<span class="status-badge status-rejected">Отменена</span>'; if (status === 'done') return '<span class="status-badge status-done">Выполнена</span>'; return ''; }
function renderAdminOrders() {
  let html = '';
  const now = new Date();
  const monthOrders = (DATA.orders || []).filter(o => { if (!o.created) return false; const d = new Date(o.created); return d.getMonth() === now.getMonth() && d.getFullYear() === now.getFullYear(); });
  const monthSum = monthOrders.reduce((s, o) => s + (parseFloat(o.total) || 0), 0);
  html += '<div class="stat-grid"><div class="stat-box"><div class="num">' + monthOrders.length + '</div><div class="lbl">Заявок за месяц</div></div><div class="stat-box"><div class="num">' + Math.round(monthSum) + ' ₽</div><div class="lbl">Сумма за месяц</div></div></div>';
  html += '<div class="search-bar"><input type="text" placeholder="🔍 Поиск: имя, телефон, село, номер..." value="' + escapeHtml(ADMIN.search) + '" oninput="ADMIN.search=this.value;renderAdmin()"></div>';
  html += '<div class="filter-row">';
  [['all', 'Все'], ['confirmed', 'Подтверждённые'], ['pending', 'На проверке'], ['done', 'Выполненные'], ['rejected', 'Отменённые']].forEach(([val, lbl]) => {
    html += '<button class="' + (ADMIN.filterStatus === val ? 'active' : '') + '" onclick="ADMIN.filterStatus=\'' + val + '\';renderAdmin()">' + lbl + '</button>';
  });
  html += '</div>';
  html += '<div class="filter-row">';
  [['all', 'Любая дата'], ['today', 'Сегодня'], ['tomorrow', 'Завтра'], ['week', '7 дней']].forEach(([val, lbl]) => {
    html += '<button class="' + (ADMIN.filterDate === val ? 'active' : '') + '" onclick="ADMIN.filterDate=\'' + val + '\';renderAdmin()">' + lbl + '</button>';
  });
  html += '</div>';
  let orders = [...DATA.orders].sort((a, b) => b.id - a.id);
  if (ADMIN.filterStatus !== 'all') orders = orders.filter(o => (o.status || 'confirmed') === ADMIN.filterStatus);
  if (ADMIN.filterDate !== 'all') {
    const t = todayStr(); const tmr = tomorrowStr();
    const week = new Date(); week.setDate(week.getDate() + 7);
    const weekStr = week.toISOString().split('T')[0];
    if (ADMIN.filterDate === 'today') orders = orders.filter(o => o.date === t);
    else if (ADMIN.filterDate === 'tomorrow') orders = orders.filter(o => o.date === tmr);
    else if (ADMIN.filterDate === 'week') orders = orders.filter(o => o.date >= t && o.date <= weekStr);
  }
  if (ADMIN.search) { const q = ADMIN.search.toLowerCase(); orders = orders.filter(o => ((o.name || '') + ' ' + (o.phone || '') + ' ' + (o.city || '') + ' ' + (o.number || '') + ' ' + (o.address || '')).toLowerCase().includes(q)); }
  if (!orders.length) return html + '<div class="card">Заявок не найдено</div>';
  orders.forEach(o => {
    const st = o.status || 'confirmed';
    const unread = o.read_by_admin === false;
    let changesHtml = '';
    if (o.change_log && o.change_log.length) { changesHtml = '<div style="margin-top:6px;">'; o.change_log.forEach(c => { changesHtml += '<div class="change-item">⚠ ' + escapeHtml(c.text) + ' <span style="opacity:.7;font-size:11px;">(' + (c.by === 'client' ? 'клиент' : 'админ') + ')</span></div>'; }); changesHtml += '</div>'; }
    const tasks = o.tasks || [];
    let tasksHtml = '';
    if (tasks.length > 1) { tasksHtml = '<div style="margin:6px 0;">'; tasks.forEach((t, i) => { tasksHtml += '<div class="order-line">' + (i+1) + ') ' + escapeHtml(t.service_name) + ' — ' + escapeHtml(t.details) + '</div>'; }); tasksHtml += '</div>'; }
    let photosHtml = ''; let allPhotos = [];
    if (tasks.length) tasks.forEach(t => { if (t.photos) allPhotos.push(...t.photos); }); else if (o.photos) allPhotos = o.photos;
    if (allPhotos.length) { photosHtml = '<div class="admin-photos">'; allPhotos.forEach(p => { photosHtml += '<div class="thumb"><img src="' + p + '" onclick="openLightbox(this.src)"></div>'; }); photosHtml += '</div>'; }
    let actionsHtml = '<div class="order-actions">';
    if (st === 'pending') { actionsHtml += '<button class="btn btn-green btn-sm" onclick="confirmOrder(' + o.id + ')">✓ Подтвердить</button><button class="btn btn-red btn-sm" onclick="rejectOrder(' + o.id + ')">Отклонить</button>'; }
    else if (st === 'confirmed') { actionsHtml += '<button class="btn btn-green btn-sm" onclick="markDone(' + o.id + ')">✓ Выполнено</button><button class="btn btn-sm" onclick="openMoveOrder(' + o.id + ')">Перенести</button><button class="btn btn-red btn-sm" onclick="rejectOrder(' + o.id + ')">Отменить</button>'; }
    else { actionsHtml += '<button class="btn btn-red btn-sm" onclick="deleteOrder(' + o.id + ')">Удалить</button>'; }
    if (o.phone) actionsHtml += '<button class="btn btn-sm btn-gray" onclick="blockPhonePrompt(\'' + escapeHtml(o.phone) + '\', \'' + escapeHtml(o.name || '') + '\')">🚫 Заблокировать</button>';
    actionsHtml += '</div>';
    const travelH = o.travel_hours != null ? parseFloat(o.travel_hours) : 0.5;
    const beforeStart = parseFloat(o.start_hour) - travelH;
    html += '<div class="order-card">';
    html += '<div class="order-head"><div class="order-num">#' + o.number + ' ' + statusBadge(st) + (unread ? '<span style="background:#EF4444;color:#fff;font-size:10px;padding:2px 6px;border-radius:6px;margin-left:6px;">НОВОЕ</span>' : '') + '</div><div class="order-date">' + fmtDate(o.date) + ' | ' + fmtTime(o.start_hour) + '–' + fmtTime(o.end_hour) + ' (' + o.hours + ' ч.)<br>🚗 до: ' + travelH + ' ч.' + (beforeStart < 5 ? ' (с ' + fmtTime(beforeStart) + ')' : '') + ' / после: ' + travelH + ' ч. (резерв)</div></div>';
    html += '<div class="order-line"><b>' + escapeHtml(o.city) + ' | ' + escapeHtml(o.service_name) + '</b></div>';
    html += '<div class="order-line">' + escapeHtml(o.details) + '</div>';
    html += tasksHtml + changesHtml + photosHtml;
    html += '<div class="order-line" style="margin-top:8px;">Клиент: <b>' + escapeHtml(o.name) + '</b></div>';
    html += '<div class="order-line">Телефон: <b>' + escapeHtml(o.phone) + '</b> <a href="tel:' + escapeHtml(o.phone) + '" class="btn btn-sm btn-outline" style="padding:2px 8px;text-decoration:none;">📞</a></div>';
    html += '<div class="order-line">Адрес: <span style="color:var(--accent);">' + escapeHtml(o.address || '—') + '</span></div>';
    if (o.address_comment) html += '<div class="order-line">Комментарий: ' + escapeHtml(o.address_comment) + '</div>';
    if (o.payment) html += '<div class="order-line">Оплата: ' + escapeHtml(o.payment) + '</div>';
    html += actionsHtml;
    if (unread) html += '<div style="margin-top:8px;"><button class="read-btn" onclick="markRead(' + o.id + ')">✓ Прочитано</button></div>';
    html += '</div>';
  });
  return html;
}
function blockPhonePrompt(phone, name) {
  const reason = prompt('Заблокировать телефон ' + phone + (name ? ' (' + name + ')' : '') + '?\nПричина (необязательно):', 'нарушение правил');
  if (reason === null) return;
  blockPhone(phone, name || '', reason || '');
}
async function blockPhone(phone, name, reason) {
  const res = await fetch('/api/blocked', { method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({phone, name, reason}) });
  const j = await res.json();
  if (j.error) { alert(j.error); return; }
  ADMIN_BLOCKED = null;
  showBanner('🚫 Телефон заблокирован: ' + phone, '#EF4444');
  renderAdmin();
}
async function unblockPhone(phone) {
  if (!confirm('Разблокировать ' + phone + '?')) return;
  await fetch('/api/blocked/remove', { method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({phone}) });
  ADMIN_BLOCKED = null;
  showBanner('✅ Разблокировано: ' + phone, '#10B981');
  renderAdmin();
}
function renderAdminBlocked() {
  let html = '<div class="card"><h4>Заблокированные телефоны</h4>';
  html += '<div style="font-size:13px;color:var(--text-muted);margin-bottom:10px;">Заблокированный телефон не может оформить заявку, изменить её, оставить отзыв или написать в чат.</div>';
  html += '<div class="row" style="margin-bottom:10px;flex-wrap:wrap;"><input type="tel" id="blockPhoneInput" placeholder="+7 (999) 000-00-00" style="min-width:160px;"><input type="text" id="blockReasonInput" placeholder="Причина" style="min-width:120px;"><button class="btn btn-red" onclick="addBlockFromTab()">🚫 Заблокировать</button></div>';
  html += '</div>';
  if (!ADMIN_BLOCKED) {
    fetch('/api/blocked').then(r => r.json()).then(j => { ADMIN_BLOCKED = j.blocked || []; renderAdmin(); }).catch(() => {});
    return html + '<div class="card">Загрузка...</div>';
  }
  if (!ADMIN_BLOCKED.length) return html + '<div class="card">Заблокированных нет</div>';
  html += '<div class="card">';
  ADMIN_BLOCKED.forEach(b => {
    html += '<div class="order-card">';
    html += '<div class="order-head"><div class="order-num">🚫 ' + escapeHtml(b.phone || '') + '</div><div class="order-date">' + escapeHtml(b.created || '') + '</div></div>';
    if (b.name) html += '<div class="order-line">Имя: <b>' + escapeHtml(b.name) + '</b></div>';
    if (b.reason) html += '<div class="order-line">Причина: ' + escapeHtml(b.reason) + '</div>';
    html += '<div class="order-actions"><button class="btn btn-green btn-sm" onclick="unblockPhone(\'' + escapeHtml(b.phone || '') + '\')">✓ Разблокировать</button></div>';
    html += '</div>';
  });
  html += '</div>';
  return html;
}
async function addBlockFromTab() {
  const pEl = document.getElementById('blockPhoneInput'); const rEl = document.getElementById('blockReasonInput');
  const phone = pEl ? pEl.value.trim() : ''; const reason = rEl ? rEl.value.trim() : '';
  if (phoneDigits(phone).length < 5) { alert('Введите телефон'); return; }
  await blockPhone(phone, '', reason);
}
function renderAdminInvites() {
  let html = '<div class="card"><h4>Приглашения</h4>';
  html += '<div style="font-size:13px;color:var(--text-muted);margin-bottom:10px;">Создайте ссылку-приглашение. Укажите, сколько раз её можно использовать (по разным устройствам).</div>';
  html += '<div class="row" style="margin-bottom:10px;flex-wrap:wrap;"><input type="text" id="inviteNote" placeholder="Комментарий (имя клиента)" maxlength="100" style="min-width:140px;"><input type="number" id="inviteMaxUses" placeholder="Раз" value="1" min="1" step="1" style="max-width:80px;flex:0 0 80px;"><button class="btn" onclick="createInvite()">+ Создать</button></div>';
  html += '</div>';
  if (!ADMIN_INVITES) {
    fetch('/api/invites').then(r => r.json()).then(j => { ADMIN_INVITES = j.invites || []; renderAdmin(); }).catch(() => {});
    return html + '<div class="card">Загрузка...</div>';
  }
  const list = [...ADMIN_INVITES].sort((a,b) => (b.created||'').localeCompare(a.created||''));
  if (!list.length) return html + '<div class="card">Приглашений пока нет</div>';
  html += '<div class="card">';
  list.forEach(inv => {
    const link = location.origin + '/?invite=' + encodeURIComponent(inv.token);
    const maxUses = intOr(inv.max_uses, 1);
    const uses = intOr(inv.uses, inv.used ? 1 : 0);
    const exhausted = uses >= maxUses;
    html += '<div class="order-card">';
    html += '<div class="order-head"><div class="order-num">' + (exhausted ? 'Исчерпано' : 'Активно') + '</div>';
    html += '<div class="order-date">' + (inv.created || '') + '</div></div>';
    if (inv.note) html += '<div class="order-line">Комментарий: <b>' + escapeHtml(inv.note) + '</b></div>';
    html += '<div class="order-line">Использовано: <b>' + uses + ' из ' + maxUses + '</b></div>';
    html += '<div class="order-line" style="word-break:break-all;">Ссылка: <code style="font-size:12px;">' + escapeHtml(link) + '</code></div>';
    if (inv.used_at) html += '<div class="order-line" style="color:var(--text-muted);">Последнее использование: ' + escapeHtml(inv.used_at || '') + '</div>';
    html += '<div class="order-actions">';
    if (!exhausted) {
      html += '<button class="btn btn-sm" onclick="copyInviteLink(\'' + escapeHtml(inv.token) + '\')">📋 Копировать</button>';
      html += '<button class="btn btn-red btn-sm" onclick="revokeInvite(\'' + escapeHtml(inv.token) + '\')">Отозвать</button>';
    } else {
      html += '<button class="btn btn-sm btn-outline" onclick="copyInviteLink(\'' + escapeHtml(inv.token) + '\')">📋 Копировать</button>';
    }
    html += '</div></div>';
  });
  html += '</div>';
  return html;
}
function intOr(v, def) { const n = parseInt(v, 10); return isNaN(n) ? def : n; }
async function createInvite() {
  const el = document.getElementById('inviteNote');
  const mx = document.getElementById('inviteMaxUses');
  const note = el ? el.value.trim() : '';
  const max_uses = mx ? Math.max(1, parseInt(mx.value, 10) || 1) : 1;
  const res = await fetch('/api/invites', { method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({note, max_uses}) });
  const j = await res.json();
  if (j.error) { alert(j.error); return; }
  ADMIN_INVITES = null;
  renderAdmin();
}
async function revokeInvite(token) {
  if (!confirm('Отозвать приглашение? Ссылка перестанет работать.')) return;
  await fetch('/api/invites/' + encodeURIComponent(token) + '/revoke', { method: 'POST' });
  ADMIN_INVITES = null;
  renderAdmin();
}
function copyInviteLink(token) {
  const link = location.origin + '/?invite=' + encodeURIComponent(token);
  try {
    navigator.clipboard.writeText(link).then(() => showBanner('✅ Ссылка скопирована', '#10B981')).catch(() => prompt('Скопируйте ссылку:', link));
  } catch (e) { prompt('Скопируйте ссылку:', link); }
}
function renderAdminCitySchedule() {
  const cs = DATA.city_schedule || {};
  let html = '<div class="card"><h4>Расписание по сёлам</h4>';
  html += '<div style="font-size:13px;color:var(--text-muted);margin-bottom:10px;">Красные плитки — <b>закрыто</b> для этого села. Нажмите на плитку, чтобы <b>открыть</b> час (станет синей). Клиенты этого села смогут выбрать только синие часы.</div>';
  html += '<label class="toggle-label"><input type="checkbox"' + ((DATA.settings || {}).city_schedule_enabled ? ' checked' : '') + ' onchange="DATA.settings.city_schedule_enabled=this.checked;saveData()"><span>Включить ограничение по сёлам</span></label>';
  html += '<div class="field"><label>Село</label><select onchange="ADMIN.citySchedCity=this.value;renderAdmin()">';
  DATA.cities.forEach(c => { html += '<option value="' + escapeHtml(c.name) + '"' + (c.name === ADMIN.citySchedCity ? ' selected' : '') + '>' + escapeHtml(c.name) + '</option>'; });
  html += '</select></div>';
  html += '<div class="day-picker">';
  const dayNames = ['Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Вс'];
  const dayOrder = [1, 2, 3, 4, 5, 6, 0];
  dayOrder.forEach((dn, idx) => { html += '<button class="' + (ADMIN.citySchedDay === dn ? 'active' : '') + '" onclick="ADMIN.citySchedDay=' + dn + ';renderAdmin()">' + dayNames[idx] + '</button>'; });
  html += '</div>';
  html += '<div class="order-actions" style="margin-bottom:10px;"><button class="btn btn-sm" onclick="openAllCityDay()">Открыть всё</button><button class="btn btn-red btn-sm" onclick="closeAllCityDay()">Закрыть всё</button></div>';
  html += '<div class="slots-grid">';
  const key = ADMIN.citySchedCity || (DATA.cities[0]?.name || '');
  const cityDays = cs[key] || {};
  const hours = cityDays['d' + ADMIN.citySchedDay] || [];
  for (const h of SLOT_KEYS) {
    const active = hours.includes(h);
    html += '<div class="slot ' + (active ? 'selected' : 'closed') + '" onclick="toggleCitySchedule(\'' + escapeHtml(key) + '\',' + ADMIN.citySchedDay + ',' + h + ')">' + fmtTime(h) + '</div>';
  }
  html += '</div>';
  html += '<div class="info-box" style="font-size:13px;margin-top:8px;">Открыто часов: <b>' + hours.length + '</b> из ' + SLOT_KEYS.length + '</div>';
  html += '</div>';
  return html;
}
async function toggleCitySchedule(cityName, day, hour) {
  if (!DATA.city_schedule) DATA.city_schedule = {};
  if (!DATA.city_schedule[cityName]) DATA.city_schedule[cityName] = {};
  const k = 'd' + day;
  if (!DATA.city_schedule[cityName][k]) DATA.city_schedule[cityName][k] = [];
  const h = Math.round(hour * 2) / 2;
  const arr = DATA.city_schedule[cityName][k];
  const idx = arr.indexOf(h);
  if (idx >= 0) arr.splice(idx, 1); else arr.push(h);
  await saveData(); renderAdmin();
}
async function openAllCityDay() {
  const key = ADMIN.citySchedCity || (DATA.cities[0]?.name || '');
  if (!DATA.city_schedule) DATA.city_schedule = {};
  if (!DATA.city_schedule[key]) DATA.city_schedule[key] = {};
  DATA.city_schedule[key]['d' + ADMIN.citySchedDay] = SLOT_KEYS.slice();
  await saveData(); renderAdmin();
}
async function closeAllCityDay() {
  const key = ADMIN.citySchedCity || (DATA.cities[0]?.name || '');
  if (!DATA.city_schedule) DATA.city_schedule = {};
  if (!DATA.city_schedule[key]) DATA.city_schedule[key] = {};
  DATA.city_schedule[key]['d' + ADMIN.citySchedDay] = [];
  await saveData(); renderAdmin();
}
function renderAdminStats() {
  if (!ADMIN.stats) { fetch('/api/stats').then(r => r.json()).then(s => { ADMIN.stats = s; renderAdmin(); }).catch(() => {}); return '<div class="card">Загрузка...</div>'; }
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
    html += '<div class="order-actions">';
    html += '<button class="btn btn-red btn-sm" onclick="deleteReview(' + r.id + ')">Удалить</button>';
    if (r.phone) html += '<button class="btn btn-sm btn-gray" onclick="blockPhonePrompt(\'' + escapeHtml(r.phone) + '\', \'' + escapeHtml(r.name || '') + '\')">🚫 Заблокировать</button>';
    html += '</div>';
    html += '</div>';
  });
  html += '</div>';
  return html;
}
async function deleteReview(id) { if (!confirm('Удалить отзыв?')) return; await fetch('/api/review/' + id, {method: 'DELETE'}); await loadData(); renderAdmin(); }
async function markRead(id) { await fetch('/api/order/' + id + '/read', { method: 'POST' }); await loadData(); renderAdmin(); }
async function confirmOrder(id) { const o = DATA.orders.find(x => x.id === id); if (!o) return; o.status = 'confirmed'; await saveData(); renderAdmin(); }
async function markDone(id) {
  const o = DATA.orders.find(x => x.id === id); if (!o) return;
  o.status = 'done'; o.active = false; o.updated_at = new Date().toISOString();
  o.change_log = (o.change_log || []).concat([{ time: o.updated_at, text: 'Заявка выполнена', by: 'admin' }]);
  await saveData(); renderAdmin();
}
async function rejectOrder(id) {
  if (!confirm('Отменить заявку? Клиент получит уведомление.')) return;
  const o = DATA.orders.find(x => x.id === id);
  if (!o) return;
  o.status = 'rejected'; o.active = false; o.updated_at = new Date().toISOString();
  o.read_by_admin = true;
  o.change_log = (o.change_log || []).concat([{ time: o.updated_at, text: 'Администратор отменил заявку', by: 'admin' }]);
  await saveData(); renderAdmin();
}
async function deleteOrder(id) { if (!confirm('Удалить заявку навсегда?')) return; DATA.orders = DATA.orders.filter(o => o.id !== id); await saveData(); renderAdmin(); }
function renderAdminSchedule() {
  let html = '<div class="card"><label>Дата</label><input type="date" value="' + ADMIN.scheduleDate + '" onchange="ADMIN.scheduleDate=this.value;renderAdmin()"></div>';
  html += '<div class="card" style="background:var(--yellow);color:var(--yellow-text);font-size:13px;">ℹ️ 🚗 Жёлтые плитки — резерв на дорогу (до/после), не оплачивается. На плитках указано село и номер заявки.</div>';
  const day = dayOfWeek(ADMIN.scheduleDate); const slots = getDaySlots(ADMIN.scheduleDate);
  html += '<div class="card"><h4>Расписание на ' + fmtDate(ADMIN.scheduleDate) + '</h4>';
  html += '<div class="legend-row"><span><i class="legend-dot ld-free"></i>свободно</span><span><i class="legend-dot ld-busy"></i>занято</span><span><i class="legend-dot ld-travel"></i>дорога</span><span><i class="legend-dot ld-closed"></i>закрыто</span><span><i class="legend-dot ld-past"></i>прошло</span></div>';
  html += '<div class="order-actions" style="margin-bottom:10px;"><button class="btn btn-sm" onclick="openAll()">Открыть всё</button><button class="btn btn-red btn-sm" onclick="closeAll()">Закрыть всё</button></div><div class="slots-grid">';
  for (const hh of SLOT_KEYS) html += renderSlotHtml(hh, slots, [], day, {mode: 'admin'});
  html += '</div></div>';
  return html;
}
async function toggleSlot(hour) { const dateKey = ADMIN.scheduleDate; if (!DATA.schedule) DATA.schedule = {}; if (!DATA.schedule[dateKey]) DATA.schedule[dateKey] = {}; const key = hour === Math.floor(hour) ? String(Math.floor(hour)) : String(hour); const cur = DATA.schedule[dateKey][key]; if (cur === 'closed' || (cur && cur.statusId)) { DATA.schedule[dateKey][key] = 'open'; delete DATA.schedule[dateKey][Math.floor(hour) + '_status']; } else { DATA.schedule[dateKey][key] = 'closed'; } await saveData(); renderAdmin(); }
async function openAll() { if (!DATA.schedule) DATA.schedule = {}; DATA.schedule[ADMIN.scheduleDate] = {}; for (let h = 5; h <= 23; h += 0.5) { const key = h === Math.floor(h) ? String(Math.floor(h)) : String(h); DATA.schedule[ADMIN.scheduleDate][key] = 'open'; } await saveData(); renderAdmin(); }
async function closeAll() { if (!DATA.schedule) DATA.schedule = {}; DATA.schedule[ADMIN.scheduleDate] = {}; for (let h = 5; h <= 23; h += 0.5) { const key = h === Math.floor(h) ? String(Math.floor(h)) : String(h); DATA.schedule[ADMIN.scheduleDate][key] = 'closed'; } await saveData(); renderAdmin(); }
function openSlotStatusMenu(hour) { const statuses = DATA.slot_statuses || []; let html = '<div class="modal-bg" onclick="closeModal(event)"><div class="modal" onclick="event.stopPropagation()"><h3>Слот ' + fmtTime(hour) + '</h3>'; statuses.forEach(s => { html += '<button class="btn btn-outline" style="text-align:left;margin-bottom:6px;" onclick="applySlotStatus(' + hour + ', \'' + s.id + '\')">' + escapeHtml(s.label) + '</button>'; }); html += '<button class="btn btn-gray" style="width:100%;margin-bottom:8px;" onclick="removeSlotStatus(' + hour + ')">Открыть</button><button class="btn btn-outline" style="width:100%;" onclick="closeModal()">Отмена</button></div></div>'; document.getElementById('modalRoot').innerHTML = html; }
async function applySlotStatus(hour, statusId) { if (!DATA.schedule) DATA.schedule = {}; if (!DATA.schedule[ADMIN.scheduleDate]) DATA.schedule[ADMIN.scheduleDate] = {}; const key = hour === Math.floor(hour) ? String(Math.floor(hour)) : String(hour); DATA.schedule[ADMIN.scheduleDate][key] = 'closed'; DATA.schedule[ADMIN.scheduleDate][Math.floor(hour) + '_status'] = statusId; await saveData(); closeModal(); renderAdmin(); }
async function removeSlotStatus(hour) { if (!DATA.schedule) DATA.schedule = {}; if (!DATA.schedule[ADMIN.scheduleDate]) DATA.schedule[ADMIN.scheduleDate] = {}; const key = hour === Math.floor(hour) ? String(Math.floor(hour)) : String(hour); DATA.schedule[ADMIN.scheduleDate][key] = 'open'; delete DATA.schedule[ADMIN.scheduleDate][Math.floor(hour) + '_status']; await saveData(); closeModal(); renderAdmin(); }
function closeModal(e) { if (e && e.target !== e.currentTarget) return; document.getElementById('modalRoot').innerHTML = ''; }
function openMoveOrder(orderId) { const o = DATA.orders.find(x => x.id === orderId); if (!o) return; MOVE_ORDER = {orderId: orderId, date: o.date, city: o.city, startHour: o.start_hour}; renderMoveModal(); }
function renderMoveModal() {
  if (!MOVE_ORDER) return;
  const o = DATA.orders.find(x => x.id === MOVE_ORDER.orderId); if (!o) { closeModal(); return; }
  const slots = getDaySlots(MOVE_ORDER.date, MOVE_ORDER.city);
  const needed = parseFloat(o.hours || 1); const travel = getTravelHours(MOVE_ORDER.city);
  let html = '<div class="modal-bg" onclick="closeModal(event)"><div class="modal" onclick="event.stopPropagation()"><h3>Перенос заявки #' + o.number + '</h3>';
  html += '<div class="field"><label>Дата</label><input type="date" value="' + MOVE_ORDER.date + '" onchange="MOVE_ORDER.date=this.value;MOVE_ORDER.startHour=null;renderMoveModal()"></div>';
  html += '<div class="field"><label>Город</label><select onchange="MOVE_ORDER.city=this.value;MOVE_ORDER.startHour=null;renderMoveModal()">';
  DATA.cities.forEach(c => { html += '<option value="' + escapeHtml(c.name) + '"' + (c.name === MOVE_ORDER.city ? ' selected' : '') + '>' + escapeHtml(c.name) + '</option>'; });
  html += '</select></div>';
  html += '<div class="field"><label>Новый стартовый час (работа ' + needed + ' ч. + дорога ' + travel + ' ч. до и после)</label><div class="slots-grid">';
  for (const h of SLOT_KEYS) {
    const st = slots[h];
    if (st.type === 'free' && findContiguousFreeExcluding(slots, h - travel, needed + 2 * travel, o.id)) {
      const sel = Math.abs(MOVE_ORDER.startHour - h) < 1e-9;
      html += '<div class="slot ' + (sel ? 'selected' : '') + '" onclick="MOVE_ORDER.startHour=' + h + ';renderMoveModal()">' + fmtTime(h) + '</div>';
    } else if ((st.type === 'busy' || st.type === 'travel-before' || st.type === 'travel-after') && st.order && st.order.id === o.id) {
      html += '<div class="slot busy">' + fmtTime(h) + '</div>';
    } else {
      html += '<div class="slot busy">' + fmtTime(h) + '</div>';
    }
  }
  html += '</div><div class="info-box" style="font-size:13px;">Дорога — резерв, не оплачивается.</div></div>';
  html += '<div style="display:flex;gap:8px;margin-top:12px;"><button class="btn" style="flex:1;" onclick="saveMove()"' + (MOVE_ORDER.startHour === null ? ' disabled' : '') + '>Сохранить</button><button class="btn btn-outline" style="flex:1;" onclick="closeModal()">Отмена</button></div></div></div>';
  document.getElementById('modalRoot').innerHTML = html;
}
function findContiguousFreeExcluding(slots, start, n, excludeOrderId) {
  if (start < SLOT_START - 1e-9) return false;
  const end = start + n;
  if (end > SLOT_END + 1e-9) return false;
  const steps = Math.round(n * 2);
  for (let i = 0; i < steps; i++) {
    const h = Math.round((start + i * 0.5) * 2) / 2;
    const st = slots[h]; if (!st) return false;
    if ((st.type === 'busy' || st.type === 'travel-before' || st.type === 'travel-after') && st.order && st.order.id === excludeOrderId) continue;
    if (st.type !== 'free') return false;
  }
  return true;
}
async function saveMove() {
  if (!MOVE_ORDER || MOVE_ORDER.startHour === null) return;
  const o = DATA.orders.find(x => x.id === MOVE_ORDER.orderId); if (!o) return;
  o.date = MOVE_ORDER.date; o.city = MOVE_ORDER.city;
  o.start_hour = MOVE_ORDER.startHour;
  o.end_hour = Math.round((MOVE_ORDER.startHour + parseFloat(o.hours || 1)) * 2) / 2;
  o.travel_hours = getTravelHours(MOVE_ORDER.city);
  o.travel_before = o.start_hour - o.travel_hours;
  o.travel_end = o.end_hour + o.travel_hours;
  o.updated_at = new Date().toISOString(); o.read_by_admin = false;
  o.change_log = (o.change_log || []).concat([{ time: o.updated_at, text: 'Админ перенёс заявку на ' + o.date + ' ' + fmtTime(o.start_hour), by: 'admin' }]);
  await saveData(); MOVE_ORDER = null; closeModal(); renderAdmin();
}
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
    if (order) html += '<div class="change-item">📋 Заявка #' + order.number + ': ' + fmtDate(order.date) + ' ' + fmtTime(order.start_hour) + '–' + fmtTime(order.end_hour) + ' (' + order.status + ')</div>';
    html += '<div class="chat-box"><div class="chat-msgs" id="chatMsgs_' + escapeHtml(c.client_id) + '"></div>';
    html += '<div class="chat-input-row"><input type="text" id="chatInput_' + escapeHtml(c.client_id) + '" placeholder="Ответить..."><button class="btn btn-sm" onclick="sendAdminSupportMsg(\'' + escapeHtml(c.client_id) + '\')">Отправить</button></div></div>';
    if (c.phone) html += '<div class="order-actions"><button class="btn btn-sm btn-gray" onclick="blockPhonePrompt(\'' + escapeHtml(c.phone) + '\', \'' + escapeHtml(c.name || '') + '\')">🚫 Заблокировать</button></div>';
    html += '</div>';
  });
  html += '</div>';
  return html;
}
function renderAdminChatsMsgs() {
  const chats = DATA.chats || {};
  Object.values(chats).forEach(c => {
    if (c.read_by_admin === false) {
      fetch('/api/support/read', { method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({client_id: c.client_id}) }).then(() => { c.read_by_admin = true; }).catch(() => {});
    }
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
    const hidden = s.active === false;
    html += '<div class="service-card' + (hidden ? ' is-hidden' : '') + '">';
    html += '<div class="service-head"><h4>' + (s.icon || '🔧') + ' ' + escapeHtml(s.name) + (hidden ? ' <span style="color:var(--text-muted);font-size:12px;">(скрыта)</span>' : '') + '</h4>';
    html += '<div class="service-head-btns">';
    html += '<button class="btn btn-sm btn-outline" onclick="toggleServiceActive(' + si + ')">' + (hidden ? '👁 Показать' : '🙈 Скрыть') + '</button>';
    html += '<button class="btn btn-red btn-sm" onclick="deleteService(' + si + ')">Удалить</button>';
    html += '</div></div>';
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
async function toggleServiceActive(si) { const s = DATA.services[si]; if (!s) return; s.active = !(s.active !== false); await saveData(); renderAdmin(); }
async function addService() { const el = document.getElementById('newServiceName'); const name = (el ? el.value : '').trim(); if (!name) return; DATA.services.push({ id: 's' + Date.now(), name: name, icon: '🔧', active: true, variants: [{id: 'v' + Date.now(), name: 'Базовый', unit: 'h', price: 500, norm: 8}] }); await saveData(); renderAdmin(); }
async function deleteService(si) { if (!confirm('Удалить услугу?')) return; const id = DATA.services[si].id; DATA.services.splice(si, 1); DATA.cities.forEach(c => { if (c.service_ids) c.service_ids = c.service_ids.filter(x => x !== id); }); await saveData(); renderAdmin(); }
async function updateVariant(si, vi, field, value) { DATA.services[si].variants[vi][field] = value; await saveData(); renderAdmin(); }
async function addVariant(si) { DATA.services[si].variants.push({id: 'v' + Date.now(), name: 'Новый', unit: 'h', price: 500, norm: 8}); await saveData(); renderAdmin(); }
async function deleteVariant(si, vi) { if (DATA.services[si].variants.length <= 1) return; DATA.services[si].variants.splice(vi, 1); await saveData(); renderAdmin(); }
function renderAdminSettings() {
  const s = DATA.settings || {};
  let html = '';
  html += '<div class="card"><h4>Доступ</h4>';
  html += '<label class="toggle-label"><input type="checkbox"' + (s.public_access !== false ? ' checked' : '') + ' onchange="DATA.settings.public_access=this.checked;saveData();renderAdmin()"><span>Общая ссылка открыта (без приглашения)</span></label>';
  html += '<div style="font-size:12px;color:var(--text-muted);margin-top:-4px;">Если выключено — клиенты без персонального приглашения увидят «Доступ только по приглашению». Старые клиенты (с заявками) пускаются по телефону.</div>';
  html += '</div>';
  html += '<div class="card"><h4>Резервная копия настроек</h4>';
  html += '<div style="font-size:12px;color:var(--text-muted);margin-bottom:10px;">Выгрузите настройки в JSON. Загрузить можно обратно тем же файлом.</div>';
  html += '<div style="display:flex;gap:8px;flex-wrap:wrap;">';
  html += '<button class="btn btn-sm" onclick="exportSettings()">⬇️ Выгрузить настройки</button>';
  html += '<label class="btn btn-sm btn-outline" style="display:inline-flex;align-items:center;gap:6px;cursor:pointer;margin:0;">⬆️ Загрузить настройки<input type="file" accept="application/json" style="display:none;" onchange="importSettings(this.files[0]); this.value=\'\';"></label>';
  html += '</div></div>';
  html += '<div class="card"><h4>Полный бэкап (заявки, отзывы, чаты)</h4>';
  html += '<div style="display:flex;gap:8px;flex-wrap:wrap;">';
  html += '<button class="btn btn-sm" onclick="exportBackup()">⬇️ Скачать бэкап</button>';
  html += '<label class="btn btn-sm btn-outline" style="display:inline-flex;align-items:center;gap:6px;cursor:pointer;margin:0;">⬆️ Восстановить<input type="file" accept="application/json" style="display:none;" onchange="importBackup(this.files[0]); this.value=\'\';"></label>';
  html += '</div></div>';
  html += '<div class="card"><h4>Минимальная сумма</h4><div class="field"><input type="number" value="' + DATA.min_order + '" onchange="DATA.min_order=parseFloat(this.value)||0;saveData()"></div></div>';
  html += '<div class="card"><h4>Города, выезд и часы дороги</h4>';
  html += '<div class="row" style="margin-bottom:10px;flex-wrap:wrap;"><input type="text" id="newCityName" placeholder="Название" style="min-width:140px;"><input type="number" id="newCityFee" placeholder="Выезд ₽" value="0" step="1" style="max-width:90px;flex:0 0 90px;"><input type="number" id="newCityTravel" placeholder="Дорога, ч" value="0.5" step="0.5" min="0" style="max-width:90px;flex:0 0 90px;"><button class="btn" onclick="addCity()">+</button></div>';
  html += '<div style="font-size:12px;color:var(--text-muted);margin-bottom:8px;">Дорога — резерв до и после заказа, не оплачивается. Выезд — оплачивается отдельно.</div>';
  DATA.cities.forEach((c, i) => {
    html += '<div class="city-chip"><span class="city-name">' + escapeHtml(c.name) + '</span>';
    html += '<input type="number" class="fee-input" value="' + c.fee + '" onchange="DATA.cities[' + i + '].fee=parseFloat(this.value)||0;saveData()"><span class="fee-suffix">₽ выезд</span>';
    html += '<input type="number" class="fee-input" value="' + (c.travel_hours != null ? c.travel_hours : 0.5) + '" step="0.5" min="0" onchange="DATA.cities[' + i + '].travel_hours=Math.max(0,Math.round((parseFloat(this.value)||0)*2)/2);saveData()"><span class="fee-suffix">ч. дорога</span>';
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
  html += '<div class="card"><h4>Статусы слотов</h4>';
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
  dayOrder.forEach((dn, idx) => { html += '<button class="' + (ADMIN.weeklyDay === dn ? 'active' : '') + '" onclick="ADMIN.weeklyDay=' + dn + ';renderAdmin()">' + dayNames[idx] + '</button>'; });
  html += '</div><div class="slots-grid">';
  const wkKey = 'd' + ADMIN.weeklyDay;
  const wk = DATA.weekly_schedule[wkKey] || {};
  for (const h of SLOT_KEYS) {
    const hh = Math.floor(h);
    const cur = wk[hh] || wk[String(hh)];
    const st = cur ? (DATA.slot_statuses || []).find(x => x.id === cur) : null;
    let cls = 'slot';
    if (cur) { cls += ' closed'; if (st) cls += ' slot-closed-' + (st.color || 'red'); }
    html += '<div class="' + cls + '" onclick="toggleWeeklyHour(' + hh + ')">' + fmtTime(h) + (st ? '<div class="sub">' + escapeHtml(st.label) + '</div>' : '') + '</div>';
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
async function toggleWeeklyHour(hh) {
  const wkKey = 'd' + ADMIN.weeklyDay;
  if (!DATA.weekly_schedule) DATA.weekly_schedule = {};
  if (!DATA.weekly_schedule[wkKey]) DATA.weekly_schedule[wkKey] = {};
  const cur = DATA.weekly_schedule[wkKey][hh];
  if (cur) delete DATA.weekly_schedule[wkKey][hh];
  else { const def = (DATA.slot_statuses || [])[0]; DATA.weekly_schedule[wkKey][hh] = def ? def.id : 'closed'; }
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
  DATA.services.forEach(s => { const checked = selected.has(s.id); html += '<label class="toggle-label" style="margin-bottom:0;"><input type="checkbox"' + (checked ? ' checked' : '') + ' onchange="toggleCityService(' + ci + ', \'' + s.id + '\', this.checked)"><span>' + (s.icon || '🔧') + ' ' + escapeHtml(s.name) + (s.active === false ? ' (скрыта)' : '') + '</span></label>'; });
  html += '</div><button class="btn" style="width:100%;" onclick="closeModal()">Готово</button></div></div>';
  document.getElementById('modalRoot').innerHTML = html;
}
async function toggleCityService(ci, serviceId, checked) { const city = DATA.cities[ci]; if (!city) return; if (!city.service_ids) city.service_ids = []; const idx = city.service_ids.indexOf(serviceId); if (checked && idx < 0) city.service_ids.push(serviceId); if (!checked && idx >= 0) city.service_ids.splice(idx, 1); await saveData(); openCityServicesModal(ci); }
async function addCity() { const nameEl = document.getElementById('newCityName'); const feeEl = document.getElementById('newCityFee'); const trEl = document.getElementById('newCityTravel'); if (!nameEl || !feeEl) return; const name = nameEl.value.trim(); const fee = parseFloat(feeEl.value) || 0; const tr = trEl ? Math.max(0, Math.round((parseFloat(trEl.value) || 0.5) * 2) / 2) : 0.5; if (!name || DATA.cities.some(c => c.name === name)) return; DATA.cities.push({name: name, fee: fee, travel_hours: tr, service_ids: []}); await saveData(); renderAdmin(); }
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
async function sendSupportMsg() { const inp = document.getElementById('supportInput'); if (!inp) return; const text = inp.value.trim(); if (!text) return; inp.value = ''; const res = await fetch('/api/support/send', { method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({client_id: CLIENT_ID, text: text, sender: 'client', name: CLIENT.name || '', phone: CLIENT.phone || ''}) }); const j = await res.json(); if (j.error) { alert(j.error); return; } await loadSupportMsgs(); }
function startSupportPoll() { if (SUPPORT_POLL) clearInterval(SUPPORT_POLL); SUPPORT_POLL = setInterval(() => { if (!IS_ADMIN && document.getElementById('supportChatMsgs')) loadSupportMsgs(); }, 5000); }

async function exportSettings() {
  try {
    const res = await fetch('/api/settings/export');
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
    const res = await fetch('/api/settings/import', { method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(data) });
    const j = await res.json();
    if (j.error) { alert('Ошибка: ' + j.error); return; }
    ADMIN.stats = null;
    await loadData(); renderAdmin();
    showBanner('✅ Настройки загружены', '#10B981');
  } catch (e) { alert('Ошибка чтения файла: ' + e.message); }
}
async function exportBackup() {
  try {
    const res = await fetch('/api/backup/export');
    if (!res.ok) { alert('Ошибка выгрузки: ' + res.status); return; }
    const data = await res.json();
    const blob = new Blob([JSON.stringify(data, null, 2)], {type: 'application/json'});
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    const d = new Date();
    const name = 'backup_' + d.getFullYear() + '-' + String(d.getMonth()+1).padStart(2,'0') + '-' + String(d.getDate()).padStart(2,'0') + '.json';
    a.href = url; a.download = name;
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 2000);
    showBanner('✅ Бэкап выгружен', '#10B981');
  } catch (e) { alert('Ошибка: ' + e.message); }
}
async function importBackup(file) {
  if (!file) return;
  if (!confirm('Восстановить ВСЕ данные из бэкапа? Текущие заявки/отзывы/чаты будут заменены.')) return;
  try {
    const text = await file.text();
    const data = JSON.parse(text);
    const res = await fetch('/api/backup/import', { method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(data) });
    const j = await res.json();
    if (j.error) { alert('Ошибка: ' + j.error); return; }
    ADMIN.stats = null;
    await loadData(); renderAdmin();
    showBanner('✅ Бэкап восстановлен', '#10B981');
  } catch (e) { alert('Ошибка чтения файла: ' + e.message); }
}

async function checkAccessAndRender() {
  if (IS_ADMIN) { renderClient(); return; }
  try {
    const res = await fetch('/api/check-access?client_id=' + encodeURIComponent(CLIENT_ID) + '&phone=' + encodeURIComponent(CLIENT.phone || '') + '&invite=' + encodeURIComponent(INVITE_TOKEN || ''));
    const j = await res.json();
    ACCESS_ALLOWED = !!j.allowed;
  } catch (e) { ACCESS_ALLOWED = true; }
  renderClient();
}

async function init() {
  askNotifyPermission();
  try { await loadData(); } catch (e) { console.error(e); return; }
  if (IS_ADMIN) {
    document.getElementById('brandTitle').textContent = 'Админ-панель';
    document.getElementById('clientView').classList.add('hidden');
    document.getElementById('adminView').classList.remove('hidden');
    document.getElementById('supportFab').classList.add('hidden');
    document.getElementById('adminLayout').classList.add('admin');
    renderAdminMenu();
    renderAdmin();
    startAdminPoll();
  } else {
    document.getElementById('brandTitle').textContent = 'Заказ услуг';
    document.getElementById('adminView').classList.add('hidden');
    document.getElementById('clientView').classList.remove('hidden');
    document.getElementById('supportFab').classList.remove('hidden');
    loadClientProfile();
    loadDraft();
    await initInvite();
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
    await checkAccessAndRender();
  }
  if (isIOS() && !isStandaloneMode() && !installBannerDismissed()) {
    setTimeout(() => showInstallBanner('ios'), 2500);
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
