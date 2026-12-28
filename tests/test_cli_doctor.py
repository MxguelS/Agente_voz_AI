import pytest

from agente_voz.cli import build_parser, main
from agente_voz.config import Settings
from agente_voz.doctor import format_checks, run_checks


def test_parser_comandos():
    parser = build_parser()
    args = parser.parse_args(["run", "--mode", "local", "--wake-word", "--allow-web"])
    assert args.mode == "local" and args.wake_word and args.allow_web
    args = parser.parse_args(["check", "--mode", "elevenlabs"])
    assert args.command == "check"
    args = parser.parse_args(["say", "hola", "jarvis"])
    assert args.texto == ["hola", "jarvis"]


def test_check_degradado_no_crashea():
    # Sin .env ni extras opcionales: debe reportar, no explotar.
    checks = run_checks(Settings(), "elevenlabs")
    text = format_checks(checks)
    assert "AGENT_ID" in text
    checks = run_checks(Settings(), "local")
    assert checks  # siempre hay diagnóstico


def test_main_check_sin_config_devuelve_1(capsys, monkeypatch):
    monkeypatch.chdir("/tmp")
    for var in ("ELEVENLABS_API_KEY", "AGENT_ID", "AGENTE_VOZ_MODE"):
        monkeypatch.delenv(var, raising=False)
    code = main(["check", "--mode", "elevenlabs"])
    assert code == 1
    assert "Diagnóstico" in capsys.readouterr().out


def test_main_transcribe_archivo_inexistente(capsys):
    code = main(["transcribe", "/tmp/no-existe-xyz.wav"])
    assert code == 1
    assert "No existe" in capsys.readouterr().err


def test_import_sin_extras_opcionales():
    # El paquete base no debe exigir elevenlabs/faster-whisper/piper/openwakeword.
    import agente_voz.cli  # noqa: F401
    import agente_voz.providers.elevenlabs  # noqa: F401
    import agente_voz.providers.local  # noqa: F401
    import agente_voz.wake  # noqa: F401


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__]))
