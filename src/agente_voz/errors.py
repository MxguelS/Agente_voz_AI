"""Errores propios con mensajes seguros para mostrar y para decir en voz alta."""


class AgenteVozError(Exception):
    """Error base. Su mensaje es seguro para el usuario final."""


class ConfigError(AgenteVozError):
    """Configuración inválida o incompleta."""


class ToolError(AgenteVozError):
    """Error de herramienta con mensaje hablable, sin rutas ni detalles internos."""


class MissingDependencyError(AgenteVozError):
    """Falta una dependencia opcional; el mensaje dice cómo instalarla."""

    def __init__(self, package: str, extra: str = "") -> None:
        target = f'agente-voz[{extra}]' if extra else package
        super().__init__(
            f"Falta la dependencia '{package}'. Instálala con: "
            f'pip install "{target}"'
        )
        self.package = package
        self.extra = extra
