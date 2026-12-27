"""Local summary against a fake Ollama server on 127.0.0.1 (synthetic replies)."""

import http.server
import json
import threading
import unittest

from daypaw import llm
from daypaw.llm import LLMError, OllamaClient, choose_model, is_cloud_model


class FakeOllama(http.server.BaseHTTPRequestHandler):
    models = [
        {"name": "nomic-embed-text:latest"},
        {"name": "gpt-oss:120b-cloud", "remote_host": "https://ollama.com:443", "remote_model": "gpt-oss:120b"},
        {"name": "qwen2.5:32b"},
        {"name": "gpt-oss:20b"},
    ]
    received = []
    redirect = False

    def log_message(self, *args):
        pass

    def _send(self, code, obj, headers=None):
        body = json.dumps(obj).encode()
        self.send_response(code)
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.redirect:
            return self._send(302, {}, {"Location": "http://192.0.2.1/"})
        if self.path == "/api/version":
            return self._send(200, {"version": "0.0-test"})
        if self.path == "/api/tags":
            return self._send(200, {"models": self.models})
        self._send(404, {"error": "not found"})

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(length))
        FakeOllama.received.append(body)
        if body.get("model") == "missing":
            return self._send(404, {"error": "model 'missing' not found"})
        self._send(200, {"message": {"role": "assistant", "content": "  Synthetic summary.  "}})


class LLMTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = http.server.HTTPServer(("127.0.0.1", 0), FakeOllama)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        FakeOllama.received.clear()
        FakeOllama.redirect = False

    def settings(self, **kw):
        base = {"ollama_host": "127.0.0.1", "ollama_port": self.port, "model": "auto",
                "start_ollama_if_needed": False}
        base.update(kw)
        return base

    def test_refuses_non_loopback_hosts(self):
        for host in ("192.0.2.1", "example.com", "0.0.0.0", "10.0.0.5"):
            with self.subTest(host=host), self.assertRaises(LLMError):
                OllamaClient(host, 11434)
        OllamaClient("localhost", 1)
        OllamaClient("::1", 1)

    def test_auto_model_skips_cloud_and_embedding_models(self):
        self.assertEqual(choose_model(FakeOllama.models), "gpt-oss:20b")
        self.assertTrue(is_cloud_model(FakeOllama.models[1]))
        self.assertTrue(is_cloud_model({"name": "kimi-k2:1t-cloud"}))
        with self.assertRaises(LLMError):
            choose_model([{"name": "x-cloud"}])

    def test_summarize_end_to_end(self):
        model, text = llm.summarize("PROMPT", "SYSTEM", self.settings())
        self.assertEqual((model, text), ("gpt-oss:20b", "Synthetic summary."))
        sent = FakeOllama.received[0]
        self.assertFalse(sent["stream"])
        self.assertEqual([m["role"] for m in sent["messages"]], ["system", "user"])
        self.assertEqual(sent["think"], "low")
        self.assertLess(sent["options"]["num_predict"], sent["options"]["num_ctx"])  # can't run on
        OllamaClient("127.0.0.1", self.port).chat("llama3.2", "S", "P")
        self.assertNotIn("think", FakeOllama.received[-1])  # others may refuse the setting
        self.assertEqual(sent["messages"][1]["content"], "PROMPT")

    def test_explicit_cloud_model_refused(self):
        with self.assertRaises(LLMError) as cm:
            llm.summarize("P", "S", self.settings(model="gpt-oss:120b-cloud"))
        self.assertIn("cloud", str(cm.exception))
        self.assertEqual(FakeOllama.received, [])

    def test_missing_model_gives_pull_hint(self):
        with self.assertRaises(LLMError) as cm:
            llm.summarize("P", "S", self.settings(model="llama9"))
        self.assertIn("ollama pull llama9", str(cm.exception))

    def test_redirect_is_refused(self):
        FakeOllama.redirect = True
        with self.assertRaises(LLMError):
            OllamaClient("127.0.0.1", self.port).list_models()

    def test_not_running_and_not_allowed_to_start(self):
        client = OllamaClient("127.0.0.1", 9)  # discard port: nothing listens
        self.assertFalse(client.is_running())
        with self.assertRaises(LLMError):
            with llm.LocalServer(client, allow_start=False):
                pass


if __name__ == "__main__":
    unittest.main()
