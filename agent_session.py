from enum import Enum

from PyQt6.QtCore import QObject, QThread, QTimer, pyqtSignal, pyqtSlot
from elevenlabs.conversational_ai.conversation import Conversation
from elevenlabs.conversational_ai.default_audio_interface import DefaultAudioInterface

from tools import (
    can_start_session,
    cancel_pending_action,
    client_tools,
    confirm_pending_action,
    get_credit_status,
    read_system_metrics,
    set_latest_user_transcript,
)


class AgentState(Enum):
    IDLE = "En espera"
    CONNECTING = "Conectando"
    LISTENING = "Escuchando"
    MUTED = "Silenciado"
    PROCESSING = "Procesando"
    EXECUTING = "Ejecutando"
    CONFIRMATION = "Confirmacion"
    OFFLINE = "Sin conexion"


class ControllableAudioInterface(DefaultAudioInterface):
    def __init__(self) -> None:
        super().__init__()
        self._muted = False

    def set_muted(self, muted: bool) -> None:
        self._muted = muted

    def _in_callback(self, in_data, frame_count, time_info, status):
        if not self._muted and self.input_callback:
            self.input_callback(in_data)
        return None, self.pyaudio.paContinue


class _SessionWorker(QObject):
    state_changed = pyqtSignal(object)
    user_message = pyqtSignal(str)
    agent_message = pyqtSignal(str)
    credits_changed = pyqtSignal(object)
    telemetry_changed = pyqtSignal(object)
    error_changed = pyqtSignal(str)
    finished = pyqtSignal()

    def __init__(self, client, agent_id: str) -> None:
        super().__init__()
        self.client = client
        self.agent_id = agent_id
        self.audio = None
        self.conversation = None
        self._stopping = False

    @pyqtSlot()
    def start(self) -> None:
        self._stopping = False
        try:
            credits = get_credit_status(force=True)
            self.credits_changed.emit(credits)
            if not can_start_session(credits):
                self.error_changed.emit("La reserva de creditos impide iniciar la sesion.")
                self.state_changed.emit(AgentState.IDLE)
                return
            self.audio = ControllableAudioInterface()
            self.conversation = Conversation(
                self.client,
                self.agent_id,
                requires_auth=True,
                audio_interface=self.audio,
                client_tools=client_tools,
                callback_agent_response=self.agent_message.emit,
                callback_agent_response_correction=lambda _original, corrected: (
                    self.agent_message.emit(corrected)
                ),
                callback_user_transcript=self._on_transcript,
            )
            self.conversation.start_session()
        except Exception:
            self.error_changed.emit("No se pudo iniciar la sesion.")
            self.state_changed.emit(AgentState.OFFLINE)
            return
        self.state_changed.emit(AgentState.LISTENING)

    def _on_transcript(self, text: str) -> None:
        set_latest_user_transcript(text)
        self.user_message.emit(text)
        self.state_changed.emit(AgentState.PROCESSING)

    @pyqtSlot()
    def stop(self) -> None:
        if self._stopping:
            return
        self._stopping = True
        if self.conversation is not None:
            try:
                self.conversation.end_session()
                self.conversation.wait_for_session_end()
            except Exception:
                self.error_changed.emit("No se pudo finalizar limpiamente la sesion.")
        try:
            self.credits_changed.emit(get_credit_status(force=True))
        except Exception:
            self.error_changed.emit("No se pudo actualizar el saldo final.")
        self.finished.emit()
        self.state_changed.emit(AgentState.IDLE)

    @pyqtSlot()
    def refresh_status(self) -> None:
        try:
            self.credits_changed.emit(get_credit_status(force=True))
        except Exception:
            self.error_changed.emit("No se pudo consultar el saldo.")
        try:
            self.telemetry_changed.emit(read_system_metrics())
        except Exception:
            self.error_changed.emit("No se pudo consultar el estado del sistema.")


class AgentSession(QObject):
    state_changed = pyqtSignal(object)
    user_message = pyqtSignal(str)
    agent_message = pyqtSignal(str)
    credits_changed = pyqtSignal(object)
    telemetry_changed = pyqtSignal(object)
    tool_changed = pyqtSignal(str)
    error_changed = pyqtSignal(str)
    finished = pyqtSignal()

    _start_worker = pyqtSignal()
    _stop_worker = pyqtSignal()
    _refresh_worker = pyqtSignal()

    def __init__(self, client, agent_id: str) -> None:
        super().__init__()
        self.state = AgentState.IDLE
        self._muted = False
        self._stopping = False
        self._thread = QThread(self)
        self._worker = _SessionWorker(client, agent_id)
        self._worker.moveToThread(self._thread)
        self._start_worker.connect(self._worker.start)
        self._stop_worker.connect(self._worker.stop)
        self._refresh_worker.connect(self._worker.refresh_status)
        self._worker.state_changed.connect(self._set_state)
        self._worker.user_message.connect(self._on_user_message)
        self._worker.agent_message.connect(self.agent_message)
        self._worker.credits_changed.connect(self.credits_changed)
        self._worker.telemetry_changed.connect(self.telemetry_changed)
        self._worker.error_changed.connect(self.error_changed)
        self._worker.finished.connect(self._finish)
        self._thread.start()

        self._session_timer = QTimer(self)
        self._session_timer.setSingleShot(True)
        self._session_timer.setInterval(300_000)
        self._session_timer.timeout.connect(self.stop)
        self._idle_timer = QTimer(self)
        self._idle_timer.setSingleShot(True)
        self._idle_timer.setInterval(30_000)
        self._idle_timer.timeout.connect(self.stop)

    @pyqtSlot()
    def start(self) -> None:
        if self.state not in {AgentState.IDLE, AgentState.OFFLINE}:
            return
        self._stopping = False
        self._set_state(AgentState.CONNECTING)
        self._session_timer.start()
        self._idle_timer.start()
        self._start_worker.emit()

    @pyqtSlot()
    def toggle_mute(self) -> None:
        if self.state not in {AgentState.LISTENING, AgentState.MUTED}:
            return
        self._muted = not self._muted
        if self._worker.audio is not None:
            self._worker.audio.set_muted(self._muted)
        self._set_state(AgentState.MUTED if self._muted else AgentState.LISTENING)

    @pyqtSlot()
    def confirm(self) -> None:
        try:
            self.tool_changed.emit(confirm_pending_action(confirmed_by_ui=True))
        except Exception:
            self.error_changed.emit("No se pudo confirmar la accion.")

    @pyqtSlot()
    def cancel(self) -> None:
        cancel_pending_action()
        self.tool_changed.emit("Accion cancelada")
        self._set_state(AgentState.LISTENING)

    @pyqtSlot()
    def stop(self) -> None:
        if self._stopping or self.state == AgentState.IDLE:
            return
        self._stopping = True
        self._session_timer.stop()
        self._idle_timer.stop()
        self._stop_worker.emit()

    @pyqtSlot()
    def refresh_status(self) -> None:
        self._refresh_worker.emit()

    @pyqtSlot(object)
    def _set_state(self, state: AgentState) -> None:
        self.state = state
        if state in {AgentState.IDLE, AgentState.OFFLINE}:
            self._session_timer.stop()
            self._idle_timer.stop()
        self.state_changed.emit(state)

    @pyqtSlot(str)
    def _on_user_message(self, text: str) -> None:
        self._idle_timer.start()
        self.user_message.emit(text)

    @pyqtSlot()
    def _finish(self) -> None:
        self._stopping = False
        self.finished.emit()

    def shutdown_worker(self) -> None:
        self._thread.quit()
        self._thread.wait()
