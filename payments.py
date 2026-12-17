"""সম্মিলিত প্রয়াস v7.2 — personal member login + payment-request workflow.

Flow:  সদস্য (অথবা কোষাধ্যক্ষ) রিকোয়েস্ট পাঠান
       -> কোষাধ্যক্ষ যাচাই করে ফরোয়ার্ড (বা কারণসহ বাতিল)
       -> অ্যাডমিন চূড়ান্ত অনুমোদন (বা কারণসহ ফেরত/বাতিল)
       -> মাসিক গ্রিড/ডাউন পেমেন্ট স্বয়ংক্রিয়ভাবে আপডেট; সবার জন্য দৃশ্যমান।

This module is wired into app.py with ``payments.init(app, deps)`` so that app.py
keeps all its existing behaviour.
"""
import base64
import csv
import io
import json
import os
import re
import threading
import time
import uuid
from datetime import datetime, timezone, timedelta
from functools import wraps
from zoneinfo import ZoneInfo
from types import SimpleNamespace

from flask import (Blueprint, Response, abort, flash, redirect, render_template,
                   request, session, url_for)
from PIL import Image
from werkzeug.security import check_password_hash, generate_password_hash

bp = Blueprint("pay", __name__)
D = SimpleNamespace()          # dependencies handed over by app.py

SLIP_BUCKET = "payment-slips"
MAX_SLIP_BYTES = 8 * 1024 * 1024
MAX_PDF_BYTES = 6 * 1024 * 1024
MIN_PASSWORD_LEN = 6
LOGIN_MAX_FAILS = 5
LOGIN_LOCK_SECONDS = 15 * 60

MONTHS_BN = ["জানুয়ারি", "ফেব্রুয়ারি", "মার্চ", "এপ্রিল", "মে", "জুন", "জুলাই",
             "আগস্ট", "সেপ্টেম্বর", "অক্টোবর", "নভেম্বর", "ডিসেম্বর"]

METHODS = {
    "bkash": "বিকাশ",
    "nagad": "নগদ (Nagad)",
    "rocket": "রকেট",
    "bank": "ব্যাংক ট্রান্সফার / ডিপোজিট",
    "online_other": "অন্য অনলাইন প্ল্যাটফর্ম",
    "cash": "হাতে হাতে ক্যাশ",
}
MOBILE_METHODS = ("bkash", "nagad", "rocket")
STATUS_LABEL = {
    "submitted": "কোষাধ্যক্ষের যাচাইয়ের অপেক্ষায়",
    "forwarded": "অ্যাডমিনের চূড়ান্ত অনুমোদনের অপেক্ষায়",
    "completed": "সম্পন্ন",
    "cancelled": "বাতিল",
}
ACTIVE = ("submitted", "forwarded")
ACTION_LABEL = {
    "created": "রিকোয়েস্ট পাঠানো হয়েছে",
    "forwarded": "কোষাধ্যক্ষ যাচাই করে ফরোয়ার্ড করেছেন",
    "returned": "অ্যাডমিন কোষাধ্যক্ষের কাছে ফেরত পাঠিয়েছেন",
    "cancelled": "বাতিল করা হয়েছে",
    "completed": "অ্যাডমিন অনুমোদন দিয়েছেন — হিসাব আপডেট হয়েছে",
}
ROLE_LABEL = {"member": "সদস্য", "treasurer": "কোষাধ্যক্ষ", "admin": "অ্যাডমিন"}


def _now_iso():
    return datetime.now(timezone.utc).isoformat()


# ----------------------------------------------------------------------------------------
# Settings (tiny key/value table, cached for a few seconds)
# ----------------------------------------------------------------------------------------
_cache = {"t": 0.0, "v": {}, "ok": True}


def settings(force=False):
    if not force and time.time() - _cache["t"] < 10:
        return _cache["v"]
    try:
        rows = D.supabase.table("payment_settings").select("key,value").execute().data or []
        _cache.update(v={r["key"]: r.get("value") for r in rows}, ok=True)
    except Exception:
        # Migration not installed yet: keep the old behaviour (both logins open).
        _cache.update(v={}, ok=False)
    _cache["t"] = time.time()
    return _cache["v"]


def schema_ok():
    settings()
    return _cache["ok"]


def set_setting(key, value):
    D.supabase.table("payment_settings").upsert(
        {"key": key, "value": value, "updated_at": _now_iso()}, on_conflict="key").execute()
    settings(force=True)


def master_login_enabled():
    return settings().get("master_login_enabled", "1") != "0"


def personal_login_enabled():
    return schema_ok() and settings().get("personal_login_enabled", "1") != "0"


def treasurer_id():
    v = settings().get("treasurer_member_id") or ""
    return int(v) if v.isdigit() else None


# ----------------------------------------------------------------------------------------
# Who is calling?
# ----------------------------------------------------------------------------------------
def actor():
    """role: admin | treasurer | member (personal login) | viewer (common login) | none"""
    if session.get("admin"):
        return {"role": "admin", "member_id": None}
    mid = session.get("member_id")
    if session.get("member") and mid:
        mid = int(mid)
        return {"role": "treasurer" if mid == treasurer_id() else "member", "member_id": mid}
    if session.get("member"):
        return {"role": "viewer", "member_id": None}
    return {"role": "none", "member_id": None}


def login_required(fn):
    @wraps(fn)
    def w(*a, **kw):
        if actor()["role"] == "none":
            return redirect(url_for("member_login", next=request.path))
        return fn(*a, **kw)
    return w


def personal_required(fn):
    """Common-login users may only look; sending/handling requests needs a personal login."""
    @wraps(fn)
    def w(*a, **kw):
        r = actor()["role"]
        if r == "none":
            return redirect(url_for("member_login", next=request.path))
        if r == "viewer":
            flash("যৌথ লগইনে শুধু দেখা যায়। রিকোয়েস্ট পাঠাতে ব্যক্তিগত লগইন (সদস্য নম্বর + পাসওয়ার্ড) ব্যবহার করুন।", "error")
            return redirect(url_for("pay.hub"))
        return fn(*a, **kw)
    return w


def treasurer_required(fn):
    @wraps(fn)
    def w(*a, **kw):
        if actor()["role"] != "treasurer":
            abort(403)
        return fn(*a, **kw)
    return w


def admin_only(fn):
    @wraps(fn)
    def w(*a, **kw):
        if not session.get("admin"):
            return redirect(url_for("login", next=request.path))
        return fn(*a, **kw)
    return w


def _safe_next(default="index"):
    nxt = request.args.get("next") or ""
    if nxt.startswith("/") and not nxt.startswith("//") and "\\" not in nxt:
        return nxt
    return url_for(default)


# ----------------------------------------------------------------------------------------
# Personal login
# ----------------------------------------------------------------------------------------
_fails = {}   # member_id -> [count, locked_until]


def _locked(member_id):
    rec = _fails.get(member_id)
    if rec and rec[1] > time.time():
        return int(rec[1] - time.time()) // 60 + 1
    return 0


def _fail(member_id):
    rec = _fails.setdefault(member_id, [0, 0.0])
    if rec[1] and rec[1] <= time.time():
        rec[0], rec[1] = 0, 0.0
    rec[0] += 1
    if rec[0] >= LOGIN_MAX_FAILS:
        rec[1] = time.time() + LOGIN_LOCK_SECONDS
        rec[0] = 0


