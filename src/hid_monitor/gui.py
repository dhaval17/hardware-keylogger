"""
USB HID Keyboard Monitor GUI (PyQt6)
====================================

Desktop GUI wrapper around `hid_decode.py` that displays live decoded USB HID
keyboard input alongside raw 8-byte HID reports and capture event logs.

Usage:
    hid-gui
    python3 -m hid_monitor.gui --samplerate=12m --addr=1 --ep=1
    python3 hid_gui.py --samplerate=12m --addr=1 --ep=1
"""

from __future__ import annotations

import argparse
import csv
from dataclasses import dataclass
from datetime import datetime
import json
import re
import shutil
import subprocess
import sys
import threading
from types import SimpleNamespace
from typing import Iterable, Optional

from PyQt6.QtCore import Qt, QThread, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QSyntaxHighlighter, QTextCharFormat, QTextCursor
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from hid_monitor.cli import build_sigrok_cmd, terminate_proc
from hid_monitor.decoder import HidStreamDecoder

BACKSPACE_TOKEN = "\b \b"
_SPECIAL_TOKEN_RE = re.compile(r"\[[^\]]+\]|<Key: 0x[0-9a-fA-F]+>")
_CAPS_TOKEN = "[CapsLock]"
_MOD_TOKEN_RE = re.compile(r"\[(?:Ctrl|Alt|GUI|Shift)\+[^\]]+\]")
_DELETE_TOKEN_RE = re.compile(r"\[(?:Backspace|Delete)\]")
_CAPS_TOKEN_RE = re.compile(r"\[CapsLock\]")
_OTHER_BRACKET_RE = re.compile(r"\[[^\]]+\]")
_UNKNOWN_KEY_RE = re.compile(r"<Key: 0x[0-9a-fA-F]+>")

DARK_STYLESHEET = """
QMainWindow, QWidget {
    background-color: #12141a;
    color: #e6e9ef;
    font-family: "Inter", "Ubuntu", "Noto Sans", sans-serif;
    font-size: 13px;
}
QLabel#sectionTitle {
    color: #8b95a7;
    font-size: 11px;
    font-weight: 600;
    letter-spacing: 0.6px;
}
QLabel#badge {
    background-color: #1c202a;
    border: 1px solid #2b3140;
    border-radius: 6px;
    padding: 3px 9px;
    color: #c7d0df;
    font-size: 12px;
}
QLabel#badgeActive {
    background-color: #2f2612;
    border: 1px solid #8a6d29;
    border-radius: 6px;
    padding: 3px 9px;
    color: #f5c969;
    font-size: 12px;
    font-weight: 600;
}
QLineEdit, QComboBox {
    background-color: #1c202a;
    border: 1px solid #2b3140;
    border-radius: 6px;
    padding: 5px 8px;
    color: #e6e9ef;
}
QLineEdit:focus, QComboBox:focus {
    border-color: #4f8cff;
}
QComboBox::drop-down {
    border: none;
    padding-right: 6px;
}
QComboBox QAbstractItemView {
    background-color: #1c202a;
    border: 1px solid #2b3140;
    selection-background-color: #2d4d8a;
    color: #e6e9ef;
}
QCheckBox {
    color: #c7d0df;
    spacing: 6px;
}
QCheckBox:disabled {
    color: #5b6475;
}
QPushButton {
    background-color: #222734;
    border: 1px solid #32394a;
    border-radius: 6px;
    padding: 6px 12px;
    color: #e6e9ef;
    font-weight: 500;
}
QPushButton:hover {
    background-color: #2b3242;
}
QPushButton:pressed {
    background-color: #1b202b;
}
QPushButton:disabled {
    color: #5b6475;
    background-color: #181b23;
    border-color: #232834;
}
QPushButton#startBtn {
    background-color: #1f6feb;
    border: 1px solid #388bfd;
    color: #ffffff;
    font-weight: 600;
}
QPushButton#startBtn:hover {
    background-color: #388bfd;
}
QPushButton#stopBtn {
    background-color: #b62324;
    border: 1px solid #da3633;
    color: #ffffff;
    font-weight: 600;
}
QPushButton#stopBtn:hover {
    background-color: #da3633;
}
QPlainTextEdit#decodedView {
    background-color: #0d1016;
    border: 1px solid #262c3a;
    border-radius: 8px;
    padding: 10px;
    color: #f0f4fa;
    selection-background-color: #2d4d8a;
}
QPlainTextEdit#rawView, QPlainTextEdit#eventsView {
    background-color: #0b0d12;
    border: 1px solid #232836;
    border-radius: 0px 8px 8px 8px;
    padding: 8px;
    color: #93a4bf;
    selection-background-color: #2d4d8a;
}
QPlainTextEdit#eventsView {
    color: #b8c2d4;
}
QTabWidget::pane {
    border: none;
    top: -1px;
}
QTabBar::tab {
    background-color: #181c26;
    border: 1px solid #232836;
    border-bottom: none;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
    color: #8b95a7;
    padding: 5px 12px;
    margin-right: 4px;
    font-size: 12px;
    font-weight: 500;
}
QTabBar::tab:selected {
    background-color: #0b0d12;
    color: #e6e9ef;
    border-color: #32394a;
}
QTabBar::tab:hover:!selected {
    color: #c7d0df;
}
QSplitter::handle {
    background-color: transparent;
    height: 8px;
}
"""


