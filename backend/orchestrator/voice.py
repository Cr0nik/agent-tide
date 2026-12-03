"""Zero-API-key J.A.R.V.I.S voice engine:
- Local dual-mode faster-whisper STT (`cpu` INT8 fast mode & `gpu` NVIDIA CUDA FP16 mode)
  with in-memory PyAV decoding (no temp disk I/O, PyAV 19+ compatible) and pre-warming
- Neural TTS via `edge-tts` with bounded in-memory cache for near-instant playback
- Real-time streaming voice call turns via Antigravity CLI (`gemini-4-neon-high`, OAuth only)
"""

from __future__ import annotations

import io
import json
import os
import re
import shutil
import subprocess
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any, Iterator

# Suppress noisy Windows symlink cache warning from huggingface_hub
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")

from backend.orchestrator.adapters.base import (
    _terminate_process_tree,
    build_sanitized_env,
    detect_rate_limit,
    sanitize_assistant_output,
)

# Verified via `edge_tts.list_voices()`
VOICE_PRESETS: dict[str, dict[str, str]] = {
    "jarvis_pt": {
        "id": "jarvis_pt",
        "label": "J.A.R.V.I.S · PT-BR (Antonio Barítono)",
        "voice": "pt-BR-AntonioNeural",
        "rate": "+8%",
        "pitch": "-8Hz",
    },
    "jarvis_pt_eu": {
        "id": "jarvis_pt_eu",
        "label": "J.A.R.V.I.S · PT-PT (Duarte Clássico)",
        "voice": "pt-PT-DuarteNeural",
        "rate": "+5%",
        "pitch": "-6Hz",
    },
    "jarvis_en": {
        "id": "jarvis_en",
        "label": "J.A.R.V.I.S · EN-GB (Ryan Britânico)",
        "voice": "en-GB-RyanNeural",
        "rate": "+4%",
        "pitch": "-6Hz",
    },
    "jarvis_en_alt": {
        "id": "jarvis_en_alt",
        "label": "J.A.R.V.I.S · EN-GB (Thomas Sereno)",
        "voice": "en-GB-ThomasNeural",
        "rate": "+3%",
        "pitch": "-5Hz",
    },
}

DEFAULT_STT_PROMPT = (
    "J.A.R.V.I.S, Agent Tide, backend, frontend, branch, worktree, Git, GitHub, "
    "Python, TypeScript, React, API, MCP, Gemini, Claude, Codex, teste, arquivo."
)

# Model specs for dual compute modes
CPU_MODEL_NAME = "base"
GPU_MODEL_NAME = "small"

CODE_BLOCK_RE = re.compile(r"```.*?```", re.DOTALL)
INLINE_CODE_RE = re.compile(r"`([^`]+)`")
LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]+\)")
MD_TOKENS_RE = re.compile(r"[*_#>~]+")
JARVIS_DOTTED_RE = re.compile(
    r"(?<![A-Za-zÀ-ÿ])J\s*\.\s*A\s*\.\s*R\s*\.\s*V\s*\.\s*I\s*\.\s*S(?![A-Za-zÀ-ÿ])",
    re.IGNORECASE,
)
JARVIS_WORD_RE = re.compile(r"\bJarvis\b", re.IGNORECASE)

_WHISPER_LOCK = threading.Lock()
_WHISPER_MODELS: dict[str, Any] = {}  # keyed by "cpu" or "gpu"
_CAPABILITIES_CACHE: dict[str, Any] | None = None
_CAPABILITIES_LOCK = threading.Lock()

_TTS_CACHE_LOCK = threading.Lock()
_TTS_CACHE: OrderedDict[tuple[str, str, str], bytes] = OrderedDict()
_TTS_CACHE_MAX = 64


def clear_tts_cache() -> None:
    with _TTS_CACHE_LOCK:
        _TTS_CACHE.clear()


