"""Input schemas shared by MCP discovery, CLI construction and tool dispatch."""
from __future__ import annotations

import json
import re
import urllib.parse
from typing import Any, Dict, List

from .result_pages import RESULT_ID_PATTERN


# poll() timeouts are signed 32-bit milliseconds. SQLite LIMIT is a signed integer.
MAX_TIMEOUT_SECONDS = (2**31 - 1) // 1000
SQLITE_MAX_INT = 2**63 - 1

ACTION_REQUIREMENTS = {
    "anvil_uat": {
        "capture_cli": ("command",),
        "capture_http": ("url",),
        "record_check": ("check_id", "evidence_path"),
        "record_fix": ("check_id", "description"),
    },
    "anvil_state": {
        "record_receipt": ("stage",),
        "handoff_save": ("content",),
        "solution_add": ("title", "body"),
        "feedback_add": ("title",),
        "result_read": ("result_id",),
    },
}

# Spell out Python's whitespace set so the same pattern works in JavaScript.
NON_BLANK_PATTERN = (
    r"[^\u0009-\u000D\u001C-\u0020\u0085\u00A0\u1680\u2000-\u200A"
    r"\u2028\u2029\u202F\u205F\u3000]"
)

TOOL_SPECS: List[Dict[str, Any]] = [
    {
        "name": "anvil_map",
        "description": "Generate a PageRank-ordered ~1K-token structural repo-map, import hubs, and active DOX AGENTS.md chain.",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "cwd": {"type": "string", "description": "Repository or directory path."},
                "max_files": {"type": "integer", "minimum": 1, "description": "Maximum ranked files to return after filtering (default 30, CLI --max-files)."},
                "focus": {"type": "string", "description": "Filter by path substring without changing project ranks or links (CLI --focus)."},
            },
        },
    },
    {
        "name": "anvil_quality",
        "description": "Run Boy-Scout diff-ratcheted (or full) code quality gate: LOC, complexity, nesting, params, clones, import cycles, net-new mocks, DOX drift, plus Tier 1 linters.",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "cwd": {"type": "string", "description": "Repository path."},
                "scope": {"type": "string", "enum": ["diff", "full"], "description": "Diff-ratcheted (default) or full scan."},
                "base_ref": {"type": "string", "description": "Optional git base ref for diff comparison."},
            },
        },
    },
    {
        "name": "anvil_security",
        "description": "Run OWASP 2025/ASVS/Agentic static security scan: AST sinks, prefix+entropy secrets, dependency/slopsquatting, MCP/skill poisoning, plus Tier 1 scanners.",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "cwd": {"type": "string", "description": "Repository path."},
                "include_tier1": {"type": "boolean", "description": "Auto-merge installed Tier 1 CLIs like bandit/shellcheck (default true)."},
            },
        },
    },
    {
        "name": "anvil_uat",
        "description": "Capture and verify black-box UAT evidence. Finalize writes the log and receipt. Revalidate checks the same evidence and writes only the receipt.",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "action": {"type": "string", "enum": ["init", "capture_cli", "capture_http", "record_check", "record_fix", "verify_ears", "finalize", "revalidate", "status"]},
                "cwd": {"type": "string"},
                "title": {"type": "string"},
                "journeys": {"type": "array", "description": "Journey names for init.", "items": {"type": "string"}},
                "name": {"type": "string"},
                "command": {"type": "array", "minItems": 1, "items": {"type": "string"}},
                "url": {"type": "string"},
                "method": {"type": "string"},
                "headers": {"type": "object", "additionalProperties": {"type": "string"}, "description": "HTTP request headers."},
                "timeout": {"type": "integer", "minimum": 1, "maximum": MAX_TIMEOUT_SECONDS, "description": "Capture timeout in seconds (CLI 30, HTTP 15)."},
                "body": {"type": "string"},
                "check_id": {"type": "string"},
                "journey": {"type": "string"},
                "outcome": {"type": "string", "enum": ["PASS", "FAIL", "BLOCKED"]},
                "evidence_path": {"type": "string"},
                "summary": {"type": "string"},
                "req_ids": {"type": "array", "description": "Requirement IDs covered by this check.", "items": {"type": "string"}},
                "description": {"type": "string"},
                "spec_path": {"type": "string"},
            },
            "required": ["action"],
        },
    },
    {
        "name": "anvil_ship",
        "description": "Local preflight, review_scope for committed sources, version_sync, changelog and clean_room_smoke. External clearance is separate.",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "action": {"type": "string", "enum": ["preflight", "review_scope", "version_sync", "changelog", "clean_room_smoke"]},
                "export_source": {"type": "boolean", "description": "With review_scope, write a verified ZIP of all committed files to private local state. No upload."},
                "cwd": {"type": "string"},
                "version": {"type": "string", "description": "Set and verify static SemVer declarations with version_sync. Omit for a read-only check."},
                "since": {"type": "string"},
                "smoke_command": {"type": "array", "minItems": 1, "items": {"type": "string"}},
                "require_clean_git": {"type": "boolean", "description": "Require a clean worktree for preflight (default true)."},
                "timeout": {"type": "integer", "minimum": 1, "maximum": MAX_TIMEOUT_SECONDS, "description": "Clean-room timeout in seconds (default 45)."},
            },
            "required": ["action"],
        },
    },
    {
        "name": "anvil_market",
        "description": "Create a product marketing template or run static checks on documented options, version labels, local links, HTML metadata and event names. Confirm behavior, installations, event delivery and benchmarks separately.",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "action": {"type": "string", "enum": ["audit", "init"], "default": "audit"},
                "cwd": {"type": "string"},
                "product_name": {"type": "string"},
            },
        },
    },
    {
        "name": "anvil_state",
        "description": "Adaptive Tiny/Standard/Full classifier, HEAD-pinned receipts, secret-scrubbed context-relay handoffs, FTS5 solutions, feedback queue and full result retrieval.",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "action": {"type": "string", "enum": ["classify", "status", "record_receipt", "handoff_save", "handoff_load", "solution_add", "solution_search", "feedback_add", "feedback_list", "result_read"]},
                "cwd": {"type": "string"},
                "task": {"type": "string"},
                "files": {"type": "array", "description": "Planned files (CLI --files), counted without reading them. Omit to measure Git changes, including new files.", "items": {"type": "string"}},
                "estimated_loc": {"type": "integer", "minimum": 0, "description": "Line estimate (CLI --estimated-loc), including zero. Omit with no file list to count additions and deletions. Check estimate_complete and reasons."},
                "stage": {"type": "string", "description": "Manual receipt stage, such as plan or research. Engine stages are reserved."},
                "status": {"type": "string"},
                "summary": {"type": "string"},
                "payload": {"type": "object"},
                "conversation_id": {"type": "string"},
                "content": {"type": "string"},
                "consume": {"type": "boolean", "description": "Consume a loaded handoff (default true)."},
                "limit": {"type": "integer", "minimum": 1, "maximum": SQLITE_MAX_INT, "description": "Maximum solution matches (default 8) or feedback items (default 25). Continue a feedback page with --before-id on the CLI or before_id in MCP."},
                "before_id": {"type": "integer", "minimum": 1, "maximum": SQLITE_MAX_INT, "description": "List matching feedback with IDs below this exclusive cursor."},
                "result_id": {"type": "string", "pattern": RESULT_ID_PATTERN, "description": "Opaque ID from a compact report. Required for result_read (CLI --result-id)."},
                "offset": {"type": "integer", "minimum": 0, "description": "Byte offset for result_read (default 0, CLI --offset). Continue with next_offset until null."},
                "write_markdown": {"type": "boolean", "description": "Save a solution to Markdown as well as SQLite (default true)."},
                "title": {"type": "string"},
                "tags": {"type": "array", "items": {"type": "string"}},
                "body": {"type": "string"},
                "query": {"type": "string"},
                "source_stage": {"type": "string"},
                "severity": {"type": "string"},
                "evidence": {"type": "string"},
            },
            "required": ["action"],
        },
    },
    {
        "name": "anvil_doctor",
        "description": "Check the running Anvil distribution, its manifests, minimal-PATH CLI, applicable MCP and hook contracts, retained SQLite state, optional CLIs and skill collisions.",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "cwd": {"type": "string"},
            },
        },
    },
]


