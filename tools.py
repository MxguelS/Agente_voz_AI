
from html import escape
from pathlib import Path

from elevenlabs.conversational_ai.conversation import ClientTools
from langchain_community.tools import DuckDuckGoSearchRun


GENERATED_DIR = Path(__file__).resolve().parent / "generated"
BLOCKED_PARTS = {".env", ".git", ".ssh", ".gnupg"}


class _LazyWebSearch:
    def invoke(self, query: str):
        return DuckDuckGoSearchRun().invoke(query)


WEB_SEARCH = _LazyWebSearch()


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
client_tools.register("searchweb", searchWeb)
client_tools.register("save_to_txt", save_to_txt)
client_tools.register("createHtmlFile", create_html_file)
