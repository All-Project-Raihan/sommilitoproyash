from flask import Flask, render_template, request, redirect, url_for, session, abort, flash, Response, send_file, jsonify
from functools import wraps
from werkzeug.utils import secure_filename
from werkzeug.security import generate_password_hash, check_password_hash
from supabase import create_client, Client
import os
from dotenv import load_dotenv
from datetime import datetime, timezone, date, timedelta
import csv
import io
import json
import smtplib
import ssl
import socket
import hmac
import tempfile
import threading
import urllib.request
import urllib.error
from email.mime.text import MIMEText
from email.utils import formataddr
from urllib.parse import quote
from PIL import Image
import payments
load_dotenv()
try:
    from zoneinfo import ZoneInfo
    APP_TZ = ZoneInfo(os.environ.get("APP_TIMEZONE", "Asia/Dhaka"))
except Exception:  # tzdata missing (e.g. Windows) -> Bangladesh is a fixed UTC+6
    APP_TZ = timezone(timedelta(hours=6))


def local_now():
    return datetime.now(APP_TZ)


app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "change-this-secret-key")

# --- Session cookie hardening -------------------------------------------------
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    # Render sets RENDER=true; keep cookies HTTPS-only live, but allow plain http locally.
    SESSION_COOKIE_SECURE=bool(os.environ.get("RENDER")) or os.environ.get("SESSION_COOKIE_SECURE") == "1",
)

# --- Auto logout after inactivity ----------------------------------------------
IDLE_TIMEOUT_SECONDS = int(os.environ.get("IDLE_TIMEOUT_SECONDS", "600"))  # 10 minutes
IDLE_GRACE_SECONDS = 120   # server allows a little extra; the browser enforces the strict 10 minutes
IDLE_WARNING_SECONDS = 60  # browser shows a "still there?" warning this long before logout
ASSET_VERSION = "7.4.3"

# Tiny guard injected into every HTML page. If the browser restores a page from its
# back/forward cache (e.g. after Logout -> Back), it forces a fresh request, so the
# server decides again whether the visitor is still logged in.
_BFCACHE_GUARD = (
    "<script>/*bfcache-guard*/window.addEventListener('pageshow',function(e){"
    "if(e.persisted){window.location.reload();}});</script>"
)


def _auth_role():
    if session.get("admin"):
        return "admin"
    if session.get("member"):
        return "member"
    return "none"


@app.before_request
def enforce_idle_timeout():
    """Log out members/admin who have been inactive for IDLE_TIMEOUT_SECONDS."""
    if request.path.startswith("/static/") or request.path in ("/cron/reminders", "/manifest.webmanifest", "/sw.js", "/offline"):
        return None
    if not (session.get("admin") or session.get("member")):
        return None
    now = int(datetime.now(timezone.utc).timestamp())
    last = int(session.get("last_active") or now)
    if now - last > IDLE_TIMEOUT_SECONDS + IDLE_GRACE_SECONDS:
        was_admin = bool(session.get("admin"))
        session.clear()
        if request.path.startswith("/session/"):
            return jsonify({"expired": True}), 401
        return redirect(url_for("login" if was_admin else "member_login", expired=1))
    # A keep-alive ping from the browser means the person is really active.
    session["last_active"] = now
    return None


# --- PWA (installable app) -----------------------------------------------------
@app.route("/manifest.webmanifest")
def pwa_manifest():
    data = {
        "id": "/",
        "name": "সম্মিলিত প্রয়াস",
        "short_name": "সম্মিলিত প্রয়াস",
        "description": "সম্মিলিত প্রয়াস — সদস্য ও চাঁদা ব্যবস্থাপনা",
        "lang": "bn",
        "dir": "ltr",
        "start_url": "/?source=pwa",
        "scope": "/",
        "display": "standalone",
        "orientation": "portrait-primary",
        "background_color": "#f4f8ff",
        "theme_color": "#2563eb",
        "icons": [
            {"src": "/static/icons/icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any"},
            {"src": "/static/icons/icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any"},
            {"src": "/static/icons/maskable-192.png", "sizes": "192x192", "type": "image/png", "purpose": "maskable"},
            {"src": "/static/icons/maskable-512.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable"},
        ],
    }
    resp = Response(json.dumps(data, ensure_ascii=False), mimetype="application/manifest+json")
    return resp


@app.route("/sw.js")
def pwa_service_worker():
    """Service worker must be served from the site root so its scope covers every page."""
    path = os.path.join(app.root_path, "static", "sw.js")
    with open(path, encoding="utf-8") as fh:
        body = fh.read().replace("__ASSET_VERSION__", ASSET_VERSION)
    resp = Response(body, mimetype="application/javascript")
    resp.headers["Service-Worker-Allowed"] = "/"
    return resp


@app.route("/offline")
def pwa_offline():
    return render_template("offline.html")


@app.route("/session/keepalive", methods=["POST"])
def session_keepalive():
    """Called by the browser while the user is active, so long form-filling is not cut off."""
    return jsonify({"ok": True, "role": _auth_role(), "timeout": IDLE_TIMEOUT_SECONDS})


@app.after_request
def prevent_page_caching(resp):
    """Never let the browser cache logged-in pages (fixes 'Back' after Logout)."""
    if request.path.startswith("/static/"):
        return resp
    resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0, private"
    resp.headers["Pragma"] = "no-cache"
    resp.headers["Expires"] = "0"
    resp.headers.add("Vary", "Cookie")
    try:
        if resp.mimetype == "text/html" and not resp.direct_passthrough:
            body = resp.get_data(as_text=True)
            if "</head>" in body and "bfcache-guard" not in body:
                head_extra = (
                    f'<meta name="sp-auth" content="{_auth_role()}">'
                    f'<meta name="sp-idle" content="{IDLE_TIMEOUT_SECONDS},{IDLE_WARNING_SECONDS}">'
                    # PWA: lets the site be installed as an app (Android/Desktop/iOS)
                    f'<link rel="manifest" href="/manifest.webmanifest?v={ASSET_VERSION}">'
                    + payments.head_meta() +
                    '<meta name="theme-color" content="#2563eb">'
                    '<meta name="mobile-web-app-capable" content="yes">'
                    '<meta name="apple-mobile-web-app-capable" content="yes">'
                    '<meta name="apple-mobile-web-app-title" content="সম্মিলিত প্রয়াস">'
                    '<meta name="apple-mobile-web-app-status-bar-style" content="default">'
                    '<link rel="apple-touch-icon" href="/static/icons/apple-touch-icon.png">'
                    '<link rel="icon" type="image/png" sizes="32x32" href="/static/icons/favicon-32.png">'
                    '<link rel="preconnect" href="https://fonts.googleapis.com">'
                    '<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>'
                    '<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Hind+Siliguri:wght@400;500;600;700'
                    '&family=Noto+Sans+Bengali:wght@400;500;600;700&display=swap">'
                    f'<link rel="stylesheet" href="/static/ui.css?v={ASSET_VERSION}">'
                    # Apply saved theme/font before first paint (no light/dark flash).
                    "<script>try{var d=document.documentElement,l=localStorage;"
                    "if(l.getItem('sp_theme')==='dark')d.setAttribute('data-theme','dark');"
                    "var f=l.getItem('sp_font');if(f)d.setAttribute('data-font',f);}catch(e){}</script>"
                    f'<script defer src="/static/ui.js?v={ASSET_VERSION}"></script>'
                )
                resp.set_data(body.replace("</head>", head_extra + _BFCACHE_GUARD + "</head>", 1))
    except Exception:
        app.logger.debug("head injection skipped", exc_info=True)
    return resp
    resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0, private"
    resp.headers["Pragma"] = "no-cache"
    resp.headers["Expires"] = "0"
    resp.headers.add("Vary", "Cookie")
    try:
        if resp.mimetype == "text/html" and not resp.direct_passthrough:
            body = resp.get_data(as_text=True)
            if "</head>" in body and "bfcache-guard" not in body:
                resp.set_data(body.replace("</head>", _BFCACHE_GUARD + "</head>", 1))
    except Exception:
        app.logger.debug("bfcache guard injection skipped", exc_info=True)
    return resp
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "Sommilito@123")
MEMBER_EMAIL_DEFAULT = os.environ.get("MEMBER_EMAIL", "member@sommilitoproyash.com")
MEMBER_PASSWORD_DEFAULT = os.environ.get("MEMBER_PASSWORD", "")
SUPABASE_URL = os.environ.get("SUPABASE_URL", "")
SUPABASE_SERVICE_ROLE_KEY = os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "")

if not SUPABASE_URL or not SUPABASE_SERVICE_ROLE_KEY:
    raise RuntimeError("SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY environment variables are required.")

supabase: Client = create_client(SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY)
BUCKET = "member-photos"
SITE_BUCKET = "site-assets"
DOCUMENT_BUCKET = "site-documents"
CONSTITUTION_KEY = "constitution"
CONSTITUTION_MAX_BYTES = 15 * 1024 * 1024
MONTHS = ["January", "February", "March", "April", "May", "June",
          "July", "August", "September", "October", "November", "December"]


def admin_credentials():
    """Read the admin password hash from Supabase; fall back to the environment password."""
    try:
        rows = (supabase.table("admin_settings").select("admin_password_hash")
                .eq("id", 1).limit(1).execute().data or [])
        if rows:
            return rows[0].get("admin_password_hash") or ""
    except Exception:
        pass
    return ""

def admin_required(fn):
    @wraps(fn)
    def w(*a, **kw):
        if not session.get("admin"):
            return redirect(url_for("login", next=request.path))
        return fn(*a, **kw)
    return w


def ensure_bucket(bucket_name=BUCKET, public=True):
    """Ensure a Storage bucket exists. Safe to call on local and Render startup."""
    try:
        supabase.storage.create_bucket(bucket_name, options={"public": public})
    except Exception as exc:
        # Bucket may already exist; upload code will still report real errors.
        app.logger.debug("Storage bucket ensure skipped for %s: %s", bucket_name, exc)

def ensure_site_bucket():
    return ensure_bucket(SITE_BUCKET, public=True)


def ensure_document_bucket():
    """Ensure the private document bucket exists for member-only files."""
    return ensure_bucket(DOCUMENT_BUCKET, public=False)


def get_constitution_document():
    """Return the stored constitution document metadata, or None if unavailable."""
    try:
        rows = (supabase.table("site_documents").select("*")
                .eq("document_key", CONSTITUTION_KEY).limit(1).execute().data or [])
        return rows[0] if rows else None
    except Exception:
        return None


def _constitution_filename(name):
    name = os.path.basename((name or "").strip())
    if not name.lower().endswith(".pdf"):
        name = (name or "somiti-gothontro") + ".pdf"
    return name[:180]


