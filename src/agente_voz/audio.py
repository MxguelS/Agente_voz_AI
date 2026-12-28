"""Grabación y reproducción de audio con sounddevice (extra [local]/[wake]).

Requiere PortAudio en el sistema: en Linux `sudo apt install portaudio19-dev`,
en macOS `brew install portaudio`; en Windows el wheel ya lo incluye.
"""

from __future__ import annotations

import math
from typing import Any

from agente_voz.errors import AgenteVozError, MissingDependencyError

SAMPLE_RATE = 16000


def _sounddevice() -> Any:
    try:
        import sounddevice
    except ImportError:
        raise MissingDependencyError("sounddevice", "local") from None
    return sounddevice


def _numpy() -> Any:
    try:
        import numpy
    except ImportError:
        raise MissingDependencyError("numpy", "local") from None
    return numpy


def list_devices() -> list[str]:
    """Dispositivos de audio visibles, una línea por dispositivo."""
    sd = _sounddevice()
    lines = []
    for index, device in enumerate(sd.query_devices()):
        kind = []
        if device["max_input_channels"] > 0:
            kind.append("micrófono")
        if device["max_output_channels"] > 0:
            kind.append("altavoz")
        lines.append(f"{index}: {device['name']} ({', '.join(kind) or 'sin canales'})")
    return lines


def has_microphone() -> bool:
    sd = _sounddevice()
    return any(d["max_input_channels"] > 0 for d in sd.query_devices())


def record_until_silence(
    *,
    sample_rate: int = SAMPLE_RATE,
    silence_seconds: float = 1.2,
    max_seconds: float = 30.0,
    energy_threshold: float = 0.01,
) -> Any:
    """Graba desde el micrófono hasta detectar silencio tras hablar.

    Devuelve un arreglo numpy float32 mono a 16 kHz, listo para Whisper.
    La detección de fin de frase es por energía; el VAD de Silero de
    faster-whisper limpia los silencios al transcribir.
    """
    sd = _sounddevice()
    np = _numpy()
    block = int(sample_rate * 0.1)  # bloques de 100 ms
    frames: list[Any] = []
    silent_blocks = 0
    heard_speech = False
    max_blocks = int(max_seconds / 0.1)
    silence_limit = max(1, int(silence_seconds / 0.1))
    try:
        with sd.InputStream(
            samplerate=sample_rate, channels=1, dtype="float32", blocksize=block
        ) as stream:
            for _ in range(max_blocks):
                data, _overflow = stream.read(block)
                frames.append(data.copy())
                energy = float(np.sqrt(np.mean(np.square(data))))
                if energy > energy_threshold:
                    heard_speech = True
                    silent_blocks = 0
                elif heard_speech:
                    silent_blocks += 1
                    if silent_blocks >= silence_limit:
                        break
    except Exception as exc:
        raise AgenteVozError(
            "No pude abrir el micrófono. Revisa que esté conectado y con "
            "permiso, y prueba `agente-voz devices`."
        ) from exc
    if not frames:
        return np.zeros(0, dtype="float32")
    return np.concatenate(frames).flatten().astype("float32")


def play(samples: Any, sample_rate: int) -> None:
    """Reproduce audio float32 mono y espera a que termine."""
    sd = _sounddevice()
    np = _numpy()
    data = np.asarray(samples, dtype="float32").flatten()
    if data.size == 0:
        return
    peak = float(np.max(np.abs(data)))
    if peak > 1.0:
        data = data / peak
    sd.play(data, samplerate=sample_rate)
    sd.wait()


def stop_playback() -> None:
    """Detiene la reproducción en curso (para interrumpir al agente)."""
    try:
        _sounddevice().stop()
    except AgenteVozError:
        pass


def rms(samples: Any) -> float:
    """Energía RMS de un bloque de audio, para pruebas y calibración."""
    if len(samples) == 0:
        return 0.0
    return math.sqrt(sum(float(s) * float(s) for s in samples) / len(samples))
