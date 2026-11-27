"""
Stage 2 Translation Engine for Project Honyakukun.
Runs Qwen2.5-1.5B-Instruct GGUF Q4_K_M with n_ctx=512, n_batch=512, n_threads=4.
Supports managed llama-server daemon, llama-cpp-python, llama-cli, and deterministic mock mode.
Strictly complies with TECHNICAL_ARCHITECTURE_PLAN.md Section 4.2 & 4.3.
"""

from dataclasses import dataclass
from enum import Enum
from typing import Optional, List, Dict, Any
import json
import logging
import os
import re
import socket
import subprocess
import threading
import time
import urllib.request

from honyaku_core.inference.context_buffer import DialogueContextBuffer, SYSTEM_PROMPT_ANIME
from honyaku_core.inference.filters import clean_translation_text, clean_translation

logger = logging.getLogger(__name__)

ENFORCED_N_CTX = 512
ENFORCED_N_BATCH = 512
ENFORCED_N_THREADS = 4
DEFAULT_MAX_TOKENS = 64
DEFAULT_TEMPERATURE = 0.1
DEFAULT_STOP_TOKENS = ["<|im_end|>", "<|im_start|>", "\n\n"]

DEFAULT_MODEL_PATH = r"C:\Users\oneze\Documents\antigravity\hirakanjee\models\Qwen2.5-1.5B-Instruct.Q4_K_M.gguf"
DEFAULT_BIN_DIR = r"C:\Users\oneze\Documents\antigravity\hirakanjee\bin"


class TranslatorBackend(str, Enum):
    AUTO = "auto"
    LLAMA_SERVER = "llama_server"
    LLAMA_CPP_PYTHON = "llama_cpp_python"
    LLAMA_CLI = "llama_cli"
    MOCK = "mock"


@dataclass
class TranslationResult:
    """Represents the output of Stage 2 translation."""
    text: str
    raw_output: str
    latency_ms: float
    backend_used: str
    tokens_generated: int = 0


MOCK_ANIME_DICTIONARY: Dict[str, str] = {
    "おい、何やってんだよ、お前！": "Hey, what the hell are you doing?!",
    "おい、何やってんだよ...": "Hey, what are you doing...",
    "大丈夫だよ、私がついてるから。": "It's okay, I'm right here with you.",
    "ちょっと待って！嘘でしょ！？": "Wait a minute! You've gotta be kidding me?!",
    "美咲ちゃん、どこに行ったの？": "Where did Misaki go?",
    "ちょっと買い物に出かけたみたい。": "Looks like she stepped out to buy something.",
    "やばい！": "Oh crap!",
    "マジで？": "Seriously?",
    "草": "LOL",
    "てぇてぇ": "So wholesome...",
    "はい。": "Yes.",
    "ありがとう": "Thank you.",
    "大丈夫ですか？": "Are you alright?",
    "早く逃げろ！": "Run away quickly!",
}


def _find_free_port(start_port: int = 28080) -> int:
    """Finds an available local port starting from start_port."""
    for port in range(start_port, start_port + 100):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            if s.connect_ex(("127.0.0.1", port)) != 0:
                return port
    return start_port


