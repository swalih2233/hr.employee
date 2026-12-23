import base64
import calendar
import json
import logging
import mimetypes
import os
import smtplib
import ssl
import threading
from datetime import date, datetime
from email.mime.image import MIMEImage
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.db import connections
from django.template.loader import render_to_string
from django.utils import timezone
from django.utils.html import strip_tags

logger = logging.getLogger(__name__)

_BIRTHDAY_LOCK = threading.Lock()


def _today_local():
    try:
        return timezone.localdate()
    except Exception:
        return date.today()


def _get_log_path():
    media_root = getattr(settings, "MEDIA_ROOT", None) or os.path.join(settings.BASE_DIR, "media")
    os.makedirs(media_root, exist_ok=True)
    return os.path.join(media_root, "birthday_wishes_sent.json")


def _load_sent_log():
    path = _get_log_path()
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
            return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_sent_log(data):
    path = _get_log_path()
    # Keep at most the most recent 14 days to prevent unbounded growth
    trimmed_keys = sorted(k for k in data.keys() if not k.startswith("__"))[-14:]
    cleaned = {k: data[k] for k in trimmed_keys}
    if "__checked_date__" in data:
        cleaned["__checked_date__"] = data["__checked_date__"]
    try:
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(cleaned, fh)
    except Exception:
        logger.exception("Failed writing birthday notification log")


def _is_birthday_match(dob, target_date):
    if not dob or not target_date:
        return False
    if dob.month == target_date.month and dob.day == target_date.day:
        return True
    # Handle Feb 29 birthdays on Feb 28 in non-leap years
    if dob.month == 2 and dob.day == 29 and not calendar.isleap(target_date.year):
        return target_date.month == 2 and target_date.day == 28
    return False


def _get_birthday_banner_path():
    candidate = os.path.join(settings.BASE_DIR, "static", "images", "birthday_banner.jpg")
    return candidate if os.path.exists(candidate) else None


def _build_inline_image_part(cid, img_path):
    """Build a MIMEImage part with explicit subtype so Gmail/iOS and Python 3.9 imghdr never fail."""
    mime_type, _ = mimetypes.guess_type(img_path)
    subtype = mime_type.split("/", 1)[1] if mime_type and mime_type.startswith("image/") else "jpeg"
    with open(img_path, "rb") as img_fh:
        mime_img = MIMEImage(img_fh.read(), _subtype=subtype)
    mime_img.add_header("Content-ID", f"<{cid}>")
    mime_img.add_header("Content-Disposition", "inline", filename=os.path.basename(img_path))
    return mime_img