def _find_member_for_login(ident):
    ident = re.sub(r"\s+", "", ident or "")
    ident = ident.translate(str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789"))
    if not ident:
        return None
    members = D.members_all()
    if ident.isdigit() and len(ident) <= 5:
        for m in members:
            if int(m["id"]) == int(ident):
                return m
        return None
    digits = re.sub(r"\D", "", ident)[-11:]
    if len(digits) >= 10:
        for m in members:
            if re.sub(r"\D", "", m.get("phone") or "")[-11:] == digits:
                return m
    return None


def member_login_view(master_check):
    """Handles GET/POST of /member-login for both login methods."""
    master_on, personal_on = master_login_enabled(), personal_login_enabled()
    tab = request.values.get("tab") or ("personal" if personal_on else "master")
    error = None
    if request.method == "POST":
        kind = request.form.get("login_type", "personal")
        tab = kind
        if kind == "master":
            if not master_on:
                error = "যৌথ লগইন বর্তমানে বন্ধ আছে। ব্যক্তিগত লগইন ব্যবহার করুন।"
            elif master_check((request.form.get("email") or "").strip().lower(),
                              request.form.get("password") or ""):
                session.clear()
                session["member"] = True
                session["last_active"] = int(time.time())
                return redirect(_safe_next())
            else:
                error = "ইমেইল বা পাসওয়ার্ড সঠিক নয়।"
        else:
            if not personal_on:
                error = ("ব্যক্তিগত লগইন চালু করতে Supabase-এ v7.2.0 migration Run করতে হবে।"
                         if not schema_ok() else "ব্যক্তিগত লগইন বর্তমানে বন্ধ আছে।")
            else:
                password = request.form.get("password") or ""
                m = _find_member_for_login(request.form.get("member_no"))
                generic = "সদস্য নম্বর বা পাসওয়ার্ড সঠিক নয়।"
                if not m or not m.get("active", True):
                    error = generic
                else:
                    wait = _locked(int(m["id"]))
                    if wait:
                        error = f"বারবার ভুল হওয়ায় নিরাপত্তার জন্য লগইন {wait} মিনিটের জন্য বন্ধ।"
                    else:
                        ph = m.get("login_password_hash") or ""
                        ok = False
                        if ph:
                            try:
                                ok = check_password_hash(ph, password)
                            except Exception:
                                ok = False
                        if ok:
                            _fails.pop(int(m["id"]), None)
                            session.clear()
                            session["member"] = True
                            session["member_id"] = int(m["id"])
                            session["last_active"] = int(time.time())
                            if m.get("must_change_password", True):
                                session["must_change"] = True
                                return redirect(url_for("pay.change_password", first=1))
                            return redirect(_safe_next())
                        _fail(int(m["id"]))
                        error = generic
    elif request.args.get("expired"):
        error = ("১০ মিনিট নিষ্ক্রিয় থাকায় নিরাপত্তার জন্য স্বয়ংক্রিয়ভাবে লগআউট হয়েছে। "
                 "অনুগ্রহ করে আবার লগইন করুন।")
    if tab == "master" and not master_on and personal_on:
        tab = "personal"
    return render_template("member_login.html", error=error, tab=tab,
                           master_on=master_on, personal_on=personal_on,
                           site_content=D.get_site_content())


@bp.route("/me/password", methods=["GET", "POST"])
@personal_required
def change_password():
    a = actor()
    if a["role"] == "admin":
        abort(403)
    first = bool(session.get("must_change")) or request.args.get("first") == "1"
    m = D.member_by_id(a["member_id"])
    if not m:
        abort(404)
    error = None
    if request.method == "POST":
        cur = request.form.get("current") or ""
        new = request.form.get("new") or ""
        conf = request.form.get("confirm") or ""
        ph = m.get("login_password_hash") or ""
        if not ph or not check_password_hash(ph, cur):
            error = "বর্তমান পাসওয়ার্ড সঠিক নয়।"
        elif len(new) < MIN_PASSWORD_LEN:
            error = f"নতুন পাসওয়ার্ড কমপক্ষে {MIN_PASSWORD_LEN} অক্ষরের হতে হবে।"
        elif new != conf:
            error = "দুটি নতুন পাসওয়ার্ড একই নয়।"
        elif new == cur:
            error = "নতুন পাসওয়ার্ড আগেরটির থেকে আলাদা হতে হবে।"
        elif len(set(new)) == 1:
            error = "এমন সহজ পাসওয়ার্ড (একই অক্ষর বারবার) দেওয়া যাবে না।"
        else:
            D.supabase.table("members").update({
                "login_password_hash": generate_password_hash(new),
                "must_change_password": False,
                "password_changed_at": _now_iso(),
            }).eq("id", a["member_id"]).execute()
            session.pop("must_change", None)
            flash("পাসওয়ার্ড সফলভাবে পরিবর্তন হয়েছে।", "ok")
            return redirect(url_for("pay.hub"))
    return render_template("pay_password.html", member=m, first=first, error=error, actor=a)


# ----------------------------------------------------------------------------------------
# Global request gates (login methods switched off by admin, forced password change)
# ----------------------------------------------------------------------------------------
_OPEN_PREFIXES = ("/static/", "/session/", "/sw.js", "/manifest.webmanifest", "/offline")


def gate():
    p = request.path
    if p.startswith(_OPEN_PREFIXES) or p == "/cron/reminders":
        return None
    if session.get("admin"):
        return None
    if session.get("member") and not session.get("member_id") and not master_login_enabled():
        session.clear()
        flash("যৌথ লগইন বন্ধ করা হয়েছে। ব্যক্তিগত লগইন ব্যবহার করুন।", "error")
        return redirect(url_for("member_login"))
    if session.get("member_id"):
        if not personal_login_enabled():
            session.clear()
            return redirect(url_for("member_login"))
        if session.get("must_change") and p not in ("/me/password", "/logout"):
            return redirect(url_for("pay.change_password", first=1))
    return None


# ----------------------------------------------------------------------------------------
# Items (what a payment is for)
# ----------------------------------------------------------------------------------------
def item_label(it):
    t = it.get("t")
    if t == "month":
        return f"{MONTHS_BN[int(it['i'])]} {it['y']} — মাসিক চাঁদা"
    if t == "dp":
        return f"{it['y']} — ডাউন পেমেন্ট {it['s']}"
    return f"{it.get('label') or 'অন্যান্য'} (অন্যান্য খাত)"


def _monthly_for(member, setting):
    mv = (setting or {}).get("monthly_amount")
    return float(member.get("monthly") or 0) if mv in (None, "") else float(mv or 0)


def item_amount(it, member, settings_map):
    t = it.get("t")
    s = settings_map.get(int(it.get("y") or 0)) or D.default_annual_setting(it.get("y") or 0)
    if t == "month":
        return _monthly_for(member, s)
    if t == "dp":
        return float(s.get(f"down_payment_{it['s']}_amount") or 0)
    return float(it.get("amt") or 0)


def expected_amount(member, items, settings_map):
    return sum(item_amount(it, member, settings_map) for it in items)


def _item_key(it):
    t = it.get("t")
    if t == "month":
        return ("m", int(it["y"]), int(it["i"]))
    if t == "dp":
        return ("d", int(it["y"]), int(it["s"]))
    return None


def active_requests(exclude_id=None):
    try:
        rows = (D.supabase.table("payment_requests").select("id,member_id,items,status")
                .in_("status", list(ACTIVE)).execute().data or [])
    except Exception:
        rows = []
    return [r for r in rows if exclude_id is None or int(r["id"]) != int(exclude_id)]


def lock_map(member_id, years, exclude_id=None):
    """{('m',year,idx) | ('d',year,slot): 'paid' | 'pending'} for one member."""
    locks = {}
    recs = D.records_for_years(years) if years else {}
    for y in years:
        r = recs.get((int(y), int(member_id)))
        if not r:
            continue
        pays = (list(r.get("payments") or []) + [False] * 12)[:12]
        for i in range(12):
            if pays[i]:
                locks[("m", int(y), i)] = "paid"
        for s in (1, 2):
            if r.get(f"down_payment_{s}_paid"):
                locks[("d", int(y), s)] = "paid"
    for r in active_requests(exclude_id):
        if int(r["member_id"]) != int(member_id):
            continue
        for it in (r.get("items") or []):
            k = _item_key(it)
            if k and k not in locks:
                locks[k] = "pending"
    return locks


def parse_items(form, years, member, settings_map, locks):
    """Returns (items, error)."""
    items = []
    for y in years:
        yi = int(y)
        s = settings_map.get(yi) or D.default_annual_setting(yi)
        for i in range(12):
            if form.get(f"m_{yi}_{i}"):
                if locks.get(("m", yi, i)):
                    return None, f"{MONTHS_BN[i]} {yi} মাসটি ইতোমধ্যে জমা বা অপেক্ষমাণ আছে।"
                items.append({"t": "month", "y": yi, "i": i})
        for slot in (1, 2):
            if form.get(f"d_{yi}_{slot}"):
                if float(s.get(f"down_payment_{slot}_amount") or 0) <= 0:
                    return None, f"{yi} সালে ডাউন পেমেন্ট {slot}-এর পরিমাণ নির্ধারিত নেই।"
                if locks.get(("d", yi, slot)):
                    return None, f"{yi} সালের ডাউন পেমেন্ট {slot} ইতোমধ্যে জমা বা অপেক্ষমাণ আছে।"
                items.append({"t": "dp", "y": yi, "s": slot})
    for k in range(1, 4):
        label = (form.get(f"o_label_{k}") or "").strip()
        raw = (form.get(f"o_amt_{k}") or "").strip()
        if not label and not raw:
            continue
        try:
            amt = float(raw)
        except ValueError:
            amt = 0
        if not label or amt <= 0:
            return None, f"অন্যান্য খাত {k}: খাতের নাম ও সঠিক টাকার পরিমাণ দুটোই দিন।"
        items.append({"t": "other", "label": label[:80], "amt": amt})
    if not items:
        return None, "কোন মাস/খাতের জন্য জমা দিয়েছেন তা অন্তত একটি নির্বাচন করুন।"
    return items, None


# ----------------------------------------------------------------------------------------
# Slip upload (private bucket)
# ----------------------------------------------------------------------------------------
def save_slip(file, member_id):
    """Returns (path, mime) or raises ValueError."""
    if not file or not file.filename:
        return None, None
    data = file.read()
    if not data:
        raise ValueError("স্লিপের ফাইলটি খালি।")
    if len(data) > MAX_SLIP_BYTES:
        raise ValueError("স্লিপের ফাইল সর্বোচ্চ 8 MB হতে পারবে।")
    if data[:4] == b"%PDF":
        if len(data) > MAX_PDF_BYTES:
            raise ValueError("PDF স্লিপ সর্বোচ্চ 6 MB হতে পারবে।")
        out, mime, ext = data, "application/pdf", "pdf"
    else:
        try:
            im = Image.open(io.BytesIO(data))
            im.load()
            try:
                from PIL import ImageOps
                im = ImageOps.exif_transpose(im)
            except Exception:
                pass
            im = im.convert("RGB")
            im.thumbnail((1800, 1800), Image.Resampling.LANCZOS)
            bio = io.BytesIO()
            im.save(bio, format="JPEG", quality=82, optimize=True)
            out, mime, ext = bio.getvalue(), "image/jpeg", "jpg"
        except Exception:
            raise ValueError("স্লিপ হিসেবে শুধু ছবি (JPG/PNG/WebP) বা PDF দেওয়া যাবে।")
    D.ensure_bucket(SLIP_BUCKET, public=False)
    path = f"{int(member_id)}/{uuid.uuid4().hex}.{ext}"
    D.supabase.storage.from_(SLIP_BUCKET).upload(path, out, {"content-type": mime, "upsert": "false"})
    return path, mime


# ----------------------------------------------------------------------------------------
# DB helpers
# ----------------------------------------------------------------------------------------
def get_request(req_id):
    rows = D.supabase.table("payment_requests").select("*").eq("id", req_id).limit(1).execute().data or []
    return rows[0] if rows else None


def log_event(req_id, action, reason=None, detail=None):
    a = actor()
    try:
        D.supabase.table("payment_events").insert({
            "request_id": req_id, "actor_role": a["role"] if a["role"] in ROLE_LABEL else "member",
            "actor_member_id": a["member_id"], "action": action,
            "reason": reason or None, "detail": detail or None,
        }).execute()
    except Exception:
        D.app.logger.exception("payment event log failed")


def events_for(req_id):
    try:
        return (D.supabase.table("payment_events").select("*").eq("request_id", req_id)
                .order("created_at").order("id").execute().data or [])
    except Exception:
        return []


def norm_trx(v):
    return re.sub(r"\s+", "", (v or "")).upper()[:60]


def trx_in_use(trx_norm, exclude_id=None):
    if not trx_norm:
        return None
    rows = (D.supabase.table("payment_requests").select("id,status,member_id")
            .eq("trx_norm", trx_norm).neq("status", "cancelled").execute().data or [])
    rows = [r for r in rows if exclude_id is None or int(r["id"]) != int(exclude_id)]
    return rows[0] if rows else None


def _update_if(req_id, expect_status, payload):
    """Atomic-ish state change: only applies when the request is still in expect_status."""
    payload = dict(payload, updated_at=_now_iso())
    q = D.supabase.table("payment_requests").update(payload).eq("id", req_id)
    if isinstance(expect_status, (list, tuple)):
        q = q.in_("status", list(expect_status))
    else:
        q = q.eq("status", expect_status)
    return q.execute().data or []


def _members_by_id():
    return {int(m["id"]): m for m in D.members_all()}


def _decorate(rows, members):
    out = []
    for r in rows:
        r = dict(r)
        m = members.get(int(r["member_id"]))
        r["member"] = m or {"id": r["member_id"], "name": f"সদস্য #{r['member_id']}"}
        r["labels"] = [item_label(i) for i in (r.get("items") or [])]
        r["status_label"] = STATUS_LABEL.get(r.get("status"), r.get("status"))
        r["method_label"] = METHODS.get(r.get("method"), r.get("method"))
        r["created_by_name"] = (members.get(int(r["created_by"])) or {}).get("name") if r.get("created_by") else None
        out.append(r)
    return out


def _years_settings():
    years = D.years_all()
    try:
        smap = D.annual_settings_all(years)
    except Exception:
        smap = {}
    return years, smap


# ----------------------------------------------------------------------------------------
# Nav badge / banner (injected into every page by app.py)
# ----------------------------------------------------------------------------------------
_badge_cache = {}


def head_meta():
    """<meta name="sp-pay" content="kind|count|text"> or '' — read by ui.js."""
    try:
        a = actor()
        if a["role"] == "none":
            return ""
        key = (a["role"], a["member_id"])
        hit = _badge_cache.get(key)
        if hit and time.time() - hit[0] < 8:
            return hit[1]
        kind, count = a["role"], 0
        if a["role"] == "admin":
            count = len(D.supabase.table("payment_requests").select("id").eq("status", "forwarded").execute().data or [])
        elif a["role"] in ("treasurer", "member"):
            if a["role"] == "treasurer":
                count += len(D.supabase.table("payment_requests").select("id").eq("status", "submitted").execute().data or [])
            count += len(D.supabase.table("payment_requests").select("id")
                         .eq("member_id", a["member_id"]).eq("member_seen", False).execute().data or [])
        html = f'<meta name="sp-pay" content="{kind}|{count}">' if schema_ok() or kind == "viewer" else ""
        _badge_cache[key] = (time.time(), html)
        return html
    except Exception:
        return ""


def _bust_badges():
    _badge_cache.clear()


# ----------------------------------------------------------------------------------------
# Pages
# ----------------------------------------------------------------------------------------
@bp.route("/pay")
@login_required
def hub():
    a = actor()
    members = _members_by_id()
    ctx = {"actor": a, "methods": METHODS, "schema_ok": schema_ok(), "treasurer_id": treasurer_id(),
           "mine": [], "queue_treasurer": [], "queue_admin": [], "waiting_treasurer": [],
           "history": [], "recent_done": []}
    if not schema_ok():
        return render_template("pay_hub.html", **ctx)
    sb = D.supabase
    try:
        if a["member_id"]:
            mine = (sb.table("payment_requests").select("*").eq("member_id", a["member_id"])
                    .order("created_at", desc=True).limit(60).execute().data or [])
            ctx["mine"] = _decorate(mine, members)
            unseen = [r["id"] for r in mine if not r.get("member_seen", True)]
            if unseen:
                sb.table("payment_requests").update({"member_seen": True}).in_("id", unseen).execute()
                _bust_badges()
        if a["role"] == "treasurer":
            q = (sb.table("payment_requests").select("*").eq("status", "submitted")
                 .order("created_at").execute().data or [])
            ctx["queue_treasurer"] = _decorate(q, members)
            f = (sb.table("payment_requests").select("*").eq("status", "forwarded")
                 .order("created_at").execute().data or [])
            ctx["waiting_treasurer"] = _decorate(f, members)
        if a["role"] == "admin":
            q = (sb.table("payment_requests").select("*").eq("status", "forwarded")
                 .order("created_at").execute().data or [])
            ctx["queue_admin"] = _decorate(q, members)
            w = (sb.table("payment_requests").select("*").eq("status", "submitted")
                 .order("created_at").execute().data or [])
            ctx["waiting_treasurer"] = _decorate(w, members)
        if a["role"] in ("admin", "treasurer"):
            h = (sb.table("payment_requests").select("*").in_("status", ["completed", "cancelled"])
                 .order("updated_at", desc=True).limit(40).execute().data or [])
            ctx["history"] = _decorate(h, members)
        done = (sb.table("payment_requests").select("id,member_id,items,amount,completed_at,receipt_no")
                .eq("status", "completed").order("completed_at", desc=True).limit(25).execute().data or [])
        ctx["recent_done"] = _decorate(done, members)
    except Exception:
        D.app.logger.exception("pay hub failed")
        flash("তথ্য লোড করতে সমস্যা হয়েছে। Supabase-এ v7.2.0 migration Run করা হয়েছে কি?", "error")
    return render_template("pay_hub.html", **ctx)


def _picker_context(member, exclude_id=None, selected=None):
    years, smap = _years_settings()
    locks = lock_map(member["id"], years, exclude_id)
    ys = []
    for y in years:
        yi = int(y)
        s = smap.get(yi) or D.default_annual_setting(yi)
        mand = list(s.get("mandatory_months") or [True] * 12)
        mand = [(bool(x) if i < len(mand) else True) for i, x in enumerate((mand + [True] * 12)[:12])]
        monthly = _monthly_for(member, s)
        months = []
        for i in range(12):
            months.append({"i": i, "name": MONTHS_BN[i], "mandatory": mand[i], "state": locks.get(("m", yi, i)),
                           "checked": ("m", yi, i) in (selected or set())})
        dps = []
        for slot in (1, 2):
            amt = float(s.get(f"down_payment_{slot}_amount") or 0)
            if amt > 0:
                dps.append({"slot": slot, "amount": amt, "required": bool(s.get(f"down_payment_{slot}_required")),
                            "state": locks.get(("d", yi, slot)), "checked": ("d", yi, slot) in (selected or set())})
        ys.append({"year": yi, "monthly": monthly, "months": months, "dps": dps})
    return {"picker_years": ys}


def _selected_keys(items):
    return {k for k in (_item_key(i) for i in (items or [])) if k}


def _other_items(items):
    return [i for i in (items or []) if i.get("t") == "other"]


@bp.route("/pay/new", methods=["GET", "POST"])
@personal_required
def new_request():
    a = actor()
    if a["role"] == "admin":
        flash("অ্যাডমিন নিজে সরাসরি মাসিক গ্রিডে আপডেট করেন। রিকোয়েস্ট সদস্য/কোষাধ্যক্ষ পাঠান।", "error")
        return redirect(url_for("pay.hub"))
    if not schema_ok():
        flash("আগে Supabase-এ v7.2.0 migration Run করুন।", "error")
        return redirect(url_for("pay.hub"))
    is_tr = a["role"] == "treasurer"
    members = [m for m in D.members_all() if m.get("active", True)]
    # whose account?
    target_id = a["member_id"]
    if is_tr:
        try:
            target_id = int(request.values.get("member_id") or a["member_id"])
        except ValueError:
            target_id = a["member_id"]
    target = next((m for m in members if int(m["id"]) == target_id), None)
    if not target:
        abort(404)
    on_behalf = is_tr and target_id != a["member_id"]
    ctx = dict(actor=a, methods=METHODS, is_treasurer=is_tr, on_behalf=on_behalf, target=target,
               members=members if is_tr else [], error=None, form=request.form,
               pay_info=settings().get("pay_instructions") or "", other_items=[],
               now_date=D.local_now().date().isoformat())
    ctx.update(_picker_context(target))
    if request.method == "POST":
        years, smap = _years_settings()
        locks = lock_map(target_id, years)
        items, err = parse_items(request.form, years, target, smap, locks)
        method = request.form.get("method") or ""
        trx = (request.form.get("trx_id") or "").strip()[:60]
        acc = (request.form.get("account_no") or "").strip()[:60]
        to_acc = (request.form.get("to_account") or "").strip()[:80]
        note = (request.form.get("note") or "").strip()[:500]
        paid_on = (request.form.get("paid_on") or "").strip()
        try:
            amount = float(request.form.get("amount") or 0)
        except ValueError:
            amount = 0
        if not err:
            if method not in METHODS:
                err = "পেমেন্টের মাধ্যম নির্বাচন করুন।"
            elif method == "cash" and not is_tr:
                err = "ক্যাশ জমা শুধু কোষাধ্যক্ষ এন্ট্রি করতে পারেন। আপনি অনলাইনে পাঠালে মাধ্যম নির্বাচন করুন।"
            elif method in MOBILE_METHODS and not trx:
                err = "Transaction ID (TrxID) দেওয়া বাধ্যতামূলক।"
            elif method != "cash" and not acc:
                err = "যে নম্বর/অ্যাকাউন্ট থেকে টাকা পাঠিয়েছেন সেটি দেওয়া বাধ্যতামূলক।"
            elif method != "cash" and not to_acc:
                err = "যে নম্বর/অ্যাকাউন্টে টাকা পাঠিয়েছেন সেটি দেওয়া বাধ্যতামূলক।"
            elif amount <= 0:
                err = "জমার টাকার পরিমাণ সঠিকভাবে দিন।"
        if not err:
            try:
                d = datetime.strptime(paid_on, "%Y-%m-%d").date()
                if d > D.local_now().date():
                    err = "জমার তারিখ ভবিষ্যতের হতে পারবে না।"
            except ValueError:
                err = "জমার তারিখ দিন।"
        slip_file = request.files.get("slip")
        if not err and method != "cash" and (not slip_file or not slip_file.filename):
            err = "জমার স্লিপ/পেমেন্ট কপির ছবি বা PDF আপলোড করুন।"
        tn = norm_trx(trx)
        if not err and tn:
            used = trx_in_use(tn)
            if used:
                err = f"এই Transaction ID দিয়ে আগেই রিকোয়েস্ট (#{used['id']}) পাঠানো হয়েছে।"
        if err:
            ctx["error"] = err
            if items:
                ctx.update(_picker_context(target, selected=_selected_keys(items)))
            ctx["other_items"] = _other_items(items)
            return render_template("pay_new.html", **ctx), 400
        try:
            slip_path, slip_mime = save_slip(slip_file, target_id)
        except ValueError as e:
            ctx["error"] = str(e)
            ctx.update(_picker_context(target, selected=_selected_keys(items)))
            ctx["other_items"] = _other_items(items)
            return render_template("pay_new.html", **ctx), 400
        except Exception:
            D.app.logger.exception("slip upload failed")
            ctx["error"] = "স্লিপ আপলোড হয়নি। একটু পরে আবার চেষ্টা করুন।"
            ctx.update(_picker_context(target, selected=_selected_keys(items)))
            ctx["other_items"] = _other_items(items)
            return render_template("pay_new.html", **ctx), 500
        if is_tr and not on_behalf:
            source, status = "treasurer_self", "forwarded"
        elif is_tr:
            source, status = "treasurer", "forwarded"
        else:
            source, status = "member", "submitted"
        row = {"member_id": target_id, "created_by": a["member_id"], "source": source, "method": method,
               "trx_id": trx or None, "trx_norm": tn or None, "account_no": acc or None, "to_account": to_acc or None, "paid_on": paid_on,
               "amount": amount, "items": items, "slip_path": slip_path, "slip_mime": slip_mime,
               "note": note or None, "status": status,
               "member_seen": not on_behalf}   # on-behalf: the member sees it as an update
        if status == "forwarded":
            row.update(treasurer_id=a["member_id"], treasurer_at=_now_iso(), treasurer_amount=amount)
        try:
            res = D.supabase.table("payment_requests").insert(row).execute().data or []
        except Exception as e:
            D.app.logger.exception("payment request insert failed")
            ctx["error"] = ("এই Transaction ID ইতোমধ্যে ব্যবহৃত হয়েছে।" if "trx" in str(e).lower()
                            else "রিকোয়েস্ট সংরক্ষণ হয়নি। Supabase migration Run করা হয়েছে কি?")
            ctx.update(_picker_context(target, selected=_selected_keys(items)))
            ctx["other_items"] = _other_items(items)
            return render_template("pay_new.html", **ctx), 500
        rid = res[0]["id"]
        log_event(rid, "created", detail={"items": items, "amount": amount, "source": source,
                                          "on_behalf_of": target_id if on_behalf else None})
        if status == "forwarded":
            log_event(rid, "forwarded", detail={"auto": True, "note": "কোষাধ্যক্ষ নিজে এন্ট্রি করেছেন"})
        _bust_badges()
        notify("forwarded" if status == "forwarded" else "submitted", {**row, "id": rid})
        flash("রিকোয়েস্ট পাঠানো হয়েছে। " + ("অ্যাডমিনের চূড়ান্ত অনুমোদনের অপেক্ষায়।" if status == "forwarded"
                                              else "কোষাধ্যক্ষ যাচাই করবেন।"), "ok")
        return redirect(url_for("pay.detail", req_id=rid))
    return render_template("pay_new.html", **ctx)


def _can_view(a, r):
    if a["role"] in ("admin", "treasurer"):
        return True
    return a["member_id"] is not None and int(r["member_id"]) == int(a["member_id"])


@bp.route("/pay/<int:req_id>")
@login_required
def detail(req_id):
    a = actor()
    r = get_request(req_id)
    if not r:
        abort(404)
    if a["role"] == "viewer" or not _can_view(a, r):
        abort(403)
    members = _members_by_id()
    r = _decorate([r], members)[0]
    years, smap = _years_settings()
    items = r.get("items") or []
    exp = expected_amount(r["member"], items, smap) if r["member"].get("id") in members else 0
    ctx = dict(r=r, actor=a, events=events_for(req_id), expected=exp, roles=ROLE_LABEL,
               actions=ACTION_LABEL, members=members, methods=METHODS, error=None,
               own=(a["member_id"] is not None and int(r["member_id"]) == int(a["member_id"])))
    if a["role"] == "treasurer" and r["status"] == "submitted" and not ctx["own"]:
        ctx.update(_picker_context(r["member"], exclude_id=req_id, selected=_selected_keys(items)))
        ctx["other_items"] = _other_items(items)
    # mark as seen for the owner
    if ctx["own"] and not r.get("member_seen", True):
        D.supabase.table("payment_requests").update({"member_seen": True}).eq("id", req_id).execute()
        _bust_badges()
    return render_template("pay_detail.html", **ctx)


@bp.route("/pay/<int:req_id>/slip")
@login_required
def slip(req_id):
    a = actor()
    r = get_request(req_id)
    if not r or not r.get("slip_path"):
        abort(404)
    if a["role"] == "viewer" or not _can_view(a, r):
        abort(403)
    try:
        data = D.supabase.storage.from_(SLIP_BUCKET).download(r["slip_path"])
    except Exception:
        D.app.logger.exception("slip download failed")
        abort(404)
    resp = Response(data, mimetype=r.get("slip_mime") or "image/jpeg")
    resp.headers["Content-Disposition"] = "inline"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    return resp


def _reason():
    return (request.form.get("reason") or "").strip()[:500]


@bp.route("/pay/<int:req_id>/forward", methods=["POST"])
@personal_required
@treasurer_required
def forward(req_id):
    a = actor()
    r = get_request(req_id)
    if not r:
        abort(404)
    if r["status"] != "submitted":
        flash("এই রিকোয়েস্টটি আর যাচাইয়ের অপেক্ষায় নেই।", "error")
        return redirect(url_for("pay.detail", req_id=req_id))
    if int(r["member_id"]) == int(a["member_id"]):
        abort(403)
    member = D.member_by_id(r["member_id"])
    years, smap = _years_settings()
    locks = lock_map(r["member_id"], years, exclude_id=req_id)
    items, err = parse_items(request.form, years, member, smap, locks)
    try:
        amount = float(request.form.get("amount") or 0)
    except ValueError:
        amount = 0
    if not err and amount <= 0:
        err = "প্রাপ্ত টাকার পরিমাণ দিন।"
    if not err and request.form.get("received") != "1":
        err = "টাকা হাতে/অ্যাকাউন্টে পেয়েছেন — এই ঘরে টিক দিয়ে নিশ্চিত করুন।"
    if err:
        flash(err, "error")
        return redirect(url_for("pay.detail", req_id=req_id))
    note = (request.form.get("note") or "").strip()[:500]
    done = _update_if(req_id, "submitted", {
        "items": items, "status": "forwarded", "treasurer_id": a["member_id"],
        "treasurer_at": _now_iso(), "treasurer_note": note or None, "treasurer_amount": amount,
        "return_reason": None,
    })
    if not done:
        flash("রিকোয়েস্টের অবস্থা ইতোমধ্যে বদলে গেছে।", "error")
        return redirect(url_for("pay.hub"))
    log_event(req_id, "forwarded", reason=note, detail={
        "requested_items": r.get("items"), "confirmed_items": items,
        "requested_amount": float(r.get("amount") or 0), "received_amount": amount})
    _bust_badges()
    notify("forwarded", {**r, "items": items, "amount": amount})
    flash("যাচাই সম্পন্ন — রিকোয়েস্ট অ্যাডমিনের কাছে ফরোয়ার্ড করা হয়েছে।", "ok")
    return redirect(url_for("pay.hub"))


@bp.route("/pay/<int:req_id>/cancel", methods=["POST"])
@login_required
def cancel(req_id):
    a = actor()
    r = get_request(req_id)
    if not r:
        abort(404)
    if r["status"] not in ACTIVE:
        flash("এই রিকোয়েস্ট আর বাতিল করা যাবে না।", "error")
        return redirect(url_for("pay.detail", req_id=req_id))
    reason = _reason()
    own = a["member_id"] is not None and int(r["member_id"]) == int(a["member_id"])
    if a["role"] == "admin" or a["role"] == "treasurer":
        allowed = True
        if a["role"] == "treasurer" and own and r["source"] != "treasurer_self" and r["status"] != "submitted":
            allowed = False
        if len(reason) < 5:
            flash("বাতিল করার কারণ লিখুন (কমপক্ষে ৫ অক্ষর)।", "error")
            return redirect(url_for("pay.detail", req_id=req_id))
        who = a["role"]
    elif own and a["role"] == "member":
        allowed = r["status"] == "submitted"
        who = "member"
        reason = reason or "সদস্য নিজে প্রত্যাহার করেছেন"
    else:
        abort(403)
    if not allowed:
        flash("কোষাধ্যক্ষ যাচাই করে ফেলেছেন — এখন বাতিল করতে কোষাধ্যক্ষ বা অ্যাডমিনের সাথে যোগাযোগ করুন।", "error")
        return redirect(url_for("pay.detail", req_id=req_id))
    done = _update_if(req_id, ACTIVE, {
        "status": "cancelled", "cancel_reason": reason, "cancelled_by": who,
        "cancelled_at": _now_iso(), "member_seen": (who == "member")})
    if not done:
        flash("রিকোয়েস্টের অবস্থা ইতোমধ্যে বদলে গেছে।", "error")
        return redirect(url_for("pay.hub"))
    log_event(req_id, "cancelled", reason=reason)
    _bust_badges()
    notify("cancelled", {**r, "cancel_reason": reason, "cancelled_by": who})
    flash("রিকোয়েস্ট বাতিল করা হয়েছে।", "ok")
    return redirect(url_for("pay.hub"))


@bp.route("/pay/<int:req_id>/return", methods=["POST"])
@admin_only
def return_to_treasurer(req_id):
    r = get_request(req_id)
    if not r:
        abort(404)
    reason = _reason()
    if r["status"] != "forwarded":
        flash("শুধু ফরোয়ার্ড করা রিকোয়েস্ট ফেরত পাঠানো যায়।", "error")
    elif r["source"] == "treasurer_self":
        flash("কোষাধ্যক্ষের নিজের জমা ফেরত পাঠানোর জায়গা নেই — কারণসহ বাতিল করুন।", "error")
    elif len(reason) < 5:
        flash("ফেরত পাঠানোর কারণ লিখুন (কমপক্ষে ৫ অক্ষর)।", "error")
    else:
        done = _update_if(req_id, "forwarded", {"status": "submitted", "return_reason": reason})
        if done:
            log_event(req_id, "returned", reason=reason)
            _bust_badges()
            notify("returned", {**r, "return_reason": reason})
            flash("রিকোয়েস্ট কারণসহ কোষাধ্যক্ষের কাছে ফেরত পাঠানো হয়েছে।", "ok")
        else:
            flash("রিকোয়েস্টের অবস্থা ইতোমধ্যে বদলে গেছে।", "error")
    return redirect(url_for("pay.detail", req_id=req_id) if request.form.get("back") == "detail" else url_for("pay.hub"))


def apply_items(member_id, items):
    """Write confirmed items into the monthly grid / down-payment flags."""
    by_year = {}
    for it in items:
        if it.get("t") == "month":
            by_year.setdefault(int(it["y"]), {"m": set(), "d": set()})["m"].add(int(it["i"]))
        elif it.get("t") == "dp":
            by_year.setdefault(int(it["y"]), {"m": set(), "d": set()})["d"].add(int(it["s"]))
    sb = D.supabase
    for y, d in by_year.items():
        rows = (sb.table("annual_records").select("*").eq("year", y).eq("member_id", member_id)
                .limit(1).execute().data or [])
        if rows:
            pays = (list(rows[0].get("payments") or []) + [False] * 12)[:12]
            for i in d["m"]:
                pays[i] = True
            payload = {"payments": pays, "updated_at": _now_iso()}
            for s in d["d"]:
                payload[f"down_payment_{s}_paid"] = True
            sb.table("annual_records").update(payload).eq("year", y).eq("member_id", member_id).execute()
        else:
            pays = [False] * 12
            for i in d["m"]:
                pays[i] = True
            row = {"year": y, "member_id": member_id, "payments": pays, "down_payment_1": 0, "down_payment_2": 0,
                   "down_payment_1_paid": 1 in d["d"], "down_payment_2_paid": 2 in d["d"]}
            sb.table("annual_records").insert(row).execute()


@bp.route("/pay/<int:req_id>/approve", methods=["POST"])
@admin_only
def approve(req_id):
    r = get_request(req_id)
    if not r:
        abort(404)
    if r["status"] != "forwarded":
        flash("এই রিকোয়েস্টটি অনুমোদনের অপেক্ষায় নেই।", "error")
        return redirect(url_for("pay.hub"))
    years, _ = _years_settings()
    ys = {int(y) for y in years}
    for it in (r.get("items") or []):
        if it.get("t") in ("month", "dp") and int(it["y"]) not in ys:
            flash(f"{it['y']} সাল সিস্টেমে নেই — আগে বছর যোগ করুন।", "error")
            return redirect(url_for("pay.detail", req_id=req_id))
    receipt = f"SP-{D.local_now().year}-{int(req_id):05d}"
    done = _update_if(req_id, "forwarded", {
        "status": "completed", "completed_at": _now_iso(), "receipt_no": receipt, "member_seen": False})
    if not done:
        flash("রিকোয়েস্টের অবস্থা ইতোমধ্যে বদলে গেছে।", "error")
        return redirect(url_for("pay.hub"))
    try:
        apply_items(int(r["member_id"]), r.get("items") or [])
    except Exception:
        D.app.logger.exception("applying payment items failed")
        _update_if(req_id, "completed", {"status": "forwarded", "completed_at": None, "receipt_no": None})
        flash("হিসাব আপডেট করতে সমস্যা হয়েছে — রিকোয়েস্ট আগের অবস্থায় ফেরানো হয়েছে। আবার চেষ্টা করুন।", "error")
        return redirect(url_for("pay.detail", req_id=req_id))
    log_event(req_id, "completed", detail={"receipt_no": receipt, "items": r.get("items")})
    _bust_badges()
    notify("completed", {**r, "receipt_no": receipt})
    flash(f"অনুমোদিত ✔ রশিদ নং {receipt} — মাসিক হিসাব আপডেট হয়েছে, এখন সবার জন্য দৃশ্যমান।", "ok")
    nxt = url_for("pay.hub")
    return redirect(nxt)


# ----------------------------------------------------------------------------------------
# Admin: treasurer, login methods, passwords
# ----------------------------------------------------------------------------------------
def _gen_pin():
    import secrets
    return "".join(secrets.choice("0123456789") for _ in range(6))


@bp.route("/admin/pay-settings", methods=["GET", "POST"])
@admin_only
def admin_settings():
    if request.method == "POST":
        act = request.form.get("action")
        if act == "treasurer":
            raw = (request.form.get("treasurer_member_id") or "").strip()
            set_setting("treasurer_member_id", raw if raw.isdigit() else "")
            flash("কোষাধ্যক্ষ নির্ধারণ সংরক্ষিত হয়েছে।", "ok")
        elif act == "logins":
            master = request.form.get("master_login_enabled") == "1"
            personal = request.form.get("personal_login_enabled") == "1"
            if not master and not personal:
                flash("দুটো লগইনই বন্ধ করা যাবে না — সদস্যরা ঢুকতে পারবেন না।", "error")
            else:
                set_setting("master_login_enabled", "1" if master else "0")
                set_setting("personal_login_enabled", "1" if personal else "0")
                flash("লগইন পদ্ধতির সেটিং সংরক্ষিত হয়েছে।", "ok")
        elif act == "instructions":
            set_setting("pay_instructions", (request.form.get("pay_instructions") or "").strip()[:1000])
            flash("জমা দেওয়ার নির্দেশনা সংরক্ষিত হয়েছে।", "ok")
        elif act == "set_password":
            try:
                mid = int(request.form.get("member_id") or 0)
            except ValueError:
                mid = 0
            pw = (request.form.get("password") or "").strip()
            if not D.member_by_id(mid):
                flash("সদস্য পাওয়া যায়নি।", "error")
            elif len(pw) < MIN_PASSWORD_LEN:
                flash(f"অস্থায়ী পাসওয়ার্ড কমপক্ষে {MIN_PASSWORD_LEN} অক্ষরের হতে হবে।", "error")
            else:
                D.supabase.table("members").update({
                    "login_password_hash": generate_password_hash(pw), "must_change_password": True,
                }).eq("id", mid).execute()
                _fails.pop(mid, None)
                flash(f"সদস্য নং {mid}-এর অস্থায়ী পাসওয়ার্ড সেট হয়েছে — প্রথম লগইনে তিনি বদলে নেবেন।", "ok")
        return redirect(url_for("pay.admin_settings"))
    members = D.members_all()
    return render_template("pay_settings.html", members=members, st=settings(), schema_ok=schema_ok(),
                           treasurer_id=treasurer_id(), push_on=push_enabled(),
                           mail_on=bool(D.mail_configured()))


@bp.route("/admin/pay-credentials", methods=["POST"])
@admin_only
def admin_generate_credentials():
    """Create temporary 6-digit passwords. Shown ONCE on a printable page, only hashes are stored."""
    mode = request.form.get("mode")
    members = [m for m in D.members_all() if m.get("active", True)]
    if mode == "one":
        try:
            mid = int(request.form.get("member_id") or 0)
        except ValueError:
            mid = 0
        targets = [m for m in members if int(m["id"]) == mid]
    elif mode == "missing":
        targets = [m for m in members if not m.get("login_password_hash")]
    else:
        abort(400)
    rows = []
    for m in targets:
        pin = _gen_pin()
        D.supabase.table("members").update({
            "login_password_hash": generate_password_hash(pin), "must_change_password": True,
        }).eq("id", m["id"]).execute()
        _fails.pop(int(m["id"]), None)
        rows.append({"id": m["id"], "name": m["name"], "phone": m.get("phone") or "", "pin": pin})
    if not rows:
        flash("কোনো সদস্যের জন্য নতুন পাসওয়ার্ড তৈরির প্রয়োজন নেই।", "error")
        return redirect(url_for("pay.admin_settings"))
    return render_template("pay_credentials.html", rows=rows, now=D.local_now())



# ----------------------------------------------------------------------------------------
# Notifications: phone/browser push (free, Web Push + VAPID) and optional e-mail
# ----------------------------------------------------------------------------------------
def vapid_keys():
    pub = (os.environ.get("VAPID_PUBLIC_KEY") or "").strip()
    priv = (os.environ.get("VAPID_PRIVATE_KEY") or "").strip()
    return (pub, priv) if pub and priv else (None, None)


def push_enabled():
    return bool(vapid_keys()[0])


def _b64u(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def generate_vapid_keys():
    """Create a fresh VAPID key pair (raw base64url, the format pywebpush accepts)."""
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives import serialization
    key = ec.generate_private_key(ec.SECP256R1())
    d = key.private_numbers().private_value.to_bytes(32, "big")
    pub = key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return _b64u(pub), _b64u(d)


def _event_text(event, r, member_name):
    n = len(r.get("items") or [])
    amt = "{:,.0f}".format(float(r.get("amount") or 0))
    if event == "submitted":
        return "নতুন জমার রিকোয়েস্ট", f"{member_name} — {amt} ৳ ({n}টি আইটেম) আপনার যাচাইয়ের অপেক্ষায়।"
    if event == "forwarded":
        return "অনুমোদনের অপেক্ষায়", f"{member_name} — {amt} ৳। কোষাধ্যক্ষ যাচাই করে ফরোয়ার্ড করেছেন।"
    if event == "completed":
        return "জমা অনুমোদিত ✔", f"{member_name} — {amt} ৳ হিসাবে যুক্ত হয়েছে। রশিদ নং {r.get('receipt_no') or ''}"
    if event == "returned":
        return "অ্যাডমিন ফেরত পাঠিয়েছেন", f"{member_name} — কারণ: {r.get('return_reason') or ''}"
    return "রিকোয়েস্ট বাতিল", f"{member_name} — {amt} ৳। কারণ: {r.get('cancel_reason') or ''}"


def _recipients(event, r, actor_member_id):
    """[(member_id | None for admin)] — never the person who just acted."""
    tid, out = treasurer_id(), []
    if event == "submitted" and tid:
        out.append(tid)
    elif event == "forwarded":
        out.append(None)
    elif event == "completed":
        out += [int(r["member_id"])]
        if r.get("created_by") and int(r["created_by"]) != int(r["member_id"]):
            out.append(int(r["created_by"]))
    elif event == "returned" and tid:
        out.append(tid)
    elif event == "cancelled":
        by = r.get("cancelled_by")
        if by == "member":
            if tid:
                out.append(tid)
        else:
            out.append(int(r["member_id"]))
            if by == "admin" and tid:
                out.append(tid)
    seen, final = set(), []
    for m in out:
        if m is not None and actor_member_id is not None and int(m) == int(actor_member_id):
            continue
        if m not in seen:
            seen.add(m)
            final.append(m)
    return final


def _send_push(member_id, title, body, url):
    """member_id None = admin devices. Returns number of devices reached."""
    pub, priv = vapid_keys()
    if not pub:
        return 0
    try:
        from pywebpush import webpush, WebPushException
    except ImportError:
        D.app.logger.warning("pywebpush not installed — push skipped")
        return 0
    q = D.supabase.table("push_subscriptions").select("*")
    q = q.eq("role", "admin") if member_id is None else q.eq("member_id", int(member_id))
    subs = q.execute().data or []
    sent = 0
    payload = json.dumps({"title": title, "body": body, "url": url}, ensure_ascii=False)
    for sub in subs:
        try:
            webpush(subscription_info={"endpoint": sub["endpoint"], "keys": {"p256dh": sub["p256dh"], "auth": sub["auth"]}},
                    data=payload, vapid_private_key=priv,
                    vapid_claims={"sub": os.environ.get("VAPID_SUBJECT") or "mailto:admin@example.com"}, ttl=86400)
            sent += 1
        except WebPushException as e:
            code = getattr(getattr(e, "response", None), "status_code", None)
            if code in (404, 410):      # device unsubscribed — clean up
                try:
                    D.supabase.table("push_subscriptions").delete().eq("endpoint", sub["endpoint"]).execute()
                except Exception:
                    pass
            else:
                D.app.logger.warning("push failed (%s): %s", code, e)
        except Exception:
            D.app.logger.exception("push failed")
    return sent


def _deliver(event, r, actor_member_id, members):
    try:
        m = members.get(int(r["member_id"])) or {}
        title, body = _event_text(event, r, m.get("name") or f"সদস্য #{r['member_id']}")
        url = f"/pay/{r['id']}"
        admin_mail = (os.environ.get("ADMIN_NOTIFY_EMAIL") or "").strip()
        for rid in _recipients(event, r, actor_member_id):
            try:
                _send_push(rid, title, body, url)
            except Exception:
                D.app.logger.exception("push delivery failed")
            to = admin_mail if rid is None else ((members.get(int(rid)) or {}).get("personal_email") or "").strip()
            if to:
                try:
                    D.send_mail(to, f"সম্মিলিত প্রয়াস — {title}", f"{title}\n\n{body}\n\nবিস্তারিত: /pay/{r['id']} (সাইটে লগইন করে দেখুন)")
                except Exception:
                    D.app.logger.exception("notification email failed")
    except Exception:
        D.app.logger.exception("notify failed")


def notify(event, r):
    """Fire-and-forget: a notification problem must never break the payment workflow."""
    try:
        members = _members_by_id()
        actor_mid = actor()["member_id"]
        args = (event, dict(r), actor_mid, members)
        if os.environ.get("PAY_NOTIFY_SYNC") == "1":
            _deliver(*args)
        else:
            threading.Thread(target=_deliver, args=args, daemon=True).start()
    except Exception:
        D.app.logger.exception("notify scheduling failed")


@bp.route("/pay/push/key")
@login_required
def push_key():
    pub, _ = vapid_keys()
    return {"enabled": bool(pub), "key": pub, "role": actor()["role"]}


@bp.route("/pay/push/subscribe", methods=["POST"])
@login_required
def push_subscribe():
    a = actor()
    if a["role"] == "viewer" or not request.is_json:
        abort(403)
    d = request.get_json(silent=True) or {}
    keys = d.get("keys") or {}
    ep, p256, au = d.get("endpoint"), keys.get("p256dh"), keys.get("auth")
    if not (isinstance(ep, str) and ep.startswith("https://") and p256 and au):
        abort(400)
    D.supabase.table("push_subscriptions").delete().eq("endpoint", ep).execute()
    D.supabase.table("push_subscriptions").insert({
        "member_id": a["member_id"], "role": "admin" if a["role"] == "admin" else "member",
        "endpoint": ep, "p256dh": p256, "auth": au, "user_agent": (request.headers.get("User-Agent") or "")[:200]}).execute()
    return {"ok": True}


@bp.route("/pay/push/unsubscribe", methods=["POST"])
@login_required
def push_unsubscribe():
    if not request.is_json:
        abort(403)
    ep = (request.get_json(silent=True) or {}).get("endpoint")
    if isinstance(ep, str):
        D.supabase.table("push_subscriptions").delete().eq("endpoint", ep).execute()
    return {"ok": True}


@bp.route("/pay/push/test", methods=["POST"])
@login_required
def push_test():
    a = actor()
    if a["role"] == "viewer":
        abort(403)
    n = _send_push(None if a["role"] == "admin" else a["member_id"], "টেস্ট নোটিফিকেশন ✅",
                   "ফোনে নোটিফিকেশন ঠিকমতো কাজ করছে।", "/pay")
    return {"ok": True, "sent": n}


@bp.route("/admin/pay-vapid", methods=["POST"])
@admin_only
def admin_vapid():
    pub, priv = generate_vapid_keys()
    return render_template("pay_vapid.html", pub=pub, priv=priv)


# ----------------------------------------------------------------------------------------
# Money receipt + reports
# ----------------------------------------------------------------------------------------
_TZ = ZoneInfo("Asia/Dhaka")


def _local(ts):
    if not ts:
        return None
    try:
        return datetime.fromisoformat(str(ts).replace("Z", "+00:00")).astimezone(_TZ)
    except Exception:
        return None


@bp.route("/pay/<int:req_id>/receipt")
@login_required
def receipt(req_id):
    a = actor()
    r = get_request(req_id)
    if not r or r["status"] != "completed":
        abort(404)
    if a["role"] == "viewer" or not _can_view(a, r):
        abort(403)
    members = _members_by_id()
    r = _decorate([r], members)[0]
    tr = members.get(int(r["treasurer_id"])) if r.get("treasurer_id") else None
    return render_template("pay_receipt.html", r=r, treasurer=tr, done=_local(r.get("completed_at")),
                           created=_local(r.get("created_at")))


def _report_rows(args):
    members = _members_by_id()
    rows = (D.supabase.table("payment_requests").select("*").eq("status", args["status"])
            .order("created_at", desc=True).limit(5000).execute().data or [])
    out = []
    for r in _decorate(rows, members):
        stamp = _local(r.get("completed_at") if args["status"] == "completed" else (r.get("cancelled_at") or r.get("updated_at")))
        d = stamp.date().isoformat() if stamp else ""
        if args["frm"] and d < args["frm"]:
            continue
        if args["to"] and d > args["to"]:
            continue
        if args["method"] and r.get("method") != args["method"]:
            continue
        if args["member"] and int(r["member_id"]) != args["member"]:
            continue
        r["stamp_date"] = d
        out.append(r)
    return out


def _report_args():
    today = D.local_now().date()
    st = request.args.get("status") if request.args.get("status") in ("completed", "cancelled") else "completed"
    try:
        mem = int(request.args.get("member") or 0)
    except ValueError:
        mem = 0
    def _d(v, default):
        v = (v if v is not None else default) or ""
        return v if re.fullmatch(r"\d{4}-\d{2}-\d{2}", v) else ""
    return {"status": st, "frm": _d(request.args.get("from"), f"{today.year}-01-01"),
            "to": _d(request.args.get("to"), today.isoformat()),
            "method": request.args.get("method") if request.args.get("method") in METHODS else "",
            "member": mem}


@bp.route("/pay/report")
@login_required
def report():
    a = actor()
    if a["role"] not in ("admin", "treasurer"):
        abort(403)
    args = _report_args()
    rows = _report_rows(args)
    by_method, by_member, by_other, months, dps = {}, {}, {}, 0, 0
    total = 0.0
    for r in rows:
        amt = float(r.get("amount") or 0)
        total += amt
        by_method[r["method_label"]] = by_method.get(r["method_label"], 0) + amt
        k = (r["member"]["id"], r["member"]["name"])
        by_member[k] = by_member.get(k, 0) + amt
        for it in (r.get("items") or []):
            if it.get("t") == "month":
                months += 1
            elif it.get("t") == "dp":
                dps += 1
            else:
                lab = it.get("label") or "অন্যান্য"
                by_other[lab] = by_other.get(lab, 0) + float(it.get("amt") or 0)
    members = [m for m in D.members_all()]
    qs = "&".join(f"{k}={v}" for k, v in (("status", args["status"]), ("from", args["frm"]), ("to", args["to"]),
                                          ("method", args["method"]), ("member", args["member"] or "")))
    return render_template("pay_report.html", rows=rows, args=args, total=total, by_method=sorted(by_method.items()),
                           by_member=sorted(by_member.items(), key=lambda x: -x[1]), by_other=sorted(by_other.items()),
                           months=months, dps=dps, methods=METHODS, members=members, qs=qs, actor=a, now=D.local_now())


@bp.route("/pay/report.csv")
@login_required
def report_csv():
    a = actor()
    if a["role"] not in ("admin", "treasurer"):
        abort(403)
    args = _report_args()
    rows = _report_rows(args)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["রশিদ নং", "তারিখ", "সদস্য নং", "নাম", "মাধ্যম", "TrxID", "প্রেরকের নম্বর", "প্রাপকের নম্বর",
                "টাকা", "কিসের জন্য", "অবস্থা", "কোষাধ্যক্ষ", "বাতিলের কারণ"])
    members = _members_by_id()
    for r in rows:
        tr = members.get(int(r["treasurer_id"])) if r.get("treasurer_id") else None
        def safe(v):   # neutralise spreadsheet formulas
            v = "" if v is None else str(v)
            return ("'" + v) if v[:1] in ("=", "+", "-", "@") else v
        w.writerow([safe(r.get("receipt_no")), r["stamp_date"], r["member"]["id"], safe(r["member"]["name"]),
                    r["method_label"], safe(r.get("trx_id")), safe(r.get("account_no")), safe(r.get("to_account")),
                    int(float(r.get("amount") or 0)), safe(" | ".join(r["labels"])), r["status_label"],
                    safe(tr["name"] if tr else ""), safe(r.get("cancel_reason"))])
    resp = Response("﻿" + buf.getvalue(), mimetype="text/csv")
    resp.headers["Content-Disposition"] = f"attachment; filename=payments-{D.local_now().date().isoformat()}.csv"
    return resp


def init(app, deps):
    for k, v in deps.items():
        setattr(D, k, v)
    D.app = app
    app.register_blueprint(bp)
    app.before_request(gate)

    @app.template_filter("money")
    def _money(v):
        try:
            return "{:,.0f}".format(float(v or 0))
        except Exception:
            return "0"
