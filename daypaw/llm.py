"""End-of-day summary through a local Ollama server.

Nothing leaves the machine:
- Only literal loopback hosts (127.0.0.1, ::1, localhost -> 127.0.0.1) are
  accepted; anything else is refused before a socket is created.
- http.client is used directly: no proxy support, no redirects followed.
- Ollama "cloud" models (which forward prompts to ollama.com) are refused.
- If Ollama is not running, DayPaw starts `ollama serve` bound to
  127.0.0.1 for this one request and stops it afterwards.
The netguard audit hook enforces the loopback rule a second time at runtime.
"""

from __future__ import annotations

import http.client
import json
import os
import shutil
import subprocess
import time
from typing import Optional

from .netguard import is_loopback_host

DEFAULT_PORT = 11434
# Preferred local chat models, best first. Anything else installed is a fallback.
PREFERRED = ("gpt-oss", "qwen3", "llama3.3", "llama3.2", "llama3.1", "llama3", "qwen2.5:",
             "gemma3", "gemma2", "mistral", "phi4", "phi3")
NOT_FOR_CHAT = ("embed", "minilm", "bge-", "-vl", "vl:", "llava", "vision", "coder")
OLLAMA_CANDIDATES = ("/opt/homebrew/bin/ollama", "/usr/local/bin/ollama",
                     "/Applications/Ollama.app/Contents/Resources/ollama")


class LLMError(Exception):
    pass


class EmptyAnswer(LLMError):
    """The model spent its whole answer thinking. Asking again usually works."""


def find_ollama() -> Optional[str]:
    found = shutil.which("ollama")
    if found:
        return found
    for c in OLLAMA_CANDIDATES:
        if os.path.exists(c):
            return c
    local = os.environ.get("LOCALAPPDATA")
    if local:
        win = os.path.join(local, "Programs", "Ollama", "ollama.exe")
        if os.path.exists(win):
            return win
    return None


def is_cloud_model(entry: dict) -> bool:
    name = str(entry.get("name", "")).casefold()
    return bool(entry.get("remote_host") or entry.get("remote_model")) or name.endswith("cloud") \
        or ":cloud" in name or "-cloud" in name


def choose_model(models: list[dict]) -> str:
    local = [m for m in models if not is_cloud_model(m)]
    names = [str(m.get("name", "")) for m in local if m.get("name")]
    chat = [n for n in names if not any(bad in n.casefold() for bad in NOT_FOR_CHAT)]
    for pref in PREFERRED:
        for n in chat:
            if n.casefold().startswith(pref):
                return n
    if chat:
        return chat[0]
    if names:
        return names[0]
    raise LLMError("Ollama has no local models installed. Install one with: ollama pull gpt-oss:20b")


