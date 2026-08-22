
import configparser
import os
import re
import select
import shlex
import shutil
import signal
import stat
import subprocess
import time
import threading
import unicodedata
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from html import escape
from pathlib import Path

from elevenlabs.conversational_ai.conversation import ClientTools
from langchain_community.tools import DuckDuckGoSearchRun


GENERATED_DIR = Path(__file__).resolve().parent / "generated"
PROC_DIR = Path("/proc")
BLOCKED_PARTS = {".env", ".git", ".ssh", ".gnupg"}
HOME_DIR = Path.home()
TRUSTED_EXECUTABLE_DIRS = (Path("/usr/local/bin"), Path("/usr/bin"), Path("/bin"))
TOOL_OBSERVER: Callable[[str, str], None] | None = None
PENDING_ACTION: dict[str, object] = {}
LATEST_USER_TRANSCRIPT = ""
LATEST_USER_TRANSCRIPT_REVISION = 0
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


def run_command(
    arguments: tuple[str, ...], *, capture_output: bool = True
) -> subprocess.CompletedProcess[str]:
    child_environment = os.environ.copy()
    child_environment.pop("AGENT_ID", None)
    child_environment.pop("ELEVENLABS_API_KEY", None)
    try:
        output_options = (
            {"capture_output": True}
            if capture_output
            else {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
        )
        return subprocess.run(
            arguments,
            check=True,
            text=True,
            timeout=5,
            shell=False,
            env=child_environment,
            **output_options,
        )
    except FileNotFoundError as error:
        raise ToolError("La funcion no esta disponible en este equipo.") from error
    except subprocess.TimeoutExpired as error:
        raise ToolError("La accion excedio el tiempo permitido.") from error
    except subprocess.CalledProcessError as error:
        raise ToolError("La accion no pudo completarse.") from error


def _normalized_name(value: str) -> str:
    return "".join(character for character in value.casefold() if character.isalnum())


def _application_directories() -> tuple[Path, ...]:
    data_home_value = os.environ.get("XDG_DATA_HOME", "")
    data_home = Path(data_home_value) if data_home_value else HOME_DIR / ".local" / "share"
    if not data_home.is_absolute():
        data_home = HOME_DIR / ".local" / "share"

    data_dirs_value = os.environ.get("XDG_DATA_DIRS", "") or "/usr/local/share:/usr/share"
    data_dirs = [
        Path(value)
        for value in data_dirs_value.split(os.pathsep)
        if value and Path(value).is_absolute()
    ]
    directories = [
        data_home / "applications",
        data_home / "flatpak" / "exports" / "share" / "applications",
        *(directory / "applications" for directory in data_dirs),
        Path("/var/lib/flatpak/exports/share/applications"),
    ]
    return tuple(dict.fromkeys(directories))


def _flatpak_close_command(arguments: list[str]) -> tuple[str, ...]:
    if len(arguments) < 3 or arguments[1] != "run":
        raise ValueError("Aplicacion no identificable.")

    flags = {
        "--devel",
        "--die-with-parent",
        "--file-forwarding",
        "--log-session-bus",
        "--log-system-bus",
        "--no-a11y-bus",
        "--no-documents-portal",
        "--parent-expose-pids",
        "--parent-share-pids",
        "--sandbox",
        "--system",
        "--user",
        "--verbose",
        "-v",
    }
    options_with_value = {
        "--app-path",
        "--arch",
        "--branch",
        "--command",
        "--cwd",
        "--device",
        "--env",
        "--filesystem",
        "--installation",
        "--ld-path",
        "--nosocket",
        "--own-name",
        "--persist",
        "--runtime",
        "--runtime-version",
        "--share",
        "--socket",
        "--system-talk-name",
        "--talk-name",
        "--unshare",
        "--unset-env",
        "--usr-path",
    }
    index = 2
    while index < len(arguments):
        argument = arguments[index]
        if argument == "--":
            index += 1
            break
        if argument in flags:
            index += 1
            continue
        option = argument.partition("=")[0]
        if option in options_with_value:
            if "=" not in argument:
                if index + 1 >= len(arguments):
                    raise ValueError("Aplicacion no identificable.")
                index += 2
            else:
                index += 1
            continue
        if argument.startswith("-"):
            raise ValueError("Aplicacion no identificable.")
        break

    if index >= len(arguments):
        raise ValueError("Aplicacion no identificable.")
    app_id = arguments[index]
    if not re.fullmatch(r"(?:[A-Za-z_][A-Za-z0-9_-]*\.){2,}[A-Za-z_][A-Za-z0-9_-]*", app_id):
        raise ValueError("Aplicacion no identificable.")
    return "flatpak", "kill", app_id


def _close_command(exec_line: str) -> tuple[str, ...]:
    try:
        arguments = shlex.split(exec_line)
    except ValueError:
        raise ValueError("Aplicacion no identificable.") from None
    if not arguments:
        raise ValueError("Aplicacion no identificable.")
    if Path(arguments[0]).name == "flatpak":
        return _flatpak_close_command(arguments)
    executable = Path(arguments[0])
    if any(
        argument not in {"%f", "%F", "%u", "%U", "%i", "%c", "%k"}
        for argument in arguments[1:]
    ):
        raise ValueError("Aplicacion no identificable.")
    if executable.is_absolute():
        candidate = executable
    elif executable.name == arguments[0]:
        candidate = next(
            (
                directory / executable
                for directory in TRUSTED_EXECUTABLE_DIRS
                if (directory / executable).exists()
            ),
            executable,
        )
    else:
        raise ValueError("Aplicacion no identificable.")
    if candidate.name == "spotify-launcher":
        candidate = (
            HOME_DIR
            / ".local/share/spotify-launcher/install/usr/share/spotify/spotify"
        )
    try:
        executable_path = candidate.resolve(strict=True)
        if not executable_path.is_file() or not os.access(executable_path, os.X_OK):
            raise OSError
        with executable_path.open("rb") as executable_file:
            if executable_file.read(4) != b"\x7fELF":
                raise OSError
    except OSError:
        raise ValueError("Aplicacion no identificable.") from None
    return "native", str(executable_path)


def _find_application(name: str) -> tuple[str, str]:
    target = _normalized_name(name.strip())
    if not target:
        raise ValueError("El nombre de la aplicacion esta vacio.")

    for directory in _application_directories():
        if not directory.is_dir():
            continue
        for desktop_file in directory.glob("*.desktop"):
            parser = configparser.ConfigParser(interpolation=None, strict=False)
            try:
                parser.read(desktop_file, encoding="utf-8")
                entry = parser["Desktop Entry"]
            except (configparser.Error, KeyError, OSError):
                continue
            names = {
                _normalized_name(desktop_file.stem),
                _normalized_name(entry.get("Name", "")),
            }
            aliases = {candidate.removesuffix("launcher") for candidate in names}
            if target in names | aliases:
                return desktop_file.stem, entry.get("Exec", "")
    raise ValueError("Aplicacion no encontrada.")


def resolve_application(name: str) -> tuple[str, tuple[str, ...]]:
    desktop_id, exec_line = _find_application(name)
    return desktop_id, _close_command(exec_line)


def open_application(parameters: dict) -> str:
    name = str(parameters.get("name", "")).strip()
    desktop_id, _ = _find_application(name)
    run_command(("gtk-launch", desktop_id), capture_output=False)
    return f"Abierto: {name}"


def _normalize_text(value: str) -> str:
    return "".join(
        character
        for character in unicodedata.normalize("NFD", value).casefold().strip()
        if not unicodedata.combining(character)
    )


def set_latest_user_transcript(transcript: str) -> None:
    global LATEST_USER_TRANSCRIPT, LATEST_USER_TRANSCRIPT_REVISION
    with PENDING_ACTION_LOCK:
        LATEST_USER_TRANSCRIPT = str(transcript)
        LATEST_USER_TRANSCRIPT_REVISION += 1


def cancel_pending_action() -> str:
    with PENDING_ACTION_LOCK:
        PENDING_ACTION.clear()
    return "Accion cancelada."


def _wait_for_pidfds(pidfds: tuple[int, ...], timeout_seconds: float = 8) -> bool:
    poller = select.poll()
    pending = set(pidfds)
    try:
        for pidfd in pending:
            poller.register(pidfd, select.POLLIN)
        deadline = time.monotonic() + timeout_seconds
        while pending:
            remaining_ms = max(0, round((deadline - time.monotonic()) * 1000))
            if not remaining_ms:
                return False
            events = poller.poll(remaining_ms)
            if not events:
                return False
            pending.difference_update(pidfd for pidfd, _event in events)
    except OSError:
        return False
    return True


def _owned_native_pidfds(
    executable: Path, excluded_pids: set[int]
) -> tuple[tuple[int, int], ...]:
    try:
        owner = os.getuid()
        processes = tuple(sorted(PROC_DIR.iterdir(), key=lambda process: process.name))
    except OSError:
        return ()

    candidates: list[tuple[int, int]] = []
    for process in processes:
        if not process.name.isdecimal():
            continue
        pid = int(process.name)
        if pid <= 0 or pid == os.getpid() or pid in excluded_pids:
            continue
        pidfd = None
        try:
            pidfd = os.pidfd_open(pid)
            if process.stat().st_uid != owner:
                continue
            if (process / "exe").resolve(strict=True) == executable:
                candidates.append((pid, pidfd))
                pidfd = None
        except (OSError, ValueError):
            continue
        finally:
            if pidfd is not None:
                try:
                    os.close(pidfd)
                except OSError:
                    pass
    return tuple(candidates)


def _close_owned_native_processes(executable_path: str) -> bool:
    try:
        executable = Path(executable_path).resolve(strict=True)
    except OSError:
        return False

    closed = False
    seen_pids: set[int] = set()
    for _attempt in range(3):
        processes = _owned_native_pidfds(executable, seen_pids)
        if not processes:
            return closed
        seen_pids.update(pid for pid, _pidfd in processes)
        candidates = tuple(pidfd for _pid, pidfd in processes)
        signaled = 0
        try:
            for pidfd in candidates:
                try:
                    signal.pidfd_send_signal(pidfd, signal.SIGTERM)
                    signaled += 1
                except OSError:
                    pass
            if signaled != len(candidates) or not _wait_for_pidfds(candidates):
                return False
            closed = True
        finally:
            for pidfd in candidates:
                try:
                    os.close(pidfd)
                except OSError:
                    pass
    return False


def _execute_close_target(target: object) -> bool:
    if not isinstance(target, tuple) or not target:
        raise ValueError("Aplicacion no identificable.")
    if target[:2] == ("flatpak", "kill") and len(target) == 3:
        run_command(target)
        return True
    if target[0] != "native" or len(target) != 2 or not isinstance(target[1], str):
        raise ValueError("Aplicacion no identificable.")

    return _close_owned_native_processes(target[1])


def confirm_pending_action(now: float | None = None, confirmed_by_ui: bool = False) -> str:
    current = time.monotonic() if now is None else now
    with PENDING_ACTION_LOCK:
        pending = dict(PENDING_ACTION)
        if not pending or current > pending["expires_at"]:
            PENDING_ACTION.clear()
            raise ValueError("La confirmacion vencio.")
        expected = "".join(
            character
            for character in _normalize_text(f"confirmo cerrar {pending['app']}")
            if character.isalnum()
        )
        if not confirmed_by_ui:
            is_new = LATEST_USER_TRANSCRIPT_REVISION > pending["transcript_revision"]
            confirmation = "".join(
                character
                for character in _normalize_text(LATEST_USER_TRANSCRIPT)
                if character.isalnum()
            )
            matches = confirmation in {
                expected,
                "si",
                "confirmo",
                "siconfirmo",
            }
            if not is_new or not matches:
                PENDING_ACTION.clear()
                if not is_new:
                    raise ValueError("La transcripcion debe ser posterior a la solicitud.")
                raise ValueError("La frase de confirmacion no coincide.")
        PENDING_ACTION.clear()
    if _execute_close_target(pending["command"]):
        return f"Aplicacion cerrada: {pending['app']}."
    return f"Aplicacion no esta en ejecucion: {pending['app']}."


def close_application(parameters: dict, now: float | None = None) -> str:
    with PENDING_ACTION_LOCK:
        pending = dict(PENDING_ACTION)
    if pending:
        if LATEST_USER_TRANSCRIPT_REVISION <= pending["transcript_revision"]:
            return f'Confirma diciendo: "confirmo cerrar {pending["app"]}".'
        return confirm_pending_action(now=now)

    name = str(parameters.get("name", "")).strip()
    _, command = resolve_application(name)
    current = time.monotonic() if now is None else now
    with PENDING_ACTION_LOCK:
        if not PENDING_ACTION:
            PENDING_ACTION.update(
                app=name,
                command=command,
                expires_at=current + 30,
                transcript_revision=LATEST_USER_TRANSCRIPT_REVISION,
            )
            return f'Confirma diciendo: "confirmo cerrar {name}".'
    return confirm_pending_action(now=now)


def open_path(parameters: dict) -> str:
    raw_path = str(parameters.get("path", "")).strip()
    if not raw_path:
        raise ValueError("Ruta inexistente o protegida.")
    path = Path(raw_path).expanduser().resolve()
    exposes_process_environment = (
        path.name.casefold() == "environ" and path.is_relative_to(Path("/proc"))
    )
    if (
        not path.exists()
        or any(part.lower() in BLOCKED_PARTS for part in path.parts)
        or exposes_process_environment
    ):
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
            if filename.casefold() in BLOCKED_PARTS:
                continue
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
    return GENERATED_DIR / name


def _open_directory_chain(directory: Path) -> int:
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    parts = directory.absolute().parts
    descriptor = os.open(parts[0], flags)
    try:
        for component in parts[1:]:
            next_descriptor = os.open(component, flags, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = next_descriptor
    except OSError:
        os.close(descriptor)
        raise
    return descriptor


def _open_generated_directory() -> int:
    parent_descriptor = _open_directory_chain(GENERATED_DIR.parent)
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    try:
        try:
            return os.open(GENERATED_DIR.name, flags, dir_fd=parent_descriptor)
        except FileNotFoundError:
            os.mkdir(GENERATED_DIR.name, 0o700, dir_fd=parent_descriptor)
            return os.open(GENERATED_DIR.name, flags, dir_fd=parent_descriptor)
    finally:
        os.close(parent_descriptor)


def _write_generated_text(path: Path, content: str) -> None:
    directory_descriptor = None
    file_descriptor = None
    temporary_name = None
    temporary_created = False
    try:
        directory_descriptor = _open_generated_directory()
        try:
            destination = os.lstat(path.name, dir_fd=directory_descriptor)
        except FileNotFoundError:
            pass
        else:
            if stat.S_ISLNK(destination.st_mode):
                raise OSError
        temporary_name = f".{path.name}.{uuid.uuid4().hex}.tmp"
        file_descriptor = os.open(
            temporary_name,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
            0o600,
            dir_fd=directory_descriptor,
        )
        temporary_created = True
        os.fchmod(file_descriptor, 0o600)
        encoded_content = content.encode("utf-8")
        while encoded_content:
            written = os.write(file_descriptor, encoded_content)
            if written <= 0:
                raise OSError
            encoded_content = encoded_content[written:]
        os.close(file_descriptor)
        file_descriptor = None
        os.replace(
            temporary_name,
            path.name,
            src_dir_fd=directory_descriptor,
            dst_dir_fd=directory_descriptor,
        )
        temporary_created = False
    except OSError:
        raise ValueError("Ruta de salida no permitida.") from None
    finally:
        if file_descriptor is not None:
            os.close(file_descriptor)
        if temporary_created and directory_descriptor is not None:
            try:
                os.unlink(temporary_name, dir_fd=directory_descriptor)
            except OSError:
                pass
        if directory_descriptor is not None:
            os.close(directory_descriptor)


def search_web(parameters: dict) -> str:
    query = str(parameters.get("query", "")).strip()
    if not query:
        raise ValueError("La consulta esta vacia.")
    return str(WEB_SEARCH.invoke(query))


def searchWeb(parameters):
    return search_web(parameters)


def _required_text(parameters: dict, key: str) -> str:
    value = parameters.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Falta contenido de texto obligatorio.")
    return value


def save_to_txt(parameters: dict) -> str:
    data = _required_text(parameters, "data")
    path = safe_output_path(parameters.get("filename"), ".txt")
    _write_generated_text(path, f"{data}\n")
    return f"Archivo guardado: {path.name}"


def create_html_file(parameters: dict) -> str:
    title = escape(_required_text(parameters, "title"))
    data = escape(_required_text(parameters, "data"))
    path = safe_output_path(parameters.get("filename"), ".html")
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
    _write_generated_text(path, formatted_html)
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


def create_client_tools() -> ClientTools:
    tools = ClientTools()
    tools.register("searchweb", observe_tool("Buscar en internet", searchWeb))
    tools.register("save_to_txt", observe_tool("Guardar archivo", save_to_txt))
    tools.register("createHtmlFile", observe_tool("Crear archivo HTML", create_html_file))
    tools.register("openApplication", observe_tool("Abrir aplicacion", open_application))
    tools.register(
        "closeApplication",
        observe_tool(
            "Cerrar aplicacion",
            close_application,
            confirmation_pending=lambda: bool(PENDING_ACTION),
        ),
    )
    tools.register("openPath", observe_tool("Abrir ruta", open_path))
    tools.register("findFiles", observe_tool("Buscar archivos", find_files))
    tools.register("setVolume", observe_tool("Ajustar volumen", set_volume))
    tools.register("mediaControl", observe_tool("Control multimedia", media_control))
    tools.register("systemStatus", observe_tool("Estado del sistema", system_status))
    tools.register("creditStatus", creditStatus)
    return tools


client_tools = create_client_tools()
