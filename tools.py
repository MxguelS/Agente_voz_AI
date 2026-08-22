
import configparser
import os
import shlex
import shutil
import subprocess
import time
import threading
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from html import escape
from pathlib import Path

from elevenlabs.conversational_ai.conversation import ClientTools
from langchain_community.tools import DuckDuckGoSearchRun


GENERATED_DIR = Path(__file__).resolve().parent / "generated"
BLOCKED_PARTS = {".env", ".git", ".ssh", ".gnupg"}
HOME_DIR = Path.home()
APPLICATION_DIRS = (
    HOME_DIR / ".local" / "share" / "applications",
    Path("/usr/local/share/applications"),
    Path("/usr/share/applications"),
)
TOOL_OBSERVER: Callable[[str, str], None] | None = None
PENDING_ACTION: dict[str, str | float] = {}
LATEST_USER_TRANSCRIPT = ""
PENDING_ACTION_LOCK = threading.Lock()
CREDIT_STATUS_LOCK = threading.Lock()
_ELEVENLABS_CLIENT: object | None = None
_CREDIT_STATUS_CACHE: "CreditStatus | None" = None
MEDIA_ACTIONS = {
    "reproducir": "play",
    "pausar": "pause",
    "alternar": "play-pause",
    "siguiente": "next",
    "anterior": "previous",
}


@dataclass(frozen=True)
class SystemMetrics:
    cpu: int
    memory: int
    disk_free: int
    battery: int | None
    volume: int


@dataclass(frozen=True)
class CreditStatus:
    used: int
    limit: int

    @property
    def remaining(self) -> int:
        return max(0, self.limit - self.used)

    @property
    def available_percent(self) -> int:
        return round(self.remaining * 100 / self.limit) if self.limit else 0


class ToolError(RuntimeError):
    pass


class CreditStatusUnavailable(RuntimeError):
    pass


def configure_elevenlabs_client(client: object) -> None:
    global _ELEVENLABS_CLIENT, _CREDIT_STATUS_CACHE
    with CREDIT_STATUS_LOCK:
        _ELEVENLABS_CLIENT = client
        _CREDIT_STATUS_CACHE = None


def get_credit_status(force: bool = False) -> CreditStatus:
    global _CREDIT_STATUS_CACHE
    with CREDIT_STATUS_LOCK:
        if _CREDIT_STATUS_CACHE is not None and not force:
            return _CREDIT_STATUS_CACHE
        if _ELEVENLABS_CLIENT is None:
            raise CreditStatusUnavailable("No se pudo consultar el estado de creditos.")
        try:
            subscription = _ELEVENLABS_CLIENT.user.subscription.get()
            status = CreditStatus(
                used=int(subscription.character_count),
                limit=int(subscription.character_limit),
            )
        except Exception:
            pass
        else:
            _CREDIT_STATUS_CACHE = status
            return status
        raise CreditStatusUnavailable("No se pudo consultar el estado de creditos.")


def can_start_session(status: CreditStatus) -> bool:
    return status.available_percent > 10


class _LazyWebSearch:
    def invoke(self, query: str):
        return DuckDuckGoSearchRun().invoke(query)


WEB_SEARCH = _LazyWebSearch()


def run_command(arguments: tuple[str, ...]) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            arguments,
            check=True,
            capture_output=True,
            text=True,
            timeout=5,
            shell=False,
        )
    except FileNotFoundError as error:
        raise ToolError("La funcion no esta disponible en este equipo.") from error
    except subprocess.TimeoutExpired as error:
        raise ToolError("La accion excedio el tiempo permitido.") from error
    except subprocess.CalledProcessError as error:
        raise ToolError("La accion no pudo completarse.") from error


def _normalized_name(value: str) -> str:
    return "".join(character for character in value.casefold() if character.isalnum())


def resolve_application(name: str) -> tuple[str, str]:
    target = _normalized_name(name.strip())
    if not target:
        raise ValueError("El nombre de la aplicacion esta vacio.")

    for directory in APPLICATION_DIRS:
        if not directory.is_dir():
            continue
        for desktop_file in directory.glob("*.desktop"):
            parser = configparser.ConfigParser(interpolation=None, strict=False)
            try:
                parser.read(desktop_file, encoding="utf-8")
                entry = parser["Desktop Entry"]
                executable = shlex.split(entry.get("Exec", ""))[0]
            except (configparser.Error, KeyError, ValueError, IndexError):
                continue
            if target in {
                _normalized_name(desktop_file.stem),
                _normalized_name(entry.get("Name", "")),
            }:
                return desktop_file.stem, Path(executable).name
    raise ValueError("Aplicacion no encontrada.")


def open_application(parameters: dict) -> str:
    name = str(parameters.get("name", "")).strip()
    desktop_id, _ = resolve_application(name)
    run_command(("gtk-launch", desktop_id))
    return f"Abierto: {name}"