class OllamaClient:
    def __init__(self, host: str = "127.0.0.1", port: int = DEFAULT_PORT, timeout: float = 600):
        if not is_loopback_host(host):
            raise LLMError(f"Refusing to use Ollama at '{host}': only this machine (127.0.0.1) is allowed.")
        self.host = "127.0.0.1" if host.casefold() == "localhost" else host.strip("[]")
        self.port = int(port)
        self.timeout = timeout

    def _request(self, method: str, path: str, body: Optional[dict] = None, timeout: Optional[float] = None):
        conn = http.client.HTTPConnection(self.host, self.port, timeout=timeout or self.timeout)
        try:
            payload = json.dumps(body).encode("utf-8") if body is not None else None
            headers = {"Content-Type": "application/json"} if payload else {}
            conn.request(method, path, body=payload, headers=headers)
            resp = conn.getresponse()
            data = resp.read()
        except ConnectionRefusedError:
            raise LLMError(f"Ollama is not running on {self.host}:{self.port}.") from None
        except OSError as e:
            raise LLMError(f"Could not talk to local Ollama: {e}") from None
        finally:
            conn.close()
        if 300 <= resp.status < 400:
            raise LLMError("Local Ollama tried to redirect the request; refused.")
        try:
            parsed = json.loads(data.decode("utf-8") or "{}")
        except ValueError:
            raise LLMError(f"Unexpected reply from local Ollama (HTTP {resp.status}).") from None
        if resp.status >= 400:
            raise LLMError(str(parsed.get("error") or f"HTTP {resp.status}"))
        return parsed

    def is_running(self) -> bool:
        try:
            self._request("GET", "/api/version", timeout=2)
            return True
        except LLMError:
            return False

    def list_models(self) -> list[dict]:
        return list(self._request("GET", "/api/tags", timeout=10).get("models", []))

    def chat(self, model: str, system: str, prompt: str) -> str:
        body = {
            "model": model,
            "stream": False,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
            # Ollama's default room is small: a busy week overflows it and the model never ends.
            "options": {"temperature": 0.3, "num_ctx": 8192, "num_predict": 5000},
        }
        if model.casefold().startswith("gpt-oss"):
            body["think"] = "low"  # rewording needs little thought; long thinking takes minutes
        reply = self._request("POST", "/api/chat", body)
        text = (reply.get("message") or {}).get("content", "")
        if not text.strip():
            raise EmptyAnswer("The local model returned an empty answer.")
        return text.strip()


class LocalServer:
    """Starts `ollama serve` on loopback if it is not already running."""

    def __init__(self, client: OllamaClient, allow_start: bool = True, log=lambda m: None):
        self.client = client
        self.allow_start = allow_start
        self.log = log
        self.proc: Optional[subprocess.Popen] = None

    def __enter__(self) -> "LocalServer":
        if self.client.is_running():
            return self
        exe = find_ollama()
        if not self.allow_start or not exe:
            raise LLMError(
                "Ollama is not running on 127.0.0.1 and DayPaw could not start it"
                + ("" if exe else " (ollama is not installed)") + "."
            )
        env = dict(os.environ, OLLAMA_HOST=f"{self.client.host}:{self.client.port}")
        self.log("Starting local Ollama on 127.0.0.1 for this summary…")
        self.proc = subprocess.Popen([exe, "serve"], env=env, stdin=subprocess.DEVNULL,
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            if self.proc.poll() is not None:
                raise LLMError("Ollama exited while starting. Try running `ollama serve` to see why.")
            if self.client.is_running():
                return self
            time.sleep(0.5)
        self.__exit__(None, None, None)
        raise LLMError("Timed out waiting for local Ollama to start.")

    def __exit__(self, *exc) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        self.proc = None


def installed(settings: dict) -> bool:
    """Is there an Ollama to wait for? Without one, notes are finished as they are."""
    if find_ollama():
        return True
    try:
        return OllamaClient(settings.get("ollama_host", "127.0.0.1"),
                            settings.get("ollama_port", DEFAULT_PORT)).is_running()
    except LLMError:
        return False


def summarize(prompt: str, system: str, settings: dict, model_override: Optional[str] = None,
              log=lambda m: None) -> tuple[str, str]:
    """Returns (model_used, summary_text)."""
    client = OllamaClient(settings.get("ollama_host", "127.0.0.1"),
                          settings.get("ollama_port", DEFAULT_PORT))
    with LocalServer(client, bool(settings.get("start_ollama_if_needed", True)), log):
        models = client.list_models()
        wanted = model_override or settings.get("model") or "auto"
        if wanted == "auto":
            model = choose_model(models)
        else:
            entry = next((m for m in models if m.get("name") in (wanted, f"{wanted}:latest")), None)
            if entry is None:
                raise LLMError(f"Model '{wanted}' is not installed locally. Install it with: ollama pull {wanted}")
            if is_cloud_model(entry):
                raise LLMError(f"Model '{wanted}' is an Ollama cloud model and would send data off this machine. Refused.")
            model = entry["name"]
        log(f"Summarizing with {model} on local Ollama (127.0.0.1); this can take a minute…")
        return model, client.chat(model, system, prompt)
