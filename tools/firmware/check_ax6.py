#!/usr/bin/env python3
"""Credential-free, metadata-only AX6 adaptation of emmertex/watch_ota.py."""
import argparse
import getpass
import http.client
import json
import re
import socket
import ssl
import sys
import warnings
from urllib.parse import urlsplit

PRODUCT = "tPQJmoIbEC"
VERSION = "v01.04.50.01"
HOSTS = {r: r + "-open.narwaltech.com" for r in ("aus", "us", "eu", "il", "cn")}
PATH = "/open-platform-manage-ota/v1/iot-platform/ota/check"
LIMIT = 262144
NO_MATCH = {"no_offer", "different_version"}


def classify(doc):
    if not isinstance(doc, dict) or type(doc.get("code")) is not int:
        return "unrecognized_response"
    if doc["code"] != 0:
        return "api_rejected"
    if "result" not in doc:
        return "unrecognized_response"
    offer = doc["result"]
    for _ in range(2):
        if offer is None or offer == {}:
            return "no_offer"
        if not isinstance(offer, dict):
            return "unrecognized_response"
        for key in ("productId", "product_id", "productKey"):
            if key in offer and offer[key] != PRODUCT:
                return "product_mismatch"
        if "data" not in offer:
            break
        if "robotVersion" in offer or "robotDownloadUrl" in offer:
            return "ambiguous_response"
        offer = offer["data"]
    else:
        return "unrecognized_response"
    version = offer.get("robotVersion")
    if not isinstance(version, str) or not re.fullmatch(r"[Vv]?[0-9]{2}(?:\.[0-9]{2}){3}", version):
        return "unrecognized_response"
    if version.lstrip("vV") != VERSION[1:]:
        return "different_version"
    url = offer.get("robotDownloadUrl")
    if not url:
        return "version_only"
    if not isinstance(url, str) or any(c.isspace() for c in url):
        return "invalid_offer"
    try:
        parts = urlsplit(url)
        if (parts.scheme != "https" or not parts.hostname or parts.username is not None
                or parts.port not in (None, 443) or parts.path in ("", "/")):
            return "invalid_offer"
    except ValueError:
        return "invalid_offer"
    # Never follow the link, even when the version matches.
    return "matching_offer"


def error_details(doc):
    """Translate known error terms into fixed labels. Never copy free text."""
    if not isinstance(doc, dict):
        return {}
    details = {}
    code = doc.get("code")
    if type(code) in (int, str) and re.fullmatch(r"-?[0-9]{1,9}", str(code)):
        details["api_code"] = int(code)
    messages = []
    for obj in (doc, doc.get("error"), doc.get("result"), doc.get("data")):
        if isinstance(obj, dict):
            for key in ("msg", "message", "error", "errorMsg", "errorMessage",
                        "error_description", "detail", "reason", "field"):
                value = obj.get(key)
                if isinstance(value, str):
                    messages.append(value[:1024].casefold())
    text = " ".join(messages)
    hints = {
        "authentication": r"token|unauthori[sz]ed|authenticat|log[ _-]?(in|on)|sign[ _-]?in|登录|认证|令牌",
        "permission": r"forbidden|permission|access denied|权限",
        "missing_value": r"missing|required|mandatory|not (be )?(null|empty|blank)|缺少|必填|不能为空",
        "invalid_parameter": r"param|invalid (input|argument|request)|validation|参数",
        "rate_limit": r"too many requests|rate limit|频繁",
        "signature": r"signature|签名",
        "region": r"region|site[ _-]?code|区域",
        "device_id": r"device[ _-]?id|设备编号",
        "product_id": r"product[ _-]?(id|key)|产品编号",
        "firmware_version": r"firmware[ _-]?version|固件版本",
    }
    details["error_hints"] = [label for label, pattern in hints.items()
                              if re.search(pattern, text)] or ["unclassified"]
    return details


def check(region, device=None, *, details=None):
    payload = {"product_id": PRODUCT, "firmware_version": VERSION}
    if device is not None:
        if not re.fullmatch("[a-zA-Z0-9]{32}", device) or len(set(device)) == 1:
            return "invalid_device_id"
        payload["device_id"] = device
    conn = http.client.HTTPSConnection(HOSTS[region], timeout=15,
                                       context=ssl.create_default_context())
    try:
        conn.request("POST", PATH, json.dumps(payload).encode(),
                     {"Content-Type": "application/json", "Accept": "application/json"})
        response = conn.getresponse()
        if details is None:
            details = {}
        details["http_status"] = response.status
        if 300 <= response.status < 400:
            return "redirect_blocked"
        failure = {401: "access_denied", 403: "access_denied",
                   429: "rate_limited"}.get(response.status, "http_error")
        body = response.read(LIMIT + 1)
        if len(body) > LIMIT or response.length not in (None, 0):
            return failure if response.status != 200 else "invalid_response_size"
        try:
            doc = json.loads(body)
        except (ValueError, RecursionError):
            return failure if response.status != 200 else "unrecognized_response"
        status = classify(doc) if response.status == 200 else failure
        if status in ("api_rejected", "unrecognized_response") or response.status != 200:
            details.update(error_details(doc))
        return status
    finally:
        conn.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--region", choices=HOSTS, required=True)
    parser.add_argument("--prompt-device", action="store_true",
                        help="Privately prompt for your actual 32-character device ID")
    # Avoid echoing invalid inputs via argparse errors.
    parser.error = lambda msg: parser.exit(2, "Invalid arguments. Use --help.\n")
    args = parser.parse_args()
    details = {}
    try:
        device = None
        if args.prompt_device:
            with warnings.catch_warnings():
                warnings.simplefilter("error", getpass.GetPassWarning)
                device = getpass.getpass("Your device ID only (hidden, no password): ")
        status = check(args.region, device, details=details)
    except (EOFError, getpass.GetPassWarning, KeyboardInterrupt):
        status = "cancelled"
    except socket.gaierror:
        status = "dns_error"
    except ssl.SSLError:
        status = "tls_error"
    except TimeoutError:
        status = "timeout"
    except (OSError, http.client.HTTPException):
        status = "connection_error"
    except (ValueError, RecursionError):
        status = "unrecognized_response"
    print(json.dumps({"model": "AX6", "target": VERSION, "region": args.region,
                      "status": status, **details}))
    return 0 if status == "matching_offer" else 1 if status in NO_MATCH else 2


if __name__ == "__main__":
    sys.exit(main())
