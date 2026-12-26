from decimal import Decimal
from typing import Protocol


class AudioProvider(Protocol):
    name: str

    def estimate(self, operation: str, duration_ms: int, characters: int) -> Decimal: ...
    def transcribe(self, audio: bytes) -> str: ...
    def speech(self, text: str) -> dict: ...


class FixtureAudio:
    """Offline fixture. Speech is rendered by an explicitly local browser voice."""
    name = "fixture"

    def estimate(self, operation, duration_ms, characters):
        return Decimal("0")

    def transcribe(self, audio):
        return "Это тестовая расшифровка. Я хочу обсудить выбор героя."

    def speech(self, text):
        return {"engine": "browser_local", "text": text}
