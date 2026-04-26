
import os
import signal
from dotenv import load_dotenv #Importar variables declaradas en .env

from elevenlabs.client import ElevenLabs
from elevenlabs.conversational_ai.conversation import Conversation
from elevenlabs.conversational_ai.default_audio_interface import DefaultAudioInterface
from tools import client_tools

load_dotenv() #Cargar las variables

agent_id = os.getenv("AGENT_ID")
api_key = os.getenv("ELEVENLABS_API_KEY")

elevenlabs = ElevenLabs(api_key=api_key)

conversation = Conversation(
    # Cliente de la API y ID del agente
    elevenlabs,
    agent_id,
    client_tools=client_tools,  # Herramientas personalizadas del asistente

    # Requiere autenticación si existe una API_KEY
    requires_auth=bool(api_key),

    # Usa la interfaz de audio por defecto
    audio_interface=DefaultAudioInterface(),

    # Callbacks simples que imprimen la conversación en consola
    callback_agent_response=lambda response: print(f"Agent: {response}"),  # Respuesta del agente
    callback_agent_response_correction=lambda original, corrected: print(f"Agent: {original} -> {corrected}"),  # Corrección de respuesta
    callback_user_transcript=lambda transcript: print(f"User: {transcript}"),  # Lo que dice el usuario

    # Descomentar si quieres ver la latencia (tiempo de respuesta)
    # callback_latency_measurement=lambda latency: print(f"Latency: {latency}ms"),

    # Descomentar si quieres recibir datos de alineación del audio (timing por carácter)
    # callback_audio_alignment=lambda alignment: print(f"Alignment: {alignment.chars}"),
)

# Inicia la sesión de conversación
conversation.start_session(
    # user_id=user_id  # Campo opcional para identificar al usuario
)

signal.signal(signal.SIGINT, lambda sig, frame: conversation.end_session())

conversation_id = conversation.wait_for_session_end()
print(f"Conversation ID: {conversation_id}")


