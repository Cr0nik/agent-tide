"""Zero-API-key neural TTS engine for Jarvis voice mode (powered by edge-tts)."""

from __future__ import annotations

import re
from typing import Any

VOICE_PRESETS: dict[str, dict[str, str]] = {
    "jarvis_pt": {
        "id": "jarvis_pt",
        "label": "Jarvis (PT-BR · Antonio Neural)",
        "voice": "pt-BR-AntonioNeural",
        "rate": "+4%",
        "pitch": "-3Hz",
    },
    "jarvis_pt_alt": {
        "id": "jarvis_pt_alt",
        "label": "Jarvis Calmo (PT-BR · Fabio Neural)",
        "voice": "pt-BR-FabioNeural",
        "rate": "+2%",
        "pitch": "-2Hz",
    },
    "jarvis_en": {
        "id": "jarvis_en",
        "label": "Jarvis Classic (EN-GB · Ryan Neural)",
        "voice": "en-GB-RyanNeural",
        "rate": "+2%",
        "pitch": "-3Hz",
    },
}

CODE_BLOCK_RE = re.compile(r"```.*?```", re.DOTALL)
INLINE_CODE_RE = re.compile(r"`([^`]+)`")
LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]+\)")
MD_TOKENS_RE = re.compile(r"[*_#>~]+")


def clean_text_for_speech(text: str, max_chars: int = 1200) -> str:
    """Strip markdown formatting and code blocks so Jarvis speaks cleanly and naturally."""
    cleaned = CODE_BLOCK_RE.sub(" código omitido na leitura ", text or "")
    cleaned = LINK_RE.sub(r"\1", cleaned)
    cleaned = INLINE_CODE_RE.sub(r"\1", cleaned)
    cleaned = MD_TOKENS_RE.sub(" ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if len(cleaned) > max_chars:
        cleaned = cleaned[:max_chars].rsplit(" ", 1)[0] + "."
    return cleaned


async def synthesize_speech_mp3(
    text: str, *, preset_id: str = "jarvis_pt"
) -> tuple[bytes, dict[str, Any]]:
    import edge_tts

    preset = VOICE_PRESETS.get(preset_id, VOICE_PRESETS["jarvis_pt"])
    spoken = clean_text_for_speech(text)
    if not spoken:
        return b"", preset

    comm = edge_tts.Communicate(
        spoken,
        voice=preset["voice"],
        rate=preset["rate"],
        pitch=preset["pitch"],
    )
    buf = bytearray()
    async for chunk in comm.stream():
        if chunk.get("type") == "audio" and chunk.get("data"):
            buf.extend(chunk["data"])
    return bytes(buf), preset
