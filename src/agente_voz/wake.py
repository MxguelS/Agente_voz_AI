"""Wake word opcional "Hey Jarvis" con openWakeWord (extra [wake]).

El modelo preentrenado se descarga en el primer uso; no viene en el repo.
Ese modelo tiene licencia Creative Commons no comercial: uso personal.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from agente_voz.audio import SAMPLE_RATE, _numpy, _sounddevice
from agente_voz.errors import AgenteVozError, MissingDependencyError

WAKE_MODEL = "hey_jarvis"
FRAME_SAMPLES = 1280  # 80 ms a 16 kHz, lo que espera openWakeWord


def _load_model() -> Any:
    try:
        import openwakeword
        from openwakeword.model import Model
    except ImportError:
        raise MissingDependencyError("openwakeword", "wake") from None
    try:
        openwakeword.utils.download_models([WAKE_MODEL])
    except Exception:
        pass  # si ya está descargado, download_models puede fallar sin red
    try:
        return Model(wakeword_models=[WAKE_MODEL], inference_framework="onnx")
    except Exception as exc:
        raise AgenteVozError(
            "No pude cargar el modelo de wake word. Revisa tu conexión la "
            "primera vez (se descarga) o usa la tecla para hablar."
        ) from exc


def score_frame(model: Any, frame_int16: Any) -> float:
    """Puntaje 0-1 de que el frame contiene la wake word."""
    prediction = model.predict(frame_int16)
    if isinstance(prediction, dict):
        return float(prediction.get(WAKE_MODEL, 0.0))
    return float(prediction)


def listen_scores(model: Any | None = None) -> Iterator[float]:
    """Genera puntajes en vivo desde el micrófono, frame a frame."""
    sd = _sounddevice()
    np = _numpy()
    model = model or _load_model()
    with sd.InputStream(
        samplerate=SAMPLE_RATE, channels=1, dtype="int16", blocksize=FRAME_SAMPLES
    ) as stream:
        while True:
            data, _overflow = stream.read(FRAME_SAMPLES)
            frame = np.asarray(data).flatten().astype("int16")
            yield score_frame(model, frame)


def wait_for_wake_word(threshold: float = 0.5) -> None:
    """Bloquea hasta escuchar "Hey Jarvis" sobre el umbral."""
    for score in listen_scores():
        if score >= threshold:
            return
