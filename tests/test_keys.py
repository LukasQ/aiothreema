"""Unit tests for key-pair helpers."""

from __future__ import annotations

import pytest

from aiothreema import derive_public_key, generate_key_pair
from aiothreema.keys import parse_key


def test_generate_key_pair() -> None:
    """Test that generate_key_pair returns a consistent hex-encoded key pair."""
    private_hex, public_hex = generate_key_pair()

    assert len(private_hex) == 64
    assert len(public_hex) == 64

    # Should parse as valid hex
    bytes.fromhex(private_hex)
    bytes.fromhex(public_hex)

    assert derive_public_key(private_hex) == public_hex


def test_generate_key_pair_is_random() -> None:
    """Test that successive calls produce different key pairs."""
    private_hex_1, _ = generate_key_pair()
    private_hex_2, _ = generate_key_pair()
    assert private_hex_1 != private_hex_2


VALID_KEY = "ab" * 32


@pytest.mark.parametrize(
    "key",
    [
        "",
        "ab" * 31,  # too short
        "ab" * 33,  # too long
        "zz" * 32,  # not hex
        f" {VALID_KEY}",  # bytes.fromhex() tolerates this whitespace
        f"{VALID_KEY}\n",
        "ab " * 32,
        "0x" + "ab" * 31,
    ],
    ids=[
        "empty",
        "short",
        "long",
        "not_hex",
        "leading_space",
        "trailing_newline",
        "spaced",
        "0x_prefix",
    ],
)
def test_parse_key_rejects_malformed(key: str) -> None:
    """Test keys that aren't exactly 64 hex characters are rejected."""
    with pytest.raises(ValueError, match="Private key must be exactly 64 hex"):
        parse_key(key, "Private key")


def test_parse_key_accepts_mixed_case() -> None:
    """Test valid keys decode regardless of case."""
    assert parse_key(VALID_KEY.upper()) == parse_key(VALID_KEY) == b"\xab" * 32


def test_derive_public_key_rejects_padded_key() -> None:
    """Test derive_public_key rejects a whitespace-padded private key."""
    private_hex, _ = generate_key_pair()
    with pytest.raises(ValueError, match="Private key"):
        derive_public_key(f"{private_hex} ")
