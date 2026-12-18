import base64
import hashlib

from cryptography.fernet import Fernet

BACKUP_KDF_ITERATIONS = 600_000
_BACKUP_KEY_BYTES = 32


def _fernet(secret_key: str) -> Fernet:
    key = base64.urlsafe_b64encode(hashlib.sha256(secret_key.encode()).digest())
    return Fernet(key)


def derive_password_fernet(password: str, salt: bytes, *, iterations: int = BACKUP_KDF_ITERATIONS) -> Fernet:
    key = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt,
        iterations,
        dklen=_BACKUP_KEY_BYTES,
    )
    return Fernet(base64.urlsafe_b64encode(key))


def encrypt_secret(plain: str, secret_key: str) -> str:
    return _fernet(secret_key).encrypt(plain.encode()).decode()


def decrypt_secret(encrypted: str, secret_key: str) -> str:
    return _fernet(secret_key).decrypt(encrypted.encode()).decode()


def encrypt_bytes(data: bytes, secret_key: str) -> bytes:
    return _fernet(secret_key).encrypt(data)


def decrypt_bytes(data: bytes, secret_key: str) -> bytes:
    return _fernet(secret_key).decrypt(data)
