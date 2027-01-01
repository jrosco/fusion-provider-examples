#!/usr/bin/env python3
"""fusion S3 provider (Python) — protocol v2

Register:
    fusion plugin install aws/python-s3 /path/to/s3-provider.py

CLI (called by the engine):
    s3-provider.py metadata '{"protocols":[2]}'
    s3-provider.py read     '{"Bucket":{...}}'
    s3-provider.py plan     '{"Bucket":{...}}' ['{"Bucket":{...}}']
    s3-provider.py apply    '{"Bucket":{...}}' ['{"Bucket":{...}}']
    s3-provider.py destroy  '{"Bucket":{...}}'
"""

# ... rest of file unchanged

import json, os, sys, traceback
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from urllib.parse import quote, urlencode
import hashlib, hmac, datetime
from xml.etree import ElementTree

# ---------------------------------------------------------------------------
# Minimal S3 REST client (no boto3 dependency — pure stdlib)
# ---------------------------------------------------------------------------

AWS_ACCESS_KEY = os.environ.get("AWS_ACCESS_KEY_ID", "")
AWS_SECRET_KEY = os.environ.get("AWS_SECRET_ACCESS_KEY", "")
AWS_SESSION_TOKEN = os.environ.get("AWS_SESSION_TOKEN", "")
AWS_REGION = os.environ.get("AWS_REGION", "ap-southeast-2")

SERVICE = "s3"


def _sign(key, msg):
    return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()


