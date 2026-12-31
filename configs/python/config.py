#!/usr/bin/env python3
import json

payload = {"File": {"name": "hello.txt", "content": "hello from Fusion"}}
resource = {"id": "file:hello.txt", "provider": "example/file",
            "config": json.dumps(payload, separators=(",", ":"))}
print(json.dumps([{"name": "dev", "resources": [resource]}]))
