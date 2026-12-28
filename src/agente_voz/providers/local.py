"""Modo local 100% offline: faster-whisper + Ollama + Piper.

Nada sale de la máquina: el audio se transcribe local, el cerebro es Ollama
en localhost y la voz la sintetiza Piper. La única herramienta que saldría
a internet (searchweb) está apagada salvo que se pase --allow-web.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, Protocol

from agente_voz.config import Settings
from agente_voz.errors import AgenteVozError, MissingDependencyError
from agente_voz.session import TranscriptRecorder
from agente_voz.tools import ToolRegistry

MAX_TOOL_ROUNDS = 5
MAX_HISTORY_TURNS = 20


class ChatClient(Protocol):
    def chat_stream(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> Iterator[dict[str, Any]]:
        """Genera fragmentos {content, tool_calls} de la respuesta."""
        ...


class OllamaClient:
    """Cliente mínimo de Ollama sobre HTTP local, con streaming."""

    def __init__(self, host: str, model: str, num_ctx: int = 4096) -> None:
        self.host = host.rstrip("/")
        self.model = model
        self.num_ctx = num_ctx

    def chat_stream(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> Iterator[dict[str, Any]]:
        try:
            import httpx
        except ImportError:
            raise MissingDependencyError("httpx", "local") from None
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "stream": True,
            "think": False,
            "options": {"num_ctx": self.num_ctx, "temperature": 0.7},
        }
        if tools:
            payload["tools"] = tools
        try:
            with httpx.stream(
                "POST", f"{self.host}/api/chat", json=payload, timeout=120.0
            ) as response:
                if response.status_code == 404:
                    raise AgenteVozError(
                        f"Ollama no tiene el modelo {self.model}. "
                        f"Descárgalo con: ollama pull {self.model}"
                    )
                response.raise_for_status()
                for line in response.iter_lines():
                    if not line.strip():
                        continue
                    data = json.loads(line)
                    message = data.get("message", {})
                    yield {
                        "content": message.get("content", ""),
                        "tool_calls": message.get("tool_calls") or [],
                    }
        except AgenteVozError:
            raise
        except Exception as exc:
            raise AgenteVozError(
                f"No pude hablar con Ollama en {self.host}. "
                "¿Está Ollama abierto? Revisa con `agente-voz check --mode local`."
            ) from exc


_SENTENCE_END = re.compile(r"(?<=[.!?…])\s+")


class SentenceBuffer:
    """Acumula texto en streaming y suelta frases completas para hablar."""

    def __init__(self) -> None:
        self._pending = ""

    def feed(self, text: str) -> list[str]:
        self._pending += text
        parts = _SENTENCE_END.split(self._pending)
        if len(parts) == 1:
            return []
        self._pending = parts[-1]
        return [p.strip() for p in parts[:-1] if p.strip()]

    def flush(self) -> str:
        rest = self._pending.strip()
        self._pending = ""
        return rest


class LocalAssistant:
    """Cerebro local: historial, personalidad y bucle de herramientas."""

    def __init__(
        self,
        settings: Settings,
        registry: ToolRegistry,
        client: ChatClient,
        *,
        allow_web: bool = False,
        transcript: TranscriptRecorder | None = None,
    ) -> None:
        self.settings = settings
        self.registry = registry
        self.client = client
        self.allow_web = allow_web
        self.transcript = transcript
        self.messages: list[dict[str, Any]] = [
            {"role": "system", "content": settings.personality}
        ]

    def _trim_history(self) -> None:
        system = self.messages[:1]
        rest = self.messages[1:]
        if len(rest) > MAX_HISTORY_TURNS * 2:
            rest = rest[-MAX_HISTORY_TURNS * 2:]
        self.messages = system + rest

    def handle_text(
        self,
        text: str,
        speak: Callable[[str], None] | None = None,
    ) -> str:
        """Procesa un turno: piensa, usa herramientas si hace falta y responde.

        Si se pasa `speak`, cada frase completa se dice en cuanto llega,
        sin esperar a que termine toda la respuesta.
        """
        self.messages.append({"role": "user", "content": text})
        if self.transcript:
            self.transcript.add("user", text)
        tools = [t.ollama_schema() for t in self.registry.available(self.allow_web)]
        final_text = ""

        for _round in range(MAX_TOOL_ROUNDS + 1):
            buffer = SentenceBuffer()
            content_parts: list[str] = []
            tool_calls: list[dict[str, Any]] = []
            for chunk in self.client.chat_stream(self.messages, tools):
                piece = chunk.get("content", "")
                if piece:
                    content_parts.append(piece)
                    if speak and not tool_calls:
                        for sentence in buffer.feed(piece):
                            speak(sentence)
                if chunk.get("tool_calls"):
                    tool_calls.extend(chunk["tool_calls"])
            content = "".join(content_parts).strip()

            if not tool_calls:
                final_text = content
                if speak:
                    rest = buffer.flush()
                    if rest:
                        speak(rest)
                self.messages.append({"role": "assistant", "content": final_text})
                break

            self.messages.append(
                {"role": "assistant", "content": content, "tool_calls": tool_calls}
            )
            for call in tool_calls:
                function = call.get("function", {})
                name = function.get("name", "")
                arguments = function.get("arguments") or {}
                if isinstance(arguments, str):
                    try:
                        arguments = json.loads(arguments)
                    except json.JSONDecodeError:
                        arguments = {}
                result = self.registry.execute(
                    name, arguments, allow_web=self.allow_web
                )
                self.messages.append(
                    {"role": "tool", "content": result, "tool_name": name}
                )
        else:
            final_text = "Me enredé usando herramientas. ¿Me lo repites más simple?"
            if speak:
                speak(final_text)
            self.messages.append({"role": "assistant", "content": final_text})

        if self.transcript:
            self.transcript.add("assistant", final_text)
        self._trim_history()
        return final_text


class WhisperTranscriber:
    """Transcripción local con faster-whisper (extra [local])."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._model: Any = None

    def _load(self) -> Any:
        if self._model is None:
            try:
                from faster_whisper import WhisperModel
            except ImportError:
                raise MissingDependencyError("faster-whisper", "local") from None
            self._model = WhisperModel(
                self.settings.whisper_model,
                device=self.settings.whisper_device,
                compute_type=self.settings.whisper_compute_type,
            )
        return self._model

    def transcribe(self, audio: Any) -> str:
        """Transcribe audio (arreglo float32 16 kHz o ruta a un archivo)."""
        model = self._load()
        segments, _info = model.transcribe(
            audio,
            language=self.settings.whisper_language,
            vad_filter=True,
            beam_size=5,
        )
        return " ".join(segment.text.strip() for segment in segments).strip()


