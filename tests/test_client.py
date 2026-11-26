"""Unit tests for ThreemaGatewayClient."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from unittest.mock import AsyncMock, MagicMock

import aiohttp
import nacl.public
import pytest

from aiothreema import (
    ThreemaAuthError,
    ThreemaConnectionError,
    ThreemaGatewayClient,
    ThreemaNoCreditsError,
    ThreemaRateLimitError,
    ThreemaSendError,
)
from aiothreema.client import _parse_retry_after

MOCK_GATEWAY_ID = "*TESTGWY"
MOCK_API_SECRET = "test_secret_key_12345"


@pytest.fixture(autouse=True)
def mock_sleep(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    """Skip the retry backoff delays."""
    sleep = AsyncMock()
    monkeypatch.setattr("aiothreema.client.sleep", sleep)
    return sleep


def _make_resp(
    status: int = 200, text: str = "OK", headers: dict[str, str] | None = None
) -> MagicMock:
    """Create a mock aiohttp response."""
    resp = MagicMock()
    resp.status = status
    resp.ok = status < 400
    resp.headers = headers or {}
    resp.text = AsyncMock(return_value=text)
    return resp


def _make_session(
    get_resp: MagicMock | None = None,
    post_resp: MagicMock | None = None,
) -> MagicMock:
    """Create a mock aiohttp client session."""
    session = MagicMock()
    session.get = AsyncMock(return_value=get_resp)
    session.post = AsyncMock(return_value=post_resp)
    return session


# ── validate_credentials ─────────────────────────────────────────────────


async def test_validate_credentials_success() -> None:
    """Test successful credential validation."""
    session = _make_session(get_resp=_make_resp(200, "100"))
    client = ThreemaGatewayClient(MOCK_GATEWAY_ID, MOCK_API_SECRET, session=session)
    await client.validate_credentials()
    session.get.assert_awaited_once_with(
        "https://msgapi.threema.ch/credits",
        params={"from": MOCK_GATEWAY_ID, "secret": MOCK_API_SECRET},
    )


async def test_validate_credentials_auth_error() -> None:
    """Test that 401 raises ThreemaAuthError."""
    session = _make_session(get_resp=_make_resp(401))
    client = ThreemaGatewayClient(MOCK_GATEWAY_ID, MOCK_API_SECRET, session=session)
    with pytest.raises(ThreemaAuthError):
        await client.validate_credentials()


async def test_validate_credentials_server_error() -> None:
    """Test that non-401 HTTP error raises ThreemaConnectionError."""
    session = _make_session(get_resp=_make_resp(500))
    client = ThreemaGatewayClient(MOCK_GATEWAY_ID, MOCK_API_SECRET, session=session)
    with pytest.raises(ThreemaConnectionError):
        await client.validate_credentials()


@pytest.mark.parametrize(
    "side_effect",
    [aiohttp.ClientError("connection reset"), TimeoutError()],
    ids=["client_error", "timeout"],
)
async def test_validate_credentials_connection_error(side_effect: Exception) -> None:
    """Test that a connection error or timeout raises ThreemaConnectionError."""
    session = MagicMock()
    session.get = AsyncMock(side_effect=side_effect)
    client = ThreemaGatewayClient(MOCK_GATEWAY_ID, MOCK_API_SECRET, session=session)
    with pytest.raises(ThreemaConnectionError):
        await client.validate_credentials()


@pytest.mark.parametrize(
    "side_effect",
    [aiohttp.ClientPayloadError("connection dropped"), TimeoutError()],
    ids=["payload_error", "timeout"],
)
async def test_validate_credentials_read_error(side_effect: Exception) -> None:
    """Test a failure reading the validation response raises ThreemaConnectionError."""
    resp = _make_resp(200)
    resp.text = AsyncMock(side_effect=side_effect)
    session = _make_session(get_resp=resp)
    client = ThreemaGatewayClient(MOCK_GATEWAY_ID, MOCK_API_SECRET, session=session)
    with pytest.raises(ThreemaConnectionError):
        await client.validate_credentials()


# ── get_credits ──────────────────────────────────────────────────────────


async def test_get_credits_success() -> None:
    """Test the remaining credits are returned as an int."""
    session = _make_session(get_resp=_make_resp(200, "1234\n"))
    client = ThreemaGatewayClient(MOCK_GATEWAY_ID, MOCK_API_SECRET, session=session)
    assert await client.get_credits() == 1234
    session.get.assert_awaited_once_with(
        "https://msgapi.threema.ch/credits",
        params={"from": MOCK_GATEWAY_ID, "secret": MOCK_API_SECRET},
    )


async def test_get_credits_auth_error() -> None:
    """Test that 401 raises ThreemaAuthError."""
    session = _make_session(get_resp=_make_resp(401))
    client = ThreemaGatewayClient(MOCK_GATEWAY_ID, MOCK_API_SECRET, session=session)
    with pytest.raises(ThreemaAuthError):
        await client.get_credits()


async def test_get_credits_malformed_response() -> None:
    """Test a non-numeric credits response raises ThreemaConnectionError."""
    session = _make_session(get_resp=_make_resp(200, "<html>oops</html>"))
    client = ThreemaGatewayClient(MOCK_GATEWAY_ID, MOCK_API_SECRET, session=session)
    with pytest.raises(ThreemaConnectionError):
        await client.get_credits()


# ── send_text_message: simple mode ───────────────────────────────────────


async def test_send_simple_success() -> None:
    """Test successful simple message send."""
    session = _make_session(post_resp=_make_resp(200, "msg123"))
    client = ThreemaGatewayClient(MOCK_GATEWAY_ID, MOCK_API_SECRET, session=session)
    message_id = await client.send_text_message("ABCD1234", "Hello!")
    assert message_id == "msg123"
    session.post.assert_awaited_once_with(
        "https://msgapi.threema.ch/send_simple",
        data={
            "from": MOCK_GATEWAY_ID,
            "to": "ABCD1234",
            "secret": MOCK_API_SECRET,
            "text": "Hello!",
        },
    )


async def test_send_simple_auth_error() -> None:
    """Test that 401 during simple send raises ThreemaAuthError."""
    session = _make_session(post_resp=_make_resp(401))
    client = ThreemaGatewayClient(MOCK_GATEWAY_ID, MOCK_API_SECRET, session=session)
    with pytest.raises(ThreemaAuthError):
        await client.send_text_message("ABCD1234", "Hello!")


async def test_send_simple_no_credits() -> None:
    """Test that 402 during simple send raises ThreemaNoCreditsError, unretried."""
    session = _make_session(post_resp=_make_resp(402))
    client = ThreemaGatewayClient(MOCK_GATEWAY_ID, MOCK_API_SECRET, session=session)
    with pytest.raises(ThreemaNoCreditsError) as exc_info:
        await client.send_text_message("ABCD1234", "Hello!")
    assert isinstance(exc_info.value, ThreemaSendError)
    session.post.assert_awaited_once()


async def test_send_e2e_no_credits() -> None:
    """Test that 402 during E2E send raises ThreemaNoCreditsError."""
    sender_hex, recipient_priv = _e2e_keys()
    session = MagicMock()
    session.get = AsyncMock(
        return_value=_make_resp(200, bytes(recipient_priv.public_key).hex())
    )
    session.post = AsyncMock(return_value=_make_resp(402))
    client = ThreemaGatewayClient(
        MOCK_GATEWAY_ID, MOCK_API_SECRET, private_key=sender_hex, session=session
    )
    with pytest.raises(ThreemaNoCreditsError):
        await client.send_text_message("ABCD1234", "Hello E2E!")


async def test_send_simple_server_error() -> None:
    """Test that non-401 HTTP error during simple send raises ThreemaSendError."""
    session = _make_session(post_resp=_make_resp(500))
    client = ThreemaGatewayClient(MOCK_GATEWAY_ID, MOCK_API_SECRET, session=session)
    with pytest.raises(ThreemaSendError):
        await client.send_text_message("ABCD1234", "Hello!")


@pytest.mark.parametrize(
    "side_effect",
    [aiohttp.ClientError("connection reset"), TimeoutError()],
    ids=["client_error", "timeout"],
)
async def test_send_simple_connection_error(side_effect: Exception) -> None:
    """Test a connection error or timeout during simple send raises ThreemaSendError."""
    session = MagicMock()
    session.post = AsyncMock(side_effect=side_effect)
    client = ThreemaGatewayClient(MOCK_GATEWAY_ID, MOCK_API_SECRET, session=session)
    with pytest.raises(ThreemaSendError):
        await client.send_text_message("ABCD1234", "Hello!")


@pytest.mark.parametrize(
    "side_effect",
    [aiohttp.ClientPayloadError("connection dropped"), TimeoutError()],
    ids=["payload_error", "timeout"],
)
async def test_send_simple_read_error(side_effect: Exception) -> None:
    """Test a failure reading the send response raises ThreemaSendError."""
    resp = _make_resp(200)
    resp.text = AsyncMock(side_effect=side_effect)
    session = _make_session(post_resp=resp)
    client = ThreemaGatewayClient(MOCK_GATEWAY_ID, MOCK_API_SECRET, session=session)
    with pytest.raises(ThreemaSendError):
        await client.send_text_message("ABCD1234", "Hello!")


# ── send_text_message: E2E mode ──────────────────────────────────────────


def _e2e_keys() -> tuple[str, nacl.public.PrivateKey]:
    """Return (sender_private_hex, recipient_private_key) for E2E tests."""
    sender = nacl.public.PrivateKey.generate()
    recipient = nacl.public.PrivateKey.generate()
    return bytes(sender).hex(), recipient


async def test_send_e2e_success() -> None:
    """Test a successful E2E encrypted message send round-trips correctly."""
    sender_hex, recipient_priv = _e2e_keys()
    pub_hex = bytes(recipient_priv.public_key).hex()

    session = MagicMock()
    session.get = AsyncMock(return_value=_make_resp(200, pub_hex))
    session.post = AsyncMock(return_value=_make_resp(200, "msg456"))

    client = ThreemaGatewayClient(
        MOCK_GATEWAY_ID, MOCK_API_SECRET, private_key=sender_hex, session=session
    )
    message_id = await client.send_text_message("ABCD1234", "Hello E2E!")

    assert message_id == "msg456"
    session.get.assert_awaited_once_with(
        "https://msgapi.threema.ch/pubkeys/ABCD1234",
        params={"from": MOCK_GATEWAY_ID, "secret": MOCK_API_SECRET},
    )
    session.post.assert_awaited_once()
    (url,), kwargs = session.post.call_args
    assert url == "https://msgapi.threema.ch/send_e2e"
    assert kwargs.keys() == {"data"}
    data = kwargs["data"]
    assert data.keys() == {"from", "to", "secret", "nonce", "box"}
    assert data["from"] == MOCK_GATEWAY_ID
    assert data["to"] == "ABCD1234"
    assert data["secret"] == MOCK_API_SECRET

    text = _decrypt_text_message(data, sender_hex, recipient_priv)
    assert text == "Hello E2E!"


def _decrypt_text_message(
    data: dict[str, str], sender_hex: str, recipient_priv: nacl.public.PrivateKey
) -> str:
    """Decrypt a posted /send_e2e payload as the recipient, checking its format."""
    nonce = bytes.fromhex(data["nonce"])
    box_bytes = bytes.fromhex(data["box"])
    assert len(nonce) == nacl.public.Box.NONCE_SIZE
    sender_pub = nacl.public.PrivateKey(bytes.fromhex(sender_hex)).public_key
    plaintext = nacl.public.Box(recipient_priv, sender_pub).decrypt(box_bytes, nonce)

    assert plaintext[0] == 0x01  # text message
    # PKCS#7-style padding: 1-255 bytes, each holding the padding length.
    padding_length = plaintext[-1]
    assert 1 <= padding_length <= 255
    assert plaintext[-padding_length:] == bytes([padding_length]) * padding_length
    return plaintext[1:-padding_length].decode("utf-8")


async def test_send_e2e_unicode_text() -> None:
    """Test non-ASCII text is UTF-8 encoded inside the encrypted box."""
    sender_hex, recipient_priv = _e2e_keys()
    session = MagicMock()
    session.get = AsyncMock(
        return_value=_make_resp(200, bytes(recipient_priv.public_key).hex() + "\n")
    )
    session.post = AsyncMock(return_value=_make_resp(200, "msg789"))
    client = ThreemaGatewayClient(
        MOCK_GATEWAY_ID, MOCK_API_SECRET, private_key=sender_hex, session=session
    )
    text = "Tür offen 🚪 — Grüße"
    await client.send_text_message("ABCD1234", text)
    _, kwargs = session.post.call_args
    assert _decrypt_text_message(kwargs["data"], sender_hex, recipient_priv) == text


async def test_send_e2e_nonce_is_fresh() -> None:
    """Test every message is encrypted with a new nonce."""
    sender_hex, recipient_priv = _e2e_keys()
    session = MagicMock()
    session.get = AsyncMock(
        return_value=_make_resp(200, bytes(recipient_priv.public_key).hex())
    )
    session.post = AsyncMock(return_value=_make_resp(200, "msg"))
    client = ThreemaGatewayClient(
        MOCK_GATEWAY_ID, MOCK_API_SECRET, private_key=sender_hex, session=session
    )
    await client.send_text_message("ABCD1234", "same")
    await client.send_text_message("ABCD1234", "same")
    first, second = (call.kwargs["data"] for call in session.post.await_args_list)
    assert first["nonce"] != second["nonce"]
    assert first["box"] != second["box"]


async def test_send_e2e_pubkey_padded_with_whitespace() -> None:
    """Test a pubkey response with stray whitespace is rejected, not decoded."""
    sender_hex, recipient_priv = _e2e_keys()
    session = MagicMock()
    session.get = AsyncMock(
        return_value=_make_resp(200, " " + bytes(recipient_priv.public_key).hex())
    )
    client = ThreemaGatewayClient(
        MOCK_GATEWAY_ID, MOCK_API_SECRET, private_key=sender_hex, session=session
    )
    with pytest.raises(ThreemaSendError, match="Malformed public key"):
        await client.send_text_message("ABCD1234", "Hello E2E!")
    session.post.assert_not_called()


# ── private key validation ───────────────────────────────────────────────


@pytest.mark.parametrize(
    "transform",
    [
        lambda key: f" {key}",
        lambda key: f"{key}\n",
        lambda key: key[:-2],
        lambda key: key + "00",
        lambda key: "g" + key[1:],
    ],
    ids=["leading_space", "trailing_newline", "short", "long", "not_hex"],
)
def test_malformed_private_key_rejected(transform: Callable[[str], str]) -> None:
    """Test the constructor rejects a private key that isn't 64 hex characters."""
    sender_hex, _ = _e2e_keys()
    with pytest.raises(ValueError, match="Private key must be exactly 64 hex"):
        ThreemaGatewayClient(
            MOCK_GATEWAY_ID, MOCK_API_SECRET, private_key=transform(sender_hex)
        )


