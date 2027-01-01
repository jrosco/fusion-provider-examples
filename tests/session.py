"""PS-05: Session transport conformance tests for the Python file provider.

Exercises the v2-serve transport: missing → create → no-op → drift → update
→ destroy → destroy again. Compares decoded replies, errors, and filesystem
effects. Tests both argv and session transports through the same dispatcher.
"""
import json
import os
import subprocess as sp
import sys
import tempfile
from pathlib import Path

PROVIDER = Path(__file__).resolve().parent.parent / "providers" / "python" / "file.py"


def start_session(root: Path) -> sp.Popen:
    env = os.environ.copy()
    env["CLOUD"] = str(root)
    return sp.Popen(
        ["python3", str(PROVIDER), "v2", "serve"],
        stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.PIPE,
        text=True, bufsize=1, env=env,
    )


def send(proc: sp.Popen, rid: str, op: str, *args: str) -> dict:
    proc.stdin.write(json.dumps({"request_id": rid, "op": op, "args": list(args)}) + "\n")
    proc.stdin.flush()
    return json.loads(proc.stdout.readline())


def send_argv(root: Path, *args: str, env_extra: dict | None = None) -> dict:
    env = os.environ.copy()
    env["CLOUD"] = str(root)
    if env_extra:
        env.update(env_extra)
    r = sp.run(
        ["python3", str(PROVIDER), *args],
        capture_output=True, text=True, timeout=10, env=env,
    )
    return json.loads(r.stdout)


def encode_config(name: str, content: str = "", version: int = 1) -> str:
    return json.dumps({"File": {"name": name, "content": content, "version": version}})


# ── PS-05: Full lifecycle through session transport ──

def test_metadata_capabilities():
    r = send_argv(Path(tempfile.mkdtemp()), "metadata", '{"protocols":[2]}')
    assert r["ok"]
    caps = r["capabilities"]
    for required in ["read", "plan", "apply", "destroy"]:
        assert required in caps, f"missing {required}"
    assert "session-v1" in caps, "missing session-v1"
    assert "import" in caps
    assert "schema" in caps


def test_create():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        proc = start_session(root)
        cfg = encode_config("hello", "world", 1)

        # Plan → create (doesn't exist yet)
        r1 = send(proc, "1", "plan", cfg)
        assert r1["response"]["ok"]
        assert r1["response"]["action"] == "create"

        # Apply
        r2 = send(proc, "2", "apply", cfg)
        assert r2["response"]["ok"]

        # Read → exists
        r3 = send(proc, "3", "read", cfg)
        assert r3["response"]["ok"]
        assert r3["response"]["exists"]

        # Verify on disk
        stored = json.loads((root / "object-hello").read_text())
        assert stored["name"] == "hello"

        proc.stdin.close()
        proc.wait(timeout=5)


def test_noop():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        proc = start_session(root)
        cfg = encode_config("static", "unchanged", 1)

        send(proc, "1", "apply", cfg)
        r2 = send(proc, "2", "plan", cfg, json.dumps(json.loads(cfg)))
        assert r2["response"]["ok"]
        assert r2["response"]["action"] == "noop"

        proc.stdin.close()
        proc.wait(timeout=5)


def test_drift_detection():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        proc = start_session(root)
        cfg1 = encode_config("drifter", "v1", 1)
        cfg2 = encode_config("drifter", "v2", 2)
        obs1 = json.dumps({"File": {"name": "drifter", "content": "v1", "version": 1}})

        send(proc, "1", "apply", cfg1)

        # Plan with observed that differs from desired → update
        r2 = send(proc, "2", "plan", cfg2, obs1)
        assert r2["response"]["ok"]
        assert r2["response"]["action"] == "update"

        proc.stdin.close()
        proc.wait(timeout=5)


def test_update():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        proc = start_session(root)
        cfg1 = encode_config("updater", "old", 1)
        cfg2 = encode_config("updater", "new", 2)
        obs1 = json.dumps({"File": {"name": "updater", "content": "old", "version": 1}})

        send(proc, "1", "apply", cfg1)

        # Apply with observed → update
        r2 = send(proc, "2", "apply", cfg2, obs1)
        assert r2["response"]["ok"]

        # Read → updated content
        r3 = send(proc, "3", "read", cfg2)
        assert r3["response"]["exists"]
        stored = json.loads((root / "object-updater").read_text())
        assert stored["content"] == "new"
        assert stored["version"] == 2

        proc.stdin.close()
        proc.wait(timeout=5)


