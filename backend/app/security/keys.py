"""Keys for each cryptographic purpose, with versions so they can be rotated.

CSRF values and MFA secrets never share a key. Each purpose has its own configured keys; in
development, when none are configured, a separate key per purpose is derived from the root
secret with HKDF, so even then one purpose's key reveals nothing about another's.

MFA ciphertexts carry the version of the key that wrote them (``v2:<token>``), so a new key
can be introduced, data re-encrypted (``python -m app.cli.rotate_keys``) and the old key
removed. CSRF accepts every configured key, newest first, while sessions roll over.
"""

import base64
import hashlib
import hmac

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from app.core.config import Settings


def derive(root: str, purpose: str) -> bytes:
    return HKDF(
        algorithm=hashes.SHA256(), length=32, salt=None, info=f"eap/{purpose}".encode()
    ).derive(root.encode())


def _fernet(material: bytes) -> Fernet:
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(material).digest()))


class KeyRing:
    def __init__(self, settings: Settings) -> None:
        root = settings.secret_key.get_secret_value()
        self.csrf = [k.get_secret_value().encode() for k in settings.csrf_keys] or [
            derive(root, "csrf/v1")
        ]
        configured = {kid: k.get_secret_value().encode() for kid, k in settings.mfa_keys.items()}
        self.mfa = {kid: _fernet(m) for kid, m in configured.items()} or {
            "1": _fernet(derive(root, "mfa/v1"))
        }
        self.mfa_current = settings.mfa_key_id if settings.mfa_key_id in self.mfa else "1"
        # Secrets written before versioning used sha256("mfa:" + root) as the Fernet key.
        self.legacy = Fernet(
            base64.urlsafe_b64encode(hashlib.sha256(f"mfa:{root}".encode()).digest())
        )

    # CSRF

    def csrf_for(self, session_token: str) -> str:
        return hmac.new(self.csrf[0], f"csrf:{session_token}".encode(), "sha256").hexdigest()

    def csrf_valid(self, session_token: str, value: str) -> bool:
        return any(
            hmac.compare_digest(
                hmac.new(key, f"csrf:{session_token}".encode(), "sha256").hexdigest(), value
            )
            for key in self.csrf
        )

    # MFA secrets

    def encrypt(self, value: str) -> str:
        token = self.mfa[self.mfa_current].encrypt(value.encode()).decode()
        return f"v{self.mfa_current}:{token}"

    def decrypt(self, stored: str) -> str:
        version, sep, token = stored.partition(":")
        if sep and version.startswith("v") and version[1:] in self.mfa:
            return self.mfa[version[1:]].decrypt(token.encode()).decode()
        if sep and version.startswith("v"):
            raise InvalidToken(f"MFA key {version} is not configured")
        return self.legacy.decrypt(stored.encode()).decode()

    def needs_rotation(self, stored: str) -> bool:
        return not stored.startswith(f"v{self.mfa_current}:")


_rings: dict[int, tuple[Settings, KeyRing]] = {}


def keyring(settings: Settings) -> KeyRing:
    """The key ring for these settings, built once (key derivation is deliberately slow-ish)."""
    entry = _rings.get(id(settings))
    if entry is None or entry[0] is not settings:
        entry = (settings, KeyRing(settings))
        _rings[id(settings)] = entry
    return entry[1]