@pytest.mark.parametrize("private_key", [None, ""], ids=["none", "empty"])
async def test_no_private_key_uses_simple_mode(private_key: str | None) -> None:
    """Test a missing or empty private key selects simple mode."""
    session = _make_session(post_resp=_make_resp(200, "msg123"))
    client = ThreemaGatewayClient(
        MOCK_GATEWAY_ID, MOCK_API_SECRET, private_key=private_key, session=session
    )
    assert client.private_key is None
    assert client.public_key is None
    await client.send_text_message("ABCD1234", "Hello!")
    assert session.post.call_args.args == ("https://msgapi.threema.ch/send_simple",)


def test_private_key_normalized_to_lowercase() -> None:
    """Test an uppercase private key is accepted and exposed in lowercase."""
    sender_hex, _ = _e2e_keys()
    client = ThreemaGatewayClient(
        MOCK_GATEWAY_ID, MOCK_API_SECRET, private_key=sender_hex.upper()
    )
    assert client.private_key == sender_hex


async def test_send_e2e_pubkey_not_found() -> None:
    """Test that a 404 fetching pubkey raises ThreemaSendError."""
    sender_hex, _ = _e2e_keys()
    session = MagicMock()
    session.get = AsyncMock(return_value=_make_resp(404))

    client = ThreemaGatewayClient(
        MOCK_GATEWAY_ID, MOCK_API_SECRET, private_key=sender_hex, session=session
    )
    with pytest.raises(ThreemaSendError):
        await client.send_text_message("ABCD1234", "Hello E2E!")


