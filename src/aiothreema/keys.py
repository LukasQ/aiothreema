"""Key-pair helpers for Threema Gateway end-to-end encryption."""

from __future__ import annotations

import re

import nacl.public

_KEY_HEX = re.compile(r"[0-9a-fA-F]{64}")


def parse_key(key_hex: str, name: str = "Key") -> bytes:
    """Decode a hex-encoded 32-byte NaCl key, strictly.

    The key must be exactly 64 hex characters: unlike `bytes.fromhex()`, no
    whitespace or other padding is tolerated. Raises ValueError otherwise.
    `name` is used in the error message (e.g. "Private key").
    """
    if not isinstance(key_hex, str) or not _KEY_HEX.fullmatch(key_hex):
        raise ValueError(f"{name} must be exactly 64 hex characters")
    return bytes.fromhex(key_hex)


def generate_key_pair() -> tuple[str, str]:
    """Generate a new NaCl key pair for end-to-end encryption.

    Returns a tuple of (private_key, public_key) as hex-encoded strings.
    """
    private_key = nacl.public.PrivateKey.generate()
    return private_key.encode().hex(), private_key.public_key.encode().hex()


def derive_public_key(private_key_hex: str) -> str:
    """Derive the hex-encoded public key matching a hex-encoded private key.

    Raises ValueError if the private key isn't exactly 64 hex characters.
    """
    private_key = nacl.public.PrivateKey(parse_key(private_key_hex, "Private key"))
    return private_key.public_key.encode().hex()
