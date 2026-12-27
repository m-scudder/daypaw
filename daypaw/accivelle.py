"""Copy finished daily and weekly notes to Accivelle (the owner's own notes app).

This is the only part of DayPaw that reaches the internet. It runs in its own
process (`daypaw sync`), where netguard allows one host and nothing else.

- Only finished notes (`daypaw_status: final`), and today's or this week's once you
  have run `daypaw summarize` or `daypaw week`, are sent, without "My notes".
- Only `<folder>/YYYY-MM-DD.md` and `<folder>/Weekly/YYYY-Www.md` are ever read or
  written in Accivelle.
- A note that was edited or deleted in Accivelle is left alone. An empty one is filled in.
- The sign-in key lives in the macOS Keychain, never in a file or the log.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import http.client
import http.server
import json
import os
import re
import secrets
import socket
import ssl
import subprocess
import time
from datetime import date, datetime
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import parse_qs, urlencode, urlsplit

from .netguard import ACCIVELLE_HOST
from .obsidian import FINAL, IN_PROGRESS, MY_NOTES, STATUS_KEY, WEEKLY, read_existing, write_atomic

ORIGIN = f"https://{ACCIVELLE_HOST}"
SCOPES = "notes:read notes:write offline_access"
SECURITY = "/usr/bin/security"
OPEN = "/usr/bin/open"
KEYCHAIN_SERVICE = "DayPaw Accivelle"
PROTOCOL = "2025-06-18"
TIMEOUT = 30
MAX_REPLY = 8 * 1024 * 1024


class AccivelleError(Exception):
    """Something went wrong; the next run tries again."""


class SignInNeeded(AccivelleError):
    """Accivelle no longer accepts the saved key."""


class ToolFailed(AccivelleError):
    def __init__(self, code: str, message: str = ""):
        super().__init__(f"{code}: {message}" if message else code)
        self.code = code


# -- HTTP --------------------------------------------------------------------

class PinnedHTTPS(http.client.HTTPSConnection):
    """HTTPS to addresses looked up before the network guard was switched on.
    The certificate must still be valid for the host name."""

    def __init__(self, host: str, addresses, timeout: float = TIMEOUT):
        context = ssl.create_default_context()
        super().__init__(host, 443, timeout=timeout, context=context)
        self._tls, self._addresses = context, list(addresses)

    def connect(self):
        error: Optional[OSError] = None
        for ip in self._addresses:
            try:
                sock = socket.create_connection((ip, 443), self.timeout)
            except PermissionError:
                raise
            except OSError as e:
                error = e
                continue
            self.sock = self._tls.wrap_socket(sock, server_hostname=self.host)
            return
        raise error or OSError("no address for Accivelle")


class Http:
    """One request per connection. Redirects are never followed."""

    def __init__(self, connect: Callable[[], http.client.HTTPConnection]):
        self._connect = connect

    def post(self, path: str, body: bytes, headers: dict) -> tuple:
        conn = self._connect()
        try:
            conn.request("POST", path, body=body, headers={"User-Agent": "DayPaw", **headers})
            reply = conn.getresponse()
            data = reply.read(MAX_REPLY + 1)
            if len(data) > MAX_REPLY:
                raise AccivelleError("Accivelle's reply was too large")
            return reply.status, {k.lower(): v for k, v in reply.getheaders()}, data
        except PermissionError:
            raise
        except (OSError, http.client.HTTPException) as e:
            raise AccivelleError(f"Could not reach Accivelle ({type(e).__name__})") from None
        finally:
            conn.close()


def _json(data: bytes) -> dict:
    try:
        value = json.loads(data)
    except ValueError:
        value = None
    if not isinstance(value, dict):
        raise AccivelleError("Accivelle sent a reply DayPaw doesn't understand")
    return value


# -- the key, in the Keychain ------------------------------------------------

class Keychain:
    """Written through stdin, so the key never shows in the process list."""

    def load(self) -> Optional[dict]:
        r = subprocess.run([SECURITY, "find-generic-password", "-s", KEYCHAIN_SERVICE, "-a", ACCIVELLE_HOST, "-w"],
                           capture_output=True, text=True)
        if r.returncode == 44:  # errSecItemNotFound
            return None
        if r.returncode != 0:
            raise AccivelleError("The Keychain is locked or refused access")
        try:
            return json.loads(base64.b64decode(r.stdout.strip(), validate=True))
        except ValueError:
            return None

    def save(self, key: dict) -> None:
        packed = base64.b64encode(json.dumps(key, separators=(",", ":")).encode()).decode()
        command = f'add-generic-password -U -s "{KEYCHAIN_SERVICE}" -a "{ACCIVELLE_HOST}" -w "{packed}"\n'
        if len(command) > 4000:  # `security -i` reads lines of up to 4096 characters
            raise AccivelleError("The sign-in key is too long for the Keychain tool")
        subprocess.run([SECURITY, "-i"], input=command, capture_output=True, text=True)
        if self.load() != key:
            raise AccivelleError("Could not save the sign-in key in the Keychain")

    def delete(self) -> None:
        subprocess.run([SECURITY, "delete-generic-password", "-s", KEYCHAIN_SERVICE, "-a", ACCIVELLE_HOST],
                       capture_output=True, text=True)


# -- sign-in -----------------------------------------------------------------

class SignIn:
    """OAuth with PKCE: the owner approves DayPaw in their own browser."""

    def __init__(self, web: Http, keys, origin: str = ORIGIN):
        self.web, self.keys, self.origin = web, keys, origin

    def _token(self, fields: dict, client_id: str) -> dict:
        body = urlencode({**fields, "client_id": client_id, "resource": self.origin + "/mcp"}).encode()
        status, _, data = self.web.post("/oauth/token", body, {
            "Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"})
        if status in (400, 401):
            try:
                code = str(json.loads(data).get("error", ""))
            except (ValueError, AttributeError):
                code = ""
            if code in ("invalid_grant", "invalid_client", "unauthorized_client"):
                raise SignInNeeded("Accivelle no longer accepts DayPaw's sign-in. Run `daypaw connect`.")
        if status != 200:
            raise AccivelleError(f"Accivelle refused the sign-in request (HTTP {status})")
        return _json(data)

    def _keep(self, reply: dict, client_id: str, old_refresh: str = "") -> dict:
        access, refresh = reply.get("access_token"), reply.get("refresh_token") or old_refresh
        if not access or not refresh:
            raise AccivelleError("Accivelle did not give DayPaw a lasting sign-in")
        key = {"client_id": client_id, "access": access, "refresh": refresh,
               "until": int(time.time()) + int(reply.get("expires_in") or 3600)}
        self.keys.save(key)
        return key

    def access_token(self, renew: bool = False) -> str:
        key = self.keys.load()
        if not key:
            raise SignInNeeded("DayPaw isn't connected to Accivelle. Run `daypaw connect`.")
        if renew or key["until"] - time.time() < 60:
            reply = self._token({"grant_type": "refresh_token", "refresh_token": key["refresh"]}, key["client_id"])
            key = self._keep(reply, key["client_id"], key["refresh"])
        return key["access"]

    def connect(self, open_browser: Callable[[str], None], wait: float = 900) -> None:
        verifier, state = secrets.token_urlsafe(48), secrets.token_urlsafe(32)
        with _Callback(state, self.origin) as callback:
            status, _, data = self.web.post("/oauth/register", json.dumps({
                "client_name": "DayPaw", "redirect_uris": [callback.address],
                "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"],
                "token_endpoint_auth_method": "none"}).encode(),
                {"Content-Type": "application/json", "Accept": "application/json"})
            if status not in (200, 201):
                raise AccivelleError(f"Accivelle refused to register DayPaw (HTTP {status})")
            client_id = str(_json(data).get("client_id") or "")
            challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
            open_browser(self.origin + "/authorize?" + urlencode({
                "response_type": "code", "client_id": client_id, "redirect_uri": callback.address,
                "scope": SCOPES, "state": state, "code_challenge": challenge,
                "code_challenge_method": "S256", "resource": self.origin + "/mcp"}))
            code = callback.wait(wait)
            reply = self._token({"grant_type": "authorization_code", "code": code,
                                 "redirect_uri": callback.address, "code_verifier": verifier}, client_id)
        if "notes:write" not in str(reply.get("scope") or SCOPES).split():
            raise AccivelleError("DayPaw was allowed to read but not to add notes. "
                                 "Run `daypaw connect` again and keep \"Add and edit notes\" ticked.")
        self._keep(reply, client_id)

    def disconnect(self) -> bool:
        """Forget the key here, and ask Accivelle to cancel it. False if Accivelle didn't confirm."""
        key = self.keys.load()
        self.keys.delete()
        if not key:
            return True
        try:
            status, _, _ = self.web.post("/oauth/token", urlencode({
                "token": key["refresh"], "token_type_hint": "refresh_token",
                "client_id": key["client_id"]}).encode(),
                {"Content-Type": "application/x-www-form-urlencoded"})
            return status == 200
        except AccivelleError:
            return False