SCHEMAS = {tool["name"]: tool["inputSchema"] for tool in TOOL_SPECS}
TYPES = {"boolean": bool, "integer": int, "string": str, "array": list, "object": dict}
HEADER_NAME = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+")


def _non_blank_schema(field: dict) -> dict:
    non_blank = {"type": "string", "pattern": NON_BLANK_PATTERN}
    if field["type"] == "array":
        return {"type": "array", "minItems": 1, "prefixItems": [non_blank]}
    return non_blank


for tool, actions in ACTION_REQUIREMENTS.items():
    schema = SCHEMAS[tool]
    schema["allOf"] = [
        {
            "if": {"properties": {"action": {"const": action}}, "required": ["action"]},
            "then": {
                "required": list(keys),
                "properties": {key: _non_blank_schema(schema["properties"][key]) for key in keys},
            },
        }
        for action, keys in actions.items()
    ]


def _check_headers(headers: dict) -> None:
    for key, value in headers.items():
        if not HEADER_NAME.fullmatch(key) or not isinstance(value, str):
            raise ValueError("headers must map HTTP field names to strings")
        if re.search(r"[\x00-\x08\x0a-\x1f\x7f]", value):
            raise ValueError("headers contain a control character")
        try:
            value.encode("latin-1")
        except UnicodeError as exc:
            raise ValueError("headers must use Latin-1 values") from exc


