import io
import json
import unittest
from unittest.mock import patch
import check_ax6 as app

OFFER = {"robotVersion": "V01.04.50.01", "robotDownloadUrl": "https://example.org/a?secret"}
ID = "a1" * 16


class Tests(unittest.TestCase):
    def test_offers(self):
        for offer in (OFFER, {"data": OFFER}):
            self.assertEqual(app.classify(dict(code=0, result=offer)), "matching_offer")

    def test_rejections(self):
        for change, expected in [
            ({"productId": "CX4"}, "product_mismatch"),
            ({"robotVersion": "v01.04.50.02"}, "different_version"),
            ({"robotVersion": "v01.04.50.010"}, "unrecognized_response"),
            ({"robotDownloadUrl": ""}, "version_only"),
            ({"robotDownloadUrl": "http://example.org/a"}, "invalid_offer"),
            ({"data": {}}, "ambiguous_response")]:
            self.assertEqual(app.classify(dict(code=0, result=OFFER | change)), expected)

    def test_empty(self):
        self.assertEqual(app.classify({"code": 0, "result": {}}), "no_offer")
        self.assertEqual(app.classify({"code": 1}), "api_rejected")
        self.assertEqual(app.classify({"code": 0}), "unrecognized_response")

    def run_mock(self, code, body, prompt=False):
        argv = ["check", "--region", "aus"] + (["--prompt-device"] if prompt else [])
        with patch("sys.argv", argv), patch("getpass.getpass", return_value=ID), \
                patch("http.client.HTTPSConnection") as factory, \
                patch("sys.stdout", new_callable=io.StringIO) as out:
            conn = factory.return_value
            response = conn.getresponse.return_value
            response.status, response.length = code, 0
            response.read.return_value = body
            rc = app.main()
            factory.assert_called_once()
            self.assertEqual(factory.call_args.args[0], "aus-open.narwaltech.com")
            conn.request.assert_called_once()
            method, path, payload, headers = conn.request.call_args.args
            self.assertEqual((method, path), ("POST", app.PATH))
            self.assertEqual(set(headers), {"Content-Type", "Accept"})
            expected = {"product_id": app.PRODUCT, "firmware_version": app.VERSION}
            if prompt:
                expected["device_id"] = ID
            self.assertEqual(json.loads(payload), expected)
            self.assertNotIn("secret", out.getvalue())
            self.assertNotIn(ID, out.getvalue())
            self.report = json.loads(out.getvalue())
            return rc, self.report["status"]

    def test_one_request(self):
        self.assertEqual(self.run_mock(200, json.dumps(dict(code=0, result=OFFER)).encode()),
                         (0, "matching_offer"))

    def test_prompt(self):
        self.assertEqual(self.run_mock(200,b'{"code":0,"result":null}',True),(1,"no_offer"))

    def test_errors(self):
        for code, label in [(302,"redirect_blocked"),(403,"access_denied"),
                            (429,"rate_limited"),(500,"http_error"),(200,"unrecognized_response")]:
            self.assertEqual(self.run_mock(code, b"secret"), (2, label))

    def test_limit(self):
        self.assertEqual(self.run_mock(200,b"x"*(app.LIMIT+1)),(2,"invalid_response_size"))

    def test_invalid_id(self):
        with patch("http.client.HTTPSConnection") as factory:
            self.assertEqual(app.check("aus","0"*32),"invalid_device_id")
            factory.assert_not_called()

    def test_api_error(self):
        doc = {"code": 12345, "msg": "deviceId is required: " + ID,
               "result": {"url": "https://example.org/secret"}}
        self.assertEqual(self.run_mock(200, json.dumps(doc).encode()), (2, "api_rejected"))
        self.assertEqual(self.report["http_status"], 200)
        self.assertEqual(self.report["api_code"], 12345)
        self.assertEqual(set(self.report["error_hints"]), {"device_id", "missing_value"})

    def test_http_error(self):
        doc = {"code": "401", "error": {"message": "Token expired: secret"}}
        self.assertEqual(self.run_mock(403, json.dumps(doc).encode()), (2, "access_denied"))
        self.assertEqual(self.report["http_status"], 403)
        self.assertEqual(self.report["error_hints"], ["authentication"])

    def test_unknown_error_redaction(self):
        for code in [True, "secret", 12345678901234, None]:
            self.assertEqual(app.error_details({"code": code, "msg": "secret@example.org"}),
                             {"error_hints": ["unclassified"]})

    def test_authorization_rejection(self):
        doc = dict(code=-1, msg="error authorization", err_code=4003)
        self.assertEqual(self.run_mock(200, json.dumps(doc).encode()), (2, "api_rejected"))
        self.assertEqual(self.report["api_err_code"], 4003)
        self.assertEqual(self.report["error_hints"], ["permission"])
        for value in ("secret", True, 123456789):
            self.assertNotIn("api_err_code", app.error_details(dict(err_code=value)))

    def test_localized_message(self):
        self.assertIn("missing_value", app.error_details({"msg": "参数不能为空"})["error_hints"])