def upload_constitution(file):
    """Upload/replace the constitution PDF in the dedicated private bucket."""
    if not file or not file.filename:
        raise ValueError("একটি PDF ফাইল নির্বাচন করুন।")
    filename = _constitution_filename(file.filename)
    if not filename.lower().endswith(".pdf"):
        raise ValueError("শুধুমাত্র PDF ফাইল গ্রহণ করা হবে।")
    data = file.read()
    if not data:
        raise ValueError("PDF ফাইলটি খালি।")
    if len(data) > CONSTITUTION_MAX_BYTES:
        raise ValueError("PDF ফাইলের আকার সর্বোচ্চ 15 MB হতে পারবে।")
    path = "constitution/constitution.pdf"
    ensure_document_bucket()
    supabase.storage.from_(DOCUMENT_BUCKET).upload(
        path, data, {"content-type": "application/pdf", "upsert": "true"}
    )
    payload = {
        "document_key": CONSTITUTION_KEY,
        "file_name": filename,
        "storage_path": path,
        "mime_type": "application/pdf",
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    supabase.table("site_documents").upsert(payload, on_conflict="document_key").execute()
    return payload


def remove_constitution():
    """Remove the constitution PDF from Storage and metadata table."""
    doc = get_constitution_document()
    if doc and doc.get("storage_path"):
        try:
            supabase.storage.from_(DOCUMENT_BUCKET).remove([doc["storage_path"]])
        except Exception:
            app.logger.exception("Constitution storage remove failed")
    try:
        supabase.table("site_documents").delete().eq("document_key", CONSTITUTION_KEY).execute()
    except Exception:
        app.logger.exception("Constitution metadata remove failed")
        raise


def constitution_bytes():
    doc = get_constitution_document()
    if not doc or not doc.get("storage_path"):
        abort(404)
    try:
        return doc, supabase.storage.from_(DOCUMENT_BUCKET).download(doc["storage_path"])
    except Exception:
        app.logger.exception("Constitution download failed")
        abort(404)


def members_all():
    return supabase.table("members").select("*").order("id").execute().data or []


def member_by_id(member_id):
    rows = supabase.table("members").select("*").eq("id", member_id).limit(1).execute().data or []
    return rows[0] if rows else None

INITIAL_MEMBER_PIN = "1234"

def member_pin_hash(member):
    """Return the stored personal nominee PIN hash, or empty for the initial PIN."""
    return (member or {}).get("nominee_pin_hash") or ""

def verify_member_pin(member, pin):
    pin = str(pin or "")
    saved_hash = member_pin_hash(member)
    if saved_hash:
        try:
            return check_password_hash(saved_hash, pin)
        except Exception:
            return False
    return pin == INITIAL_MEMBER_PIN

def nominee_pin_is_initial(member):
    return not bool(member_pin_hash(member))


def years_all():
    rows = supabase.table("years").select("year").order("year", desc=True).execute().data or []
    return [str(r["year"]) for r in rows]


def record_for(year, member_id):
    """Fetch one record (used by write/update actions)."""
    rows = (supabase.table("annual_records").select("*")
            .eq("year", int(year)).eq("member_id", member_id).limit(1).execute().data or [])
    if rows:
        r = rows[0]
        r.setdefault("payments", [False] * 12)
        r.setdefault("down_payment_1", 0)
        r.setdefault("down_payment_2", 0)
        r.setdefault("down_payment_1_paid", False)
        r.setdefault("down_payment_2_paid", False)
        return r
    return {"year": int(year), "member_id": member_id, "payments": [False] * 12,
            "down_payment_1": 0, "down_payment_2": 0,
            "down_payment_1_paid": False, "down_payment_2_paid": False}


def records_for_year(year):
    """Fetch all member records for one year in ONE database request."""
    rows = (supabase.table("annual_records").select("*")
            .eq("year", int(year)).execute().data or [])
    result = {}
    for r in rows:
        r.setdefault("payments", [False] * 12)
        r.setdefault("down_payment_1", 0)
        r.setdefault("down_payment_2", 0)
        r.setdefault("down_payment_1_paid", False)
        r.setdefault("down_payment_2_paid", False)
        result[int(r["member_id"])] = r
    return result


def records_for_years(years):
    """Fetch all records for all supplied years in ONE database request."""
    year_ints = [int(y) for y in years]
    if not year_ints:
        return {}
    rows = (supabase.table("annual_records").select("*")
            .in_("year", year_ints).execute().data or [])
    result = {}
    for r in rows:
        r.setdefault("payments", [False] * 12)
        r.setdefault("down_payment_1", 0)
        r.setdefault("down_payment_2", 0)
        r.setdefault("down_payment_1_paid", False)
        r.setdefault("down_payment_2_paid", False)
        result[(int(r["year"]), int(r["member_id"]))] = r
    return result


def annual_settings_all(years=None):
    """Fetch yearly settings together instead of one query per year."""
    rows = supabase.table("annual_settings").select("*").execute().data or []
    wanted = None if years is None else {int(y) for y in years}
    result = {}
    for s in rows:
        y = int(s["year"])
        if wanted is None or y in wanted:
            result[y] = {
                "year": y,
                "monthly_amount": s.get("monthly_amount"),
                "down_payment_1_required": bool(s.get("down_payment_1_required", False)),
                "down_payment_1_amount": float(s.get("down_payment_1_amount") or 0),
                "down_payment_2_required": bool(s.get("down_payment_2_required", False)),
                "down_payment_2_amount": float(s.get("down_payment_2_amount") or 0),
                "mandatory_months": list(s.get("mandatory_months") or [True] * 12),
            }
    return result


def default_annual_setting(year):
    return {
        "year": int(year),
        "monthly_amount": None,
        "down_payment_1_required": False,
        "down_payment_1_amount": 0,
        "down_payment_2_required": False,
        "down_payment_2_amount": 0,
        "mandatory_months": [True] * 12,
    }


def annual_setting(year):
    """Return one year's settings. Used by write actions/fallback paths."""
    default = default_annual_setting(year)
    try:
        rows = (supabase.table("annual_settings").select("*")
                .eq("year", int(year)).limit(1).execute().data or [])
        if rows:
            s = rows[0]
            default.update({
                "monthly_amount": s.get("monthly_amount"),
                "down_payment_1_required": bool(s.get("down_payment_1_required", False)),
                "down_payment_1_amount": float(s.get("down_payment_1_amount") or 0),
                "down_payment_2_required": bool(s.get("down_payment_2_required", False)),
                "down_payment_2_amount": float(s.get("down_payment_2_amount") or 0),
                "mandatory_months": list(s.get("mandatory_months") or [True] * 12),
            })
    except Exception:
        pass
    return default


def year_summary(year, members, records, setting):
    total_paid = total_arrear = total_down = 0.0
    yi = int(year)
    for m in members:
        r = records.get((yi, int(m["id"])), {"year": yi, "member_id": m["id"], "payments": [False] * 12, "down_payment_1": 0, "down_payment_2": 0, "down_payment_1_paid": False, "down_payment_2_paid": False})
        paid, arrear, down = stats(r, m, setting)
        total_paid += paid; total_arrear += arrear; total_down += down
    return total_paid, total_arrear, total_down


def stats(rec, member, setting=None):
    setting = setting or annual_setting(rec["year"])
    pays = list(rec.get("payments") or [False] * 12)
    pays = (pays + [False] * 12)[:12]
    monthly_value = setting.get("monthly_amount")
    monthly = float(member.get("monthly") or 0) if monthly_value in (None, "") else float(monthly_value or 0)

    mandatory = list(setting.get("mandatory_months") or [True] * 12)
    mandatory = [(bool(x) if i < len(mandatory) else True) for i, x in enumerate((mandatory + [True] * 12)[:12])]
    mandatory_count = sum(mandatory)
    paid_mandatory_months = sum(bool(pays[i]) and mandatory[i] for i in range(12))
    paid_optional_months = sum(bool(pays[i]) and not mandatory[i] for i in range(12))

    # Every actual payment counts as deposited, including optional/advance months.
    paid = sum(bool(x) for x in pays) * monthly
    # Only unpaid Mandatory months create arrears. Optional unpaid months never do.
    arrear = (mandatory_count - paid_mandatory_months) * monthly

    dp1_amount = float(setting.get("down_payment_1_amount") or 0)
    dp2_amount = float(setting.get("down_payment_2_amount") or 0)
    dp1_required = bool(setting.get("down_payment_1_required"))
    dp2_required = bool(setting.get("down_payment_2_required"))
    dp1_paid = bool(rec.get("down_payment_1_paid"))
    dp2_paid = bool(rec.get("down_payment_2_paid"))

    if "down_payment_1_paid" not in rec and float(rec.get("down_payment_1") or 0) > 0:
        dp1_paid = True
    if "down_payment_2_paid" not in rec and float(rec.get("down_payment_2") or 0) > 0:
        dp2_paid = True

    dp1_paid_amount = dp1_amount if dp1_paid and dp1_amount > 0 else (float(rec.get("down_payment_1") or 0) if dp1_paid else 0)
    dp2_paid_amount = dp2_amount if dp2_paid and dp2_amount > 0 else (float(rec.get("down_payment_2") or 0) if dp2_paid else 0)
    paid += dp1_paid_amount + dp2_paid_amount
    if dp1_required and not dp1_paid:
        arrear += dp1_amount
    if dp2_required and not dp2_paid:
        arrear += dp2_amount

    down = dp1_paid_amount + dp2_paid_amount
    return paid, arrear, down


def yearly_member_totals(member_id, member, years=None, records=None, settings=None):
    """Calculate grand totals from already-fetched data when available."""
    years = years if years is not None else years_all()
    if records is None:
        records = records_for_years(years)
    if settings is None:
        try:
            settings = annual_settings_all(years)
        except Exception:
            settings = {}
    total_paid = total_arrear = total_down = 0.0
    for y in years:
        yi = int(y)
        r = records.get((yi, member_id), {
            "year": yi, "member_id": member_id, "payments": [False] * 12,
            "down_payment_1": 0, "down_payment_2": 0,
            "down_payment_1_paid": False, "down_payment_2_paid": False
        })
        setting = settings.get(yi) or default_annual_setting(yi)
        paid, arrear, down = stats(r, member, setting)
        total_paid += paid
        total_arrear += arrear
        total_down += down
    return total_paid, total_arrear, total_down


def upload_photo(file, member_id):
    if not file or not file.filename:
        return None
    ext = os.path.splitext(secure_filename(file.filename))[1].lower()
    if ext not in [".jpg", ".jpeg", ".png", ".webp"]:
        return None
    path = f"member_{member_id}{ext}"
    content_type = file.mimetype or "image/jpeg"
    supabase.storage.from_(BUCKET).upload(path, file.read(), {"content-type": content_type, "upsert": "true"})
    return supabase.storage.from_(BUCKET).get_public_url(path)


def upload_nominee_photo(file, member_id):
    if not file or not file.filename:
        return None
    ext = os.path.splitext(secure_filename(file.filename))[1].lower()
    if ext not in [".jpg", ".jpeg", ".png", ".webp"]:
        return None
    path = f"nominee_{member_id}{ext}"
    content_type = file.mimetype or "image/jpeg"
    supabase.storage.from_(BUCKET).upload(path, file.read(), {"content-type": content_type, "upsert": "true"})
    return supabase.storage.from_(BUCKET).get_public_url(path)


def bank_balance():
    """Return the current bank/cash balance from the fund_settings table."""
    try:
        rows = (supabase.table("fund_settings").select("bank_balance")
                .eq("id", 1).limit(1).execute().data or [])
        return float(rows[0].get("bank_balance") or 0) if rows else 0.0
    except Exception:
        return 0.0


def fdr_investments():
    try:
        return (supabase.table("fdr_investments").select("*")
                .eq("active", True).order("maturity_date").execute().data or [])
    except Exception:
        return []


def dps_accounts():
    try:
        return (supabase.table("dps_accounts").select("*")
                .eq("active", True).order("name").execute().data or [])
    except Exception:
        return []

def yearly_investment_summary(year):
    """Return DPS paid and FDR added amounts for one report year."""
    yi = int(year)
    dps_paid = 0.0
    fdr_added = 0.0
    try:
        payments = (supabase.table("dps_payments").select("dps_id,year,month")
                    .eq("year", yi).execute().data or [])
        if payments:
            ids = sorted({int(x["dps_id"]) for x in payments if x.get("dps_id") is not None})
            accounts = (supabase.table("dps_accounts").select("id,monthly_installment")
                        .in_("id", ids).execute().data or []) if ids else []
            amounts = {int(x["id"]): float(x.get("monthly_installment") or 0) for x in accounts}
            dps_paid = sum(amounts.get(int(x["dps_id"]), 0.0) for x in payments)
    except Exception:
        dps_paid = 0.0
    try:
        fdrs = (supabase.table("fdr_investments").select("amount,created_at")
                .eq("active", True).execute().data or [])
        for x in fdrs:
            created = str(x.get("created_at") or "")
            if created[:4] == str(yi):
                fdr_added += float(x.get("amount") or 0)
    except Exception:
        fdr_added = 0.0
    return dps_paid, fdr_added

def investment_settings():
    """Return investment/account-statement settings used by the private dashboard."""
    defaults = {"id": 1, "land_purchase_amount": 0.0, "statement_balance": 0.0}
    try:
        rows = (supabase.table("investment_settings").select("*")
                .eq("id", 1).limit(1).execute().data or [])
        if rows:
            row = rows[0]
            defaults["land_purchase_amount"] = float(row.get("land_purchase_amount") or 0)
            defaults["statement_balance"] = float(row.get("statement_balance") or 0)
    except Exception:
        pass
    return defaults


def dps_paid_months(dps_id, years):
    """Return {year: [12 booleans]} for DPS installments already deducted."""
    result = {int(y): [False] * 12 for y in years}
    if not years:
        return result
    try:
        rows = (supabase.table("dps_payments").select("year,month")
                .eq("dps_id", int(dps_id)).in_("year", [int(y) for y in years]).execute().data or [])
        for row in rows:
            y, m = int(row["year"]), int(row["month"])
            if y in result and 1 <= m <= 12:
                result[y][m-1] = True
    except Exception:
        pass
    return result


def enrich_dps_accounts(dps_list, years):
    total = 0.0
    enriched = []
    for d in dps_list:
        item = dict(d)
        paid_months = dps_paid_months(d["id"], years)
        item["paid_months"] = paid_months
        installment = float(d.get("monthly_installment") or 0)
        item["paid_amount"] = sum(sum(months) * installment for months in paid_months.values())
        total += item["paid_amount"]
        enriched.append(item)
    return enriched, total


def comments_for(member_id):
    return (supabase.table("comments").select("*").eq("member_id", member_id)
            .order("created_at", desc=True).execute().data or [])



def _site_setting_rows():
    try:
        return supabase.table("site_settings").select("key,value").execute().data or []
    except Exception:
        return []

def _site_value(key, default=""):
    for row in _site_setting_rows():
        if row.get("key") == key:
            return row.get("value") or default
    return default

def save_extra_site_content(values):
    """Persist editable site settings one key at a time."""
    for key, value in values.items():
        supabase.table("site_settings").upsert({
            "key": key,
            "value": (value or "").strip()[:5000],
            "updated_at": datetime.now(timezone.utc).isoformat()
        }, on_conflict="key").execute()

def committee_all():
    try:
        return supabase.table("committee").select("*").eq("active", True).order("sort_order").order("id").execute().data or []
    except Exception:
        return []

def meetings_all():
    try:
        return supabase.table("meetings").select("*").order("meeting_date", desc=True).order("id", desc=True).execute().data or []
    except Exception:
        return []

def gallery_all(visibility=None):
    try:
        q = supabase.table("gallery_photos").select("*").order("created_at", desc=True)
        if visibility:
            q = q.eq("visibility", visibility)
        return q.execute().data or []
    except Exception:
        return []

def optimize_image(file, max_side=1600, quality=78):
    """Return compact WebP bytes for an uploaded image."""
    if not file or not file.filename:
        return None
    try:
        file.stream.seek(0)
        im = Image.open(file.stream)
        im = im.convert("RGB")
        im.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
        bio = io.BytesIO()
        im.save(bio, format="WEBP", quality=quality, method=6)
        return bio.getvalue()
    except Exception:
        app.logger.exception("Image optimization failed")
        return None

def upload_site_image(file, path_prefix, max_side=1600, quality=78):
    """Upload site-managed images to the dedicated public site-assets bucket."""
    data = optimize_image(file, max_side=max_side, quality=quality)
    if not data:
        return None
    ensure_site_bucket()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S%f")
    path = f"{path_prefix}/{stamp}.webp"
    try:
        supabase.storage.from_(SITE_BUCKET).upload(
            path, data, {"content-type": "image/webp", "upsert": "false"}
        )
        return supabase.storage.from_(SITE_BUCKET).get_public_url(path)
    except Exception as exc:
        app.logger.exception("Site image upload failed: %s", exc)
        return None

def add_gallery_photo(file, title, description, album, year, visibility):
    url = upload_site_image(file, "gallery", max_side=1600, quality=78)
    if not url:
        return False
    supabase.table("gallery_photos").insert({
        "title": title[:150], "description": description[:1000],
        "album": album[:100], "year": int(year) if str(year).isdigit() else None,
        "visibility": visibility if visibility in ("public", "member") else "public",
        "image_url": url
    }).execute()
    return True

def get_site_content():
    defaults = {
        "home_title": "সম্মিলিত প্রয়াস",
        "home_purpose_title": "আমাদের উদ্দেশ্য",
        "home_purpose_text": "সমিতির সদস্যদের সম্মিলিত সঞ্চয়, পারস্পরিক সহযোগিতা এবং ভবিষ্যৎ ফ্ল্যাট নির্মাণ প্রকল্প বাস্তবায়নের লক্ষ্যে এই উদ্যোগ পরিচালিত হচ্ছে।",
        "about_title": "About",
        "about_text": "সম্মিলিত প্রয়াসের উদ্দেশ্য, কার্যক্রম ও সদস্যদের পারস্পরিক সহযোগিতার সংক্ষিপ্ত পরিচিতি এখানে থাকবে।",
        "address_text": "",
        "social_activity_text": "",
        "home_background_url": "",
        "private_background_url": "",
    }
    try:
        rows = supabase.table("site_settings").select("key,value").execute().data or []
        values = {r.get("key"): r.get("value", "") for r in rows}
        return {k: values.get(k, v) or v for k, v in defaults.items()}
    except Exception:
        return defaults


@app.context_processor
def inject_site_content():
    """Make site_content (including background image URLs) available to every
    template automatically, even routes that don't explicitly pass it."""
    try:
        return {"site_content": get_site_content()}
    except Exception:
        return {"site_content": {}}


# ---------------------------------------------------------------------------
# Email payment reminders.
# Reuses the same generic site_settings key/value table as get_site_content()
# above, so no new database table or migration is needed.
# ---------------------------------------------------------------------------

REMINDER_DEFAULTS = {"reminder_enabled": "0", "reminder_day": "10", "reminder_last_sent": "",
                     "congrats_enabled": "1", "reminder_last_auto_month": "",
                     "mail_last_run": "", "mail_last_error": ""}


def get_reminder_settings():
    try:
        rows = (supabase.table("site_settings").select("key,value")
                .in_("key", list(REMINDER_DEFAULTS.keys())).execute().data or [])
        values = {r.get("key"): r.get("value", "") for r in rows}
    except Exception:
        values = {}
    merged = {k: values.get(k) or v for k, v in REMINDER_DEFAULTS.items()}
    return {
        "enabled": merged["reminder_enabled"] == "1",
        "day": max(1, min(28, int(merged["reminder_day"] or 10))),
        "last_sent": merged["reminder_last_sent"],
        "congrats_enabled": merged["congrats_enabled"] == "1",
        "last_auto_month": merged["reminder_last_auto_month"],
        "last_run": merged["mail_last_run"],
        "last_error": merged["mail_last_error"],
    }


def set_reminder_setting(key, value):
    now = datetime.now(timezone.utc).isoformat()
    supabase.table("site_settings").upsert(
        {"key": key, "value": str(value), "updated_at": now}, on_conflict="key"
    ).execute()


def _members_with_arrear_status():
    """Shared lookup: for every active member with a Personal Email, compute
    their all-time paid/arrear totals once. Used by both the overdue-reminder
    list and the zero-arrear congratulations list."""
    years = years_all()
    if not years:
        return []
    members = [m for m in members_all() if m.get("active", True) and (m.get("personal_email") or "").strip()]
    if not members:
        return []
    all_records = records_for_years(years)
    try:
        settings = annual_settings_all(years)
    except Exception:
        settings = {}
    result = []
    for m in members:
        grand_paid, grand_arrear, _grand_down = yearly_member_totals(
            m["id"], m, years=years, records=all_records, settings=settings
        )
        result.append({"member": m, "email": m["personal_email"].strip(),
                        "paid": grand_paid, "arrear": grand_arrear})
    return result


def overdue_members_for_reminder():
    """Active members with a Personal Email and a positive all-time arrear."""
    return [row for row in _members_with_arrear_status() if row["arrear"] > 0]


def fully_paid_members_for_congrats():
    """Active members with a Personal Email, some payment history, and zero
    all-time arrear — eligible for a "thank you / all paid up" email."""
    return [row for row in _members_with_arrear_status() if row["arrear"] <= 0 and row["paid"] > 0]


# ---------------------------------------------------------------------------
# Mail transport layer (v6.6.7)
# Supports three ways to send mail:
#   1. Brevo HTTPS API      (BREVO_API_KEY)   -> works on Render Free (port 443)
#   2. Resend HTTPS API     (RESEND_API_KEY)  -> works on Render Free (port 443)
#   3. Classic SMTP         (SMTP_HOST/USER/PASSWORD) -> port 587/465 are BLOCKED
#      on Render Free web services, so use it only on paid plans/VPS, or use an
#      SMTP provider that offers port 2525.
# ---------------------------------------------------------------------------

MAIL_TIMEOUT = 20
REMINDER_SEND_HOUR = int(os.environ.get("REMINDER_SEND_HOUR", "9") or 9)


def _env(name, default=""):
    return (os.environ.get(name, default) or "").strip()


def get_mail_config():
    """Returns a dict describing the active transport, or None if nothing is set."""
    from_name = _env("SMTP_FROM_NAME", "সম্মিলিত প্রয়াস") or "সম্মিলিত প্রয়াস"
    from_email = _env("MAIL_FROM_EMAIL") or _env("SMTP_FROM_EMAIL") or _env("SMTP_USER")

    if _env("BREVO_API_KEY"):
        return {"kind": "brevo", "label": "Brevo API (HTTPS)", "api_key": _env("BREVO_API_KEY"),
                "from_email": from_email, "from_name": from_name}
    if _env("RESEND_API_KEY"):
        return {"kind": "resend", "label": "Resend API (HTTPS)", "api_key": _env("RESEND_API_KEY"),
                "from_email": from_email, "from_name": from_name}

    host, user = _env("SMTP_HOST"), _env("SMTP_USER")
    # Gmail shows app passwords as "abcd efgh ijkl mnop" - remove every space.
    password = "".join(_env("SMTP_PASSWORD").split())
    if host and user and password:
        try:
            port = int(_env("SMTP_PORT", "587") or 587)
        except ValueError:
            port = 587
        security = _env("SMTP_SECURITY").lower()  # "", starttls, ssl, none
        if security not in ("starttls", "ssl", "none"):
            security = "ssl" if port == 465 else "starttls"
        return {"kind": "smtp", "label": f"SMTP ({host}:{port}, {security})", "host": host,
                "port": port, "user": user, "password": password, "security": security,
                "from_email": from_email or user, "from_name": from_name}
    return None


def _build_message(cfg, to_email, subject, body):
    msg = MIMEText(body, "plain", "utf-8")
    msg["Subject"] = subject
    msg["From"] = formataddr((cfg["from_name"], cfg["from_email"]))
    msg["To"] = to_email
    return msg


class _SmtpMailer:
    def __init__(self, cfg):
        self.cfg = cfg
        ctx = ssl.create_default_context()
        if cfg["security"] == "ssl":
            self.conn = smtplib.SMTP_SSL(cfg["host"], cfg["port"], timeout=MAIL_TIMEOUT, context=ctx)
            self.conn.ehlo()
        else:
            self.conn = smtplib.SMTP(cfg["host"], cfg["port"], timeout=MAIL_TIMEOUT)
            self.conn.ehlo()
            if cfg["security"] == "starttls":
                self.conn.starttls(context=ctx)
                self.conn.ehlo()
        self.conn.login(cfg["user"], cfg["password"])

    def send(self, to_email, subject, body):
        msg = _build_message(self.cfg, to_email, subject, body)
        self.conn.sendmail(self.cfg["from_email"], [to_email], msg.as_bytes())

    def close(self):
        try:
            self.conn.quit()
        except Exception:
            pass


def _http_post_json(url, headers, payload):
    data = json.dumps(payload).encode("utf-8")
    hdrs = {"Content-Type": "application/json", "Accept": "application/json",
            "User-Agent": "sommilito-mailer/1.0"}
    hdrs.update(headers)
    req = urllib.request.Request(url, data=data, headers=hdrs, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=MAIL_TIMEOUT) as resp:
            return resp.status, resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:400]
        raise RuntimeError(f"HTTP {exc.code}: {detail}")


