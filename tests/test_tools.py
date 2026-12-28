from datetime import datetime
from pathlib import Path

import pytest

from agente_voz.errors import ToolError
from agente_voz.tools import Permission, build_registry, safe_output_path


@pytest.fixture()
def registry(tmp_path: Path):
    return build_registry(
        tmp_path / "output",
        search_fn=lambda q, n: f"resultados de {q} (máx {n})",
        now_fn=lambda: datetime(2026, 12, 28, 1, 30),
    )


def test_nombres_elevenlabs_exactos(registry):
    names = {t.name for t in registry.all()}
    assert {"searchweb", "save_to_txt", "createHtmlFile"} <= names


def test_ruta_segura_descarta_directorios(tmp_path: Path):
    path = safe_output_path(tmp_path, "../../etc/passwd", ".txt")
    assert path.parent == tmp_path.resolve()
    assert path.name == "passwd.txt"


def test_ruta_segura_sanea_y_fuerza_extension(tmp_path: Path):
    path = safe_output_path(tmp_path, "mi nota rara.exe", ".md")
    assert path.name == "mi-nota-rara.md"


def test_ruta_segura_rechaza_nombre_vacio(tmp_path: Path):
    with pytest.raises(ToolError):
        safe_output_path(tmp_path, "../..", ".txt")


def test_save_to_txt_escribe_solo_en_output(registry, tmp_path: Path):
    result = registry.execute(
        "save_to_txt",
        {"filename": "../fuera.txt", "data": "hola"},
        allow_web=False,
    )
    assert "fuera.txt" in result
    assert (tmp_path / "output" / "fuera.txt").read_text(encoding="utf-8") == "hola\n"
    assert not (tmp_path / "fuera.txt").exists()


def test_html_escapado_y_valido(registry, tmp_path: Path):
    registry.execute(
        "createHtmlFile",
        {
            "filename": "pagina",
            "data": "<script>alert(1)</script>",
            "title": "<b>Título</b>",
        },
        allow_web=False,
    )
    html = (tmp_path / "output" / "pagina.html").read_text(encoding="utf-8")
    assert "<script>" not in html
    assert "&lt;script&gt;" in html
    assert "&lt;b&gt;Título&lt;/b&gt;" in html
    assert html.count("</div>") == 0
    assert html.strip().endswith("</html>")


def test_busqueda_apagada_en_local(registry):
    result = registry.execute("searchweb", {"query": "clima"}, allow_web=False)
    assert "desactivada" in result
    result = registry.execute("searchweb", {"query": "clima"}, allow_web=True)
    assert "resultados de clima" in result


def test_permisos(registry):
    assert registry.get("searchweb").permission is Permission.WEB
    assert registry.get("save_to_txt").permission is Permission.WRITE
    assert registry.get("get_current_datetime").permission is Permission.READ
    available = {t.name for t in registry.available(allow_web=False)}
    assert "searchweb" not in available


def test_parametros_validados(registry):
    assert "Me falta" in registry.execute("save_to_txt", {"filename": "x"}, allow_web=False)
    assert "no es válido" in registry.execute(
        "get_current_datetime", {"sorpresa": "x"}, allow_web=False
    )
    assert "No conozco" in registry.execute("inventada", {}, allow_web=False)


def test_nota_markdown_y_fecha(registry, tmp_path: Path):
    result = registry.execute(
        "save_markdown_note", {"title": "Ideas", "data": "comprar café"}, allow_web=False
    )
    assert "Ideas.md" in result
    assert "comprar café" in (tmp_path / "output" / "Ideas.md").read_text(encoding="utf-8")
    fecha = registry.execute("get_current_datetime", {}, allow_web=False)
    assert "lunes 28 de diciembre de 2026" in fecha
    assert "01:30" in fecha


def test_errores_no_filtran_detalles(tmp_path: Path):
    def explota(query: str, n: int) -> str:
        raise RuntimeError("ruta secreta /home/usuario/clave")

    registry = build_registry(tmp_path, search_fn=explota)
    result = registry.execute("searchweb", {"query": "x"}, allow_web=True)
    assert "secreta" not in result
    assert "falló" in result
