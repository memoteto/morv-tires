"""Offline owner-only key generation and signed device-bound license issuance."""
import argparse
import base64
import getpass
import json
import os
import sys
import time
from pathlib import Path
from uuid import uuid4

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from morv import APP_ID  # noqa: E402
from morv.core.licensing import verify_token  # noqa: E402


def _outside_repo(path) -> Path:
    target = Path(path).expanduser().resolve()
    if target.is_relative_to(ROOT):
        raise ValueError("Keep the signing key outside the repository.")
    return target


def generate_key(path, password: str) -> bytes:
    target = _outside_repo(path)
    if len(password) < 12:
        raise ValueError("Use a passphrase of at least 12 characters.")
    key = Ed25519PrivateKey.generate()
    encrypted = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                  serialization.BestAvailableEncryption(password.encode("utf-8")))
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(encrypted)
            out.flush()
            os.fsync(out.fileno())
    except BaseException:
        target.unlink(missing_ok=True)
        raise
    return key.public_key().public_bytes_raw()


def load_key(path, password: str) -> Ed25519PrivateKey:
    with _outside_repo(path).open("rb") as source:
        raw = source.read(8193)
    if len(raw) > 8192 or not raw.startswith(b"-----BEGIN ENCRYPTED PRIVATE KEY-----"):
        raise ValueError("Expected an encrypted owner PEM key.")
    key = serialization.load_pem_private_key(raw, password.encode("utf-8"))
    if not isinstance(key, Ed25519PrivateKey):
        raise ValueError("Expected an Ed25519 signing key.")
    return key


def _encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def issue_token(key: Ed25519PrivateKey, device: str, *, starts_at: int, days: int | None) -> str:
    if type(starts_at) is not int or starts_at < 0:
        raise ValueError("Invalid start timestamp.")
    if days is not None and (type(days) is not int or days <= 0):
        raise ValueError("Trial days must be a positive integer.")
    claims = dict(product=APP_ID, id=uuid4().hex, device=device, kind="permanent" if days is None else "trial",
                  starts_at=starts_at, expires_at=None if days is None else starts_at + days * 86400)
    body = "MORV1." + _encode(json.dumps(claims, sort_keys=True, separators=(",", ":"), ensure_ascii=True,
                                        allow_nan=False).encode("ascii"))
    token = body + "." + _encode(key.sign(body.encode("ascii")))
    verify_token(token, key.public_key().public_bytes_raw(), device)
    return token


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Morv owner tool — never distribute the private key.")
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser("keygen")
    create.add_argument("key_file")
    public = commands.add_parser("public")
    public.add_argument("key_file")
    issue = commands.add_parser("issue")
    issue.add_argument("key_file")
    issue.add_argument("device")
    kind = issue.add_mutually_exclusive_group(required=True)
    kind.add_argument("--days", type=int)
    kind.add_argument("--permanent", action="store_true")
    options = parser.parse_args(argv)
    try:
        password = getpass.getpass("Owner key passphrase: ")
        if options.command == "keygen":
            if password != getpass.getpass("Repeat passphrase: "):
                raise ValueError("Passphrases differ.")
            print(generate_key(options.key_file, password).hex())
        else:
            key = load_key(options.key_file, password)
            if options.command == "public":
                print(key.public_key().public_bytes_raw().hex())
            else:
                print(issue_token(key, options.device, starts_at=int(time.time()), days=options.days))
    except (ValueError, OSError, TypeError) as error:
        print(str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