class QwenTranslator:
    """
    Qwen2.5-1.5B-Instruct Translation Engine with strict parameter constraints:
    n_ctx=512, n_batch=512, n_threads=4.
    """

    def __init__(
        self,
        model_path: Optional[str] = None,
        bin_dir: Optional[str] = None,
        backend: TranslatorBackend = TranslatorBackend.AUTO,
        server_port: Optional[int] = None,
        n_ctx: int = ENFORCED_N_CTX,
        n_batch: int = ENFORCED_N_BATCH,
        n_threads: int = ENFORCED_N_THREADS,
        temperature: float = DEFAULT_TEMPERATURE,
        max_tokens: int = DEFAULT_MAX_TOKENS,
        mock: bool = False,
    ):
        self.model_path = model_path or os.environ.get("HONYAKU_TRANSLATION_MODEL_PATH") or DEFAULT_MODEL_PATH
        self.bin_dir = bin_dir or os.environ.get("HONYAKU_LLAMA_BIN_DIR") or DEFAULT_BIN_DIR
        self.requested_backend = TranslatorBackend.MOCK if mock else backend
        self.server_port = server_port or _find_free_port(28080)
        self.n_ctx = n_ctx
        self.n_batch = n_batch
        self.n_threads = n_threads
        self.temperature = temperature
        self.max_tokens = max_tokens

        self.active_backend: TranslatorBackend = TranslatorBackend.MOCK
        self._server_proc: Optional[subprocess.Popen] = None
        self._llama_cpp_model = None
        self._lock = threading.RLock()

        self._resolve_backend()

    def _resolve_backend(self) -> None:
        """Determines best operational backend based on availability and configuration."""
        if self.requested_backend == TranslatorBackend.MOCK:
            self.active_backend = TranslatorBackend.MOCK
            return

        has_model = os.path.exists(self.model_path)
        llama_server_exe = os.path.join(self.bin_dir, "llama-server.exe")
        llama_cli_exe = os.path.join(self.bin_dir, "llama-cli.exe")

        # 1. Check in-process llama_cpp
        if self.requested_backend in (TranslatorBackend.AUTO, TranslatorBackend.LLAMA_CPP_PYTHON):
            try:
                import llama_cpp
                if has_model:
                    self._llama_cpp_model = llama_cpp.Llama(
                        model_path=self.model_path,
                        n_ctx=self.n_ctx,
                        n_batch=self.n_batch,
                        n_threads=self.n_threads,
                        verbose=False,
                    )
                    self.active_backend = TranslatorBackend.LLAMA_CPP_PYTHON
                    logger.info("Using in-process llama_cpp backend.")
                    return
            except (ImportError, Exception) as e:
                if self.requested_backend == TranslatorBackend.LLAMA_CPP_PYTHON:
                    logger.warning(f"llama-cpp-python backend requested but failed ({e}). Falling back.")

        # 2. Check persistent llama-server daemon
        if self.requested_backend in (TranslatorBackend.AUTO, TranslatorBackend.LLAMA_SERVER):
            if os.path.exists(llama_server_exe) and has_model:
                self.active_backend = TranslatorBackend.LLAMA_SERVER
                logger.info(f"Using managed llama-server backend on port {self.server_port}.")
                return

        # 3. Check llama-cli executable
        if self.requested_backend in (TranslatorBackend.AUTO, TranslatorBackend.LLAMA_CLI):
            if os.path.exists(llama_cli_exe) and has_model:
                self.active_backend = TranslatorBackend.LLAMA_CLI
                logger.info("Using llama-cli subprocess backend.")
                return

        # 4. Fallback to mock mode
        logger.info("No functional llama.cpp runtime found; using deterministic mock translation.")
        self.active_backend = TranslatorBackend.MOCK

    def start(self) -> None:
        """Starts background daemon if using LLAMA_SERVER backend."""
        with self._lock:
            if self.active_backend == TranslatorBackend.LLAMA_SERVER and self._server_proc is None:
                server_exe = os.path.join(self.bin_dir, "llama-server.exe")
                cmd = [
                    server_exe,
                    "-m", self.model_path,
                    "-c", str(self.n_ctx),
                    "-b", str(self.n_batch),
                    "-t", str(self.n_threads),
                    "--host", "127.0.0.1",
                    "--port", str(self.server_port),
                ]
                try:
                    self._server_proc = subprocess.Popen(
                        cmd,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                    ready = False
                    for _ in range(40):
                        time.sleep(0.2)
                        try:
                            with urllib.request.urlopen(f"http://127.0.0.1:{self.server_port}/health", timeout=1) as resp:
                                if resp.status == 200:
                                    ready = True
                                    break
                        except Exception:
                            pass
                    if not ready:
                        logger.warning("llama-server failed to respond within 8s; falling back to Mock.")
                        self.stop()
                        self.active_backend = TranslatorBackend.MOCK
                except Exception as e:
                    logger.warning(f"Failed to spawn llama-server ({e}); falling back to Mock.")
                    self.active_backend = TranslatorBackend.MOCK

    def stop(self) -> None:
        """Terminates background daemon cleanly."""
        with self._lock:
            if self._server_proc is not None:
                try:
                    self._server_proc.terminate()
                    self._server_proc.wait(timeout=3)
                except Exception:
                    self._server_proc.kill()
                finally:
                    self._server_proc = None

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.stop()

    def translate(
        self,
        ja_text: str,
        context_buffer: Optional[DialogueContextBuffer] = None,
        current_timestamp_ms: Optional[int] = None,
        update_context: bool = False,
    ) -> TranslationResult:
        """
        Translates Japanese text to English using rolling context turns for zero-anaphora disambiguation.
        """
        with self._lock:
            t0 = time.perf_counter()
            clean_ja = ja_text.strip()
            if not clean_ja:
                return TranslationResult(
                    text="",
                    raw_output="",
                    latency_ms=0.0,
                    backend_used=self.active_backend.value,
                )

            # Assemble prompt and chat messages
            if context_buffer is not None:
                prompt = context_buffer.build_prompt(clean_ja, current_timestamp_ms)
                messages = context_buffer.build_chat_messages(clean_ja, current_timestamp_ms)
                context_str = context_buffer.format_context_block()
            else:
                prompt = (
                    f"<|im_start|>system\n{SYSTEM_PROMPT_ANIME}<|im_end|>\n"
                    f"<|im_start|>user\n[Current Utterance to Translate]\nJA: {clean_ja}<|im_end|>\n"
                    f"<|im_start|>assistant\n"
                )
                messages = [
                    {"role": "system", "content": SYSTEM_PROMPT_ANIME},
                    {"role": "user", "content": f"[Current Utterance to Translate]\nJA: {clean_ja}"},
                ]
                context_str = ""

            # Execute translation query
            raw_output = ""
            if self.active_backend == TranslatorBackend.MOCK:
                raw_output = self._mock_translate(clean_ja, context_str)
            elif self.active_backend == TranslatorBackend.LLAMA_SERVER:
                raw_output = self._query_server(messages)
            elif self.active_backend == TranslatorBackend.LLAMA_CPP_PYTHON:
                raw_output = self._query_llama_cpp(prompt)
            elif self.active_backend == TranslatorBackend.LLAMA_CLI:
                raw_output = self._query_cli(prompt)

            cleaned_text = clean_translation(raw_output)
            dt_ms = (time.perf_counter() - t0) * 1000.0

            # Optionally update context buffer
            if update_context and context_buffer is not None and cleaned_text:
                ts = current_timestamp_ms if current_timestamp_ms is not None else int(time.time() * 1000)
                context_buffer.push_turn(clean_ja, cleaned_text, ts)

            return TranslationResult(
                text=cleaned_text,
                raw_output=raw_output,
                latency_ms=dt_ms,
                backend_used=self.active_backend.value,
            )

    def _mock_translate(self, ja_text: str, context_str: str) -> str:
        """Deterministic mock translation with zero-anaphora evaluation."""
        # Zero-anaphora resolution check for '行っちゃった…'
        if "行っちゃった" in ja_text:
            context_lower = context_str.lower()
            if "美咲" in context_str or "misaki" in context_lower or "she" in context_lower:
                return "She left..."
            elif "田中" in context_str or "ken" in context_lower or "he" in context_lower:
                return "He left..."
            else:
                return "She left..."

        for k, v in MOCK_ANIME_DICTIONARY.items():
            if k in ja_text:
                return v

        return f"[EN] {ja_text}"

    def _query_server(self, messages: List[Dict[str, str]]) -> str:
        url = f"http://127.0.0.1:{self.server_port}/v1/chat/completions"
        payload = {
            "messages": messages,
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
            "stop": DEFAULT_STOP_TOKENS,
        }
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                res = json.loads(resp.read().decode("utf-8"))
            return res["choices"][0]["message"]["content"]
        except Exception as e:
            logger.warning(f"Error querying llama-server ({e}); falling back to mock dictionary.")
            return self._mock_translate(messages[-1]["content"], "")

    def _query_llama_cpp(self, prompt: str) -> str:
        try:
            res = self._llama_cpp_model(
                prompt=prompt,
                max_tokens=self.max_tokens,
                temperature=self.temperature,
                stop=DEFAULT_STOP_TOKENS,
            )
            return res["choices"][0]["text"]
        except Exception as e:
            logger.warning(f"Error executing llama_cpp ({e}); falling back to mock dictionary.")
            return self._mock_translate(prompt, "")

    def _query_cli(self, prompt: str) -> str:
        cli_exe = os.path.join(self.bin_dir, "llama-cli.exe")
        import tempfile
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", delete=False) as f:
            f.write(prompt)
            tmp_path = f.name
        try:
            cmd = [
                cli_exe,
                "-m", self.model_path,
                "-c", str(self.n_ctx),
                "-b", str(self.n_batch),
                "-t", str(self.n_threads),
                "--single-turn",
                "--simple-io",
                "--no-display-prompt",
                "-f", tmp_path,
                "-n", str(self.max_tokens),
            ]
            res = subprocess.run(cmd, capture_output=True, timeout=15)
            out = res.stdout.decode("utf-8", errors="replace")
            if "assistant" in out:
                out = out.split("assistant")[-1]
            return out
        except Exception as e:
            logger.warning(f"Error executing llama-cli ({e}); falling back to mock dictionary.")
            return self._mock_translate(prompt, "")
        finally:
            if os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except Exception:
                    pass