class _BrevoMailer:
    def __init__(self, cfg):
        if not cfg["from_email"]:
            raise RuntimeError("MAIL_FROM_EMAIL সেট করা নেই (Brevo-তে Verified Sender Email দিন)।")
        self.cfg = cfg

    def send(self, to_email, subject, body):
        _http_post_json("https://api.brevo.com/v3/smtp/email", {"api-key": self.cfg["api_key"]}, {
            "sender": {"name": self.cfg["from_name"], "email": self.cfg["from_email"]},
            "to": [{"email": to_email}],
            "subject": subject,
            "textContent": body,
        })

    def close(self):
        pass


class _ResendMailer:
    def __init__(self, cfg):
        if not cfg["from_email"]:
            raise RuntimeError("MAIL_FROM_EMAIL সেট করা নেই (Resend-এ Verified Domain-এর Email দিন)।")
        self.cfg = cfg

    def send(self, to_email, subject, body):
        _http_post_json("https://api.resend.com/emails",
                        {"Authorization": f"Bearer {self.cfg['api_key']}"}, {
            "from": formataddr((self.cfg["from_name"], self.cfg["from_email"])),
            "to": [to_email],
            "subject": subject,
            "text": body,
        })

    def close(self):
        pass


def open_mailer(cfg):
    return {"smtp": _SmtpMailer, "brevo": _BrevoMailer, "resend": _ResendMailer}[cfg["kind"]](cfg)


def describe_mail_error(exc, cfg=None):
    """Turns a low-level mail exception into a clear, actionable Bangla message."""
    kind = (cfg or {}).get("kind")
    raw = f"{type(exc).__name__}: {exc}"
    if isinstance(exc, smtplib.SMTPAuthenticationError):
        return ("SMTP লগইন ব্যর্থ — Username/Password ভুল। Gmail হলে সাধারণ পাসওয়ার্ড চলবে না, "
                "২-ধাপ যাচাই চালু করে 16-অক্ষরের App Password ব্যবহার করুন। (" + raw + ")")
    if kind == "smtp" and isinstance(exc, (socket.timeout, TimeoutError, ConnectionRefusedError,
                                           socket.gaierror, OSError)) and not isinstance(exc, smtplib.SMTPException):
        extra = ""
        if os.environ.get("RENDER"):
            extra = (" আপনার সার্ভার Render — Render-এর Free Web Service-এ SMTP পোর্ট (25/465/587) ব্লক করা থাকে। "
                     "সমাধান: BREVO_API_KEY (HTTPS API) ব্যবহার করুন।")
        return f"SMTP সার্ভারে সংযোগ হয়নি (পোর্ট ব্লক/টাইমআউট/ভুল Host বা Port)।{extra} ({raw})"
    if kind in ("brevo", "resend") and "HTTP 401" in raw:
        return "API Key ভুল বা মেয়াদোত্তীর্ণ। (" + raw + ")"
    if kind == "brevo" and "HTTP 400" in raw:
        return "Brevo-তে Sender Email Verified নয় বা অনুরোধ ভুল। Brevo → Senders থেকে MAIL_FROM_EMAIL verify করুন। (" + raw + ")"
    if kind == "resend" and ("HTTP 403" in raw or "HTTP 422" in raw):
        return "Resend-এ Domain/Sender Verified নয়। (" + raw + ")"
    return raw


def mail_diagnostics():
    cfg = get_mail_config()
    warnings = []
    if not cfg:
        warnings.append("কোনো Mail Transport কনফিগার করা নেই। BREVO_API_KEY (সুপারিশকৃত) বা SMTP_HOST/SMTP_USER/SMTP_PASSWORD সেট করুন।")
    elif cfg["kind"] == "smtp" and os.environ.get("RENDER") and cfg["port"] in (25, 465, 587):
        warnings.append(f"⚠ Render-এ SMTP পোর্ট {cfg['port']} ব্লক থাকতে পারে (বিশেষত Free Plan-এ)। "
                        "কাজ না করলে BREVO_API_KEY ব্যবহার করুন অথবা SMTP_PORT=2525 (যদি Provider সাপোর্ট করে)।")
    if cfg and not cfg.get("from_email"):
        warnings.append("Sender Email (MAIL_FROM_EMAIL) সেট করা নেই।")
    if not _env("CRON_SECRET"):
        warnings.append("CRON_SECRET সেট নেই — তাই বাহ্যিক Cron URL বন্ধ। Free Hosting ঘুমিয়ে গেলে স্বয়ংক্রিয় Email নির্ভরযোগ্য হবে না।")
    return {
        "active": cfg["label"] if cfg else "কনফিগার করা নেই",
        "ok": bool(cfg and cfg.get("from_email")),
        "from_email": (cfg or {}).get("from_email", ""),
        "env": {name: bool(_env(name)) for name in
                ("BREVO_API_KEY", "RESEND_API_KEY", "MAIL_FROM_EMAIL", "SMTP_HOST", "SMTP_PORT",
                 "SMTP_USER", "SMTP_PASSWORD", "SMTP_FROM_EMAIL", "CRON_SECRET")},
        "warnings": warnings,
        "cron_enabled": bool(_env("CRON_SECRET")),
        "on_render": bool(os.environ.get("RENDER")),
    }


def _record_mail_run(source, result, sent_any):
    try:
        stamp = local_now().strftime("%Y-%m-%d %H:%M")
        summary = (f"{stamp} ({source}) — Reminder {result['reminder_sent']}/{result['reminder_total']}, "
                   f"অভিনন্দন {result['congrats_sent']}/{result['congrats_total']}, ব্যর্থ {result['failed']}")
        set_reminder_setting("mail_last_run", summary)
        set_reminder_setting("mail_last_error", result["error"] or "")
    except Exception:
        app.logger.exception("Could not record mail run status")


def _reminder_body(member_name, arrear_amount):
    return (
        f"প্রিয় {member_name},\n\n"
        f"সম্মিলিত প্রয়াস সমিতির হিসাব অনুযায়ী আপনার বিগত কিছু মাসের চাঁদা এখনও বকেয়া রয়েছে।\n"
        f"সর্বমোট বকেয়ার পরিমাণ: {arrear_amount:,.0f} ৳\n\n"
        f"অনুগ্রহ করে যত দ্রুত সম্ভব বকেয়া চাঁদা পরিশোধ করার অনুরোধ করা হলো। বিস্তারিত হিসাব দেখতে ওয়েবসাইটে আপনার নিজের প্রোফাইলে লগইন করুন।\n\n"
        f"ধন্যবাদান্তে,\nসম্মিলিত প্রয়াস কমিটি"
    )


def _congrats_body(member_name):
    return (
        f"প্রিয় {member_name},\n\n"
        f"সম্মিলিত প্রয়াস সমিতির হিসাব অনুযায়ী আপনার সব চাঁদা হালনাগাদ পরিশোধিত আছে — কোনো বকেয়া নেই। ✅\n\n"
        f"নিয়মিত ও সময়মতো চাঁদা পরিশোধ করে সমিতিকে সহযোগিতা করার জন্য আপনাকে আন্তরিক ধন্যবাদ ও অভিনন্দন। আপনার এই ধারাবাহিকতা সমিতির সবার জন্য অনুপ্রেরণাদায়ক।\n\n"
        f"শুভকামনান্তে,\nসম্মিলিত প্রয়াস কমিটি"
    )


REMINDER_SUBJECT = "সম্মিলিত প্রয়াস — বকেয়া চাঁদা পরিশোধের অনুরোধ"
CONGRATS_SUBJECT = "সম্মিলিত প্রয়াস — আপনার সব চাঁদা হালনাগাদ, ধন্যবাদ! 🎉"


def send_test_email(to_email):
    """Sends one test message and returns (ok, message). Never raises."""
    cfg = get_mail_config()
    if not cfg:
        return False, "কোনো Mail Transport কনফিগার করা নেই।"
    mailer = None
    try:
        mailer = open_mailer(cfg)
        mailer.send(to_email, "সম্মিলিত প্রয়াস — Test Email",
                    "এটি একটি টেস্ট ইমেইল। এটি পেলে আপনার Email সেটিংস সঠিকভাবে কাজ করছে। ✅")
        return True, f"Test Email পাঠানো হয়েছে ({cfg['label']}) → {to_email}"
    except Exception as exc:
        app.logger.exception("Test email failed")
        return False, describe_mail_error(exc, cfg)
    finally:
        if mailer:
            mailer.close()


