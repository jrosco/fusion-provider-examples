#!/usr/bin/env python3
"""One local text file in an explicitly chosen, private demo directory."""
import json
import os
from pathlib import Path
import sys
import tempfile


def reply(**fields):
    print(json.dumps({"protocol": 2, "ok": True, **fields}))
    raise SystemExit(0)


def reject(code, message):
    reply(ok=False, error=dict(code=code, message=message, retryable=False))


def decode(text):
    obj = json.loads(text)
    if not isinstance(obj, dict) or set(obj) != {'File'}:
        raise ValueError
    item = obj['File']
    if not isinstance(item, dict) or set(item) != {'name', 'content'}:
        raise ValueError
    if item['name'] != 'hello.txt' or not isinstance(item['content'], str):
        raise ValueError
    return item['content']


def main(args):
    if len(args) == 2 and args[0] == 'metadata':
        offer = json.loads(args[1])
        if not isinstance(offer, dict) or not isinstance(offer.get('protocols'), list):
            raise ValueError
        if 2 not in offer['protocols']:
            reject('UnsupportedProtocol', 'expected protocol 2')
        reply(capabilities=['read', 'plan', 'apply', 'destroy', 'schema'])
    if args == ['v2', 'schema']:
        file = Path(__file__).resolve().parents[2]/'schemas/file.schema.json'
        reply(schema=json.loads(file.read_text()))
    if len(args) not in (3, 4) or args[0] != 'v2':
        raise ValueError
    op = args[1]
    if op not in ('read', 'plan', 'apply', 'destroy'):
        raise ValueError
    if len(args) == 4 and op not in ('plan', 'apply'):
        raise ValueError
    content = decode(args[2])
    observed = decode(args[3]) if len(args) == 4 else None
    if op == 'plan':
        reply(action='create' if observed is None else 'noop' if observed == content else 'update')

    root = Path(os.environ.get('FUSION_DEMO_DIR', ''))
    if not root.is_absolute() or not root.is_dir() or root.is_symlink() or root == Path('/'):
        reject('InvalidDirectory', 'set FUSION_DEMO_DIR to a private absolute scratch directory')
    path = root/'hello.txt'
    if path.is_symlink() or (path.exists() and not path.is_file()):
        reject('InvalidFile', 'expected a regular file')
    outputs = [{'name': 'name', 'value': path.name}]
    if op == 'read':
        try:
            actual = path.read_bytes().decode('utf-8')
        except FileNotFoundError:
            reply(exists=False)
        body = {'File': {'name': path.name, 'content': actual}}
        reply(exists=True, config=json.dumps(body, separators=(',', ':')), outputs=outputs)
    if op == 'destroy':
        path.unlink(missing_ok=True)
        reply()
    # Atomic publication. A competing create must never overwrite another file.
    if observed is None and path.exists():
        if path.read_bytes() == content.encode():
            reply(outputs=outputs)
        reject('AlreadyExists', 'file already exists')
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        staged = Path(tmp)/'staged'
        staged.write_bytes(content.encode())
        if observed is None:
            os.link(staged, path)
        else:
            os.replace(staged, path)
    reply(outputs=outputs)


if __name__ == '__main__':
    try:
        main(sys.argv[1:])
    except ValueError:
        reject('InvalidRequest', 'expected a valid v2 file request or metadata offer')
    except OSError:
        # The write outcome may be uncertain. Do not claim a definite refusal.
        print('local file operation failed', file=sys.stderr)
        sys.exit(1)
