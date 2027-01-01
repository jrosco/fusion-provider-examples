#!/usr/bin/env python3
"""fusion file provider (Python) — protocol v2 with optional session-v1 transport.

A stateless provider that manages local file resources. Each resource is a JSON
object stored at $CLOUD/object-<name>. Useful as a reference implementation and
for integration testing without cloud credentials.

Register:
    fusion plugin install file /path/to/file-provider.py

One-shot CLI:
    file-provider.py metadata '{"protocols":[2]}'
    file-provider.py v2 read     '{"File":{"name":"demo"}}'
    file-provider.py v2 plan     '{"File":{"name":"demo","content":"hi"}}' ['{"File":...}']
    file-provider.py v2 apply    '{"File":{"name":"demo","content":"hi"}}' ['{"File":...}']
    file-provider.py v2 destroy  '{"File":{"name":"demo"}}'
    file-provider.py v2 import   '{"id":"remote-42"}'

Session transport (advertise session-v1 in metadata capabilities):
    file-provider.py v2 serve
    Reads JSON-lines from stdin, writes JSON-lines to stdout.
"""

import json
import os
import sys
from pathlib import Path

# ── Resource storage ──

ROOT = Path(os.environ.get("CLOUD", os.environ.get("HOME", ".")))


def _path(name: str) -> Path:
    return ROOT / f"object-{name}"


# ── Config parsing ──

def parse_config(raw: str) -> dict:
    """Decode the double-encoded resource config."""
    outer = json.loads(raw)
    kind, body = next(iter(outer.items()))
    if kind != "File":
        raise ValueError(f"expected File resource, got {kind}")
    if not isinstance(body, dict) or "name" not in body:
        raise ValueError("missing required field: name")
    return body


# ── Protocol helpers ──

def ok_response(**kwargs) -> dict:
    return {"protocol": 2, "ok": True, **kwargs}


def error_response(code: str, message: str, retryable: bool = False) -> dict:
    return {
        "protocol": 2,
        "ok": False,
        "error": {"code": code, "message": message, "retryable": retryable},
    }


# ── Resource handlers (shared between argv and session dispatchers) ──

def handle_metadata(_args: list) -> dict:
    return ok_response(
        capabilities=[
            "read", "plan", "apply", "destroy", "import", "schema", "session-v1"
        ]
    )


def handle_schema(_args: list) -> dict:
    return ok_response(schema={
        "type": "object",
        "properties": {
            "File": {
                "type": "object",
                "required": ["name"],
                "properties": {
                    "name": {"type": "string", "description": "Unique resource identifier"},
                    "content": {"type": "string", "description": "File contents"},
                    "version": {"type": "integer", "description": "Config version for drift detection"},
                },
            }
        },
    })


def handle_read(raw_config: str) -> dict:
    cfg = parse_config(raw_config)
    name = cfg["name"]
    path = _path(name)
    if path.exists():
        return ok_response(exists=True, config=path.read_text(), outputs=[])
    return ok_response(exists=False, outputs=[])


def handle_plan(desired_raw: str, observed_raw: str | None) -> dict:
    cfg = parse_config(desired_raw)
    name = cfg["name"]
    path = _path(name)

    # If observed has a different name → replace
    if observed_raw is not None:
        observed = parse_config(observed_raw)
        if cfg["name"] != observed.get("name", ""):
            return ok_response(action="replace")

    if not path.exists():
        return ok_response(action="create")

    if observed_raw is None:
        return ok_response(action="noop" if path.exists() else "create")

    observed = parse_config(observed_raw)

    # Config drift → update
    if cfg != observed:
        return ok_response(action="update")

    return ok_response(action="noop")


def handle_apply(desired_raw: str, observed_raw: str | None) -> dict:
    cfg = parse_config(desired_raw)
    name = cfg["name"]
    path = _path(name)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cfg))
    return ok_response(outputs=[])


def handle_destroy(raw_config: str) -> dict:
    cfg = parse_config(raw_config)
    name = cfg["name"]
    path = _path(name)
    path.unlink(missing_ok=True)
    return ok_response(outputs=[])


