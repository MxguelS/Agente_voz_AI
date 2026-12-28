"""Modo ElevenLabs: conversación por voz con el agente de la nube.

Las herramientas se registran desde el registro compartido con sus nombres
exactos; deben coincidir con las client tools configuradas en el dashboard
de ElevenLabs (ver tabla en el README).
"""

from __future__ import annotations

import signal
from typing import Any

from agente_voz.config import Settings
from agente_voz.errors import MissingDependencyError
from agente_voz.session import TranscriptRecorder
from agente_voz.tools import ToolRegistry


def build_client_tools(registry: ToolRegistry, *, allow_web: bool = True) -> Any:
    """ClientTools de ElevenLabs respaldado por el registro compartido."""
    try:
        from elevenlabs.conversational_ai.conversation import ClientTools
    except ImportError:
        raise MissingDependencyError("elevenlabs", "elevenlabs") from None

    client_tools = ClientTools()
    for tool in registry.all():
        def handler(parameters: dict[str, Any], _name: str = tool.name) -> str:
            return registry.execute(_name, parameters, allow_web=allow_web)

        client_tools.register(tool.name, handler)
    return client_tools


def run_elevenlabs(
    settings: Settings,
    registry: ToolRegistry,
    *,
    latency: bool = False,
) -> int:
    """Inicia la sesión de voz con ElevenLabs y guarda la transcripción."""
    try:
        from elevenlabs.client import ElevenLabs
        from elevenlabs.conversational_ai.conversation import Conversation
        from elevenlabs.conversational_ai.default_audio_interface import (
            DefaultAudioInterface,
        )
    except ImportError:
        raise MissingDependencyError("elevenlabs", "elevenlabs") from None

    transcript = TranscriptRecorder(settings.output_dir, "elevenlabs")

    def on_agent_response(response: str) -> None:
        print(f"Agente: {response}")
        transcript.add("assistant", response)

    def on_user_transcript(text: str) -> None:
        print(f"Tú: {text}")
        transcript.add("user", text)

    callbacks: dict[str, Any] = {
        "callback_agent_response": on_agent_response,
        "callback_agent_response_correction": (
            lambda original, corrected: print(f"Agente: {original} -> {corrected}")
        ),
        "callback_user_transcript": on_user_transcript,
        "callback_unhandled_client_tool_call": (
            lambda call: print(
                "Aviso: el agente pidió una herramienta no registrada: "
                f"{call.get('tool_name', 'desconocida')}. Revisa la tabla del README."
            )
        ),
        "callback_disconnect": lambda _details: print("Sesión desconectada."),
    }
    if latency:
        callbacks["callback_latency_measurement"] = (
            lambda ms: print(f"Latencia: {ms} ms")
        )

    conversation = Conversation(
        ElevenLabs(api_key=settings.elevenlabs_api_key),
        settings.agent_id,
        client_tools=build_client_tools(registry, allow_web=True),
        requires_auth=bool(settings.elevenlabs_api_key),
        audio_interface=DefaultAudioInterface(),
        **callbacks,
    )

    # Ctrl+C se registra ANTES de iniciar: si no, la primera pulsación
    # durante el arranque mataría el proceso sin cerrar la sesión.
    signal.signal(signal.SIGINT, lambda *_: conversation.end_session())

    print("Modo ElevenLabs. Habla cuando quieras; Ctrl+C para terminar.")
    try:
        conversation.start_session()
        conversation_id = conversation.wait_for_session_end()
        print(f"Conversación terminada: {conversation_id}")
    finally:
        saved = transcript.save()
        if saved:
            print(f"Transcripción guardada en {saved}")
    return 0