def test_replace():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        proc = start_session(root)
        cfg_old = encode_config("alpha", "", 1)
        cfg_new = encode_config("beta", "replaced", 2)
        obs_old = json.dumps({"File": {"name": "alpha", "content": "", "version": 1}})

        send(proc, "1", "apply", cfg_old)

        # Different name with observed → replace
        r2 = send(proc, "2", "plan", cfg_new, obs_old)
        assert r2["response"]["ok"]
        assert r2["response"]["action"] == "replace"

        proc.stdin.close()
        proc.wait(timeout=5)


def test_destroy():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        proc = start_session(root)
        cfg = encode_config("doomed", "delete-me", 1)

        send(proc, "1", "apply", cfg)
        assert (root / "object-doomed").exists()

        r2 = send(proc, "2", "destroy", cfg)
        assert r2["response"]["ok"]
        assert not (root / "object-doomed").exists()

        proc.stdin.close()
        proc.wait(timeout=5)


def test_destroy_twice_idempotent():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        proc = start_session(root)
        cfg = encode_config("idemp", "gone", 1)

        send(proc, "1", "apply", cfg)
        send(proc, "2", "destroy", cfg)
        r3 = send(proc, "3", "destroy", cfg)
        assert r3["response"]["ok"]  # Destroying what's already gone is ok

        proc.stdin.close()
        proc.wait(timeout=5)


def test_import():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        proc = start_session(root)

        # Create a file manually (simulating pre-existing cloud resource)
        name = "existing-item"
        cfg_on_disk = json.dumps({"File": {"name": name, "content": "pre-existing", "version": 1}})
        (root / f"object-{name}").parent.mkdir(parents=True, exist_ok=True)
        (root / f"object-{name}").write_text(cfg_on_disk)

        import_arg = json.dumps({"id": name})
        r1 = send(proc, "1", "import", import_arg)
        assert r1["response"]["ok"]
        assert r1["response"]["exists"]
        assert r1["response"]["id"] == name

        proc.stdin.close()
        proc.wait(timeout=5)


def test_schema():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        proc = start_session(root)

        r1 = send(proc, "1", "schema")
        assert r1["response"]["ok"]
        assert "schema" in r1["response"]
        schema = r1["response"]["schema"]
        assert "File" in schema.get("properties", {})

        proc.stdin.close()
        proc.wait(timeout=5)


def test_argv_equivalent():
    """One-shot argv produces same results as session transport."""
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        cfg = encode_config("argv-test", "hello", 1)

        # Create via argv
        r1 = send_argv(root, "v2", "apply", cfg)
        assert r1["ok"]

        # Read via session — should find it
        proc = start_session(root)
        r2 = send(proc, "1", "read", cfg)
        assert r2["response"]["exists"]
        proc.stdin.close()
        proc.wait(timeout=5)


def test_ab_equivalence():
    """A→B→A: session and argv produce identical filesystem effects."""
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        cfg = encode_config("ab", "state-a", 1)

        # Session: apply
        proc = start_session(root)
        send(proc, "1", "apply", cfg)
        proc.stdin.close()
        proc.wait(timeout=5)

        state1 = (root / "object-ab").read_text()

        # Destroy via argv
        send_argv(root, "v2", "destroy", cfg)
        assert not (root / "object-ab").exists()

        # Re-apply via session
        proc2 = start_session(root)
        send(proc2, "1", "apply", cfg)
        proc2.stdin.close()
        proc2.wait(timeout=5)

        state2 = (root / "object-ab").read_text()
        assert state1 == state2, "A→B→A: state should be identical"


def test_refusal_then_success():
    """A valid refusal does not kill the session."""
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        proc = start_session(root)

        # Read with missing arg → InvalidRequest
        r1 = send(proc, "1", "read")
        assert not r1["response"]["ok"]
        assert r1["response"]["error"]["code"] == "InvalidRequest"

        # Valid request still works
        cfg = encode_config("recover", "ok", 1)
        r2 = send(proc, "2", "apply", cfg)
        assert r2["response"]["ok"]

        proc.stdin.close()
        proc.wait(timeout=5)


