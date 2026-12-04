"""auth.py: password sign-in for the TrailTensions server, and the command to manage accounts.

Version 1.0 (2026-11-28). Accounts live in results.db (table users). Passwords are stored only as scrypt hashes.
Signing in gives a random token; the server keeps only its SHA-256 hash (table sessions), valid for 30 days.
The page sends the token as "Authorization: Bearer <token>" on every API call. After 5 wrong passwords for one
account in 15 minutes, that account refuses sign-in for 15 minutes.

Manage accounts (in the app folder):
  py -3.13 -X utf8 auth.py add admin --name "Admin" --admin    asks for the password twice
  py -3.13 -X utf8 auth.py add manager1 --name "Trail manager 1"
  py -3.13 -X utf8 auth.py passwd manager1                             set a new password (signs them out)
  py -3.13 -X utf8 auth.py disable manager1 | enable manager1
  py -3.13 -X utf8 auth.py signout manager1                            end all their sessions (also lifts a
                                                                       lockout after too many wrong passwords)
  py -3.13 -X utf8 auth.py list
"""
import argparse, getpass, hashlib, hmac, os, re, secrets, sys, time
from contextlib import closing
from datetime import datetime, timedelta

import common as C

SESSION_DAYS = 30
MAX_FAILS, FAIL_WINDOW_MIN = 5, 15
MIN_PASSWORD = 10
SCRYPT = dict(n=2 ** 14, r=8, p=1)
NAME_OK = re.compile(r"^[a-z0-9][a-z0-9._-]{1,31}$")

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
  username TEXT PRIMARY KEY, display_name TEXT, pw_hash TEXT, role TEXT,   -- role: admin | manager
  created TEXT, disabled INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS sessions (
  token_hash TEXT PRIMARY KEY, username TEXT, created TEXT, expires TEXT, last_seen TEXT);