def clean_text_for_speech(
    text: str, *, max_chars: int = 1200, pronunciation: str = "Javis"
) -> str:
    """Strip markdown/code and convert dotted `J.A.R.V.I.S` to smooth phonetic form (e.g. `Javis`)."""
    spoken_name = (pronunciation or "Javis").strip() or "Javis"
    cleaned = sanitize_assistant_output(text or "")
    cleaned = CODE_BLOCK_RE.sub(" detalhes de código na tela ", cleaned)
    cleaned = LINK_RE.sub(r"\1", cleaned)
    cleaned = INLINE_CODE_RE.sub(r"\1", cleaned)
    cleaned = MD_TOKENS_RE.sub(" ", cleaned)
    cleaned = JARVIS_DOTTED_RE.sub(spoken_name, cleaned)
    cleaned = JARVIS_WORD_RE.sub(spoken_name, cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if len(cleaned) > max_chars:
        cleaned = cleaned[:max_chars].rsplit(" ", 1)[0] + "."
    return cleaned


def build_jarvis_greeting(
    project_name: str = "",
    *,
    user_name: str = "",
    custom_greeting: str = "",
) -> str:
    """Instant spoken opening greeting (zero LLM wait, zero workspace scan)."""
    clean_user = (user_name or "").strip()
    clean_custom = (custom_greeting or "").strip()
    if clean_custom:
        rendered = clean_custom.replace("{nome}", clean_user or "senhor").replace(
            "{projeto}", project_name or ""
        )
        return re.sub(r"\s+", " ", rendered).strip()
    salutation = f"Olá, {clean_user}" if clean_user else "Olá, senhor"
    if project_name:
        return (
            f"{salutation}. J.A.R.V.I.S online no projeto {project_name}. "
            "O que gostaria de fazer agora?"
        )
    return f"{salutation}. J.A.R.V.I.S online. O que gostaria de fazer agora?"


async def synthesize_speech_mp3(
    text: str,
    *,
    preset_id: str = "jarvis_pt",
    pronunciation: str = "Javis",
) -> tuple[bytes, dict[str, Any]]:
    import edge_tts

    preset = VOICE_PRESETS.get(preset_id, VOICE_PRESETS["jarvis_pt"])
    spoken_pron = (pronunciation or "Javis").strip() or "Javis"
    spoken = clean_text_for_speech(text, pronunciation=spoken_pron)
    if not spoken:
        return b"", preset

    cache_key = (preset["id"], spoken_pron.lower(), spoken)
    with _TTS_CACHE_LOCK:
        cached = _TTS_CACHE.get(cache_key)
        if cached is not None:
            _TTS_CACHE.move_to_end(cache_key)
            return cached, preset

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
    audio_bytes = bytes(buf)

    if audio_bytes:
        with _TTS_CACHE_LOCK:
            _TTS_CACHE[cache_key] = audio_bytes
            if len(_TTS_CACHE) > _TTS_CACHE_MAX:
                _TTS_CACHE.popitem(last=False)

    return audio_bytes, preset


def detect_voice_capabilities(*, force_refresh: bool = False) -> dict[str, Any]:
    """Detect real local CPU/CUDA hardware for dual-mode STT (never guesses)."""
    global _CAPABILITIES_CACHE
    with _CAPABILITIES_LOCK:
        if _CAPABILITIES_CACHE is not None and not force_refresh:
            return {
                **_CAPABILITIES_CACHE,
                "loaded_modes": sorted(_WHISPER_MODELS.keys()),
            }

        cpu_threads = os.cpu_count() or 4
        cuda_count = 0
        cuda_types: list[str] = []
        gpu_name: str | None = None

        try:
            import ctranslate2

            cuda_count = int(ctranslate2.get_cuda_device_count())
            if cuda_count > 0:
                cuda_types = sorted(ctranslate2.get_supported_compute_types("cuda"))
        except Exception:
            cuda_count = 0

        nvidia_smi = shutil.which("nvidia-smi")
        if nvidia_smi:
            try:
                proc = subprocess.run(
                    [
                        nvidia_smi,
                        "--query-gpu=name,memory.total",
                        "--format=csv,noheader",
                    ],
                    capture_output=True,
                    text=True,
                    timeout=2.5,
                    shell=False,
                )
                if proc.returncode == 0 and proc.stdout.strip():
                    gpu_name = proc.stdout.strip().splitlines()[0].strip()
            except Exception:
                pass

        cuda_available = cuda_count > 0
        recommended_mode = "gpu" if cuda_available else "cpu"

        _CAPABILITIES_CACHE = {
            "cuda_available": cuda_available,
            "cuda_device_count": cuda_count,
            "cuda_compute_types": cuda_types,
            "gpu_name": gpu_name,
            "cpu_threads": cpu_threads,
            "recommended_mode": recommended_mode,
            "modes": {
                "cpu": {
                    "id": "cpu",
                    "label": "Sem GPU (CPU Rápido)",
                    "model": CPU_MODEL_NAME,
                    "compute_type": "int8",
                    "threads": min(8, cpu_threads),
                    "available": True,
                },
                "gpu": {
                    "id": "gpu",
                    "label": "GPU Local (CUDA)",
                    "model": GPU_MODEL_NAME,
                    "compute_type": "float16",
                    "available": cuda_available,
                    "gpu_name": gpu_name,
                },
            },
            "presets": list(VOICE_PRESETS.values()),
        }
        return {
            **_CAPABILITIES_CACHE,
            "loaded_modes": sorted(_WHISPER_MODELS.keys()),
        }


def _load_whisper_for_mode(compute_mode: str = "cpu") -> tuple[Any, str, str, str | None]:
    """Load or return cached WhisperModel for `cpu` or `gpu` (with safe CUDA→CPU fallback).
    Returns: (model, actual_device, model_name, fallback_reason)
    """
    requested = (compute_mode or "cpu").strip().lower()
    caps = detect_voice_capabilities()

    if requested == "auto":
        requested = caps["recommended_mode"]

    fallback_reason: str | None = None
    target_mode = "gpu" if requested == "gpu" else "cpu"

    if target_mode == "gpu" and not caps["cuda_available"]:
        target_mode = "cpu"
        fallback_reason = (
            "NVIDIA CUDA não detectada nesta máquina — usando CPU INT8 pré-aquecido."
        )

    if target_mode in _WHISPER_MODELS:
        model_name = GPU_MODEL_NAME if target_mode == "gpu" else CPU_MODEL_NAME
        return _WHISPER_MODELS[target_mode], target_mode, model_name, fallback_reason

    with _WHISPER_LOCK:
        if target_mode in _WHISPER_MODELS:
            model_name = GPU_MODEL_NAME if target_mode == "gpu" else CPU_MODEL_NAME
            return _WHISPER_MODELS[target_mode], target_mode, model_name, fallback_reason

        import numpy as np
        from faster_whisper import WhisperModel

        if target_mode == "gpu":
            # Try float16 first, then int8_float16, then clean fallback to CPU INT8
            last_err: Exception | None = None
            for ctype in ("float16", "int8_float16"):
                try:
                    m = WhisperModel(
                        GPU_MODEL_NAME,
                        device="cuda",
                        compute_type=ctype,
                    )
                    # Warmup pass so CUDA kernels are hot immediately
                    list(
                        m.transcribe(
                            np.zeros(4000, dtype=np.float32),
                            language="pt",
                            beam_size=1,
                            without_timestamps=True,
                        )[0]
                    )
                    _WHISPER_MODELS["gpu"] = m
                    return m, "gpu", GPU_MODEL_NAME, None
                except Exception as exc:
                    last_err = exc
            target_mode = "cpu"
            fallback_reason = (
                f"CUDA indisponível ({last_err}) — fallback automático para CPU INT8."
            )

        # CPU fast mode (INT8 quantized, up to 8 threads)
        if "cpu" not in _WHISPER_MODELS:
            threads = min(8, os.cpu_count() or 4)
            m = WhisperModel(
                CPU_MODEL_NAME,
                device="cpu",
                compute_type="int8",
                cpu_threads=threads,
            )
            # Warmup pass so CTranslate2 thread pool & kernels are hot
            list(
                m.transcribe(
                    np.zeros(4000, dtype=np.float32),
                    language="pt",
                    beam_size=1,
                    without_timestamps=True,
                )[0]
            )
            _WHISPER_MODELS["cpu"] = m
        return _WHISPER_MODELS["cpu"], "cpu", CPU_MODEL_NAME, fallback_reason


def warmup_voice_engine(compute_mode: str = "auto") -> dict[str, Any]:
    """Pre-load the Whisper STT model into RAM/VRAM (skipped for zero-CPU browser mode)."""
    if (compute_mode or "").strip().lower() == "browser":
        return {
            "ok": True,
            "requested_mode": "browser",
            "actual_device": "browser",
            "model_name": "web-speech-cloud",
            "elapsed_ms": 0.0,
            "fallback_reason": None,
        }
    t0 = time.perf_counter()
    _, actual_device, model_name, fallback_reason = _load_whisper_for_mode(compute_mode)
    elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
    return {
        "ok": True,
        "requested_mode": compute_mode,
        "actual_device": actual_device,
        "model_name": model_name,
        "elapsed_ms": elapsed_ms,
        "fallback_reason": fallback_reason,
    }


def decode_audio_in_memory(audio_bytes: bytes, *, sample_rate: int = 16000) -> Any:
    """Decode WebM/Opus/MP3/WAV bytes directly in memory via PyAV (compatible with PyAV 19+)."""
    import av
    import numpy as np

    resampler = av.AudioResampler(format="s16", layout="mono", rate=sample_rate)
    chunks: list[Any] = []
    try:
        with av.open(io.BytesIO(audio_bytes), mode="r") as container:
            audio_stream = next((s for s in container.streams if s.type == "audio"), None)
            if audio_stream is None:
                return np.zeros(0, dtype=np.float32)
            for frame in container.decode(audio_stream):
                for out in resampler.resample(frame):
                    chunks.append(out.to_ndarray().reshape(-1))
            for out in resampler.resample(None):
                chunks.append(out.to_ndarray().reshape(-1))
    except Exception:
        # Truncated/empty microphone segments should silently yield empty audio instead of HTTP 500
        return np.zeros(0, dtype=np.float32)

    if not chunks:
        return np.zeros(0, dtype=np.float32)
    return np.concatenate(chunks).astype(np.float32) / 32768.0


def transcribe_audio_bytes(
    audio_bytes: bytes,
    *,
    filename: str = "utterance.webm",
    language: str = "pt",
    compute_mode: str = "cpu",
) -> dict[str, Any]:
    """Transcribe microphone audio 100% locally via faster-whisper (CPU INT8 or CUDA FP16)."""
    t0 = time.perf_counter()
    if not audio_bytes or len(audio_bytes) < 400:
        return {
            "text": "",
            "elapsed_ms": 0.0,
            "actual_device": "cpu",
            "model_name": CPU_MODEL_NAME,
            "fallback_reason": None,
        }

    import numpy as np

    audio_np = decode_audio_in_memory(audio_bytes, sample_rate=16000)
    if audio_np.size < 1600:  # < 100ms audio
        return {
            "text": "",
            "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1),
            "actual_device": "cpu",
            "model_name": CPU_MODEL_NAME,
            "fallback_reason": None,
        }

    # Skip pure silence / room hum before touching Whisper (prevents hallucinations)
    rms = float(np.sqrt(np.mean(audio_np * audio_np)))
    if rms < 0.004:
        return {
            "text": "",
            "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1),
            "actual_device": "cpu",
            "model_name": CPU_MODEL_NAME,
            "fallback_reason": None,
        }

    model, actual_device, model_name, fallback_reason = _load_whisper_for_mode(
        compute_mode
    )
    lang_arg = language if language in {"pt", "en", "es"} else None
    segments, _ = model.transcribe(
        audio_np,
        language=lang_arg,
        beam_size=1,
        best_of=1,
        vad_filter=False,
        without_timestamps=True,
        condition_on_previous_text=False,
        initial_prompt=DEFAULT_STT_PROMPT if lang_arg == "pt" else None,
    )
    text = " ".join(
        seg.text.strip() for seg in segments if seg.text and seg.text.strip()
    ).strip()

    # Filter common short Whisper phantom phrases on near-silence clips
    low = text.lower().strip(".!?, ")
    if (
        low
        in {
            "obrigado",
            "obrigada",
            "legendas pela comunidade amara.org",
            "thank you",
            "you",
            "tchau",
        }
        and audio_np.size < 20000
    ):
        text = ""

    elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
    return {
        "text": text,
        "elapsed_ms": elapsed_ms,
        "actual_device": actual_device,
        "model_name": model_name,
        "fallback_reason": fallback_reason,
    }


def build_jarvis_voice_prompt(
    user_text: str,
    *,
    is_first_turn: bool,
    project_name: str = "",
    branch_name: str = "",
    user_name: str = "",
    user_role: str = "",
    user_context: str = "",
    allow_web_search: bool = True,
    allow_browser: bool = True,
) -> str:
    caps_parts: list[str] = []
    if allow_web_search:
        caps_parts.append("pesquisar na web")
    if allow_browser:
        caps_parts.append("abrir/controlar o navegador e executar ferramentas")
    caps_inline = (
        f" Você está autorizado a {' e '.join(caps_parts)} quando solicitado."
        if caps_parts
        else ""
    )
    if not is_first_turn:
        return (
            "[Modo ligação de voz J.A.R.V.I.S: responda de forma natural, falada, calma e "
            "direta em 2 a 4 frases, sem markdown ou blocos de código; só consulte arquivos "
            f"do projeto se o usuário pedir.{caps_inline}]\n"
            f"{user_text}"
        )

    scope = (
        f"Contexto opcional disponível: projeto `{project_name}` (branch `{branch_name or 'main'}`). "
        if project_name
        else ""
    )
    profile_parts: list[str] = []
    if (user_name or "").strip():
        profile_parts.append(f"Nome do usuário: {user_name.strip()}")
    if (user_role or "").strip():
        profile_parts.append(f"Papel: {user_role.strip()}")
    if (user_context or "").strip():
        profile_parts.append(f"Preferências/Contexto: {user_context.strip()[:600]}")
    profile_block = (
        "Perfil do usuário (" + " | ".join(profile_parts) + "). "
        if profile_parts
        else ""
    )
    return (
        "Você é J.A.R.V.I.S em uma ligação de voz em tempo real em português do Brasil. "
        "Fale com calma, clareza e elegância sutil (assistente executivo refinado), "
        "em 2 a 4 frases curtas e fluidas para serem faladas em voz alta — sem markdown, "
        "sem asteriscos, sem código e sem listas longas. "
        "REGRA CRÍTICA DE VELOCIDADE E CONTEXTO: NÃO consulte, varra, liste nem leia "
        "arquivos do workspace antes que o usuário peça algo concreto sobre o código; "
        "responda imediatamente com base no que ele disse e só inspecione arquivos se solicitado."
        f"{caps_inline} {profile_block}{scope}\n\n"
        f"Usuário disse: {user_text}"
    )


def stream_agy_voice_turn(
    *,
    command: list[str],
    cwd: Path,
    run_id: str,
    db_path: Path,
) -> Iterator[dict[str, Any]]:
    """Spawn `agy.exe --output-format stream-json` with sanitized env and yield live text_delta events."""
    cmd = command.copy()
    cmd[cmd.index("--output-format") + 1] = "stream-json"
    cmd.insert(1, "--disable-slash-commands")

    env = build_sanitized_env(run_id=run_id, db_path=db_path)
    proc = subprocess.Popen(
        cmd,
        cwd=str(cwd),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        shell=False,
    )

    stderr_parts: list[str] = []
    assert proc.stderr is not None
    stderr_reader = threading.Thread(target=lambda: stderr_parts.extend(proc.stderr), daemon=True)
    stderr_reader.start()
    conv_id = ""
    full_chunks: list[str] = []
    usage: dict[str, int] = {}
    final_response = ""
    errors: list[str] = []

    assert proc.stdout is not None
    try:
        for raw_line in proc.stdout:
            line = raw_line.strip()
            if not line.startswith("{"):
                continue
            try:
                evt = json.loads(line)
            except Exception:
                continue

            etype = evt.get("event")
            if etype == "init" and evt.get("conversation_id"):
                conv_id = str(evt["conversation_id"])
            elif etype == "step_update":
                su = evt.get("step_update") or {}
                if su.get("conversation_id"):
                    conv_id = str(su["conversation_id"])
                if su.get("step_type") == "agent_response":
                    delta = su.get("text_delta") or ""
                    if delta:
                        full_chunks.append(delta)
                        yield {"type": "delta", "text": delta}
                    if isinstance(su.get("usage"), dict):
                        u = su["usage"]
                        u_in = int(u.get("input_tokens") or 0)
                        u_out = int(u.get("output_tokens") or 0)
                        u_cache = int(u.get("cache_read_tokens") or 0)
                        u_write = int(u.get("cache_write_tokens") or u.get("cache_creation_tokens") or 0)
                        u_total = int(u.get("total_tokens") or 0)
                        if u_total == 0:
                            u_in += u_cache + u_write
                            u_total = u_in + u_out
                        usage = {
                            "input_tokens": u_in,
                            "output_tokens": u_out,
                            "cache_read_tokens": u_cache,
                            "total_tokens": u_total,
                        }
            elif etype == "result":
                res = evt.get("result") or {}
                if res.get("error") or res.get("status") not in {None, "SUCCESS"}:
                    errors.append(line)
                if res.get("conversation_id"):
                    conv_id = str(res["conversation_id"])
                if res.get("response"):
                    final_response = str(res["response"]).strip()
                if isinstance(res.get("usage"), dict):
                    u = res["usage"]
                    u_in = int(u.get("input_tokens") or 0)
                    u_out = int(u.get("output_tokens") or 0)
                    u_cache = int(u.get("cache_read_tokens") or 0)
                    u_write = int(u.get("cache_write_tokens") or u.get("cache_creation_tokens") or 0)
                    u_total = int(u.get("total_tokens") or 0)
                    if u_total == 0:
                        u_in += u_cache + u_write
                        u_total = u_in + u_out
                    usage = {
                        "input_tokens": u_in,
                        "output_tokens": u_out,
                        "cache_read_tokens": u_cache,
                        "total_tokens": u_total,
                    }
            elif etype == "error" or evt.get("type") == "error":
                errors.append(line)
    finally:
        if proc.poll() is None:
            try:
                proc.wait(timeout=15)
            except Exception:
                _terminate_process_tree(proc)
        stderr_reader.join(timeout=2)

    stderr_text = "".join(stderr_parts).strip()
    error_output = "\n".join(errors)
    assembled = final_response or "".join(full_chunks).strip()
    if proc.returncode != 0 or errors or not assembled:
        limited, reason = detect_rate_limit(error_output, stderr_text, proc.returncode or 0)
        if limited:
            yield {"type": "error", "error": reason, "rate_limited": True, "rate_limit_reason": reason}
            return
        yield {
            "type": "error",
            "error": stderr_text
            or error_output
            or "O CLI encerrou a ligação sem retornar uma resposta.",
        }
        return

    yield {
        "type": "done",
        "text": assembled or "Compreendido, senhor.",
        "session_id": conv_id,
        "usage": usage,
    }