async def test_send_e2e_pubkey_auth_error() -> None:
    """Test that 401 fetching pubkey raises ThreemaAuthError."""
    sender_hex, _ = _e2e_keys()
    session = MagicMock()
    session.get = AsyncMock(return_value=_make_resp(401))

    client = ThreemaGatewayClient(
        MOCK_GATEWAY_ID, MOCK_API_SECRET, private_key=sender_hex, session=session
    )
    with pytest.raises(ThreemaAuthError):
        await client.send_text_message("ABCD1234", "Hello E2E!")


async def test_send_e2e_pubkey_malformed() -> None:
    """Test that a malformed pubkey response raises ThreemaSendError."""
    sender_hex, _ = _e2e_keys()
    session = MagicMock()
    session.get = AsyncMock(return_value=_make_resp(200, "not-hex-and-wrong-length"))

    client = ThreemaGatewayClient(
        MOCK_GATEWAY_ID, MOCK_API_SECRET, private_key=sender_hex, session=session
    )
    with pytest.raises(ThreemaSendError):
        await client.send_text_message("ABCD1234", "Hello E2E!")


@pytest.mark.parametrize(
    "side_effect",
    [aiohttp.ClientError("connection reset"), TimeoutError()],
    ids=["client_error", "timeout"],
)
async def test_send_e2e_pubkey_connection_error(side_effect: Exception) -> None:
    """Test a connection error or timeout fetching pubkey raises ThreemaSendError."""
    sender_hex, _ = _e2e_keys()
    session = MagicMock()
    session.get = AsyncMock(side_effect=side_effect)

    client = ThreemaGatewayClient(
        MOCK_GATEWAY_ID, MOCK_API_SECRET, private_key=sender_hex, session=session
    )
    with pytest.raises(ThreemaSendError):
        await client.send_text_message("ABCD1234", "Hello E2E!")


