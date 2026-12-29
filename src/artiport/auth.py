import base64
import hashlib
import json
import secrets
from urllib.parse import urlparse

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from webauthn import (
    generate_authentication_options,
    generate_registration_options,
    options_to_json,
    verify_authentication_response,
    verify_registration_response,
)
from webauthn.helpers.exceptions import WebAuthnException
from webauthn.helpers.structs import (
    AuthenticatorSelectionCriteria,
    PublicKeyCredentialDescriptor,
    ResidentKeyRequirement,
    UserVerificationRequirement,
)

from artiport.store import HUMAN_OWNER, Problem
from artiport.viewer_key import message

VIEWER_SECONDS = 3600
TICKET_SECONDS = 60
CHALLENGE_SECONDS = 300


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


class Auth:
    cookie = "artiport_session"
    viewer_cookie = "artiport_viewer"

    def __init__(self, store):
        self.store = store
        self.rp_id = urlparse(store.settings.origin).hostname
        self.hasher = PasswordHasher()
        with store.transaction() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS sessions (hash TEXT PRIMARY KEY, expires REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS challenges (
                    id TEXT PRIMARY KEY, value BLOB NOT NULL, kind TEXT NOT NULL,
                    session_hash TEXT, expires REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS passkeys (
                    id BLOB PRIMARY KEY, public_key BLOB NOT NULL, sign_count INTEGER NOT NULL,
                    name TEXT NOT NULL, created REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS attempts (address TEXT PRIMARY KEY, count INTEGER,
                    until REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS viewer_keys (
                    public_key TEXT PRIMARY KEY, name TEXT NOT NULL, created REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS viewer_sessions (
                    hash TEXT PRIMARY KEY, public_key TEXT NOT NULL, expires REAL NOT NULL
                );
            """)

    def initialize(self, password):
        if len(password) < 16:
            raise Problem(400, "WEAK_PASSWORD", "Recovery password must be at least 16 characters")
        with self.store.transaction() as db:
            if db.execute("SELECT 1 FROM settings WHERE key='password'").fetchone():
                raise Problem(
                    409, "ALREADY_INITIALIZED", "Artiport already has a recovery password"
                )
            db.execute("INSERT INTO settings VALUES ('password',?)", (self.hasher.hash(password),))

    def session(self, token):
        if not token:
            raise Problem(401, "LOGIN_REQUIRED", "Sign in to Artiport")
        with self.store.transaction() as db:
            value = db.execute(
                "SELECT expires FROM sessions WHERE hash=?", (digest(token),)
            ).fetchone()
            if value is None or value[0] <= self.store.clock():
                raise Problem(401, "LOGIN_REQUIRED", "Session expired; sign in again")
        return {"owner": HUMAN_OWNER, "scope": "admin", "session": digest(token)}

    def _new_session(self, db):
        token = secrets.token_urlsafe(32)
        db.execute("DELETE FROM sessions WHERE expires<=?", (self.store.clock(),))
        db.execute(
            "INSERT INTO sessions VALUES (?,?)",
            (digest(token), self.store.clock() + self.store.settings.session_seconds),
        )
        return token

    def password(self, password, address):
        with self.store.transaction() as db:
            now = self.store.clock()
            attempt = db.execute("SELECT * FROM attempts WHERE address=?", (address,)).fetchone()
            if attempt and attempt["until"] > now and attempt["count"] >= 5:
                raise Problem(429, "LOGIN_RATE_LIMIT", "Too many attempts; try again in 15 minutes")
            row = db.execute("SELECT value FROM settings WHERE key='password'").fetchone()
            if row is None:
                raise Problem(503, "SETUP_REQUIRED", "Run artiport admin init on the server first")
            valid = True
            try:
                self.hasher.verify(row[0], password)
            except VerifyMismatchError:
                valid = False
            if valid:
                db.execute("DELETE FROM attempts WHERE address=?", (address,))
                return self._new_session(db)
            count = attempt["count"] + 1 if attempt and attempt["until"] > now else 1
            db.execute(
                "INSERT INTO attempts VALUES (?,?,?) ON CONFLICT(address) DO UPDATE SET "
                "count=excluded.count,until=excluded.until",
                (address, count, now + 900),
            )
        raise Problem(401, "LOGIN_FAILED", "Incorrect recovery password")

    def logout(self, token):
        with self.store.transaction() as db:
            db.execute("DELETE FROM sessions WHERE hash=?", (digest(token),))

    def logout_viewer(self, token):
        with self.store.transaction() as db:
            db.execute("DELETE FROM viewer_sessions WHERE hash=?", (digest(token),))

    def options(self, kind, session=None):
        with self.store.transaction() as db:
            keys = [
                PublicKeyCredentialDescriptor(id=row[0])
                for row in db.execute("SELECT id FROM passkeys")
            ]
            if kind == "register":
                options = generate_registration_options(
                    rp_id=self.rp_id,
                    rp_name="Artiport",
                    user_name=self.rp_id,
                    user_id=b"artiport-owner",
                    exclude_credentials=keys,
                    authenticator_selection=AuthenticatorSelectionCriteria(
                        resident_key=ResidentKeyRequirement.REQUIRED,
                        user_verification=UserVerificationRequirement.REQUIRED,
                    ),
                )
            else:
                options = generate_authentication_options(
                    rp_id=self.rp_id,
                    allow_credentials=keys,
                    user_verification=UserVerificationRequirement.REQUIRED,
                )
            challenge_id = secrets.token_urlsafe(24)
            self._challenge(db, challenge_id, options.challenge, kind, CHALLENGE_SECONDS, session)
            return {"challenge_id": challenge_id, "publicKey": json.loads(options_to_json(options))}

    def verify(self, kind, challenge_id, credential, session=None, name="Passkey"):
        with self.store.transaction() as db:
            row = db.execute(
                "DELETE FROM challenges WHERE id=? RETURNING *", (challenge_id,)
            ).fetchone()
        if (
            row is None
            or row["expires"] <= self.store.clock()
            or row["kind"] != kind
            or row["session_hash"] != session
        ):
            raise Problem(400, "INVALID_CHALLENGE", "Passkey request expired or already used")
        try:
            with self.store.transaction() as db:
                if kind == "register":
                    result = verify_registration_response(
                        credential=credential,
                        expected_challenge=row["value"],
                        expected_rp_id=self.rp_id,
                        expected_origin=self.store.settings.origin,
                        require_user_verification=True,
                    )
                    db.execute(
                        "INSERT INTO passkeys VALUES (?,?,?,?,?)",
                        (
                            result.credential_id,
                            result.credential_public_key,
                            result.sign_count,
                            name[:100],
                            self.store.clock(),
                        ),
                    )
                    return None
                raw_id = credential.get("rawId", "")
                credential_id = base64.urlsafe_b64decode(raw_id + "=" * (-len(raw_id) % 4))
                key = db.execute("SELECT * FROM passkeys WHERE id=?", (credential_id,)).fetchone()
                if key is None:
                    raise Problem(401, "UNKNOWN_PASSKEY", "Passkey is not registered with Artiport")
                result = verify_authentication_response(
                    credential=credential,
                    expected_challenge=row["value"],
                    expected_rp_id=self.rp_id,
                    expected_origin=self.store.settings.origin,
                    credential_public_key=key["public_key"],
                    credential_current_sign_count=key["sign_count"],
                    require_user_verification=True,
                )
                db.execute(
                    "UPDATE passkeys SET sign_count=? WHERE id=?",
                    (result.new_sign_count, credential_id),
                )
                return self._new_session(db)
        except (WebAuthnException, ValueError, KeyError, TypeError) as error:
            raise Problem(400, "PASSKEY_FAILED", f"Passkey verification failed: {error}") from error

    def add_key(self, public_key, name):
        try:
            Ed25519PublicKey.from_public_bytes(bytes.fromhex(public_key))
        except ValueError as error:
            raise Problem(400, "INVALID_KEY", "Expected a hex Ed25519 public key") from error
        with self.store.transaction() as db:
            db.execute(
                "INSERT INTO viewer_keys VALUES (?,?,?) ON CONFLICT(public_key) "
                "DO UPDATE SET name=excluded.name",
                (public_key.lower(), name[:100], self.store.clock()),
            )

    def keys(self):
        with self.store.transaction() as db:
            return [dict(row) for row in db.execute("SELECT * FROM viewer_keys ORDER BY created")]

    def remove_key(self, public_key):
        with self.store.transaction() as db:
            public_key = public_key.lower()
            removed = db.execute("DELETE FROM viewer_keys WHERE public_key=?", (public_key,))
            if not removed.rowcount:
                raise Problem(404, "UNKNOWN_KEY", "Viewer key is not enrolled")
            db.execute("DELETE FROM viewer_sessions WHERE public_key=?", (public_key,))
            db.execute("DELETE FROM challenges WHERE kind='ticket' AND value=?", (public_key,))

    def _challenge(self, db, challenge_id, value, kind, seconds, session=None):
        db.execute("DELETE FROM challenges WHERE expires<=?", (self.store.clock(),))
        db.execute(
            "INSERT INTO challenges VALUES (?,?,?,?,?)",
            (challenge_id, value, kind, session, self.store.clock() + seconds),
        )

    def _consume(self, db, challenge_id, kind):
        row = db.execute(
            "DELETE FROM challenges WHERE id=? AND kind=? RETURNING *", (challenge_id, kind)
        ).fetchone()
        return row["value"] if row and row["expires"] > self.store.clock() else None

    def key_challenge(self):
        challenge_id, challenge = secrets.token_urlsafe(24), secrets.token_urlsafe(32)
        with self.store.transaction() as db:
            self._challenge(db, challenge_id, challenge, "key", CHALLENGE_SECONDS)
        return {"challenge_id": challenge_id, "challenge": challenge}

    def key_ticket(self, challenge_id, public_key, signature):
        """Exchanges a signed challenge for a single-use browser sign-in ticket."""
        public_key = public_key.lower()
        with self.store.transaction() as db:
            challenge = self._consume(db, challenge_id, "key")
            enrolled = db.execute(
                "SELECT 1 FROM viewer_keys WHERE public_key=?", (public_key,)
            ).fetchone()
        failure = Problem(401, "KEY_REJECTED", "Viewer key is not enrolled or signature is invalid")
        if challenge is None or not enrolled:
            raise failure
        try:
            Ed25519PublicKey.from_public_bytes(bytes.fromhex(public_key)).verify(
                bytes.fromhex(signature), message(self.store.settings.origin, challenge)
            )
        except (InvalidSignature, ValueError) as error:
            raise failure from error
        ticket = secrets.token_urlsafe(32)
        with self.store.transaction() as db:
            self._challenge(db, digest(ticket), public_key, "ticket", TICKET_SECONDS)
        return ticket

    def redeem(self, ticket):
        token = secrets.token_urlsafe(32)
        with self.store.transaction() as db:
            public_key = self._consume(db, digest(ticket), "ticket")
            if public_key is not None:
                now = self.store.clock()
                db.execute("DELETE FROM viewer_sessions WHERE expires<=?", (now,))
                db.execute(
                    "INSERT INTO viewer_sessions VALUES (?,?,?)",
                    (digest(token), public_key, now + VIEWER_SECONDS),
                )
        if public_key is None:
            raise Problem(401, "TICKET_EXPIRED", "Sign-in link expired or already used")
        return token

    def viewer(self, token):
        if token:
            with self.store.transaction() as db:
                row = db.execute(
                    "SELECT 1 FROM viewer_sessions WHERE hash=? AND expires>?",
                    (digest(token), self.store.clock()),
                ).fetchone()
            if row:
                return {"owner": None, "scope": "read", "session": digest(token)}
        raise Problem(401, "LOGIN_REQUIRED", "Sign in to Artiport")
