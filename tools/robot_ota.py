# /// script
# requires-python = ">=3.10"
# dependencies = ["esptool>=5,<6"]
# ///
"""Inspect and update the StackChan robot's OTA app slots and assets over USB with esptool.

  uv run tools/robot_ota.py inspect FILE...         decode saved otadata, partition tables or app images
  uv run tools/robot_ota.py status                   which slot boots and what each slot holds
  uv run tools/robot_ota.py flash IMAGE --label X    back up the running slot, write IMAGE there, read it back
  uv run tools/robot_ota.py assets IMAGE             back up and replace just the assets partition
  uv run tools/robot_ota.py log --seconds 60         print the serial log without resetting the robot

status, flash and assets stop the app in the ROM loader, then reset and wait for 'Activation done'.
"""

import argparse
import hashlib
import json
import os
import select
import struct
import sys
import tempfile
import termios
import time
import tty
import zlib
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKUPS = ROOT / ".device-backups"
PORT = "/dev/cu.usbmodem2101"
PARTITION_TABLE = 0x8000
ASSETS = (0xA00000, 0x400000)  # StackChan 1.6.2, firmware/partitions.csv
APP_DESC_MAGIC = 0xABCD5432
OTA_INVALID, OTA_ABORTED = 3, 4  # esp_ota_img_states_t entries the bootloader skips
APP_STARTED = (b"cpu_start", b"free sram", b"creating hal instance", b"xiaozhi board init", b"start xiaozhi")
BOOT_FAILED = (b"invalid magic number", b"invalid header", b"load partition table error", b"waiting for download")
BOOTED = b"Activation done"
APP_FAILED = (b"Guru Meditation", b"abort()")
POWER_CYCLE = ("Power-cycle the robot: unplug USB, hold the power button about 6 s until it is off, "
               "plug USB back in and turn it on.")


def partitions(table):
    """(type, subtype, offset, size) of each entry in a partition table blob."""
    found = []
    for off in range(0, len(table) - 31, 32):
        magic, kind, subtype, offset, size = struct.unpack_from("<HBBII", table, off)
        if magic != 0x50AA:  # the MD5 entry or erased flash ends the table
            break
        found.append((kind, subtype, offset, size))
    return found


def layout(table):
    """otadata offset and the (slot, offset, size) of each OTA app partition."""
    found = partitions(table)
    slots = sorted((sub - 0x10, off, size) for kind, sub, off, size in found if kind == 0 and 0x10 <= sub < 0x20)
    otadata = [off for kind, sub, off, _ in found if kind == 1 and sub == 0]
    if not slots or not otadata:
        raise SystemExit("Partition table has no OTA slots or otadata")
    return otadata[0], slots


def otadata_entries(blob):
    """(sequence, state) of each valid otadata sector."""
    entries = []
    for off in (0, 0x1000):
        seq, _label, state, crc = struct.unpack_from("<I20sII", blob, off)
        if seq != 0xFFFFFFFF and crc == zlib.crc32(struct.pack("<I", seq), 0xFFFFFFFF):
            entries.append((seq, state))
    return entries


def booted_slot(blob, count):
    """The slot the bootloader picks: the highest live sequence number, counted round the slots."""
    live = [seq for seq, state in otadata_entries(blob) if state not in (OTA_INVALID, OTA_ABORTED)]
    return (max(live) - 1) % count if live else None


def describe(image):
    if len(image) < 0x100 or image[0] != 0xE9:
        return "no app image"
    if struct.unpack_from("<I", image, 0x20)[0] != APP_DESC_MAGIC:
        return "app image without esp_app_desc_t"
    text = lambda off, size: image[off:off + size].split(b"\0")[0].decode(errors="replace")
    # esp_app_desc_t follows the 24-byte image header and the first 8-byte segment header.
    return (f"{text(0x50, 32)} {text(0x30, 32)}, built {text(0x80, 16)} {text(0x70, 16)}, "
            f"IDF {text(0x90, 32)}, ELF {image[0xb0:0xb8].hex()}")


def connect(port):
    from esptool.cmds import attach_flash, detect_chip, run_stub
    esp = run_stub(detect_chip(port, connect_mode="default-reset"))
    attach_flash(esp)
    return esp