def send_html_email(subject, html_content, recipient_list, cc_list=None, inline_images=None):
    """Send HTML email via Django backend (tests/console) or Gmail SSL/TLS SMTP."""
    clean_to = []
    for addr in recipient_list or []:
        if addr and isinstance(addr, str) and "@" in addr and addr.strip() not in clean_to:
            clean_to.append(addr.strip())

    clean_cc = []
    for addr in cc_list or []:
        if addr and isinstance(addr, str) and "@" in addr:
            stripped = addr.strip()
            if stripped not in clean_to and stripped not in clean_cc:
                clean_cc.append(stripped)

    if not clean_to and clean_cc:
        clean_to = [clean_cc.pop(0)]

    if not clean_to:
        return False

    from_email = getattr(settings, "DEFAULT_FROM_EMAIL", None) or getattr(settings, "EMAIL_HOST_USER", "mavendoer802@gmail.com")
    backend = getattr(settings, "EMAIL_BACKEND", "")

    if backend and not backend.endswith("smtp.EmailBackend"):
        plain_text = strip_tags(html_content)
        email_msg = EmailMultiAlternatives(
            subject=subject,
            body=plain_text,
            from_email=from_email,
            to=clean_to,
            cc=clean_cc,
        )
        email_msg.attach_alternative(html_content, "text/html")
        for cid, img_path in (inline_images or {}).items():
            if img_path and os.path.exists(img_path):
                email_msg.attach(_build_inline_image_part(cid, img_path))
        email_msg.send(fail_silently=False)
        return True

    clean_user = (getattr(settings, "EMAIL_HOST_USER", None) or "mavendoer802@gmail.com").strip()
    clean_pass = (getattr(settings, "EMAIL_HOST_PASSWORD", "") or "").replace(" ", "").strip()
    all_recipients = list(clean_to) + clean_cc

    has_inline = bool(inline_images and any(p and os.path.exists(p) for p in inline_images.values()))
    if has_inline:
        msg = MIMEMultipart("related")
        alt_part = MIMEMultipart("alternative")
        alt_part.attach(MIMEText(html_content, "html", "utf-8"))
        msg.attach(alt_part)
        for cid, img_path in (inline_images or {}).items():
            if img_path and os.path.exists(img_path):
                msg.attach(_build_inline_image_part(cid, img_path))
    else:
        msg = MIMEMultipart("alternative")
        msg.attach(MIMEText(html_content, "html", "utf-8"))

    msg["Subject"] = subject
    msg["From"] = f"Mavendoer <{from_email or clean_user}>"
    msg["To"] = ", ".join(clean_to)
    if clean_cc:
        msg["Cc"] = ", ".join(clean_cc)
    msg_str = msg.as_string()

    smtp_errors = []
    for label, port, is_ssl in [("Port 465 SSL", 465, True), ("Port 587 TLS", 587, False)]:
        server = None
        try:
            context = ssl.create_default_context()
            if is_ssl:
                server = smtplib.SMTP_SSL("smtp.gmail.com", port, context=context, timeout=15)
            else:
                server = smtplib.SMTP("smtp.gmail.com", port, timeout=15)
                server.ehlo()
                server.starttls(context=context)
                server.ehlo()

            server.set_debuglevel(0)
            try:
                server.login(clean_user, clean_pass)
            except (smtplib.SMTPServerDisconnected, smtplib.SMTPAuthenticationError):
                if server:
                    try:
                        server.close()
                    except Exception:
                        pass
                if is_ssl:
                    server = smtplib.SMTP_SSL("smtp.gmail.com", port, context=context, timeout=15)
                else:
                    server = smtplib.SMTP("smtp.gmail.com", port, timeout=15)
                    server.ehlo()
                    server.starttls(context=context)
                    server.ehlo()
                code, resp = server.docmd("AUTH", "LOGIN")
                if code == 334:
                    code, resp = server.docmd(base64.b64encode(clean_user.encode()).decode())
                    if code == 334:
                        code, resp = server.docmd(base64.b64encode(clean_pass.encode()).decode())
                if code not in (235, 503):
                    raise smtplib.SMTPAuthenticationError(code, resp)

            server.sendmail(from_email or clean_user, all_recipients, msg_str)
            logger.info("Birthday email '%s' sent via %s to %s (cc=%s)", subject, label, clean_to, clean_cc)
            return True
        except Exception as exc:
            logger.warning("Birthday email failed via %s: %s", label, exc)
            smtp_errors.append(f"{label}: {exc}")
        finally:
            if server:
                try:
                    server.quit()
                except Exception:
                    pass

    logger.error("Failed sending birthday email '%s': %s", subject, " | ".join(smtp_errors))
    return False


def _resolve_active_birthday_role(user):
    """Return (role_label, profile_obj) for an active user, or (None, None) if offboarded."""
    from employe.models import Employe
    from managers.models import Founder, Manager

    founder = Founder.objects.filter(user=user).first()
    if founder:
        return "founder", founder

    active_mgr = Manager.objects.filter(user=user, is_active=True).first()
    if active_mgr:
        return "manager", active_mgr

    # If user had a Manager record that was explicitly offboarded and has no active Employee record, skip
    active_emp = Employe.objects.filter(user=user, is_active=True).first()
    if active_emp:
        return "employee", active_emp

    if Employe.objects.filter(user=user, is_active=False).exists() or Manager.objects.filter(user=user, is_active=False).exists():
        return None, None

    if user.is_manager:
        return "manager", None
    if user.is_employee:
        return "employee", None
    return None, None


def _collect_founder_emails(exclude_email=None):
    from managers.models import Founder

    emails = []
    for founder in Founder.objects.filter(user__is_active=True).select_related("user"):
        addr = getattr(founder.user, "email", None)
        if addr and "@" in addr and addr != exclude_email and addr not in emails:
            emails.append(addr)
    return emails