def _check_range(key: str, value: int, field: dict) -> None:
    if "minimum" in field and value < field["minimum"]:
        raise ValueError(f"{key} must be at least {field['minimum']}")
    if "maximum" in field and value > field["maximum"]:
        raise ValueError(f"{key} must be at most {field['maximum']}")


def _check_field(key: str, value: Any, field: dict) -> None:
    kind = field["type"]
    # bool is a subclass of int. A JSON boolean must never become a count.
    if type(value) is not TYPES[kind]:
        raise ValueError(f"{key} must be of type {kind}")
    if "enum" in field and value not in field["enum"]:
        raise ValueError(f"{key} must be one of {', '.join(field['enum'])}")
    if kind == "integer":
        _check_range(key, value, field)
    if kind == "array":
        if len(value) < field.get("minItems", 0):
            raise ValueError(f"{key} must not be empty")
        for item in value:
            _check_field(key + " item", item, field["items"])
    if kind == "string":
        if "\x00" in value:
            raise ValueError(f"{key} contains a null character")
        if "pattern" in field and not re.fullmatch(field["pattern"], value):
            raise ValueError(f"{key} must match {field['pattern']}")


def _check_http(inputs: dict) -> None:
    _check_headers(inputs.get("headers", {}))
    if not HEADER_NAME.fullmatch(inputs.get("method", "GET")):
        raise ValueError("method must be an HTTP token")
    if inputs["action"] != "capture_http":
        return
    try:
        parsed = urllib.parse.urlsplit(inputs.get("url", ""))
        valid = parsed.scheme in ("http", "https") and parsed.hostname and parsed.port != 0
    except ValueError:
        valid = False
    if not valid:
        raise ValueError("url must be a valid http:// or https:// URL")


def _normalize(key: str, value: Any, field: dict) -> Any:
    if key == "outcome" and isinstance(value, str):
        return value.strip().upper()
    # JSON Schema treats whole values like 3.0 as integers.
    if field["type"] == "integer" and isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def validate_action_inputs(tool: str, args: dict) -> None:
    """Check the action's required fields, including for direct engine calls."""
    action = args.get("action")
    if not isinstance(action, str):
        return
    keys = ACTION_REQUIREMENTS.get(tool, {}).get(action, ())
    for key in keys:
        if key not in args:
            raise ValueError(f"Missing required argument: {key}")
        field = SCHEMAS[tool]["properties"][key]
        value = args[key]
        _check_field(key, value, field)
        text = value[0] if field["type"] == "array" else value
        if not re.search(NON_BLANK_PATTERN, text):
            label = f"First {key} argument" if field["type"] == "array" else key
            raise ValueError(f"{label} must not be blank")


def validate_inputs(name: str, arguments: Any) -> Dict[str, Any]:
    """Validate the schema subset used here before invoking any engine."""
    if not isinstance(arguments, dict):
        raise ValueError("Tool arguments must be an object")
    schema = SCHEMAS[name]
    fields = schema["properties"]
    inputs = arguments.copy()
    for key in schema.get("required", []):
        if key not in inputs:
            raise ValueError(f"Missing required argument: {key}")
    for key, field in fields.items():
        if "default" in field:
            inputs.setdefault(key, field["default"])
    for key, value in inputs.items():
        if key not in fields:
            raise ValueError(f"Unknown argument for {name}: {key}")
        inputs[key] = _normalize(key, value, fields[key])
        _check_field(key, inputs[key], fields[key])
    validate_action_inputs(name, inputs)
    if name == "anvil_uat":
        _check_http(inputs)
    try:
        json.dumps(inputs, allow_nan=False, ensure_ascii=False).encode("utf-8")
    except (ValueError, RecursionError) as exc:
        raise ValueError("Arguments must be finite, UTF-8 JSON values") from exc
    return inputs
