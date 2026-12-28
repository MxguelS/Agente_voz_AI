"""Configuración validada desde variables de entorno y archivo .env."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

from agente_voz.errors import ConfigError

DEFAULT_PERSONALITY = (
    "Eres Jarvis, un asistente de voz breve, claro y con un toque de humor seco. "
    "Responde en español, en frases cortas pensadas para escucharse, sin markdown "
    "ni listas largas. Si necesitas datos actuales o acciones, usa las herramientas."
)

VALID_MODES = ("elevenlabs", "local")


@dataclass
class Settings:
    """Ajustes del agente. Los valores por defecto caben en 8 GB de RAM."""

    mode: str = "elevenlabs"
    elevenlabs_api_key: str = ""
    agent_id: str = ""
    ollama_host: str = "http://localhost:11434"
    ollama_model: str = "qwen3:4b"
    ollama_num_ctx: int = 4096
    whisper_model: str = "small"
    whisper_device: str = "cpu"
    whisper_compute_type: str = "int8"
    whisper_language: str = "es"
    piper_voice: str = "es_MX-ald-medium"
    piper_voice_path: str = ""
    output_dir: Path = field(default_factory=lambda: Path("output"))
    personality: str = DEFAULT_PERSONALITY
    wake_threshold: float = 0.5
    search_max_results: int = 5
    search_region: str = "es-es"

    def problems_for_mode(self, mode: str) -> list[str]:
        """Problemas de configuración para un modo, en lenguaje accionable."""
        problems: list[str] = []
        if mode not in VALID_MODES:
            problems.append(
                f"Modo '{mode}' no válido. Usa 'elevenlabs' o 'local'."
            )
            return problems
        if mode == "elevenlabs":
            if not self.agent_id:
                problems.append(
                    "Falta AGENT_ID en tu .env: es el ID del agente creado en "
                    "ElevenLabs (dashboard → Agents → tu agente)."
                )
            if not self.elevenlabs_api_key:
                problems.append(
                    "Falta ELEVENLABS_API_KEY en tu .env: genera una en "
                    "ElevenLabs → Profile → API Keys."
                )
        if mode == "local":
            if not self.ollama_model:
                problems.append("Falta OLLAMA_MODEL en tu .env (ej. qwen3:4b).")
            if not self.ollama_host.startswith(("http://localhost", "http://127.0.0.1")):
                problems.append(
                    "OLLAMA_HOST no apunta a tu máquina. El modo local es 100% "
                    "offline: usa http://localhost:11434."
                )
        if not 0 < self.wake_threshold < 1:
            problems.append("WAKE_THRESHOLD debe estar entre 0 y 1 (ej. 0.5).")
        return problems

    def require_mode(self, mode: str) -> None:
        problems = self.problems_for_mode(mode)
        if problems:
            raise ConfigError("\n".join(f"- {p}" for p in problems))


def _parse_int(env: Mapping[str, str], name: str, default: int) -> int:
    raw = env.get(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        raise ConfigError(f"{name} debe ser un número entero, no '{raw}'.") from None


def _parse_float(env: Mapping[str, str], name: str, default: float) -> float:
    raw = env.get(name, "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        raise ConfigError(f"{name} debe ser un número, no '{raw}'.") from None


def load_settings(
    env_file: str | Path | None = None,
    environ: Mapping[str, str] | None = None,
) -> Settings:
    """Carga ajustes desde .env (si existe) y el entorno.

    Las variables ya presentes en el entorno tienen prioridad sobre el .env.
    """
    if environ is None:
        load_dotenv(env_file or Path(".env"), override=False)
        environ = os.environ

    def get(name: str, default: str = "") -> str:
        return environ.get(name, default).strip()

    mode = get("AGENTE_VOZ_MODE", "elevenlabs").lower()
    if mode not in VALID_MODES:
        raise ConfigError(
            f"AGENTE_VOZ_MODE='{mode}' no es válido. Usa 'elevenlabs' o 'local'."
        )

    return Settings(
        mode=mode,
        elevenlabs_api_key=get("ELEVENLABS_API_KEY"),
        agent_id=get("AGENT_ID"),
        ollama_host=get("OLLAMA_HOST", "http://localhost:11434").rstrip("/"),
        ollama_model=get("OLLAMA_MODEL", "qwen3:4b"),
        ollama_num_ctx=_parse_int(environ, "OLLAMA_NUM_CTX", 4096),
        whisper_model=get("WHISPER_MODEL", "small"),
        whisper_device=get("WHISPER_DEVICE", "cpu"),
        whisper_compute_type=get("WHISPER_COMPUTE_TYPE", "int8"),
        whisper_language=get("WHISPER_LANGUAGE", "es"),
        piper_voice=get("PIPER_VOICE", "es_MX-ald-medium"),
        piper_voice_path=get("PIPER_VOICE_PATH"),
        output_dir=Path(get("OUTPUT_DIR", "output")),
        personality=get("PERSONALITY", DEFAULT_PERSONALITY),
        wake_threshold=_parse_float(environ, "WAKE_THRESHOLD", 0.5),
        search_max_results=_parse_int(environ, "SEARCH_MAX_RESULTS", 5),
        search_region=get("SEARCH_REGION", "es-es"),
    )
