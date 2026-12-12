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

    def test_localized_message(self):
        self.assertIn("missing_value", app.error_details({"msg": "参数不能为空"})["error_hints"])

class AccountTests(unittest.TestCase):
    robot = dict(deviceId=ID, productId=app.PRODUCT, firmwareVersion=app.VERSION)

    def simulate(self, devices, login=None):
        replies = [login or dict(code=0, result=dict(token="secretToken", refresh_token="private")),
                   dict(code=0, result=dict(deviceInfoList=devices)), dict(code=0, result=OFFER)]
        with patch("sys.argv", ["check", "--account", "--region", "aus"]), \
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
                             [app.APP, app.APP, app.HOSTS["aus"]][:len(calls)])
            self.assertEqual([c.args[:2] for c in calls],
                             [("POST", app.LOGIN), ("GET", app.DEVICES), ("POST", app.PATH)][:len(calls)])
            self.assertNotIn("Auth-Token", calls[0].args[3])
            for call in calls[1:]:
                self.assertEqual(call.args[3]["Auth-Token"], "secretToken")
                self.assertNotIn("secretPassword", str(call))
            if len(calls) == 3:
                self.assertEqual(json.loads(calls[2].args[2])["device_id"], ID)
            return json.loads(out.getvalue())["status"], len(calls)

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
