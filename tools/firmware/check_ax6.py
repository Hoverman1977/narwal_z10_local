#!/usr/bin/env python3
"""AX6 adaptation of emmertex/watch_ota.py."""
import argparse
import hashlib
import os
import tempfile
import getpass
import http.client
import json
import re
import socket
import ssl
import sys
import warnings
from urllib.parse import urlencode, urlsplit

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
    return "matching_offer"


def error_details(doc):
    """Translate known error terms into fixed labels. Never copy free text."""
    if not isinstance(doc, dict):
        return {}
    details = {}
    code = doc.get("code")
    if type(code) in (int, str) and re.fullmatch(r"-?[0-9]{1,9}", str(code)):
        details["api_code"] = int(code)
    secondary = doc.get("err_code")
    if type(secondary) is int and 0 <= secondary <= 99999:
        details["api_err_code"] = secondary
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
        "permission": r"authori[sz]ation|forbidden|permission|access denied|权限",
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


APP = "aus-app.narwaltech.com"
LOGIN = "/user-authentication-server/v2/login/loginByEmail"
DEVICES = "/user-device-platform-server/device-info/getDeviceInfoList"


def field_shape(doc, field):
    if field not in doc:
        return "missing"
    value = doc[field]
    if value is None:
        return "null"
    kind = {dict: "object", list: "array", str: "string",
            bool: "boolean", int: "integer", float: "number"}[type(value)]
    return "empty_" + kind if isinstance(value, (dict, list, str)) and not value else kind


def account_call(path, details, *, payload=None, token=None):
    details.pop("http_status", None)
    headers = {"Accept": "application/json"}
    body = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        body = json.dumps(payload).encode()
    if token:
        headers["Auth-Token"] = token
    conn = http.client.HTTPSConnection(APP, timeout=15, context=ssl.create_default_context())
    try:
        conn.request("GET" if body is None else "POST", path, body, headers)
        response = conn.getresponse()
        details["http_status"] = response.status
        if response.status != 200:
            return None
        raw = response.read(LIMIT + 1)
        if len(raw) > LIMIT or response.length not in (None, 0):
            if details.get("stage") == "settings":
                details["response_shape"] = "oversized_or_incomplete"
            return None
        doc = json.loads(raw)
        if details.get("stage") == "settings":
            details["response_shape"] = field_shape({"body": doc}, "body")
            if isinstance(doc, dict):
                for key in ("code", "result", "data"):
                    details[key + "_shape"] = field_shape(doc, key)
                if type(doc.get("code")) is int and doc["code"] == 0:
                    details["api_code"] = 0
        if not isinstance(doc, dict) or type(doc.get("code")) is not int:
            return None
        if doc["code"] != 0:
            details.update(error_details(doc))
            return None
        result = doc.get("result")
        return result if isinstance(result, dict) else None
    finally:
        conn.close()


# Recognition is for display only. No server-provided value selects a host.
SITE_LABELS = frozenset(HOSTS) | {
    "au", "ap", "apac", "asia", "australia", "usa", "sg", "jp", "kr",
    "uk", "de", "ca", "na", "global", "us1", "eu1", "aus1", "cn1"
}
OUTPUT = "AX6-v01.04.50.01.npkg"
MAX_PACKAGE = 1024 ** 3


def site_label(value):
    if value is None or value == "":
        return "missing"
    if isinstance(value, str) and value.isascii():
        label = value.strip().lower()
        if label in SITE_LABELS or re.fullmatch(r"(?:us|eu|aus|au|il|cn|ap|sg)-0[1-3]", label):
            return label
    return "unrecognised"


def save_package(offer, details):
    # Called only after an exact version match in the account-bound check.
    parts = urlsplit(offer["robotDownloadUrl"])
    host = parts.hostname or ""
    if (parts.scheme != "https" or parts.port not in (443, None)
            or parts.username is not None or parts.fragment
            or not re.fullmatch(r"(?:[a-z0-9-]+\.)+narwal(?:tech)?\.com", host)
            or not parts.path.lower().endswith(".npkg") or not parts.path.startswith("/")):
        return "download_source_blocked"
    if os.path.lexists(OUTPUT):
        return "file_exists"
    target = parts.path + ("?" + parts.query if parts.query else "")
    conn = http.client.HTTPSConnection(host, timeout=60, context=ssl.create_default_context())
    try:
        # New connection, with no account headers, cookies or redirect handling.
        conn.request("GET", target, headers={"Accept-Encoding": "identity"})
        response = conn.getresponse()
        details["http_status"] = response.status
        if response.status != 200 or response.getheader("Content-Encoding", "identity") != "identity":
            return "download_rejected"
        size = response.length
        if not size or not 0 < size <= MAX_PACKAGE:
            return "invalid_package_size"
        digest = hashlib.sha256()
        with tempfile.TemporaryDirectory(dir=os.path.dirname(os.path.abspath(OUTPUT))) as folder:
            temp = os.path.join(folder, "incoming")
            with open(temp, "xb") as dest:
                os.fchmod(dest.fileno(), 0o600)
                remaining = size
                while remaining:
                    chunk = response.read(min(remaining, 1024 * 1024))
                    if not chunk or len(chunk) > remaining:
                        return "incomplete_download"
                    if remaining == size and chunk.lstrip().startswith((b"<", b"{", b"[")):
                        return "invalid_package"
                    digest.update(chunk)
                    dest.write(chunk)
                    remaining -= len(chunk)
            checksum = digest.hexdigest()
            expected = offer.get("robotSign")
            is_hash = isinstance(expected, str) and re.fullmatch("[a-fA-F0-9]{64}", expected)
            if is_hash and expected.lower() != checksum:
                return "digest_mismatch"
            os.link(temp, OUTPUT)
            details.update(sha256=checksum, size_bytes=size, signature_verified=False)
            return "downloaded_unverified"
    finally:
        conn.close()


