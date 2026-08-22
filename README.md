# Hardware Keylogger

A Python tool that decodes USB HID keyboard packets captured by a hardware logic analyzer using Sigrok. This project demonstrates real-time keylogging at the hardware level by analyzing USB protocol output from a logic analyzer and translating HID reports into human-readable text.

## Overview

This tool reads raw USB HID keyboard reports either by launching `sigrok-cli` itself (live capture mode) or by reading piped sigrok output. It decodes the HID report payloads and prints characters in real time to stdout.

## Requirements

### Hardware
- **USB Logic Analyzer**: Any 8-channel logic analyzer compatible with Sigrok (tested with cheap 24MHz 8CH clones)
- **Target Keyboard**: Any USB keyboard (tested with ZEBRONICS K20 Wired Keyboard)

### Software

#### Installation
Install the required tools on Ubuntu 26 (or any Debian-based Linux):

```bash
sudo apt install sigrok-cli
sudo apt install libsigrokdecode-dev sigrok-firmware-fx2lafw
```

**What these packages provide:**
- `sigrok-cli`: Command-line interface for capturing USB protocol data
- `libsigrokdecode-dev`: USB protocol decoding libraries
- `sigrok-firmware-fx2lafw`: Firmware for common FX2-based logic analyzers

## Usage

`hid_decode.py` supports two capture modes:

1) Automatic Live Capture Mode (recommended when running directly on a machine with the logic analyzer attached). The script will auto-launch `sigrok-cli` as a background subprocess and decode its output:

```bash
# Run the decoder which will automatically launch sigrok-cli
python3 hid_decode.py
```

You can customize sigrok options when running the script:

```bash
python3 hid_decode.py --driver=fx2lafw --samplerate=12m --channels="D0=DP,D1=DM"
```

2) Piped Input Mode (useful when you want to manually control sigrok-cli or replay logs). Pipe the sigrok-cli output into the decoder:

```bash
stdbuf -oL sigrok-cli --driver fx2lafw --continuous --config samplerate=6m \
    --channels "D0=DP,D1=DM" --protocol-decoders usb_signalling:dp=DP:dm=DM,usb_packet \
    --protocol-decoder-annotations usb_packet | python3 hid_decode.py
```

### Raw / Debug Mode

Show the raw 8-byte HID reports alongside decoded keys:

```bash
# When piping
stdbuf -oL sigrok-cli ... | python3 hid_decode.py --raw=true

# When running the script directly (it will launch sigrok-cli for you)
python3 hid_decode.py --raw=true
```

### Environment Debugging

Set the `SIGROK_DEBUG` environment variable to `1` to enable extra debug output from the Python decoder (prints every input line from sigrok):

```bash
SIGROK_DEBUG=1 python3 hid_decode.py
```

### Command Line Options

- `--raw [true|false]` : Display raw 8-byte HID reports with decoded key labels (default: `false`)
- `--samplerate` : Sigrok sample rate config (default: `6m`)
- `--driver` : Sigrok hardware driver (default: `fx2lafw`)
- `--channels` : Sigrok channel mapping (default: `D0=DP,D1=DM`)

## Output Examples

Standard Mode (human-readable text):

```
Listening for sigrok USB HID data...
Hello World
[Enter]
test123
```

Raw Mode (raw hex + decoded keys):

```
Listening for sigrok USB HID data...
Raw: [00 00 04 00 00 00 00 00] --> Decoded: a
Raw: [00 00 05 00 00 00 00 00] --> Decoded: b
Raw: [02 00 04 00 00 00 00 00] --> Decoded: Shift+A
Raw: [00 00 28 00 00 00 00 00] --> Decoded: <Enter>
```

## How It Works

### USB HID Keyboard Report Format

The tool decodes standard USB HID keyboard reports (8 bytes):

| Byte | Purpose | Details |
|------|---------|---------|
| 0 | Modifier Keys | Bit flags for Ctrl, Shift, Alt, GUI |
| 1 | Reserved | OEM/Vendor specific (unused) |
| 2-7 | Keycodes | Up to 6 simultaneous keypresses (6KRO rollover) |

### Decoding Process

1. **Capture**: `sigrok-cli` captures USB D+/D- signals from the logic analyzer
2. **Decode Protocol**: Sigrok decodes the USB packets and extracts HID payloads
3. **Parse HID**: `hid_decode.py` extracts modifier flags and keycodes
4. **Translate**: Keycodes are mapped to characters using the USB HID keycode table
5. **Output**: Characters are printed in real-time to stdout

### Special Key Handling

The decoder recognizes and displays:
- **Letters & Numbers**: Direct character output (A-Z, 0-9)
- **Symbols**: Shifted and unshifted variants (!@#$%^&*)
- **Function Keys**: F1-F12 displayed as `[F1]`, `[F2]`, etc.
- **Navigation**: Arrow keys displayed as `[Up]`, `[Down]`, etc.
- **Control Keys**:
  - `<Enter>` → newline
  - `<Backspace>` → backspace behavior
  - `<Tab>` → tab character
  - `[Shift+Key]` → shifted keys (when Shift modifier is present)

## Testing Environment

This tool has been tested with:
- **Logic Analyzer**: USB Logic Analyzer 24M 8CH (budget/non-original variant)
- **Operating System**: Ubuntu 26
- **Target Keyboard**: ZEBRONICS K20 Wired Keyboard

I use the following board to capture keyboard strokes while it's connected to a computer, keyboard needs to be initialised by connecting it to a computer prior to capturing any data from it.

<img width="400" height="366" alt="image" src="https://github.com/user-attachments/assets/cbee6c18-0b8a-44a8-ba26-66e7d7c74c9b" />

## Technical Notes

- The tool filters USB polling noise by skipping duplicate consecutive reports
- Handles USB 6-key rollover (6KRO) by tracking newly pressed keys per packet
- Uses line-buffering to ensure real-time output without buffering delays
- Supports both `sigrok-cli` output formats (DATA0, DATA1, and DATA: prefixes)

## Troubleshooting

**No output?**
- Verify the logic analyzer is properly connected to USB D+/D- lines
- Check that `sigrok-cli` is detecting the analyzer: `sigrok-cli --driver fx2lafw --scan`
- Ensure the keyboard is actively typing while the capture is running

**Garbled characters?**
- Run in debug/raw mode (`--raw=true`) to inspect the raw HID reports
- Verify the keyboard is a standard USB HID device
- Check that D+ and D- channels are correctly identified

**Sigrok installation issues?**
- Use Ubuntu 26 or a Debian-based distribution
- Install firmware explicitly: `sudo apt install sigrok-firmware-fx2lafw`
- Run `sudo udevadm control --reload` after installing if device isn't detected

## Disclaimer

This tool is for educational and authorized security testing purposes only. Unauthorized interception of keyboard input is illegal in most jurisdictions.