@pytest.mark.parametrize(
    "side_effect",
    [aiohttp.ClientPayloadError("connection dropped"), TimeoutError()],
    ids=["payload_error", "timeout"],
)
async def test_send_e2e_pubkey_read_error(side_effect: Exception) -> None:
    """Test a failure reading the pubkey response raises ThreemaSendError."""
    sender_hex, _ = _e2e_keys()
    resp = _make_resp(200)
    resp.text = AsyncMock(side_effect=side_effect)
    session = MagicMock()
    session.get = AsyncMock(return_value=resp)

    client = ThreemaGatewayClient(
        MOCK_GATEWAY_ID, MOCK_API_SECRET, private_key=sender_hex, session=session
    )
    with pytest.raises(ThreemaSendError):
        await client.send_text_message("ABCD1234", "Hello E2E!")


@pytest.mark.parametrize(
    "side_effect",
    [aiohttp.ClientError("connection reset"), TimeoutError()],
    ids=["client_error", "timeout"],
)
async def test_send_e2e_post_connection_error(side_effect: Exception) -> None:
    """Test that a connection error or timeout on POST raises ThreemaSendError."""
    sender_hex, recipient_priv = _e2e_keys()
    pub_hex = bytes(recipient_priv.public_key).hex()

    session = MagicMock()
    session.get = AsyncMock(return_value=_make_resp(200, pub_hex))
    session.post = AsyncMock(side_effect=side_effect)

    client = ThreemaGatewayClient(
        MOCK_GATEWAY_ID, MOCK_API_SECRET, private_key=sender_hex, session=session
    )
    with pytest.raises(ThreemaSendError):
        await client.send_text_message("ABCD1234", "Hello E2E!")


