"""Interfaz de línea de comandos de agente-voz."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from agente_voz import __version__
from agente_voz.config import VALID_MODES, Settings, load_settings
from agente_voz.doctor import format_checks, run_checks
from agente_voz.errors import AgenteVozError
from agente_voz.tools import build_registry


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="agente-voz",
        description=(
            "Agente de voz tipo Jarvis: modo ElevenLabs en la nube o modo "
            "local 100% offline con Whisper, Ollama y Piper."
        ),
    )
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="Inicia la conversación por voz")
    run.add_argument("--mode", choices=VALID_MODES, default=None,
                     help="elevenlabs o local (por defecto, AGENTE_VOZ_MODE)")
    run.add_argument("--wake-word", action="store_true",
                     help='Activa con "Hey Jarvis" en vez de tecla (modo local)')
    run.add_argument("--allow-web", action="store_true",
                     help="Permite la búsqueda web en modo local")
    run.add_argument("--latency", action="store_true",
                     help="Muestra la latencia de respuesta (modo ElevenLabs)")

    check = sub.add_parser("check", help="Diagnóstico: qué falta para cada modo")
    check.add_argument("--mode", choices=VALID_MODES, default=None)

    sub.add_parser("devices", help="Lista micrófonos y altavoces")

    transcribe = sub.add_parser(
        "transcribe", help="Transcribe un archivo de audio con Whisper local"
    )
    transcribe.add_argument("archivo", help="Ruta al archivo de audio")

    say = sub.add_parser("say", help="Dice un texto con la voz local de Piper")
    say.add_argument("texto", nargs="+", help="Texto a decir")

    wake = sub.add_parser(
        "wake-test", help='Muestra el puntaje en vivo de "Hey Jarvis"'
    )
    wake.add_argument("--threshold", type=float, default=None,
                      help="Umbral de activación (0 a 1)")

    return parser


def _registry(settings: Settings):
    return build_registry(
        settings.output_dir,
        search_max_results=settings.search_max_results,
        search_region=settings.search_region,
    )


def _cmd_run(args: argparse.Namespace, settings: Settings) -> int:
    mode = args.mode or settings.mode
    settings.require_mode(mode)
    registry = _registry(settings)
    if mode == "elevenlabs":
        if args.wake_word:
            print("Nota: --wake-word solo aplica al modo local; se ignora aquí.")
        from agente_voz.providers.elevenlabs import run_elevenlabs

        return run_elevenlabs(settings, registry, latency=args.latency)
    from agente_voz.providers.local import run_local

    return run_local(
        settings, registry, allow_web=args.allow_web, wake_word=args.wake_word
    )


def _cmd_check(args: argparse.Namespace, settings: Settings) -> int:
    mode = args.mode or settings.mode
    checks = run_checks(settings, mode)
    print(f"Diagnóstico modo {mode}:")
    print(format_checks(checks))
    critical_failed = [c for c in checks if not c.ok and c.critical]
    if critical_failed:
        print(f"\nFaltan {len(critical_failed)} cosas para el modo {mode}. "
              "Sigue las indicaciones de arriba.")
        return 1
    print(f"\nTodo listo para el modo {mode}.")
    return 0


def _cmd_devices(settings: Settings) -> int:
    from agente_voz.audio import list_devices

    for line in list_devices():
        print(line)
    return 0


def _cmd_transcribe(args: argparse.Namespace, settings: Settings) -> int:
    path = Path(args.archivo)
    if not path.is_file():
        raise AgenteVozError(f"No existe el archivo {path}.")
    from agente_voz.providers.local import WhisperTranscriber

    print(WhisperTranscriber(settings).transcribe(str(path)))
    return 0


def _cmd_say(args: argparse.Namespace, settings: Settings) -> int:
    from agente_voz.providers.local import PiperSpeaker

    PiperSpeaker(settings).speak(" ".join(args.texto))
    return 0


def _cmd_wake_test(args: argparse.Namespace, settings: Settings) -> int:
    from agente_voz.wake import listen_scores

    threshold = args.threshold if args.threshold is not None else settings.wake_threshold
    print(f'Di "Hey Jarvis". Umbral: {threshold}. Ctrl+C para salir.')
    try:
        for score in listen_scores():
            if score > 0.05:
                mark = " ← ¡despierta!" if score >= threshold else ""
                print(f"puntaje: {score:.2f}{mark}")
    except KeyboardInterrupt:
        print("\nListo.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        settings = load_settings()
        if args.command == "run":
            return _cmd_run(args, settings)
        if args.command == "check":
            return _cmd_check(args, settings)
        if args.command == "devices":
            return _cmd_devices(settings)
        if args.command == "transcribe":
            return _cmd_transcribe(args, settings)
        if args.command == "say":
            return _cmd_say(args, settings)
        if args.command == "wake-test":
            return _cmd_wake_test(args, settings)
    except AgenteVozError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nCerrando…")
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
