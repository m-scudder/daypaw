"""Nothing leaves the machine except finished notes, to Accivelle only.

1. Static: only llm.py (Ollama) and accivelle.py may use networking modules.
2. Runtime: the audit-hook guard blocks every non-loopback connection and DNS
   lookup *before* it happens. Each check runs in a child Python process,
   because audit hooks cannot be removed. Blocked targets are reserved
   documentation addresses (192.0.2.x / example.invalid), and the guard
   raises before any packet is sent.
"""

import ast
import subprocess
import sys
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PKG = ROOT / "daypaw"
NETWORK_MODULES = {"socket", "ssl", "http", "urllib", "ftplib", "smtplib", "poplib", "imaplib",
                   "telnetlib", "xmlrpc", "socketserver", "asyncio", "requests", "httpx", "aiohttp",
                   "websocket", "websockets", "webbrowser", "nntplib"}
ALLOWED = {"llm.py": {"http"}, "netguard.py": {"socket"}, "accivelle.py": {"http", "socket", "ssl"}}


PURE_PARSERS = {"urllib.parse"}  # string parsing only, no connections


def _top(name: str) -> str:
    return name if name in PURE_PARSERS else name.split(".")[0]


def imported_modules(path: Path) -> set:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names |= {_top(a.name) for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            names.add(_top(node.module))
    return names


def run_child(code: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-c", textwrap.dedent(code)], cwd=ROOT,
                          capture_output=True, text=True, timeout=60)


class StaticNetworkTests(unittest.TestCase):
    def test_only_allowed_modules_use_networking(self):
        for path in PKG.rglob("*.py"):
            used = imported_modules(path) & NETWORK_MODULES
            allowed = ALLOWED.get(path.name, set())
            with self.subTest(file=str(path.relative_to(ROOT))):
                self.assertLessEqual(used, allowed, f"unexpected network import(s): {used - allowed}")

    def test_no_third_party_imports(self):
        stdlib = getattr(sys, "stdlib_module_names", None)
        if stdlib is None:
            self.skipTest("needs Python 3.10")
        for path in PKG.rglob("*.py"):
            for name in imported_modules(path):
                with self.subTest(file=path.name, module=name):
                    self.assertTrue(name.split(".")[0] in stdlib or name == "daypaw", name)


class RuntimeGuardTests(unittest.TestCase):
    def test_offline_mode_blocks_sockets_dns_and_urls(self):
        res = run_child("""
            import socket, urllib.request
            from daypaw import netguard
            netguard.install(netguard.OFFLINE)
            results = []
            for name, fn in [
                ("socket", lambda: socket.socket(socket.AF_INET, socket.SOCK_STREAM)),
                ("dns", lambda: socket.getaddrinfo("example.invalid", 80)),
                ("url", lambda: urllib.request.urlopen("http://192.0.2.1/", timeout=1)),
                ("loopback", lambda: socket.create_connection(("127.0.0.1", 9), timeout=1)),
            ]:
                try:
                    fn(); results.append(name + ":ALLOWED")
                except PermissionError:
                    results.append(name + ":blocked")
                except OSError as e:
                    results.append(name + ":oserror")
            print(",".join(results))
        """)
        self.assertEqual(res.stdout.strip(), "socket:blocked,dns:blocked,url:blocked,loopback:blocked", res.stderr)

    def test_loopback_mode_allows_only_local_addresses(self):
        res = run_child("""
            import socket, http.server, threading, http.client
            from daypaw import netguard
            srv = http.server.HTTPServer(("127.0.0.1", 0), http.server.BaseHTTPRequestHandler)
            port = srv.server_address[1]
            netguard.install(netguard.LOOPBACK)
            out = []
            s = socket.create_connection(("127.0.0.1", port), timeout=2); s.close(); out.append("local:ok")
            for name, fn in [
                ("remote", lambda: socket.create_connection(("192.0.2.1", 80), timeout=1)),
                ("dns", lambda: socket.getaddrinfo("example.invalid", 80)),
                ("http", lambda: http.client.HTTPConnection("192.0.2.1", 80, timeout=1).connect()),
            ]:
                try:
                    fn(); out.append(name + ":ALLOWED")
                except PermissionError:
                    out.append(name + ":blocked")
            srv.server_close()
            print(",".join(out))
        """)
        self.assertEqual(res.stdout.strip(), "local:ok,remote:blocked,dns:blocked,http:blocked", res.stderr)

    def test_accivelle_mode_reaches_only_its_pinned_addresses(self):
        res = run_child("""
            import socket
            from daypaw import netguard
            from daypaw.netguard import NetworkBlocked, make_hook
            for mode in (netguard.ACCIVELLE, netguard.ACCIVELLE_SIGN_IN):
                hook = make_hook(mode, [], ["192.0.2.7"])
                out = []
                for name, event, args in [
                    ("pinned", "socket.connect", (None, ("192.0.2.7", 443))),
                    ("other-port", "socket.connect", (None, ("192.0.2.7", 80))),
                    ("other-ip", "socket.connect", (None, ("192.0.2.8", 443))),
                    ("dns", "socket.getaddrinfo", ("example.invalid", 443, 0, 0, 0)),
                    ("dns-host", "socket.getaddrinfo", (netguard.ACCIVELLE_HOST, 443, 0, 0, 0)),
                    ("local", "socket.connect", (None, ("127.0.0.1", 80))),
                    ("listen-all", "socket.bind", (None, ("0.0.0.0", 0))),
                    ("listen-local", "socket.bind", (None, ("127.0.0.1", 0))),
                    ("url", "urllib.Request", ("https://192.0.2.7/", None, {}, "GET")),
                ]:
                    try:
                        hook(event, args); out.append(name)
                    except NetworkBlocked:
                        pass
                print(mode, ",".join(out))
            for mode in (netguard.OFFLINE, netguard.LOOPBACK):  # pinning means nothing elsewhere
                try:
                    make_hook(mode, [], ["192.0.2.7"])("socket.connect", (None, ("192.0.2.7", 443))); print("ALLOWED")
                except NetworkBlocked:
                    pass
        """)
        self.assertEqual(res.stdout.split("\n")[:-1], [
            "accivelle pinned", "accivelle-sign-in pinned,local,listen-local"], res.stderr)

    def test_accivelle_mode_without_internet_reaches_nothing(self):
        res = run_child("""
            import socket
            from daypaw import netguard
            def down(*a, **k): raise socket.gaierror("offline")
            real, socket.getaddrinfo = socket.getaddrinfo, down
            print(netguard.install(netguard.ACCIVELLE))
            socket.getaddrinfo = real
            try:
                socket.socket(socket.AF_INET); print("ALLOWED")
            except PermissionError:
                print("blocked")
        """)
        self.assertEqual(res.stdout.split(), ["[]", "blocked"], res.stderr)

    def test_subprocess_allow_list(self):
        res = run_child("""
            import subprocess, sys
            from daypaw import netguard
            netguard.install(netguard.OFFLINE, [sys.executable])
            out = []
            r = subprocess.run([sys.executable, "-c", "print(1)"], capture_output=True, text=True)
            out.append("allowed:" + r.stdout.strip())
            try:
                subprocess.run(["/usr/bin/curl", "--version"], capture_output=True)
                out.append("curl:ALLOWED")
            except PermissionError:
                out.append("curl:blocked")
            print(",".join(out))
        """)
        self.assertEqual(res.stdout.strip(), "allowed:1,curl:blocked", res.stderr)

    def test_report_commands_run_with_guard(self):
        res = run_child("""
            import os, tempfile, socket
            os.environ["DAYPAW_DATA_DIR"] = tempfile.mkdtemp()
            from daypaw.cli import main
            assert main(["today"]) == 0
            try:
                socket.socket(socket.AF_INET); print("ALLOWED")
            except PermissionError:
                print("blocked")
        """)
        self.assertTrue(res.stdout.strip().endswith("blocked"), res.stdout + res.stderr)


if __name__ == "__main__":
    unittest.main()