# ── session lifecycle ─────────────────────────────────────────────────────


async def test_no_session_raises_without_context_manager() -> None:
    """Test using the client without a session or context manager raises."""
    client = ThreemaGatewayClient(MOCK_GATEWAY_ID, MOCK_API_SECRET)
    with pytest.raises(RuntimeError):
        await client.validate_credentials()


async def test_context_manager_creates_and_closes_owned_session() -> None:
    """Test the client creates and closes its own session as a context manager."""
    async with ThreemaGatewayClient(MOCK_GATEWAY_ID, MOCK_API_SECRET) as client:
        assert client._session is not None
        assert not client._session.closed
    assert client._session.closed


async def test_context_manager_does_not_close_supplied_session() -> None:
    """Test an externally supplied session is left open after the context exits."""
    session = _make_session()
    async with ThreemaGatewayClient(MOCK_GATEWAY_ID, MOCK_API_SECRET, session=session):
        pass
    session.close.assert_not_called()


# ── retries ───────────────────────────────────────────────────────────────


def _connector_error() -> aiohttp.ClientConnectorError:
    """Create the error aiohttp raises when no connection could be established."""
    return aiohttp.ClientConnectorError(MagicMock(), OSError("connection refused"))


@pytest.mark.parametrize(
    "first",
    [
        _make_resp(500),
        _make_resp(503),
        _make_resp(429),
        aiohttp.ClientError("connection reset"),
        TimeoutError(),
    ],
    ids=["http_500", "http_503", "http_429", "client_error", "timeout"],
)
async def test_get_retried_on_transient_failure(
    first: MagicMock | Exception, mock_sleep: AsyncMock
) -> None:
    """Test a GET is retried after a transient failure."""
    session = MagicMock()
    session.get = AsyncMock(side_effect=[first, _make_resp(200, "100")])
    client = ThreemaGatewayClient(MOCK_GATEWAY_ID, MOCK_API_SECRET, session=session)
    await client.validate_credentials()
    assert session.get.await_count == 2
    mock_sleep.assert_awaited_once()


