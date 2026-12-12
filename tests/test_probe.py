"""Runs probe.py against a local fake provider: python3 -m unittest discover tests"""
import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import probe  # noqa: E402

LISTED = ["vendor/good", "vendor/gone", "vendor/busy", "vendor/new-1", "other/x",
          "vendor/paid", "vendor/free-chat-2.5", "vendor/free-embed-1b"]
NGC = {"params": {}, "resultTotal": 3, "results": [{"groupValue": "ENDPOINT", "resources": [
    {"resourceId": "org/good", "name": "good", "labels": [{"key": "general", "values": ["Free Endpoint"]}]},
    {"resourceId": "org/free-chat-2_5", "name": "free-chat-2_5", "labels": [{"key": "general", "values": ["Free Endpoint"]}]},
    {"resourceId": "org/free-embed-1b", "name": "free-embed-1b", "labels": [{"key": "general", "values": ["Free Endpoint"]}]},
]}]}
GEMINI_LISTED = ["gemini-9-flash", "gemini-9-flash-image", "gemini-8-flash"]


class Fake(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, code, body):
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path.startswith("/ngc"):
            return self.reply(200, NGC)
        if self.path == "/v1/models":
            return self.reply(200, {"data": [{"id": m} for m in LISTED]})
        if self.path.startswith("/v1beta/models"):
            return self.reply(200, {"models": [{"name": f"models/{m}", "supportedGenerationMethods": ["generateContent"]}
                                               for m in GEMINI_LISTED]})
        self.reply(404, {})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/v1/chat/completions" and "Authorization" not in self.headers:
            if body["model"] == "vendor/retired":
                return self.reply(410, {"detail": "The model 'vendor/retired' has reached its end of life"})
            return self.reply(401, {"detail": "Authentication required"})
        if self.path == "/v1/chat/completions":
            model = body["model"]
            if model == "vendor/good":
                return self.reply(200, {"choices": [{"message": {"content": "OK"}}]})
            if model == "vendor/busy":
                return self.reply(429, {"error": {"message": "slow down"}})
            return self.reply(404, {"detail": "Function not found"})
        if self.path == "/v1beta/models/gemini-8-flash:generateContent":
            return self.reply(200, {"candidates": [{"content": {"parts": [{"text": "OK"}]}}]})
        self.reply(404, {"error": {"message": "not found"}})


class ProbeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), Fake)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{cls.server.server_port}"
        cls.catalog = {"schemaVersion": 1, "updatedAt": "", "providers": {
            "OPENAI_LIKE": {"label": "X", "format": "openai", "baseUrl": f"{base}/v1", "keyEnv": "FAKE_KEY",
                            "discover": ["vendor/"], "recommended": "vendor/gone",
                            "models": [{"id": "vendor/gone"}, {"id": "vendor/busy"}, {"id": "vendor/good"}]},
            "GEM": {"label": "G", "format": "gemini", "baseUrl": base, "keyEnv": "FAKE_KEY",
                    "discover": ["flash"], "recommended": "",
                    "models": [{"id": "gemini-9-flash"}, {"id": "gemini-8-flash"}]},
            "NOKEY": {"label": "N", "format": "openai", "baseUrl": f"{base}/v1", "keyEnv": "UNSET_KEY_FOR_TEST",
                      "recommended": "keep-me", "models": [{"id": "a", "status": "unknown"}]},
            "PUBLIC": {"label": "P", "format": "openai", "baseUrl": f"{base}/v1", "keyEnv": "UNSET_KEY_FOR_TEST",
                       "publicCheck": True, "discover": ["vendor/new"], "recommended": "vendor/retired",
                       "models": [{"id": "vendor/retired"}, {"id": "vendor/typo"}, {"id": "vendor/good"}]},
            "FREECAT": {"label": "F", "format": "openai", "baseUrl": f"{base}/v1", "keyEnv": "UNSET_KEY_FOR_TEST",
                        "publicCheck": True, "freeCatalogUrl": f"{base}/ngc", "discover": [], "recommended": "vendor/paid",
                        "models": [{"id": "vendor/paid"}, {"id": "vendor/good"}]},
        }}
        probe.PAUSE_SEC = 0
        probe.time.sleep = lambda s: None
        os.environ["FAKE_KEY"] = "k"
        os.environ.pop("UNSET_KEY_FOR_TEST", None)
        cls.path = os.path.join(tempfile.mkdtemp(), "models.json")
        with open(cls.path, "w") as f:
            json.dump(cls.catalog, f)
        sys.argv = ["probe.py", cls.path]
        probe.main()
        with open(cls.path) as f:
            cls.result = json.load(f)["providers"]

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def status(self, provider, model):
        return next(m for m in self.result[provider]["models"] if m["id"] == model)

    def test_statuses(self):
        self.assertEqual("ok", self.status("OPENAI_LIKE", "vendor/good")["status"])
        self.assertEqual("fail", self.status("OPENAI_LIKE", "vendor/gone")["status"])
        self.assertIn("Function not found", self.status("OPENAI_LIKE", "vendor/gone")["reason"])
        self.assertEqual("busy", self.status("OPENAI_LIKE", "vendor/busy")["status"])

    def test_recommended_is_first_ok_in_list_order(self):
        self.assertEqual("vendor/good", self.result["OPENAI_LIKE"]["recommended"])
        self.assertEqual("gemini-8-flash", self.result["GEM"]["recommended"])

    def test_discovered_new_matching_models(self):
        self.assertEqual(["vendor/free-chat-2.5", "vendor/free-embed-1b", "vendor/new-1", "vendor/paid"], self.result["OPENAI_LIKE"]["discovered"])
        self.assertEqual([], self.result["GEM"]["discovered"])  # the image model is filtered out

    def test_listed_flag(self):
        self.assertTrue(self.status("OPENAI_LIKE", "vendor/good")["listed"])

    def test_provider_without_key_is_untouched(self):
        self.assertEqual(self.catalog["providers"]["NOKEY"], self.result["NOKEY"])

    def test_keyless_public_check(self):
        self.assertEqual("fail", self.status("PUBLIC", "vendor/retired")["status"])
        self.assertIn("end of life", self.status("PUBLIC", "vendor/retired")["reason"])
        self.assertEqual("fail", self.status("PUBLIC", "vendor/typo")["status"])
        self.assertEqual("unknown", self.status("PUBLIC", "vendor/good")["status"])
        self.assertEqual("vendor/good", self.result["PUBLIC"]["recommended"])
        self.assertEqual(["vendor/new-1"], self.result["PUBLIC"]["discovered"])

    def test_free_catalog(self):
        self.assertEqual("fail", self.status("FREECAT", "vendor/paid")["status"])
        self.assertFalse(self.status("FREECAT", "vendor/paid")["free"])
        self.assertTrue(self.status("FREECAT", "vendor/good")["free"])
        self.assertEqual("unknown", self.status("FREECAT", "vendor/good")["status"])
        self.assertEqual("vendor/good", self.result["FREECAT"]["recommended"])
        # new free chat model found (2.5 vs 2_5 spelling), embeddings left out
        self.assertEqual(["vendor/free-chat-2.5"], self.result["FREECAT"]["discovered"])

    def test_slug_matches_ngc_names(self):
        self.assertEqual(probe.slug("z-ai/glm-5.3-flash"), probe.slug("glm-5-3-flash"))
        self.assertEqual(probe.slug("moonshotai/kimi-k3.1-pro"), probe.slug("kimi-k3_1-pro"))


if __name__ == "__main__":
    unittest.main()