CREATE TABLE IF NOT EXISTS login_failures (username TEXT, time REAL, ip TEXT);
"""


_ready = False


def db():
    global _ready
    con = C.results()
    if not _ready:                               # create the account tables once per process
        con.executescript(SCHEMA)
        _ready = True
    return con


def hash_password(pw):
    salt = os.urandom(16)
    h = hashlib.scrypt(pw.encode(), salt=salt, dklen=32, **SCRYPT)
    return f"scrypt${SCRYPT['n']}${SCRYPT['r']}${SCRYPT['p']}${salt.hex()}${h.hex()}"


def check_password(pw, stored):
    try:
        _, n, r, p, salt, h = stored.split("$")
        got = hashlib.scrypt(pw.encode(), salt=bytes.fromhex(salt), dklen=32, n=int(n), r=int(r), p=int(p))
        return hmac.compare_digest(got.hex(), h)
    except Exception:
        return False


def _token_hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


_DUMMY = hash_password("not a real password")      # same work for unknown names, so timing reveals nothing


def login(username, password, ip=""):
    """Returns (token, user) or raises ValueError with a message safe to show."""
    username = (username or "").strip().lower()
    with closing(db()) as con:
        since = time.time() - FAIL_WINDOW_MIN * 60
        fails = con.execute("SELECT COUNT(*) FROM login_failures WHERE username=? AND time>?",
                            (username, since)).fetchone()[0]
        if fails >= MAX_FAILS:
            raise ValueError(f"Too many wrong passwords. Try again in {FAIL_WINDOW_MIN} minutes.")
        u = con.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
        ok = check_password(password or "", u["pw_hash"] if u else _DUMMY) and u is not None
        if not ok or u["disabled"]:
            con.execute("INSERT INTO login_failures VALUES (?,?,?)", (username, time.time(), ip))
            con.execute("DELETE FROM login_failures WHERE time < ?", (time.time() - 86400,))
            con.commit()
            raise ValueError("Wrong username or password.")
        token = secrets.token_urlsafe(32)
        now = datetime.now()
        con.execute("INSERT INTO sessions VALUES (?,?,?,?,?)",
                    (_token_hash(token), username, now.isoformat(timespec="seconds"),
                     (now + timedelta(days=SESSION_DAYS)).isoformat(timespec="seconds"),
                     now.isoformat(timespec="seconds")))
        con.execute("DELETE FROM login_failures WHERE username=?", (username,))
        con.execute("DELETE FROM sessions WHERE expires < ?", (now.isoformat(timespec="seconds"),))
        con.commit()
        return token, {"username": username, "name": u["display_name"] or username, "role": u["role"]}


def user_for(token):
    """The signed-in user for a token, or None."""
    if not token:
        return None
    now = datetime.now().isoformat(timespec="seconds")
    with closing(db()) as con:
        row = con.execute("SELECT s.username, s.last_seen, u.display_name, u.role, u.disabled FROM sessions s JOIN users u "
                          "USING(username) WHERE s.token_hash=? AND s.expires > ?", (_token_hash(token), now)).fetchone()
        if not row or row["disabled"]:
            return None
        if (row["last_seen"] or "") < (datetime.now() - timedelta(minutes=10)).isoformat(timespec="seconds"):
            con.execute("UPDATE sessions SET last_seen=? WHERE token_hash=?", (now, _token_hash(token)))
            con.commit()                         # at most every 10 minutes: page views never wait on a write
        return {"username": row["username"], "name": row["display_name"] or row["username"], "role": row["role"]}


def logout(token):
    with closing(db()) as con:
        con.execute("DELETE FROM sessions WHERE token_hash=?", (_token_hash(token or ""),))
        con.commit()


# ── Command line ──
def _ask_password():
    pw = getpass.getpass("New password (at least 10 characters): ")
    if len(pw) < MIN_PASSWORD:
        raise SystemExit(f"Too short: use at least {MIN_PASSWORD} characters.")
    if getpass.getpass("Same password again: ") != pw:
        raise SystemExit("The two passwords differ. Nothing changed.")
    return pw


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("add"); a.add_argument("username"); a.add_argument("--name", default="")
    a.add_argument("--admin", action="store_true")
    for c in ("passwd", "disable", "enable", "signout"):
        sub.add_parser(c).add_argument("username")
    sub.add_parser("list")
    args = ap.parse_args()
    con = db()
    if args.cmd == "list":
        for u in con.execute("SELECT u.*, (SELECT COUNT(*) FROM sessions s WHERE s.username=u.username) n "
                             "FROM users u ORDER BY username"):
            print(f"{u['username']:<20} {u['role']:<8} {'DISABLED' if u['disabled'] else 'active':<9} "
                  f"{u['n']} sessions  {u['display_name'] or ''}")
        return
    name = args.username.strip().lower()
    u = con.execute("SELECT * FROM users WHERE username=?", (name,)).fetchone()
    if args.cmd == "add":
        if not NAME_OK.match(name):
            raise SystemExit("Username: 2-32 characters, lower-case letters, digits, . _ - only.")
        if u:
            raise SystemExit(f"{name} already exists. Use: auth.py passwd {name}")
        con.execute("INSERT INTO users VALUES (?,?,?,?,?,0)", (name, args.name, hash_password(_ask_password()),
                                                               "admin" if args.admin else "manager", C.now()))
        con.commit()
        print(f"Added {name} ({'admin' if args.admin else 'manager'}).")
        return
    if not u:
        raise SystemExit(f"No account called {name}.")
    con.execute("DELETE FROM login_failures WHERE username=?", (name,))     # any change also lifts a lockout
    if args.cmd == "passwd":
        con.execute("UPDATE users SET pw_hash=? WHERE username=?", (hash_password(_ask_password()), name))
        con.execute("DELETE FROM sessions WHERE username=?", (name,))
    elif args.cmd in ("disable", "enable"):
        con.execute("UPDATE users SET disabled=? WHERE username=?", (int(args.cmd == "disable"), name))
        if args.cmd == "disable":
            con.execute("DELETE FROM sessions WHERE username=?", (name,))
    elif args.cmd == "signout":
        con.execute("DELETE FROM sessions WHERE username=?", (name,))
    con.commit()
    print(f"{args.cmd}: {name} done.")


if __name__ == "__main__":
    main()