@dataclass
class CapturedEvent:
    """Single captured HID report stored for retroactive rendering and export."""

    timestamp: str
    decoded_raw: str
    raw_line: str
    endpoint: str
    last_key: str


def _make_format(hex_color: str, *, bold: bool = False) -> QTextCharFormat:
    fmt = QTextCharFormat()
    fmt.setForeground(QColor(hex_color))
    if bold:
        fmt.setFontWeight(QFont.Weight.Bold)
    return fmt


class SpecialTokenHighlighter(QSyntaxHighlighter):
    """Highlights modifier combos, CapsLock, Backspace, and special key tokens."""

    def __init__(self, document) -> None:
        super().__init__(document)
        self._rules = [
            (_OTHER_BRACKET_RE, _make_format("#73daca")),
            (_MOD_TOKEN_RE, _make_format("#7aa2f7", bold=True)),
            (_CAPS_TOKEN_RE, _make_format("#e0af68", bold=True)),
            (_DELETE_TOKEN_RE, _make_format("#f7768e")),
            (_UNKNOWN_KEY_RE, _make_format("#788296")),
        ]

    def highlightBlock(self, text: str) -> None:
        for pattern, fmt in self._rules:
            for match in pattern.finditer(text):
                start, end = match.span()
                self.setFormat(start, end - start, fmt)


def parse_optional_int(text: str, field_name: str) -> Optional[int]:
    """Parse an optional non-negative integer filter string."""
    stripped = text.strip()
    if not stripped:
        return None
    value = int(stripped)
    if value < 0:
        raise ValueError(f"{field_name} must be non-negative")
    return value


def extract_last_label(raw_output: str) -> str:
    """Pull the human-readable key label from a raw-mode output line."""
    marker = "--> Decoded: "
    if marker in raw_output:
        return raw_output.split(marker, 1)[1].strip()
    return raw_output.strip()


def filter_decoded_segment(segment: str, *, show_special: bool, hide_caps: bool) -> str:
    """Filter special key tokens inside a non-backspace text segment."""
    if not segment:
        return ""
    if not show_special:
        return _SPECIAL_TOKEN_RE.sub("", segment)
    if hide_caps:
        return segment.replace(_CAPS_TOKEN, "")
    return segment


def _tokenize_segment(segment: str) -> list[tuple[str, bool]]:
    """Split a segment into `(text, is_special)` tokens without splitting `[...]`."""
    tokens: list[tuple[str, bool]] = []
    pos = 0
    for match in _SPECIAL_TOKEN_RE.finditer(segment):
        start, end = match.span()
        if start > pos:
            for ch in segment[pos:start]:
                tokens.append((ch, False))
        tokens.append((match.group(0), True))
        pos = end
    if pos < len(segment):
        for ch in segment[pos:]:
            tokens.append((ch, False))
    return tokens


def render_decoded_text(
    events: Iterable[CapturedEvent],
    *,
    apply_backspace: bool,
    show_special: bool,
    hide_caps: bool,
) -> str:
    """Reconstruct the decoded text buffer from stored events and view flags.

    When `apply_backspace` is enabled, Backspace deletes the most recent
    printable character while leaving non-printing special tokens (such as
    `[F11]`, `[CapsLock]`, or `[Ctrl+a]`) intact instead of slicing into them.
    """
    tokens: list[tuple[str, bool]] = []
    for event in events:
        if not event.decoded_raw:
            continue
        parts = event.decoded_raw.split(BACKSPACE_TOKEN)
        for index, part in enumerate(parts):
            for text, is_special in _tokenize_segment(part):
                if is_special:
                    if not show_special:
                        continue
                    if hide_caps and text == _CAPS_TOKEN:
                        continue
                tokens.append((text, is_special))
            if index < len(parts) - 1:
                if apply_backspace:
                    for i in range(len(tokens) - 1, -1, -1):
                        if not tokens[i][1]:
                            tokens.pop(i)
                            break
                elif show_special:
                    tokens.append(("[Backspace]", True))
    return "".join(text for text, _ in tokens)