def send_payment_reminder_emails(source="manual"):
    """Sends overdue-balance reminders to members with an arrear, and (if
    enabled) a thank-you/congratulations email to members who are fully
    paid up. Returns a dict with counts and an error message if any."""
    result = {"reminder_sent": 0, "reminder_total": 0, "congrats_sent": 0,
              "congrats_total": 0, "failed": 0, "error": None}
    cfg = get_mail_config()
    if not cfg:
        result["error"] = "Mail সেটিংস কনফিগার করা নেই (BREVO_API_KEY বা SMTP_HOST/SMTP_USER/SMTP_PASSWORD)।"
        _record_mail_run(source, result, False)
        return result

    settings = get_reminder_settings()
    overdue = overdue_members_for_reminder()
    congrats = fully_paid_members_for_congrats() if settings["congrats_enabled"] else []
    result["reminder_total"] = len(overdue)
    result["congrats_total"] = len(congrats)

    if not overdue and not congrats:
        set_reminder_setting("reminder_last_sent", local_now().date().isoformat())
        _record_mail_run(source, result, False)
        return result

    mailer = None
    last_error = None
    try:
        mailer = open_mailer(cfg)
        for row in overdue:
            try:
                mailer.send(row["email"], REMINDER_SUBJECT, _reminder_body(row["member"]["name"], row["arrear"]))
                result["reminder_sent"] += 1
            except Exception as exc:
                result["failed"] += 1
                last_error = describe_mail_error(exc, cfg)
                app.logger.exception("Reminder email failed for %s", row.get("email"))
        for row in congrats:
            try:
                mailer.send(row["email"], CONGRATS_SUBJECT, _congrats_body(row["member"]["name"]))
                result["congrats_sent"] += 1
            except Exception as exc:
                result["failed"] += 1
                last_error = describe_mail_error(exc, cfg)
                app.logger.exception("Congrats email failed for %s", row.get("email"))
    except Exception as exc:
        app.logger.exception("Mail connection failed for payment emails")
        result["error"] = f"Mail সংযোগ ব্যর্থ হয়েছে: {describe_mail_error(exc, cfg)}"
        _record_mail_run(source, result, False)
        return result
    finally:
        if mailer:
            mailer.close()

    sent_any = (result["reminder_sent"] + result["congrats_sent"]) > 0
    if not sent_any and result["failed"]:
        result["error"] = f"কোনো Email পাঠানো যায়নি: {last_error}"
    elif result["failed"]:
        result["error"] = f"{result['failed']}টি Email ব্যর্থ হয়েছে: {last_error}"
    if sent_any:
        set_reminder_setting("reminder_last_sent", local_now().date().isoformat())
    _record_mail_run(source, result, sent_any)
    return result


def check_and_send_scheduled_reminders():
    """Idempotent monthly check. Safe to call as often as you like (hourly
    scheduler, external cron ping, server wake-up). It sends only when:
      - reminders are enabled,
      - local time (Asia/Dhaka) is past REMINDER_SEND_HOUR,
      - today's day-of-month >= the configured day (so a sleeping/late server
        still catches up later in the same month),
      - the automatic run has not already succeeded this month."""
    try:
        try:
            payments.push_reminder_tick()      # monthly "dues" push to phones (own on/off + day setting)
        except Exception:
            app.logger.exception("push reminder hook failed")
        settings = get_reminder_settings()
        if not settings["enabled"]:
            return {"status": "disabled"}
        now = local_now()
        if now.hour < REMINDER_SEND_HOUR:
            return {"status": "too_early"}
        if now.day < settings["day"]:
            return {"status": "not_yet"}
        month_key = now.strftime("%Y-%m")
        if settings["last_auto_month"] == month_key:
            return {"status": "already_sent_this_month"}
        # Claim the month first so parallel workers/requests don't double-send.
        set_reminder_setting("reminder_last_auto_month", month_key)
        result = send_payment_reminder_emails(source="auto")
        if (result["reminder_sent"] + result["congrats_sent"]) == 0 and \
                (result["reminder_total"] + result["congrats_total"]) > 0:
            # Nothing went out although someone was due: release the claim so
            # the next hourly/cron run retries.
            set_reminder_setting("reminder_last_auto_month", "")
        return {"status": "ran", "result": result}
    except Exception:
        app.logger.exception("Scheduled payment reminder run failed")
        return {"status": "error"}


def _acquire_scheduler_lock():
    """Only one gunicorn worker should run the in-process scheduler."""
    try:
        import fcntl
        lock_path = os.path.join(tempfile.gettempdir(), "sommilito_reminder_scheduler.lock")
        handle = open(lock_path, "w")
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        globals()["_SCHEDULER_LOCK_HANDLE"] = handle  # keep it open for the process lifetime
        return True
    except ImportError:
        return True   # non-POSIX (Windows dev machine)
    except Exception:
        return False


def start_reminder_scheduler():
    if os.environ.get("DISABLE_REMINDER_SCHEDULER") == "1":
        return
    if not _acquire_scheduler_lock():
        return
    try:
        from apscheduler.schedulers.background import BackgroundScheduler
        scheduler = BackgroundScheduler(daemon=True)
        # Hourly (+ one run shortly after boot) instead of a single 09:00 run,
        # so a server that was asleep at 09:00 still catches up.
        scheduler.add_job(check_and_send_scheduled_reminders, "interval", minutes=60,
                          next_run_time=datetime.now(timezone.utc) + timedelta(minutes=2),
                          max_instances=1, coalesce=True)
        scheduler.start()
    except Exception:
        app.logger.exception("Could not start payment reminder scheduler")


start_reminder_scheduler()


def save_site_content(home_title, purpose_title, purpose_text):
    values = {"home_title": home_title.strip()[:150], "home_purpose_title": purpose_title.strip()[:150], "home_purpose_text": purpose_text.strip()[:2000]}
    for key, value in values.items():
        supabase.table("site_settings").upsert({"key": key, "value": value, "updated_at": datetime.now(timezone.utc).isoformat()}, on_conflict="key").execute()


def _site_settings_schema():
    """Detect whether site_settings is the original key/value table or a
    legacy column-based table. Returns a sample row and mode."""
    try:
        rows = supabase.table("site_settings").select("*").limit(1).execute().data or []
        if rows and ("key" in rows[0] and "value" in rows[0]):
            return "kv", rows[0]
        if rows and ("member_email" in rows[0] or "member_password_hash" in rows[0] or "member_password_hasl" in rows[0]):
            return "columns", rows[0]
    except Exception:
        pass
    return "kv", {}


def get_setting(key, default=""):
    if key not in ("member_email", "member_password_hash", "member_password_hasl"):
        return default
    try:
        mode, sample = _site_settings_schema()
        if mode == "kv":
            rows = (supabase.table("site_settings").select("key,value")
                    .eq("key", key).limit(1).execute().data or [])
            if rows:
                return rows[0].get("value") or default
            # Support old typo if a key was stored under it.
            if key == "member_password_hash":
                rows = (supabase.table("site_settings").select("key,value")
                        .eq("key", "member_password_hasl").limit(1).execute().data or [])
                return rows[0].get("value") or default if rows else default
            return default
        row = sample or {}
        if key == "member_password_hash":
            return row.get("member_password_hash") or row.get("member_password_hasl") or default
        return row.get(key) or default
    except Exception:
        return default


def set_setting(key, value):
    if key not in ("member_email", "member_password_hash", "member_password_hasl"):
        return
    mode, sample = _site_settings_schema()
    now = datetime.now(timezone.utc).isoformat()
    if mode == "kv":
        supabase.table("site_settings").upsert({
            "key": key, "value": value, "updated_at": now
        }, on_conflict="key").execute()
        return
    # Legacy column-based schema.
    column = "member_password_hash" if key == "member_password_hash" and "member_password_hash" in sample else (
        "member_password_hasl" if key.startswith("member_password_") else key
    )
    rows = (supabase.table("site_settings").select("id").order("id", desc=True).limit(1).execute().data or [])
    payload = {column: value, "updated_at": now}
    if rows:
        supabase.table("site_settings").update(payload).eq("id", rows[0]["id"]).execute()
    else:
        supabase.table("site_settings").insert(payload).execute()


def member_credentials():
    """Read common member login settings across old and new deployments."""
    try:
        mode, sample = _site_settings_schema()
        if mode == "kv":
            rows = supabase.table("site_settings").select("key,value").execute().data or []
            values = {r.get("key"): r.get("value") for r in rows}
            return (
                (values.get("member_email") or MEMBER_EMAIL_DEFAULT).strip(),
                values.get("member_password_hash") or values.get("member_password_hasl") or ""
            )
        row = sample or {}
        return (
            (row.get("member_email") or MEMBER_EMAIL_DEFAULT).strip(),
            row.get("member_password_hash") or row.get("member_password_hasl") or ""
        )
    except Exception:
        return MEMBER_EMAIL_DEFAULT.strip(), ""


def member_required(fn):
    @wraps(fn)
    def w(*a, **kw):
        if not (session.get("member") or session.get("admin")):
            return redirect(url_for("member_login", next=request.path))
        return fn(*a, **kw)
    return w


@app.route("/")
def index():
    """Public home page plus private financial dashboard after login."""
    all_notices = (supabase.table("notices").select("*")
                   .order("pinned", desc=True).order("created_at", desc=True).execute().data or [])
    now_utc = datetime.now(timezone.utc)
    for n in all_notices:
        try:
            raw = str(n.get("created_at") or "").replace("Z", "+00:00")
            created = datetime.fromisoformat(raw)
            if created.tzinfo is None:
                created = created.replace(tzinfo=timezone.utc)
            n["is_new"] = (now_utc - created).total_seconds() <= 7 * 24 * 3600
        except Exception:
            n["is_new"] = False
    public_notices = [n for n in all_notices if (n.get("audience") or "public") == "public"]
    member_notices = [n for n in all_notices if (n.get("audience") or "public") == "member"]
    site_content = get_site_content()
    logged_member = bool(session.get("member") or session.get("admin"))

    # Public "wow" stats for the animated hero counters. No financial figures
    # here (those stay private, inside the members-only dashboard below).
    try:
        all_years = years_all()
        public_active_member_count = len([m for m in members_all() if m.get("active", True)])
        public_founding_year = min(int(y) for y in all_years) if all_years else datetime.now().year
        public_years_running = max(1, datetime.now().year - public_founding_year + 1)
    except Exception:
        public_active_member_count = 0
        public_founding_year = datetime.now().year
        public_years_running = 1

    dashboard = None

    if logged_member:
        years = years_all()
        active_members = [m for m in members_all() if m.get("active", True)]
        all_records = records_for_years(years)
        settings = annual_settings_all(years)
        year_summaries = []
        for y in years:
            yp, ya, yd = year_summary(y, active_members, all_records, settings.get(int(y)) or default_annual_setting(y))
            year_summaries.append({"year": int(y), "paid": yp, "arrear": ya, "down": yd})
        grand_paid = sum(x["paid"] for x in year_summaries)
        grand_arrear = sum(x["arrear"] for x in year_summaries)
        fdrs = fdr_investments()
        dps_raw = dps_accounts()
        dps, total_dps_paid = enrich_dps_accounts(dps_raw, years)
        inv = investment_settings()
        total_fdr = sum(float(x.get("amount") or 0) for x in fdrs)
        land = float(inv["land_purchase_amount"])
        total_invested = land + total_fdr + total_dps_paid
        current_balance = grand_paid - total_invested
        statement_balance = float(inv["statement_balance"])
        profit = statement_balance - current_balance
        dashboard = {"years": years, "year_summaries": year_summaries,
                     "grand_paid": grand_paid, "grand_arrear": grand_arrear,
                     "fdrs": fdrs, "dps": dps, "land_purchase_amount": land,
                     "total_fdr": total_fdr, "total_dps_paid": total_dps_paid,
                     "total_invested": total_invested, "current_balance": current_balance,
                     "statement_balance": statement_balance, "profit": profit,
                     "is_admin": bool(session.get("admin"))}
    active_members = []
    if logged_member:
        active_members = [m for m in members_all() if m.get("active", True)]
        # Reuse the records/settings already fetched for the dashboard so the
        # member list does not create one database query per member/year.
        member_list = []
        for m in active_members:
            item = dict(m)
            item["year_summaries"] = []
            for y in years:
                yi = int(y)
                setting = settings.get(yi) or default_annual_setting(yi)
                rec = all_records.get((yi, int(m["id"])), {
                    "year": yi, "member_id": m["id"], "payments": [False] * 12,
                    "down_payment_1": 0, "down_payment_2": 0,
                    "down_payment_1_paid": False, "down_payment_2_paid": False
                })
                paid, arrear, _ = stats(rec, m, setting)
                mand = list(setting.get("mandatory_months") or [True] * 12)
                mand = [(bool(x) if i < len(mand) else True) for i, x in enumerate((mand + [True] * 12)[:12])]
                pays = ((list(rec.get("payments") or []) + [False] * 12)[:12])
                mand_total = sum(mand)
                mand_paid = sum(1 for i in range(12) if mand[i] and pays[i])
                pct = int(round(mand_paid * 100 / mand_total)) if mand_total else 0
                item["year_summaries"].append({"year": yi, "paid": paid, "arrear": arrear,
                                               "mand_paid": mand_paid, "mand_total": mand_total, "pct": pct})
            member_list.append(item)
        active_members = member_list
    committee = committee_all() if logged_member else []
    meetings = meetings_all() if logged_member else []
    public_gallery = gallery_all("public")
    hero_images = [g["image_url"] for g in public_gallery if g.get("image_url")][:5]
    member_gallery = gallery_all("member") if logged_member else []
    return render_template("index.html", logged_member=logged_member,
                           active_members=active_members, admin=session.get("admin", False),
                           dashboard=dashboard, site_content=site_content,
                           public_notices=public_notices, member_notices=member_notices,
                           committee=committee, meetings=meetings,
                           public_gallery=public_gallery, member_gallery=member_gallery,
                           hero_images=hero_images,
                           public_active_member_count=public_active_member_count,
                           public_founding_year=public_founding_year,
                           public_years_running=public_years_running,
                           constitution=get_constitution_document())