def _normalize_text(value: str) -> str:
    return "".join(
        character
        for character in unicodedata.normalize("NFD", value).casefold().strip()
        if not unicodedata.combining(character)
    )


def set_latest_user_transcript(transcript: str) -> None:
    global LATEST_USER_TRANSCRIPT
    with PENDING_ACTION_LOCK:
        LATEST_USER_TRANSCRIPT = str(transcript)


def cancel_pending_action() -> str:
    with PENDING_ACTION_LOCK:
        PENDING_ACTION.clear()
    return "Accion cancelada."


def confirm_pending_action(now: float | None = None, confirmed_by_ui: bool = False) -> str:
    current = time.monotonic() if now is None else now
    with PENDING_ACTION_LOCK:
        pending = dict(PENDING_ACTION)
        if not pending or current > pending["expires_at"]:
            PENDING_ACTION.clear()
            raise ValueError("La confirmacion vencio.")
        expected = _normalize_text(f"confirmo cerrar {pending['app']}")
        if not confirmed_by_ui and _normalize_text(LATEST_USER_TRANSCRIPT) != expected:
            raise ValueError("La frase de confirmacion no coincide.")
        PENDING_ACTION.clear()
    run_command(("pkill", "-TERM", "-x", str(pending["process"])))
    return f"Aplicacion cerrada: {pending['app']}."


def close_application(parameters: dict, now: float | None = None) -> str:
    with PENDING_ACTION_LOCK:
        pending = bool(PENDING_ACTION)
    if pending:
        return confirm_pending_action(now=now)

    name = str(parameters.get("name", "")).strip()
    _, process = resolve_application(name)
    current = time.monotonic() if now is None else now
    with PENDING_ACTION_LOCK:
        if not PENDING_ACTION:
            PENDING_ACTION.update(app=name, process=process, expires_at=current + 30)
            return f'Confirma diciendo: "confirmo cerrar {name}".'
    return confirm_pending_action(now=now)


def open_path(parameters: dict) -> str:
    raw_path = str(parameters.get("path", "")).strip()
    if not raw_path:
        raise ValueError("Ruta inexistente o protegida.")
    path = Path(raw_path).expanduser().resolve()
    if not path.exists() or any(part.lower() in BLOCKED_PARTS for part in path.parts):
        raise ValueError("Ruta inexistente o protegida.")
    run_command(("gio", "open", str(path)))
    return f"Abierto: {path.name}"


def find_files(parameters: dict) -> str:
    query = str(parameters.get("query", "")).strip().casefold()
    if not query:
        raise ValueError("La consulta esta vacia.")

    results = []
    for root, directories, filenames in os.walk(HOME_DIR):
        directories[:] = [
            directory for directory in directories if directory.casefold() not in BLOCKED_PARTS
        ]
        for filename in filenames:
            if query in filename.casefold():
                results.append(str(Path(root, filename)))
                if len(results) == 10:
                    return "\n".join(results)
    return "\n".join(results) if results else "No se encontraron archivos."


def set_tool_observer(observer: Callable[[str, str], None] | None) -> None:
    global TOOL_OBSERVER
    TOOL_OBSERVER = observer


def notify_tool(label: str, state: str) -> None:
    if TOOL_OBSERVER is not None:
        TOOL_OBSERVER(label, state)


def observe_tool(
    label: str,
    handler: Callable[[dict], str],
    confirmation_pending: Callable[[], bool] = lambda: False,
) -> Callable[[dict], str]:
    def observed(parameters: dict) -> str:
        notify_tool(label, "ejecutando")
        try:
            result = handler(parameters)
        except Exception:
            notify_tool(label, "error")
            raise
        notify_tool(label, "confirmacion" if confirmation_pending() else "completada")
        return result

    return observed


def safe_output_path(filename: str, extension: str) -> Path:
    candidate = Path(str(filename or ""))
    if not candidate.name or candidate.is_absolute() or ".." in candidate.parts:
        raise ValueError("Nombre de archivo no permitido.")
    if any(part.lower() in BLOCKED_PARTS for part in candidate.parts):
        raise ValueError("Ruta protegida.")
    name = candidate.name if candidate.suffix else candidate.name + extension
    GENERATED_DIR.mkdir(exist_ok=True)
    return GENERATED_DIR / name


def search_web(parameters: dict) -> str:
    query = str(parameters.get("query", "")).strip()
    if not query:
        raise ValueError("La consulta esta vacia.")
    return str(WEB_SEARCH.invoke(query))


def searchWeb(parameters):
    return search_web(parameters)


def save_to_txt(parameters: dict) -> str:
    path = safe_output_path(parameters.get("filename"), ".txt")
    path.write_text(f"{parameters.get('data')}\n", encoding="utf-8")
    return f"Archivo guardado: {path.name}"