async def test_get_retried_on_read_error() -> None:
    """Test a GET is retried if reading the response body fails."""
    broken = _make_resp(200)
    broken.text = AsyncMock(side_effect=aiohttp.ClientPayloadError("dropped"))
    session = MagicMock()
    session.get = AsyncMock(side_effect=[broken, _make_resp(200, "100")])
    client = ThreemaGatewayClient(MOCK_GATEWAY_ID, MOCK_API_SECRET, session=session)
    await client.validate_credentials()
    assert session.get.await_count == 2


async def test_get_gives_up_after_max_retries(mock_sleep: AsyncMock) -> None:
    """Test retries stop after max_retries, with growing backoff delays."""
    session = _make_session(get_resp=_make_resp(500))
    client = ThreemaGatewayClient(
        MOCK_GATEWAY_ID, MOCK_API_SECRET, session=session, max_retries=2
    )
    with pytest.raises(ThreemaConnectionError):
        await client.validate_credentials()
    assert session.get.await_count == 3
    first, second = (call.args[0] for call in mock_sleep.await_args_list)
    assert 0.5 <= first <= 1.0
    assert 1.0 <= second <= 2.0


async def test_retries_disabled() -> None:
    """Test max_retries=0 sends each request exactly once."""
    session = _make_session(get_resp=_make_resp(500))
    client = ThreemaGatewayClient(
        MOCK_GATEWAY_ID, MOCK_API_SECRET, session=session, max_retries=0
    )
    with pytest.raises(ThreemaConnectionError):
        await client.validate_credentials()
    session.get.assert_awaited_once()


def test_negative_max_retries_rejected() -> None:
    """Test a negative max_retries is rejected."""
    with pytest.raises(ValueError):
        ThreemaGatewayClient(MOCK_GATEWAY_ID, MOCK_API_SECRET, max_retries=-1)


async def test_auth_error_not_retried() -> None:
    """Test a 401 is never retried."""
    session = _make_session(get_resp=_make_resp(401))
    client = ThreemaGatewayClient(MOCK_GATEWAY_ID, MOCK_API_SECRET, session=session)
    with pytest.raises(ThreemaAuthError):
        await client.validate_credentials()
    session.get.assert_awaited_once()


@pytest.mark.parametrize(
    "outcome",
    [_make_resp(500), aiohttp.ServerDisconnectedError(), TimeoutError()],
    ids=["http_500", "disconnected", "timeout"],
)
async def test_send_not_retried_when_possibly_delivered(
    outcome: MagicMock | Exception,
) -> None:
    """Test a send is not retried if the Gateway may have accepted the message."""
    session = MagicMock()
    session.post = AsyncMock(side_effect=[outcome, _make_resp(200, "msg123")])
    client = ThreemaGatewayClient(MOCK_GATEWAY_ID, MOCK_API_SECRET, session=session)
    with pytest.raises(ThreemaSendError):
        await client.send_text_message("ABCD1234", "Hello!")
    session.post.assert_awaited_once()


async def test_send_not_retried_on_read_error() -> None:
    """Test a send is not retried if only reading the response failed."""
    resp = _make_resp(200)
    resp.text = AsyncMock(side_effect=aiohttp.ClientPayloadError("dropped"))
    session = _make_session(post_resp=resp)
    client = ThreemaGatewayClient(MOCK_GATEWAY_ID, MOCK_API_SECRET, session=session)
    with pytest.raises(ThreemaSendError):
        await client.send_text_message("ABCD1234", "Hello!")
    session.post.assert_awaited_once()


@pytest.mark.parametrize(
    "first",
    [_make_resp(429), _connector_error()],
    ids=["http_429", "connect_error"],
)
async def test_send_retried_when_not_delivered(first: MagicMock | Exception) -> None:
    """Test a send is retried if the Gateway definitely did not accept it."""
    session = MagicMock()
    session.post = AsyncMock(side_effect=[first, _make_resp(200, "msg123")])
    client = ThreemaGatewayClient(MOCK_GATEWAY_ID, MOCK_API_SECRET, session=session)
    assert await client.send_text_message("ABCD1234", "Hello!") == "msg123"
    assert session.post.await_count == 2