class AccountTests(unittest.TestCase):
    robot = dict(deviceSiteCode="aus", deviceId=ID, productId=app.PRODUCT, firmwareVersion=app.VERSION)

    def simulate(self, devices, login=None, settings=None, open_aus=False):
        use_settings = settings is not None
        replies = [login or dict(code=0, result=dict(token="secretToken", refresh_token="private")),
                   dict(code=0, result=dict(deviceInfoList=devices)), settings if use_settings else dict(code=0, result=OFFER)]
        with patch("sys.argv", ["check", "--account", "--region", "aus"] + (["--settings"] if use_settings else []) + (["--open-aus"] if open_aus else [])), \
                patch("getpass.getpass", side_effect=["private@example.org", "secretPassword"]), \
                patch("http.client.HTTPSConnection") as factory, \
                patch("sys.stdout", new_callable=io.StringIO) as out, \
                patch("sys.stderr", new_callable=io.StringIO) as err:
            conn = factory.return_value
            res = conn.getresponse.return_value
            res.status, res.length = 200, 0
            res.read.side_effect = [json.dumps(r).encode() for r in replies]
            app.main()
            for forbidden in ("secret", "private", ID, "example.org"):
                self.assertNotIn(forbidden, out.getvalue() + err.getvalue())
            calls = conn.request.call_args_list
            self.assertEqual([c.args[0] for c in factory.call_args_list],
                             [app.APP, app.APP, app.APP if use_settings else app.HOSTS["aus"]][:len(calls)])
            self.assertEqual([c.args[:2] for c in calls],
                             [("POST", app.LOGIN), ("GET", app.DEVICES), ("GET", app.SETTINGS + "?productId=" + app.PRODUCT + "&deviceId=" + ID)
                              if use_settings else ("POST", app.PATH)][:len(calls)])
            self.assertNotIn("Auth-Token", calls[0].args[3])
            for call in calls[1:]:
                self.assertEqual(call.args[3]["Auth-Token"], "secretToken")
                self.assertNotIn("secretPassword", str(call))
            if len(calls) == 3 and not use_settings:
                self.assertEqual(json.loads(calls[2].args[2])["device_id"], ID)
            self.report = json.loads(out.getvalue())
            return self.report["status"], len(calls)

    def test_australian_offer(self):
        robot = dict(self.robot, deviceSiteCode="us")
        self.assertEqual(self.simulate([robot], open_aus=True), ("matching_offer", 3))
        for changes, status in [({"firmwareVersion": None}, "account_version_missing"),
                                ({"firmwareVersion": "v01.00.00.01"}, "installed_version_mismatch"),
                                ({"deviceSiteCode": "eu"}, "region_mismatch")]:
            self.assertEqual(self.simulate([robot | changes], open_aus=True), (status, 2))

    def test_settings(self):
        robot = dict(self.robot, deviceSiteCode="us")
        reply = dict(code=0, result=dict(state=1, upgrade_firmware_version=app.VERSION,
                                         describe="secret", url="private"))
        self.assertEqual(self.simulate([robot], settings=reply), ("settings_metadata", 3))
        self.assertTrue(self.report["matches_target"])
        self.assertEqual(self.simulate([robot]), ("region_mismatch", 2))
        self.assertEqual(self.simulate([dict(robot, deviceSiteCode="eu")], settings=reply),
                         ("region_mismatch", 2))

    def test_settings_shapes(self):
        for fields, expected in [({}, "missing"), ({"result": None}, "null"),
                                 ({"result": []}, "empty_array"), ({"result": "secret"}, "string"),
                                 ({"result": ["private"]}, "array")]:
            reply = dict(code=0, data={"private": "secret"}, **fields)
            self.assertEqual(self.simulate([self.robot], settings=reply), ("settings_failed", 3))
            self.assertEqual(self.report["result_shape"], expected)
            self.assertEqual(self.report["data_shape"], "object")
            self.assertEqual(self.report["api_code"], 0)

    def test_settings_no_offer(self):
        robot = dict(self.robot, deviceSiteCode="us")
        self.assertEqual(self.simulate([robot], settings=dict(code=0, result=None)),
                         ("no_offer", 3))
        for reply in [dict(code=0), dict(code=-1, result=None), dict(code=False, result=None)]:
            self.assertEqual(self.simulate([robot], settings=reply), ("settings_failed", 3))

    def test_settings_errors(self):
        for reply, status in [(dict(code=-1, message="secret"), "settings_failed"),
                              (dict(code=0, result=dict(upgrade_firmware_version="private")),
                               "settings_version_unknown")]:
            self.assertEqual(self.simulate([self.robot], settings=reply), (status, 3))

    def test_account(self):
        self.assertEqual(self.simulate([self.robot]), ("matching_offer", 3))

    def test_login_failure(self):
        self.assertEqual(self.simulate([], {"code": -1, "message": "secretPassword"}),
                         ("login_failed", 1))

    def test_stop_before_offer(self):
        for change, status in [({"productId": "CX4"}, "no_matching_ax6"),
                               ({"deviceId": None}, "invalid_device_id"),
                               ({"deviceSiteCode": "eu"}, "region_mismatch"),
                               ({"firmwareVersion": "v01.02.03.04"}, "installed_version_mismatch")]:
            self.assertEqual(self.simulate([self.robot | change]), (status, 2))
        self.assertEqual(self.simulate([self.robot]*2), ("multiple_ax6", 2))

    def test_region_display(self):
        for raw, label in [("US","us"), (" AU ","au"), ("SG","sg"), ("apac","apac")]:
            self.assertEqual(self.simulate([self.robot | dict(deviceSiteCode=raw)]),
                             ("region_mismatch", 2))
            self.assertEqual(self.report["device_site"], label)

    def test_unknown_sites(self):
        for value in (None, "", "secret.example.org", ID, "secret", 33):
            self.assertEqual(self.simulate([self.robot | dict(deviceSiteCode=value)]),
                             ("site_unconfirmed", 2))
            self.assertIn(self.report["device_site"], ("missing", "unrecognised"))


