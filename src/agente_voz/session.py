"""Transcripción de sesiones guardada en Markdown."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path


class TranscriptRecorder:
    """Acumula turnos de conversación y los guarda al cerrar la sesión."""

    def __init__(self, output_dir: Path, mode: str) -> None:
        self.output_dir = Path(output_dir)
        self.mode = mode
        self.started_at = datetime.now()
        self._turns: list[tuple[str, str]] = []

    def add(self, role: str, text: str) -> None:
        text = text.strip()
        if text:
            self._turns.append((role, text))

    @property
    def turns(self) -> list[tuple[str, str]]:
        return list(self._turns)

    def save(self) -> Path | None:
        """Guarda la transcripción; devuelve la ruta o None si no hubo turnos."""
        if not self._turns:
            return None
        folder = self.output_dir / "sesiones"
        folder.mkdir(parents=True, exist_ok=True)
        stamp = self.started_at.strftime("%Y-%m-%d-%H%M%S")
        path = folder / f"sesion-{self.mode}-{stamp}.md"
        lines = [
            f"# Sesión {self.mode} — {self.started_at.strftime('%Y-%m-%d %H:%M')}",
            "",
        ]
        for role, text in self._turns:
            label = "Tú" if role == "user" else "Agente"
            lines.append(f"**{label}:** {text}")
            lines.append("")
        path.write_text("\n".join(lines), encoding="utf-8")
        return path
