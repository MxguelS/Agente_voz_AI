
import configparser
import os
import shlex
import subprocess
from collections.abc import Callable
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


class ToolError(RuntimeError):
    pass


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
                return desktop_file.stem, executable
    raise ValueError("Aplicacion no encontrada.")


def open_application(parameters: dict) -> str:
    name = str(parameters.get("name", "")).strip()
    desktop_id, _ = resolve_application(name)
    run_command(("gtk-launch", desktop_id))
    return f"Abierto: {name}"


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


client_tools = ClientTools()
client_tools.register("searchweb", observe_tool("Buscar en internet", searchWeb))
client_tools.register("save_to_txt", observe_tool("Guardar archivo", save_to_txt))
client_tools.register("createHtmlFile", observe_tool("Crear archivo HTML", create_html_file))
client_tools.register("openApplication", observe_tool("Abrir aplicacion", open_application))
client_tools.register("openPath", observe_tool("Abrir ruta", open_path))
client_tools.register("findFiles", observe_tool("Buscar archivos", find_files))
