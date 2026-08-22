from PyQt6.QtCore import QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QAction, QColor, QKeySequence, QPainter, QPen, QShortcut
from PyQt6.QtWidgets import (
    QAbstractButton, QFrame, QGridLayout, QHBoxLayout, QLabel, QMenu,
    QPlainTextEdit, QPushButton, QSplitter, QStyle, QSystemTrayIcon,
    QVBoxLayout, QWidget,
)

from agent_session import AgentState


COLORS = {
    "background": "#101214", "surface": "#181C20", "raised": "#20262B",
    "border": "#343A40", "text": "#ECE8DF", "muted": "#92989D",
    "gold": "#D6A84B", "bright_gold": "#F2C66D", "danger": "#D87968",
}

STATE_TEXT = {
    AgentState.IDLE: "EN ESPERA", AgentState.CONNECTING: "CONECTANDO",
    AgentState.LISTENING: "ESCUCHANDO", AgentState.MUTED: "SILENCIADO",
    AgentState.PROCESSING: "PROCESANDO", AgentState.EXECUTING: "EJECUTANDO",
    AgentState.CONFIRMATION: "CONFIRMACION", AgentState.OFFLINE: "SIN CONEXION",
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
        self.setFixedSize(64, 64)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName(ACCESSIBLE_STATE[self.state])
        self.animation_timer = QTimer(self)
        self.animation_timer.setInterval(80)
        self.animation_timer.timeout.connect(self._advance)

    def set_state(self, state: AgentState) -> None:
        self.state = state
        self.setAccessibleName(ACCESSIBLE_STATE[state])
        animated = state in {
            AgentState.CONNECTING, AgentState.LISTENING,
            AgentState.PROCESSING, AgentState.EXECUTING,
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
        color = COLORS["gold"]
        if self.state in {AgentState.IDLE, AgentState.MUTED}:
            color = COLORS["muted"]
        elif self.state == AgentState.OFFLINE:
            color = COLORS["danger"]

        pulse = 2 if self.state == AgentState.LISTENING and self._phase % 12 < 6 else 0
        bounds = QRectF(8 - pulse, 8 - pulse, 48 + pulse * 2, 48 + pulse * 2)
        pen = QPen(QColor(color), 3)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        offset = self._phase * 15 if self.animation_timer.isActive() else 0
        for segment in range(6):
            painter.drawArc(bounds, (segment * 60 + offset) * 16, 38 * 16)

        painter.setPen(QPen(QColor(COLORS["text"]), 1))
        painter.drawEllipse(QRectF(26, 26, 12, 12))
        painter.drawLine(32, 19, 32, 24)
        painter.drawLine(32, 40, 32, 45)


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
        self._expanded = True
        self._allow_close = False
        self._close_pending = False
        self.setWindowTitle("Jarvis Command Center")
        self.setMinimumSize(860, 560)
        self.resize(1100, 720)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(20, 18, 20, 18)
        outer.setSpacing(14)

        header = QFrame()
        header.setObjectName("card")
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(0, 0, 18, 0)
        header_layout.setSpacing(16)
        outer.addWidget(header)

        self.status_rail = QFrame()
        self.status_rail.setObjectName("statusRail")
        self.status_rail.setFixedWidth(5)
        header_layout.addWidget(self.status_rail)

        self.ring = TelemetryRing(reduced_motion)
        self.ring.clicked.connect(self._activate_ring)
        header_layout.addWidget(self.ring)

        identity = QVBoxLayout()
        identity.setSpacing(3)
        self.jarvis_label = QLabel("JARVIS  /  DESKTOP CORE")
        self.jarvis_label.setObjectName("eyebrow")
        identity.addWidget(self.jarvis_label)
        self.state_label = QLabel()
        self.state_label.setObjectName("state")
        identity.addWidget(self.state_label)
        header_layout.addLayout(identity, 1)

        credit_block = QVBoxLayout()
        credit_block.setSpacing(3)
        credit_caption = QLabel("RESERVA DISPONIBLE")
        credit_caption.setObjectName("caption")
        credit_caption.setAlignment(Qt.AlignmentFlag.AlignRight)
        credit_block.addWidget(credit_caption)
        self.credit_label = QLabel("— CREDITOS")
        self.credit_label.setObjectName("credits")
        self.credit_label.setAlignment(Qt.AlignmentFlag.AlignRight)
        credit_block.addWidget(self.credit_label)
        header_layout.addLayout(credit_block)

        self.main_shortcut = QShortcut(QKeySequence("Ctrl+Space"), self)
        self.main_shortcut.activated.connect(self._activate_ring)

        self.panel = QWidget()
        outer.addWidget(self.panel, 1)
        panel_layout = QVBoxLayout(self.panel)
        panel_layout.setContentsMargins(0, 0, 0, 0)
        panel_layout.setSpacing(14)

        self.workspace = QSplitter(Qt.Orientation.Horizontal)
        self.workspace.setChildrenCollapsible(False)
        panel_layout.addWidget(self.workspace, 1)

        self.conversation_card = self._make_card("CONVERSACION ACTUAL")
        conversation_layout = self.conversation_card.layout()
        self.transcript = QPlainTextEdit()
        self.transcript.setObjectName("transcript")
        self.transcript.setReadOnly(True)
        self.transcript.setPlaceholderText("La conversacion actual aparecera aqui.")
        self.transcript.setAccessibleName("Historial de la sesion actual")
        conversation_layout.addWidget(self.transcript, 1)
        self.workspace.addWidget(self.conversation_card)

        self.status_column = QWidget()
        status_layout = QVBoxLayout(self.status_column)
        status_layout.setContentsMargins(0, 0, 0, 0)
        status_layout.setSpacing(14)

        activity_card = self._make_card("ACTIVIDAD")
        self.activity_log = QPlainTextEdit()
        self.activity_log.setObjectName("activityLog")
        self.activity_log.setReadOnly(True)
        self.activity_log.setPlaceholderText("Las acciones y avisos apareceran aqui.")
        activity_card.layout().addWidget(self.activity_log, 1)
        status_layout.addWidget(activity_card, 1)

        system_card = self._make_card("SISTEMA")
        metrics = QGridLayout()
        metrics.setHorizontalSpacing(18)
        self.cpu_value = QLabel("—")
        self.memory_value = QLabel("—")
        self.volume_value = QLabel("—")
        values = (self.cpu_value, self.memory_value, self.volume_value)
        captions = ("CPU", "RAM", "VOLUMEN")
        for column, (caption, value) in enumerate(zip(captions, values)):
            label = QLabel(caption)
            label.setObjectName("caption")
            value.setObjectName("metric")
            metrics.addWidget(label, 0, column)
            metrics.addWidget(value, 1, column)
        system_card.layout().addLayout(metrics)
        status_layout.addWidget(system_card)
        self.workspace.addWidget(self.status_column)
        self.workspace.setStretchFactor(0, 1)
        self.workspace.setStretchFactor(1, 1)
        self.workspace.setSizes([520, 520])

        self.telemetry_label = QLabel("CPU —   RAM —   VOL —   CREDITOS —")
        self.telemetry_label.hide()

        controls = QHBoxLayout()
        controls.setSpacing(10)
        self.mute_button = QPushButton("Silenciar")
        self.mute_button.clicked.connect(self.mute_requested)
        controls.addWidget(self.mute_button)
        controls.addStretch()
        self.confirm_button = QPushButton("Confirmar")
        self.confirm_button.setObjectName("primary")
        self.confirm_button.clicked.connect(self.confirm_requested)
        controls.addWidget(self.confirm_button)
        self.cancel_button = QPushButton("Cancelar")
        self.cancel_button.clicked.connect(self.cancel_requested)
        controls.addWidget(self.cancel_button)
        self.stop_button = QPushButton("Finalizar sesion")
        self.stop_button.setObjectName("danger")
        self.stop_button.clicked.connect(self.stop_requested)
        controls.addWidget(self.stop_button)
        panel_layout.addLayout(controls)
        self.confirm_button.hide()
        self.cancel_button.hide()

        self.setTabOrder(self.ring, self.mute_button)
        self.setTabOrder(self.mute_button, self.confirm_button)
        self.setTabOrder(self.confirm_button, self.cancel_button)
        self.setTabOrder(self.cancel_button, self.stop_button)

        self.setStyleSheet(self._style_sheet())
        self.apply_state(AgentState.IDLE)
        self._create_tray_icon()
        QTimer.singleShot(0, lambda: self.expand_requested.emit(True))

    @staticmethod
    def _make_card(title: str) -> QFrame:
        card = QFrame()
        card.setObjectName("card")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(16, 14, 16, 16)
        layout.setSpacing(10)
        heading = QLabel(title)
        heading.setObjectName("sectionTitle")
        layout.addWidget(heading)
        return card

    @staticmethod
    def _style_sheet() -> str:
        return f"""
            QWidget {{
                color: {COLORS['text']};
                background: {COLORS['background']};
                font-family: 'Noto Sans';
                font-size: 13px;
            }}
            QFrame#card {{
                background: {COLORS['surface']};
                border: 1px solid {COLORS['border']};
                border-radius: 12px;
            }}
            QFrame#statusRail {{
                background: {COLORS['gold']};
                border: none;
                border-radius: 2px;
            }}
            QLabel {{ background: transparent; border: none; }}
            TelemetryRing {{ background: transparent; border: none; }}
            QLabel#eyebrow, QLabel#caption, QLabel#sectionTitle {{
                color: {COLORS['muted']};
                font-family: 'JetBrains Mono';
                font-size: 10px;
                letter-spacing: 1px;
            }}
            QLabel#sectionTitle {{ color: {COLORS['bright_gold']}; }}
            QLabel#state {{
                font-family: Oxanium;
                font-size: 24px;
                font-weight: 600;
                letter-spacing: 2px;
            }}
            QLabel#credits, QLabel#metric {{
                color: {COLORS['bright_gold']};
                font-family: 'JetBrains Mono';
                font-size: 18px;
                font-weight: 600;
            }}
            QPlainTextEdit {{
                color: {COLORS['text']};
                background: {COLORS['background']};
                border: 1px solid {COLORS['border']};
                border-radius: 8px;
                padding: 10px;
                selection-background-color: {COLORS['gold']};
                selection-color: {COLORS['background']};
            }}
            QPlainTextEdit#activityLog {{
                color: #C8C4BB;
                font-family: 'JetBrains Mono';
                font-size: 11px;
            }}
            QSplitter::handle {{
                background: {COLORS['background']};
                width: 14px;
            }}
            QPushButton {{
                color: {COLORS['text']};
                background: {COLORS['raised']};
                border: 1px solid {COLORS['border']};
                border-radius: 8px;
                min-height: 38px;
                padding: 0 18px;
            }}
            QPushButton:hover {{ border-color: {COLORS['gold']}; }}
            QPushButton:focus {{ border: 2px solid {COLORS['bright_gold']}; }}
            QPushButton#primary {{
                color: {COLORS['background']};
                background: {COLORS['gold']};
                border-color: {COLORS['gold']};
                font-weight: 600;
            }}
            QPushButton#danger:hover {{ border-color: {COLORS['danger']}; }}
        """

    def _create_tray_icon(self) -> None:
        self.tray_icon = None
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        icon = self.style().standardIcon(QStyle.StandardPixmap.SP_ComputerIcon)
        self.tray_icon = QSystemTrayIcon(icon, self)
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
        self.mute_button.setText(
            "Activar microfono" if state == AgentState.MUTED else "Silenciar"
        )
        color = COLORS["danger"] if state == AgentState.OFFLINE else COLORS["gold"]
        self.status_rail.setStyleSheet(f"background: {color};")

    def set_expanded(self, expanded: bool) -> None:
        self._expanded = expanded
        self.status_column.setVisible(expanded)

    def append_message(self, role: str, text: str) -> None:
        system_role = role.casefold() in {"sistema", "error"}
        target = self.activity_log if system_role else self.transcript
        target.appendPlainText(f"{role.upper()}  {text}")

    def update_credits(self, status) -> None:
        remaining = f"{status.remaining:,}".replace(",", " ")
        self.credit_label.setText(f"{remaining} CREDITOS")

    def update_telemetry(self, cpu: int, memory: int, volume: int) -> None:
        self.cpu_value.setText(f"{cpu}%")
        self.memory_value.setText(f"{memory}%")
        self.volume_value.setText(f"{volume}%")
        self.telemetry_label.setText(f"CPU {cpu}%   RAM {memory}%   VOL {volume}%")

    def clear_session(self) -> None:
        self.transcript.clear()
        self.activity_log.clear()
        self.cpu_value.setText("—")
        self.memory_value.setText("—")
        self.volume_value.setText("—")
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

    def _restore_from_tray(self) -> None:
        self.show()
        self.raise_()
        self.activateWindow()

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
