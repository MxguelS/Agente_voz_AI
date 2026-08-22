from contextlib import contextmanager
from enum import Enum
import os
import threading

from PyQt6.QtCore import QObject, QThread, QTimer, pyqtSignal, pyqtSlot
from elevenlabs.conversational_ai.conversation import Conversation
from elevenlabs.conversational_ai.default_audio_interface import DefaultAudioInterface

from tools import (
    can_start_session,
    cancel_pending_action,
    create_client_tools,
    get_credit_status,
    read_system_metrics,
    set_latest_user_transcript,
)


_NATIVE_AUDIO_INIT_LOCK = threading.Lock()


@contextmanager
def _quiet_native_audio_errors():
    saved_stderr = None
    null_stderr = None
    with _NATIVE_AUDIO_INIT_LOCK:
        try:
            saved_stderr = os.dup(2)
            null_stderr = os.open(os.devnull, os.O_WRONLY)
            os.dup2(null_stderr, 2)
        except OSError:
            if saved_stderr is not None:
                os.close(saved_stderr)
            if null_stderr is not None:
                os.close(null_stderr)
            yield
            return
        try:
            yield
        finally:
            os.dup2(saved_stderr, 2)
            os.close(null_stderr)
            os.close(saved_stderr)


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
    CLEANUP_WARNING = "ADVERTENCIA: no se pudo completar la limpieza de audio."

    def __init__(self, on_start_failure=None) -> None:
        super().__init__()
        self._muted = False
        self._stop_lock = threading.Lock()
        self._start_finished = threading.Event()
        self._stop_requested = False
        self._stop_started = False
        self._on_start_failure = on_start_failure
        self.start_error = None

    def start(self, input_callback) -> None:
        start_error = None
        try:
            # ponytail: fd 2 is process-wide; keep this scope limited to PortAudio setup.
            with _quiet_native_audio_errors():
                super().start(input_callback)
        except BaseException as error:
            self.start_error = error
            start_error = error
        finally:
            with self._stop_lock:
                self._start_finished.set()
                if start_error is not None:
                    self._stop_requested = True
                self._start_stop_worker()
        if start_error is not None:
            if self._on_start_failure is None:
                raise start_error
            self._on_start_failure()

    def stop(self) -> None:
        with self._stop_lock:
            self._stop_requested = True
            self._start_stop_worker()

    def _start_stop_worker(self) -> None:
        if not self._start_finished.is_set() or not self._stop_requested or self._stop_started:
            return
        self._stop_started = True
        worker = threading.Thread(target=self._cleanup)
        worker.daemon = False
        worker.start()

    def _cleanup(self) -> None:
        failed = False

        def attempt(resource_name: str, method_name: str) -> None:
            nonlocal failed
            resource = getattr(self, resource_name, None)
            if resource is None:
                return
            try:
                getattr(resource, method_name)()
            except Exception:
                failed = True

        attempt("should_stop", "set")
        output_thread = getattr(self, "output_thread", None)
        try:
            if (
                output_thread is not None
                and output_thread is not threading.current_thread()
                and output_thread.ident is not None
            ):
                output_thread.join()
        except Exception:
            failed = True
        attempt("in_stream", "stop_stream")
        attempt("in_stream", "close")
        attempt("out_stream", "close")
        attempt("p", "terminate")
        if failed:
            print(self.CLEANUP_WARNING)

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
            self.audio = ControllableAudioInterface(on_start_failure=self._audio_failed)
            self.conversation = Conversation(
                self.client,
                self.agent_id,
                requires_auth=True,
                audio_interface=self.audio,
                client_tools=create_client_tools(),
                callback_agent_response=self._on_agent_response,
                callback_agent_response_correction=lambda _original, corrected: (
                    self._on_agent_response(corrected)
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

    def _on_agent_response(self, text: str) -> None:
        self.agent_message.emit(text)
        self.state_changed.emit(AgentState.LISTENING)

    def _audio_failed(self) -> None:
        self.error_changed.emit("No se pudo iniciar el audio.")
        self.state_changed.emit(AgentState.OFFLINE)
        if self.conversation is not None:
            self.conversation.end_session()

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
    _tool_event_received = pyqtSignal(str, str)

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
        self._tool_event_received.connect(self._apply_tool_event)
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
        self._telemetry_timer = QTimer(self)
        self._telemetry_timer.setInterval(5_000)
        self._telemetry_timer.timeout.connect(self.refresh_status)

        self.client = client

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

    @pyqtSlot(bool)
    def set_panel_expanded(self, expanded: bool) -> None:
        if expanded:
            self.refresh_status()
            self._telemetry_timer.start()
        else:
            self._telemetry_timer.stop()

    @pyqtSlot(str, str)
    def handle_tool_event(self, label: str, state: str) -> None:
        self._tool_event_received.emit(label, state)

    @pyqtSlot(str, str)
    def _apply_tool_event(self, label: str, state: str) -> None:
        self.tool_changed.emit(label)
        if state == "ejecutando":
            self._set_state(AgentState.EXECUTING)
        elif state == "confirmacion":
            self._set_state(AgentState.CONFIRMATION)
        elif state == "error":
            self.error_changed.emit("La herramienta no pudo completar la accion.")
            self._set_state(AgentState.MUTED if self._muted else AgentState.LISTENING)
        elif state == "completada":
            self._set_state(AgentState.MUTED if self._muted else AgentState.LISTENING)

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
        QTimer.singleShot(2000, self.refresh_status)

    def shutdown_worker(self) -> None:
        self._telemetry_timer.stop()
        self._thread.quit()
        self._thread.wait()
