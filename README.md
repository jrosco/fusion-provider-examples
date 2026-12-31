# Fusion provider examples

The reference resource is `example/file`. One Python provider accepts the same declaration from Python, TypeScript, Go or Blood. [Wire contract](https://github.com/jrosco/fusion/blob/main/PROTOCOL.md) · [Payload schema](schemas/file.schema.json).

## Five minutes with a local file

Start in the `fusion-provider-examples` checkout. Use Linux or Ubuntu WSL,
Python 3 and a Fusion build with `config validate`, `plugin test` and
`plugin schema`. No cloud account or Blood toolchain is needed with a built CLI.
Read the [Python provider](providers/python/file.py) and [config](configs/python/config.py)
first. Executables are trusted code, not sandboxed by Fusion.

## 1. Talk to a provider

Run these blocks in the **same Bash shell**. Use a separate shell so changing HOME
does not affect your normal plugin registry. Use a brand-new directory: the
provider owns `hello.txt` in `FUSION_DEMO_DIR` and destroy removes that file.

```bash
set -eu
repo="$PWD"
provider="$repo/providers/python/file.py"
config="$repo/configs/python/config.py"
work=$(mktemp -d)
export HOME="$work" FUSION_DEMO_DIR="$work"
cd "$work"
echo "Disposable demo: $work"
body='{"File":{"name":"hello.txt","content":"hello from Fusion"}}'
"$provider" metadata '{"protocols":[2]}'
"$provider" v2 schema
"$provider" v2 read "$body"
"$provider" v2 plan "$body"
```

Only `metadata` omits `v2`. Each call prints one JSON object. Expect the
capabilities, a payload schema, `"exists":false` and `"action":"create"`.
None of those calls writes a resource. The quoted body is one argument, not
stdin. Do not send the stack or the outer string's JSON escapes.

## 2. Let Fusion make those calls

```bash
"$config"
fusion config validate "$config"
fusion plugin test "$provider"
fusion plugin install example/file "$provider"
fusion plugin schema example/file
fusion plan dev "$config" --json
fusion apply dev "$config" --auto-apply
cat hello.txt; echo
fusion show dev
fusion plan dev "$config" --json
```

The config prints a stack array. Its `provider` must match the installed name.
`config` is a string inside that array. The first plan proposes creation;
the second has an empty `operations` array. `--auto-apply` skips confirmation
only for this disposable demonstration. Omit it for interactive review.

## 3. Repair drift and remove the example

```bash
printf 'changed outside Fusion' > hello.txt
fusion plan dev "$config"
fusion apply dev "$config" --auto-apply
test "$(cat hello.txt)" = 'hello from Fusion'
fusion destroy dev --auto-apply
test ! -e hello.txt
echo "Done. Remove the disposable directory printed above when finished."
```

Close the disposable shell to restore your normal HOME. If you see a bad
interpreter error, use LF line endings and make the scripts executable.

## Other configuration languages

Run these from the repository root, not the temporary demo directory. Substitute
the absolute path to the chosen executable for `config` in step 1. Each emits
one `dev` stack with `file:hello.txt`. Blood also emits the default options.

| Language | Build / run | Source |
|---|---|---|
| Python 3 | `./configs/python/config.py` | [Python](configs/python/config.py) |
| TypeScript (Node 24+) | `./configs/typescript/config.ts` | [TypeScript](configs/typescript/config.ts) |
| Go 1.20+ | `go build -o ./go-config configs/go/main.go` | [Go](configs/go/main.go) |
| Blood 0.0.25 | `(cd configs/blood && blood build config.main -o ../../blood-config)` | [Blood](configs/blood/main.blood) |

The provider accepts only the literal filename `hello.txt` and UTF-8 text.
This is a single-user learning example, not a general filesystem provider.
Do not use a shared directory or sensitive text: data travels in argv and state.
The optional schema describes the **decoded** payload. The provider validates
it independently, including when no schema tool is installed.

## Offline checks

Use Python 3 with `jsonschema` 4.x and a compatible CLI:

```bash
FUSION_BIN=/absolute/path/to/fusion python3 tests/offline.py
```

Tests use temporary homes, file state and a private demo folder. They check
malformed calls, negotiation, discovery, validation, creation, no-op, drift
repair and deletion. No cloud providers are installed or contacted.
