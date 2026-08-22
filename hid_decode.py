"""
USB HID Keyboard Protocol Decoder for Sigrok
============================================

This script decodes USB HID packet output from `sigrok-cli` into human-readable text in real time.
It can automatically launch `sigrok-cli` as an integrated background subprocess, or process piped input.

Usage Examples:
---------------
1. Automatic Live Capture Mode (Runs sigrok-cli automatically):
   $ python3 hid_decode.py

2. Live Capture with Raw Hex Debug Output:
   $ python3 hid_decode.py --raw=true

3. Custom Configuration Live Capture:
   $ python3 hid_decode.py --samplerate=12m --driver=fx2lafw --channels="D0=DP,D1=DM"

4. Piped Input Mode (Read from stdout pipe or log files):
   $ stdbuf -oL sigrok-cli ... | python3 hid_decode.py
"""

import sys
import os
import re
import argparse
import subprocess

# -----------------------------------------------------------------------------
# 1. Stream Buffering Configuration
# -----------------------------------------------------------------------------
sys.stdout.reconfigure(line_buffering=True)
sys.stdin.reconfigure(line_buffering=True)

# -----------------------------------------------------------------------------
# 2. Command Line Argument Parsing
# -----------------------------------------------------------------------------
parser = argparse.ArgumentParser(description="Decode sigrok USB HID keyboard reports")
parser.add_argument(
    "--raw",
    type=str,
    nargs="?",
    const="true",
    default="false",
    help="Display raw hex report along with decoded characters (e.g. --raw=true)",
)
parser.add_argument(
    "--samplerate",
    type=str,
    default="6m",
    help="Sigrok sample rate config (default: 6m)",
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

args, _ = parser.parse_known_args()
SHOW_RAW = args.raw.lower() in ("true", "1", "yes", "y")
DEBUG = os.environ.get("SIGROK_DEBUG", "0") == "1"

# -----------------------------------------------------------------------------
# 3. USB HID Keycode Table (USB HID Usage Tables 1.12 - Page 0x07)
# -----------------------------------------------------------------------------
# Mapping format: keycode: (unshifted_label, shifted_label)
HID_KEYS = {
    # Letters (0x04 - 0x1D)
    0x04: ('a', 'A'), 0x05: ('b', 'B'), 0x06: ('c', 'C'), 0x07: ('d', 'D'),
    0x08: ('e', 'E'), 0x09: ('f', 'F'), 0x0A: ('g', 'G'), 0x0B: ('h', 'H'),
    0x0C: ('i', 'I'), 0x0D: ('j', 'J'), 0x0E: ('k', 'K'), 0x0F: ('l', 'L'),
    0x10: ('m', 'M'), 0x11: ('n', 'N'), 0x12: ('o', 'O'), 0x13: ('p', 'P'),
    0x14: ('q', 'Q'), 0x15: ('r', 'R'), 0x16: ('s', 'S'), 0x17: ('t', 'T'),
    0x18: ('u', 'U'), 0x19: ('v', 'V'), 0x1A: ('w', 'W'), 0x1B: ('x', 'X'),
    0x1C: ('y', 'Y'), 0x1D: ('z', 'Z'),
    # Numbers & Shifted Symbols (0x1E - 0x27)
    0x1E: ('1', '!'), 0x1F: ('2', '@'), 0x20: ('3', '#'), 0x21: ('4', '$'),
    0x22: ('5', '%'), 0x23: ('6', '^'), 0x24: ('7', '&'), 0x25: ('8', '*'),
    0x26: ('9', '('), 0x27: ('0', ')'),
    # Navigation & Special Keys (0x28 - 0x39)
    0x28: ('<Enter>', '<Enter>'),
    0x29: ('<Escape>', '<Escape>'),
    0x2A: ('<Backspace>', '<Backspace>'),
    0x2B: ('<Tab>', '<Tab>'),
    0x2C: (' ', ' '),
    0x2D: ('-', '_'),
    0x2E: ('=', '+'),
    0x2F: ('[', '{'),
    0x30: (']', '}'),
    0x31: ('\\', '|'),
    0x33: (';', ':'),
    0x34: ('\'', '"'),
    0x35: ('`', '~'),
    0x36: (',', '<'),
    0x37: ('.', '>'),
    0x38: ('/', '?'),
    0x39: ('<CapsLock>', '<CapsLock>'),
    # Function Keys F1 - F12 (0x3A - 0x45)
    0x3A: ('<F1>', '<F1>'), 0x3B: ('<F2>', '<F2>'), 0x3C: ('<F3>', '<F3>'),
    0x3D: ('<F4>', '<F4>'), 0x3E: ('<F5>', '<F5>'), 0x3F: ('<F6>', '<F6>'),
    0x40: ('<F7>', '<F7>'), 0x41: ('<F8>', '<F8>'), 0x42: ('<F9>', '<F9>'),
    0x43: ('<F10>', '<F10>'), 0x44: ('<F11>', '<F11>'), 0x45: ('<F12>', '<F12>'),
    # Directional Arrows (0x4F - 0x52)
    0x4F: ('<Right>', '<Right>'), 0x50: ('<Left>', '<Left>'),
    0x51: ('<Down>', '<Down>'), 0x52: ('<Up>', '<Up>'),
}

# -----------------------------------------------------------------------------
# 4. Stream Source Setup & Decoder Initialization
# -----------------------------------------------------------------------------
proc = None

if not sys.stdin.isatty():
    # Piped input mode (e.g., cat file | python3 hid_decode.py or stdbuf sigrok-cli | python3 hid_decode.py)
    input_stream = sys.stdin
    print("Reading sigrok USB HID data from stdin...", flush=True)
else:
    # Live capture mode: automatically launch sigrok-cli subprocess
    cmd = [
        "stdbuf", "-oL",
        "sigrok-cli",
        "--driver", args.driver,
        "--continuous",
        "--config", f"samplerate={args.samplerate}",
        "--channels", args.channels,
        "--protocol-decoders", "usb_signalling:dp=DP:dm=DM,usb_packet",
        "--protocol-decoder-annotations", "usb_packet"
    ]
    print(f"Launching sigrok-cli live capture continuous stream...", flush=True)
    print(f"Command: {' '.join(cmd)}\n", flush=True)
    try:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            text=True,
            bufsize=1
        )
        input_stream = proc.stdout
    except FileNotFoundError:
        # Fallback if stdbuf is not found
        cmd_fallback = cmd[2:]
        proc = subprocess.Popen(
            cmd_fallback,
            stdout=subprocess.PIPE,
            text=True,
            bufsize=1
        )
        input_stream = proc.stdout

