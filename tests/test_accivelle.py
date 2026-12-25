"""Accivelle sync, against an in-memory stand-in. No network, no Keychain, made-up notes."""

import json
import plistlib
import tempfile
import threading
import unittest
import urllib.request
from datetime import date
from pathlib import Path
from unittest import mock

from daypaw import accivelle, service
from daypaw.accivelle import (LEFT_ALONE, SENT, AccivelleError, Keychain, Notes, SignIn, SignInNeeded,
                              ToolFailed, finished_notes, load_state, sync)
from daypaw.config import ConfigError, parse_config

D1, D2 = date(2026, 3, 2), date(2026, 3, 3)


def note(status="final", body="Did synthetic work", mine="PRIVATE THOUGHT"):
    return (f"---\ndate: x\ndaypaw_status: {status}\n---\n\n## Summary\n\n{body}\n\n"
            f"## Details\n\nwindows\n\n## My notes\n\n{mine}\n")


class FakeNotes:
    folder = "DayPaw"

    def __init__(self):
        self.there, self.calls, self.fail = {}, [], {}
        self.n = 0

    def _put(self, day, text):
        self.n += 1
        self.there[day] = (f"v{self.n}", text)
        return f"v{self.n}"

    def create(self, day, text):
        self.calls.append(("create", day))
        if day in self.fail:
            raise self.fail[day]
        if day in self.there:
            raise ToolFailed("CONFLICT")
        return self._put(day, text)

    def read(self, day):
        if day not in self.there:
            raise ToolFailed("NOT_FOUND")
        return self.there[day]

    def update(self, day, text, version):
        self.calls.append(("update", day))
        if day not in self.there:
            raise ToolFailed("NOT_FOUND")
        if self.there[day][0] != version:
            raise ToolFailed("CONFLICT")
        return self._put(day, text)


class SyncTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.vault = self.dir / "vault"
        self.vault.mkdir()
        self.state = self.dir / "state.json"
        self.notes = FakeNotes()

    def write(self, day, text):
        (self.vault / f"{day}.md").write_text(text, encoding="utf-8")

    def run_sync(self):
        return sync(self.notes, self.vault, self.state)

    def test_only_finished_daypaw_notes_without_my_notes(self):
        self.write(D1, note())
        self.write(D2, note(status="in-progress"))
        self.write("2026-03-04", note(status="needs-summary"))
        self.write("2026-03-05", "my own diary")
        self.write("Ideas", note())
        self.write("2026-99-99", note())
        self.assertEqual(list(self.run_sync()), ["2026-03-02"])
        text = self.notes.there[D1][1]
        self.assertIn("Did synthetic work", text)
        self.assertNotIn("PRIVATE THOUGHT", text)
        self.assertNotIn("My notes", text)

    def test_unchanged_is_not_sent_again_and_changes_are(self):
        self.write(D1, note())
        self.run_sync()
        self.assertEqual(self.run_sync(), {})
        self.write(D1, note(mine="another private thought"))
        self.assertEqual(self.run_sync(), {})
        self.assertEqual(self.notes.calls, [("create", D1)])
        self.write(D1, note(body="Better summary"))
        self.run_sync()
        self.assertIn("Better summary", self.notes.there[D1][1])

    def test_edits_and_deletions_in_accivelle_are_respected(self):
        self.write(D1, note())
        self.write(D2, note())
        self.run_sync()
        self.notes.there[D1] = ("edited", "my edit")
        del self.notes.there[D2]
        for body in ("Second", "Third"):
            self.write(D1, note(body=body))
            self.write(D2, note(body=body))
            self.run_sync()
        self.assertEqual(self.notes.there, {D1: ("edited", "my edit")})
        self.assertEqual({d["result"] for d in load_state(self.state)["days"].values()}, {LEFT_ALONE})

    def test_existing_note_is_never_overwritten(self):
        self.notes.there[D1] = ("v0", "written by hand")
        self.write(D1, note())
        self.assertEqual(self.run_sync()["2026-03-02"]["result"], LEFT_ALONE)
        self.assertEqual(self.notes.there[D1], ("v0", "written by hand"))

    def test_run_cut_off_after_sending_recovers(self):
        self.write(D1, note())
        self.run_sync()
        self.state.unlink()
        self.assertEqual(self.run_sync()["2026-03-02"], {
            "hash": mock.ANY, "version": "v1", "result": SENT})

    def test_one_refused_note_does_not_stop_the_rest(self):
        self.write(D1, note())
        self.write(D2, note())
        self.notes.fail[D1] = ToolFailed("CONTENT_TOO_LARGE")
        self.assertEqual(list(self.run_sync()), ["2026-03-03"])
        self.assertIn("CONTENT_TOO_LARGE", load_state(self.state)["problem"])
        self.assertTrue(load_state(self.state)["needs_you"])
        self.notes.fail.clear()
        self.assertEqual(list(self.run_sync()), ["2026-03-02"])
        self.assertIsNone(load_state(self.state)["problem"])
        self.assertFalse(load_state(self.state)["needs_you"])

    def test_connection_lost_midway_keeps_progress(self):
        self.write(D1, note())
        self.write(D2, note())
        self.notes.fail[D2] = AccivelleError("offline")
        with self.assertRaises(AccivelleError):
            self.run_sync()
        self.assertEqual(list(load_state(self.state)["days"]), ["2026-03-02"])

    def test_missing_folder_is_fine(self):
        self.assertEqual(list(finished_notes(self.dir / "none")), [])

    def test_state_and_log_hold_no_note_text(self):
        self.write(D1, note())
        lines = []
        sync(self.notes, self.vault, self.state, lines.append)
        self.assertNotIn("synthetic", self.state.read_text() + "".join(lines))


