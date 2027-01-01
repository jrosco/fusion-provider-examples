# fusion-provider-examples

Multi-language examples of [Fusion](https://github.com/jrosco/fusion) plugins and configs.
Each plugin speaks [provider protocol v2](https://github.com/jrosco/fusion/blob/main/PROTOCOL.md);
each config emits JSON the engine can consume. **Any language works — the contract is JSON over stdio.**

## Structure

```
fusion-provider-examples/
├── workspace.blood           ← workspace root (Blood builds)
├── python-s3/                ← Python S3 plugin
│   ├── s3-provider.py        #   protocol v2 binary (registered with fusion)
│   ├── config.py             #   Python config (alternative — no Blood)
│   └── model/                #   typed Bucket schema (Blood package)
│       ├── package.blood
│       └── model.blood
└── py-bucket/                ← Blood config → Python plugin
    ├── package.blood
    └── config.blood
```

```
  py-bucket/config.blood          python-s3/model/model.blood
         │ imports                         │
         ▼                                ▼
    s3.Resource.Bucket  ◀──typed──  enum Bucket { name, reg, ... }
         │
         │ fusion.resource(id, "aws/python-s3", bucket, Options)
         ▼
  fusion plan py-dev  ──routes──▶  python-s3/s3-provider.py
                                        │
                                        ▼ v2 read/plan/apply/destroy
                                   AWS S3 (SigV4 REST)
```

## python-s3 — Python S3 plugin

Bundled with a typed Blood schema so configs get compile-time safety.

**Install:**
```bash
fusion plugin install aws/python-s3 "$(pwd)/python-s3/s3-provider.py"
```

**Handshake test:**
```bash
python3 python-s3/s3-provider.py metadata '{"protocols":[2]}'
# → {"protocol":2,"ok":true,"capabilities":["read","plan","apply","destroy"]}
```

**Plug-and-play: the plugin owns its schema.** Any Blood config can import it:

```blood
// package.blood
Dep { name: "s3", source: .Path { path: "../python-s3/model" }, caps: [] }
```

The config writes `s3.Resource.Bucket { ... }` with full type checking.
The engine never sees the schema — it routes on `provider` alone.

**Python config (alternative):** `config.py` emits the same JSON without Blood:

```bash
python3 python-s3/config.py | python3 -m json.tool
fusion plan py-dev ./python-s3/config.py
```

## py-bucket — Blood config

Imports the schema from the plugin, uses the fusion core SDK.

```bash
cd py-bucket
blood pkg lock                        # resolves workspace + git deps
blood build config.main -o ./config   # compiles to binary
fusion plan py-dev ./config           # routes to aws/python-s3
fusion apply py-dev ./config --auto-apply --auto-import
```

```blood
fn stack(name: str, reg: str) -> Vec<fusion.Resource> {
    let b = s3.Resource.Bucket { name: "${name}-py-bucket", reg: reg.clone(), ... }
    [fusion.resource(s3.id(b), "aws/python-s3", b, fusion.Options {})]
}
pub fn main() -> u8 needs { std.sys.Stdio } {
    fusion.run([fusion.stack("py-dev", stack("joelcumberland", "ap-southeast-2"))])
}
```

Dependencies:
- `fusion` — core SDK from `jrosco/fusion` (`resource`, `stack`, `run`)
- `s3` — typed schema from the plugin's `model/` package

## providers/python/file.py — Reference file provider (v2 + session-v1)

A stateless provider managing local file resources. The reference implementation
for the [provider sessions plan](https://github.com/jrosco/fusion/blob/main/planned/provider-sessions.md).
Shares dispatch between one-shot argv and session (v2 serve) transports.

**Install:**
```bash
fusion plugin install file "$(pwd)/providers/python/file.py"
```

**One-shot:**
```bash
python3 providers/python/file.py metadata '{"protocols":[2]}'
# → {"protocol":2,"ok":true,"capabilities":["read","plan","apply","destroy","import","schema","session-v1"]}

python3 providers/python/file.py v2 read '{"File":{"name":"demo"}}'
# → {"protocol":2,"ok":true,"exists":false}

python3 providers/python/file.py v2 apply '{"File":{"name":"demo","content":"hello"}}'
# → {"protocol":2,"ok":true,"outputs":[]}
```

**Session transport (advertises session-v1):**
```bash
# Start session
python3 providers/python/file.py v2 serve

# Write requests line by line (stdin), read responses (stdout):
{"request_id":"1","op":"plan","args":["{\"File\":{\"name\":\"demo\",\"content\":\"hello\"}}"]}
{"request_id":"1","response":{"protocol":2,"ok":true,"action":"create"}}
```

**Design (provider driver rules from the plan):**
1. Parse and validate before side effects. Separate decoding from execution errors.
2. `InvalidRequest` refusal on unknown op or wrong arity. Keep serving.
3. Malformed frame → terminate non-zero. No invented reply IDs.
4. Route both transports through one dispatcher.
5. Never rely on earlier request results across sessions.
6. Clean EOF between frames → exit 0.

**Tests:**
```bash
python3 tests/session.py
# 14 tests: create → no-op → drift → update → replace → destroy ×2
# Plus: import, schema, A/B/A equivalence, refusal-then-success,
# fresh-vs-warm equivalence, argv↔session equivalence
```

## Protocol v2 (for plugin authors)

Metadata has no prefix; data ops use `v2`:

| Operation | Args (after exe) | Returns |
|-----------|------------------|---------|
| `metadata` | `metadata '{"protocols":[2]}'` | `{"protocol":2,"ok":true,"capabilities":[...]}` |
| `v2 read` | `v2 read '{"Bucket":{...}}'` | `{"protocol":2,"ok":true,"exists":true/false,...}` |
| `v2 plan` | `v2 plan '{"Bucket":{...}}' ['{...}']` | `{"protocol":2,"ok":true,"action":"create"/"update"/"noop"}` |
| `v2 apply` | `v2 apply '{"Bucket":{...}}' ['{...}']` | `{"protocol":2,"ok":true,"outputs":[...]}` |
| `v2 destroy` | `v2 destroy '{"Bucket":{...}}'` | `{"protocol":2,"ok":true}` |

Config is a double-encoded JSON string: `"{\"Bucket\":{...}}"`. Errors use
`ok: false`. Unhandled exceptions exit non-zero → engine retains recovery lock.

## AWS credentials

```bash
export AWS_ACCESS_KEY_ID=...
export AWS_SECRET_ACCESS_KEY=...
export AWS_REGION=ap-southeast-2    # fallback
```
