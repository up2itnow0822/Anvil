"""Shared MCP version and metadata rules for stdio and Streamable HTTP."""
from __future__ import annotations

import base64
import binascii
import math
import re
from email.message import Message
from typing import Any, Dict, Optional, Tuple

from . import VERSION

MODERN_PROTOCOL = "2026-07-28"
LEGACY_PROTOCOLS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
SUPPORTED_PROTOCOLS = (MODERN_PROTOCOL, *LEGACY_PROTOCOLS)
VERSION_HEADER = "MCP-Protocol-Version"
HEADER_MISMATCH = -32020
UNSUPPORTED_VERSION = -32022

VERSION_KEY = "io.modelcontextprotocol/protocolVersion"
CAPABILITIES_KEY = "io.modelcontextprotocol/clientCapabilities"
CLIENT_INFO_KEY = "io.modelcontextprotocol/clientInfo"
LOG_LEVEL_KEY = "io.modelcontextprotocol/logLevel"
SERVER_INFO_KEY = "io.modelcontextprotocol/serverInfo"
SERVER_INFO = {"name": "anvil-core", "version": VERSION}
CAPABILITIES = {"tools": {"listChanged": False}}
INSTRUCTIONS = "Anvil deterministic engineering toolbelt (8 tools: map, quality, security, uat, ship, market, state, doctor)."
CACHE_FIELDS = {"ttlMs": 0, "cacheScope": "private"}

_MODERN_KEYS = {VERSION_KEY, CAPABILITIES_KEY, CLIENT_INFO_KEY, LOG_LEVEL_KEY}
_LOG_LEVELS = ("debug", "info", "notice", "warning", "error", "critical", "alert", "emergency")
_NAME_FIELDS = {"tools/call": "name", "resources/read": "uri", "prompts/get": "name"}
_BASE64_PREFIX = "=?base64?"
_VISIBLE_HEADER = re.compile(r"[\x20-\x7e\t]+")


def valid_id(value: Any) -> bool:
    return isinstance(value, str) or type(value) is int


def rpc_error(req_id: Any, code: int, message: str, data: Optional[dict] = None) -> Dict[str, Any]:
    error: Dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        error["data"] = data
    frame: Dict[str, Any] = {"jsonrpc": "2.0", "error": error}
    if valid_id(req_id):
        frame["id"] = req_id
    return frame


def unsupported_version(req_id: Any, requested: str) -> Dict[str, Any]:
    return rpc_error(req_id, UNSUPPORTED_VERSION, "Unsupported protocol version", {
        "supported": list(SUPPORTED_PROTOCOLS),
        "requested": requested,
    })


def _modern_http_headers(version: Optional[str], headers: Optional[Message]) -> bool:
    if version is not None:
        return version == MODERN_PROTOCOL
    return headers is not None and ("Mcp-Method" in headers or "Mcp-Name" in headers)


def modern_request(
    method: str, params: dict, root_meta: Any, version_header: Optional[str], headers: Optional[Message],
) -> bool:
    metadata = params.get("_meta", {})
    return (
        _modern_http_headers(version_header, headers)
        or method == "server/discover"
        or not isinstance(metadata, dict)
        or bool(_MODERN_KEYS.intersection(metadata))
        or (isinstance(root_meta, dict) and bool(_MODERN_KEYS.intersection(root_meta)))
    )


def _valid_client_info(info: Any) -> bool:
    return isinstance(info, dict) and all(isinstance(info.get(field), str) for field in ("name", "version"))


def _valid_progress_token(token: Any) -> bool:
    return valid_id(token) or (type(token) is float and math.isfinite(token))


def read_modern_version(metadata: object) -> str:
    """Validate per-request metadata and return the declared protocol version."""
    if not isinstance(metadata, dict):
        raise ValueError("Modern MCP requests require params._meta")
    version = metadata.get(VERSION_KEY)
    if not isinstance(version, str) or not version:
        raise ValueError(f"Metadata requires a nonempty {VERSION_KEY} string")
    if not isinstance(metadata.get(CAPABILITIES_KEY), dict):
        raise ValueError(f"Metadata requires a {CAPABILITIES_KEY} object")
    if CLIENT_INFO_KEY in metadata and not _valid_client_info(metadata[CLIENT_INFO_KEY]):
        raise ValueError(f"Metadata {CLIENT_INFO_KEY} requires name and version strings")
    if LOG_LEVEL_KEY in metadata and metadata[LOG_LEVEL_KEY] not in _LOG_LEVELS:
        raise ValueError(f"Metadata {LOG_LEVEL_KEY} must be a valid logging level")
    if "progressToken" in metadata and not _valid_progress_token(metadata["progressToken"]):
        raise ValueError("Metadata progressToken must be a string or integer")
    return version


def _header_matches(headers: Message, name: str, expected: Any, *, encoded: bool = False) -> bool:
    values = headers.get_all(name, [])
    if len(values) != 1:
        return False
    value = values[0].strip(" \t")
    if not _VISIBLE_HEADER.fullmatch(value):
        return False
    if encoded and value.startswith(_BASE64_PREFIX) and value.endswith("?="):
        try:
            value = base64.b64decode(value[len(_BASE64_PREFIX):-2], validate=True).decode("utf-8")
        except (binascii.Error, UnicodeDecodeError):
            return False
    return value == expected


def modern_header_mismatch(headers: Message, version: str, method: str, params: dict) -> Optional[str]:
    for name, expected in ((VERSION_HEADER, version), ("Mcp-Method", method)):
        if not _header_matches(headers, name, expected):
            return name
    field = _NAME_FIELDS.get(method)
    if field is not None:
        if not _header_matches(headers, "Mcp-Name", params.get(field), encoded=True):
            return "Mcp-Name"
    elif "Mcp-Name" in headers:
        return "Mcp-Name"
    return None


def read_http_version(headers: Message, req_id: Any = None) -> Tuple[Optional[str], Optional[dict]]:
    values = headers.get_all(VERSION_HEADER, [])
    if not values:
        return None, None
    if len(values) != 1:
        return None, rpc_error(req_id, HEADER_MISMATCH, f"Specify exactly one {VERSION_HEADER} header")
    version = values[0].strip(" \t")
    return version, None


def result_frame(req_id: Any, payload: dict, *, modern: bool = False) -> Dict[str, Any]:
    if modern:
        payload = {"resultType": "complete", "_meta": {SERVER_INFO_KEY: SERVER_INFO}, **payload}
    return {"jsonrpc": "2.0", "id": req_id, "result": payload}
