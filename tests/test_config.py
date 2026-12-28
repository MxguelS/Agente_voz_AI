import pytest

from agente_voz.config import load_settings
from agente_voz.errors import ConfigError


def test_defaults_para_8gb():
    settings = load_settings(environ={})
    assert settings.ollama_model == "qwen3:4b"
    assert settings.ollama_num_ctx == 4096
    assert settings.whisper_model == "small"
    assert settings.whisper_compute_type == "int8"
    assert settings.piper_voice == "es_MX-ald-medium"


def test_falta_agent_id_mensaje_claro():
    settings = load_settings(environ={})
    problems = settings.problems_for_mode("elevenlabs")
    assert any("AGENT_ID" in p for p in problems)
    assert any("ELEVENLABS_API_KEY" in p for p in problems)
    with pytest.raises(ConfigError):
        settings.require_mode("elevenlabs")


def test_local_exige_ollama_en_localhost():
    settings = load_settings(environ={"OLLAMA_HOST": "http://192.168.1.50:11434"})
    problems = settings.problems_for_mode("local")
    assert any("100%" in p for p in problems)


def test_valores_invalidos():
    with pytest.raises(ConfigError):
        load_settings(environ={"AGENTE_VOZ_MODE": "nube"})
    with pytest.raises(ConfigError):
        load_settings(environ={"OLLAMA_NUM_CTX": "mucho"})
    with pytest.raises(ConfigError):
        load_settings(environ={"WAKE_THRESHOLD": "alto"})


def test_env_personalizado():
    settings = load_settings(environ={
        "AGENTE_VOZ_MODE": "local",
        "OLLAMA_MODEL": "qwen3:8b",
        "WHISPER_MODEL": "base",
        "WAKE_THRESHOLD": "0.7",
    })
    assert settings.mode == "local"
    assert settings.ollama_model == "qwen3:8b"
    assert settings.whisper_model == "base"
    assert settings.wake_threshold == 0.7
    assert settings.problems_for_mode("local") == []