@app.route("/member/<int:member_id>")
@member_required
def member(member_id):
    m = member_by_id(member_id)
    if not m:
        abort(404)
    years = years_all()
    if not years:
        abort(500, "No years found in database.")
    year = request.args.get("year", years[0])
    if year not in years:
        year = years[0]

    # One bulk request gets this member's records for every year.
    all_records = records_for_years(years)
    try:
        settings = annual_settings_all(years)
    except Exception:
        settings = {}
    yi = int(year)
    r = all_records.get((yi, member_id), {
        "year": yi, "member_id": member_id, "payments": [False] * 12,
        "down_payment_1": 0, "down_payment_2": 0,
        "down_payment_1_paid": False, "down_payment_2_paid": False
    })
    setting = settings.get(yi) or annual_setting(year)
    paid, arrear, down = stats(r, m, setting)
    grand_paid, grand_arrear, grand_down = yearly_member_totals(
        member_id, m, years=years, records=all_records, settings=settings
    )
    member_year_summaries = []
    for y in years:
        y_i = int(y)
        y_setting = settings.get(y_i) or default_annual_setting(y_i)
        y_rec = all_records.get((y_i, member_id), {
            "year": y_i, "member_id": member_id, "payments": [False] * 12,
            "down_payment_1": 0, "down_payment_2": 0,
            "down_payment_1_paid": False, "down_payment_2_paid": False
        })
        y_paid, y_arrear, _y_down = stats(y_rec, m, y_setting)
        member_year_summaries.append({"year": y_i, "paid": y_paid, "arrear": y_arrear})

    # "Zero Arrear" streak badge — a little positive reinforcement for members
    # who are fully paid up.
    zero_arrear_badge = None
    arrear_badge_kind = "ok"
    sorted_summaries = sorted(member_year_summaries, key=lambda x: x["year"])
    due_years = [x for x in sorted_summaries if x["arrear"] > 0]
    if due_years:
        total_due = sum(x["arrear"] for x in due_years)
        parts = ", ".join("{} সালে {:,.0f} ৳".format(x["year"], x["arrear"]) for x in due_years)
        zero_arrear_badge = "⚠️ মোট বকেয়া {:,.0f} ৳ ({})".format(total_due, parts)
        arrear_badge_kind = "due"
    elif any(x["paid"] > 0 for x in sorted_summaries):
        zero_arrear_badge = "সব বছরের চাঁদা পরিশোধিত — কোনো বকেয়া নেই ✅"

    # Milestone timeline: association founding year + recorded meetings,
    # sorted chronologically (moved here from the home page per request).
    milestones = []
    if years:
        founding_year = min(int(y) for y in years)
        milestones.append({"date": f"{founding_year}-01-01",
                            "label": f"{founding_year} \u09b8\u09be\u09b2\u09c7 \u09b8\u09ae\u09bf\u09a4\u09bf\u09b0 \u099a\u09be\u0981\u09a6\u09be \u0986\u09a6\u09be\u09df \u09b6\u09c1\u09b0\u09c1"})
    for mt in meetings_all():
        milestones.append({"date": str(mt.get("meeting_date") or ""), "label": mt.get("title") or "Meeting"})
    milestones.sort(key=lambda x: x["date"])

    fdrs = fdr_investments()
    dps = dps_accounts()
    total_fdr = sum(float(x.get("amount") or 0) for x in fdrs)
    total_dps_installment = sum(float(x.get("monthly_installment") or 0) for x in dps)
    return render_template("member.html", member=m, record=r, months=MONTHS, years=years,
                           year=year, paid=paid, arrear=arrear, down=down,
                           grand_paid=grand_paid, grand_arrear=grand_arrear, grand_down=grand_down,
                           member_year_summaries=member_year_summaries,
                           zero_arrear_badge=zero_arrear_badge, arrear_badge_kind=arrear_badge_kind, milestones=milestones,
                           setting=setting, admin=session.get("admin", False), comments=comments_for(member_id),
                           bank_balance=bank_balance(), fdrs=fdrs, dps=dps,
                           total_fdr=total_fdr, total_dps_installment=total_dps_installment,
                           committee=committee_all(), meetings=meetings_all(),
                           member_gallery=gallery_all("member"), site_content=get_site_content(),
                           constitution=get_constitution_document())


@app.route("/member/<int:member_id>/id-card")
@member_required
def member_id_card(member_id):
    m = member_by_id(member_id)
    if not m:
        abort(404)
    card_url = request.url_root.rstrip("/") + url_for("member", member_id=member_id)
    qr_url = "https://api.qrserver.com/v1/create-qr-code/?size=180x180&data=" + quote(card_url, safe="")
    return render_template("id_card.html", member=m, qr_url=qr_url,
                           site_content=get_site_content(), admin=session.get("admin", False))



@app.route("/member/<int:member_id>/nominee", methods=["GET", "POST"])
@member_required
def nominee(member_id):
    """Private nominee page. Admin can view directly; members must prove the selected member's PIN."""
    m = member_by_id(member_id)
    if not m or not bool(m.get("active", True)):
        abort(404)

    if session.get("admin"):
        return render_template("nominee.html", member=m, admin=True, verified=True,
                               initial_pin=nominee_pin_is_initial(m), error=None)

    verified_id = session.get("nominee_verified_member_id")
    if verified_id == member_id:
        return render_template("nominee.html", member=m, admin=False, verified=True,
                               initial_pin=nominee_pin_is_initial(m), error=None)

    error = None
    if request.method == "POST":
        pin = request.form.get("pin") or ""
        if verify_member_pin(m, pin):
            session["nominee_verified_member_id"] = member_id
            return redirect(url_for("nominee", member_id=member_id))
        error = "PIN সঠিক নয়।"

    return render_template("nominee.html", member=m, admin=False, verified=False,
                           initial_pin=nominee_pin_is_initial(m), error=error)

@app.route("/member/<int:member_id>/nominee/change-pin", methods=["POST"])
@member_required
def change_nominee_pin(member_id):
    m = member_by_id(member_id)
    if not m or not bool(m.get("active", True)):
        abort(404)
    if not session.get("admin") and session.get("nominee_verified_member_id") != member_id:
        return redirect(url_for("nominee", member_id=member_id))

    current = request.form.get("current_pin") or ""
    new_pin = request.form.get("new_pin") or ""
    confirm = request.form.get("confirm_pin") or ""

    if not session.get("admin") and not verify_member_pin(m, current):
        flash("বর্তমান PIN সঠিক নয়।", "error")
        return redirect(url_for("nominee", member_id=member_id))
    if not new_pin.isdigit() or len(new_pin) != 4:
        flash("নতুন PIN অবশ্যই ৪ সংখ্যার হতে হবে।", "error")
        return redirect(url_for("nominee", member_id=member_id))
    if new_pin != confirm:
        flash("নতুন দুইটি PIN একই নয়।", "error")
        return redirect(url_for("nominee", member_id=member_id))
    if new_pin == INITIAL_MEMBER_PIN:
        flash("নতুন PIN 1234 রাখা যাবে না। অন্য ৪ সংখ্যার PIN দিন।", "error")
        return redirect(url_for("nominee", member_id=member_id))

    try:
        supabase.table("members").update({
            "nominee_pin_hash": generate_password_hash(new_pin)
        }).eq("id", member_id).execute()
        session["nominee_verified_member_id"] = member_id
        flash("Nominee PIN সফলভাবে পরিবর্তন হয়েছে।", "ok")
    except Exception:
        app.logger.exception("Nominee PIN change failed")
        flash("PIN পরিবর্তন করা যায়নি। Supabase migration SQL Run হয়েছে কি না নিশ্চিত করুন।", "error")
    return redirect(url_for("nominee", member_id=member_id))

@app.route("/admin/member/<int:member_id>/reset-nominee-pin", methods=["POST"])
@admin_required
def reset_nominee_pin(member_id):
    m = member_by_id(member_id)
    if not m:
        abort(404)
    try:
        supabase.table("members").update({
            "nominee_pin_hash": generate_password_hash(INITIAL_MEMBER_PIN)
        }).eq("id", member_id).execute()
        flash(f"{m.get('name','সদস্য')} এর Nominee PIN 1234-এ Reset হয়েছে। সদস্যকে প্রথম সুযোগে নতুন PIN সেট করতে বলুন।", "ok")
    except Exception:
        app.logger.exception("Nominee PIN reset failed")
        flash("Nominee PIN Reset করা যায়নি। Supabase migration SQL Run হয়েছে কি না নিশ্চিত করুন।", "error")
    return redirect(url_for("edit_member", member_id=member_id))

@app.route("/member/<int:member_id>/comment", methods=["POST"])
@member_required
def add_comment(member_id):
    if not member_by_id(member_id): abort(404)
    author = (request.form.get("author") or "সদস্য").strip()[:80]
    text = (request.form.get("text") or "").strip()[:1000]
    year = request.form.get("year", "")
    if text:
        supabase.table("comments").insert({"member_id": member_id, "author": author or "সদস্য", "text": text}).execute()
        flash("মন্তব্য যোগ হয়েছে।", "ok")
    return redirect(url_for("member", member_id=member_id, year=year))


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        password = request.form.get("password") or ""
        saved_hash = admin_credentials()
        valid = (bool(saved_hash) and check_password_hash(saved_hash, password)) or (
            not saved_hash and ADMIN_PASSWORD and password == ADMIN_PASSWORD
        )
        if valid:
            session.clear()
            session["admin"] = True
            session["last_active"] = int(datetime.now(timezone.utc).timestamp())
            return redirect(request.args.get("next") or url_for("index"))
        return render_template("login.html", error="পাসওয়ার্ড সঠিক নয়।", site_content=get_site_content())
    return render_template("login.html", error=("১০ মিনিট নিষ্ক্রিয় থাকায় নিরাপত্তার জন্য স্বয়ংক্রিয়ভাবে লগআউট হয়েছে। অনুগ্রহ করে আবার লগইন করুন।" if request.args.get("expired") else None), site_content=get_site_content())


@app.route("/admin/admin-password", methods=["POST"])
@admin_required
def update_admin_password():
    current = request.form.get("current_password") or ""
    new_password = request.form.get("new_password") or ""
    confirm = request.form.get("new_password_confirm") or ""
    saved_hash = admin_credentials()
    current_ok = check_password_hash(saved_hash, current) if saved_hash else (
        bool(ADMIN_PASSWORD) and current == ADMIN_PASSWORD
    )
    if not current_ok:
        flash("বর্তমান Admin Password সঠিক নয়।", "error")
        return redirect(url_for("admin"))
    if len(new_password) < 6:
        flash("নতুন Admin Password কমপক্ষে 6 অক্ষরের হতে হবে।", "error")
        return redirect(url_for("admin"))
    if new_password != confirm:
        flash("নতুন দুইটি Password একই নয়।", "error")
        return redirect(url_for("admin"))
    try:
        supabase.table("admin_settings").upsert({
            "id": 1,
            "admin_password_hash": generate_password_hash(new_password),
            "updated_at": datetime.now(timezone.utc).isoformat()
        }, on_conflict="id").execute()
        flash("Admin Password সফলভাবে পরিবর্তন হয়েছে।", "ok")
    except Exception:
        app.logger.exception("Admin password update failed")
        flash("Admin Password পরিবর্তন করা যায়নি। Supabase migration SQL Run হয়েছে কি না নিশ্চিত করুন।", "error")
    return redirect(url_for("admin"))


def _master_login_ok(email, password):
    """The old shared (common) member login: one e-mail + one password for everybody."""
    saved_email, password_hash = member_credentials()
    return email == saved_email.lower() and (
        bool(password_hash) and check_password_hash(password_hash, password)
        or (not password_hash and MEMBER_PASSWORD_DEFAULT and password == MEMBER_PASSWORD_DEFAULT)
    )


@app.route("/member-login", methods=["GET", "POST"])
def member_login():
    """Two ways in: personal login (member no + own password) or the common view-only login."""
    return payments.member_login_view(_master_login_ok)


@app.route("/logout", methods=["GET", "POST"])
def logout():
    """Logout only via POST (a form button), so another site cannot log people out by a link/image."""
    if request.method != "POST":
        return redirect(url_for("index"))
    was_admin = bool(session.get("admin"))
    session.clear()
    return redirect(url_for("login" if was_admin else "member_login"), code=303)


@app.route("/admin/member-login-settings", methods=["POST"])
@admin_required
def update_member_login_settings():
    email = (request.form.get("member_email") or "").strip().lower()
    password = request.form.get("member_password") or ""
    confirm = request.form.get("member_password_confirm") or ""
    if "@" not in email or len(email) > 200:
        flash("সঠিক Member Email দিন।", "error")
        return redirect(url_for("admin"))
    if password and len(password) < 6:
        flash("Member Password কমপক্ষে 6 অক্ষরের হতে হবে।", "error")
        return redirect(url_for("admin"))
    if password != confirm:
        flash("দুটি Member Password একই নয়।", "error")
        return redirect(url_for("admin"))
    set_setting("member_email", email)
    if password:
        set_setting("member_password_hash", generate_password_hash(password))
    flash("Member Login তথ্য সফলভাবে আপডেট হয়েছে।", "ok")
    return redirect(url_for("admin"))

@app.route("/admin/reminder-settings", methods=["POST"])
@admin_required
def update_reminder_settings():
    enabled = "1" if request.form.get("reminder_enabled") == "on" else "0"
    congrats_enabled = "1" if request.form.get("congrats_enabled") == "on" else "0"
    try:
        day = max(1, min(28, int(request.form.get("reminder_day") or 10)))
    except ValueError:
        day = 10
    set_reminder_setting("reminder_enabled", enabled)
    set_reminder_setting("reminder_day", str(day))
    set_reminder_setting("congrats_enabled", congrats_enabled)
    note = ""
    now = local_now()
    if enabled == "1" and now.day > day:
        # The chosen day already passed this month: wait for next month instead of
        # blasting everyone right now (use the "send now" button for an immediate run).
        set_reminder_setting("reminder_last_auto_month", now.strftime("%Y-%m"))
        note = " (এই মাসের নির্ধারিত তারিখ পার হয়ে গেছে, তাই স্বয়ংক্রিয় Email আগামী মাস থেকে যাবে; এখনই পাঠাতে চাইলে নিচের বাটন ব্যবহার করুন।)"
    elif enabled == "1":
        set_reminder_setting("reminder_last_auto_month", "")
    flash("Email Reminder Settings সফলভাবে আপডেট হয়েছে।" + note, "ok")
    return redirect(url_for("admin") + "#setting-reminder")


@app.route("/admin/send-reminders-now", methods=["POST"])
@admin_required
def send_reminders_now():
    result = send_payment_reminder_emails(source="manual")
    sent_any = (result["reminder_sent"] + result["congrats_sent"]) > 0
    if result["error"] and not sent_any:
        flash(f"Email পাঠানো যায়নি: {result['error']}", "error")
    else:
        parts = []
        if result["reminder_total"]:
            parts.append(f"{result['reminder_total']} জন বকেয়া সদস্যের মধ্যে {result['reminder_sent']} জনকে Reminder Email")
        if result["congrats_total"]:
            parts.append(f"{result['congrats_total']} জন সম্পূর্ণ হালনাগাদ সদস্যের মধ্যে {result['congrats_sent']} জনকে ধন্যবাদ/অভিনন্দন Email")
        if parts:
            flash(" এবং ".join(parts) + " পাঠানো হয়েছে।", "ok")
            if result["error"]:
                flash(f"কিছু Email ব্যর্থ হয়েছে: {result['error']}", "error")
        else:
            flash("এই মুহূর্তে বকেয়া বা অভিনন্দনযোগ্য — কোনো সদস্যই নেই, তাই কোনো ইমেইল পাঠানো হয়নি।", "ok")
    return redirect(url_for("admin") + "#setting-reminder")


@app.route("/admin/send-test-email", methods=["POST"])
@admin_required
def send_test_email_route():
    to_email = (request.form.get("test_email") or "").strip()
    if "@" not in to_email or len(to_email) > 200:
        flash("সঠিক Email Address দিন।", "error")
        return redirect(url_for("admin") + "#setting-reminder")
    ok, message = send_test_email(to_email)
    flash(message if ok else f"Test Email ব্যর্থ: {message}", "ok" if ok else "error")
    return redirect(url_for("admin") + "#setting-reminder")


@app.route("/cron/reminders", methods=["GET", "POST"])
def cron_reminders():
    """External scheduler endpoint (e.g. cron-job.org). Protected by CRON_SECRET.
    Pinging it also wakes a sleeping free-tier server. Work runs in the
    background so the caller gets an instant response."""
    secret = _env("CRON_SECRET")
    token = request.args.get("token") or request.headers.get("X-Cron-Token", "")
    if not secret or not hmac.compare_digest(token.encode("utf-8"), secret.encode("utf-8")):
        abort(404)
    threading.Thread(target=check_and_send_scheduled_reminders, daemon=True).start()
    return jsonify({"ok": True, "message": "reminder check started", "time": local_now().isoformat()})


