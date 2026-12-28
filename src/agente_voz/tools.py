"""Registro de herramientas compartido por el modo ElevenLabs y el local.

Cada herramienta declara un nivel de permiso:
- READ: solo lee información local (fecha, estado del sistema).
- WRITE: escribe, pero únicamente dentro de la carpeta de salida.
- WEB: sale a internet; en modo local está apagada salvo --allow-web.

Todos los resultados y errores son texto seguro para decir en voz alta:
nunca incluyen rutas absolutas ni mensajes de excepción crudos.
"""

from __future__ import annotations

import html
import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Any

from agente_voz.errors import MissingDependencyError, ToolError


class Permission(Enum):
    READ = "read"
    WRITE = "write"
    WEB = "web"


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    parameters: dict[str, Any]
    permission: Permission
    handler: Callable[..., str]

    def ollama_schema(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


class ToolRegistry:
    """Colección de herramientas con ejecución validada y permisos."""

    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}

    def register(self, tool: Tool) -> None:
        self._tools[tool.name] = tool

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def all(self) -> list[Tool]:
        return list(self._tools.values())

    def available(self, allow_web: bool) -> list[Tool]:
        return [
            t for t in self._tools.values()
            if allow_web or t.permission is not Permission.WEB
        ]

    def execute(
        self, name: str, parameters: dict[str, Any] | None, *, allow_web: bool
    ) -> str:
        """Ejecuta una herramienta y devuelve texto seguro para el agente."""
        tool = self._tools.get(name)
        if tool is None:
            return f"No conozco la herramienta '{name}'."
        if tool.permission is Permission.WEB and not allow_web:
            return (
                "La búsqueda web está desactivada en modo local. "
                "Actívala con --allow-web si quieres que salga a internet."
            )
        params = parameters or {}
        problem = _validate_params(tool, params)
        if problem:
            return problem
        try:
            return tool.handler(**params)
        except ToolError as exc:
            return str(exc)
        except MissingDependencyError as exc:
            return str(exc)
        except Exception:
            return f"La herramienta '{name}' falló. Inténtalo de nuevo."


def _validate_params(tool: Tool, params: dict[str, Any]) -> str | None:
    schema = tool.parameters
    properties: dict[str, Any] = schema.get("properties", {})
    for required in schema.get("required", []):
        value = params.get(required)
        if value is None or (isinstance(value, str) and not value.strip()):
            return f"Me falta el dato '{required}' para usar {tool.name}."
    for key, value in params.items():
        spec = properties.get(key)
        if spec is None:
            return f"El dato '{key}' no es válido para {tool.name}."
        if spec.get("type") == "string" and not isinstance(value, str):
            return f"El dato '{key}' debe ser texto."
    return None


def _schema(properties: dict[str, str], required: list[str]) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            name: {"type": "string", "description": desc}
            for name, desc in properties.items()
        },
        "required": required,
    }


_SAFE_CHARS = re.compile(r"[^a-zA-Z0-9._-]+")


def safe_output_path(output_dir: Path, filename: str, extension: str) -> Path:
    """Ruta segura dentro de output_dir a partir de un nombre dado por el agente.

    Descarta cualquier directorio del nombre, sanea caracteres y fuerza la
    extensión. Nunca devuelve una ruta fuera de output_dir.
    """
    base = Path(filename.strip()).name
    base = unicodedata.normalize("NFKD", base)
    base = base.encode("ascii", "ignore").decode("ascii")
    stem = Path(base).stem
    stem = _SAFE_CHARS.sub("-", stem).strip("-._")
    if not stem:
        raise ToolError("El nombre de archivo no es válido. Dame otro nombre.")
    root = output_dir.resolve()
    path = (root / f"{stem}{extension}").resolve()
    if root not in path.parents:
        raise ToolError("Ese nombre de archivo no está permitido.")
    return path


def _search_web(query: str, max_results: int, region: str = "es-es") -> str:
    try:
        from ddgs import DDGS
    except ImportError:
        raise MissingDependencyError("ddgs") from None
    try:
        results = DDGS().text(query, region=region, max_results=max_results)
    except Exception:
        raise ToolError("La búsqueda web no respondió. Inténtalo en un momento.") from None
    if not results:
        return f"No encontré resultados para '{query}'."
    lines = [f"Resultados para '{query}':"]
    for item in results:
        title = (item.get("title") or "").strip()
        snippet = (item.get("body") or "").strip()
        url = (item.get("href") or "").strip()
        lines.append(f"- {title}: {snippet} (Fuente: {url})")
    return "\n".join(lines)