def _signature_key(secret, date, region, service):
    k = ("AWS4" + secret).encode("utf-8")
    for v in [date, region, service, "aws4_request"]:
        k = _sign(k, v)
    return k


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _s3_request(method: str, bucket: str, path: str = "", body: bytes = b"",
                headers: dict | None = None, region: str = AWS_REGION) -> tuple[int, bytes, dict]:
    if headers is None:
        headers = {}
    host = f"{bucket}.s3.{region}.amazonaws.com" if bucket else f"s3.{region}.amazonaws.com"
    url = f"https://{host}/{path.lstrip('/')}"

    now = datetime.datetime.now(datetime.timezone.utc)
    amz_date = now.strftime("%Y%m%dT%H%M%SZ")
    date_stamp = now.strftime("%Y%m%d")

    headers["Host"] = host
    headers["x-amz-date"] = amz_date
    headers["x-amz-content-sha256"] = _sha256(body)
    if AWS_SESSION_TOKEN:
        headers["x-amz-security-token"] = AWS_SESSION_TOKEN

    signed_headers = ";".join(sorted(h.lower() for h in headers))
    canonical_headers = "".join(f"{k.lower()}:{headers[k]}\n" for k in sorted(headers, key=str.lower))

    if path == "":
        path = "/"

    canonical_request = f"{method}\n{path}\n\n{canonical_headers}\n{signed_headers}\n{_sha256(body)}"
    credential_scope = f"{date_stamp}/{region}/{SERVICE}/aws4_request"
    string_to_sign = f"AWS4-HMAC-SHA256\n{amz_date}\n{credential_scope}\n{_sha256(canonical_request.encode('utf-8'))}"

    signing_key = _signature_key(AWS_SECRET_KEY, date_stamp, region, SERVICE)
    signature = hmac.new(signing_key, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()

    authorization = (
        f"AWS4-HMAC-SHA256 "
        f"Credential={AWS_ACCESS_KEY}/{credential_scope}, "
        f"SignedHeaders={signed_headers}, "
        f"Signature={signature}"
    )
    headers["Authorization"] = authorization

    req = Request(url, data=body, method=method)
    for k, v in headers.items():
        req.add_header(k, v)

    try:
        with urlopen(req, timeout=30) as resp:
            return resp.status, resp.read(), dict(resp.headers)
    except HTTPError as e:
        return e.code, e.read(), dict(e.headers)


# ---------------------------------------------------------------------------
# S3 operations
# ---------------------------------------------------------------------------

def bucket_exists(bucket: str, region: str) -> bool | None:
    """Return True if bucket exists and is accessible, False if definitely absent, None if unknown."""
    code, _, _ = _s3_request("HEAD", bucket, region=region)
    if code == 200:
        return True
    if code == 404:
        return False
    # 301 (wrong region), 403 (access denied) — we can't tell
    return None


def create_bucket(bucket: str, region: str) -> dict:
    """Create bucket; return diagnostic info."""
    body = b""
    if region != "us-east-1":
        xml = f'<CreateBucketConfiguration xmlns="http://s3.amazonaws.com/doc/2006-03-01/"><LocationConstraint>{region}</LocationConstraint></CreateBucketConfiguration>'
        body = xml.encode("utf-8")
    code, resp_body, _ = _s3_request("PUT", bucket, body=body, region=region)
    if code >= 400:
        raise RuntimeError(f"create bucket failed: HTTP {code} {resp_body.decode('utf-8', errors='replace')[:500]}")
    return {"created": bucket, "region": region}


def set_versioning(bucket: str, status: str, region: str) -> None:
    xml = f'<VersioningConfiguration xmlns="http://s3.amazonaws.com/doc/2006-03-01/"><Status>{status}</Status></VersioningConfiguration>'
    code, _, _ = _s3_request("PUT", bucket, "?versioning", xml.encode("utf-8"), region=region)
    if code >= 400:
        raise RuntimeError(f"versioning failed: HTTP {code}")


def set_encryption(bucket: str, algorithm: str, region: str) -> None:
    xml = f'<ServerSideEncryptionConfiguration xmlns="http://s3.amazonaws.com/doc/2006-03-01/"><Rule><ApplyServerSideEncryptionByDefault><SSEAlgorithm>{algorithm}</SSEAlgorithm></ApplyServerSideEncryptionByDefault></Rule></ServerSideEncryptionConfiguration>'
    code, _, _ = _s3_request("PUT", bucket, "?encryption", xml.encode("utf-8"), region=region)
    if code >= 400:
        raise RuntimeError(f"encryption failed: HTTP {code}")


def set_tags(bucket: str, tags: list[dict], region: str) -> None:
    tag_xml = "".join(
        f"<Tag><Key>{t['key']}</Key><Value>{t['value']}</Value></Tag>" for t in tags
    )
    xml = f'<Tagging xmlns="http://s3.amazonaws.com/doc/2006-03-01/"><TagSet>{tag_xml}</TagSet></Tagging>'
    code, _, _ = _s3_request("PUT", bucket, "?tagging", xml.encode("utf-8"), region=region)
    if code >= 400:
        raise RuntimeError(f"tagging failed: HTTP {code}")


def delete_bucket(bucket: str, region: str) -> None:
    code, resp_body, _ = _s3_request("DELETE", bucket, region=region)
    if code >= 400 and code != 404:
        raise RuntimeError(f"delete bucket failed: HTTP {code} {resp_body.decode('utf-8', errors='replace')[:500]}")


# ---------------------------------------------------------------------------
# Config parsing
# ---------------------------------------------------------------------------

def parse_config(raw: str) -> dict:
    """unwrap the double-encoded config: outer JSON → inner JSON → Bucket dict"""
    outer = json.loads(raw)          # {"Bucket": {...}}
    kind, body = next(iter(outer.items()))
    return body


# ---------------------------------------------------------------------------
# Protocol handlers
# ---------------------------------------------------------------------------

def ok_response(**kwargs) -> str:
    return json.dumps({"protocol": 2, "ok": True, **kwargs})


def error_response(code: str, message: str, retryable: bool = False) -> str:
    return json.dumps({"protocol": 2, "ok": False, "error": {"code": code, "message": message, "retryable": retryable}})


def handle_metadata(_args: list) -> str:
    return ok_response(capabilities=["read", "plan", "apply", "destroy"])


def handle_read(raw_config: str) -> str:
    cfg = parse_config(raw_config)
    bucket = cfg.get("name", "")
    region = cfg.get("reg", AWS_REGION)
    if not bucket:
        return error_response("InvalidRequest", "missing bucket name")
    exists = bucket_exists(bucket, region)
    if exists is True:
        return ok_response(exists=True, config=raw_config, outputs=[])
    if exists is False:
        return ok_response(exists=False, outputs=[])
    # Unknown — treat as absent (engine will attempt create which may fail)
    return ok_response(exists=False, outputs=[])


def handle_plan(desired_raw: str, observed_raw: str | None) -> str:
    cfg = parse_config(desired_raw)
    bucket = cfg.get("name", "")
    region = cfg.get("reg", AWS_REGION)
    if not bucket:
        return error_response("InvalidRequest", "missing bucket name")
    if observed_raw is None:
        exists = bucket_exists(bucket, region)
        return ok_response(action="create" if not exists else "noop")
    observed = parse_config(observed_raw)
    exists = bucket_exists(bucket, region)
    if exists:
        if cfg.get("versioning") != observed.get("versioning") or cfg.get("tags") != observed.get("tags"):
            return ok_response(action="update")
        return ok_response(action="noop")
    return ok_response(action="create")


def handle_apply(desired_raw: str, observed_raw: str | None) -> str:
    cfg = parse_config(desired_raw)
    bucket = cfg.get("name", "")
    region = cfg.get("reg", AWS_REGION)
    if not bucket:
        return error_response("InvalidRequest", "missing bucket name")

    try:
        create_bucket(bucket, region)
    except RuntimeError:
        # might already exist — try to update
        pass

    if cfg.get("versioning"):
        set_versioning(bucket, cfg["versioning"], region)
    if cfg.get("encryption"):
        set_encryption(bucket, cfg["encryption"], region)
    if cfg.get("tags"):
        set_tags(bucket, cfg["tags"], region)

    return ok_response(outputs=[])


def handle_destroy(raw_config: str) -> str:
    cfg = parse_config(raw_config)
    bucket = cfg.get("name", "")
    region = cfg.get("reg", AWS_REGION)
    if not bucket:
        return error_response("InvalidRequest", "missing bucket name")
    try:
        delete_bucket(bucket, region)
    except RuntimeError as e:
        return error_response("Busy", str(e)[:200], retryable=True)
    return ok_response(outputs=[])


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

def main():
    args = sys.argv[1:]
    if len(args) < 1:
        print(error_response("InvalidRequest", "expected: <op> [args...]"), flush=True)
        sys.exit(0)

    first = args[0]
    prefix = ""
    operation = first

    # metadata has no prefix; data ops have 'v2' prefix
    if first == "metadata":
        operation = "metadata"
    elif first == "v2" and len(args) >= 2:
        prefix = "v2"
        operation = args[1]
    else:
        print(error_response("InvalidRequest", f"expected v2 <op> or metadata, got {first}"), flush=True)
        sys.exit(0)

    # Shift args past the prefix tokens
    rest = args[1:] if not prefix else args[2:]

    try:
        if operation == "metadata":
            result = handle_metadata(rest)
        elif operation == "read":
            result = handle_read(rest[0])
        elif operation == "plan":
            desired = rest[0]
            observed = rest[1] if len(rest) > 1 else None
            result = handle_plan(desired, observed)
        elif operation == "apply":
            desired = rest[0]
            observed = rest[1] if len(rest) > 1 else None
            result = handle_apply(desired, observed)
        elif operation == "destroy":
            result = handle_destroy(rest[0])
        else:
            result = error_response("InvalidRequest", f"unknown operation: {operation}")
    except (json.JSONDecodeError, KeyError) as e:
        result = error_response("InvalidRequest", f"bad config: {e}")
    except Exception as e:
        # Unhandled errors should exit non-zero — engine treats this as uncertain
        sys.stderr.write(f"provider crash: {e}\n")
        traceback.print_exc(file=sys.stderr)
        sys.exit(1)

    print(result, flush=True)
    sys.exit(0)


if __name__ == "__main__":
    main()