class MemoryKeys:
    def __init__(self, key=None):
        self.key = key

    def load(self):
        return self.key

    def save(self, key):
        self.key = key

    def delete(self):
        self.key = None


class FakeWeb:
    """Answers token and MCP requests the way Accivelle does."""

    def __init__(self, sse=False):
        self.sse, self.good, self.seen, self.refreshes = sse, "a1", [], 0
        self.dead = False

    def post(self, path, body, headers):
        self.seen.append((path, body, headers))
        if path == "/oauth/register":
            return 201, {}, b'{"client_id":"c1"}'
        if path == "/oauth/token":
            if self.dead:
                return 400, {}, b'{"error":"invalid_grant"}'
            self.refreshes += 1
            self.good = f"a{self.refreshes + 1}"
            return 200, {}, json.dumps({"access_token": self.good, "refresh_token": f"r{self.refreshes + 1}",
                                        "expires_in": 3600, "scope": "notes:read notes:write"}).encode()
        if headers["Authorization"] != "Bearer " + self.good:
            return 401, {}, b""
        msg = json.loads(body)
        if "id" not in msg:
            return 202, {}, b""
        result = {"content": [{"type": "text", "text": '{"version":"v1"}'}]} if msg["method"] == "tools/call" else {}
        text = json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": result})
        if self.sse:
            return 200, {"content-type": "text/event-stream"}, f"event: message\r\ndata: {text}\r\n\r\n".encode()
        return 200, {"content-type": "application/json"}, text.encode()


KEY = {"client_id": "c1", "access": "a1", "refresh": "r1", "until": 9_999_999_999}