def read(esp, offset, size):
    from esptool.cmds import read_flash
    return read_flash(esp, offset, size, flash_size="detect", no_progress=True)


def read_serial(port, seconds, sink, stop=()):
    """Copy serial output to sink until a stop marker or the timeout; return the marker seen.

    Opens the port without toggling DTR/RTS, which would reset the robot, and reopens it when the
    USB device re-enumerates across a reset.
    """
    end, tail, fd = time.time() + seconds, b"", None
    try:
        while time.time() < end:
            if fd is None:
                try:
                    fd = os.open(port, os.O_RDONLY | os.O_NOCTTY | os.O_NONBLOCK)
                except OSError:
                    time.sleep(0.2)
                    continue
                # A re-enumerated USB device may already have emitted the startup markers.
                tty.setraw(fd, when=termios.TCSANOW)
                attrs = termios.tcgetattr(fd)
                attrs[2] &= ~termios.HUPCL  # leave DTR alone on close
                termios.tcsetattr(fd, termios.TCSANOW, attrs)
            if not select.select([fd], [], [], 0.5)[0]:
                continue
            try:
                data = os.read(fd, 4096)
            except BlockingIOError:
                continue
            except OSError:
                data = b""
            if not data:
                os.close(fd)
                fd = None
                time.sleep(0.2)
                continue
            sink.write(data)
            sink.flush()
            tail = (tail + data)[-4096:]
            for marker in stop:
                if marker in tail:
                    return marker
    finally:
        if fd is not None:
            os.close(fd)
    return None


def boot_app(esp, port, seconds, log_path, attempts=10):
    """Reset from the ROM loader into the app and wait for 'Activation done'.

    GPIO45 is both the camera's pixel clock and the strap that selects the flash voltage, and the camera
    keeps running across resets. A reset can latch the wrong voltage; the bootloader then misreads intact
    flash ('invalid magic number', 'invalid header') and its own resets loop without recovering. A new
    watchdog reset samples the strap again: on 2026-12-09 the 2nd and later the 6th booted. Resetting the flash chip
    first follows the recovery that worked on 2026-12-07.
    """
    from esptool.cmds import detect_chip
    with open(log_path, "ab") as log:
        for attempt in range(1, attempts + 1):
            if esp is None:
                esp = detect_chip(port, connect_mode="default-reset")
            esp.run_spiflash_command(0x66)  # reset enable
            esp.run_spiflash_command(0x99)  # reset
            time.sleep(0.05)
            esp.watchdog_reset()
            esp._port.close()
            esp = None
            marker = read_serial(port, 15, log, (*APP_STARTED, *BOOT_FAILED))
            if marker in APP_STARTED:
                break
            if marker is None and not os.access(port, os.R_OK | os.W_OK):
                print(f"USB access lost after reset. Could not verify activation on {port}.")
                return False
            print(f"Reset {attempt}: the app did not start ({marker.decode() if marker else 'no boot log'})")
        else:
            print(f"The bootloader still fails after {attempts} resets. {POWER_CYCLE} Log: {log_path}")
            return False
        marker = read_serial(port, seconds, log, (BOOTED, *APP_FAILED))
    if marker == BOOTED:
        print(f"App is up: serial shows 'Activation done'. Log: {log_path}")
        return True
    if marker:
        print(f"The app crashed: serial shows '{marker.decode()}'. Log: {log_path}")
    else:
        print(f"No 'Activation done' within {seconds:.0f} s. Check {log_path} and the bridge.")
    return False


def read_slots(esp):
    table = read(esp, PARTITION_TABLE, 0xC00)
    otadata_at, slots = layout(table)
    otadata = read(esp, otadata_at, 0x2000)
    return table, otadata, slots, booted_slot(otadata, len(slots))