class _Callback:
    """Listens on 127.0.0.1 for the browser coming back from Accivelle."""

    def __init__(self, state: str, issuer: str):
        self.answer: Optional[dict] = None
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            timeout = 10

            def do_GET(self):
                url = urlsplit(self.path)
                q = {k: v[0] for k, v in parse_qs(url.query).items()}
                good = (url.path == "/callback" and hmac.compare_digest(q.get("state", "").encode(), state.encode())
                        and q.get("iss", issuer) == issuer and ("code" in q or "error" in q))
                if good:
                    outer.answer = q
                text = ("DayPaw is finishing the connection. You can close this tab." if good and "code" in q
                        else "DayPaw was not connected. You can close this tab.").encode()
                self.send_response(200 if good else 400)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.send_header("Content-Length", str(len(text)))
                self.end_headers()
                self.wfile.write(text)

            def log_message(self, *_):  # the address holds a one-time code
                pass

        self._server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        self.address = f"http://127.0.0.1:{self._server.server_address[1]}/callback"

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self._server.server_close()

    def wait(self, seconds: float) -> str:
        deadline = time.monotonic() + seconds
        while self.answer is None:
            left = deadline - time.monotonic()
            if left <= 0:
                raise AccivelleError("Nobody approved DayPaw in the browser in time. Run `daypaw connect` again.")
            self._server.timeout = min(left, 5)
            self._server.handle_request()
        if "code" not in self.answer:
            raise AccivelleError("DayPaw was not allowed to connect.")
        return self.answer["code"]


