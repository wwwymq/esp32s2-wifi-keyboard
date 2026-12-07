"""repl_verify.py -- verify the deployed firmware over the CircuitPython REPL, then reset.

1. Ctrl-C into the REPL, read live state (AP address, HID device objects) from code.py's globals.
2. `microcontroller.reset()` so the board ends in a clean powered-on state (boot.py re-run).
3. Re-open the CDC port and read the window-title status line.
"""
import sys
import time

import serial
from serial.tools import list_ports

VID = 0x303A
ROM_PIDS = {0x0002, 0x1001}


def cp_ports():
    return [p for p in list_ports.comports() if p.vid == VID and p.pid not in ROM_PIDS]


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


def open_port(device, attempts=15):
    for i in range(attempts):
        try:
            return serial.Serial(device, 115200, timeout=0.3, write_timeout=2)
        except Exception as e:
            err = e
            time.sleep(1.0)
    print("could not open", device, ":", repr(err))
    return None


def main():
    ports = cp_ports()
    if not ports:
        print("NO_CIRCUITPY_PORT")
        return 2
    dev = ports[0].device
    s = open_port(dev)
    if s is None:
        return 3
    s.write(b"\x03")
    time.sleep(0.4)
    s.write(b"\x03\r\n")
    read_for(s, 1.0)
    # code.py globals are not visible in the REPL; import the modules directly instead
    s.write(b"import wifi, usb_hid\r\n")
    time.sleep(0.3)
    s.write(b"print('AP_IP:', wifi.radio.ipv4_address_ap)\r\n")
    s.write(b"print('HID:', [(d.usage_page, d.usage) for d in usb_hid.devices])\r\n")
    out = read_for(s, 2.0).decode("utf-8", "replace")
    print("--- REPL answers ---\n" + out[-900:])
    ok = ("192.168.4.1" in out) and ("(1, 6)" in out) and ("(1, 2)" in out)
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
    print("clean reset issued; waiting ...")
    time.sleep(4)
    s2 = open_port(dev, attempts=20)
    if s2 is None:
        return 6
    t = read_for(s2, 4).decode("utf-8", "replace")
    s2.close()
    print("--- status line after reset ---\n" + t[-300:])
    running = "code.py" in t
    print("AP verified before reset:", ok, "| code.py running after reset:", running)
    return 0 if (ok and running) else 1


if __name__ == "__main__":
    sys.exit(main())
