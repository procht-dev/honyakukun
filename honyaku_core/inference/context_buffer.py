"""
Rolling Dialogue Context Buffer for Project Honyakukun.
Maintains K=2..3 dialogue turns for zero-anaphora disambiguation with 15s silence auto-eviction.
Strictly complies with TECHNICAL_ARCHITECTURE_PLAN.md Section 4.2.2.
"""

from dataclasses import dataclass
from collections import deque
from typing import List, Optional, Dict, Any
import threading
import time

SYSTEM_PROMPT_ANIME = (
    "You are an expert anime subtitle translator. Translate colloquial Japanese into concise, punchy English subtitles.\n"
    "Preserve tone, character persona, sarcasm, and humor.\n"
    "Use the preceding dialogue context strictly to resolve omitted grammatical subjects (zero-anaphora) and pronouns (he/she/they/I/you).\n"
    "Output ONLY the English subtitle translation for the current utterance without notes or commentary."
)


@dataclass(frozen=True)
class DialogueTurn:
    """Represents a single completed dialogue turn in the rolling context buffer."""
    turn_id: int
    timestamp_ms: int
    ja_text: str
    en_text: str
    duration_ms: int = 0


class DialogueContextBuffer:
    """
    Thread-safe FIFO rolling context buffer holding K=2..3 dialogue turns.
    Includes silence eviction watchdog (15.0s / 15,000ms) and relative turn indexing.
    """

    def __init__(self, max_turns: int = 2, silence_eviction_timeout_ms: int = 15000):
        if not (1 <= max_turns <= 5):
            raise ValueError(f"max_turns must be between 1 and 5, got {max_turns}")
        self._max_turns = max_turns
        self.silence_eviction_timeout_ms = silence_eviction_timeout_ms
        self._turns: deque[DialogueTurn] = deque(maxlen=max_turns)
        self._lock = threading.RLock()
        self._last_speech_end_ms: Optional[int] = None
        self._turn_counter: int = 0

    @property
    def max_turns(self) -> int:
        return self._max_turns

    @property
    def turn_count(self) -> int:
        with self._lock:
            return len(self._turns)

    @property
    def is_empty(self) -> bool:
        with self._lock:
            return len(self._turns) == 0

    def get_turns(self) -> List[DialogueTurn]:
        """Returns a snapshot of currently held turns."""
        with self._lock:
            return list(self._turns)

    def check_silence_eviction(self, current_timestamp_ms: int) -> bool:
        """
        Flushes buffer if continuous silence gap between current timestamp
        and the end of the previous utterance exceeds silence_eviction_timeout_ms.
        """
        with self._lock:
            if self._last_speech_end_ms is not None:
                gap = current_timestamp_ms - self._last_speech_end_ms
                if gap >= self.silence_eviction_timeout_ms:
                    self.flush()
                    return True
            return False

    def push_turn(
        self,
        *args,
        ja_text: Optional[str] = None,
        en_text: Optional[str] = None,
        timestamp_ms: Optional[int] = None,
        duration_ms: int = 0,
    ) -> DialogueTurn:
        """
        Pushes a finalized dialogue turn into the FIFO deque and updates silence tracker.
        Supports both (ja_text, en_text, timestamp_ms, duration_ms) and
        (timestamp_ms, ja_text, en_text, duration_ms) positional signatures.
        """
        with self._lock:
            # Handle positional arguments combined with optional keyword overrides
            if len(args) >= 3:
                if isinstance(args[0], (int, float)) and isinstance(args[1], str) and isinstance(args[2], str):
                    ts, ja, en = args[0], args[1], args[2]
                    dur = args[3] if len(args) > 3 else duration_ms
                else:
                    ja, en, ts = args[0], args[1], args[2]
                    dur = args[3] if len(args) > 3 else duration_ms
            elif len(args) == 2:
                ja, en = args[0], args[1]
                ts = timestamp_ms if timestamp_ms is not None else int(time.time() * 1000)
                dur = duration_ms
            elif len(args) == 1:
                ja = args[0]
                en = en_text or ""
                ts = timestamp_ms if timestamp_ms is not None else int(time.time() * 1000)
                dur = duration_ms
            else:
                ja = ja_text or ""
                en = en_text or ""
                ts = timestamp_ms if timestamp_ms is not None else int(time.time() * 1000)
                dur = duration_ms

            # Defensive silence eviction check at entry
            self.check_silence_eviction(int(ts))

            self._turn_counter += 1
            turn = DialogueTurn(
                turn_id=self._turn_counter,
                timestamp_ms=int(ts),
                ja_text=str(ja).strip(),
                en_text=str(en).strip(),
                duration_ms=int(dur),
            )
            self._turns.append(turn)
            self._last_speech_end_ms = int(ts) + int(dur)
            return turn

    def flush(self) -> None:
        """Manually flushes dialogue context buffer."""
        with self._lock:
            self._turns.clear()
            self._last_speech_end_ms = None

    def format_context_block(self) -> str:
        """
        Formats relative turn indexing:
        Turn -2:
        JA: ...
        EN: ...
        Turn -1:
        JA: ...
        EN: ...
        """
        with self._lock:
            if not self._turns:
                return ""
            lines = ["[Dialogue Context]"]
            n = len(self._turns)
            for idx, turn in enumerate(self._turns):
                rel_idx = -(n - idx)
                lines.append(f"Turn {rel_idx}:")
                lines.append(f"JA: {turn.ja_text}")
                lines.append(f"EN: {turn.en_text}")
            return "\n".join(lines)

    def build_user_content(self, ja_text: str, current_timestamp_ms: Optional[int] = None) -> str:
        """
        Builds user content with dialogue context block if turns exist.
        """
        with self._lock:
            if current_timestamp_ms is not None:
                self.check_silence_eviction(current_timestamp_ms)
            context = self.format_context_block()
            clean_ja = ja_text.strip()
            if context:
                return f"{context}\n\n[Current Utterance to Translate]\nJA: {clean_ja}"
            else:
                return f"[Current Utterance to Translate]\nJA: {clean_ja}"

    def build_prompt(self, ja_text: str, current_timestamp_ms: Optional[int] = None) -> str:
        """
        Produces strict ChatML formatted prompt:
        <|im_start|>system...<|im_end|>
        <|im_start|>user...<|im_end|>
        <|im_start|>assistant
        """
        user_content = self.build_user_content(ja_text, current_timestamp_ms)
        return (
            f"<|im_start|>system\n{SYSTEM_PROMPT_ANIME}<|im_end|>\n"
            f"<|im_start|>user\n{user_content}<|im_end|>\n"
            f"<|im_start|>assistant\n"
        )

    # Alias for pipeline compatibility
    def format_prompt(self, ja_text: str, current_timestamp_ms: Optional[int] = None) -> str:
        return self.build_prompt(ja_text, current_timestamp_ms)

    def build_chat_messages(self, ja_text: str, current_timestamp_ms: Optional[int] = None) -> List[Dict[str, str]]:
        """
        Produces structured chat messages for OpenAI-compatible API servers.
        """
        user_content = self.build_user_content(ja_text, current_timestamp_ms)
        return [
            {"role": "system", "content": SYSTEM_PROMPT_ANIME},
            {"role": "user", "content": user_content},
        ]