# -- notes -------------------------------------------------------------------

class Notes:
    """Accivelle's note tools, limited to DayPaw's own notes. A note's name is
    '2026-03-02', or 'Weekly/2026-W10'."""

    def __init__(self, web: Http, sign_in: SignIn, folder: str):
        self.web, self.sign_in, self.folder = web, sign_in, folder
        self._session: Optional[str] = None
        self._ready = False
        self._id = 0

    def path(self, name: str) -> str:
        return f"{self.folder}/{name}.md"

    def create(self, name: str, text: str) -> str:
        return str(self._tool("create_note", {"path": self.path(name), "content": text})["version"])

    def read(self, name: str) -> tuple:
        r = self._tool("read_note", {"path": self.path(name)})
        return str(r["version"]), str(r["content"])

    def update(self, name: str, text: str, version: str) -> str:
        return str(self._tool("update_note", {"path": self.path(name), "content": text,
                                              "expectedVersion": version})["version"])

    def _rpc(self, method: str, params: dict, notify: bool = False) -> dict:
        self._id += 1
        message = {"jsonrpc": "2.0", "method": method, "params": params}
        if not notify:
            message["id"] = self._id
        for attempt in (0, 1):
            headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
                       "Authorization": "Bearer " + self.sign_in.access_token(renew=attempt == 1)}
            if self._ready or notify:
                headers["MCP-Protocol-Version"] = PROTOCOL
            if self._session:
                headers["Mcp-Session-Id"] = self._session
            status, reply_headers, data = self.web.post("/mcp", json.dumps(message).encode(), headers)
            if status != 401:
                break
        if status == 401:
            raise SignInNeeded("Accivelle no longer accepts DayPaw's sign-in. Run `daypaw connect`.")
        if status == 403:
            raise SignInNeeded("DayPaw isn't allowed to add notes. Run `daypaw connect` again.")
        if status not in (200, 202):
            raise AccivelleError(f"Accivelle answered with HTTP {status}")
        self._session = reply_headers.get("mcp-session-id") or self._session
        if notify:
            return {}
        if reply_headers.get("content-type", "").startswith("text/event-stream"):
            answer = self._from_stream(data)
        else:
            answer = _json(data)
        if "error" in answer or not isinstance(answer.get("result"), dict):
            raise AccivelleError(f"Accivelle could not do {method}")
        return answer["result"]

    def _from_stream(self, data: bytes) -> dict:
        for event in re.split(r"\r?\n\r?\n", data.decode("utf-8", "replace")):
            text = "\n".join(l[5:].removeprefix(" ") for l in event.splitlines() if l.startswith("data:"))
            if not text:
                continue
            message = _json(text.encode())
            if message.get("id") == self._id:
                return message
        raise AccivelleError("Accivelle's reply was incomplete")

    def _tool(self, name: str, args: dict) -> dict:
        if not self._ready:
            self._rpc("initialize", {"protocolVersion": PROTOCOL, "capabilities": {},
                                     "clientInfo": {"name": "DayPaw", "version": "1"}})
            self._rpc("notifications/initialized", {}, notify=True)
            self._ready = True
        result = self._rpc("tools/call", {"name": name, "arguments": args})
        try:
            data = json.loads(result["content"][0]["text"])
        except (KeyError, IndexError, TypeError, ValueError):
            data = None
        if not isinstance(data, dict):
            raise AccivelleError(f"Accivelle could not do {name}")
        if result.get("isError"):
            raise ToolFailed(str(data.get("code") or "ERROR"), str(data.get("message") or ""))
        return data


