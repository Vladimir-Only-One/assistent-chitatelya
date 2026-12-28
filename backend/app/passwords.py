"""Local password hashing utilities. No network access."""
import getpass
import hashlib
import hmac
import re
import secrets

PATTERN = re.compile(r"scrypt-v1\$([0-9a-f]{32})\$([0-9a-f]{64})\Z")


def valid_hash(value):
    return bool(PATTERN.fullmatch(value))


def derive(password, salt):
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=131072, r=8, p=1,
                          maxmem=256 * 1024 * 1024, dklen=32)


def hash_password(password):
    salt = secrets.token_bytes(16)
    return f"scrypt-v1${salt.hex()}${derive(password, salt).hex()}"


def verify_password(password, encoded):
    match = PATTERN.fullmatch(encoded)
    if not match:
        return False
    salt, expected = (bytes.fromhex(part) for part in match.groups())
    return hmac.compare_digest(derive(password, salt), expected)


if __name__ == "__main__":
    password = getpass.getpass("Пароль владельца (не менее 12 символов): ")
    if len(password) < 12 or len(password.encode("utf-8")) > 1024:
        raise SystemExit("Недопустимая длина пароля.")
    if password != getpass.getpass("Повторите пароль: "):
        raise SystemExit("Пароли не совпадают.")
    print(hash_password(password))
