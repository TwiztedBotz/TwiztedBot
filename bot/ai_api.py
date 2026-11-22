"""
Local HTTP API for an external AI assistant (Gemini, Claude, custom).

Endpoints (all read-only unless noted):

GET  /api/v1/status      -> engine state, vitals, recent alerts
GET  /api/v1/debug/logs  -> tail of the GUI/bot log
GET  /api/v1/debug/config-> current config values (no secrets)
POST /api/v1/prompt      -> forward a prompt to the configured AI platform,
                          or just echo it back when no platform is set.
POST /api/v1/pause       -> pause the bot
POST /api/v1/resume      -> resume the bot

Auth: Bearer token in the Authorization header, matching cfg.ai_api_key.
The key is REQUIRED: with an empty key the API refuses to start, because an
unauthenticated localhost server can be driven by any local process -- and
by any web page the user visits (a page can POST to 127.0.0.1 without a
CORS preflight), which could resume the bot or spend the forward API key.
Requests carrying an Origin header are rejected outright: browsers add it to
cross-site requests, a local script or AI tool does not need it.

Runs on 127.0.0.1:cfg.ai_api_port. Disabled by default.
"""

from __future__ import annotations

import hmac
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Callable, Dict, Optional

from .logkit import drain_gui_logs, get_logger

logger = get_logger("ai_api")