# -- what to send ------------------------------------------------------------

def note_to_send(path: Path) -> Optional[str]:
    """A DayPaw note that is finished, or was summarized early, without the owner's "My notes"."""
    status, _, ours, summary = read_existing(path)
    if not ours or not (status == FINAL or (status == IN_PROGRESS and summary)):
        return None
    return path.read_text(encoding="utf-8").split("\n" + MY_NOTES, 1)[0].rstrip() + "\n"


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def fingerprint(text: str) -> str:
    """Changes when the note should be sent again. Today's note is refreshed every
    30 minutes, so until the day is over only a new summary counts."""
    if f"\n{STATUS_KEY}: {IN_PROGRESS}\n" in text.split("\n---", 1)[0] + "\n":
        text = IN_PROGRESS + text.split("\n## Summary\n", 1)[1].split("\n## ", 1)[0]
    return _hash(text)


def finished_notes(folder: Path):
    """(name, text) of every daily note, then every weekly one, that is ready."""
    for prefix, pattern, parse in (("", "????-??-??.md", date.fromisoformat),
                                   (f"{WEEKLY}/", "????-W??.md", lambda s: datetime.strptime(f"{s}-1", "%G-W%V-%u"))):
        for path in sorted((folder / prefix).glob(pattern)):
            try:
                parse(path.stem)
            except ValueError:
                continue
            text = note_to_send(path)
            if text is not None:
                yield prefix + path.stem, text


def load_state(path: Path) -> dict:
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = None
    if not isinstance(state, dict) or not isinstance(state.get("days"), dict):
        return {"days": {}}
    return state


def save_state(path: Path, state: dict) -> None:
    write_atomic(path, json.dumps(state, indent=1, sort_keys=True) + "\n")


SENT, LEFT_ALONE = "sent", "left alone"


def _same(a: str, b: str) -> bool:
    return a.strip() == b.strip()


def _send(notes: Notes, name: str, text: str, before: Optional[dict], tried: list) -> tuple:
    """(what happened, version in Accivelle). `tried` has the hashes of texts already sent
    for this note without an answer, which may have arrived."""
    try:
        if before is None:
            return SENT, notes.create(name, text)
        return SENT, notes.update(name, text, before["version"])
    except ToolFailed as e:
        if e.code == "NOT_FOUND":  # deleted in Accivelle, or its folder was made private
            return LEFT_ALONE, ""
        if e.code != "CONFLICT":
            raise
    # Either the owner changed it there, or an earlier run was cut off after sending.
    try:
        version, there = notes.read(name)
    except ToolFailed as e:
        if e.code == "NOT_FOUND":
            return LEFT_ALONE, ""
        raise
    if _same(there, text):
        return SENT, version
    # Ours, from a run that was cut off; or an empty note that was there before DayPaw's
    # (opening a date in Accivelle can make one). A note of ours that was emptied is an edit.
    if _hash(there.strip()) in tried or (before is None and not there.strip()):
        return _send(notes, name, text, {"version": version}, [])
    return LEFT_ALONE, version


def sync(notes: Notes, folder: Path, state_path: Path, log: Callable[[str], None] = lambda m: None) -> dict:
    """Send every note that is ready and new or changed. Progress is saved after each note."""
    if folder.exists():
        os.listdir(folder)  # a folder macOS blocks must fail here: glob would just find nothing
    state = load_state(state_path)  # "days" holds the weekly notes too
    days, done, failed = state["days"], {}, None
    for key, text in finished_notes(folder):
        digest = fingerprint(text)
        before = days.get(key)
        if before and (before["result"] == LEFT_ALONE or before["hash"] == digest):
            continue
        tried = state.setdefault("unanswered", {}).setdefault(key, [])
        earlier, attempt = list(tried), _hash(text.strip())
        if attempt not in tried:
            tried.append(attempt)
            save_state(state_path, state)
        try:
            result, version = _send(notes, key, text, before, earlier)
        except ToolFailed as e:
            failed = f"{key} was refused by Accivelle ({e.code})"
            log(f"Accivelle: {failed}.")
            if e.code == "PRIVATE":
                failed = f'The "{notes.folder}" folder is private in Accivelle, so DayPaw can\'t add notes'
                break
            continue
        days[key] = done[key] = {"hash": digest, "version": version, "result": result}
        del state["unanswered"][key]
        save_state(state_path, state)
        log(f"Accivelle: {key} {result}.")
    state["last_sync"] = int(time.time())
    state["problem"], state["needs_you"] = failed, failed is not None
    save_state(state_path, state)
    return done


def open_in_browser(url: str) -> None:
    subprocess.run([OPEN, url], check=True, capture_output=True)
