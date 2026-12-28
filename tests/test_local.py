from pathlib import Path
from typing import Any

from agente_voz.config import Settings
from agente_voz.providers.local import LocalAssistant, SentenceBuffer
from agente_voz.session import TranscriptRecorder
from agente_voz.tools import build_registry


class FakeOllama:
    """Ollama simulado: primero pide una herramienta, luego responde."""

    def __init__(self, rounds: list[list[dict[str, Any]]]) -> None:
        self.rounds = rounds
        self.calls: list[list[dict[str, Any]]] = []

    def chat_stream(self, messages, tools):
        self.calls.append([dict(m) for m in messages])
        yield from self.rounds.pop(0)


def make_assistant(tmp_path: Path, fake: FakeOllama, allow_web: bool = False):
    settings = Settings(output_dir=tmp_path / "output")
    registry = build_registry(settings.output_dir)
    transcript = TranscriptRecorder(settings.output_dir, "local")
    assistant = LocalAssistant(
        settings, registry, fake, allow_web=allow_web, transcript=transcript
    )
    return assistant, transcript


def test_tool_loop_completo(tmp_path: Path):
    fake = FakeOllama([
        [{"content": "", "tool_calls": [{
            "function": {"name": "get_current_datetime", "arguments": {}}
        }]}],
        [{"content": "Son las una y media. ", "tool_calls": []},
         {"content": "¿Algo más?", "tool_calls": []}],
    ])
    assistant, transcript = make_assistant(tmp_path, fake)
    spoken: list[str] = []
    reply = assistant.handle_text("¿qué hora es?", speak=spoken.append)

    assert reply == "Son las una y media. ¿Algo más?"
    assert spoken == ["Son las una y media.", "¿Algo más?"]
    # La segunda ronda recibió el resultado de la herramienta.
    tool_messages = [m for m in fake.calls[1] if m["role"] == "tool"]
    assert tool_messages and tool_messages[0]["tool_name"] == "get_current_datetime"
    saved = transcript.save()
    assert saved is not None and "¿qué hora es?" in saved.read_text(encoding="utf-8")


def test_busqueda_bloqueada_sin_allow_web(tmp_path: Path):
    fake = FakeOllama([
        [{"content": "", "tool_calls": [{
            "function": {"name": "searchweb", "arguments": {"query": "clima"}}
        }]}],
        [{"content": "No puedo buscar sin --allow-web.", "tool_calls": []}],
    ])
    assistant, _ = make_assistant(tmp_path, fake, allow_web=False)
    assistant.handle_text("busca el clima")
    tool_messages = [m for m in fake.calls[1] if m["role"] == "tool"]
    assert "desactivada" in tool_messages[0]["content"]


def test_argumentos_como_texto_json(tmp_path: Path):
    fake = FakeOllama([
        [{"content": "", "tool_calls": [{
            "function": {
                "name": "save_markdown_note",
                "arguments": '{"title": "Ideas", "data": "probar Jarvis"}',
            }
        }]}],
        [{"content": "Nota guardada.", "tool_calls": []}],
    ])
    assistant, _ = make_assistant(tmp_path, fake)
    assert assistant.handle_text("guarda una nota") == "Nota guardada."
    assert (tmp_path / "output" / "Ideas.md").exists()


def test_limite_de_rondas(tmp_path: Path):
    loop = [{"content": "", "tool_calls": [{
        "function": {"name": "get_current_datetime", "arguments": {}}
    }]}]
    fake = FakeOllama([list(loop) for _ in range(10)])
    assistant, _ = make_assistant(tmp_path, fake)
    reply = assistant.handle_text("hora")
    assert "enredé" in reply


def test_sentence_buffer():
    buffer = SentenceBuffer()
    assert buffer.feed("Hola, soy Jarvis") == []
    assert buffer.feed(". ¿En qué te ayudo? Y luego") == [
        "Hola, soy Jarvis.",
        "¿En qué te ayudo?",
    ]
    assert buffer.flush() == "Y luego"