SETTINGS = "/app-ota-server/v1/firmware/upgrade/check"


def settings_check(device, token, details):
    details["stage"] = "settings"
    query = urlencode({"productId": PRODUCT, "deviceId": device})
    result = account_call(SETTINGS + "?" + query, details, token=token)
    if result is None:
        if (details.get("api_code") == 0 and details.get("result_shape") == "null"
                and details.get("data_shape") == "missing"):
            return "no_offer"
        return "settings_failed"
    state = result.get("state")
    if type(state) is int and 0 <= state <= 20:
        details["state"] = state
    version = result.get("upgrade_firmware_version")
    if not isinstance(version, str) or not re.fullmatch(r"[vV]?[0-9]{2}(?:[.][0-9]{2}){3}", version):
        return "settings_version_unknown"
    details["reported_version"] = "v" + version.lstrip("vV")
    details["matches_target"] = details["reported_version"] == VERSION
    return "settings_metadata"


def authenticated(details, download=False, settings=False, open_aus=False):
    details["stage"] = "login"
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        email = getpass.getpass("Narwal account email (hidden): ").strip()
        if not email or "@" not in email:
            return "invalid_email"
        password = getpass.getpass("Narwal password (hidden): ")
    if not password:
        return "cancelled"
    result = account_call(LOGIN, details, payload={"email": email, "password": password})
    del email, password
    token = (result or {}).get("token")
    del result
    if not isinstance(token, str) or not re.fullmatch(r"[!-~]{1,8192}", token):
        return "login_failed"
    details["stage"] = "devices"
    result = account_call(DEVICES, details, token=token)
    devices = (result or {}).get("deviceInfoList")
    if not isinstance(devices, list) or not all(isinstance(d, dict) for d in devices):
        return "device_list_failed"
    matches = [d for d in devices if d.get("productId") == PRODUCT]
    if len(matches) != 1:
        return "multiple_ax6" if matches else "no_matching_ax6"
    details["ax6_confirmed"] = True
    robot = matches[0]
    site = site_label(robot.get("deviceSiteCode"))
    details["device_site"] = site
    if site in ("missing", "unrecognised"):
        return "site_unconfirmed"
    if site != "aus" and not ((settings or open_aus) and site == "us"):
        return "region_mismatch"
    version = robot.get("firmwareVersion")
    if open_aus and not version:
        return "account_version_missing"
    if version and str(version).strip().lower().removeprefix("v").strip() != VERSION[1:]:
        return "installed_version_mismatch"
    details["version_source"] = "account" if version else "owner_report"
    device = robot.get("deviceId")
    if not isinstance(device, str) or not device:
        return "invalid_device_id"
    details.pop("http_status", None)
    if settings:
        if not re.fullmatch("[a-zA-Z0-9]{32}", device) or len(set(device)) == 1:
            return "invalid_device_id"
        return settings_check(device, token, details)
    details["stage"] = "offer"
    return check("aus", device, details=details, token=token, download=download)


def check(region, device=None, *, details=None, token=None, download=False):
    payload = {"product_id": PRODUCT, "firmware_version": VERSION}
    if device is not None:
        if not re.fullmatch("[a-zA-Z0-9]{32}", device) or len(set(device)) == 1:
            return "invalid_device_id"
        payload["device_id"] = device
    conn = http.client.HTTPSConnection(HOSTS[region], timeout=15,
                                       context=ssl.create_default_context())
    try:
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if token:
            headers["Auth-Token"] = token
        conn.request("POST", PATH, json.dumps(payload).encode(), headers)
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
        if download and token and device and region == "aus" and status == "matching_offer":
            details["stage"] = "download"
            details.pop("http_status", None)
            offer = doc["result"]
            try:
                return save_package(offer.get("data", offer), details)
            except FileExistsError:
                return "file_exists"
            except (OSError, ValueError, http.client.HTTPException):
                return "download_failed"
        return status
    finally:
        conn.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--region", choices=HOSTS, required=True)
    parser.add_argument("--download", action="store_true",
                        help="Save only an exact account offer locally, never install")
    parser.add_argument("--open-aus", action="store_true",
                        help="Allow US-listed AX6 on Australian account OTA host only")
    parser.add_argument("--settings", action="store_true",
                        help="Account-only settings metadata check, no download")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--account", action="store_true",
                      help="Australian owner login and account-bound check (hidden prompts)")
    mode.add_argument("--prompt-device", action="store_true",
                        help="Privately prompt for your actual 32-character device ID")
    # Avoid echoing invalid inputs via argparse errors.
    parser.error = lambda msg: parser.exit(2, "Invalid arguments. Use --help.\n")
    args = parser.parse_args()
    if args.open_aus and (not args.account or args.settings):
        parser.error("Requires account offer mode")
    if args.settings and (args.download or not args.account):
        parser.error("Settings requires account and excludes download")
    if args.download and not args.account:
        parser.error("Account required")
    if args.account and args.region != "aus":
        parser.error("Australian accounts only")
    details = {}
    try:
        device = None
        if args.prompt_device:
            with warnings.catch_warnings():
                warnings.simplefilter("error", getpass.GetPassWarning)
                device = getpass.getpass("Your device ID only (hidden, no password): ")
        status = authenticated(details, args.download, args.settings, args.open_aus) if args.account else check(args.region, device, details=details)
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
    return 0 if status in ("matching_offer", "downloaded_unverified", "settings_metadata") else 1 if status in NO_MATCH else 2


if __name__ == "__main__":
    sys.exit(main())
