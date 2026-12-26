from __future__ import annotations

import json
import os
import re
import subprocess
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

HOST = os.getenv("RADAAI_HOST", "127.0.0.1")
PORT = int(os.getenv("RADAAI_PORT", "11435"))
OPENCODE_URL = os.getenv("OPENCODE_URL", "http://127.0.0.1:4096").rstrip("/")
DEFAULT_MODEL = os.getenv("RADAAI_DEFAULT_MODEL", "opencode/mimo-v2.6-flash-free")
OPENCODE_AGENT = os.getenv("OPENCODE_AGENT", "build")
MODEL_CACHE_SECONDS = int(os.getenv("RADAAI_MODEL_CACHE_SECONDS", "30"))
SYSTEM_PROMPT = (
    "Você é uma IA acessada pelo RadaAI Gateway. "
    "Responda diretamente à mensagem do usuário; não diga que é o OpenCode."
)

_model_cache: list[str] = []
_model_cache_at = 0.0
_model_lock = threading.Lock()


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def json_request(url: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    body = None if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json", "Accept": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=600) as response:
        raw = response.read()
    if not raw:
        return {}
    result = json.loads(raw.decode("utf-8"))
    if not isinstance(result, dict):
        raise RuntimeError("Resposta inesperada da API OpenCode.")
    return result


def list_opencode_models(force: bool = False) -> list[str]:
    global _model_cache, _model_cache_at

    with _model_lock:
        if not force and _model_cache and time.monotonic() - _model_cache_at < MODEL_CACHE_SECONDS:
            return list(_model_cache)

        try:
            completed = subprocess.run(
                ["opencode", "models"],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            found = []
            for line in completed.stdout.splitlines():
                line = re.sub(r"\x1b\[[0-9;]*m", "", line).strip()
                if "/" in line and re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_./:-]+", line):
                    found.append(line.removesuffix(":latest"))

            if completed.returncode == 0 and found:
                _model_cache = sorted(set(found))
                _model_cache_at = time.monotonic()
                return list(_model_cache)
        except (OSError, subprocess.SubprocessError):
            pass

        # Keep the configured default visible if the CLI is unavailable.
        fallback = [DEFAULT_MODEL]
        _model_cache = fallback
        _model_cache_at = time.monotonic()
        return list(fallback)


def resolve_model(requested: str | None) -> str:
    name = (requested or DEFAULT_MODEL).removesuffix(":latest")
    available = list_opencode_models()

    if name in available:
        return name

    # Ollama clients sometimes send only the model part, without provider.
    matches = [item for item in available if item.split("/", 1)[-1] == name]
    if len(matches) == 1:
        return matches[0]

    if name == DEFAULT_MODEL.removesuffix(":latest"):
        return DEFAULT_MODEL

    raise ValueError(f"Modelo não encontrado: {requested}. Consulte GET /api/tags.")


def ask_opencode(messages: list[dict[str, Any]], model: str) -> str:
    if "/" not in model:
        raise ValueError("O modelo precisa estar no formato provedor/modelo.")

    provider_id, model_id = model.split("/", 1)
    system_text = SYSTEM_PROMPT
    conversation: list[str] = []

    for item in messages:
        role = str(item.get("role", "user")).lower()
        content = item.get("content", "")
        if isinstance(content, list):
            content = " ".join(
                str(part.get("text", "")) for part in content
                if isinstance(part, dict) and part.get("type") == "text"
            )
        content = str(content)

        if role == "system":
            system_text += "\n" + content
        else:
            conversation.append(f"{role.upper()}: {content}")

    if not conversation:
        raise ValueError("A conversa não contém mensagem de usuário.")

    session = json_request(f"{OPENCODE_URL}/session", {"title": "RadaAI Gateway"})
    session_id = session.get("id")
    if not session_id:
        raise RuntimeError("OpenCode não retornou o ID da sessão.")

    response = json_request(
        f"{OPENCODE_URL}/session/{session_id}/message",
        {
            "model": {"providerID": provider_id, "modelID": model_id},
            "agent": OPENCODE_AGENT,
            "system": system_text,
            "parts": [{"type": "text", "text": "\n\n".join(conversation)}],
        },
    )

    parts = response.get("parts", [])
    answer = "".join(
        str(part.get("text", ""))
        for part in parts
        if isinstance(part, dict) and part.get("type") == "text"
    )
    if not answer:
        raise RuntimeError("OpenCode não retornou texto. Verifique o agente e o modelo.")
    return answer


def ollama_model_entry(model: str) -> dict[str, Any]:
    return {
        "name": model + ":latest",
        "model": model + ":latest",
        "modified_at": utc_now(),
        "size": 0,
        "digest": "remote-opencode",
        "details": {
            "format": "remote",
            "family": model.split("/", 1)[0],
            "parameter_size": "remote",
            "quantization_level": "N/A",
        },
    }


class RadaAIHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "RadaAI/0.3"

    def log_message(self, fmt: str, *args: Any) -> None:
        print(f"[{self.log_date_time_string()}] {fmt % args}")

    def send_json(self, payload: dict[str, Any], status: int = 200) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.end_headers()
        self.wfile.write(raw)

    def send_ndjson(self, items: list[dict[str, Any]]) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson")
        self.send_header("Transfer-Encoding", "chunked")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        try:
            for item in items:
                data = (json.dumps(item, ensure_ascii=False) + "\n").encode("utf-8")
                self.wfile.write(f"{len(data):X}\r\n".encode("ascii") + data + b"\r\n")
                self.wfile.flush()
            self.wfile.write(b"0\r\n\r\n")
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass

    def read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0:
            return {}
        if length > 5_000_000:
            raise ValueError("Corpo da requisição excede 5 MB.")
        value = json.loads(self.rfile.read(length).decode("utf-8"))
        if not isinstance(value, dict):
            raise ValueError("O corpo JSON precisa ser um objeto.")
        return value

    def do_OPTIONS(self) -> None:
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self) -> None:
        if self.path == "/":
            return self.send_json({"name": "RadaAI Gateway", "version": "0.3.0", "status": "online"})
        if self.path == "/api/version":
            return self.send_json({"version": "0.3.0"})
        if self.path == "/api/tags":
            return self.send_json({"models": [ollama_model_entry(model) for model in list_opencode_models()]})
        if self.path == "/api/ps":
            return self.send_json({"models": []})
        return self.send_json({"error": "Endpoint não encontrado."}, 404)

    def do_POST(self) -> None:
        try:
            data = self.read_json()

            if self.path == "/api/show":
                model = resolve_model(data.get("name") or data.get("model"))
                return self.send_json({
                    "license": "Modelo remoto servido pelo OpenCode.",
                    "modelfile": f"FROM {model}",
                    "parameters": "",
                    "template": "",
                    "details": ollama_model_entry(model)["details"],
                    "model_info": {},
                })

            if self.path == "/api/chat":
                messages = data.get("messages", [])
                if not isinstance(messages, list):
                    raise ValueError("'messages' precisa ser uma lista.")
                model = resolve_model(data.get("model"))
                response_type = "chat"

            elif self.path == "/api/generate":
                prompt = str(data.get("prompt", ""))
                messages = []
                if data.get("system"):
                    messages.append({"role": "system", "content": str(data["system"])})
                if data.get("context"):
                    messages.append({
                        "role": "system",
                        "content": "Contexto anterior: " + str(data["context"]),
                    })
                messages.append({"role": "user", "content": prompt})
                model = resolve_model(data.get("model"))
                response_type = "generate"

            else:
                return self.send_json({"error": "Endpoint não encontrado."}, 404)

            answer = ask_opencode(messages, model)
            model_name = model + ":latest"

            if response_type == "chat":
                if data.get("stream", True):
                    # OpenCode returns a completed response; chunks are emitted afterwards.
                    words = answer.split(" ")
                    chunks = []
                    for word in words:
                        chunks.append({
                            "model": model_name,
                            "created_at": utc_now(),
                            "message": {"role": "assistant", "content": word + " "},
                            "done": False,
                        })
                    chunks.append({
                        "model": model_name,
                        "created_at": utc_now(),
                        "message": {"role": "assistant", "content": ""},
                        "done": True,
                        "done_reason": "stop",
                    })
                    return self.send_ndjson(chunks)

                return self.send_json({
                    "model": model_name,
                    "created_at": utc_now(),
                    "message": {"role": "assistant", "content": answer},
                    "done": True,
                    "done_reason": "stop",
                })

            if data.get("stream", True):
                chunks = [
                    {
                        "model": model_name,
                        "created_at": utc_now(),
                        "response": word + " ",
                        "done": False,
                    }
                    for word in answer.split(" ")
                ]
                chunks.append({
                    "model": model_name,
                    "created_at": utc_now(),
                    "response": "",
                    "done": True,
                    "done_reason": "stop",
                })
                return self.send_ndjson(chunks)

            return self.send_json({
                "model": model_name,
                "created_at": utc_now(),
                "response": answer,
                "done": True,
                "done_reason": "stop",
            })

        except urllib.error.HTTPError as error:
            detail = error.read().decode("utf-8", errors="replace")
            self.send_json({"error": f"OpenCode HTTP {error.code}: {detail}"}, 502)
        except (ValueError, json.JSONDecodeError) as error:
            self.send_json({"error": str(error)}, 400)
        except Exception as error:
            self.send_json({"error": str(error)}, 502)


if __name__ == "__main__":
    print("=" * 48)
    print("             RadaAI Gateway v0.3")
    print("=" * 48)
    print(f"OpenCode: {OPENCODE_URL}")
    print(f"API:      http://{HOST}:{PORT}")
    print(f"Agente:   {OPENCODE_AGENT}")
    print("Modelos disponíveis:")
    for model_name in list_opencode_models(force=True):
        print("  -", model_name)
    print("=" * 48)
    print("Pressione Ctrl+C para encerrar.")
    server = ThreadingHTTPServer((HOST, PORT), RadaAIHandler)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nEncerrando RadaAI Gateway...")
        server.server_close()
