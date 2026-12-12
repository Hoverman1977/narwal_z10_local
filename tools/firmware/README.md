# AX6 firmware offer check

This standalone adaptation of [watch_ota.py](https://github.com/emmertex/narwal-offline/blob/1b63dcbcdc763a42cd2e94a83d0761b71a9a4597/tools/watch_ota.py) targets the standard Freo Z10, product tPQJmoIbEC and installed version v01.04.50.01. Use only for that model and installed version. The product mapping is supported by [a matching owner report](https://github.com/madsah211/ha-narwal-cloud-eu/issues/1#issuecomment-5780199817). This is unofficial and the API can change.

Use Debian 12+ with Python 3 and CA certificates. Run as an ordinary user from this directory.

```sh
python3 -B -m unittest -v
python3 -I -B check_ax6.py --region aus
```

Choose your actual account region (aus, us, eu, il or cn). Asia Pacific alone does not confirm aus. In default mode one direct HTTPS POST goes to the selected Narwal regional OTA check service. It receives your network address, model product ID and actual firmware version. The default omits device identity. That request may be rejected. If you already know your robot's real 32-character cloud device ID, --prompt-device reads it without echo and sends it only to the same regional service. Never enter a password, email, token, serial or MAC. The optional prompt fails closed without secure input. Do not share the device ID. Default mode uses no credentials, proxies, redirects, repeated polling, account login, robot connection, package transfer, install or settings changes. Independent automatic updates remain possible.

* Exit 0, matching_offer means the response advertises the exact version and an HTTPS link for the request. The checker rejects conflicting product identifiers where supplied. It does not verify the package, signature, region eligibility or whether the link works.
* Exit 1, no_offer or different_version means the response gave no matching offer. An empty result does not prove the package is absent. Update checks may omit the installed version.
* Exit 2 means inconclusive. version_only lacks a package link. access_denied or api_rejected may mean authentication or additional fields are required. Stop there. No login fallback. Network, TLS, malformed response and redirect errors are separate from a missing offer.

Only the fixed JSON status is intended for sharing. The tool cannot back up installed firmware or retrieve an arbitrary historical version.

### Sanitised errors

The checker reports http_status when a response arrives. On rejection it includes api_code for signed decimal codes of up to nine digits and error_hints from a fixed vocabulary. These labels indicate terms in the message, not proof of the cause. Multiple hints can occur together. Unclassified means no recognised wording was found. Raw messages, response headers, URLs, device identifiers and server-supplied field values are suppressed. A rejection leaves firmware availability unknown.

### Optional Australian account check

Run on a trusted interactive Debian terminal as an ordinary user. Review check_ax6.py first. This unofficial client follows the community login and account device listing flow. A login may affect existing sessions. No authentication fallback or retries.

```sh
python3 -I -B check_ax6.py --region aus --account
```

Both prompts are hidden. Only aus-app.narwaltech.com receives the email and password via HTTPS. The script sends the access token to that host for device discovery and to aus-open.narwaltech.com for the offer check, with the matched device ID, AX6 product ID and firmware version. It does not save credentials or tokens. Use a private terminal without session recording. Never send credentials or tokens to chat.

The script requires exactly one matching AX6. A missing, unrecognised or conflicting site or conflicting firmware value stops the check. If firmwareVersion is absent the checker uses the owner's previously confirmed v01.04.50.01. Do not use after an update. The stage field distinguishes login, devices and offer. A successful login cannot guarantee a downloadable offer. Only the sanitised JSON is intended for sharing.

### Device site and optional archive

The account region stays aus. After identifying one AX6, device_site reports a recognised label, missing or unrecognised. The field is a routing hint. It cannot establish physical hosting location. Only an exact aus site proceeds in the original offer and download modes. An au label is not assumed equivalent. No automatic region switching or cross-region forwarding. If the site differs, keep the account region unchanged and review the sanitised result.

For an optional local archive, use a private writable directory on Debian and run

```sh
python3 -I -B check_ax6.py --region aus --account --download
```

Only an exact-version offer for the account-bound AX6 qualifies. An accepted URL must use HTTPS on a Narwal subdomain under narwaltech.com or narwal.com with a .npkg path. External CDNs and redirects are declined. A new GET receives no login headers or cookies. The script does not log the URL. A positive Content-Length up to 1 GiB is required. Incomplete transfers are discarded. A 64-digit hexadecimal robotSign value is compared with SHA-256 if present. Its semantics are undocumented. No manufacturer signature is verified.

On downloaded_unverified, AX6-v01.04.50.01.npkg is saved with mode 0600 without overwriting an existing file. The JSON reports its SHA-256. Keep it private for offline analysis only. No install, execution or robot command is implemented. A matching offer may be unavailable for an already-current robot.

### Australian account settings check

Run on a trusted interactive terminal with hidden email and password prompts.

```sh
python3 -I -B check_ax6.py --region aus --account --settings
```

This mode accepts an aus or us device site. All three requests stay on aus-app.narwaltech.com. The device and product IDs go in the HTTPS query and may appear in vendor logs. No redirects, robot requests, package downloads or install commands. Login may affect existing sessions.

Static evidence from com.narwal.pita_global 2.12.90 (191) links settings_firmware_check.dart at 0x1ce83b0 to NRRobotManualUpgradeRequester. The requester in nr_robor_manual_upgrade_requester.dart defines productId and deviceId query parameters and /app-ota-server/v1/firmware/upgrade/check at 0x1483a44. NRRobotDetectionUpdateModel reads state and upgrade_firmware_version. GET and the Australian account host are inferred and need live confirmation. The checker skips the app's preliminary robot query.

settings_metadata (exit 0) reports a formatted version only. A match does not establish package availability. State semantics are unverified. settings_version_unknown means no recognised version in a successful result object. settings_failed means no usable result object. Both exit 2. Share only the JSON.

Settings diagnostics include only fixed type labels for the response and the code, result and data fields. A zero code with a null or missing result does not establish firmware availability.

### Phase 3B · Standard AX6 v01.04.50.01

The Australian account check for a US-site AX6 returned HTTP 200, integer code 0, explicit null result and no data field. This combination now yields no_offer (exit 1). It describes one check. It cannot establish worldwide availability or prove that the installed version is current everywhere. Missing results and unexpected data remain inconclusive.

Offline review of the global Android app 2.12.90 (191), Blutter output for libapp.so SHA-256 d7a53e84135933fc85134daa3df77ca974d686ef76a2f2df4787fd0a1b5dccff, found the null check in settings_firmware_check.dart at 0x1ce8444–0x1ce8450. At 0x1ce8464 the app logs “无可用升级包” (no upgrade package available) and returns at 0x1ce84dc. The separate current/version/describe requester at 0x1483a50 uses the same description and upgrade state model. No package URL field was found in that model. A search of the Dart request paths found no verified AX6 archive, recovery or reinstall download.

[Upstream downloader](https://github.com/emmertex/narwal-offline/blob/1b63dcbcdc763a42cd2e94a83d0761b71a9a4597/tools/watch_ota.py) and [distribution notes](https://github.com/emmertex/narwal-offline/blob/1b63dcbcdc763a42cd2e94a83d0761b71a9a4597/docs/FIRMWARE_DOWNLOAD.md) describe staged offers. The version supplied represents the installed version. There is no requested archive version selector. The upstream tool uses synthetic inputs and was reviewed offline only. Availability on that service remains unknown after the earlier rejected requests.

No matching package link was found on the Australian [Z10 help page](https://au.narwal.com/pages/product-help-freo-z10) or [downloads page](https://au.narwal.com/pages/download). The [policy](https://au.narwal.com/pages/firmware-upgrade-policy) describes latest-version updates. Ask [Australian support](https://au.narwal.com/pages/contact) for the exact signed full package and checksum for offline inspection without scheduling an update. No Ultra substitutions.

### Phase 3C · Australian Open OTA check

On 2026-12-12 anonymous HTTPS POSTs with the actual AX6 product and installed version, omitting device ID, returned HTTP 200, code -1, err_code 4003 and “error authorization” on both aus-open and us-open.narwaltech.com at the OTA path in check_ax6.py. The original classifier missed the word authorization and secondary code. This establishes an authorization rejection for these requests. The required permission, effect of device identity and package availability remain unknown.

[Upstream request and token handling](https://github.com/emmertex/narwal-offline/blob/1b63dcbcdc763a42cd2e94a83d0761b71a9a4597/tools/watch_ota.py#L69-L126) differs in device identity and version. Its US anonymous access comment did not predict this result. In the Phase 3B app build, nr_robot_check_update.dart at 0x147b79c sets firmware_version. References found in W1 and BLE binding code do not establish this as the AX6 settings flow.

Run on a trusted interactive terminal. Login can affect existing sessions.

```sh
python3 -I -B check_ax6.py --region aus --account --open-aus
```

This opt-in accepts a US-listed device on the Australian account only when the account confirms the installed version. Email and password go to aus-app.narwaltech.com. The token, AX6 device ID, product and actual version go to aus-open.narwaltech.com. No US token forwarding or retries. Account token acceptance by this service remains unverified. Add --download to save an exact offer under the existing restrictions. No robot commands or installation. A null Open OTA result has no independently verified AX6 interpretation. Share only the summary JSON.

A local server cannot supply a missing vendor package. Redirecting DNS would still leave TLS identity and service authentication unresolved. No network changes are required.
