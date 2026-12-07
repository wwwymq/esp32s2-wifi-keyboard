"""One-shot end-to-end check of the deployed page over the CircuitPython REPL.

1. Ctrl-C into the REPL.
2. exec code.py in the REPL so its own startup output (AP / HTTP ready) is visible.
3. Interrupt the server and call handle() with a fake socket for "GET /": the page
   must be served complete, with the new layout and without the removed /type page bits.
4. microcontroller.reset() for a clean boot; interrupt once more and read the traceback
   to prove code.py came back up by itself; then reset again to leave the board running.

Note: step 2 only works right after a reset. If code.py was just interrupted by Ctrl-C its
listening socket may not be collected yet and exec() fails with EADDRINUSE; the reset +
traceback step (4) still proves the server binds and reaches the accept loop.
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


def open_port(device, attempts=20):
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

    # run the server from the REPL: its prints prove AP + socket come up on the board
    s.write(b"exec(open('code.py').read())\r\n")
    out = read_for(s, 8.0).decode("utf-8", "replace")
    print("--- code.py startup (executed in REPL) ---\n" + out[-700:])
    up = ("starting AP" in out) and ("192.168.4.1" in out) and ("HTTP ready" in out)

    into_repl(s)

    # fake socket that records what would go on the wire (single line: the REPL hates multi-line defs)
    s.write(b"c = type('C', (), {'send': lambda s, d: (s.buf.extend(d) or len(d))})(); c.buf = bytearray()\r\n")
    time.sleep(0.6)
    s.write(b"handle(c, b'GET / HTTP/1.1\\r\\nHost: x\\r\\n\\r\\n');"
            b"print('SERVE', len(c.buf), b'class=\"split\"' in c.buf, b'page-kbd' in c.buf,"
            b" b'tab-pad' in c.buf, b'/type' in c.buf, b'</html>' in c.buf)\r\n")
    out = read_for(s, 6.0).decode("utf-8", "replace")
    print("--- serve check ---\n" + out[-900:])
    served = "SERVE" in out and "True True False False True" in out

    print("clean reset issued; waiting ...")
    reset(s)
    time.sleep(8)
    s2 = open_port(dev)
    if s2 is None:
        return 6
    read_for(s2, 2)
    t = into_repl(s2)
    reset(s2)
    print("--- traceback after reset ---\n" + t[-500:])
    running = "in <module>" in t and "code.py" in t
    print("server came up:", up, "| page served:", served, "| code.py running after reset:", running)
    return 0 if (up and served and running) else 1


if __name__ == "__main__":
    sys.exit(main())