def test_fresh_vs_warm_equivalence():
    """Two separate session processes produce identical results."""
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        cfg = encode_config("fresh", "data", 1)

        # Fresh process
        p1 = start_session(root)
        send(p1, "1", "apply", cfg)
        p1.stdin.close()
        p1.wait(timeout=5)
        s1 = (root / "object-fresh").read_text()

        # Delete
        (root / "object-fresh").unlink()

        # Warm process (after previous work)
        p2 = start_session(root)
        # Do some unrelated work first
        send(p2, "1", "read", encode_config("other", "", 1))
        send(p2, "2", "apply", cfg)
        p2.stdin.close()
        p2.wait(timeout=5)
        s2 = (root / "object-fresh").read_text()

        assert s1 == s2, "fresh vs warm: identical output"


def test_identically_seeded_directories():
    """Two directories with identical starting state, same sequence,
    produce byte-identical results. Plan requirement: 'Run equivalent
    sequences in separate, identically seeded directories.'"""
    import shutil

    with tempfile.TemporaryDirectory() as td:
        root_a = Path(td) / "a"
        root_b = Path(td) / "b"
        root_a.mkdir()
        root_b.mkdir()

        # Seed both directories identically
        seed = encode_config("seed", "initial-state", 1)
        (root_a / "object-seed").parent.mkdir(parents=True, exist_ok=True)
        (root_a / "object-seed").write_text(json.dumps(json.loads(seed)))
        shutil.copytree(str(root_a), str(root_b), dirs_exist_ok=True)

        cfg1 = encode_config("seed", "updated", 2)
        cfg2 = encode_config("new-resource", "created", 1)

        for label, root in [("a", root_a), ("b", root_b)]:
            proc = start_session(root)

            # Read existing
            r1 = send(proc, "1", "read", seed)
            assert r1["response"]["exists"], f"{label}: seed should exist"

            # Plan: drift detected
            r2 = send(proc, "2", "plan", cfg1, seed)
            assert r2["response"]["action"] == "update", f"{label}: drift → update"

            # Apply update
            r3 = send(proc, "3", "apply", cfg1, seed)
            assert r3["response"]["ok"], f"{label}: update ok"

            # Plan: no-op
            obs = json.dumps(json.loads(cfg1))
            r4 = send(proc, "4", "plan", cfg1, obs)
            assert r4["response"]["action"] == "noop", f"{label}: no-op"

            # Create new resource
            r5 = send(proc, "5", "plan", cfg2)
            assert r5["response"]["action"] == "create", f"{label}: create"
            r6 = send(proc, "6", "apply", cfg2)
            assert r6["response"]["ok"], f"{label}: apply new"

            # Destroy both
            r7 = send(proc, "7", "destroy", cfg1)
            assert r7["response"]["ok"], f"{label}: destroy seed"
            r8 = send(proc, "8", "destroy", cfg2)
            assert r8["response"]["ok"], f"{label}: destroy new"

            # Destroy again (idempotent)
            r9 = send(proc, "9", "destroy", cfg1)
            assert r9["response"]["ok"], f"{label}: destroy idempotent"
            r10 = send(proc, "10", "destroy", cfg2)
            assert r10["response"]["ok"], f"{label}: destroy idempotent"

            proc.stdin.close()
            proc.wait(timeout=5)

        # Both directories should be empty now (both destroyed ×2)
        remaining_a = list(root_a.glob("object-*"))
        remaining_b = list(root_b.glob("object-*"))
        assert not remaining_a, f"dir A not empty: {remaining_a}"
        assert not remaining_b, f"dir B not empty: {remaining_b}"


# ── Runner ──

def run_all():
    total = failed = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_"):
            total += 1
            try:
                fn()
                print(f"  PASS {name}")
            except Exception as e:
                failed += 1
                print(f"  FAIL {name}: {e}")
    print(f"\n{total - failed}/{total} passed")
    return failed


if __name__ == "__main__":
    sys.exit(run_all())