def _system_status() -> str:
    try:
        import psutil
    except ImportError:
        raise MissingDependencyError("psutil") from None
    cpu = psutil.cpu_percent(interval=0.2)
    memory = psutil.virtual_memory()
    disk = psutil.disk_usage(str(Path.cwd()))
    parts = [
        f"CPU al {cpu:.0f} por ciento",
        f"memoria RAM al {memory.percent:.0f} por ciento "
        f"({memory.available / 1e9:.1f} GB libres)",
        f"disco al {disk.percent:.0f} por ciento",
    ]
    battery = psutil.sensors_battery() if hasattr(psutil, "sensors_battery") else None
    if battery is not None:
        plugged = "conectada" if battery.power_plugged else "desconectada"
        parts.append(f"batería al {battery.percent:.0f} por ciento, {plugged}")
    return "Estado del sistema: " + ", ".join(parts) + "."


def build_registry(
    output_dir: Path,
    *,
    search_max_results: int = 5,
    search_fn: Callable[[str, int], str] | None = None,
    search_region: str = "es-es",
    now_fn: Callable[[], datetime] | None = None,
) -> ToolRegistry:
    """Crea el registro con las herramientas de la v1.

    Los nombres searchweb, save_to_txt y createHtmlFile se conservan exactos:
    deben coincidir con los configurados en el agente de ElevenLabs.
    """
    output_dir = Path(output_dir)
    search = search_fn or (lambda q, n: _search_web(q, n, search_region))
    now = now_fn or datetime.now
    registry = ToolRegistry()

    def searchweb(query: str) -> str:
        return search(query, search_max_results)

    def save_to_txt(filename: str, data: str) -> str:
        path = safe_output_path(output_dir, filename, ".txt")
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(data.rstrip() + "\n")
        return f"Guardado en {path.name} dentro de la carpeta de salida."

    def create_html_file(filename: str, data: str, title: str) -> str:
        path = safe_output_path(output_dir, filename, ".html")
        safe_title = html.escape(title)
        paragraphs = "\n".join(
            f"    <p>{html.escape(block)}</p>"
            for block in data.split("\n\n")
            if block.strip()
        )
        document = (
            "<!DOCTYPE html>\n"
            '<html lang="es">\n'
            "<head>\n"
            '  <meta charset="UTF-8">\n'
            '  <meta name="viewport" content="width=device-width, initial-scale=1.0">\n'
            f"  <title>{safe_title}</title>\n"
            "</head>\n"
            "<body>\n"
            f"  <h1>{safe_title}</h1>\n"
            f"{paragraphs}\n"
            "</body>\n"
            "</html>\n"
        )
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(document, encoding="utf-8")
        return f"Página creada: {path.name} en la carpeta de salida."

    def save_markdown_note(title: str, data: str) -> str:
        path = safe_output_path(output_dir, title, ".md")
        path.parent.mkdir(parents=True, exist_ok=True)
        stamp = now().strftime("%Y-%m-%d %H:%M")
        with path.open("a", encoding="utf-8") as fh:
            fh.write(f"\n## {title} ({stamp})\n\n{data.rstrip()}\n")
        return f"Nota guardada en {path.name}."

    def get_current_datetime() -> str:
        moment = now()
        days = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
        months = [
            "enero", "febrero", "marzo", "abril", "mayo", "junio", "julio",
            "agosto", "septiembre", "octubre", "noviembre", "diciembre",
        ]
        return (
            f"Hoy es {days[moment.weekday()]} {moment.day} de "
            f"{months[moment.month - 1]} de {moment.year} y son las "
            f"{moment.strftime('%H:%M')}."
        )

    registry.register(Tool(
        name="searchweb",
        description="Busca información actual en internet y devuelve resultados con fuentes.",
        parameters=_schema({"query": "Texto a buscar"}, ["query"]),
        permission=Permission.WEB,
        handler=searchweb,
    ))
    registry.register(Tool(
        name="save_to_txt",
        description="Guarda texto en un archivo .txt dentro de la carpeta de salida.",
        parameters=_schema(
            {"filename": "Nombre del archivo", "data": "Texto a guardar"},
            ["filename", "data"],
        ),
        permission=Permission.WRITE,
        handler=save_to_txt,
    ))
    registry.register(Tool(
        name="createHtmlFile",
        description="Crea una página HTML simple en la carpeta de salida.",
        parameters=_schema(
            {
                "filename": "Nombre del archivo",
                "data": "Contenido de la página",
                "title": "Título de la página",
            },
            ["filename", "data", "title"],
        ),
        permission=Permission.WRITE,
        handler=create_html_file,
    ))
    registry.register(Tool(
        name="save_markdown_note",
        description="Guarda una nota en Markdown dentro de la carpeta de salida.",
        parameters=_schema(
            {"title": "Título de la nota", "data": "Contenido de la nota"},
            ["title", "data"],
        ),
        permission=Permission.WRITE,
        handler=save_markdown_note,
    ))
    registry.register(Tool(
        name="get_current_datetime",
        description="Devuelve la fecha y hora actuales.",
        parameters=_schema({}, []),
        permission=Permission.READ,
        handler=get_current_datetime,
    ))
    registry.register(Tool(
        name="get_system_status",
        description="Devuelve el estado del sistema: CPU, RAM, disco y batería.",
        parameters=_schema({}, []),
        permission=Permission.READ,
        handler=_system_status,
    ))
    return registry