class ProtocolTests(unittest.TestCase):
    def test_create_over_json_and_event_stream(self):
        for sse in (False, True):
            web = FakeWeb(sse)
            self.assertEqual(Notes(web, SignIn(web, MemoryKeys(dict(KEY))), "DayPaw").create(D1, "x"), "v1")
            call = json.loads(web.seen[-1][1])["params"]
            self.assertEqual(call, {"name": "create_note", "arguments": {"path": "DayPaw/2026-03-02.md", "content": "x"}})

    def test_expired_and_rejected_keys_are_renewed_and_saved(self):
        for key in ({**KEY, "until": 0}, {**KEY, "access": "stale"}):
            web, keys = FakeWeb(), MemoryKeys(key)
            Notes(web, SignIn(web, keys), "DayPaw").create(D1, "x")
            self.assertEqual((web.refreshes, keys.key["refresh"]), (1, "r2"))

    def test_cancelled_access_asks_to_reconnect(self):
        web = FakeWeb()
        web.dead = True
        with self.assertRaises(SignInNeeded):
            Notes(web, SignIn(web, MemoryKeys({**KEY, "until": 0})), "DayPaw").create(D1, "x")

    def test_sign_in_needs_the_right_state(self):
        web, keys = FakeWeb(), MemoryKeys()
        codes = []

        def browser(url):
            q = accivelle.parse_qs(accivelle.urlsplit(url).query)
            back = q["redirect_uri"][0]

            def visit():
                for state in ("wrong", q["state"][0]):
                    try:
                        with urllib.request.urlopen(f"{back}?code=ok&state={state}") as r:
                            codes.append(r.status)
                    except urllib.error.HTTPError as e:
                        codes.append(e.code)
                        e.close()
            t = threading.Thread(target=visit)
            t.start()
            self.addCleanup(t.join)

        SignIn(web, keys).connect(browser, wait=10)
        self.assertEqual(keys.key["access"], "a2")
        self.assertIn(b"code_verifier=", web.seen[-1][1])
        self.assertEqual(codes[0], 400)

    def test_nobody_approves(self):
        with self.assertRaises(AccivelleError):
            SignIn(FakeWeb(), MemoryKeys()).connect(lambda url: None, wait=0.1)


class SetupTests(unittest.TestCase):
    def test_key_is_not_on_the_command_line(self):
        key, runs = dict(KEY, access="TOPSECRET"), []

        def run(cmd, input=None, **_):
            runs.append((cmd, input))
            packed = runs[0][1].split('-w "')[1].split('"')[0]
            return mock.Mock(returncode=0, stdout=packed + "\n")

        with mock.patch.object(accivelle.subprocess, "run", run):
            Keychain().save(key)
        self.assertTrue(all("-w" not in " ".join(c) or c[-1] == "-w" for c, _ in runs))

    def test_config_folder(self):
        self.assertEqual(parse_config({}).accivelle["folder"], "DayPaw")
        self.assertEqual(parse_config({"accivelle": {"folder": "Work/Day log"}}).accivelle["folder"], "Work/Day log")
        for bad in ("", "../x", ".hidden", "/x", "x/", "a//b", 3):
            with self.assertRaises(ConfigError):
                parse_config({"accivelle": {"folder": bad}})

    def test_background_job_only_syncs(self):
        p = plistlib.loads(service.build_sync_plist("/py", Path("/data")))
        self.assertEqual(p["ProgramArguments"][-1], "sync")
        self.assertEqual(p["Label"], "com.daypaw.accivelle")


class NeedsYouTests(unittest.TestCase):
    """A short time offline is normal; a lost sign-in or a day without a sync is not."""

    def run_failing(self, error, last_sync):
        import time
        from daypaw import cli, netguard
        from daypaw.paths import Paths

        with tempfile.TemporaryDirectory() as tmp:
            paths = Paths(Path(tmp))
            accivelle.save_state(paths.accivelle, {"days": {}, "connected": True, "last_sync": time.time() - last_sync})
            with mock.patch.object(netguard, "install", return_value=[]), \
                    mock.patch.object(accivelle, "sync", side_effect=error), mock.patch.object(cli, "_say"):
                self.assertEqual(cli.cmd_sync(None, paths), 1)
            return load_state(paths.accivelle)["needs_you"]

    def test_needs_you(self):
        self.assertFalse(self.run_failing(AccivelleError("offline"), 3600))
        self.assertTrue(self.run_failing(AccivelleError("offline"), 90000))
        self.assertTrue(self.run_failing(SignInNeeded("x"), 60))


if __name__ == "__main__":
    unittest.main()