def cmd_inspect(args):
    for path in args.files:
        data = path.read_bytes()
        if data[:2] == b"\xaa\x50":
            otadata_at, slots = layout(data)
            print(f"{path}: partition table, otadata at {otadata_at:#x}, slots "
                  + ", ".join(f"ota_{n} {off:#x}+{size:#x}" for n, off, size in slots))
        elif data[:1] == b"\xe9":
            print(f"{path}: {describe(data)}")
        elif len(data) == 0x2000:
            print(f"{path}: otadata {otadata_entries(data)}, two slots boot ota_{booted_slot(data, 2)}")
        else:
            print(f"{path}: not recognized")


def cmd_status(args):
    esp = connect(args.port)
    try:
        _table, otadata, slots, running = read_slots(esp)
        print(f"otadata (sequence, state): {otadata_entries(otadata)}")
        for n, offset, _size in slots:
            mark = "  <- boots" if n == running else ""
            print(f"ota_{n} at {offset:#x}: {describe(read(esp, offset, 0x100))}{mark}")
    finally:
        log_path = Path(tempfile.gettempdir()) / f"robot-ota-{datetime.now():%Y%m%d-%H%M%S}.log"
        booted = boot_app(esp, args.port, args.wait, log_path)
    if not booted:
        raise SystemExit(1)


def asset_files(image):
    """Read the same mmap table as XiaoZhi's Assets. Backups can include unused trailing flash."""
    entry = struct.Struct("<32sIIHH")
    if not 12 <= len(image) <= ASSETS[1]:
        raise ValueError("Expected an assets image fitting the 4 MiB partition")
    count, checksum, length = struct.unpack_from("<III", image)
    payload = image[12:12 + length]
    if len(payload) != length or count * entry.size > length or (sum(payload) & 0xffff) != checksum:
        raise ValueError("Invalid assets header or checksum")
    files = {}
    for i in range(count):
        name, size, offset, _, _ = entry.unpack_from(payload, i * entry.size)
        name = name.rstrip(b"\0").decode()
        start = count * entry.size + offset
        if name in files or start + 2 + size > length or payload[start:start + 2] != b"ZZ":
            raise ValueError("Invalid assets table")
        files[name] = payload[start + 2:start + 2 + size]
    if not {"index.json", "icon_ai_agent.bin", "srmodels.bin"} <= files.keys():
        raise ValueError("Missing StackChan assets")
    index = json.loads(files["index.json"])
    if (not isinstance(index, dict) or index.get("version") != 1
            or index.get("srmodels") != "srmodels.bin" or not files["srmodels.bin"]):
        raise ValueError("Invalid StackChan speech assets")
    return files


def cmd_assets(args):
    from esptool.cmds import write_flash
    from verify_saga_image import verify

    image = args.image.read_bytes()
    target = asset_files(image)
    folder = BACKUPS / f"{datetime.now():%Y%m%d-%H%M%S}-assets"
    folder.mkdir(mode=0o700, parents=True)
    esp = connect(args.port)
    try:
        table, otadata, slots, running = read_slots(esp)
        # Check label, data/spiffs type, bounds and flags before touching shared flash.
        offset, size = ASSETS
        expected = struct.pack("<HBBII16sI", 0x50AA, 1, 0x82, offset, size, b"assets", 0)
        entries = [table[32*i:32*i+32] for i in range(len(partitions(table)))]
        if esp.CHIP_NAME != "ESP32-S3" or expected not in entries or running is None:
            raise SystemExit("Unrecognized StackChan partition layout or boot slot. Nothing written.")
        _, app_offset, app_size = slots[running]
        app = read(esp, app_offset, app_size)
        print(f"ota_{running} at {app_offset:#x}: {describe(app)}", flush=True)
        (folder / "partitions.bin").write_bytes(table)
        (folder / "otadata.bin").write_bytes(otadata)
        app_backup = folder / f"ota_{running}.bin"
        app_backup.write_bytes(app)
        if "multinet_model" in json.loads(target["index.json"]):
            if not describe(app).startswith("stack-chan 1.6.2,") or b"MultiNet speech gate enabled" not in app:
                raise SystemExit("Install the Saga app with the MultiNet speech gate first. Nothing written.")
            verify(app_backup)
            print("Verified Saga voice profile and MultiNet speech gate")
        backup = folder / "assets.bin"
        original = read(esp, offset, size)
        if len(original) != size:
            raise SystemExit("Incomplete assets backup. Nothing written.")
        backup.write_bytes(original)
        if backup.read_bytes() != original:
            raise SystemExit("Assets backup verification failed. Nothing written.")
        print(f"Previous assets saved to {backup}", flush=True)
        if len(image) != size:  # A full partition backup can also restore a damaged partition.
            asset_files(original)
        write_flash(esp, [(offset, image)])
        readback = read(esp, offset, len(image))
        (folder / "readback.bin").write_bytes(readback)
        if readback != image:
            raise SystemExit(f"Assets read-back failed. Restore {backup}.")
        print(f"Assets read-back matches {args.image} ({hashlib.sha256(image).hexdigest()})")
    finally:
        booted = boot_app(esp, args.port, args.wait, folder / "serial.log")
    if not booted:
        raise SystemExit(1)


