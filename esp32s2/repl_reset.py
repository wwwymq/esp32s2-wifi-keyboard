"""repl_reset.py -- hard-reset the CircuitPython board over its CDC REPL and capture boot output.

Reads nothing sensitive; only sends Ctrl-C (enter REPL) and `microcontroller.reset()`.
"""
import sys
import time

import serial
from serial.tools import list_ports

VID = 0x303A
ROM_PIDS = {0x0002, 0x1001}


def cp_ports():
    out = []
    for p in list_ports.comports():
        if p.vid == VID and p.pid not in ROM_PIDS:
            out.append(p)
    return out


def read_for(s, seconds):
    end = time.time() + seconds
    buf = b""
    while time.time() < end:
        try:
            chunk = s.read(4096)
        except Exception:
            break
        if chunk:
            buf += chunk
    return buf


def main():
    ports = cp_ports()
    if not ports:
        print("NO_CIRCUITPY_PORT")
        return 2
    port = ports[0]
    print("port:", port.device, "pid=0x%04x" % port.pid, "sn=", port.serial_number)
    try:
        s = serial.Serial(port.device, 115200, timeout=0.3, write_timeout=2)
    except Exception as e:
        print("OPEN_FAILED:", repr(e))
        return 3
    s.write(b"\x03")
    time.sleep(0.4)
    s.write(b"\x03\r\n")
    out = read_for(s, 1.2)
    txt = out.decode("utf-8", "replace")
    print("--- REPL probe ---\n" + txt[-500:])
    if ">>>" not in txt:
        print("NO_REPL_PROMPT")
        s.close()
        return 4
    s.write(b"import microcontroller; microcontroller.reset()\r\n")
    time.sleep(0.5)
    try:
        s.read(4096)
    except Exception:
        pass
    try:
        s.close()
    except Exception:
        pass
    print("reset issued; waiting for re-enumeration ...")

    # Wait for the board to come back, then open the CDC port immediately to catch boot prints
    new_port = None
    deadline = time.time() + 45
    seen = None
    while time.time() < deadline:
        ps = cp_ports()
        if ps and ps[0].device != seen:
            new_port = ps[0]
            break
        time.sleep(0.2)
    if new_port is None:
        print("DID_NOT_REAPPEAR")
        return 5
    print("back on", new_port.device, "pid=0x%04x" % new_port.pid, "sn=", new_port.serial_number)
    try:
        s = serial.Serial(new_port.device, 115200, timeout=0.3, write_timeout=2)
    except Exception as e:
        print("OPEN_AFTER_RESET_FAILED:", repr(e))
        return 6
    boot = read_for(s, 10)
    s.close()
    txt = boot.decode("utf-8", "replace")
    print("--- boot output ---\n" + txt[-2500:])
    for key in ("starting AP", "AP IP:", "HTTP ready"):
        print("check %-12s : %s" % (key, "OK" if key in txt else "NOT SEEN"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