async def test_send_e2e_retry_reuses_encrypted_payload() -> None:
    """Test a retried E2E send posts the identical nonce and box again."""
    sender_hex, recipient_priv = _e2e_keys()
    session = MagicMock()
    session.get = AsyncMock(
        return_value=_make_resp(200, bytes(recipient_priv.public_key).hex())
    )
    session.post = AsyncMock(side_effect=[_make_resp(429), _make_resp(200, "msg456")])
    client = ThreemaGatewayClient(
        MOCK_GATEWAY_ID, MOCK_API_SECRET, private_key=sender_hex, session=session
    )
    assert await client.send_text_message("ABCD1234", "Hello E2E!") == "msg456"
    session.get.assert_awaited_once()
    first, second = session.post.await_args_list
    assert first == second


# ── rate limiting (HTTP 429) ──────────────────────────────────────────────


async def test_rate_limit_honors_retry_after(mock_sleep: AsyncMock) -> None:
    """Test the Retry-After header determines the delay before the retry."""
    session = MagicMock()
    session.post = AsyncMock(
        side_effect=[
            _make_resp(429, headers={"Retry-After": "7"}),
            _make_resp(200, "msg123"),
        ]
    )
    client = ThreemaGatewayClient(
        MOCK_GATEWAY_ID, MOCK_API_SECRET, session=session, rate_limit=None
    )
    assert await client.send_text_message("ABCD1234", "Hello!") == "msg123"
    mock_sleep.assert_awaited_once_with(7.0)


async def test_rate_limit_exhausted_raises() -> None:
    """Test a persistent 429 raises ThreemaRateLimitError with retry_after."""
    session = _make_session(post_resp=_make_resp(429, headers={"Retry-After": "2"}))
    client = ThreemaGatewayClient(
        MOCK_GATEWAY_ID, MOCK_API_SECRET, session=session, rate_limit=None
    )
    with pytest.raises(ThreemaRateLimitError) as exc_info:
        await client.send_text_message("ABCD1234", "Hello!")
    assert exc_info.value.retry_after == 2.0
    assert isinstance(exc_info.value, ThreemaSendError)
    assert isinstance(exc_info.value, ThreemaConnectionError)
    assert session.post.await_count == 4


async def test_rate_limit_long_retry_after_raises_immediately(
    mock_sleep: AsyncMock,
) -> None:
    """Test a Retry-After beyond the maximum delay is not waited for."""
    session = _make_session(post_resp=_make_resp(429, headers={"Retry-After": "3600"}))
    client = ThreemaGatewayClient(MOCK_GATEWAY_ID, MOCK_API_SECRET, session=session)
    with pytest.raises(ThreemaRateLimitError) as exc_info:
        await client.send_text_message("ABCD1234", "Hello!")
    assert exc_info.value.retry_after == 3600.0
    session.post.assert_awaited_once()
    mock_sleep.assert_not_awaited()


async def test_rate_limit_pauses_limiter(monkeypatch: pytest.MonkeyPatch) -> None:
    """Test a 429 holds back other requests of the same client."""
    session = MagicMock()
    session.post = AsyncMock(
        side_effect=[
            _make_resp(429, headers={"Retry-After": "7"}),
            _make_resp(200, "msg123"),
        ]
    )
    client = ThreemaGatewayClient(MOCK_GATEWAY_ID, MOCK_API_SECRET, session=session)
    pause = MagicMock()
    monkeypatch.setattr(client._rate_limiter, "pause", pause)
    await client.send_text_message("ABCD1234", "Hello!")
    pause.assert_called_once_with(7.0)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, None),
        ("", None),
        ("5", 5.0),
        ("-3", 0.0),
        ("soon", None),
        ("nan", None),
    ],
)
def test_parse_retry_after(value: str | None, expected: float | None) -> None:
    """Test parsing of Retry-After delays."""
    assert _parse_retry_after(value) == expected


def test_parse_retry_after_http_date() -> None:
    """Test parsing of a Retry-After HTTP date."""
    when = datetime.now(UTC) + timedelta(seconds=20)
    parsed = _parse_retry_after(format_datetime(when, usegmt=True))
    assert parsed is not None
    assert 18 <= parsed <= 20
