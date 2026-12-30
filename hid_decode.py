"""
USB HID Keyboard Protocol Decoder for Sigrok
============================================

Decodes USB HID boot-protocol keyboard packets emitted by `sigrok-cli` into
human-readable text in real time. Can launch `sigrok-cli` as a subprocess
(live capture mode) or read piped output from stdin.

Usage Examples:
---------------
1. Automatic Live Capture Mode:
   $ python3 hid_decode.py

2. Live Capture with Raw Hex Debug Output:
   $ python3 hid_decode.py --raw=true

3. Custom Sigrok Settings (optionally filter to one USB address/endpoint):
   $ python3 hid_decode.py --samplerate=12m --driver=fx2lafw --channels="D0=DP,D1=DM" --addr=37 --ep=1

4. Piped Input Mode:
   $ stdbuf -oL sigrok-cli ... | python3 hid_decode.py
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from typing import Dict, Optional, Set, Tuple

# -----------------------------------------------------------------------------
# USB HID Keycode Table (USB HID Usage Tables 1.12 - Page 0x07, US ANSI)
# -----------------------------------------------------------------------------
# Mapping format: keycode: (unshifted_label, shifted_label)
HID_KEYS: Dict[int, Tuple[str, str]] = {
    # Letters (0x04 - 0x1D)
    0x04: ("a", "A"), 0x05: ("b", "B"), 0x06: ("c", "C"), 0x07: ("d", "D"),
    0x08: ("e", "E"), 0x09: ("f", "F"), 0x0A: ("g", "G"), 0x0B: ("h", "H"),
    0x0C: ("i", "I"), 0x0D: ("j", "J"), 0x0E: ("k", "K"), 0x0F: ("l", "L"),
    0x10: ("m", "M"), 0x11: ("n", "N"), 0x12: ("o", "O"), 0x13: ("p", "P"),
    0x14: ("q", "Q"), 0x15: ("r", "R"), 0x16: ("s", "S"), 0x17: ("t", "T"),
    0x18: ("u", "U"), 0x19: ("v", "V"), 0x1A: ("w", "W"), 0x1B: ("x", "X"),
    0x1C: ("y", "Y"), 0x1D: ("z", "Z"),
    # Numbers & Shifted Symbols (0x1E - 0x27)
    0x1E: ("1", "!"), 0x1F: ("2", "@"), 0x20: ("3", "#"), 0x21: ("4", "$"),
    0x22: ("5", "%"), 0x23: ("6", "^"), 0x24: ("7", "&"), 0x25: ("8", "*"),
    0x26: ("9", "("), 0x27: ("0", ")"),
    # Control, Whitespace & Punctuation (0x28 - 0x39)
    0x28: ("<Enter>", "<Enter>"),
    0x29: ("<Escape>", "<Escape>"),
    0x2A: ("<Backspace>", "<Backspace>"),
    0x2B: ("<Tab>", "<Tab>"),
    0x2C: (" ", " "),
    0x2D: ("-", "_"),
    0x2E: ("=", "+"),
    0x2F: ("[", "{"),
    0x30: ("]", "}"),
    0x31: ("\\", "|"),
    0x32: ("#", "~"),  # Non-US # and ~
    0x33: (";", ":"),
    0x34: ("'", '"'),
    0x35: ("`", "~"),
    0x36: (",", "<"),
    0x37: (".", ">"),
    0x38: ("/", "?"),
    0x39: ("<CapsLock>", "<CapsLock>"),
    # Function Keys F1 - F12 (0x3A - 0x45)
    0x3A: ("<F1>", "<F1>"), 0x3B: ("<F2>", "<F2>"), 0x3C: ("<F3>", "<F3>"),
    0x3D: ("<F4>", "<F4>"), 0x3E: ("<F5>", "<F5>"), 0x3F: ("<F6>", "<F6>"),
    0x40: ("<F7>", "<F7>"), 0x41: ("<F8>", "<F8>"), 0x42: ("<F9>", "<F9>"),
    0x43: ("<F10>", "<F10>"), 0x44: ("<F11>", "<F11>"), 0x45: ("<F12>", "<F12>"),
    # Navigation & Editing (0x46 - 0x52)
    0x46: ("<PrintScreen>", "<PrintScreen>"),
    0x47: ("<ScrollLock>", "<ScrollLock>"),
    0x48: ("<Pause>", "<Pause>"),
    0x49: ("<Insert>", "<Insert>"),
    0x4A: ("<Home>", "<Home>"),
    0x4B: ("<PageUp>", "<PageUp>"),
    0x4C: ("<Delete>", "<Delete>"),
    0x4D: ("<End>", "<End>"),
    0x4E: ("<PageDown>", "<PageDown>"),
    0x4F: ("<Right>", "<Right>"),
    0x50: ("<Left>", "<Left>"),
    0x51: ("<Down>", "<Down>"),
    0x52: ("<Up>", "<Up>"),
    # Keypad / Numpad (0x53 - 0x63)
    0x53: ("<NumLock>", "<NumLock>"),
    0x54: ("/", "/"),
    0x55: ("*", "*"),
    0x56: ("-", "-"),
    0x57: ("+", "+"),
    0x58: ("<Enter>", "<Enter>"),
    0x59: ("1", "1"),
    0x5A: ("2", "2"),
    0x5B: ("3", "3"),
    0x5C: ("4", "4"),
    0x5D: ("5", "5"),
    0x5E: ("6", "6"),
    0x5F: ("7", "7"),
    0x60: ("8", "8"),
    0x61: ("9", "9"),
    0x62: ("0", "0"),
    0x63: (".", "."),
    # Additional Standard Keys (0x64 - 0x65)
    0x64: ("\\", "|"),  # Non-US \ and |
    0x65: ("<Menu>", "<Menu>"),
}

# Annotation rows emitted by sigrok's usb_packet decoder (cuts stdout noise
# compared to dumping every SYNC/PID/Databyte/CRC16 field line).
USB_PACKET_ANNOTATIONS = (
    "usb_packet=sync-err:crc16-err:"
    "packet-in:packet-out:packet-setup:packet-sof:packet-ping:"
    "packet-data0:packet-data1:packet-data2:packet-mdata:"
    "packet-ack:packet-nak:packet-stall:packet-nyet:packet-invalid"
)

# Regexes matching sigrok usb_packet annotations (and simplified piped logs)
_IN_TOKEN_RE = re.compile(r"(?:^|:\s*)IN\s+ADDR\s+(\d+)\s+EP\s+(\d+)\b")
_OTHER_TOKEN_RE = re.compile(r"(?:^|:\s*)(?:OUT|SETUP|SOF|PING)\b")
_HANDSHAKE_RE = re.compile(r"(?:^|:\s*)(?:ACK|NAK|STALL|NYET)\s*$")
_DATA_PACKET_RE = re.compile(
    r"\b(?:DATA[012]|MDATA)\s*[:\[]\s*((?:[0-9a-fA-F]{2}\s*)+)"
    r"|\bDATA\s*[:\[]\s*((?:[0-9a-fA-F]{2}\s*){2,})"
)

ZERO_REPORT: Tuple[int, ...] = (0, 0, 0, 0, 0, 0, 0, 0)
ERROR_ROLLOVER = 0x01
KEYCODE_CAPS_LOCK = 0x39

TokenKey = Tuple[int, int]  # (addr, ep)


@dataclass
class EndpointState:
    last_report: Tuple[int, ...] = ZERO_REPORT
    previous_keycodes: Set[int] = field(default_factory=set)
    caps_lock: bool = False


def parse_hex_bytes(hex_string: str) -> Optional[Tuple[int, ...]]:
    """Parse space-separated or contiguous hex bytes into a tuple of ints."""
    compact = re.sub(r"\s+", "", hex_string)
    if not compact or len(compact) % 2 != 0:
        return None
    try:
        return tuple(int(compact[i : i + 2], 16) for i in range(0, len(compact), 2))
    except ValueError:
        return None


def extract_modifiers(modifier_byte: int) -> Tuple[bool, list[str]]:
    """Return (is_shift, non_shift_mods) covering both left and right keys."""
    is_shift = bool(modifier_byte & 0x22)  # Left (0x02) or Right (0x20) Shift
    mods = []
    if modifier_byte & 0x11:  # Left (0x01) or Right (0x10) Ctrl
        mods.append("Ctrl")
    if modifier_byte & 0x44:  # Left (0x04) or Right (0x40) Alt
        mods.append("Alt")
    if modifier_byte & 0x88:  # Left (0x08) or Right (0x80) GUI
        mods.append("GUI")
    return is_shift, mods


def is_letter_keycode(code: int) -> bool:
    return 0x04 <= code <= 0x1D


def resolve_key_label(code: int, is_shift: bool, caps_lock: bool) -> str:
    if code not in HID_KEYS:
        return f"<Key: {hex(code)}>"
    unshifted, shifted = HID_KEYS[code]
    use_shifted = (is_shift ^ caps_lock) if is_letter_keycode(code) else is_shift
    return shifted if use_shifted else unshifted


def derive_dp_dm(channels: str) -> Tuple[str, str]:
    """Extract DP/DM signal names from a sigrok --channels mapping string."""
    labels = []
    for entry in channels.split(","):
        if "=" in entry:
            _, label = entry.split("=", 1)
            label = label.strip()
            if label:
                labels.append(label)
    if len(labels) >= 2:
        return labels[0], labels[1]
    return "DP", "DM"


class HidStreamDecoder:
    """Stateful decoder for sigrok usb_packet annotation lines."""

    def __init__(
        self,
        *,
        show_raw: bool = False,
        target_addr: Optional[int] = None,
        target_ep: Optional[int] = None,
        backspace_rewrite: bool = True,
        debug: bool = False,
    ) -> None:
        self.show_raw = show_raw
        self.target_addr = target_addr
        self.target_ep = target_ep
        self.backspace_rewrite = backspace_rewrite
        self.debug = debug

        self._saw_token_lines = False
        self._current_token: Optional[Tuple[str, Optional[int], Optional[int]]] = None
        self._saw_sync_error = False
        self._saw_crc16_error = False
        self._endpoints: Dict[Optional[TokenKey], EndpointState] = {}

    def _reset_packet_flags(self) -> None:
        self._current_token = None
        self._saw_sync_error = False
        self._saw_crc16_error = False

    def reset_packet_state(self) -> None:
        """Clear in-flight packet/error state when restarting sigrok-cli."""
        self._reset_packet_flags()

    def feed_line(self, raw_line: str) -> Optional[str]:
        """Process one input line; return decoded text to output, or None."""
        line = raw_line.strip()
        if not line:
            return None

        upper = line.upper()
        if "SYNC ERROR" in upper:
            self._saw_sync_error = True
            return None
        if "CRC16 ERROR" in upper:
            self._saw_crc16_error = True
            return None
        if "INVALID PACKET" in upper:
            self._reset_packet_flags()
            return None

        in_match = _IN_TOKEN_RE.search(line)
        if in_match:
            self._saw_token_lines = True
            self._current_token = ("IN", int(in_match.group(1)), int(in_match.group(2)))
            self._saw_sync_error = False
            self._saw_crc16_error = False
            return None

        if _OTHER_TOKEN_RE.search(line):
            self._saw_token_lines = True
            self._current_token = ("OTHER", None, None)
            self._saw_sync_error = False
            self._saw_crc16_error = False
            return None

        if _HANDSHAKE_RE.search(line):
            self._reset_packet_flags()
            return None

        data_match = _DATA_PACKET_RE.search(line)
        if not data_match:
            return None

        had_error = self._saw_sync_error or self._saw_crc16_error
        token = self._current_token
        self._reset_packet_flags()

        if had_error:
            if self.debug:
                return f"[DEBUG] Dropped corrupted packet: {line}\n"
            return None

        endpoint_key: Optional[TokenKey] = None
        if self._saw_token_lines:
            if token is None or token[0] != "IN":
                return None
            addr, ep = token[1], token[2]
            if self.target_addr is not None and addr != self.target_addr:
                return None
            if self.target_ep is not None and ep != self.target_ep:
                return None
            endpoint_key = (addr, ep)  # type: ignore[assignment]

        hex_payload = data_match.group(1) or data_match.group(2)
        report = parse_hex_bytes(hex_payload)
        if report is None or len(report) != 8:
            return None

        return self.decode_report(report, endpoint_key=endpoint_key)

    def decode_report(
        self,
        report: Tuple[int, ...],
        endpoint_key: Optional[TokenKey] = None,
    ) -> Optional[str]:
        """Decode a single 8-byte HID boot keyboard report."""
        if len(report) != 8:
            return None

        state = self._endpoints.setdefault(endpoint_key, EndpointState())

        # Skip ErrorRollOver reports without wiping previously held keys.
        if ERROR_ROLLOVER in report[2:8]:
            return None

        # Skip duplicate consecutive reports (case/whitespace independent).
        if report == state.last_report:
            return None
        state.last_report = report

        modifier_byte = report[0]
        is_shift, non_shift_mods = extract_modifiers(modifier_byte)

        active_keycodes = [code for code in report[2:8] if code >= 0x04]
        new_keycodes = [code for code in active_keycodes if code not in state.previous_keycodes]
        state.previous_keycodes = set(active_keycodes)

        # Toggle CapsLock on key-down edge only.
        if KEYCODE_CAPS_LOCK in new_keycodes:
            state.caps_lock = not state.caps_lock

        # Skip all-zero key-release reports.
        if not active_keycodes and modifier_byte == 0:
            return None

        if self.show_raw:
            return self._format_raw(report, endpoint_key, is_shift, non_shift_mods, active_keycodes, state.caps_lock)

        return self._format_standard(is_shift, non_shift_mods, new_keycodes, state.caps_lock)

    def _format_raw(
        self,
        report: Tuple[int, ...],
        endpoint_key: Optional[TokenKey],
        is_shift: bool,
        non_shift_mods: list[str],
        active_keycodes: list[int],
        caps_lock: bool,
    ) -> str:
        hex_str = " ".join(f"{b:02x}" for b in report)
        all_mods = list(non_shift_mods)
        if is_shift:
            all_mods.append("Shift")

        decoded_keys = [resolve_key_label(code, is_shift, caps_lock) for code in active_keycodes]
        mod_prefix = "+".join(all_mods) + "+" if all_mods else ""
        if decoded_keys:
            decoded_str = f"{mod_prefix}{' '.join(decoded_keys)}"
        else:
            decoded_str = "+".join(all_mods) if all_mods else "(No Key)"

        ep_prefix = f"ADDR {endpoint_key[0]} EP {endpoint_key[1]} | " if endpoint_key is not None else ""
        return f"{ep_prefix}Raw: [{hex_str}] --> Decoded: {decoded_str}\n"

    def _format_standard(
        self,
        is_shift: bool,
        non_shift_mods: list[str],
        new_keycodes: list[int],
        caps_lock: bool,
    ) -> Optional[str]:
        if not new_keycodes:
            return None

        out: list[str] = []
        for code in new_keycodes:
            label = resolve_key_label(code, is_shift, caps_lock)
            is_special = label.startswith("<") and label.endswith(">")

            if is_special:
                mods = list(non_shift_mods)
                if is_shift:
                    mods.append("Shift")
                name = label[1:-1]
                if not mods:
                    if label == "<Enter>":
                        out.append("\n")
                    elif label == "<Backspace>":
                        out.append("\b \b" if self.backspace_rewrite else "[Backspace]")
                    elif label == "<Tab>":
                        out.append("\t")
                    else:
                        out.append(f"[{name}]")
                else:
                    out.append(f"[{'+'.join(mods)}+{name}]")
            elif non_shift_mods:
                mods = list(non_shift_mods)
                if is_shift:
                    mods.append("Shift")
                key_name = "Space" if code == 0x2C else label
                out.append(f"[{'+'.join(mods)}+{key_name}]")
            else:
                out.append(label)

        return "".join(out) if out else None


def parse_args(argv: Optional[list[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Decode sigrok USB HID keyboard reports")
    parser.add_argument(
        "--raw",
        type=str,
        nargs="?",
        const="true",
        default="false",
        help="Display raw hex report along with decoded characters (e.g. --raw or --raw=true)",
    )
    parser.add_argument(
        "--samplerate",
        type=str,
        default="6m",
        help="Sigrok sample rate config (default: 6m; 8m-12m recommended for LS USB)",
    )
    parser.add_argument(
        "--driver",
        type=str,
        default="fx2lafw",
        help="Sigrok hardware driver (default: fx2lafw)",
    )
    parser.add_argument(
        "--channels",
        type=str,
        default="D0=DP,D1=DM",
        help="Sigrok channel mapping (default: D0=DP,D1=DM)",
    )
    parser.add_argument(
        "--addr",
        type=int,
        default=None,
        help="Only decode IN packets for this USB device address (optional)",
    )
    parser.add_argument(
        "--ep",
        type=int,
        default=None,
        help="Only decode IN packets for this USB endpoint number (optional)",
    )
    parser.add_argument(
        "--reconnect",
        action="store_true",
        help="Automatically restart sigrok-cli if the live capture stream stops unexpectedly",
    )
    args = parser.parse_args(argv)
    raw_value = args.raw.lower()
    if raw_value not in ("true", "1", "yes", "y", "false", "0", "no", "n"):
        parser.error(f"invalid value for --raw: {args.raw!r} (expected true/false)")
    args.show_raw = raw_value in ("true", "1", "yes", "y")
    return args


def build_sigrok_cmd(args: argparse.Namespace) -> list[str]:
    dp_label, dm_label = derive_dp_dm(args.channels)
    sigrok_cmd = [
        "sigrok-cli",
        "--driver", args.driver,
        "--continuous",
        "--config", f"samplerate={args.samplerate}",
        "--channels", args.channels,
        "--protocol-decoders", f"usb_signalling:dp={dp_label}:dm={dm_label},usb_packet",
        "--protocol-decoder-annotations", USB_PACKET_ANNOTATIONS,
    ]
    if shutil.which("stdbuf"):
        return ["stdbuf", "-oL", *sigrok_cmd]
    return sigrok_cmd


def _terminate_proc(proc: subprocess.Popen[str]) -> None:
    if proc.poll() is None:
        if hasattr(os, "killpg"):
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
        else:
            proc.terminate()
        try:
            proc.wait(timeout=1)
        except subprocess.TimeoutExpired:
            if hasattr(os, "killpg"):
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            else:
                proc.kill()
            proc.wait()
    if proc.stdout is not None:
        proc.stdout.close()


def main(argv: Optional[list[str]] = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(line_buffering=True)

    args = parse_args(argv)
    debug = os.environ.get("SIGROK_DEBUG", "0") == "1"

    decoder = HidStreamDecoder(
        show_raw=args.show_raw,
        target_addr=args.addr,
        target_ep=args.ep,
        backspace_rewrite=sys.stdout.isatty(),
        debug=debug,
    )

    last_char_newline = True
    wrote_any = False

    def emit(text: str) -> None:
        nonlocal last_char_newline, wrote_any
        sys.stdout.write(text)
        sys.stdout.flush()
        wrote_any = True
        last_char_newline = text.endswith("\n")

    def ensure_newline() -> None:
        nonlocal last_char_newline
        if wrote_any and not last_char_newline and sys.stdout.isatty():
            sys.stdout.write("\n")
            sys.stdout.flush()
            last_char_newline = True

    if not sys.stdin.isatty():
        print("Reading sigrok USB HID data from stdin...", flush=True)
        try:
            for line in sys.stdin:
                if debug and line.strip():
                    print(f"[DEBUG] {line.strip()}", flush=True)
                rendered = decoder.feed_line(line)
                if rendered is not None:
                    emit(rendered)
        except KeyboardInterrupt:
            ensure_newline()
            print("Stopping USB HID decoder...", flush=True)
        except BrokenPipeError:
            return 0
        return 0

    if not shutil.which("sigrok-cli"):
        print(
            "Error: 'sigrok-cli' was not found on PATH. Run ./setup.sh to install dependencies.",
            file=sys.stderr,
        )
        return 1

    cmd = build_sigrok_cmd(args)
    print("Launching sigrok-cli live capture continuous stream...", flush=True)
    print(f"Command: {' '.join(cmd)}\n", flush=True)

    stop_requested = False
    prev_sigint = signal.getsignal(signal.SIGINT)

    def _handle_sigint(signum: int, frame: object) -> None:
        nonlocal stop_requested
        stop_requested = True
        raise KeyboardInterrupt

    signal.signal(signal.SIGINT, _handle_sigint)
    try:
        while not stop_requested:
            # Isolate sigrok-cli in its own process group so Ctrl+C is handled
            # once by Python instead of racing with sigrok-cli exiting 0.
            proc: Optional[subprocess.Popen[str]] = None
            try:
                proc = subprocess.Popen(
                    cmd,
                    stdout=subprocess.PIPE,
                    text=True,
                    bufsize=1,
                    start_new_session=True,
                )
                assert proc.stdout is not None
                for line in proc.stdout:
                    if debug and line.strip():
                        print(f"[DEBUG] {line.strip()}", flush=True)
                    rendered = decoder.feed_line(line)
                    if rendered is not None:
                        emit(rendered)
            except KeyboardInterrupt:
                stop_requested = True
            except BrokenPipeError:
                if proc is not None:
                    _terminate_proc(proc)
                return 0
            finally:
                if proc is not None:
                    _terminate_proc(proc)

            if stop_requested:
                ensure_newline()
                print("Stopping USB HID decoder...", flush=True)
                return 0

            assert proc is not None
            rc = proc.returncode if proc.returncode is not None else 0
            ensure_newline()
            if args.reconnect:
                delay = 0.5 if rc == 0 else 1.0
                print(
                    f"sigrok-cli stopped (exit code {rc}); reconnecting in {delay:.1f}s...",
                    file=sys.stderr,
                    flush=True,
                )
                decoder.reset_packet_state()
                try:
                    time.sleep(delay)
                except KeyboardInterrupt:
                    print("Stopping USB HID decoder...", flush=True)
                    return 0
                continue

            if rc != 0:
                print(f"sigrok-cli exited with status {rc}", file=sys.stderr)
                return rc

            print(
                "sigrok-cli stream ended unexpectedly (exit code 0). "
                "Re-run with --reconnect to auto-restart.",
                file=sys.stderr,
            )
            return 0
    finally:
        signal.signal(signal.SIGINT, prev_sigint)

    ensure_newline()
    print("Stopping USB HID decoder...", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