@app.route("/admin")
@admin_required
def admin():
    years = years_all()
    if not years:
        abort(500, "No years found in database.")
    year = request.args.get("year", years[0])
    if year not in years:
        year = years[0]

    members = members_all()
    current_records = records_for_year(year)
    try:
        settings = annual_settings_all(years)
    except Exception:
        settings = {}
    setting = settings.get(int(year)) or annual_setting(year)

    rows = []
    yi = int(year)
    for m in members:
        r = current_records.get(int(m["id"]), {
            "year": yi, "member_id": m["id"], "payments": [False] * 12,
            "down_payment_1": 0, "down_payment_2": 0,
            "down_payment_1_paid": False, "down_payment_2_paid": False
        })
        paid, arrear, down = stats(r, m, setting)
        rows.append((m, r, paid, arrear, down))

    notices = supabase.table("notices").select("*").order("created_at", desc=True).execute().data or []
    member_email, _ = member_credentials()
    current_bank_balance = bank_balance()
    current_fdrs = fdr_investments()
    current_dps_raw = dps_accounts()
    current_dps, current_dps_paid_total = enrich_dps_accounts(current_dps_raw, years)
    current_fdr_total = sum(float(x.get("amount") or 0) for x in current_fdrs)
    current_dps_installment_total = sum(float(x.get("monthly_installment") or 0) for x in current_dps)
    current_investments = investment_settings()

    # Dashboard totals and year comparison chart data.
    # Home Page editable content is also needed by the Admin template.
    site_content = get_site_content()
    active_members = [m for m in members if m.get("active", True)]
    all_records = records_for_years(years)
    year_summaries = []
    for y in years:
        ys = settings.get(int(y)) or default_annual_setting(y)
        yp, ya, yd = year_summary(y, active_members, all_records, ys)
        year_summaries.append({"year": int(y), "paid": yp, "arrear": ya, "down": yd})

    # Monthly collection report for the selected year/month.
    try:
        month_idx = int(request.args.get("month", "0"))
    except ValueError:
        month_idx = 0
    month_idx = max(0, min(11, month_idx))
    monthly_rows = []
    monthly_collected = monthly_due = 0.0
    monthly_paid_count = 0
    monthly_due_count = 0
    for m in active_members:
        r = current_records.get(int(m["id"]), {"payments": [False] * 12})
        pays = list(r.get("payments") or [False] * 12)
        is_paid = bool(pays[month_idx]) if month_idx < len(pays) else False
        monthly_value = setting.get("monthly_amount")
        amount = float(m.get("monthly") or 0) if monthly_value in (None, "") else float(monthly_value or 0)
        mandatory = bool((setting.get("mandatory_months") or [True] * 12)[month_idx])
        if is_paid:
            monthly_collected += amount
            monthly_paid_count += 1
        elif mandatory:
            monthly_due += amount
            monthly_due_count += 1
        monthly_rows.append({"member": m, "paid": is_paid, "mandatory": mandatory, "amount": amount})

    current_summary = next((x for x in year_summaries if x["year"] == yi), {"paid": 0, "arrear": 0, "down": 0})
    # Grand totals across all years (active members only).
    grand_paid = sum(float(x.get("paid") or 0) for x in year_summaries)
    grand_arrear = sum(float(x.get("arrear") or 0) for x in year_summaries)
    grand_down = sum(float(x.get("down") or 0) for x in year_summaries)
    max_chart = max([max(float(x["paid"]), float(x["arrear"])) for x in year_summaries] or [1])
    return render_template("admin.html", members=rows, years=years, year=year, months=MONTHS,
                           notices=notices, member_email=member_email, setting=setting,
                           year_summaries=year_summaries, max_chart=max_chart,
                           current_paid=current_summary["paid"], current_arrear=current_summary["arrear"], current_down=current_summary["down"],
                           grand_paid=grand_paid, grand_arrear=grand_arrear, grand_down=grand_down,
                           monthly_rows=monthly_rows, selected_month=month_idx,
                           monthly_collected=monthly_collected, monthly_due=monthly_due,
                           monthly_paid_count=monthly_paid_count, monthly_due_count=monthly_due_count,
                           active_member_count=len(active_members), site_content=site_content,
                           bank_balance=current_bank_balance, fdrs=current_fdrs, dps=current_dps,
                           fdr_total=current_fdr_total, dps_installment_total=current_dps_installment_total,
                           dps_paid_total=current_dps_paid_total, investment_settings=current_investments,
                           committee=committee_all(), meetings=meetings_all(),
                           public_gallery=gallery_all("public"), member_gallery=gallery_all("member"),
                           reminder_settings=get_reminder_settings(), overdue_members=overdue_members_for_reminder(),
                           mail_status=mail_diagnostics(),
                           congrats_members=fully_paid_members_for_congrats(),
                           constitution=get_constitution_document())


