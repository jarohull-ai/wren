"""Local IMAP/SMTP email client with separated profiles (Jaro read-only, Wren own account).

Configuration is stored locally in ``self/email_config.json`` (chmod 600, gitignored):
{
  "jaro": {
    "imap_host": "imap.gmail.com",
    "imap_port": 993,
    "user": "your-email@gmail.com",
    "app_password": "xxxx xxxx xxxx xxxx"
  },
  "wren": {
    "imap_host": "imap.gmail.com",
    "imap_port": 993,
    "smtp_host": "smtp.gmail.com",
    "smtp_port": 465,
    "user": "wren-account@example.com",
    "app_password": "xxxx xxxx xxxx xxxx"
  }
}
"""

from __future__ import annotations

import email
import imaplib
import json
import os
import smtplib
from email.header import decode_header
from email.message import EmailMessage
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
CONFIG_PATH = BASE / "self" / "email_config.json"


def ensure_template() -> Path:
    if not CONFIG_PATH.exists():
        CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
        tpl = {
            "jaro": {
                "imap_host": "imap.gmail.com",
                "imap_port": 993,
                "user": "",
                "app_password": "",
            },
            "wren": {
                "imap_host": "imap.gmail.com",
                "imap_port": 993,
                "smtp_host": "smtp.gmail.com",
                "smtp_port": 465,
                "user": "",
                "app_password": "",
            },
        }
        CONFIG_PATH.write_text(json.dumps(tpl, indent=2) + "\n", encoding="utf-8")
        try:
            os.chmod(CONFIG_PATH, 0o600)
        except Exception:
            pass
    return CONFIG_PATH


def _load_profile(profile: str) -> dict:
    ensure_template()
    data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    prof = data.get(profile) or {}
    if not prof.get("user") or not prof.get("app_password"):
        raise RuntimeError(
            f"Profile '{profile}' is not configured yet. Fill in user & app_password in self/email_config.json."
        )
    return prof


def _decode_hdr(val: str | None) -> str:
    if not val:
        return ""
    parts = []
    for chunk, enc in decode_header(val):
        if isinstance(chunk, bytes):
            parts.append(chunk.decode(enc or "utf-8", errors="replace"))
        else:
            parts.append(str(chunk))
    return "".join(parts).strip()


def fetch_messages(profile: str = "jaro", query: str = "UNSEEN", limit: int = 5) -> list[dict]:
    prof = _load_profile(profile)
    host = prof.get("imap_host") or "imap.gmail.com"
    port = int(prof.get("imap_port") or 993)
    with imaplib.IMAP4_SSL(host, port) as M:
        M.login(prof["user"], prof["app_password"])
        M.select("INBOX", readonly=True)
        criteria = "UNSEEN" if query.upper() in ("", "UNREAD", "UNSEEN") else f'(TEXT "{query}")'
        status, data = M.search(None, criteria)
        if status != "OK" or not data or not data[0]:
            return []
        ids = data[0].split()[-max(1, limit):]
        ids.reverse()
        out = []
        for mid in ids:
            st, msg_data = M.fetch(mid, "(RFC822.HEADER)")
            if st != "OK" or not msg_data or not isinstance(msg_data[0], tuple):
                continue
            msg = email.message_from_bytes(msg_data[0][1])
            out.append({
                "from": _decode_hdr(msg.get("From")),
                "subject": _decode_hdr(msg.get("Subject")) or "(no subject)",
                "date": _decode_hdr(msg.get("Date")),
            })
        return out


def send_as_wren(to_addr: str, subject: str, body: str) -> dict:
    prof = _load_profile("wren")
    host = prof.get("smtp_host") or "smtp.gmail.com"
    port = int(prof.get("smtp_port") or 465)
    msg = EmailMessage()
    msg["From"] = prof["user"]
    msg["To"] = to_addr.strip()
    msg["Subject"] = subject.strip()
    msg.set_content(body.strip())
    with smtplib.SMTP_SSL(host, port, timeout=20) as S:
        S.login(prof["user"], prof["app_password"])
        S.send_message(msg)
    return {"ok": True, "from": prof["user"], "to": to_addr.strip(), "subject": subject.strip()}
