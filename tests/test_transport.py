"""Tests for MCP Client transport layer."""

from unittest.mock import AsyncMock, MagicMock, patch

import aiohttp
import pytest

from custom_components.mcp_client.transport import (
    MCPSessionExpiredError,
    StreamableHTTPTransport,
)


def _make_ok_response(json_data: dict | None = None) -> MagicMock:
    """Create a mock aiohttp response that passes all transport checks."""
    resp = MagicMock()
    resp.status = 200
    resp.headers = {"Content-Type": "application/json"}
    resp.raise_for_status = MagicMock()
    resp.json = AsyncMock(return_value=json_data or {"jsonrpc": "2.0", "result": {}})
    return resp


def _make_error_response(status: int) -> MagicMock:
    """Create a mock response with a specific HTTP error status."""
    resp = MagicMock()
    resp.status = status
    resp.headers = {"Content-Type": "application/json"}
    return resp


@pytest.mark.asyncio
async def test_connect() -> None:
    """Test connection setup."""
    mock_resp = _make_ok_response()

    with patch("aiohttp.ClientSession.post") as mock_post:
        mock_post.return_value.__aenter__.return_value = mock_resp

        transport = StreamableHTTPTransport(url="http://localhost:8080/mcp")
        await transport.connect()

        assert transport._session is not None


@pytest.mark.asyncio
async def test_disconnect() -> None:
    """Test disconnection."""
    mock_resp = _make_ok_response()

    with patch("aiohttp.ClientSession.post") as mock_post:
        mock_post.return_value.__aenter__.return_value = mock_resp

        transport = StreamableHTTPTransport(url="http://localhost:8080/mcp")
        await transport.connect()
        await transport.disconnect()

        assert transport._session is None


@pytest.mark.asyncio
async def test_list_tools() -> None:
    """Test listing tools from gateway."""
    test_tools = [{"name": "test_tool", "description": "A test tool"}]

    mock_response = _make_ok_response(
        {"jsonrpc": "2.0", "result": {"tools": test_tools}}
    )

    with patch("aiohttp.ClientSession.post") as mock_post:
        mock_post.return_value.__aenter__.return_value = mock_response

        transport = StreamableHTTPTransport(url="http://localhost:8080/mcp")
        await transport.connect()
        tools = await transport.list_tools()

        assert len(tools) == 1
        assert tools[0]["name"] == "test_tool"


@pytest.mark.asyncio
async def test_call_tool() -> None:
    """Test calling a tool."""
    test_result = {"content": [{"type": "text", "text": "Tool executed successfully"}]}

    mock_response = _make_ok_response({"jsonrpc": "2.0", "result": test_result})

    with patch("aiohttp.ClientSession.post") as mock_post:
        mock_post.return_value.__aenter__.return_value = mock_response

        transport = StreamableHTTPTransport(url="http://localhost:8080/mcp")
        await transport.connect()
        result = await transport.call_tool("test_tool", {"arg": "value"})

        assert result == test_result


@pytest.mark.asyncio
async def test_is_connected_property() -> None:
    """Test is_connected reflects session state."""
    transport = StreamableHTTPTransport(url="http://localhost:8080/mcp")
    assert transport.is_connected is False

    # Simulate a successful connect by setting internal state directly.
    transport._session = MagicMock(spec=aiohttp.ClientSession)
    transport._session_id = "test-session"
    assert transport.is_connected is True

    # After disconnect, both are cleared.
    await transport.disconnect()
    assert transport.is_connected is False


@pytest.mark.asyncio
async def test_session_expired_404() -> None:
    """Test that HTTP 404 raises MCPSessionExpiredError."""
    ok_resp = _make_ok_response()
    expired_resp = _make_error_response(404)

    call_count = 0

    def _pick_response(*args, **kwargs):
        nonlocal call_count
        call_count += 1
        ctx = MagicMock()
        # First two calls are connect() handshake, rest are the actual request.
        ctx.__aenter__ = AsyncMock(
            return_value=ok_resp if call_count <= 2 else expired_resp
        )
        ctx.__aexit__ = AsyncMock(return_value=False)
        return ctx

    with patch("aiohttp.ClientSession.post", side_effect=_pick_response):
        transport = StreamableHTTPTransport(url="http://localhost:8080/mcp")
        await transport.connect()

        with pytest.raises(MCPSessionExpiredError, match="HTTP 404"):
            await transport.list_tools()


@pytest.mark.asyncio
async def test_session_expired_410() -> None:
    """Test that HTTP 410 also raises MCPSessionExpiredError."""
    ok_resp = _make_ok_response()
    expired_resp = _make_error_response(410)

    call_count = 0

    def _pick_response(*args, **kwargs):
        nonlocal call_count
        call_count += 1
        ctx = MagicMock()
        ctx.__aenter__ = AsyncMock(
            return_value=ok_resp if call_count <= 2 else expired_resp
        )
        ctx.__aexit__ = AsyncMock(return_value=False)
        return ctx

    with patch("aiohttp.ClientSession.post", side_effect=_pick_response):
        transport = StreamableHTTPTransport(url="http://localhost:8080/mcp")
        await transport.connect()

        with pytest.raises(MCPSessionExpiredError, match="HTTP 410"):
            await transport.list_tools()


@pytest.mark.asyncio
async def test_reconnect_resets_session_and_counter() -> None:
    """Test that reconnect clears session state and re-handshakes."""
    ok_resp = _make_ok_response()
    ok_resp.headers = {
        "Content-Type": "application/json",
        "Mcp-Session-Id": "new-session",
    }

    with patch("aiohttp.ClientSession.post") as mock_post:
        mock_post.return_value.__aenter__.return_value = ok_resp

        transport = StreamableHTTPTransport(url="http://localhost:8080/mcp")
        await transport.connect()
        transport._session_id = "old-session"

        await transport.reconnect()

        # Session ID should be the one from the new handshake response.
        assert transport._session_id == "new-session"
        # connect() was called twice (initial + reconnect), each sends 2 POSTs.
        assert mock_post.call_count == 4
