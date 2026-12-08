#!/usr/bin/env python3
"""Raeumt inaktive Seafile-Gaeste (Rolle "guest") auf. Nur Python-Standardbibliothek.

  - letzter Login aelter als DEACTIVATE_DAYS  -> deaktivieren
  - letzter Login aelter als DELETE_DAYS und
    Konto bereits deaktiviert                 -> loeschen (nur wenn DELETE_DAYS angegeben)

Nie eingeloggt: statt letztem Login zaehlt das Anlagedatum.
Uebersprungen werden Admins und Konten mit SSO/LDAP-Verknuepfung (social_auth).

Aufruf:  guest_cleanup.py [--apply] <SEAFILE_URL> <ADMIN_TOKEN> [DEACTIVATE_DAYS] [DELETE_DAYS]
         guest_cleanup.py [--apply] <SEAFILE_URL> [DEACTIVATE_DAYS] [DELETE_DAYS]
                          (Token dann aus Umgebungsvariable SEAFILE_ADMIN_TOKEN)

         Standard: 180 Tage deaktivieren, kein Loeschen.
         OHNE --apply wird nur angezeigt, nichts geaendert (Probelauf).
"""
import json
import os
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

GUEST_ROLE = "guest"
PER_PAGE = 100
MAX_PAGES = 10000  # Notbremse gegen Endlosschleifen


def api(method, url, token, data=None):
    body = urllib.parse.urlencode(data).encode() if data else None
    req = urllib.request.Request(url, data=body, method=method)
    req.add_header("Authorization", f"Token {token}")
    req.add_header("Accept", "application/json")
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)


def parse_time(s):
    if not s:
        return None
    dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def parse_args(argv):
    args = argv[1:]
    dry_run = "--apply" not in args
    args = [a for a in args if a != "--apply"]
    if any(a.startswith("-") for a in args):
        sys.exit(__doc__)
    token = os.environ.get("SEAFILE_ADMIN_TOKEN")
    if token:
        if len(args) not in (1, 2, 3):
            sys.exit(__doc__)
        base, days = args[0], args[1:]
    else:
        if len(args) not in (2, 3, 4):
            sys.exit(__doc__)
        base, token, days = args[0], args[1], args[2:]
    try:
        deactivate_days = int(days[0]) if len(days) >= 1 else 180
        delete_days = int(days[1]) if len(days) == 2 else None
    except ValueError:
        sys.exit(__doc__)
    if deactivate_days < 1:
        sys.exit("DEACTIVATE_DAYS muss mindestens 1 sein.")
    if delete_days is not None and delete_days <= deactivate_days:
        sys.exit("DELETE_DAYS muss groesser als DEACTIVATE_DAYS sein.")
    return base.rstrip("/"), token, deactivate_days, delete_days, dry_run


def fetch_guests(base, token):
    """Alle Gaeste holen. Seahub 13 liefert pro Seite per_page+1 Eintraege
    (Seiten ueberlappen) - daher nach E-Mail deduplizieren und blaettern,
    bis eine Seite nichts Neues mehr bringt, statt total_count zu vertrauen."""
    users = {}
    for page in range(1, MAX_PAGES + 1):
        res = api("GET", f"{base}/api/v2.1/admin/users/?role={GUEST_ROLE}"
                         f"&page={page}&per_page={PER_PAGE}", token)
        batch = res.get("data", [])
        new = [u for u in batch if u["email"] not in users]
        for u in batch:
            users[u["email"]] = u
        if not new:
            break
    else:
        sys.exit("Zu viele Seiten - Abbruch.")
    return list(users.values())


def main():
    base, token, deactivate_days, delete_days, dry_run = parse_args(sys.argv)
    now = datetime.now(timezone.utc)
    deactivate_cutoff = now - timedelta(days=deactivate_days)
    delete_cutoff = now - timedelta(days=delete_days) if delete_days else None

    users = fetch_guests(base, token)
    if users and "role" not in users[0]:
        sys.exit("API liefert kein Feld 'role' (keine Pro Edition?) - Abbruch.")

    # Rolle erneut pruefen: bei einem internen Fehler ignoriert Seahub den Filter
    guests = [u for u in users if u.get("role") == GUEST_ROLE]
    to_deactivate, to_delete = [], []
    skipped = {"SSO/LDAP": 0, "Admin": 0, "ohne Datum": 0}
    for u in guests:
        if u.get("is_staff"):
            skipped["Admin"] += 1
            continue
        if u.get("social_auth"):
            skipped["SSO/LDAP"] += 1
            continue
        last = parse_time(u.get("last_login"))
        ref = last or parse_time(u.get("create_time"))
        if ref is None:
            skipped["ohne Datum"] += 1  # ohne jedes Datum lieber nichts tun
            continue
        info = f"letzter Login {last.date()}" if last else f"nie eingeloggt, angelegt {ref.date()}"
        entry = (u["email"], u.get("contact_email") or u.get("name"), info)
        if u.get("is_active"):
            if ref < deactivate_cutoff:
                to_deactivate.append(entry)
        elif delete_cutoff and ref < delete_cutoff:
            to_delete.append(entry)

    mode = " (PROBELAUF - nichts wird geaendert, aktiv mit --apply)" if dry_run else " (AKTIV)"
    print(f"{len(guests)} Gaeste geprueft{mode}")
    details = ", ".join(f"{n} {k}" for k, n in skipped.items() if n or k != "ohne Datum")
    print(f"{sum(skipped.values())} uebersprungen: {details}")
    print(f"{len(to_deactivate)} Gaeste deaktivieren (> {deactivate_days} Tage)")
    errors = 0
    for email, label, info in to_deactivate:
        errors += run(dry_run, "PUT", base, token, email, label, info, {"is_active": "false"})

    if delete_cutoff:
        print(f"{len(to_delete)} deaktivierte Gaeste loeschen (> {delete_days} Tage)")
        for email, label, info in to_delete:
            errors += run(dry_run, "DELETE", base, token, email, label, info)

    sys.exit(1 if errors else 0)


def run(dry_run, method, base, token, email, label, info, data=None):
    print(f"  {email} ({label}) {info}")
    if dry_run:
        return 0
    try:
        api(method, f"{base}/api/v2.1/admin/users/{urllib.parse.quote(email, safe='')}/", token, data)
        return 0
    except Exception as e:  # weitermachen, am Ende Exit != 0
        print(f"    FEHLER: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    main()