@app.route("/admin/report/csv")
@admin_required
def download_report_csv():
    years = years_all()
    year = request.args.get("year", years[0] if years else "")
    if year not in years:
        abort(400)
    members = [m for m in members_all() if m.get("active", True)]
    records = records_for_year(year)
    setting = annual_setting(year)
    dps_paid_year, fdr_added_year = yearly_investment_summary(year)
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["Financial Report", year])
    writer.writerow([])
    writer.writerow(["Summary", "Amount"])
    writer.writerow(["Total Deposit", 0])
    # Summary totals are filled below after member rows are calculated.
    report_rows = []
    total_paid = total_arrear = total_down = 0.0
    for m in members:
        r = records.get(int(m["id"]), {"payments": [False]*12, "down_payment_1_paid": False, "down_payment_2_paid": False})
        paid, arrear, down = stats(r, m, setting)
        total_paid += paid
        total_arrear += arrear
        total_down += down
        report_rows.append((m, r, paid, arrear, down))
    # Rewrite the summary section cleanly.
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["Financial Report", year])
    writer.writerow([])
    writer.writerow(["Summary", "Amount"])
    writer.writerow(["Total Deposit", round(total_paid, 2)])
    writer.writerow(["Total Arrear", round(total_arrear, 2)])
    writer.writerow(["Down Payment Paid", round(total_down, 2)])
    writer.writerow(["DPS Paid in Year", round(dps_paid_year, 2)])
    writer.writerow(["FDR Added in Year", round(fdr_added_year, 2)])
    writer.writerow([])
    writer.writerow(["Member", "January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December", "Year Deposit", "Year Arrear", "Down Payment Paid"])
    for m, r, paid, arrear, down in report_rows:
        pays = (list(r.get("payments") or [False]*12) + [False]*12)[:12]
        writer.writerow([m.get("name", "")] + ["Paid" if x else "Unpaid" for x in pays] + [round(paid,2), round(arrear,2), round(down,2)])
    data = out.getvalue().encode("utf-8-sig")
    return Response(data, mimetype="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f"attachment; filename=sommilitoproyash-{year}-report.csv"})


@app.route("/admin/report/print")
@admin_required
def print_report():
    years = years_all()
    year = request.args.get("year", years[0] if years else "")
    if year not in years:
        abort(400)
    members = [m for m in members_all() if m.get("active", True)]
    records = records_for_year(year)
    setting = annual_setting(year)
    report_rows = []
    total_paid = total_arrear = total_down = 0.0
    for m in members:
        r = records.get(int(m["id"]), {"payments": [False]*12, "down_payment_1_paid": False, "down_payment_2_paid": False})
        paid, arrear, down = stats(r, m, setting)
        total_paid += paid; total_arrear += arrear; total_down += down
        report_rows.append((m, r, paid, arrear, down))
    dps_paid_year, fdr_added_year = yearly_investment_summary(year)
    return render_template("report.html", report_scope="admin", year=year, years=years, months=MONTHS,
                           rows=report_rows, total_paid=total_paid, total_arrear=total_arrear,
                           total_down=total_down, dps_paid_year=dps_paid_year,
                           fdr_added_year=fdr_added_year)


@app.route("/member/<int:member_id>/report/csv")
@member_required
def download_member_report_csv(member_id):
    m = member_by_id(member_id)
    if not m:
        abort(404)
    years = years_all()
    year = request.args.get("year", years[0] if years else "")
    if year not in years:
        abort(400)
    r = record_for(year, member_id)
    setting = annual_setting(year)
    paid, arrear, down = stats(r, m, setting)
    dps_paid_year, fdr_added_year = yearly_investment_summary(year)
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["Member Financial Report", year])
    writer.writerow([])
    writer.writerow(["Member", m.get("name", "")])
    writer.writerow(["Total Deposit", round(paid,2)])
    writer.writerow(["Total Arrear", round(arrear,2)])
    writer.writerow(["Down Payment Paid", round(down,2)])
    writer.writerow(["DPS Paid in Year (Association)", round(dps_paid_year,2)])
    writer.writerow(["FDR Added in Year (Association)", round(fdr_added_year,2)])
    writer.writerow([])
    writer.writerow(["Month", "Status", "Amount"])
    pays = (list(r.get("payments") or [False]*12) + [False]*12)[:12]
    monthly_value = setting.get("monthly_amount")
    monthly = float(m.get("monthly") or 0) if monthly_value in (None, "") else float(monthly_value or 0)
    mandatory = list(setting.get("mandatory_months") or [True]*12)
    mandatory = (mandatory + [True]*12)[:12]
    for i, month in enumerate(MONTHS):
        status = "Paid" if pays[i] else ("Unpaid / Arrear" if mandatory[i] else "Optional")
        amount = monthly if pays[i] or mandatory[i] else 0
        writer.writerow([month, status, round(amount,2)])
    data = out.getvalue().encode("utf-8-sig")
    return Response(data, mimetype="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f"attachment; filename=sommilitoproyash-member-{member_id}-{year}-report.csv"})


@app.route("/member/<int:member_id>/report/print")
@member_required
def print_member_report(member_id):
    m = member_by_id(member_id)
    if not m:
        abort(404)
    years = years_all()
    year = request.args.get("year", years[0] if years else "")
    if year not in years:
        abort(400)
    r = record_for(year, member_id)
    setting = annual_setting(year)
    paid, arrear, down = stats(r, m, setting)
    dps_paid_year, fdr_added_year = yearly_investment_summary(year)
    return render_template("report.html", report_scope="member", member=m, record=r,
                           setting=setting, year=year, years=years, months=MONTHS, paid=paid, arrear=arrear,
                           down=down, dps_paid_year=dps_paid_year, fdr_added_year=fdr_added_year)

@app.route("/admin/home-content", methods=["POST"])
@admin_required
def update_home_content():
    try:
        save_site_content(request.form.get("home_title") or "সম্মিলিত প্রয়াস",
                          request.form.get("home_purpose_title") or "আমাদের উদ্দেশ্য",
                          request.form.get("home_purpose_text") or "")
        save_extra_site_content({
            "about_title": request.form.get("about_title") or "About",
            "about_text": request.form.get("about_text") or "",
            "address_text": request.form.get("address_text") or "",
            "social_activity_text": request.form.get("social_activity_text") or "",
        })
        flash("Home page-এর লেখা সফলভাবে Save হয়েছে।", "ok")
    except Exception:
        app.logger.exception("Home content save failed")
        flash("Home page-এর লেখা Save করা যায়নি।", "error")
    return redirect(url_for("admin"))


@app.route("/admin/investment-settings", methods=["POST"])
@admin_required
def update_investment_settings():
    """Save land investment and actual account-statement balance reliably."""
    try:
        land_raw = (request.form.get("land_purchase_amount") or "0").strip()
        statement_raw = (request.form.get("statement_balance") or "0").strip()
        land = max(0, float(land_raw or 0))
        statement = max(0, float(statement_raw or 0))
        payload = {
            "id": 1,
            "land_purchase_amount": land,
            "statement_balance": statement,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        # Upsert makes Save work whether the single settings row already exists or not.
        supabase.table("investment_settings").upsert(payload, on_conflict="id").execute()
        flash("Investment ও Account Statement তথ্য সফলভাবে Save হয়েছে।", "ok")
    except ValueError:
        flash("Amount-এর ঘরে শুধু সঠিক সংখ্যা দিন।", "error")
    except Exception as e:
        app.logger.exception("Investment settings save failed")
        flash("Settings Save করা যায়নি। Supabase-এ v6.5.3 migration SQL Run করা হয়েছে কি না নিশ্চিত করুন।", "error")
    return redirect(url_for("admin"))


@app.route("/admin/fdr/add", methods=["POST"])
@admin_required
def add_fdr():
    name=(request.form.get("name") or "").strip()
    bank=(request.form.get("bank") or "").strip()
    if not name or not bank:
        flash("FDR Name ও Bank Name দিন।", "error")
        return redirect(url_for("admin"))
    try: amount=max(0,float(request.form.get("amount","0") or 0))
    except ValueError: amount=0
    supabase.table("fdr_investments").insert({
        "name":name[:150], "bank":bank[:150], "amount":amount,
        "maturity_date":(request.form.get("maturity_date") or None),
        "notes":(request.form.get("notes") or "").strip()[:500], "active":True
    }).execute()
    flash("FDR যোগ হয়েছে।","ok")
    return redirect(url_for("admin"))


@app.route("/admin/fdr/<int:fdr_id>/edit", methods=["POST"])
@admin_required
def edit_fdr(fdr_id):
    name = (request.form.get("name") or "").strip()
    bank = (request.form.get("bank") or "").strip()
    try:
        amount = max(0, float(request.form.get("amount", "0") or 0))
    except ValueError:
        flash("FDR Amount সঠিক সংখ্যা দিন।", "error")
        return redirect(url_for("admin"))
    if not name or not bank:
        flash("FDR Name ও Bank Name দিন।", "error")
        return redirect(url_for("admin"))
    supabase.table("fdr_investments").update({
        "name": name[:150], "bank": bank[:150], "amount": amount,
        "maturity_date": request.form.get("maturity_date") or None,
        "notes": (request.form.get("notes") or "").strip()[:500]
    }).eq("id", fdr_id).execute()
    flash("FDR তথ্য আপডেট হয়েছে।", "ok")
    return redirect(url_for("admin"))


@app.route("/admin/fdr/<int:fdr_id>/delete", methods=["POST"])
@admin_required
def delete_fdr(fdr_id):
    supabase.table("fdr_investments").update({"active":False}).eq("id",fdr_id).execute()
    flash("FDR সরানো হয়েছে।","ok")
    return redirect(url_for("admin"))


@app.route("/admin/dps/add", methods=["POST"])
@admin_required
def add_dps():
    name=(request.form.get("name") or "").strip()
    bank=(request.form.get("bank") or "").strip()
    if not name or not bank:
        flash("DPS Name ও Bank Name দিন।","error")
        return redirect(url_for("admin"))
    try: installment=max(0,float(request.form.get("monthly_installment","0") or 0))
    except ValueError: installment=0
    supabase.table("dps_accounts").insert({
        "name":name[:150], "bank":bank[:150], "monthly_installment":installment,
        "start_date":(request.form.get("start_date") or None),
        "maturity_date":(request.form.get("maturity_date") or None),
        "notes":(request.form.get("notes") or "").strip()[:500], "active":True
    }).execute()
    flash("DPS যোগ হয়েছে।","ok")
    return redirect(url_for("admin"))


@app.route("/admin/dps/<int:dps_id>/edit", methods=["POST"])
@admin_required
def edit_dps(dps_id):
    name = (request.form.get("name") or "").strip()
    bank = (request.form.get("bank") or "").strip()
    try:
        installment = max(0, float(request.form.get("monthly_installment", "0") or 0))
    except ValueError:
        flash("DPS Monthly Installment সঠিক সংখ্যা দিন।", "error")
        return redirect(url_for("admin"))
    if not name or not bank:
        flash("DPS Name ও Bank Name দিন।", "error")
        return redirect(url_for("admin"))
    supabase.table("dps_accounts").update({
        "name": name[:150], "bank": bank[:150],
        "monthly_installment": installment,
        "start_date": request.form.get("start_date") or None,
        "maturity_date": request.form.get("maturity_date") or None,
        "notes": (request.form.get("notes") or "").strip()[:500]
    }).eq("id", dps_id).execute()
    flash("DPS তথ্য আপডেট হয়েছে।", "ok")
    return redirect(url_for("admin"))


@app.route("/admin/dps/<int:dps_id>/toggle-payment", methods=["POST"])
@admin_required
def toggle_dps_payment(dps_id):
    try:
        year = int(request.form.get("year", "0"))
        month = int(request.form.get("month", "0"))
        if year not in [int(y) for y in years_all()] or not 1 <= month <= 12:
            abort(400)
        existing = (supabase.table("dps_payments").select("id")
                    .eq("dps_id", dps_id).eq("year", year).eq("month", month).limit(1).execute().data or [])
        if existing:
            supabase.table("dps_payments").delete().eq("id", existing[0]["id"]).execute()
        else:
            supabase.table("dps_payments").insert({"dps_id": dps_id, "year": year, "month": month}).execute()
        flash("DPS মাসের status পরিবর্তন হয়েছে।", "ok")
    except Exception:
        flash("DPS payment status পরিবর্তন করা যায়নি। Migration SQL আগে Run করুন।", "error")
    return redirect(url_for("admin"))


@app.route("/admin/dps/<int:dps_id>/delete", methods=["POST"])
@admin_required
def delete_dps(dps_id):
    supabase.table("dps_accounts").update({"active":False}).eq("id",dps_id).execute()
    flash("DPS সরানো হয়েছে।","ok")
    return redirect(url_for("admin"))


@app.route("/admin/backup")
@admin_required
def backup_data():
    # Export application data without exposing login password hashes/secrets.
    payload = {
        "backup_version": "6.5.8",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "members": [
            {k: v for k, v in m.items() if k != "nominee_pin_hash"}
            for m in (supabase.table("members").select("*").execute().data or [])
        ],
        "years": supabase.table("years").select("*").order("year").execute().data or [],
        "annual_records": supabase.table("annual_records").select("*").execute().data or [],
        "annual_settings": supabase.table("annual_settings").select("*").execute().data or [],
        "fund_settings": supabase.table("fund_settings").select("*").execute().data or [],
        "fdr_investments": supabase.table("fdr_investments").select("*").execute().data or [],
        "dps_accounts": supabase.table("dps_accounts").select("*").execute().data or [],
        "dps_payments": supabase.table("dps_payments").select("*").execute().data or [],
        "investment_settings": supabase.table("investment_settings").select("*").execute().data or [],
        "notices": supabase.table("notices").select("*").execute().data or [],
        "comments": supabase.table("comments").select("*").execute().data or [],
    }
    raw = json.dumps(payload, ensure_ascii=False, indent=2, default=str).encode("utf-8")
    bio = io.BytesIO(raw); bio.seek(0)
    stamp = datetime.now().strftime("%Y%m%d-%H%M")
    return send_file(bio, mimetype="application/json", as_attachment=True, download_name=f"sommilitoproyash-backup-{stamp}.json")


@app.route("/admin/delete-year", methods=["POST"])
@admin_required
def delete_year():
    year = (request.form.get("year") or "").strip()
    years = years_all()
    if year not in years:
        abort(400)
    if len(years) <= 1:
        flash("শেষ অবশিষ্ট বছর মুছে ফেলা যাবে না।", "error")
        return redirect(url_for("admin", year=year))
    try:
        yi = int(year)
        # Delete year-specific records/settings first, then the year itself.
        supabase.table("annual_records").delete().eq("year", yi).execute()
        try:
            supabase.table("annual_settings").delete().eq("year", yi).execute()
        except Exception:
            pass
        supabase.table("years").delete().eq("year", yi).execute()
        remaining = years_all()
        next_year = remaining[0] if remaining else None
        flash(f"{year} সালের হিসাব ও Settings সফলভাবে মুছে ফেলা হয়েছে।", "ok")
        return redirect(url_for("admin", year=next_year) if next_year else url_for("admin"))
    except Exception:
        flash(f"{year} সাল মুছে ফেলা যায়নি। কোনো data সমস্যা থাকলে Supabase-এ পরীক্ষা করুন।", "error")
        return redirect(url_for("admin", year=year))


@app.route("/admin/add-year", methods=["POST"])
@admin_required
def add_year():
    y = (request.form.get("year") or "").strip()
    if not y.isdigit() or len(y) != 4:
        flash("সঠিক ৪ সংখ্যার বছর দিন।", "error"); return redirect(url_for("admin"))
    if y in years_all():
        flash("এই বছর আগে থেকেই আছে।", "error"); return redirect(url_for("admin", year=y))
    supabase.table("years").insert({"year": int(y)}).execute()
    ms = members_all()
    for m in ms:
        supabase.table("annual_records").insert({"year": int(y), "member_id": m["id"],
            "payments": [False] * 12, "down_payment_1": 0, "down_payment_2": 0,
            "down_payment_1_paid": False, "down_payment_2_paid": False}).execute()
    # New annual settings are optional; the migration will create the table.
    try:
        supabase.table("annual_settings").insert({
            "year": int(y), "monthly_amount": None,
            "down_payment_1_required": False, "down_payment_1_amount": 0,
            "down_payment_2_required": False, "down_payment_2_amount": 0,
            "mandatory_months": [True] * 12
        }).execute()
    except Exception:
        pass
    flash(f"{y} সালের হিসাব যোগ হয়েছে।", "ok")
    return redirect(url_for("admin", year=y))


@app.route("/admin/toggle/<int:member_id>/<int:month_idx>", methods=["POST"])
@admin_required
def toggle(member_id, month_idx):
    year = request.form.get("year")
    if year not in years_all() or not 0 <= month_idx < 12:
        abort(400)
    r = record_for(year, member_id)
    payments = list(r.get("payments") or [False] * 12)
    payments[month_idx] = not bool(payments[month_idx])
    supabase.table("annual_records").update({"payments": payments, "updated_at": datetime.now(timezone.utc).isoformat()}).eq("year", int(year)).eq("member_id", member_id).execute()
    return redirect(url_for("admin", year=year))


@app.route("/admin/down-payment/<int:member_id>/<int:slot>", methods=["POST"])
@admin_required
def down_payment(member_id, slot):
    year = request.form.get("year")
    if year not in years_all() or slot not in (0, 1):
        abort(400)
    field = "down_payment_1_paid" if slot == 0 else "down_payment_2_paid"
    r = record_for(year, member_id)
    new_value = not bool(r.get(field, False))
    try:
        supabase.table("annual_records").update({
            field: new_value,
            "updated_at": datetime.now(timezone.utc).isoformat()
        }).eq("year", int(year)).eq("member_id", member_id).execute()
    except Exception:
        # If migration is not yet installed, do not destroy old V6.2 data.
        flash("Down Payment নতুন ব্যবস্থা চালু করতে Supabase migration SQL আগে Run করুন।", "error")
    return redirect(url_for("admin", year=year))


@app.route("/admin/year-settings", methods=["POST"])
@admin_required
def update_year_settings():
    year = request.form.get("year", "")
    if year not in years_all():
        abort(400)

    try:
        monthly_raw = (request.form.get("monthly_amount") or "").strip()
        monthly_amount = None if monthly_raw == "" else max(0, float(monthly_raw))
        dp1_required = request.form.get("down_payment_1_required") == "1"
        dp2_required = request.form.get("down_payment_2_required") == "1"
        dp1_amount = max(0, float(request.form.get("down_payment_1_amount", "0") or 0))
        dp2_amount = max(0, float(request.form.get("down_payment_2_amount", "0") or 0))
        mandatory_months = [request.form.get(f"mandatory_month_{i}") == "1" for i in range(12)]

        if dp1_required and dp1_amount <= 0:
            flash("Down Payment 1 Mandatory হলে Amount অবশ্যই 0-এর বেশি হতে হবে।", "error")
            return redirect(url_for("admin", year=year))
        if dp2_required and dp2_amount <= 0:
            flash("Down Payment 2 Mandatory হলে Amount অবশ্যই 0-এর বেশি হতে হবে।", "error")
            return redirect(url_for("admin", year=year))

        payload = {
            "year": int(year),
            "monthly_amount": monthly_amount,
            "down_payment_1_required": dp1_required,
            "down_payment_1_amount": dp1_amount,
            "down_payment_2_required": dp2_required,
            "down_payment_2_amount": dp2_amount,
            "mandatory_months": mandatory_months,
            "updated_at": datetime.now(timezone.utc).isoformat()
        }
        try:
            existing = supabase.table("annual_settings").select("year").eq("year", int(year)).limit(1).execute().data or []
            if existing:
                supabase.table("annual_settings").update(payload).eq("year", int(year)).execute()
            else:
                supabase.table("annual_settings").insert(payload).execute()
            flash(f"{year} সালের Year Settings সংরক্ষণ হয়েছে।", "ok")
        except Exception:
            flash("Year Settings সংরক্ষণ হয়নি। আগে v6.3_supabase_migration.sql Supabase-এ Run করুন।", "error")
    except ValueError:
        flash("Amount-এর ঘরে সঠিক সংখ্যা দিন।", "error")
    return redirect(url_for("admin", year=year))


@app.route("/admin/member/<int:member_id>", methods=["GET", "POST"])
@admin_required
def edit_member(member_id):
    m = member_by_id(member_id)
    if not m: abort(404)
    if request.method == "POST":
        try: monthly = float(request.form.get("monthly", "1000") or 0)
        except ValueError: monthly = 1000
        updates = {"name": request.form.get("name", "").strip(), "phone": request.form.get("phone", "").strip(),
                   "address": request.form.get("address", "").strip(), "monthly": max(0, monthly),
                   "blood_group": request.form.get("blood_group", "").strip(),
                   "personal_email": request.form.get("personal_email", "").strip(),
                   "nid_number": request.form.get("nid_number", "").strip(),
                   "nominee_name": request.form.get("nominee_name", "").strip(),
                   "nominee_mobile": request.form.get("nominee_mobile", "").strip(),
                   "nominee_nid": request.form.get("nominee_nid", "").strip()}
        photo = upload_photo(request.files.get("photo"), member_id)
        if photo: updates["photo"] = photo
        nominee_photo = upload_nominee_photo(request.files.get("nominee_photo"), member_id)
        if nominee_photo: updates["nominee_photo"] = nominee_photo
        supabase.table("members").update(updates).eq("id", member_id).execute()
        flash("সদস্যের তথ্য সংরক্ষণ হয়েছে।", "ok")
        return redirect(url_for("admin"))
    return render_template("edit_member.html", member=m)


@app.route("/admin/add-member", methods=["POST"])
@admin_required
def add_member():
    name = (request.form.get("name") or "").strip()
    if not name:
        flash("সদস্যের নাম দিন।", "error"); return redirect(url_for("admin"))
    existing = members_all()
    new_id = max([int(m["id"]) for m in existing] or [0]) + 1
    try: monthly = float(request.form.get("monthly", "1000") or 1000)
    except ValueError: monthly = 1000
    row = {"id": new_id, "name": name, "monthly": max(0, monthly), "phone": request.form.get("phone", "").strip(),
           "address": request.form.get("address", "").strip(), "blood_group": request.form.get("blood_group", "").strip(),
           "personal_email": request.form.get("personal_email", "").strip(),
           "nid_number": request.form.get("nid_number", "").strip(),
           "nominee_name": request.form.get("nominee_name", "").strip(),
           "nominee_mobile": request.form.get("nominee_mobile", "").strip(),
           "nominee_nid": request.form.get("nominee_nid", "").strip(),
           "photo": "", "nominee_photo": "", "active": True}
    supabase.table("members").insert(row).execute()
    photo = upload_photo(request.files.get("photo"), new_id)
    nominee_photo = upload_nominee_photo(request.files.get("nominee_photo"), new_id)
    photo_updates = {}
    if photo: photo_updates["photo"] = photo
    if nominee_photo: photo_updates["nominee_photo"] = nominee_photo
    if photo_updates:
        supabase.table("members").update(photo_updates).eq("id", new_id).execute()
    for y in years_all():
        supabase.table("annual_records").insert({"year": int(y), "member_id": new_id, "payments": [False]*12,
            "down_payment_1": 0, "down_payment_2": 0,
            "down_payment_1_paid": False, "down_payment_2_paid": False}).execute()
    flash("নতুন সদস্য যোগ হয়েছে।", "ok")
    return redirect(url_for("admin"))


@app.route("/admin/member/<int:member_id>/toggle-status", methods=["POST"])
@admin_required
def toggle_member_status(member_id):
    m = member_by_id(member_id)
    if not m: abort(404)
    new_status = not bool(m.get("active", True))
    supabase.table("members").update({"active": new_status}).eq("id", member_id).execute()
    flash("সদস্যকে Active করা হয়েছে।" if new_status else "সদস্যকে Removed/Inactive করা হয়েছে。", "ok")
    return redirect(url_for("admin"))


@app.route("/admin/notice/add", methods=["POST"])
@admin_required
def add_notice():
    title = (request.form.get("title") or "").strip()
    body = (request.form.get("body") or "").strip()
    audience = request.form.get("audience") if request.form.get("audience") in ("public", "member") else "public"
    pinned = request.form.get("pinned") == "1"
    if title and body:
        supabase.table("notices").insert({
            "title": title[:150], "body": body[:2000],
            "audience": audience, "pinned": pinned
        }).execute()
        flash("নোটিশ যোগ হয়েছে।", "ok")
    else: flash("নোটিশের শিরোনাম ও লেখা দুটোই দিন।", "error")
    return redirect(url_for("admin"))


@app.route("/admin/notice/<int:notice_id>/edit", methods=["POST"])
@admin_required
def edit_notice(notice_id):
    title = (request.form.get("title") or "").strip()
    body = (request.form.get("body") or "").strip()
    audience = request.form.get("audience") if request.form.get("audience") in ("public", "member") else "public"
    pinned = request.form.get("pinned") == "1"
    if not title or not body:
        flash("নোটিশের শিরোনাম ও লেখা দুটোই দিতে হবে।", "error")
        return redirect(url_for("admin"))
    supabase.table("notices").update({
        "title": title[:150], "body": body[:2000],
        "audience": audience, "pinned": pinned
    }).eq("id", notice_id).execute()
    flash("নোটিশ সফলভাবে আপডেট হয়েছে।", "ok")
    return redirect(url_for("admin"))


@app.route("/admin/notice/<int:notice_id>/delete", methods=["POST"])
@admin_required
def delete_notice(notice_id):
    supabase.table("notices").delete().eq("id", notice_id).execute()
    flash("নোটিশ মুছে ফেলা হয়েছে।", "ok")
    return redirect(url_for("admin"))


@app.route("/admin/comment/<int:member_id>/<int:comment_id>/delete", methods=["POST"])
@admin_required
def delete_comment(member_id, comment_id):
    supabase.table("comments").delete().eq("id", comment_id).eq("member_id", member_id).execute()
    flash("মন্তব্য মুছে ফেলা হয়েছে।", "ok")
    return redirect(url_for("member", member_id=member_id))

@app.route("/admin/comment/<int:member_id>/delete-selected", methods=["POST"])
@admin_required
def delete_selected_comments(member_id):
    selected = request.form.getlist("comment_ids")
    ids = []
    for value in selected:
        try:
            ids.append(int(value))
        except (TypeError, ValueError):
            pass
    if ids:
        supabase.table("comments").delete().eq("member_id", member_id).in_("id", ids).execute()
        flash(f"{len(ids)}টি মন্তব্য মুছে ফেলা হয়েছে।", "ok")
    else:
        flash("মোছার জন্য অন্তত একটি মন্তব্য নির্বাচন করুন।", "error")
    return redirect(url_for("member", member_id=member_id, year=request.form.get("year", "")))


@app.route("/meeting/<int:meeting_id>")
@member_required
def meeting_detail(meeting_id):
    rows = supabase.table("meetings").select("*").eq("id", meeting_id).limit(1).execute().data or []
    if not rows:
        abort(404)
    return render_template("meeting.html", meeting=rows[0], admin=session.get("admin", False))


@app.route("/admin/committee/add", methods=["POST"])
@admin_required
def add_committee():
    name=(request.form.get("name") or "").strip()
    position=(request.form.get("position") or "").strip()
    if not name or not position:
        flash("পদ ও নাম দুটোই দিন।","error")
        return redirect(url_for("admin"))
    try: sort_order=int(request.form.get("sort_order","0") or 0)
    except ValueError: sort_order=0
    photo_url=upload_site_image(request.files.get("photo"), "committee", max_side=800, quality=78)
    supabase.table("committee").insert({
        "position":position[:120], "name":name[:150], "photo_url":photo_url or "",
        "sort_order":sort_order, "active":True
    }).execute()
    flash("কমিটির সদস্য যোগ হয়েছে।","ok")
    return redirect(url_for("admin"))


@app.route("/admin/committee/<int:committee_id>/edit", methods=["POST"])
@admin_required
def edit_committee(committee_id):
    payload={"position":(request.form.get("position") or "").strip()[:120],
             "name":(request.form.get("name") or "").strip()[:150]}
    try: payload["sort_order"]=int(request.form.get("sort_order","0") or 0)
    except ValueError: payload["sort_order"]=0
    photo=upload_site_image(request.files.get("photo"), "committee", max_side=800, quality=78)
    if photo: payload["photo_url"]=photo
    supabase.table("committee").update(payload).eq("id",committee_id).execute()
    flash("কমিটির তথ্য আপডেট হয়েছে।","ok")
    return redirect(url_for("admin"))


@app.route("/admin/committee/<int:committee_id>/delete", methods=["POST"])
@admin_required
def delete_committee(committee_id):
    supabase.table("committee").update({"active":False}).eq("id",committee_id).execute()
    flash("কমিটির সদস্য সরানো হয়েছে।","ok")
    return redirect(url_for("admin"))


@app.route("/admin/meeting/add", methods=["POST"])
@admin_required
def add_meeting():
    title=(request.form.get("title") or "").strip()
    date=request.form.get("meeting_date") or ""
    if not title or not date:
        flash("Meeting title ও date দিন।","error")
        return redirect(url_for("admin"))
    supabase.table("meetings").insert({
        "meeting_date":date, "title":title[:200],
        "location":(request.form.get("location") or "").strip()[:200],
        "chairperson":(request.form.get("chairperson") or "").strip()[:150],
        "agenda":(request.form.get("agenda") or "").strip()[:5000],
        "decisions":(request.form.get("decisions") or "").strip()[:5000],
        "minutes":(request.form.get("minutes") or "").strip()[:10000],
    }).execute()
    flash("Meeting সংরক্ষণ হয়েছে।","ok")
    return redirect(url_for("admin"))


@app.route("/admin/meeting/<int:meeting_id>/edit", methods=["POST"])
@admin_required
def edit_meeting(meeting_id):
    payload={
        "meeting_date":request.form.get("meeting_date") or None,
        "title":(request.form.get("title") or "").strip()[:200],
        "location":(request.form.get("location") or "").strip()[:200],
        "chairperson":(request.form.get("chairperson") or "").strip()[:150],
        "agenda":(request.form.get("agenda") or "").strip()[:5000],
        "decisions":(request.form.get("decisions") or "").strip()[:5000],
        "minutes":(request.form.get("minutes") or "").strip()[:10000],
    }
    supabase.table("meetings").update(payload).eq("id",meeting_id).execute()
    flash("Meeting আপডেট হয়েছে।","ok")
    return redirect(url_for("admin"))


@app.route("/admin/meeting/<int:meeting_id>/delete", methods=["POST"])
@admin_required
def delete_meeting(meeting_id):
    supabase.table("meetings").delete().eq("id",meeting_id).execute()
    flash("Meeting মুছে ফেলা হয়েছে।","ok")
    return redirect(url_for("admin"))


@app.route("/admin/gallery/add", methods=["POST"])
@admin_required
def admin_gallery_add():
    title=(request.form.get("title") or "").strip()
    description=(request.form.get("description") or "").strip()
    album=(request.form.get("album") or "General").strip()
    year=request.form.get("year") or ""
    visibility=request.form.get("visibility") or "public"
    if not title or not request.files.get("photo"):
        flash("ছবি ও title দিন।","error")
        return redirect(url_for("admin"))
    try:
        ok=add_gallery_photo(request.files.get("photo"), title, description, album, year, visibility)
        flash("ছবি যোগ হয়েছে এবং compressed WebP হিসেবে সংরক্ষিত হয়েছে।" if ok else "ছবি upload করা যায়নি।","ok" if ok else "error")
    except Exception:
        app.logger.exception("Gallery upload failed")
        flash("Gallery ছবি upload করা যায়নি।","error")
    return redirect(url_for("admin"))


@app.route("/admin/gallery/<int:photo_id>/delete", methods=["POST"])
@admin_required
def admin_gallery_delete(photo_id):
    supabase.table("gallery_photos").delete().eq("id",photo_id).execute()
    flash("Gallery ছবি মুছে ফেলা হয়েছে।","ok")
    return redirect(url_for("admin"))


@app.route("/constitution/view")
@member_required
def view_constitution():
    doc, data = constitution_bytes()
    return send_file(io.BytesIO(data), mimetype="application/pdf", as_attachment=False, download_name=doc.get("file_name") or "gothontro.pdf")


@app.route("/constitution/download")
@member_required
def download_constitution():
    doc, data = constitution_bytes()
    return send_file(io.BytesIO(data), mimetype="application/pdf", as_attachment=True, download_name=doc.get("file_name") or "gothontro.pdf")


@app.route("/admin/constitution/upload", methods=["POST"])
@admin_required
def admin_constitution_upload():
    try:
        upload_constitution(request.files.get("constitution_pdf"))
        flash("সমিতির গঠনতন্ত্র PDF সফলভাবে Save/Replace হয়েছে।", "ok")
    except ValueError as exc:
        flash(str(exc), "error")
    except Exception:
        app.logger.exception("Constitution upload failed")
        flash("গঠনতন্ত্র PDF upload করা যায়নি। v6.6.6 migration SQL Run হয়েছে কি না নিশ্চিত করুন।", "error")
    return redirect(url_for("admin") + "#setting-constitution")


@app.route("/admin/constitution/remove", methods=["POST"])
@admin_required
def admin_constitution_remove():
    try:
        remove_constitution()
        flash("সমিতির গঠনতন্ত্র PDF সফলভাবে সরানো হয়েছে।", "ok")
    except Exception:
        flash("গঠনতন্ত্র PDF সরানো যায়নি।", "error")
    return redirect(url_for("admin") + "#setting-constitution")


@app.route("/admin/site-assets", methods=["POST"])
@admin_required
def update_site_assets():
    home_file = request.files.get("home_background")
    private_file = request.files.get("private_background")
    values = {}
    attempted = False
    failed = []

    if home_file and home_file.filename:
        attempted = True
        home = upload_site_image(home_file, "background_home", max_side=1920, quality=76)
        if home:
            values["home_background_url"] = home
        else:
            failed.append("Home Background")

    if private_file and private_file.filename:
        attempted = True
        private = upload_site_image(private_file, "background_private", max_side=1920, quality=76)
        if private:
            values["private_background_url"] = private
        else:
            failed.append("Member/Admin Background")

    if values:
        try:
            save_extra_site_content(values)
            msg = "Background image সফলভাবে Save হয়েছে।"
            if failed:
                msg += " তবে " + ", ".join(failed) + " upload হয়নি।"
            flash(msg, "ok" if not failed else "error")
        except Exception as exc:
            app.logger.exception("Background settings database save failed: %s", exc)
            flash("ছবি upload হয়েছে, কিন্তু site_settings-এ URL Save হয়নি। v6.6.3 migration SQL Run করুন।", "error")
    elif attempted:
        flash("Background image upload করা যায়নি। Supabase Storage-এর site-assets bucket এবং migration নিশ্চিত করুন।", "error")
    else:
        flash("কমপক্ষে একটি নতুন background image নির্বাচন করুন।", "error")
    return redirect(url_for("admin") + "#setting-background")


@app.route("/admin/site-assets/clear", methods=["POST"])
@admin_required
def clear_site_asset():
    key = request.form.get("key")
    if key not in ("home_background_url", "private_background_url"):
        abort(400)
    try:
        save_extra_site_content({key: ""})
        flash("Background সফলভাবে সরানো হয়েছে।", "ok")
    except Exception:
        app.logger.exception("Background clear failed")
        flash("Background সরানো যায়নি।", "error")
    return redirect(url_for("admin") + "#setting-background")


def _member_report_rows_all_years():
    years=years_all()
    members=[m for m in members_all() if m.get("active",True)]
    records=records_for_years(years)
    settings=annual_settings_all(years)
    rows=[]
    for m in members:
        total_p=total_a=total_d=0.0
        year_data=[]
        for y in years:
            r=records.get((int(y),int(m["id"])), {"payments":[False]*12})
            st=settings.get(int(y)) or default_annual_setting(y)
            paid,arrear,down=stats(r,m,st)
            total_p+=paid; total_a+=arrear; total_d+=down
            year_data.append((int(y),paid,arrear,down))
        rows.append((m,total_p,total_a,total_d,year_data))
    return years,rows


@app.route("/member/<int:member_id>/report/all/csv")
@member_required
def download_member_report_all_csv(member_id):
    m=member_by_id(member_id)
    if not m: abort(404)
    years, rows=_member_report_rows_all_years()
    row=next((x for x in rows if int(x[0]["id"])==member_id),None)
    if not row: abort(404)
    out=io.StringIO(); w=csv.writer(out)
    w.writerow(["Member Financial Report - All Years"]); w.writerow(["Member",m.get("name","")]); w.writerow([])
    w.writerow(["Year","Deposit","Arrear","Down Payment"])
    for y,p,a,d in row[4]: w.writerow([y,round(p,2),round(a,2),round(d,2)])
    w.writerow([]); w.writerow(["All Years Total",round(row[1],2),round(row[2],2),round(row[3],2)])
    return Response(out.getvalue().encode("utf-8-sig"),mimetype="text/csv; charset=utf-8",
                    headers={"Content-Disposition":f"attachment; filename=sommilitoproyash-member-{member_id}-all-years-report.csv"})


@app.route("/member/<int:member_id>/report/all/print")
@member_required
def print_member_report_all(member_id):
    m=member_by_id(member_id)
    if not m: abort(404)
    years, rows=_member_report_rows_all_years()
    row=next((x for x in rows if int(x[0]["id"])==member_id),None)
    if not row: abort(404)
    return render_template("report_all.html", scope="member", member=m, years=years, rows=[row])


@app.route("/admin/report/all/csv")
@admin_required
def download_admin_report_all_csv():
    years, rows=_member_report_rows_all_years()
    out=io.StringIO(); w=csv.writer(out)
    w.writerow(["All Members Financial Report - All Years"]); w.writerow([])
    w.writerow(["Member","All Years Deposit","All Years Arrear","All Years Down Payment"])
    for m,p,a,d,yd in rows: w.writerow([m.get("name",""),round(p,2),round(a,2),round(d,2)])
    w.writerow([]); w.writerow(["Year","Total Deposit","Total Arrear","Total Down Payment"])
    for y in years:
        tp=ta=td=0.0
        for m,p,a,d,yd in rows:
            for yy,yp,ya,ydown in yd:
                if yy==int(y): tp+=yp; ta+=ya; td+=ydown
        w.writerow([y,round(tp,2),round(ta,2),round(td,2)])
    return Response(out.getvalue().encode("utf-8-sig"),mimetype="text/csv; charset=utf-8",
                    headers={"Content-Disposition":"attachment; filename=sommilitoproyash-all-members-all-years-report.csv"})


@app.route("/admin/report/all/print")
@admin_required
def print_admin_report_all():
    years, rows=_member_report_rows_all_years()
    return render_template("report_all.html", scope="admin", years=years, rows=rows)




def send_notification_email(to_email, subject, body):
    """One-off notification mail (payment workflow). Never raises."""
    cfg = get_mail_config()
    if not cfg or not to_email:
        return False
    mailer = None
    try:
        mailer = open_mailer(cfg)
        mailer.send(to_email, subject, body)
        return True
    except Exception:
        app.logger.exception("Notification email failed")
        return False
    finally:
        if mailer:
            try:
                mailer.close()
            except Exception:
                pass


payments.init(app, dict(
    supabase=supabase, members_all=members_all, member_by_id=member_by_id, years_all=years_all,
    annual_settings_all=annual_settings_all, default_annual_setting=default_annual_setting,
    records_for_years=records_for_years, get_site_content=get_site_content,
    ensure_bucket=ensure_bucket, local_now=local_now, send_mail=send_notification_email, mail_configured=get_mail_config, reminder_hour=REMINDER_SEND_HOUR,
))


if __name__ == "__main__":
    ensure_bucket()
    ensure_site_bucket()
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)))