def cmd_flash(args):
    # tools/ is on sys.path when this file runs as a script.
    from esptool.cmds import write_flash
    from verify_saga_image import verify

    image = args.image.read_bytes()
    digest = verify(args.image)  # raises ValueError for anything but a checked Saga build
    print(f"Verified {args.image}: {describe(image)}")
    folder = BACKUPS / f"{datetime.now():%Y%m%d-%H%M%S}-{args.label}"
    folder.mkdir(parents=True)
    (folder / "flashed.bin").write_bytes(image)

    esp = connect(args.port)
    try:
        table, otadata, slots, running = read_slots(esp)
        if running is None:
            raise SystemExit("otadata has no live entry, so the running slot is unknown. Nothing written.")
        _, offset, size = slots[running]
        if len(image) > size:
            raise SystemExit(f"Image is {len(image):#x} bytes, ota_{running} holds {size:#x}. Nothing written.")
        current = read(esp, offset, size)
        for name, blob in (("partitions.bin", table), ("otadata.bin", otadata), (f"ota_{running}.bin", current)):
            (folder / name).write_bytes(blob)
        print(f"ota_{running} at {offset:#x} ran {describe(current)}\nBacked up to {folder}")

        # Saga updates overwrite the running slot in place, leaving otadata and the other slot alone.
        write_flash(esp, [(offset, image)])
        readback = read(esp, offset, len(image))
        (folder / "readback.bin").write_bytes(readback)
        if readback != image:
            raise SystemExit(f"Read-back differs from {args.image}. The old slot is in {folder}/ota_{running}.bin.")
        print(f"Read-back of ota_{running} matches {args.image} ({digest})")
    finally:
        sums = "".join(f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}\n" for p in sorted(folder.glob("*.bin")))
        (folder / "SHA256SUMS").write_text(sums)
        booted = boot_app(esp, args.port, args.wait, folder / "serial.log")
    if not booted:
        raise SystemExit(1)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--port", default=PORT)
    sub = parser.add_subparsers(dest="command", required=True)
    inspect = sub.add_parser("inspect", help="decode saved flash dumps")
    inspect.add_argument("files", nargs="+", type=Path)
    status = sub.add_parser("status", help="read which slot boots and what each slot holds")
    status.add_argument("--wait", type=float, default=90, help="seconds to wait for 'Activation done'")
    flash = sub.add_parser("flash", help="write a verified image to the running slot")
    flash.add_argument("image", type=Path)
    flash.add_argument("--label", required=True, help="backup folder suffix, e.g. pre-bridge-retry")
    flash.add_argument("--wait", type=float, default=90, help="seconds to wait for 'Activation done'")
    assets = sub.add_parser("assets", help="back up and replace only the StackChan assets partition")
    assets.add_argument("image", type=Path)
    assets.add_argument("--wait", type=float, default=90, help="seconds to wait for 'Activation done'")
    log = sub.add_parser("log", help="print the serial log without resetting the robot")
    log.add_argument("--seconds", type=float, default=60)
    args = parser.parse_args()
    if args.command == "log":
        read_serial(args.port, args.seconds, sys.stdout.buffer)
    else:
        {"inspect": cmd_inspect, "status": cmd_status, "flash": cmd_flash, "assets": cmd_assets}[args.command](args)


if __name__ == "__main__":
    main()