def handle_import(raw_config: str) -> dict:
    import_req = json.loads(raw_config)
    remote_id = import_req.get("id", "")
    path = _path(remote_id)
    if path.exists():
        return ok_response(exists=True, id=remote_id, config=path.read_text(), outputs=[])
    return ok_response(exists=False)


# ── One-shot argv dispatcher ──

def dispatch_argv(args: list[str]) -> dict:
    if not args:
        return error_response("InvalidRequest", "expected operation")

    first = args[0]
    if first == "metadata":
        return handle_metadata(args[1:])

    if first == "v2" and len(args) >= 2:
        op = args[1]
        rest = args[2:]
    else:
        return error_response("InvalidRequest", f"expected v2 <op> or metadata, got {first}")

    return _dispatch_op(op, rest)


# ── Session (v2 serve) dispatcher ──

def dispatch_op(op: str, fn_args: list[str]) -> dict:
    """Route one operation to the correct handler. Shared by both transports."""
    return _dispatch_op(op, fn_args)


def _dispatch_op(op: str, rest: list[str]) -> dict:
    try:
        if op == "read":
            if len(rest) != 1:
                return error_response("InvalidRequest", "read takes 1 arg")
            return handle_read(rest[0])

        elif op == "plan":
            if len(rest) not in (1, 2):
                return error_response("InvalidRequest", "plan takes 1-2 args")
            observed = rest[1] if len(rest) > 1 else None
            return handle_plan(rest[0], observed)

        elif op == "apply":
            if len(rest) not in (1, 2):
                return error_response("InvalidRequest", "apply takes 1-2 args")
            observed = rest[1] if len(rest) > 1 else None
            return handle_apply(rest[0], observed)

        elif op == "destroy":
            if len(rest) != 1:
                return error_response("InvalidRequest", "destroy takes 1 arg")
            return handle_destroy(rest[0])

        elif op == "import":
            if len(rest) != 1:
                return error_response("InvalidRequest", "import takes 1 arg")
            return handle_import(rest[0])

        elif op == "schema":
            if len(rest) != 0:
                return error_response("InvalidRequest", "schema takes no args")
            return handle_schema(rest)

        else:
            return error_response("InvalidRequest", f"unknown op: {op}")

    except (json.JSONDecodeError, ValueError) as e:
        return error_response("InvalidRequest", f"bad config: {e}")


# ── Session transport (v2 serve) ──

def serve_session():
    """Read JSON-lines from stdin, write JSON-lines to stdout. One request per line."""
    for line in sys.stdin:
        line = line.rstrip("\n")
        if "\n" in line:
            sys.exit(1)  # Malformed — embedded newline
        try:
            frame = json.loads(line)
        except json.JSONDecodeError:
            sys.exit(1)  # Malformed JSON — terminate

        rid = frame.get("request_id", "")
        op = frame.get("op", "")
        args = frame.get("args", [])

        if not rid or not op:
            sys.exit(1)

        # Validate arity before dispatch (provider driver rule 1)
        valid_ops = {"read", "plan", "apply", "destroy", "import", "schema"}
        if op not in valid_ops:
            print(json.dumps({
                "request_id": rid,
                "response": error_response("InvalidRequest", f"unknown op: {op}"),
            }), flush=True)
            continue

        if op == "metadata":
            print(json.dumps({
                "request_id": rid,
                "response": error_response("InvalidRequest", "metadata not available in session"),
            }), flush=True)
            continue

        response = _dispatch_op(op, args)
        print(json.dumps({
            "request_id": rid,
            "response": response,
        }), flush=True)


# ── Entry point ──

def main():
    args = sys.argv[1:]

    # Session transport
    if args[-2:] == ["v2", "serve"]:
        serve_session()
        return

    # One-shot argv
    try:
        result = dispatch_argv(args)
        print(json.dumps(result), flush=True)
    except Exception:
        sys.stderr.write(f"provider crash\n")
        sys.exit(1)
    sys.exit(0)


if __name__ == "__main__":
    main()