def send_birthday_wishes_for_date(target_date=None, force=False, dry_run=False):
    """
    Send birthday wish emails from Mavendoer to active Founders, Managers, and Employees
    whose date_of_birth matches target_date (today by default), plus:
      - Employee birthday: notify assigned Manager (To) with all Founders (CC)
      - Manager birthday: notify all active Founders (To) (+ reporting manager CC if any)
      - Founder birthday: notify other active Founders (To)
    """
    from common.utils import get_assigned_manager_user, get_user_display_name
    from users.models import User

    if isinstance(target_date, datetime):
        target_date = target_date.date()
    elif isinstance(target_date, str):
        target_date = datetime.strptime(target_date.strip(), "%Y-%m-%d").date()
    elif target_date is None:
        target_date = _today_local()

    date_key = target_date.isoformat()
    sent_log = _load_sent_log()
    already_sent_ids = set(sent_log.get(date_key, []))

    results = {
        "date": date_key,
        "matched_users": 0,
        "wishes_sent": 0,
        "notifications_sent": 0,
        "skipped_already_sent": 0,
        "details": [],
    }

    users = User.objects.filter(is_active=True, date_of_birth__isnull=False).order_by("id")
    for user in users:
        if not _is_birthday_match(user.date_of_birth, target_date):
            continue

        role, profile = _resolve_active_birthday_role(user)
        if not role or not user.email:
            continue

        results["matched_users"] += 1
        if not force and user.id in already_sent_ids:
            results["skipped_already_sent"] += 1
            continue

        person_name = get_user_display_name(user)
        role_display = role.title()
        department = getattr(profile, "department", "") or ""
        designation = getattr(profile, "designation", "") or ""
        person_code = getattr(profile, "employe_id", None) or getattr(profile, "manager_id", None) or ""
        founder_emails = _collect_founder_emails(exclude_email=user.email)

        banner_path = _get_birthday_banner_path()
        inline_images = {"birthday_banner": banner_path} if banner_path else None

        wish_subject = f"Happy Birthday, {person_name}! 🎂"
        wish_html = render_to_string("emails/birthday_wish.html", {
            "email_mode": "wish",
            "person_name": person_name,
            "role_display": role_display,
            "birthday_date": target_date,
            "has_banner": bool(banner_path),
        })

        # Determine Manager & Founder notification recipients
        notify_to = []
        notify_cc = []
        manager_name = None

        if role == "employee":
            mgr_user = get_assigned_manager_user(user)
            if mgr_user and getattr(mgr_user, "email", None) and mgr_user.email != user.email and mgr_user.is_active:
                notify_to = [mgr_user.email]
                manager_name = get_user_display_name(mgr_user)
                notify_cc = [f_mail for f_mail in founder_emails if f_mail != mgr_user.email]
            else:
                notify_to = list(founder_emails)
        elif role == "manager":
            # Manager birthday notification goes directly to Founders
            notify_to = list(founder_emails)
            if profile and getattr(profile, "reporting_manager_profile", None):
                rm_user = profile.reporting_manager_profile.user
                if rm_user and rm_user.is_active and rm_user.email and rm_user.email not in notify_to and rm_user.email != user.email:
                    notify_cc.append(rm_user.email)
        elif role == "founder":
            notify_to = list(founder_emails)

        if role == "employee":
            notify_subject = f"Birthday Reminder: Today is {person_name}'s Birthday"
        else:
            notify_subject = f"Birthday Reminder: Today is {person_name}'s Birthday ({role_display})"

        notify_html = render_to_string("emails/birthday_wish.html", {
            "email_mode": "notification",
            "person_name": person_name,
            "person_email": user.email,
            "person_code": person_code,
            "role_display": role_display,
            "department": department,
            "designation": designation,
            "manager_name": manager_name,
            "birthday_date": target_date,
        })

        wish_ok = True
        notify_ok = True
        if not dry_run:
            wish_ok = send_html_email(wish_subject, wish_html, [user.email], inline_images=inline_images)
            if notify_to or notify_cc:
                notify_ok = send_html_email(notify_subject, notify_html, notify_to, cc_list=notify_cc)

        if wish_ok:
            results["wishes_sent"] += 1
        if (notify_to or notify_cc) and notify_ok:
            results["notifications_sent"] += 1

        results["details"].append({
            "user_id": user.id,
            "name": person_name,
            "role": role,
            "wish_to": [user.email],
            "notify_to": notify_to,
            "notify_cc": notify_cc,
            "wish_sent": wish_ok,
            "notify_sent": notify_ok if (notify_to or notify_cc) else None,
        })

        if not dry_run and wish_ok:
            already_sent_ids.add(user.id)

    if not dry_run:
        sent_log[date_key] = sorted(already_sent_ids)
        sent_log["__checked_date__"] = date_key
        _save_sent_log(sent_log)

    return results


def trigger_daily_birthday_check_async():
    """Run today's birthday notification check once per day in the background."""
    try:
        db_name = connections["default"].settings_dict.get("NAME")
        if db_name == ":memory:":
            return

        today_key = _today_local().isoformat()
        sent_log = _load_sent_log()
        if sent_log.get("__checked_date__") == today_key:
            return

        def _worker():
            if not _BIRTHDAY_LOCK.acquire(blocking=False):
                return
            try:
                current_log = _load_sent_log()
                if current_log.get("__checked_date__") == today_key:
                    return
                send_birthday_wishes_for_date()
            except Exception:
                logger.exception("Background birthday wish check failed")
            finally:
                _BIRTHDAY_LOCK.release()

        thread = threading.Thread(target=_worker, daemon=True)
        thread.start()
    except Exception:
        logger.debug("Skipping background birthday check", exc_info=True)

