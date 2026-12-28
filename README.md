# Agente de voz IA — Jarvis

Asistente de voz tipo Jarvis con dos modos que comparten las mismas herramientas:

- **Modo ElevenLabs** — conversación en la nube con tu agente de ElevenLabs Agents.
- **Modo local** — 100% offline en tu PC: [faster-whisper](https://github.com/SYSTRAN/faster-whisper) escucha, [Ollama](https://ollama.com) piensa (`qwen3:4b` por defecto) y [Piper](https://github.com/OHF-Voice/piper1-gpl) habla en español. Nada sale de tu máquina.

Se activa con tecla (Enter) o, si quieres, diciendo **"Hey Jarvis"** con [openWakeWord](https://github.com/dscripka/openWakeWord).

![Arquitectura de agente-voz](assets/arquitectura.svg)

## Tecnologías

| Capa | Tecnología |
| --- | --- |
| Núcleo | ![Python](https://img.shields.io/badge/Python-3.11+-FFD02F?logo=python&logoColor=black&style=flat-square) |
| Nube | ![ElevenLabs](https://img.shields.io/badge/ElevenLabs-Agents-FF90E8?logo=elevenlabs&logoColor=black&style=flat-square) |
| Oídos locales | ![Whisper](https://img.shields.io/badge/faster--whisper-small%20int8-7FDBFF?logo=openai&logoColor=black&style=flat-square) |
| Cerebro local | ![Ollama](https://img.shields.io/badge/Ollama-qwen3%3A4b-A7F3A0?logo=ollama&logoColor=black&style=flat-square) |
| Voz local | ![Piper](https://img.shields.io/badge/Piper-es__MX--ald-FFB35C?style=flat-square) |
| Wake word | ![openWakeWord](https://img.shields.io/badge/openWakeWord-Hey%20Jarvis-FF4D4D?style=flat-square) |
| Búsqueda | ![DuckDuckGo](https://img.shields.io/badge/DuckDuckGo-ddgs-FFF3D6?logo=duckduckgo&logoColor=black&style=flat-square) |
| Calidad | ![pytest](https://img.shields.io/badge/pytest-tests-7FDBFF?logo=pytest&logoColor=black&style=flat-square) ![Ruff](https://img.shields.io/badge/Ruff-lint-FFD02F?logo=ruff&logoColor=black&style=flat-square) |

## Instalación

Requiere Python 3.11 o superior. Clona el repo y crea un entorno virtual:

```bash
git clone https://github.com/MxguelS/Agente_voz_AI.git
cd Agente_voz_AI
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
cp .env.example .env             # Windows: copy .env.example .env
```

Instala solo lo que vayas a usar:

```bash
pip install -e ".[elevenlabs]"   # modo nube
pip install -e ".[local]"        # modo local offline
pip install -e ".[local,wake]"   # modo local + "Hey Jarvis"
```

> **Audio del sistema:** el modo local usa `sounddevice`, que necesita PortAudio.
> En Linux: `sudo apt install libportaudio2` (y `portaudio19-dev` si compilas PyAudio).
> En macOS: `brew install portaudio`.
> En Windows el paquete ya lo incluye. El modo ElevenLabs usa PyAudio, que en
> Linux también necesita PortAudio para compilarse.
> La wake word en Linux va mejor con Python 3.11: openWakeWord depende de
> `tflite-runtime`, que no publica ruedas para versiones más nuevas.

### Modo ElevenLabs

1. Crea una cuenta y un agente en [ElevenLabs](https://elevenlabs.io).
2. En tu `.env` completa `ELEVENLABS_API_KEY` y `AGENT_ID`.
3. Configura las client tools del agente con la tabla de abajo.
4. Ejecuta:

```bash
agente-voz check --mode elevenlabs
agente-voz run --mode elevenlabs          # --latency muestra la latencia
```

### Modo local (100% offline)

1. Instala [Ollama](https://ollama.com) y descarga el modelo pensado para 8 GB de RAM:

   ```bash
   ollama pull qwen3:4b
   ```

2. Descarga la voz en español de Piper (una sola vez):

   ```bash
   python -m piper_tts.download_voices es_MX-ald-medium
   ```

   Deja el archivo `es_MX-ald-medium.onnx` en la carpeta del proyecto, o define
   `PIPER_VOICE_PATH` en tu `.env`. La primera vez, faster-whisper también
   descarga su modelo `small`. Después de eso, todo funciona sin internet.

3. Ejecuta:

   ```bash
   agente-voz check --mode local
   agente-voz run --mode local                # Enter para hablar
   agente-voz run --mode local --wake-word    # o di "Hey Jarvis"
   ```

**Privacidad:** en modo local el audio, el texto y las respuestas nunca salen
de tu PC. La única herramienta que usaría internet es la búsqueda web, y viene
**apagada** en este modo: solo se activa con `--allow-web`.

**Defaults para 8 GB de RAM:** `qwen3:4b` con contexto de 4096, Whisper `small`
en int8 por CPU y voz Piper `medium`. Si va justo, usa `WHISPER_MODEL=base` en
tu `.env`; si tienes 16 GB, prueba `OLLAMA_MODEL=qwen3:8b`.

## Herramientas compartidas

Ambos modos usan el mismo registro, con permisos por niveles. Las de escritura
solo pueden escribir dentro de `output/`, con nombres saneados.

| Herramienta | Permiso | Qué hace | Parámetros |
| --- | --- | --- | --- |
| `searchweb` | web | Busca en internet y devuelve resultados con fuentes | `query` (string) |
| `save_to_txt` | escritura | Guarda texto en un `.txt` de `output/` | `filename`, `data` (string) |
| `createHtmlFile` | escritura | Crea una página HTML en `output/` | `filename`, `data`, `title` (string) |
| `save_markdown_note` | escritura | Guarda una nota Markdown en `output/` | `title`, `data` (string) |
| `get_current_datetime` | lectura | Fecha y hora actuales | — |
| `get_system_status` | lectura | CPU, RAM, disco y batería | — |

### Configurar las client tools en ElevenLabs

En el dashboard de tu agente → **Tools** → **Add Tool** → tipo **Client**.
El nombre y los parámetros deben coincidir **exactos** con la tabla (son
sensibles a mayúsculas). Marca **Wait for response** en todas para que el
agente reciba el resultado y pueda decirlo. Descripciones sugeridas:

- `searchweb` — "Busca información actual en internet. Parámetro: query."
- `save_to_txt` — "Guarda texto en un archivo. Parámetros: filename y data."
- `createHtmlFile` — "Crea una página web simple. Parámetros: filename, data y title."
- `save_markdown_note` — "Guarda una nota. Parámetros: title y data."
- `get_current_datetime` — "Devuelve la fecha y hora actuales. Sin parámetros."
- `get_system_status` — "Devuelve CPU, RAM, disco y batería. Sin parámetros."

## Comandos

```bash
agente-voz run --mode local|elevenlabs [--wake-word] [--allow-web] [--latency]
agente-voz check [--mode local|elevenlabs]   # diagnóstico: qué falta y cómo arreglarlo
agente-voz devices                            # micrófonos y altavoces
agente-voz transcribe audio.wav               # Whisper local sobre un archivo
agente-voz say "Hola, soy Jarvis"             # prueba la voz de Piper
agente-voz wake-test                          # puntaje en vivo de "Hey Jarvis"
```

Cada sesión guarda su transcripción en `output/sesiones/` como Markdown.
En modo local, Ctrl+C durante una respuesta la interrumpe; en el prompt, sale.

## Configuración

Todo se ajusta desde `.env` (ver `.env.example`): modo por defecto, llaves de
ElevenLabs, modelo y contexto de Ollama, modelo/idioma de Whisper, voz de
Piper, carpeta de salida, personalidad del modo local y umbral de wake word.

## Desarrollo

```bash
pip install -e ".[dev]"
pytest -q
ruff check src tests
```

Los tests usan mocks: no necesitan micrófono, ni Ollama, ni ElevenLabs reales.

## Notas de licencia

El modelo preentrenado de wake word `hey_jarvis` de openWakeWord se descarga en
el primer uso (no viene en este repo) y tiene licencia Creative Commons **no
comercial**: es para uso personal. Cada voz de Piper tiene su propia licencia;
revisa la de la voz que descargues. El motor Piper es GPL-3.0: tenlo en
cuenta si algún día distribuyes esto como producto cerrado.
