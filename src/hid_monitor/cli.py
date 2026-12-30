"""Command-line interface and sigrok-cli subprocess runner for hid_monitor."""

from __future__ import annotations

import argparse
import os
import shutil
import signal
import subprocess
import sys
import time
from typing import Optional

from hid_monitor.decoder import HidStreamDecoder, USB_PACKET_ANNOTATIONS, derive_dp_dm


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


def terminate_proc(proc: subprocess.Popen[str]) -> None:
    """Terminate a child process (and its session group on POSIX)."""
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


# Backwards-compatible alias for internal callers
_terminate_proc = terminate_proc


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
                    terminate_proc(proc)
                return 0
            finally:
                if proc is not None:
                    terminate_proc(proc)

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