def _piper_voice_candidates(settings: Settings) -> list[Path]:
    candidates: list[Path] = []
    if settings.piper_voice_path:
        candidates.append(Path(settings.piper_voice_path))
    candidates.append(Path.cwd() / f"{settings.piper_voice}.onnx")
    candidates.append(
        Path.home() / ".local" / "share" / "agente-voz" / "voices"
        / f"{settings.piper_voice}.onnx"
    )
    return candidates


class PiperSpeaker:
    """Síntesis de voz local con Piper (extra [local])."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._voice: Any = None

    def _load(self) -> Any:
        if self._voice is None:
            try:
                from piper_tts import PiperVoice
            except ImportError:
                try:
                    from piper import PiperVoice  # versiones anteriores
                except ImportError:
                    raise MissingDependencyError("piper-tts", "local") from None
            for candidate in _piper_voice_candidates(self.settings):
                if candidate.is_file():
                    self._voice = PiperVoice.load(str(candidate))
                    break
            else:
                raise AgenteVozError(
                    f"No encuentro la voz {self.settings.piper_voice}.onnx. "
                    f"Descárgala con: python -m piper_tts.download_voices "
                    f"{self.settings.piper_voice} y deja el .onnx en esta "
                    "carpeta, o define PIPER_VOICE_PATH en tu .env."
                )
        return self._voice

    def speak(self, text: str) -> None:
        from agente_voz.audio import play

        voice = self._load()
        for chunk in voice.synthesize(text):
            play(chunk.audio_float_array, chunk.sample_rate)


def run_local(
    settings: Settings,
    registry: ToolRegistry,
    *,
    allow_web: bool = False,
    wake_word: bool = False,
) -> int:
    """Bucle de conversación local: tecla (o wake word), hablar, responder."""
    from agente_voz.audio import record_until_silence, stop_playback

    transcript = TranscriptRecorder(settings.output_dir, "local")
    assistant = LocalAssistant(
        settings,
        registry,
        OllamaClient(settings.ollama_host, settings.ollama_model, settings.ollama_num_ctx),
        allow_web=allow_web,
        transcript=transcript,
    )
    transcriber = WhisperTranscriber(settings)
    speaker = PiperSpeaker(settings)

    print("Modo local 100% offline. Ctrl+C para salir.")
    if allow_web:
        print("Búsqueda web activada (--allow-web): searchweb sí sale a internet.")
    try:
        while True:
            if wake_word:
                from agente_voz.wake import wait_for_wake_word

                print('Di "Hey Jarvis" para hablar…')
                wait_for_wake_word(settings.wake_threshold)
            else:
                try:
                    input("Pulsa Enter y habla… ")
                except EOFError:
                    break
            audio = record_until_silence()
            text = transcriber.transcribe(audio)
            if not text:
                print("No te escuché. Inténtalo de nuevo.")
                continue
            print(f"Tú: {text}")
            try:
                reply = assistant.handle_text(text, speak=speaker.speak)
                print(f"Agente: {reply}")
            except KeyboardInterrupt:
                stop_playback()
                print("\nInterrumpido. Te escucho de nuevo.")
    except KeyboardInterrupt:
        print("\nCerrando…")
    finally:
        saved = transcript.save()
        if saved:
            print(f"Transcripción guardada en {saved}")
    return 0