# Filter out continuous USB polling noise when no state change occurs
last_report = "00 00 00 00 00 00 00 00"

# Track previously active keycodes to isolate newly pressed keys (handles 6KRO rollover overlap)
previous_keycodes = set()

# -----------------------------------------------------------------------------
# 5. Main Packet Processing Loop
# -----------------------------------------------------------------------------
try:
    for line in input_stream:
        line = line.strip()

        if DEBUG and line:
            print(f"[DEBUG] {line}", flush=True)

        # Regex matches sigrok output lines containing "DATA0 [ ... ]", "DATA1 [ ... ]", or "DATA: ..."
        match = re.search(r'DATA[012]?\s*[:\[]\s*(([0-9a-fA-F]{2}\s*)+)', line, re.IGNORECASE)

        if match:
            hex_string = match.group(1).strip()
            bytes_list = hex_string.split()

            # Standard USB HID keyboard reports are 8 bytes long:
            # Byte 0: Modifier keys (Ctrl, Shift, Alt, GUI)
            # Byte 1: Reserved (OEM / Vendor specific)
            # Bytes 2-7: Active keycodes (up to 6 simultaneous keypresses)
            if len(bytes_list) == 8:
                # Skip duplicate consecutive reports to avoid flooding stdout with USB 1ms/10ms polling spam
                if hex_string == last_report:
                    continue
                last_report = hex_string

                # Extract modifier flags from Byte 0
                modifier_byte = int(bytes_list[0], 16)
                is_shift = bool((modifier_byte & 0x02) or (modifier_byte & 0x20))  # Left or Right Shift

                # Extract valid keycodes from Bytes 2-7
                # Note: Keycodes 0x01 (ErrorRollOver), 0x02 (POSTFail), 0x03 (ErrorUndefined) are skipped as noise
                active_keycodes = [int(b, 16) for b in bytes_list[2:8] if int(b, 16) >= 0x04]

                # Calculate newly pressed keycodes since the previous packet
                new_keycodes = [code for code in active_keycodes if code not in previous_keycodes]
                previous_keycodes = set(active_keycodes)

                # Skip key release reports (all zero reports)
                if not active_keycodes and modifier_byte == 0:
                    continue

                # Identify non-shift modifier keys pressed
                mods = []
                if modifier_byte & 0x01:
                    mods.append("Ctrl")
                if modifier_byte & 0x04:
                    mods.append("Alt")
                if modifier_byte & 0x08:
                    mods.append("GUI")

                # -----------------------------------------------------------------
                # Output Formatter
                # -----------------------------------------------------------------
                if SHOW_RAW:
                    # Raw Mode: Displays full 8-byte hex payload & all active report keycodes line-by-line
                    decoded_keys = []
                    for code in active_keycodes:
                        if code in HID_KEYS:
                            unshifted, shifted = HID_KEYS[code]
                            decoded_keys.append(shifted if is_shift else unshifted)
                        else:
                            decoded_keys.append(f"<Key: {hex(code)}>")
                    mod_prefix = "+".join(mods) + "+" if mods else ""
                    keys_str = " ".join(decoded_keys) if decoded_keys else "(No Key)"
                    print(f"Raw: [{hex_string}] --> Decoded: {mod_prefix}{keys_str}", flush=True)
                else:
                    # Standard Mode: Streams text inline continuously like a text editor
                    if not new_keycodes:
                        if not mods or active_keycodes:
                            # Skip duplicate release transitions or already-held modifier events
                            continue
                        mod_str = "+".join(mods)
                        sys.stdout.write(f"[{mod_str}]")
                    else:
                        mod_prefix = "+".join(mods) + "+" if mods else ""
                        for code in new_keycodes:
                            if code in HID_KEYS:
                                unshifted, shifted = HID_KEYS[code]
                                char = shifted if is_shift else unshifted

                                # Handle special characters and text editing control keys
                                if char == '<Enter>':
                                    sys.stdout.write('\n')
                                elif char == '<Backspace>':
                                    sys.stdout.write('\b \b')
                                elif char == '<Tab>':
                                    sys.stdout.write('\t')
                                elif char.startswith('<') and char.endswith('>'):
                                    sys.stdout.write(f"[{char[1:-1]}]")
                                else:
                                    if mod_prefix:
                                        sys.stdout.write(f"[{mod_prefix}{char}]")
                                    else:
                                        sys.stdout.write(char)
                            else:
                                sys.stdout.write(f"<Key: {hex(code)}>")

                    # Flush stdout immediately so terminal updates on each keypress
                    sys.stdout.flush()
except KeyboardInterrupt:
    print("\nStopping USB HID decoder...", flush=True)
finally:
    if proc:
        proc.terminate()
        try:
            proc.wait(timeout=1)
        except subprocess.TimeoutExpired:
            proc.kill()

