"""Diagnóstico `agente-voz check`: nunca crashea, siempre explica qué falta."""

from __future__ import annotations

import importlib.util
import sys
from dataclasses import dataclass
from pathlib import Path

from agente_voz.config import Settings


@dataclass
class Check:
    name: str
    ok: bool
    detail: str
    critical: bool = True


def _dep_check(name: str, module: str, extra: str) -> Check:
    found = importlib.util.find_spec(module) is not None
    if found:
        return Check(name, True, "instalado")
    return Check(
        name, False, f'falta; instala con pip install "agente-voz[{extra}]"'
    )


def _ollama_checks(settings: Settings) -> list[Check]:
    checks: list[Check] = []
    if importlib.util.find_spec("httpx") is None:
        checks.append(Check(
            "Ollama alcanzable", False,
            'falta httpx; instala con pip install "agente-voz[local]"',
        ))
        return checks
    import httpx

    try:
        response = httpx.get(f"{settings.ollama_host}/api/tags", timeout=2.0)
        response.raise_for_status()
        models = [m.get("name", "") for m in response.json().get("models", [])]
    except Exception:
        checks.append(Check(
            "Ollama alcanzable", False,
            f"no responde en {settings.ollama_host}. ¿Está Ollama abierto? "
            "Instálalo desde ollama.com y deja el servicio corriendo.",
        ))
        return checks
    checks.append(Check("Ollama alcanzable", True, settings.ollama_host))
    wanted = settings.ollama_model
    present = any(m == wanted or m.startswith(wanted.split(":")[0] + ":") for m in models)
    if present:
        checks.append(Check("Modelo de Ollama", True, wanted))
    else:
        checks.append(Check(
            "Modelo de Ollama", False,
            f"falta {wanted}; descárgalo con: ollama pull {wanted}",
        ))
    return checks


def _piper_voice_check(settings: Settings) -> Check:
    candidates: list[Path] = []
    if settings.piper_voice_path:
        candidates.append(Path(settings.piper_voice_path))
    candidates.append(Path.cwd() / f"{settings.piper_voice}.onnx")
    candidates.append(
        Path.home() / ".local" / "share" / "agente-voz" / "voices"
        / f"{settings.piper_voice}.onnx"
    )
    for candidate in candidates:
        if candidate.is_file():
            return Check("Voz de Piper", True, candidate.name)
    return Check(
        "Voz de Piper", False,
        f"falta {settings.piper_voice}.onnx; descárgala con: "
        f"python -m piper_tts.download_voices {settings.piper_voice} "
        "(o define PIPER_VOICE_PATH en tu .env)",
    )


def _microphone_check() -> Check:
    if importlib.util.find_spec("sounddevice") is None:
        return Check(
            "Micrófono", False,
            'falta sounddevice; instala con pip install "agente-voz[local]"',
            critical=False,
        )
    try:
        from agente_voz.audio import has_microphone

        if has_microphone():
            return Check("Micrófono", True, "detectado", critical=False)
        return Check(
            "Micrófono", False,
            "no se detecta ninguno; revisa conexión y permisos",
            critical=False,
        )
    except Exception:
        return Check(
            "Micrófono", False,
            "no se pudo consultar; ¿falta PortAudio en el sistema?",
            critical=False,
        )


def _ram_check() -> Check:
    try:
        import psutil

        available_gb = psutil.virtual_memory().available / 1e9
    except Exception:
        return Check("RAM libre", True, "no se pudo medir", critical=False)
    if available_gb < 2.0:
        return Check(
            "RAM libre", False,
            f"solo {available_gb:.1f} GB libres; el modo local puede ir justo. "
            "Cierra programas o usa WHISPER_MODEL=base.",
            critical=False,
        )
    return Check("RAM libre", True, f"{available_gb:.1f} GB", critical=False)


def run_checks(settings: Settings, mode: str) -> list[Check]:
    """Lista de chequeos para un modo. Pensada para no lanzar excepciones."""
    checks: list[Check] = []
    version = ".".join(str(v) for v in sys.version_info[:3])
    checks.append(Check(
        "Python", sys.version_info >= (3, 11), f"{version} (se requiere >= 3.11)"
    ))
    for problem in settings.problems_for_mode(mode):
        checks.append(Check("Configuración .env", False, problem))
    if not settings.problems_for_mode(mode):
        checks.append(Check("Configuración .env", True, f"modo {mode} listo"))

    if mode == "elevenlabs":
        checks.append(_dep_check("ElevenLabs SDK", "elevenlabs", "elevenlabs"))
        checks.append(_dep_check("PyAudio (micrófono/altavoz)", "pyaudio", "elevenlabs"))
    else:
        checks.append(_dep_check("faster-whisper", "faster_whisper", "local"))
        checks.append(_dep_check("Piper TTS", "piper_tts", "local"))
        checks.append(_dep_check("sounddevice", "sounddevice", "local"))
        checks.append(_dep_check("httpx", "httpx", "local"))
        checks.extend(_ollama_checks(settings))
        checks.append(_piper_voice_check(settings))
    checks.append(_microphone_check())
    checks.append(_ram_check())
    return checks


def format_checks(checks: list[Check]) -> str:
    lines = []
    for check in checks:
        mark = "✓" if check.ok else "✗"
        lines.append(f"{mark} {check.name}: {check.detail}")
    return "\n".join(lines)
