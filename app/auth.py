"""Passwords, sign-in sessions and the wrong-password throttle. Standard library only.

Kept free of Flask so it can be tested on its own. Every function that touches the database takes a connection
and does not commit; the caller decides when the change is final."""
import base64
import hashlib
import hmac
import secrets
import time

MIN_PASSWORD = 4
MAX_PASSWORD = 128

# scrypt, 16 MiB of memory per check: heavy enough to slow guessing, light enough for a 512 MB container.
_SCRYPT_N, _SCRYPT_R, _SCRYPT_P, _KEYLEN = 2 ** 14, 8, 1, 32

COOKIE = "pt_session"
SESSION_IDLE_DAYS = 180          # a browser not seen for this long is signed out
COOKIE_DAYS = 400                # browsers cap cookie lifetime at about this
TOUCH_EVERY_SECONDS = 86400      # last_seen is rewritten at most once a day, not on every request

FREE_FAILURES = 4                # wrong passwords that earn no wait; the fifth starts the delays
FIRST_DELAY = 30                 # seconds, doubling each further miss
MAX_DELAY = 900


def password_problem(password):
    """Why a new password can't be used, in words for the person typing it, or None if it's fine."""
    if not isinstance(password, str) or len(password) < MIN_PASSWORD:
        return f"Use at least {MIN_PASSWORD} characters for the password."
    if len(password) > MAX_PASSWORD:
        return f"Use at most {MAX_PASSWORD} characters for the password."
    return None


def hash_password(password):
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P, dklen=_KEYLEN)
    b64 = lambda raw: base64.b64encode(raw).decode("ascii")
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${b64(salt)}${b64(digest)}"


def verify_password(password, stored):
    """True only for the right password. A missing, malformed or unknown-format stored value is simply False."""
    if not stored or not isinstance(password, str) or len(password) > MAX_PASSWORD:
        return False
    try:
        scheme, n, r, p, salt, digest = stored.split("$")
        if scheme != "scrypt":
            return False
        n, r, p = int(n), int(r), int(p)
        if not (2 <= n <= 2 ** 15 and 1 <= r <= 16 and 1 <= p <= 4):
            return False  # a stored value (say, from a hand-edited backup) must not be able to demand unlimited work
        expected = base64.b64decode(digest)
        actual = hashlib.scrypt(password.encode("utf-8"), salt=base64.b64decode(salt), n=n, r=r, p=p,
                                dklen=len(expected))
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(actual, expected)


# ---------- sessions ----------
def new_token():
    return secrets.token_urlsafe(32)


def token_hash(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def start_session(conn, profile_id, now=None):
    """Create a session and return the raw token for the cookie. Only its hash is stored."""
    now = time.time() if now is None else now
    token = new_token()
    conn.execute("INSERT INTO sessions (token_hash, profile_id, created_at, last_seen) VALUES (?,?,?,?)",
                 (token_hash(token), profile_id, now, now))
    return token


def session_profile(conn, token, now=None):
    """The profile row this token belongs to, or None (unknown, or idle for too long)."""
    if not token or not isinstance(token, str) or len(token) > 200:
        return None
    now = time.time() if now is None else now
    row = conn.execute(
        """SELECT p.*, s.last_seen AS _last_seen FROM sessions s JOIN profiles p ON p.id = s.profile_id
           WHERE s.token_hash = ?""", (token_hash(token),)).fetchone()
    if row is None:
        return None
    if now - row["_last_seen"] > SESSION_IDLE_DAYS * 86400:
        conn.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash(token),))
        return None
    if now - row["_last_seen"] > TOUCH_EVERY_SECONDS:
        conn.execute("UPDATE sessions SET last_seen = ? WHERE token_hash = ?", (now, token_hash(token)))
    return row


def end_session(conn, token):
    if token:
        conn.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash(token),))


def end_other_sessions(conn, profile_id, keep_token=None):
    """Sign a profile out everywhere, except (optionally) the browser making the change."""
    if keep_token:
        conn.execute("DELETE FROM sessions WHERE profile_id = ? AND token_hash != ?", (profile_id, token_hash(keep_token)))
    else:
        conn.execute("DELETE FROM sessions WHERE profile_id = ?", (profile_id,))


def limit_sessions(conn, profile_id, keep=50):
    """A script that keeps asking for a session can't fill the table: only the newest few per profile are kept."""
    conn.execute(
        """DELETE FROM sessions WHERE profile_id = ? AND token_hash NOT IN
           (SELECT token_hash FROM sessions WHERE profile_id = ? ORDER BY last_seen DESC, created_at DESC LIMIT ?)""",
        (profile_id, profile_id, keep))


def prune_sessions(conn, now=None):
    now = time.time() if now is None else now
    conn.execute("DELETE FROM sessions WHERE last_seen < ?", (now - SESSION_IDLE_DAYS * 86400,))


# ---------- wrong-password throttle ----------
def retry_after(conn, profile_id, now=None):
    """Seconds the caller must wait before another password try, or 0."""
    now = time.time() if now is None else now
    row = conn.execute("SELECT locked_until FROM login_failures WHERE profile_id = ?", (profile_id,)).fetchone()
    return max(0, int(round(row["locked_until"] - now + 0.499))) if row and row["locked_until"] > now else 0


def record_failure(conn, profile_id, now=None):
    now = time.time() if now is None else now
    row = conn.execute("SELECT failures FROM login_failures WHERE profile_id = ?", (profile_id,)).fetchone()
    failures = (row["failures"] if row else 0) + 1
    delay = 0 if failures <= FREE_FAILURES else min(MAX_DELAY, FIRST_DELAY * 2 ** (failures - FREE_FAILURES - 1))
    conn.execute(
        "INSERT INTO login_failures (profile_id, failures, locked_until) VALUES (?,?,?) "
        "ON CONFLICT(profile_id) DO UPDATE SET failures = excluded.failures, locked_until = excluded.locked_until",
        (profile_id, failures, now + delay))
    return delay


def begin_attempt(conn, profile_id, now=None):
    """Take the write lock, then either refuse (returns the seconds to wait) or count this password try before it is
    checked (returns 0). Counting first, under the lock, means parallel guesses can't all slip past one check.
    The caller commits, checks the password, and calls clear_failures on success."""
    conn.execute("BEGIN IMMEDIATE")
    now = time.time() if now is None else now  # read once the lock is ours, so a try that had to wait isn't judged by an older clock than the try before it
    wait = retry_after(conn, profile_id, now)
    if wait:
        conn.rollback()
        return wait
    record_failure(conn, profile_id, now)
    conn.commit()
    return 0


def attempt_delay(conn, profile_id, now=None):
    """The wait the last counted miss earned, for the reply to a wrong password."""
    return retry_after(conn, profile_id, now)


def clear_failures(conn, profile_id):
    conn.execute("DELETE FROM login_failures WHERE profile_id = ?", (profile_id,))