class AiApi:
    """Thin HTTP wrapper around the BotEngine. Call start()/stop() from the
    GUI thread or BotEngine startup."""

    def __init__(self, engine, cfg):
        self.engine = engine
        self.cfg = cfg
        self._server: Optional[ThreadingHTTPServer] = None
        self._thread: Optional[threading.Thread] = None
        self._halt = threading.Event()

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def start(self) -> bool:
        if not getattr(self.cfg, "ai_api_enabled", False):
            return False
        if not str(getattr(self.cfg, "ai_api_key", "") or "").strip():
            logger.error("AI API NOT started: ai_api_key is empty. Set a "
                         "long random key as \"ai_api_key\" in the profile "
                         "JSON (profiles/default.json) and send it as "
                         "'Authorization: Bearer <key>'.")
            return False
        port = int(getattr(self.cfg, "ai_api_port", 8765) or 8765)
        handler = _make_handler(self)
        try:
            self._server = ThreadingHTTPServer(("127.0.0.1", port), handler)
        except OSError as exc:
            logger.error("AI API could not bind port %d: %s", port, exc)
            return False
        self._halt.clear()
        self._thread = threading.Thread(target=self._server.serve_forever,
                                        name="ai-api", daemon=True)
        self._thread.start()
        logger.info("AI API listening on http://127.0.0.1:%d", port)
        return True

    def stop(self) -> None:
        if self._server is not None:
            try:
                self._server.shutdown()
            except Exception:
                pass
            try:
                self._server.server_close()
            except Exception:
                pass
            self._server = None
        self._halt.set()

    # ------------------------------------------------------------------
    # Auth
    # ------------------------------------------------------------------

    def _auth_ok(self, headers) -> bool:
        key = str(getattr(self.cfg, "ai_api_key", "") or "").strip()
        if not key:
            return False                     # never serve without a key
        auth = str(headers.get("Authorization", "") or "")
        return hmac.compare_digest(auth.encode("utf-8"),
                                   f"Bearer {key}".encode("utf-8"))

    # ------------------------------------------------------------------
    # Routes
    # ------------------------------------------------------------------

    def _handle(self, method: str, path: str, headers, body: bytes) -> tuple:
        if headers.get("Origin") is not None:
            return {"ok": False, "error": "browser requests are not "
                                          "accepted"}, 403
        if not self._auth_ok(headers):
            return {"ok": False, "error": "unauthorized"}, 401

        if path == "/api/v1/status" and method == "GET":
            return self._status(), 200
        if path == "/api/v1/debug/logs" and method == "GET":
            return {"ok": True, "logs": drain_gui_logs(500)}, 200
        if path == "/api/v1/debug/config" and method == "GET":
            return {"ok": True, "config": self._public_config()}, 200
        if path == "/api/v1/prompt" and method == "POST":
            return self._prompt(body), 200
        if path == "/api/v1/pause" and method == "POST":
            return self._pause(), 200
        if path == "/api/v1/resume" and method == "POST":
            return self._resume(), 200
        return {"ok": False, "error": "not found"}, 404

    # ------------------------------------------------------------------
    # Commands
    # ------------------------------------------------------------------

    def _status(self) -> dict:
        e = self.engine
        dash = e.dashboard()
        sd = e.state_data
        return {
            "ok": True,
            "state": e.state.name,
            "running": e.is_running,
            "paused": e.is_paused,
            "user_control": bool(getattr(e, "is_user_control", False)),
            "dry_run": bool(e.cfg.dry_run),
            "vitals": {"hp_pct": sd.hp_pct, "mana_pct": sd.mana_pct,
                       "merc_hp_pct": sd.merc_hp_pct},
            "dashboard": dash,
        }

    def _public_config(self) -> dict:
        cfg = self.cfg
        return {
            "chicken_countdown_sec": getattr(cfg, "chicken_countdown_sec", 10.0),
            "auto_new_game": getattr(cfg, "auto_new_game", False),
            "auto_new_game_character": getattr(cfg, "auto_new_game_character", ""),
            "ai_api_enabled": getattr(cfg, "ai_api_enabled", False),
            "ai_api_port": getattr(cfg, "ai_api_port", 8765),
            "ai_api_platform": getattr(cfg, "ai_api_platform", "custom"),
            "memory_offline_confirmed": getattr(cfg, "memory_offline_confirmed", False),
            "dry_run": bool(cfg.dry_run),
        }

    def _prompt(self, body: bytes) -> dict:
        try:
            data = json.loads(body.decode("utf-8")) if body else {}
        except (ValueError, UnicodeDecodeError):
            return {"ok": False, "error": "body must be JSON"}
        text = str(data.get("prompt", "")).strip()
        if not text:
            return {"ok": False, "error": "prompt is required"}

        attach_ctx = bool(data.get("attach_context", True))
        # Record what was asked so the GUI debug pane shows it.
        e = self.engine
        e.last_ai_prompt = {"prompt": text, "at": time.time(),
                            "answer": None}

        endpoint = getattr(self.cfg, "ai_forward_endpoint", "") or ""
        api_key = getattr(self.cfg, "ai_forward_api_key", "") or ""
        platform = str(getattr(self.cfg, "ai_api_platform",
                               "custom") or "custom").lower()
        model = str(data.get("model", "") or "").strip()

        full_prompt = text
        if attach_ctx:
            ctx = build_debug_context(e)
            full_prompt = (
                "You are assisting with D2R Twizted Bot. If suggesting config "
                "changes, include a ```json block with {\"config\": {...}}.\n\n"
                f"=== BOT CONTEXT ===\n{ctx}\n\n=== USER PROMPT ===\n{text}"
            )

        if endpoint or (platform in ("gemini", "claude") and api_key):
            answer = self._forward(endpoint, api_key, platform, full_prompt,
                                   model=model)
        else:
            answer = ("No AI forward endpoint or API key configured. Set "
                      "Platform + Forward API key (and URL if custom) in the "
                      "AI Assistant tab. Received: " + text)

        e.last_ai_prompt["answer"] = answer
        patch = extract_config_patch(answer)
        return {"ok": True, "answer": answer, "patch": patch}

    def _forward(self, endpoint: str, api_key: str, platform: str,
                 text: str, model: str = "") -> str:
        """Forward prompt to Gemini, Claude, or OpenAI-compatible endpoints."""
        import urllib.request

        headers = {"Content-Type": "application/json"}
        url = endpoint.strip()
        if platform == "gemini" or "generativelanguage.googleapis.com" in url:
            m = model or "gemini-2.5-flash"
            if not url:
                url = (f"https://generativelanguage.googleapis.com/v1beta/"
                       f"models/{m}:generateContent")
            if api_key and "key=" not in url:
                sep = "&" if "?" in url else "?"
                url = f"{url}{sep}key={api_key}"
            payload = {"contents": [{"parts": [{"text": text}]}]}
        elif platform == "claude" or "anthropic.com" in url:
            if not url:
                url = "https://api.anthropic.com/v1/messages"
            headers["x-api-key"] = api_key
            headers["anthropic-version"] = "2023-06-01"
            payload = {
                "model": model or "claude-sonnet-5-5",
                "max_tokens": 1024,
                "messages": [{"role": "user", "content": text}],
            }
        elif ("chat/completions" in url
              or platform in ("openai", "openai-compatible")):
            if api_key:
                headers["Authorization"] = f"Bearer {api_key}"
            payload = {
                "model": model or "gpt-4o-mini",
                "messages": [{"role": "user", "content": text}],
            }
        else:
            if api_key:
                headers["Authorization"] = f"Bearer {api_key}"
            payload = {"platform": platform, "prompt": text,
                       "ts": time.time()}

        req = urllib.request.Request(
            url, data=json.dumps(payload).encode("utf-8"),
            headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
        except Exception as exc:
            logger.error("AI forward failed: %s", exc)
            return f"Forward to {platform} failed: {exc}"
        try:
            data = json.loads(raw)
            if isinstance(data, dict):
                # Gemini
                cands = data.get("candidates")
                if isinstance(cands, list) and cands:
                    parts = cands[0].get("content", {}).get("parts", [])
                    if parts and parts[0].get("text"):
                        return str(parts[0]["text"])
                # Claude
                content = data.get("content")
                if isinstance(content, list) and content:
                    if content[0].get("text"):
                        return str(content[0]["text"])
                # OpenAI-compatible
                choices = data.get("choices")
                if isinstance(choices, list) and choices:
                    msg = choices[0].get("message", {})
                    if msg.get("content"):
                        return str(msg["content"])
                for key in ("answer", "text", "response", "content"):
                    if data.get(key):
                        return str(data[key])
        except ValueError:
            pass
        return raw[:3000]

    def _pause(self) -> dict:
        e = self.engine
        if e.is_running and not e.is_paused:
            e.pause()
        return {"ok": True, "state": e.state.name}

    def _resume(self) -> dict:
        e = self.engine
        if e.is_running and e.is_paused:
            e.resume()
        return {"ok": True, "state": e.state.name}


def _make_handler(api: AiApi) -> type:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):  # silence default stderr logging
            pass

        def _respond(self, code: int, payload: dict) -> None:
            raw = json.dumps(payload).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            payload, code = api._handle("GET", self.path, self.headers, b"")
            self._respond(code, payload)

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", 0) or 0)
            body = self.rfile.read(length) if length else b""
            payload, code = api._handle("POST", self.path, self.headers, body)
            self._respond(code, payload)

    return Handler


