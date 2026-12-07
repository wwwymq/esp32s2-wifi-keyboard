"""One-shot on-device check over the CircuitPython REPL.

1. Ctrl-C, gc, exec code.py in the REPL (startup output proves AP + socket come up).
2. Interrupt the server; swap `kbd` for a recorder; exercise hold_keys() / tap() /
   stale-release and print the raw HID reports the board would emit.
3. Serve "GET /" through a fake socket; the page must be complete with the new layout.
4. reset(); interrupt once more and read the traceback to prove code.py came back; reset.
"""
import sys
import time

import serial
from serial.tools import list_ports

VID = 0x303A
ROM_PIDS = {0x0002, 0x1001}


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


def open_port(device, attempts=25):
    err = None
    for _ in range(attempts):
        try:
            return serial.Serial(device, 115200, timeout=0.3, write_timeout=2)
        except Exception as e:
            err = e
            time.sleep(1.0)
    print("could not open", device, ":", repr(err))
    return None


def into_repl(s):
    s.write(b"\x03")
    time.sleep(0.5)
    s.write(b"\x03\r\n")
    time.sleep(0.5)
    return read_for(s, 1.5).decode("utf-8", "replace")


def reset(s):
    s.write(b"import microcontroller; microcontroller.reset()\r\n")
    time.sleep(0.6)
    try:
        s.close()
    except Exception:
        pass


def main():
    ports = [p for p in list_ports.comports() if p.vid == VID and p.pid not in ROM_PIDS]
    if not ports:
        print("NO_CIRCUITPY_PORT")
        return 2
    dev = ports[0].device
    s = open_port(dev)
    if s is None:
        return 3
    into_repl(s)

    # collect the stale listening socket of the interrupted code.py, then run the server here
    s.write(b"import gc; gc.collect()\r\n")
    time.sleep(0.5)
    s.write(b"exec(open('code.py').read())\r\n")
    out = read_for(s, 8.0).decode("utf-8", "replace")
    print("--- code.py startup (executed in REPL) ---\n" + out[-600:])
    up = ("starting AP" in out) and ("192.168.4.1" in out) and ("HTTP ready" in out)

    into_repl(s)

    # recorder standing in for the HID keyboard (single line: the REPL hates multi-line defs)
    s.write(b"rec = []; kbd = type('K', (), {'send_report': lambda s, r: rec.append(bytes(r))})()\r\n")
    time.sleep(0.5)
    s.write(b"hold_keys(['E0']); hold_keys(['E0', '06']); hold_keys(['E0']); hold_keys([])\r\n")
    time.sleep(0.5)
    s.write(b"hold_keys(['E1', '04']); _HELD_T -= 2; _release_stale(); hold_keys(['E2']); _release_stale(); hold_keys([])\r\n")
    time.sleep(0.5)
    s.write(b"tap(['1E']); print('REC', rec)\r\n")
    out = read_for(s, 4.0).decode("utf-8", "replace")
    print("--- HID reports recorded ---\n" + out[-900:])
    zero = "b'\\x00\\x00\\x00\\x00\\x00\\x00\\x00\\x00'"
    # byte 0 is the HID modifier bitmask (LeftCtrl=0x01, LeftShift=0x02, LeftAlt=0x04), not the keycode
    # Ctrl down | +C | C up | all up | Shift+A | stale lease -> release | Alt down | all up | tap('1E') = release, press, release
    want = ("[b'\\x01\\x00\\x00\\x00\\x00\\x00\\x00\\x00', b'\\x01\\x00\\x06\\x00\\x00\\x00\\x00\\x00', "
            "b'\\x01\\x00\\x00\\x00\\x00\\x00\\x00\\x00', " + zero + ", "
            "b'\\x02\\x00\\x04\\x00\\x00\\x00\\x00\\x00', " + zero + ", "
            "b'\\x04\\x00\\x00\\x00\\x00\\x00\\x00\\x00', " + zero + ", "
            + zero + ", "
            "b'\\x00\\x00\\x1e\\x00\\x00\\x00\\x00\\x00', " + zero + "]")
    held_ok = ("REC" in out) and (want in out.replace("\r", "").replace("\n", ""))

    # fake socket: serve the homepage exactly as it would go on the wire
    s.write(b"c = type('C', (), {'send': lambda s, d: (s.buf.extend(d) or len(d))})(); c.buf = bytearray()\r\n")
    time.sleep(0.6)
    s.write(b"handle(c, b'GET / HTTP/1.1\\r\\nHost: x\\r\\n\\r\\n');"
            b"print('SERVE', len(c.buf), b'class=\"split\"' in c.buf, b'pagebtn' in c.buf,"
            b" b'tab-pad' in c.buf, b'/type' in c.buf, b'hold=1' in c.buf, b'</html>' in c.buf)\r\n")
    out = read_for(s, 6.0).decode("utf-8", "replace")
    print("--- serve check ---\n" + out[-700:])
    served = "SERVE" in out and "True True False False True True" in out

    print("clean reset issued; waiting ...")
    reset(s)
    time.sleep(8)
    s2 = open_port(dev)
    if s2 is None:
        return 6
    read_for(s2, 2)
    t = into_repl(s2)
    reset(s2)
    print("--- traceback after reset ---\n" + t[-400:])
    running = "in <module>" in t and "code.py" in t
    print("server came up:", up, "| HID hold reports:", held_ok, "| page served:", served,
          "| code.py running after reset:", running)
    return 0 if (up and held_ok and served and running) else 1


if __name__ == "__main__":
    sys.exit(main())
