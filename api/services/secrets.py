"""api/services/secrets.py - encrypt run passwords at rest (Fernet, key = APP_SECRET_KEY).

Generate a key once:  python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
"""
from __future__ import annotations

from cryptography.fernet import Fernet, InvalidToken


class SecretKeyMissing(RuntimeError):
    pass


class SecretBox:
    def __init__(self, key: str) -> None:
        if not key:
            raise SecretKeyMissing("APP_SECRET_KEY is not set in .env")
        try:
            self._f = Fernet(key.encode())
        except (ValueError, TypeError) as exc:
            raise SecretKeyMissing("APP_SECRET_KEY is not a valid Fernet key") from exc

    def encrypt(self, plain: str) -> str:
        return self._f.encrypt(plain.encode()).decode()

    def decrypt(self, token: str) -> str:
        try:
            return self._f.decrypt(token.encode()).decode()
        except InvalidToken as exc:
            raise SecretKeyMissing("stored password can not be decrypted with the current APP_SECRET_KEY") from exc