class DownloadTests(unittest.TestCase):
    def fetch(self, url="https://files.narwaltech.com/file.npkg?secret", size=7,
              code=200, sign=None):
        details = {}
        with app.tempfile.TemporaryDirectory() as folder, \
                patch.object(app,"OUTPUT",folder+"/file.npkg"), \
                patch("http.client.HTTPSConnection") as factory:
            res = factory.return_value.getresponse.return_value
            res.status, res.length = code, size
            res.getheader.return_value = "identity"
            res.read.side_effect = [b"fixture", b""]
            result = app.save_package(dict(robotDownloadUrl=url, robotSign=sign), details)
            self.assertNotIn("secret",str(details))
            self.assertEqual(app.os.path.exists(app.OUTPUT),result=="downloaded_unverified")
            if result=="downloaded_unverified":
                self.assertEqual(details["sha256"], app.hashlib.sha256(b"fixture").hexdigest())
                self.assertEqual(app.os.stat(app.OUTPUT).st_mode & 0o777,0o600)
                factory.return_value.request.assert_called_once_with(
                    "GET","/file.npkg?secret",headers={"Accept-Encoding":"identity"})
            if result=="download_source_blocked":
                factory.assert_not_called()
            return result

    def test_save(self):
        self.assertEqual(self.fetch(),"downloaded_unverified")

    def test_no_partial_files(self):
        self.assertEqual(self.fetch(size=8),"incomplete_download")
        self.assertEqual(self.fetch(size=None),"invalid_package_size")
        self.assertEqual(self.fetch(code=302),"download_rejected")
        self.assertEqual(self.fetch(sign="0"*64),"digest_mismatch")

    def test_no_untrusted_host(self):
        for host in ("evilnarwal.com", "narwal.com.example.org", "user@files.narwal.com"):
            self.assertEqual(self.fetch("https://"+host+"/x.npkg"), "download_source_blocked")

    def test_gating(self):
        hit = OFFER | {"robotDownloadUrl": "https://files.narwaltech.com/file.npkg"}
        for site, version, expected in [("us",app.VERSION,False),("aus","v01.05.00.00",False),
                                       ("aus",app.VERSION,True)]:
            robot = AccountTests.robot | {"deviceSiteCode":site}
            with patch.object(app,"account_call",side_effect=[{"token":"private"},
                      {"deviceInfoList":[robot]}]), patch("getpass.getpass",side_effect=[
                      "private@example.org","secret"]), patch("http.client.HTTPSConnection") as factory, \
                      patch.object(app,"save_package",return_value="downloaded_unverified") as save:
                res = factory.return_value.getresponse.return_value
                res.status,res.length = 200,0
                res.read.return_value = json.dumps({"code":0,"result":{"data":hit | {
                    "robotVersion":version}}}).encode()
                details = {}
                status = app.authenticated(details,download=True)
                self.assertEqual(save.called,expected)
                self.assertEqual(status=="downloaded_unverified",expected)
                if site!="aus":
                    factory.assert_not_called()
