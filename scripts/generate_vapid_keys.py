"""Print a fresh VAPID key pair for Web Push, ready to paste into .env.

    poetry run python scripts/generate_vapid_keys.py

VAPID_PUBLIC_KEY is the uncompressed P-256 point, base64url without padding:
exactly what the browser's `applicationServerKey` expects.
VAPID_PRIVATE_KEY is the raw 32-byte private scalar, base64url without padding.
Generate once per environment and keep the private key secret: changing it
invalidates every existing browser subscription.
"""

import base64

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec


def b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def main() -> None:
    key = ec.generate_private_key(ec.SECP256R1())
    private = key.private_numbers().private_value.to_bytes(32, "big")
    public = key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    print(f"VAPID_PUBLIC_KEY={b64url(public)}")
    print(f"VAPID_PRIVATE_KEY={b64url(private)}")
    print("VAPID_SUBJECT=mailto:you@example.com")


if __name__ == "__main__":
    main()