def format_timestamp(now: Optional[datetime] = None) -> str:
    dt = now or datetime.now()
    return dt.strftime("%H:%M:%S.%f")[:-3]


def parse_scan_devices(output: str) -> list[str]:
    """Extract device lines from `sigrok-cli --scan` stdout."""
    devices: list[str] = []
    for line in output.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.lower().startswith("the following devices were found"):
            continue
        devices.append(stripped)
    return devices


class ScanWorker(QThread):
    """Runs `sigrok-cli --driver <driver> --scan` off the UI thread."""

    scan_finished = pyqtSignal(list, str, bool)  # (devices, status_message, ok)

    def __init__(self, driver: str, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.driver = driver

    def run(self) -> None:
        if not shutil.which("sigrok-cli"):
            self.scan_finished.emit(
                [],
                "Error: sigrok-cli not found on PATH. Run ./setup.sh to install.",
                False,
            )
            return

        try:
            result = subprocess.run(
                ["sigrok-cli", "--driver", self.driver, "--scan"],
                capture_output=True,
                text=True,
                timeout=5,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            self.scan_finished.emit([], f"Scan failed: {exc}", False)
            return

        if result.returncode != 0:
            err = (result.stderr or result.stdout).strip() or f"exit code {result.returncode}"
            self.scan_finished.emit([], f"Scan failed: {err}", False)
            return

        devices = parse_scan_devices(result.stdout)
        if not devices:
            self.scan_finished.emit(
                [],
                f"No device found for driver '{self.driver}'.",
                True,
            )
            return

        self.scan_finished.emit(devices, f"Found {len(devices)} device(s).", True)


class CaptureWorker(QThread):
    """Runs `sigrok-cli` in a background thread and streams captured HID events."""

    event_captured = pyqtSignal(object)  # CapturedEvent
    caps_changed = pyqtSignal(bool)
    status_changed = pyqtSignal(str, str)  # (text, dot_color_hex)
    log_notice = pyqtSignal(str)
    capture_finished = pyqtSignal()

    def __init__(
        self,
        *,
        driver: str,
        samplerate: str,
        channels: str,
        target_addr: Optional[int],
        target_ep: Optional[int],
        reconnect: bool,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.driver = driver
        self.samplerate = samplerate
        self.channels = channels
        self.target_addr = target_addr
        self.target_ep = target_ep
        self.reconnect = reconnect

        self._stop_event = threading.Event()
        self._proc_lock = threading.Lock()
        self._proc: Optional[subprocess.Popen[str]] = None
        self._last_stderr = ""

    def stop(self) -> None:
        """Request immediate shutdown of the capture loop and subprocess."""
        self._stop_event.set()
        with self._proc_lock:
            proc = self._proc
        if proc is not None:
            terminate_proc(proc)

    def _drain_stderr(self, stream) -> None:
        try:
            for line in stream:
                stripped = line.strip()
                if stripped:
                    self._last_stderr = stripped
        except (ValueError, OSError):
            pass

    def run(self) -> None:
        if not shutil.which("sigrok-cli"):
            self.status_changed.emit("Error: sigrok-cli not found", "#f85149")
            self.log_notice.emit(
                "[ERROR] 'sigrok-cli' was not found on PATH. Run ./setup.sh to install dependencies."
            )
            self.capture_finished.emit()
            return

        cmd_args = SimpleNamespace(
            driver=self.driver,
            samplerate=self.samplerate,
            channels=self.channels,
        )
        cmd = build_sigrok_cmd(cmd_args)

        std_decoder = HidStreamDecoder(
            show_raw=False,
            target_addr=self.target_addr,
            target_ep=self.target_ep,
            backspace_rewrite=True,
        )
        raw_decoder = HidStreamDecoder(
            show_raw=True,
            target_addr=self.target_addr,
            target_ep=self.target_ep,
        )

        last_key = "—"
        last_ep = "—"
        last_caps = False

        while not self._stop_event.is_set():
            self._last_stderr = ""
            self.status_changed.emit(
                f"Capturing ({self.samplerate} on {self.channels})",
                "#3fb950",
            )

            proc: Optional[subprocess.Popen[str]] = None
            stderr_thread: Optional[threading.Thread] = None
            try:
                proc = subprocess.Popen(
                    cmd,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    bufsize=1,
                    start_new_session=True,
                )
                with self._proc_lock:
                    if self._stop_event.is_set():
                        terminate_proc(proc)
                        break
                    self._proc = proc

                if proc.stderr is not None:
                    stderr_thread = threading.Thread(
                        target=self._drain_stderr,
                        args=(proc.stderr,),
                        daemon=True,
                    )
                    stderr_thread.start()

                assert proc.stdout is not None
                for line in proc.stdout:
                    if self._stop_event.is_set():
                        break
                    decoded = std_decoder.feed_line(line)
                    raw_out = raw_decoder.feed_line(line)
                    if decoded is None and raw_out is None:
                        continue

                    ts = format_timestamp()
                    if raw_out is not None:
                        last_key = extract_last_label(raw_out)
                        if " | Raw:" in raw_out:
                            last_ep = raw_out.split(" | Raw:", 1)[0].strip()

                    event = CapturedEvent(
                        timestamp=ts,
                        decoded_raw=decoded or "",
                        raw_line=(raw_out or "").rstrip("\n"),
                        endpoint=last_ep,
                        last_key=last_key,
                    )
                    self.event_captured.emit(event)

                    caps_now = any(
                        state.caps_lock for state in std_decoder._endpoints.values()
                    )
                    if caps_now != last_caps:
                        last_caps = caps_now
                        self.caps_changed.emit(caps_now)
            except OSError as exc:
                self.status_changed.emit(f"Error: {exc}", "#f85149")
                self.log_notice.emit(f"[ERROR] Failed to launch sigrok-cli: {exc}")
                break
            finally:
                with self._proc_lock:
                    if proc is not None and self._proc is proc:
                        self._proc = None
                if proc is not None:
                    terminate_proc(proc)
                    if proc.stderr is not None:
                        try:
                            proc.stderr.close()
                        except OSError:
                            pass
                if stderr_thread is not None:
                    stderr_thread.join(timeout=0.5)

            if self._stop_event.is_set():
                break

            rc = proc.returncode if proc is not None and proc.returncode is not None else 0
            detail = f" — {self._last_stderr}" if self._last_stderr else ""

            if self.reconnect:
                delay = 0.5 if rc == 0 else 1.0
                self.status_changed.emit(
                    f"Reconnecting in {delay:.1f}s (exit {rc})",
                    "#d29922",
                )
                self.log_notice.emit(
                    f"[INFO] sigrok-cli stopped (exit code {rc}){detail}; reconnecting in {delay:.1f}s..."
                )
                std_decoder.reset_packet_state()
                raw_decoder.reset_packet_state()
                if self._stop_event.wait(delay):
                    break
                continue

            if rc != 0:
                self.status_changed.emit(f"Stopped (exit code {rc})", "#f85149")
                self.log_notice.emit(f"[ERROR] sigrok-cli exited with status {rc}{detail}")
            else:
                self.status_changed.emit("Stream ended (exit code 0)", "#d29922")
                self.log_notice.emit(
                    f"[INFO] sigrok-cli stream ended unexpectedly (exit code 0){detail}."
                )
            break

        if self._stop_event.is_set():
            self.status_changed.emit("Stopped", "#8b95a7")
        self.capture_finished.emit()


class HidMonitorWindow(QMainWindow):
    """Main window for the USB HID keyboard monitor."""

    def __init__(
        self,
        initial_args: Optional[argparse.Namespace] = None,
        *,
        auto_scan: bool = False,
    ) -> None:
        super().__init__()
        self.setWindowTitle("Hardware Keylogger — USB HID Monitor")
        self.resize(1020, 680)

        self._worker: Optional[CaptureWorker] = None
        self._scan_worker: Optional[ScanWorker] = None
        self._driver = initial_args.driver if initial_args else "fx2lafw"
        self._events: list[CapturedEvent] = []
        self._report_count = 0
        self._event_log_count = 0

        self._build_ui(initial_args)
        self._wire_signals()

        if auto_scan:
            QTimer.singleShot(150, self.scan_devices)

    def _build_ui(self, initial_args: Optional[argparse.Namespace]) -> None:
        central = QWidget()
        root = QVBoxLayout(central)
        root.setContentsMargins(14, 14, 14, 12)
        root.setSpacing(10)

        # --- Top controls bar ---
        controls = QHBoxLayout()
        controls.setSpacing(8)

        controls.addWidget(QLabel("Rate:"))
        self.samplerate_combo = QComboBox()
        self.samplerate_combo.setEditable(True)
        self.samplerate_combo.addItems(["6m", "8m", "12m", "16m", "24m"])
        self.samplerate_combo.setCurrentText(
            initial_args.samplerate if initial_args else "6m"
        )
        self.samplerate_combo.setFixedWidth(78)
        controls.addWidget(self.samplerate_combo)

        controls.addWidget(QLabel("Channels:"))
        self.channels_edit = QLineEdit(
            initial_args.channels if initial_args else "D0=DP,D1=DM"
        )
        self.channels_edit.setFixedWidth(120)
        controls.addWidget(self.channels_edit)

        controls.addWidget(QLabel("Addr:"))
        self.addr_edit = QLineEdit(
            str(initial_args.addr) if initial_args and initial_args.addr is not None else ""
        )
        self.addr_edit.setPlaceholderText("Any")
        self.addr_edit.setFixedWidth(56)
        controls.addWidget(self.addr_edit)

        controls.addWidget(QLabel("EP:"))
        self.ep_edit = QLineEdit(
            str(initial_args.ep) if initial_args and initial_args.ep is not None else ""
        )
        self.ep_edit.setPlaceholderText("Any")
        self.ep_edit.setFixedWidth(52)
        controls.addWidget(self.ep_edit)

        self.reconnect_cb = QCheckBox("Auto-reconnect")
        self.reconnect_cb.setChecked(True)
        controls.addWidget(self.reconnect_cb)

        controls.addStretch(1)

        self.scan_btn = QPushButton("Scan")
        controls.addWidget(self.scan_btn)

        self.start_btn = QPushButton("Start Capture")
        self.start_btn.setObjectName("startBtn")
        self.start_btn.setMinimumWidth(124)
        controls.addWidget(self.start_btn)

        self.clear_btn = QPushButton("Clear")
        controls.addWidget(self.clear_btn)

        self.copy_btn = QPushButton("Copy")
        controls.addWidget(self.copy_btn)

        self.save_btn = QPushButton("Save...")
        controls.addWidget(self.save_btn)

        root.addLayout(controls)

        # --- Status & badges row ---
        status_row = QHBoxLayout()
        status_row.setSpacing(8)

        self.status_dot = QLabel("●")
        self.status_dot.setStyleSheet("color: #8b95a7; font-size: 13px;")
        status_row.addWidget(self.status_dot)

        self.status_label = QLabel("Idle")
        self.status_label.setStyleSheet("color: #c7d0df; font-weight: 500;")
        status_row.addWidget(self.status_label)

        status_row.addStretch(1)

        self.endpoint_badge = QLabel("EP: —")
        self.endpoint_badge.setObjectName("badge")
        status_row.addWidget(self.endpoint_badge)

        self.reports_badge = QLabel("Reports: 0")
        self.reports_badge.setObjectName("badge")
        status_row.addWidget(self.reports_badge)

        self.last_key_badge = QLabel("Last: —")
        self.last_key_badge.setObjectName("badge")
        status_row.addWidget(self.last_key_badge)

        self.caps_badge = QLabel("CapsLock: OFF")
        self.caps_badge.setObjectName("badge")
        status_row.addWidget(self.caps_badge)

        root.addLayout(status_row)

        # --- Main splitter (Decoded Output + Tabbed Raw/Events panel) ---
        splitter = QSplitter(Qt.Orientation.Vertical)

        decoded_container = QWidget()
        decoded_layout = QVBoxLayout(decoded_container)
        decoded_layout.setContentsMargins(0, 0, 0, 0)
        decoded_layout.setSpacing(4)

        decoded_header = QHBoxLayout()
        decoded_header.setSpacing(12)
        decoded_title = QLabel("DECODED OUTPUT")
        decoded_title.setObjectName("sectionTitle")
        decoded_header.addWidget(decoded_title)
        decoded_header.addStretch(1)

        self.apply_backspace_cb = QCheckBox("Apply Backspace")
        self.apply_backspace_cb.setChecked(False)
        decoded_header.addWidget(self.apply_backspace_cb)

        self.show_special_cb = QCheckBox("Show Special Keys")
        self.show_special_cb.setChecked(True)
        decoded_header.addWidget(self.show_special_cb)

        self.hide_caps_cb = QCheckBox("Hide [CapsLock]")
        self.hide_caps_cb.setChecked(False)
        decoded_header.addWidget(self.hide_caps_cb)

        self.show_raw_cb = QCheckBox("Show Inspector")
        self.show_raw_cb.setChecked(True)
        decoded_header.addWidget(self.show_raw_cb)

        decoded_layout.addLayout(decoded_header)

        self.decoded_edit = QPlainTextEdit()
        self.decoded_edit.setObjectName("decodedView")
        self.decoded_edit.setReadOnly(True)
        self.decoded_edit.setPlaceholderText("Press 'Start Capture' to monitor USB HID keystrokes...")
        decoded_font = QFont("JetBrains Mono")
        decoded_font.setStyleHint(QFont.StyleHint.Monospace)
        decoded_font.setPointSize(14)
        self.decoded_edit.setFont(decoded_font)
        self._highlighter = SpecialTokenHighlighter(self.decoded_edit.document())
        decoded_layout.addWidget(self.decoded_edit)

        splitter.addWidget(decoded_container)

        self.inspector_tabs = QTabWidget()

        self.raw_edit = QPlainTextEdit()
        self.raw_edit.setObjectName("rawView")
        self.raw_edit.setReadOnly(True)
        self.raw_edit.setMaximumBlockCount(1000)
        raw_font = QFont("JetBrains Mono")
        raw_font.setStyleHint(QFont.StyleHint.Monospace)
        raw_font.setPointSize(10)
        self.raw_edit.setFont(raw_font)
        self.inspector_tabs.addTab(self.raw_edit, "Raw HID Reports")

        self.events_edit = QPlainTextEdit()
        self.events_edit.setObjectName("eventsView")
        self.events_edit.setReadOnly(True)
        self.events_edit.setMaximumBlockCount(500)
        self.events_edit.setFont(raw_font)
        self.inspector_tabs.addTab(self.events_edit, "Events")

        splitter.addWidget(self.inspector_tabs)
        splitter.setSizes([430, 190])

        root.addWidget(splitter, 1)
        self.setCentralWidget(central)

    def _wire_signals(self) -> None:
        self.scan_btn.clicked.connect(self.scan_devices)
        self.start_btn.clicked.connect(self.toggle_capture)
        self.clear_btn.clicked.connect(self.clear_output)
        self.copy_btn.clicked.connect(self.copy_output)
        self.save_btn.clicked.connect(self.save_output)
        self.show_raw_cb.toggled.connect(self.inspector_tabs.setVisible)
        self.apply_backspace_cb.toggled.connect(self._rerender_decoded)
        self.show_special_cb.toggled.connect(self._on_show_special_toggled)
        self.hide_caps_cb.toggled.connect(self._rerender_decoded)

    def _on_show_special_toggled(self, checked: bool) -> None:
        self.hide_caps_cb.setEnabled(checked)
        self._rerender_decoded()

    def _is_at_bottom(self, edit: QPlainTextEdit) -> bool:
        sb = edit.verticalScrollBar()
        return sb.value() >= sb.maximum() - 4

    def _scroll_to_bottom(self, edit: QPlainTextEdit) -> None:
        sb = edit.verticalScrollBar()
        sb.setValue(sb.maximum())

    def _set_controls_enabled(self, enabled: bool) -> None:
        self.samplerate_combo.setEnabled(enabled)
        self.channels_edit.setEnabled(enabled)
        self.addr_edit.setEnabled(enabled)
        self.ep_edit.setEnabled(enabled)
        self.reconnect_cb.setEnabled(enabled)
        self.scan_btn.setEnabled(enabled)

    def scan_devices(self) -> None:
        if self._worker is not None and self._worker.isRunning():
            return
        if self._scan_worker is not None and self._scan_worker.isRunning():
            return
        self.scan_btn.setEnabled(False)
        self.set_status(f"Scanning ({self._driver})...", "#7aa2f7")
        self._scan_worker = ScanWorker(self._driver, parent=self)
        self._scan_worker.scan_finished.connect(self._on_scan_finished)
        self._scan_worker.start()

    def _on_scan_finished(self, devices: list[str], message: str, ok: bool) -> None:
        self._scan_worker = None
        if self._worker is None:
            self.scan_btn.setEnabled(True)
        if not ok:
            self.set_status(message, "#f85149")
            self.append_event_log(f"[ERROR] {message}")
        elif not devices:
            self.set_status(message, "#d29922")
            self.append_event_log(f"[INFO] {message}")
        else:
            self.set_status(devices[0], "#3fb950")
            self.append_event_log(f"[INFO] {message} {'; '.join(devices)}")

    def toggle_capture(self) -> None:
        if self._worker is not None and self._worker.isRunning():
            self.stop_capture()
        else:
            self.start_capture()

    def start_capture(self) -> None:
        try:
            target_addr = parse_optional_int(self.addr_edit.text(), "Address")
            target_ep = parse_optional_int(self.ep_edit.text(), "Endpoint")
        except ValueError as exc:
            QMessageBox.warning(self, "Invalid Filter", str(exc))
            return

        samplerate = self.samplerate_combo.currentText().strip() or "6m"
        channels = self.channels_edit.text().strip() or "D0=DP,D1=DM"

        self._worker = CaptureWorker(
            driver=self._driver,
            samplerate=samplerate,
            channels=channels,
            target_addr=target_addr,
            target_ep=target_ep,
            reconnect=self.reconnect_cb.isChecked(),
            parent=self,
        )
        self._worker.event_captured.connect(self.handle_captured_event)
        self._worker.caps_changed.connect(self.set_caps_lock)
        self._worker.status_changed.connect(self.set_status)
        self._worker.log_notice.connect(self.append_event_log)
        self._worker.capture_finished.connect(self._on_capture_finished)

        self._set_controls_enabled(False)
        self.start_btn.setText("Stop Capture")
        self.start_btn.setObjectName("stopBtn")
        self.start_btn.style().unpolish(self.start_btn)
        self.start_btn.style().polish(self.start_btn)
        self.append_event_log(
            f"[INFO] Starting capture (driver={self._driver}, samplerate={samplerate}, channels={channels})"
        )
        self._worker.start()

    def stop_capture(self) -> None:
        if self._worker is None:
            return
        self.start_btn.setEnabled(False)
        self.set_status("Stopping...", "#d29922")
        self._worker.stop()

    def _on_capture_finished(self) -> None:
        self._worker = None
        self._set_controls_enabled(True)
        self.start_btn.setEnabled(True)
        self.start_btn.setText("Start Capture")
        self.start_btn.setObjectName("startBtn")
        self.start_btn.style().unpolish(self.start_btn)
        self.start_btn.style().polish(self.start_btn)

    def handle_captured_event(self, event: CapturedEvent) -> None:
        self._events.append(event)
        if event.decoded_raw:
            self.append_decoded(event.decoded_raw)
        if event.raw_line:
            self._report_count += 1
            self.append_raw(f"{event.timestamp} | {event.raw_line}\n")
            self.update_stats(self._report_count, event.last_key, event.endpoint)

    def append_decoded(self, text: str) -> None:
        if self.apply_backspace_cb.isChecked() and BACKSPACE_TOKEN in text:
            # Re-render so Backspace skips non-printing tokens like [F11]/[CapsLock]
            # instead of slicing characters off a bracketed token.
            self._rerender_decoded()
            return

        stick = self._is_at_bottom(self.decoded_edit)
        show_special = self.show_special_cb.isChecked()
        hide_caps = self.hide_caps_cb.isChecked()

        cursor = QTextCursor(self.decoded_edit.document())
        cursor.movePosition(QTextCursor.MoveOperation.End)
        parts = text.split(BACKSPACE_TOKEN)
        for index, part in enumerate(parts):
            filtered = filter_decoded_segment(
                part, show_special=show_special, hide_caps=hide_caps
            )
            if filtered:
                cursor.insertText(filtered)
            if index < len(parts) - 1 and show_special:
                cursor.insertText("[Backspace]")
        if stick:
            self._scroll_to_bottom(self.decoded_edit)

    def _rerender_decoded(self) -> None:
        stick = self._is_at_bottom(self.decoded_edit)
        sb = self.decoded_edit.verticalScrollBar()
        prev_scroll = sb.value()

        rendered = render_decoded_text(
            self._events,
            apply_backspace=self.apply_backspace_cb.isChecked(),
            show_special=self.show_special_cb.isChecked(),
            hide_caps=self.hide_caps_cb.isChecked(),
        )
        self.decoded_edit.setPlainText(rendered)
        if stick:
            self._scroll_to_bottom(self.decoded_edit)
        else:
            sb.setValue(min(prev_scroll, sb.maximum()))

    def append_raw(self, text: str) -> None:
        stick = self._is_at_bottom(self.raw_edit)
        cursor = QTextCursor(self.raw_edit.document())
        cursor.movePosition(QTextCursor.MoveOperation.End)
        cursor.insertText(text)
        if stick:
            self._scroll_to_bottom(self.raw_edit)

    def append_event_log(self, message: str) -> None:
        stick = self._is_at_bottom(self.events_edit)
        line = f"{format_timestamp()} | {message.rstrip()}\n"
        cursor = QTextCursor(self.events_edit.document())
        cursor.movePosition(QTextCursor.MoveOperation.End)
        cursor.insertText(line)
        self._event_log_count += 1
        self.inspector_tabs.setTabText(1, f"Events ({self._event_log_count})")
        if stick:
            self._scroll_to_bottom(self.events_edit)

    def set_caps_lock(self, enabled: bool) -> None:
        self.caps_badge.setText("CapsLock: ON" if enabled else "CapsLock: OFF")
        self.caps_badge.setObjectName("badgeActive" if enabled else "badge")
        self.caps_badge.style().unpolish(self.caps_badge)
        self.caps_badge.style().polish(self.caps_badge)

    def update_stats(self, report_count: int, last_key: str, endpoint_text: str) -> None:
        self.reports_badge.setText(f"Reports: {report_count}")
        self.last_key_badge.setText(f"Last: {last_key}")
        self.endpoint_badge.setText(endpoint_text if endpoint_text != "—" else "EP: —")

    def set_status(self, text: str, color_hex: str) -> None:
        self.status_label.setText(text)
        self.status_dot.setStyleSheet(f"color: {color_hex}; font-size: 13px;")

    def clear_output(self) -> None:
        self._events.clear()
        self._report_count = 0
        self._event_log_count = 0
        self.decoded_edit.clear()
        self.raw_edit.clear()
        self.events_edit.clear()
        self.inspector_tabs.setTabText(1, "Events")
        self.reports_badge.setText("Reports: 0")
        self.last_key_badge.setText("Last: —")
        self.endpoint_badge.setText("EP: —")
        self.set_caps_lock(False)

    def copy_output(self) -> None:
        text = self.decoded_edit.toPlainText()
        QApplication.clipboard().setText(text)
        self.copy_btn.setText("Copied")
        QTimer.singleShot(1200, lambda: self.copy_btn.setText("Copy"))

    def export_to_path(self, path: str) -> None:
        """Export the current session based on file extension (.csv, .jsonl, or .txt)."""
        lower = path.lower()
        if lower.endswith(".csv"):
            with open(path, "w", encoding="utf-8", newline="") as fh:
                writer = csv.writer(fh)
                writer.writerow(["timestamp", "endpoint", "last_key", "decoded", "raw"])
                for ev in self._events:
                    decoded_text = ev.decoded_raw.replace(BACKSPACE_TOKEN, "[Backspace]")
                    writer.writerow([ev.timestamp, ev.endpoint, ev.last_key, decoded_text, ev.raw_line])
        elif lower.endswith(".jsonl"):
            with open(path, "w", encoding="utf-8") as fh:
                for ev in self._events:
                    decoded_text = ev.decoded_raw.replace(BACKSPACE_TOKEN, "[Backspace]")
                    fh.write(
                        json.dumps(
                            {
                                "timestamp": ev.timestamp,
                                "endpoint": ev.endpoint,
                                "last_key": ev.last_key,
                                "decoded": decoded_text,
                                "raw": ev.raw_line,
                            }
                        )
                        + "\n"
                    )
        else:
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(self.decoded_edit.toPlainText())

    def save_output(self) -> None:
        path, selected_filter = QFileDialog.getSaveFileName(
            self,
            "Save Captured Output",
            "captured_keys.txt",
            "Text Files (*.txt);;CSV Log (*.csv);;JSON Lines (*.jsonl);;All Files (*)",
        )
        if not path:
            return
        if "." not in path.rsplit("/", 1)[-1]:
            if "CSV" in selected_filter:
                path += ".csv"
            elif "JSON" in selected_filter:
                path += ".jsonl"
            else:
                path += ".txt"
        try:
            self.export_to_path(path)
            self.append_event_log(f"[INFO] Saved session to {path}")
        except OSError as exc:
            QMessageBox.critical(self, "Save Failed", f"Could not save file:\n{exc}")

    def closeEvent(self, event) -> None:
        if self._worker is not None and self._worker.isRunning():
            self._worker.stop()
            self._worker.wait(2500)
        if self._scan_worker is not None and self._scan_worker.isRunning():
            self._scan_worker.wait(1000)
        super().closeEvent(event)


def parse_args(argv: Optional[list[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="PyQt6 GUI for sigrok USB HID decoding")
    parser.add_argument("--samplerate", type=str, default="6m", help="Initial sample rate (default: 6m)")
    parser.add_argument("--driver", type=str, default="fx2lafw", help="Sigrok driver (default: fx2lafw)")
    parser.add_argument("--channels", type=str, default="D0=DP,D1=DM", help="Channel mapping (default: D0=DP,D1=DM)")
    parser.add_argument("--addr", type=int, default=None, help="Initial USB address filter")
    parser.add_argument("--ep", type=int, default=None, help="Initial USB endpoint filter")
    return parser.parse_args(argv)


def main(argv: Optional[list[str]] = None) -> int:
    args = parse_args(argv)
    app = QApplication(sys.argv[:1])
    app.setStyleSheet(DARK_STYLESHEET)
    window = HidMonitorWindow(args, auto_scan=True)
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