def build_debug_context(engine, log_lines: int = 50) -> str:
    """Build a compact diagnostic summary for AI troubleshooting."""
    import os
    lines = []
    try:
        dash = engine.dashboard()
        lines.append(
            f"State: {getattr(getattr(engine, 'state', None), 'name', '?')}, "
            f"Char: {dash.get('name')} Lv{dash.get('level')} {dash.get('class')} "
            f"({dash.get('build')}), Area: {dash.get('area')}, "
            f"Objective: {dash.get('objective')}"
        )
    except Exception:
        pass
    learner = getattr(engine, "learner", None)
    if learner is not None:
        try:
            s = learner.summary()
            lines.append(
                f"RL Learner: {s['updates']} updates, {s['episodes']} episodes, "
                f"avg_reward={s['avg_reward']}, top_stance={s['top_stance']}, "
                f"areas={s['areas_tracked']}, gear_eff={s.get('gear_efficiency_pct', 0)}%, "
                f"avg_town={s.get('avg_town_sec', 0)}s"
            )
            imps = s.get("improvements", [])
            if imps:
                lines.append("RL Insights: " + " ; ".join(imps))
        except Exception:
            pass
    log_path = os.path.join("logs", "d2r_bot.log")
    if os.path.exists(log_path):
        try:
            with open(log_path, "r", encoding="utf-8", errors="replace") as fh:
                tail = fh.readlines()[-log_lines:]
            lines.append("Recent logs:\n" + "".join(tail).strip())
        except OSError:
            pass
    return "\n".join(lines)


def extract_config_patch(answer: str) -> Optional[dict]:
    """Extract a fenced JSON config patch block (`{\"config\": {...}}`) if present."""
    import re
    if not answer:
        return None
    for m in re.finditer(r"```(?:json)?\s*\n(.*?)\n```", answer, re.DOTALL):
        try:
            obj = json.loads(m.group(1))
            if isinstance(obj, dict) and isinstance(obj.get("config"), dict):
                return obj["config"]
        except (ValueError, TypeError):
            continue
    return None


def apply_config_patch(engine, patch: dict) -> list:
    """Apply dotted or flat config keys onto `engine.cfg` and return applied keys."""
    applied = []
    cfg = engine.cfg
    for path, val in (patch or {}).items():
        parts = str(path).split(".")
        obj = cfg
        for p in parts[:-1]:
            obj = getattr(obj, p, None)
            if obj is None:
                break
        if obj is not None and hasattr(obj, parts[-1]):
            setattr(obj, parts[-1], val)
            applied.append(f"{path}={val!r}")
    if applied:
        try:
            engine.save_profile()
        except Exception:
            pass
    return applied
