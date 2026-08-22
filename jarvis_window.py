from PyQt6.QtCore import QEvent, QPoint, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QAction, QColor, QKeySequence, QPainter, QPen, QShortcut
from PyQt6.QtWidgets import (
    QAbstractButton,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPlainTextEdit,
    QPushButton,
    QStyle,
    QSystemTrayIcon,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from agent_session import AgentState


COLORS = {
    "void": "#0B1116",
    "hull": "#151E26",
    "text": "#D8F3F5",
    "cyan": "#39D5D8",
    "slate": "#6F8792",
    "amber": "#F2AA4C",
}

STATE_TEXT = {
    AgentState.IDLE: "EN ESPERA",
    AgentState.CONNECTING: "CONECTANDO",
    AgentState.LISTENING: "ESCUCHANDO",
    AgentState.MUTED: "SILENCIADO",
    AgentState.PROCESSING: "PROCESANDO",
    AgentState.EXECUTING: "EJECUTANDO",
    AgentState.CONFIRMATION: "CONFIRMACION",
    AgentState.OFFLINE: "SIN CONEXION",
}

ACCESSIBLE_STATE = {
    AgentState.IDLE: "Jarvis en espera",
    AgentState.CONNECTING: "Jarvis conectando",
    AgentState.LISTENING: "Jarvis escuchando",
    AgentState.MUTED: "Microfono silenciado",
    AgentState.PROCESSING: "Jarvis procesando",
    AgentState.EXECUTING: "Jarvis ejecutando una accion",
    AgentState.CONFIRMATION: "Confirmacion requerida",
    AgentState.OFFLINE: "Jarvis sin conexion",
}


class TelemetryRing(QAbstractButton):
    def __init__(self, reduced_motion: bool = False, parent=None) -> None:
        super().__init__(parent)
        self.state = AgentState.IDLE
        self.reduced_motion = reduced_motion
        self._phase = 0
        self.setFixedSize(66, 66)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName(ACCESSIBLE_STATE[self.state])
        self.animation_timer = QTimer(self)
        self.animation_timer.setInterval(80)
        self.animation_timer.timeout.connect(self._advance)

    def set_state(self, state: AgentState) -> None:
        self.state = state
        self.setAccessibleName(ACCESSIBLE_STATE[state])
        animated = state in {
            AgentState.CONNECTING,
            AgentState.LISTENING,
            AgentState.PROCESSING,
            AgentState.EXECUTING,
        }
        if animated and not self.reduced_motion:
            self.animation_timer.start()
        else:
            self.animation_timer.stop()
            self._phase = 0
        self.update()

    def _advance(self) -> None:
        self._phase = (self._phase + 1) % 24
        self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        color = COLORS["amber"] if self.state in {
            AgentState.CONFIRMATION,
            AgentState.OFFLINE,
        } else COLORS["cyan"]
        if self.state in {AgentState.IDLE, AgentState.MUTED}:
            color = COLORS["slate"]

        pulse = 2 if self.state == AgentState.LISTENING and self._phase % 12 < 6 else 0
        bounds = QRectF(8 - pulse, 8 - pulse, 50 + pulse * 2, 50 + pulse * 2)
        pen = QPen(QColor(color), 3)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        offset = self._phase * 15 if self.animation_timer.isActive() else 0
        for segment in range(6):
            painter.drawArc(bounds, (segment * 60 + offset) * 16, 38 * 16)

        painter.setPen(QPen(QColor(COLORS["text"]), 1))
        painter.drawEllipse(QRectF(27, 27, 12, 12))
        painter.drawLine(33, 20, 33, 25)
        painter.drawLine(33, 41, 33, 46)


class JarvisWindow(QWidget):
    start_requested = pyqtSignal()
    mute_requested = pyqtSignal()
    expand_requested = pyqtSignal(bool)
    confirm_requested = pyqtSignal()
    cancel_requested = pyqtSignal()
    stop_requested = pyqtSignal()
    exit_requested = pyqtSignal()

    def __init__(self, reduced_motion: bool = False) -> None:
        super().__init__()
        self.state = AgentState.IDLE
        self._expanded = False
        self._allow_close = False
        self._close_pending = False
        self._drag_origin = None
        self._position_requested = False
        self.setWindowTitle("Jarvis")
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setMinimumWidth(410)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(10, 10, 10, 10)
        outer.setSpacing(0)
        self.shell = QFrame()
        self.shell.setObjectName("shell")
        outer.addWidget(self.shell)

        shell_layout = QVBoxLayout(self.shell)
        shell_layout.setContentsMargins(14, 10, 12, 10)
        shell_layout.setSpacing(0)
        compact = QHBoxLayout()
        compact.setSpacing(12)
        shell_layout.addLayout(compact)

        self.ring = TelemetryRing(reduced_motion)
        self.ring.clicked.connect(self._activate_ring)
        compact.addWidget(self.ring)

        identity = QVBoxLayout()
        identity.setSpacing(2)
        self.jarvis_label = QLabel("JARVIS // DESKTOP CORE")
        self.jarvis_label.setObjectName("eyebrow")
        identity.addWidget(self.jarvis_label)
        self.state_label = QLabel()
        self.state_label.setObjectName("state")
        identity.addWidget(self.state_label)
        compact.addLayout(identity, 1)

        self.credit_label = QLabel("— CREDITOS")
        self.credit_label.setObjectName("credits")
        compact.addWidget(self.credit_label)

        self.expand_button = QToolButton()
        self.expand_button.setText("⌄")
        self.expand_button.setAccessibleName("Expandir panel de Jarvis")
        self.expand_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.expand_button.clicked.connect(self._toggle_panel)
        compact.addWidget(self.expand_button)

        self.main_shortcut = QShortcut(QKeySequence("Ctrl+Space"), self)
        self.main_shortcut.activated.connect(self._activate_ring)

        self.panel = QWidget()
        self.panel.hide()
        shell_layout.addWidget(self.panel)
        panel_layout = QVBoxLayout(self.panel)
        panel_layout.setContentsMargins(2, 14, 2, 2)
        panel_layout.setSpacing(10)

        divider = QFrame()
        divider.setObjectName("divider")
        divider.setFrameShape(QFrame.Shape.HLine)
        panel_layout.addWidget(divider)

        self.transcript = QPlainTextEdit()
        self.transcript.setObjectName("transcript")
        self.transcript.setReadOnly(True)
        self.transcript.setPlaceholderText("La conversacion actual aparecera aqui.")
        self.transcript.setAccessibleName("Historial de la sesion actual")
        self.transcript.setMinimumHeight(180)
        panel_layout.addWidget(self.transcript)

        self.telemetry_label = QLabel("CPU —   RAM —   VOL —   CREDITOS —")
        self.telemetry_label.setObjectName("telemetry")
        panel_layout.addWidget(self.telemetry_label)

        controls = QHBoxLayout()
        controls.setSpacing(8)
        self.mute_button = QPushButton("Silenciar")
        self.mute_button.clicked.connect(self.mute_requested)
        controls.addWidget(self.mute_button)
        self.confirm_button = QPushButton("Confirmar")
        self.confirm_button.setObjectName("confirm")
        self.confirm_button.clicked.connect(self.confirm_requested)
        controls.addWidget(self.confirm_button)
        self.cancel_button = QPushButton("Cancelar")
        self.cancel_button.clicked.connect(self.cancel_requested)
        controls.addWidget(self.cancel_button)
        self.stop_button = QPushButton("Finalizar sesion")
        self.stop_button.clicked.connect(self.stop_requested)
        controls.addWidget(self.stop_button)
        panel_layout.addLayout(controls)
        self.confirm_button.hide()
        self.cancel_button.hide()

        self.setTabOrder(self.ring, self.expand_button)
        self.setTabOrder(self.expand_button, self.mute_button)
        self.setTabOrder(self.mute_button, self.confirm_button)
        self.setTabOrder(self.confirm_button, self.cancel_button)
        self.setTabOrder(self.cancel_button, self.stop_button)

        self.setStyleSheet(
            f"""
            QFrame#shell {{
                background: transparent;
                border: none;
            }}
            QLabel {{
                color: {COLORS['text']};
                background: transparent;
                border: none;
            }}
            TelemetryRing {{ background: transparent; border: none; }}
            QLabel#eyebrow {{
                color: {COLORS['slate']};
                font-family: 'JetBrains Mono';
                font-size: 9px;
                letter-spacing: 1px;
            }}
            QLabel#state {{
                font-family: Oxanium;
                font-size: 18px;
                font-weight: 600;
                letter-spacing: 2px;
            }}
            QLabel#credits {{
                color: {COLORS['cyan']};
                font-family: 'JetBrains Mono';
                font-size: 11px;
            }}
            QFrame#divider {{
                color: #2A3B46;
                border: none;
                border-top: 1px solid #2A3B46;
            }}
            QPlainTextEdit#transcript {{
                color: {COLORS['text']};
                background: {COLORS['void']};
                border: 1px solid #2A3B46;
                border-radius: 10px;
                padding: 10px;
                font-family: 'Noto Sans';
                font-size: 12px;
                selection-background-color: {COLORS['cyan']};
                selection-color: {COLORS['void']};
            }}
            QLabel#telemetry {{
                color: {COLORS['slate']};
                font-family: 'JetBrains Mono';
                font-size: 10px;
                letter-spacing: 1px;
            }}
            QToolButton {{
                color: {COLORS['text']};
                background: transparent;
                border: 1px solid transparent;
                border-radius: 8px;
                min-width: 32px;
                min-height: 32px;
                font-size: 18px;
            }}
            QToolButton:hover {{ background: #20303A; }}
            QToolButton:focus {{ border: 2px solid {COLORS['cyan']}; }}
            QPushButton {{
                color: {COLORS['text']};
                background: #20303A;
                border: 1px solid #334A57;
                border-radius: 8px;
                padding: 8px 12px;
                font-family: 'Noto Sans';
            }}
            QPushButton:hover {{ border-color: {COLORS['cyan']}; }}
            QPushButton:focus {{ border: 2px solid {COLORS['cyan']}; }}
            QPushButton#confirm {{
                color: {COLORS['void']};
                background: {COLORS['amber']};
                border-color: {COLORS['amber']};
                font-weight: 600;
            }}
            """
        )
        self.apply_state(AgentState.IDLE)
        for drag_surface in (
            self.shell,
            self.jarvis_label,
            self.state_label,
            self.credit_label,
            self.telemetry_label,
        ):
            drag_surface.installEventFilter(self)
            drag_surface.setCursor(Qt.CursorShape.SizeAllCursor)
        self.tray_icon = None
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray_icon = QSystemTrayIcon(
                self.style().standardIcon(QStyle.StandardPixmap.SP_ComputerIcon), self
            )
            tray_menu = QMenu()
            show_action = QAction("Mostrar", self)
            show_action.triggered.connect(self._restore_from_tray)
            tray_menu.addAction(show_action)
            exit_action = QAction("Salir", self)
            exit_action.triggered.connect(self.close)
            tray_menu.addAction(exit_action)
            self.tray_icon.setContextMenu(tray_menu)
            self.tray_icon.setToolTip("Jarvis")
            self.tray_icon.activated.connect(lambda _reason: self._restore_from_tray())
            self.tray_icon.show()

    def apply_state(self, state: AgentState) -> None:
        self.state = state
        self.state_label.setText(STATE_TEXT[state])
        self.ring.set_state(state)
        confirmation = state == AgentState.CONFIRMATION
        self.confirm_button.setVisible(confirmation)
        self.cancel_button.setVisible(confirmation)
        self.mute_button.setText("Activar microfono" if state == AgentState.MUTED else "Silenciar")

    def set_expanded(self, expanded: bool) -> None:
        self._expanded = expanded
        self.setFixedWidth(560 if expanded else 410)
        self.panel.setVisible(expanded)
        self.expand_button.setText("⌃" if expanded else "⌄")
        self.expand_button.setAccessibleName(
            "Contraer panel de Jarvis" if expanded else "Expandir panel de Jarvis"
        )
        self.adjustSize()

    def append_message(self, role: str, text: str) -> None:
        self.transcript.appendPlainText(f"{role.upper()}  {text}")

    def update_credits(self, status) -> None:
        remaining = f"{status.remaining:,}".replace(",", " ")
        self.credit_label.setText(f"{remaining} CREDITOS")

    def update_telemetry(self, cpu: int, memory: int, volume: int) -> None:
        self.telemetry_label.setText(f"CPU {cpu}%   RAM {memory}%   VOL {volume}%")

    def clear_session(self) -> None:
        self.transcript.clear()
        self.telemetry_label.setText("CPU —   RAM —   VOL —   CREDITOS —")

    def allow_close(self) -> None:
        self._allow_close = True

    def session_finished(self) -> None:
        self.clear_session()
        if self._close_pending:
            self.allow_close()
            self.close()

    def _activate_ring(self) -> None:
        if self.state in {AgentState.IDLE, AgentState.OFFLINE}:
            self.start_requested.emit()
        elif self.state in {AgentState.LISTENING, AgentState.MUTED}:
            self.mute_requested.emit()

    def _toggle_panel(self) -> None:
        self.set_expanded(not self._expanded)
        self.expand_requested.emit(self._expanded)

    def _restore_from_tray(self) -> None:
        self.show()
        self.raise_()
        self.activateWindow()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self._position_requested:
            return
        self._position_requested = True
        screen = self.screen()
        if screen is not None:
            geometry = screen.availableGeometry()
            self.move(geometry.right() - self.width() - 24, geometry.top() + 24)

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        bounds = QRectF(self.rect()).adjusted(10, 10, -10, -10)
        painter.setPen(QPen(QColor(COLORS["slate"]), 1))
        painter.setBrush(QColor(COLORS["hull"]))
        painter.drawRoundedRect(bounds, 18, 18)

    def eventFilter(self, watched, event) -> bool:
        if event.type() == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
            self._start_drag(event.globalPosition().toPoint())
            return True
        if event.type() == QEvent.Type.MouseMove and event.buttons() & Qt.MouseButton.LeftButton:
            self._move_drag(event.globalPosition().toPoint())
            return True
        if event.type() == QEvent.Type.MouseButtonRelease:
            self._drag_origin = None
            return True
        return super().eventFilter(watched, event)

    def _start_drag(self, global_position: QPoint) -> None:
        self._drag_origin = global_position - self.frameGeometry().topLeft()

    def _move_drag(self, global_position: QPoint) -> None:
        if self._drag_origin is not None:
            self.move(global_position - self._drag_origin)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._start_drag(event.globalPosition().toPoint())
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._drag_origin is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self._move_drag(event.globalPosition().toPoint())
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        self._drag_origin = None
        super().mouseReleaseEvent(event)

    def closeEvent(self, event) -> None:
        if self._allow_close or self.state == AgentState.IDLE:
            if self.tray_icon is not None:
                self.tray_icon.hide()
            event.accept()
            self.exit_requested.emit()
            return
        event.ignore()
        if not self._close_pending:
            self._close_pending = True
            self.stop_requested.emit()
