"""Tests gegen einen Mock der Seafile-13-Admin-API (nur Standardbibliothek).

Aufruf:  python3 -m unittest discover -s tests -v

Der Mock bildet das Verhalten von Seahub 13.0 nach (seahub/api2/endpoints/admin/users.py):
  - GET  /api/v2.1/admin/users/?role=&page=&per_page=
         liefert per_page+1 Eintraege pro Seite (LIMIT per_page+1), Seiten ueberlappen
  - PUT  /api/v2.1/admin/users/<email>/   is_active=false
  - DELETE /api/v2.1/admin/users/<email>/
"""
import json
import os
import subprocess
import sys
import threading
import unittest
import urllib.parse
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SCRIPT = os.path.join(os.path.dirname(__file__), "..", "guest_cleanup.py")
TOKEN = "testtoken"
NOW = datetime.now(timezone.utc)


def iso(days_ago):
    return (NOW - timedelta(days=days_ago)).isoformat(timespec="seconds")


def user(email, role="guest", active=True, staff=False, last=None, created=400, sso=False, with_role=True):
    d = {"email": email, "name": email.split("@")[0], "contact_email": "", "is_active": active,
         "is_staff": staff, "create_time": iso(created),
         "last_login": iso(last) if last is not None else "",
         "social_auth": [{"provider": "oauth2", "uid": "x"}] if sso else []}
    if with_role:
        d["role"] = role
    return d


def default_users():
    # Insgesamt genau 202 Gaeste (188 + 14 unten): Bei 100 pro Seite liefert Seahub
    # 101 + 101 Eintraege; ein Abbruch ueber total_count wuerde den 202. Gast
    # (g-letzter-alt) verpassen. Der Test prueft, dass er trotzdem gefunden wird.
    users = [user(f"fresh{i:03d}@auth.local", last=1) for i in range(188)]
    users += [user(f"normal{i}@auth.local", role="default", last=500) for i in range(30)]
    users += [
        user("g-200@auth.local", last=200),                       # deaktivieren
        user("g+plus@auth.local", last=190),                      # deaktivieren (Sonderzeichen)
        user("g-100@auth.local", last=100),                       # bleibt
        user("g-179@auth.local", last=179),                       # bleibt (knapp)
        user("g-nie-alt@auth.local", created=200),                # deaktivieren
        user("g-nie-neu@auth.local", created=10),                 # bleibt
        user("g-300-aktiv@auth.local", last=300),                 # nur deaktivieren
        user("g-inaktiv-250@auth.local", active=False, last=250), # loeschen
        user("g-inaktiv-200@auth.local", active=False, last=200), # bleibt
        user("g-inaktiv-nie@auth.local", active=False, created=300),  # loeschen
        user("g-staff@auth.local", staff=True, last=400),         # nie
        user("g-sso@auth.local", last=400, sso=True),             # nie (SSO)
        user("d-inaktiv@auth.local", role="default", active=False, last=400),  # nie (kein Gast)
    ]
    users.append(user("fresh-last@auth.local", created=1))  # letzter Eintrag, ID-Reihenfolge
    users.append(user("g-letzter-alt@auth.local", last=400))  # ganz am Ende: muss gefunden werden
    assert sum(u.get("role") == "guest" for u in users) == 202
    return users