def create_html_file(parameters: dict) -> str:
    path = safe_output_path(parameters.get("filename"), ".html")
    title = escape(str(parameters.get("title", "")))
    data = escape(str(parameters.get("data", "")))
    formatted_html = f"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>{title}</title>
</head>
<body>
<h1>{title}</h1>
<p>{data}</p>
</body>
</html>
"""
    path.write_text(formatted_html, encoding="utf-8")
    return f"Archivo HTML guardado: {path.name}"


def set_volume(parameters: dict) -> str:
    has_level = "level" in parameters
    has_change = "change" in parameters
    if has_level == has_change:
        raise ValueError("Indica exactamente un nivel o un cambio de volumen.")

    key, lower, upper = ("level", 0, 100) if has_level else ("change", -100, 100)
    value = parameters[key]
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("El volumen debe ser un numero entero permitido.")
    if not lower <= value <= upper:
        raise ValueError("El volumen esta fuera del rango permitido.")

    command_value = f"{value}%" if has_level else f"{abs(value)}%{'+' if value >= 0 else '-'}"
    run_command(("wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", command_value))
    return f"Volumen ajustado: {value}%"


def media_control(parameters: dict) -> str:
    action = str(parameters.get("action", "")).lower()
    command = MEDIA_ACTIONS.get(action)
    if command is None:
        raise ValueError("Accion multimedia no permitida.")
    run_command(("playerctl", command))
    return f"Control multimedia: {action}."


def read_cpu_percent() -> int:
    def snapshot() -> tuple[int, int]:
        fields = Path("/proc/stat").read_text(encoding="utf-8").splitlines()[0].split()[1:]
        values = [int(field) for field in fields]
        return sum(values), values[3] + values[4]

    total_before, idle_before = snapshot()
    time.sleep(0.1)
    total_after, idle_after = snapshot()
    total_change = total_after - total_before
    if total_change <= 0:
        return 0
    return round(100 * (1 - (idle_after - idle_before) / total_change))


def read_memory_percent() -> int:
    values = {}
    for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
        key, value, *_ = line.split()
        values[key.rstrip(":")] = int(value)
    total = values["MemTotal"]
    return round(100 * (1 - values["MemAvailable"] / total)) if total else 0


def read_volume_percent() -> int:
    output = run_command(("wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@")).stdout.split()
    try:
        return round(float(output[1]) * 100)
    except (IndexError, ValueError) as error:
        raise ToolError("No se pudo leer el volumen actual.") from error


def read_battery_percent() -> int | None:
    for source in Path("/sys/class/power_supply").glob("*"):
        try:
            if (source / "type").read_text(encoding="utf-8").strip() != "Battery":
                continue
            return int((source / "capacity").read_text(encoding="utf-8").strip())
        except (OSError, ValueError):
            continue
    return None


def read_system_metrics() -> SystemMetrics:
    disk = shutil.disk_usage(Path.home())
    disk_free = round(disk[2] * 100 / disk[0]) if disk[0] else 0
    return SystemMetrics(
        cpu=read_cpu_percent(),
        memory=read_memory_percent(),
        disk_free=disk_free,
        battery=read_battery_percent(),
        volume=read_volume_percent(),
    )


def system_status(parameters: dict) -> str:
    metrics = read_system_metrics()
    status = (
        f"CPU {metrics.cpu}% | RAM {metrics.memory}% | Disco {metrics.disk_free}% libre"
        f" | Volumen {metrics.volume}%"
    )
    return f"{status} | Bateria {metrics.battery}%" if metrics.battery is not None else status


def credit_status_tool(parameters: dict) -> str:
    status = get_credit_status()
    message = (
        f"Quedan {status.remaining} de {status.limit} creditos ({status.available_percent}%)."
    )
    if status.available_percent <= 10:
        return f"ADVERTENCIA: credito critico. {message}"
    if status.available_percent <= 25:
        return f"ADVERTENCIA: credito bajo. {message}"
    return message


creditStatus = observe_tool("Estado de creditos", credit_status_tool)


client_tools = ClientTools()
client_tools.register("searchweb", observe_tool("Buscar en internet", searchWeb))
client_tools.register("save_to_txt", observe_tool("Guardar archivo", save_to_txt))
client_tools.register("createHtmlFile", observe_tool("Crear archivo HTML", create_html_file))
client_tools.register("openApplication", observe_tool("Abrir aplicacion", open_application))
client_tools.register(
    "closeApplication",
    observe_tool("Cerrar aplicacion", close_application, confirmation_pending=lambda: bool(PENDING_ACTION)),
)
client_tools.register("openPath", observe_tool("Abrir ruta", open_path))
client_tools.register("findFiles", observe_tool("Buscar archivos", find_files))
client_tools.register("setVolume", observe_tool("Ajustar volumen", set_volume))
client_tools.register("mediaControl", observe_tool("Control multimedia", media_control))
client_tools.register("systemStatus", observe_tool("Estado del sistema", system_status))
client_tools.register("creditStatus", creditStatus)