class MockSeafile:
    def __init__(self, users):
        self.users = users
        self.calls = []
        self.ignore_filter = False  # wie Seahubs Fallback-Pfad bei internem Fehler
        mock = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def send(self, code, obj):
                b = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)

            def authed(self):
                if self.headers.get("Authorization") != f"Token {TOKEN}":
                    self.send(401, {"detail": "Invalid token"})
                    return False
                return True

            def email(self):
                return urllib.parse.unquote(self.path[len("/api/v2.1/admin/users/"):].rstrip("/"))

            def find(self, email):
                return next((u for u in mock.users if u["email"] == email), None)

            def do_GET(self):
                if not self.authed():
                    return
                p = urllib.parse.urlparse(self.path)
                q = urllib.parse.parse_qs(p.query)
                page, per = int(q.get("page", ["1"])[0]), int(q.get("per_page", ["25"])[0])
                role = q.get("role", [None])[0]
                sel = [u for u in mock.users
                       if mock.ignore_filter or not role or u.get("role") == role]
                start = (page - 1) * per
                mock.calls.append(("GET", page))
                # wie Seahub 13: LIMIT per_page+1
                self.send(200, {"data": sel[start:start + per + 1], "total_count": len(sel)})

            def do_PUT(self):
                if not self.authed():
                    return
                u = self.find(self.email())
                if not u:
                    return self.send(404, {"error_msg": "User not found"})
                body = urllib.parse.parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode())
                u["is_active"] = body["is_active"][0] == "true"
                mock.calls.append(("PUT", u["email"], body["is_active"][0]))
                self.send(200, u)

            def do_DELETE(self):
                if not self.authed():
                    return
                u = self.find(self.email())
                if not u:
                    return self.send(404, {"error_msg": "User not found"})
                mock.users.remove(u)
                mock.calls.append(("DELETE", u["email"]))
                self.send(200, {"success": True})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def changes(self):
        return [c for c in self.calls if c[0] != "GET"]

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class GuestCleanupTest(unittest.TestCase):
    def setUp(self):
        self.mock = MockSeafile(default_users())

    def tearDown(self):
        self.mock.close()

    def run_script(self, *args, env_token=None):
        env = {k: v for k, v in os.environ.items() if k != "SEAFILE_ADMIN_TOKEN"}
        if env_token:
            env["SEAFILE_ADMIN_TOKEN"] = env_token
        return subprocess.run([sys.executable, SCRIPT, *args], capture_output=True, text=True, env=env)

    def test_dry_run_is_default(self):
        r = self.run_script(self.mock.url, TOKEN, "180", "240")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("PROBELAUF", r.stdout)
        self.assertEqual(self.mock.changes(), [])

    def test_apply_deactivate_and_delete(self):
        r = self.run_script("--apply", self.mock.url, TOKEN, "180", "240")
        self.assertEqual(r.returncode, 0, r.stderr)
        puts = {c[1] for c in self.mock.changes() if c[0] == "PUT"}
        deletes = {c[1] for c in self.mock.changes() if c[0] == "DELETE"}
        self.assertEqual(puts, {"g-200@auth.local", "g+plus@auth.local", "g-nie-alt@auth.local",
                                "g-300-aktiv@auth.local", "g-letzter-alt@auth.local"})
        self.assertEqual(deletes, {"g-inaktiv-250@auth.local", "g-inaktiv-nie@auth.local"})
        self.assertTrue(all(c[2] == "false" for c in self.mock.changes() if c[0] == "PUT"))
        # keine doppelten Aufrufe trotz ueberlappender Seiten
        self.assertEqual(len(self.mock.changes()), len(puts) + len(deletes))

    def test_without_delete_days_only_deactivates(self):
        r = self.run_script("--apply", self.mock.url, TOKEN)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(self.mock.changes())
        self.assertFalse([c for c in self.mock.changes() if c[0] == "DELETE"])
        self.assertNotIn("loeschen", r.stdout)

    def test_second_run_is_idempotent_for_deactivation(self):
        self.run_script("--apply", self.mock.url, TOKEN)
        self.mock.calls.clear()
        self.run_script("--apply", self.mock.url, TOKEN)
        self.assertEqual(self.mock.changes(), [])

    def test_token_from_env(self):
        r = self.run_script("--apply", self.mock.url, "180", env_token=TOKEN)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(self.mock.changes())

    def test_wrong_token_fails(self):
        r = self.run_script("--apply", self.mock.url, "falsch")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.mock.changes(), [])

    def test_unknown_flag_aborts_without_api_call(self):
        r = self.run_script("--aply", self.mock.url, TOKEN)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.mock.calls, [])

    def test_delete_days_must_exceed_deactivate_days(self):
        r = self.run_script("--apply", self.mock.url, TOKEN, "180", "180")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.mock.calls, [])

    def test_filter_ignored_still_only_guests(self):
        self.mock.ignore_filter = True
        r = self.run_script("--apply", self.mock.url, TOKEN, "180", "240")
        self.assertEqual(r.returncode, 0, r.stderr)
        touched = {c[1] for c in self.mock.changes()}
        self.assertNotIn("d-inaktiv@auth.local", touched)
        self.assertFalse([e for e in touched if e.startswith("normal")])
        self.assertIn("g-200@auth.local", touched)

    def test_skipped_summary(self):
        r = self.run_script(self.mock.url, TOKEN, "10")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("202 Gaeste geprueft", r.stdout)
        self.assertIn("2 uebersprungen: 1 SSO/LDAP, 1 Admin", r.stdout)

    def test_skipped_summary_only_sso(self):
        # wie beim Kunden: nur SAML-Gaeste, nichts zu tun
        self.mock.users[:] = [user("a@auth.local", last=30, sso=True),
                              user("b@auth.local", last=180, sso=True)]
        r = self.run_script(self.mock.url, TOKEN, "10")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("2 Gaeste geprueft", r.stdout)
        self.assertIn("2 uebersprungen: 2 SSO/LDAP, 0 Admin", r.stdout)
        self.assertIn("0 Gaeste deaktivieren", r.stdout)

    def test_missing_role_field_aborts(self):
        self.mock.ignore_filter = True
        self.mock.users[:] = [user("g@auth.local", last=400, with_role=False)]
        r = self.run_script("--apply", self.mock.url, TOKEN)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.mock.changes(), [])


if __name__ == "__main__":
    unittest.main()
