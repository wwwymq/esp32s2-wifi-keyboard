# ESP32-S2 WiFi 虚拟键盘 - CircuitPython 10.x
# 零外部依赖：仅用内置 wifi / socketpool / usb_hid
# 配合 boot.py 启用 USB HID 键盘；原生 USB 口接 N1。
# 手机连 AP "ESP32S2-KEYBOARD" / 12345678，打开 http://192.168.4.1

import time
import wifi
import socketpool
import usb_hid
import select

SSID = "ESP32S2-KEYBOARD"
PASSWORD = "12345678"
PORT = 80

# 找到键盘设备（boot.py 里只启用了 KEYBOARD，通常就是 devices[0]）
def _find_keyboard():
    for d in usb_hid.devices:
        try:
            if d.usage_page == 0x01 and d.usage == 0x06:
                return d
        except AttributeError:
            pass
    return usb_hid.devices[0] if usb_hid.devices else None


kbd = _find_keyboard()
if kbd is None:
    raise RuntimeError("未找到 USB HID 键盘设备，请检查 boot.py 并硬复位")


# 找到鼠标设备（usage page 0x01 / usage 0x02）
def _find_mouse():
    for d in usb_hid.devices:
        try:
            if d.usage_page == 0x01 and d.usage == 0x02:
                return d
        except AttributeError:
            pass
    return None


mouse = _find_mouse()


LCTRL, LSHIFT, LALT, LGUI = 0x01, 0x02, 0x04, 0x08
RCTRL, RSHIFT, RALT, RGUI = 0x10, 0x20, 0x40, 0x80


_RPT = bytearray(8)
_ZERO = bytes(8)

def _send_report_now(mods, keys):
    """发一帧 HID 报告，不松开。"""
    _RPT[0] = mods
    for i in range(1, 8):
        _RPT[i] = 0
    for i, k in enumerate(keys[:6]):
        if 2 + i < 8:
            _RPT[2 + i] = k
    try:
        kbd.send_report(_RPT)
    except Exception:
        pass


def send_report(mods, keys):
    """按一下：按下后 50ms 释放。"""
    _send_report_now(mods, keys)
    try:
        time.sleep(0.05)
        kbd.send_report(_ZERO)
    except Exception:
        pass


# 按住状态（组合键）：手机每次变化都重发"当前按住的完整集合"，按住期间靠心跳续租。
# 超过 _HOLD_LEASE_S 没续租（页面被关 / 断连）就自动释放，避免按键卡在主机上。
_HELD_MODS = 0
_HELD_KEYS = ()
_HELD_T = 0.0
_HOLD_LEASE_S = 1.5


def _release_stale():
    global _HELD_MODS, _HELD_KEYS
    if (_HELD_MODS or _HELD_KEYS) and time.monotonic() - _HELD_T > _HOLD_LEASE_S:
        _HELD_MODS, _HELD_KEYS = 0, ()
        try:
            kbd.send_report(_ZERO)
        except Exception:
            pass


def hold_keys(codes):
    """按住给定的一组键（可为空=全部释放），不自动松开。"""
    global _HELD_MODS, _HELD_KEYS, _HELD_T
    mods = 0
    keys = []
    for h in codes:
        try:
            v = int(h, 16)
        except (ValueError, TypeError):
            continue
        if 0xE0 <= v <= 0xE7:
            mods |= 1 << (v - 0xE0)
        elif 0 < v < 0xA5:
            keys.append(v)
    _HELD_MODS, _HELD_KEYS, _HELD_T = mods, keys, time.monotonic()
    _send_report_now(mods, keys)


# 鼠标报告：4 字节 [buttons, dx, dy, wheel]
# buttons: bit0=左键 bit1=右键 bit2=中键；dx/dy/wheel 为有符号位移
# 鼠标为标准 4 字节报告 [btn, dx, dy, wheel]。
# 自定义 5 字节 AC Pan 描述符在 N1 上导致鼠标整体失效，已回退到标准鼠标；
# hwheel 参数保留接口但不再发送（前端发送会被忽略）。
_HAS_HPAN = False
_MOUSE_LEN = 4
_MRPT = bytearray(_MOUSE_LEN)

def _clip(v):
    if v > 127:
        return 127
    if v < -127:
        return -127
    return v


_MOUSE_HELD = 0


def _mouse_report(btn=0, dx=0, dy=0, wheel=0, hwheel=0):
    """发送鼠标报告。相对位移单帧限 ±127，超出拆成多帧，避免快速甩动丢失位移。
    第 5 字节为 AC Pan 横向滚轮，仅自定义描述符存在时写入。"""
    if mouse is None:
        return
    # 需要的帧数：取 x/y 各自所需最大值，避免整段被 clip 截断
    sx = 1 if dx == 0 else (abs(dx) + 126) // 127
    sy = 1 if dy == 0 else (abs(dy) + 126) // 127
    steps = sx if sx > sy else sy
    # 均分到每帧，余数补给前面的帧，保证各帧在 ±127 内且总和精确
    qx = (abs(dx) // steps) * (1 if dx >= 0 else -1)
    qy = (abs(dy) // steps) * (1 if dy >= 0 else -1)
    rx = dx - qx * steps
    ry = dy - qy * steps
    for i in range(steps):
        x = qx + (1 if i < rx else (-1 if i < -rx else 0))
        y = qy + (1 if i < ry else (-1 if i < -ry else 0))
        first = i == 0
        _MRPT[0] = btn & 0x07
        _MRPT[1] = _clip(x) & 0xFF
        _MRPT[2] = _clip(y) & 0xFF
        _MRPT[3] = (_clip(wheel) & 0xFF) if first else 0   # 滚轮只发一次
        if _HAS_HPAN:
            _MRPT[4] = (_clip(hwheel) & 0xFF) if first else 0
        mouse.send_report(_MRPT)


def mouse_action(btn=0, dx=0, dy=0, wheel=0, down=0, up=0, hwheel=0):
    """发送点击、位移、横竖滚轮，或按住/释放按键；按住状态跨请求保持。"""
    global _MOUSE_HELD
    if mouse is None:
        return
    try:
        _MOUSE_HELD = (_MOUSE_HELD | (down & 0x07)) & ~(up & 0x07)
        if btn:
            _mouse_report(_MOUSE_HELD | (btn & 0x07))
            time.sleep(0.03)
            _mouse_report(_MOUSE_HELD)
        if dx or dy or wheel or hwheel:
            # 相对位移无需归零帧：每个 report 都是独立增量，主机累加即可。
            # 去掉原归零帧，省掉一次阻塞式 send_report（等 USB 端点就绪）。
            _mouse_report(_MOUSE_HELD, dx, dy, wheel, hwheel)
        elif down or up:
            _mouse_report(_MOUSE_HELD)
    except Exception:
        pass


def tap(hex_codes):
    global _HELD_MODS, _HELD_KEYS
    # 先清掉可能残留的按住状态，再做单击
    _HELD_MODS, _HELD_KEYS = 0, ()
    try:
        kbd.send_report(_ZERO)
    except Exception:
        pass
    mods = 0
    keys = []
    for h in hex_codes:
        try:
            v = int(h, 16)
        except (ValueError, TypeError):
            continue
        if 0xE0 <= v <= 0xE7:
            mods |= 1 << (v - 0xE0)
        elif 0 < v < 0xA5:
            keys.append(v)
    send_report(mods, keys)


REQ_BUF = bytearray(2048)

# ---------------------------------------------------------------------------
# WebSocket 支持（零第三方库）：SHA1 + base64 握手，二进制帧收发。
# 目的：鼠标位移走长连接，避免每帧新建 HTTP 连接（延迟与抖动的主因）。
# 点击 / 按键 / 设置仍走 HTTP，保证可靠；WS 只承载高频鼠标位移。
# ---------------------------------------------------------------------------
_M32 = 0xffffffff
_WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
_B64 = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"


def _rotl32(v, n):
    return ((v << n) | (v >> (32 - n))) & _M32


def _u32be(v):
    return bytes(((v >> 24) & 255, (v >> 16) & 255, (v >> 8) & 255, v & 255))


def _be32(b, i):
    return (b[i] << 24) | (b[i + 1] << 16) | (b[i + 2] << 8) | b[i + 3]


def _sha1(data):
    """纯 Python SHA1（已用 RFC 向量校验），避免依赖 hashlib 是否含 sha1。"""
    ml = len(data) * 8
    m = bytearray(data)
    m.append(0x80)
    while len(m) % 64 != 56:
        m.append(0)
    for x in _u32be((ml >> 32) & _M32) + _u32be(ml & _M32):
        m.append(x)
    h = [0x67452301, 0xEFCDAB89, 0x98BADCFE, 0x10325476, 0xC3D2E1F0]
    for off in range(0, len(m), 64):
        w = [_be32(m, off + 4 * i) for i in range(16)]
        for i in range(16, 80):
            w.append(_rotl32(w[i - 3] ^ w[i - 8] ^ w[i - 14] ^ w[i - 16], 1))
        a, b, c, d, e = h
        for i in range(80):
            if i < 20:
                f = (b & c) | ((~b & _M32) & d); k = 0x5A827999
            elif i < 40:
                f = b ^ c ^ d; k = 0x6ED9EBA1
            elif i < 60:
                f = (b & c) | (b & d) | (c & d); k = 0x8F1BBCDC
            else:
                f = b ^ c ^ d; k = 0xCA62C1D6
            t = (_rotl32(a, 5) + f + e + k + w[i]) & _M32
            e = d; d = c; c = _rotl32(b, 30); b = a; a = t
        h = [(x + y) & _M32 for x, y in zip(h, (a, b, c, d, e))]
    out = bytearray()
    for x in h:
        out.extend(_u32be(x))
    return bytes(out)


def _b64(data):
    out = bytearray()
    for i in range(0, len(data), 3):
        c = data[i:i + 3]
        n = (c[0] << 16) | ((c[1] if len(c) > 1 else 0) << 8) | (c[2] if len(c) > 2 else 0)
        out.append(_B64[(n >> 18) & 63]); out.append(_B64[(n >> 12) & 63])
        out.append(_B64[(n >> 6) & 63] if len(c) > 1 else 0x3D)
        out.append(_B64[n & 63] if len(c) > 2 else 0x3D)
    return bytes(out)


def _ws_accept(key):
    return _b64(_sha1((key + _WS_GUID).encode("ascii"))).decode("ascii")


# 已建立的 WS 客户端集合。主循环用 select 同时监听。
_WS_CLIENTS = []
_WS_BUF = bytearray(512)
# 残留缓冲：[[conn, bytearray], ...]。用 list + 身份比较，避免把 socket 对象当 dict key
# （CircuitPython 部分对象不可哈希，会抛 TypeError 直接崩主循环）。
_WS_PENDING = []
_WS_MAX_FRAMES = 4     # 单次 pump 最多处理帧数，防 TCP 堆积帧一次性连发 HID


def _ws_pend_get(conn):
    """取该连接的残留缓冲 bytearray，不存在则新建。"""
    for item in _WS_PENDING:
        if item[0] is conn:
            return item[1]
    buf = bytearray()
    _WS_PENDING.append([conn, buf])
    return buf


def _ws_pend_del(conn):
    for k in range(len(_WS_PENDING) - 1, -1, -1):
        if _WS_PENDING[k][0] is conn:
            del _WS_PENDING[k]


def _ws_send(conn, opcode, payload):
    """服务端帧不 mask；payload 长度 < 126。"""
    n = len(payload)
    head = bytes((0x80 | opcode, n & 0x7F))
    try:
        conn.send(head)
        if n:
            conn.send(payload)
    except Exception:
        return False
    return True


def _ws_handle_frame(conn, opcode, payload):
    """处理一帧客户端数据。二进制帧：5 字节 [btn,dx,dy,wheel,hwheel]。"""
    if opcode == 0x8:  # close
        return False
    if opcode == 0x9:  # ping -> pong
        _ws_send(conn, 0xA, payload)
        return True
    if opcode != 0x2:
        return True
    # 1 字节二进制帧 = 鼠标按住状态位图；让拖动/按键状态也走低延迟 WS。
    if len(payload) == 1:
        global _MOUSE_HELD
        _MOUSE_HELD = payload[0] & 0x07
        _mouse_report(_MOUSE_HELD)
        return True
    if len(payload) < 4:
        return True
    _release_stale()
    btn = payload[0]
    dx = payload[1] if payload[1] < 128 else payload[1] - 256
    dy = payload[2] if payload[2] < 128 else payload[2] - 256
    wheel = payload[3] if payload[3] < 128 else payload[3] - 256
    hwheel = 0
    if len(payload) > 4:
        hwheel = payload[4] if payload[4] < 128 else payload[4] - 256
    mouse_action(btn, dx, dy, wheel, 0, 0, hwheel)
    return True


def _ws_pump(conn):
    """非阻塞读一条 WS 连接上的帧；单次最多处理 _WS_MAX_FRAMES 帧。
    已读出但未处理完的字节暂存残留缓冲，由主循环后续轮次继续 drain，
    避免 TCP 缓冲区堆积的帧一次性连发 HID report 造成光标跳变。
    返回 False 表示连接应关闭。"""
    pending = _ws_pend_get(conn)
    # 非阻塞读一次；无数据/暂时不可读时仍继续处理 pending 中已有的帧
    try:
        n = conn.recv_into(_WS_BUF, len(_WS_BUF))
        if n <= 0:
            return False
        pending.extend(_WS_BUF[:n])
    except Exception:
        pass
    total = len(pending)
    consumed = 0
    processed = 0
    while processed < _WS_MAX_FRAMES and consumed + 2 <= total:
        b0 = pending[consumed]
        b1 = pending[consumed + 1]
        opcode = b0 & 0x0F
        masked = b1 & 0x80
        ln = b1 & 0x7F
        pos = consumed + 2
        if ln == 126:
            if pos + 2 > total:
                break
            ln = (pending[pos] << 8) | pending[pos + 1]
            pos += 2
        elif ln == 127:
            return False
        mask = None
        if masked:
            if pos + 4 > total:
                break
            mask = bytes(pending[pos:pos + 4])
            pos += 4
        need = pos + ln
        if need > total:
            break  # 帧未收全，留待下次
        payload = bytes(pending[pos:pos + ln])
        if mask:
            payload = bytes(b ^ mask[j & 3] for j, b in enumerate(payload))
        consumed = need  # 先标记消费，避免处理异常时重复发送
        processed += 1
        if not _ws_handle_frame(conn, opcode, payload):
            _ws_pend_consume(conn, consumed)
            return False
    if consumed:
        _ws_pend_consume(conn, consumed)
    return True


def _ws_pend_consume(conn, n):
    """丢弃残留缓冲前 n 个字节。用 slice 读取重建，避免 bytearray slice delete。"""
    for item in _WS_PENDING:
        if item[0] is conn:
            item[1] = bytearray(item[1][n:])
            return


def _ws_close(conn):
    """统一关闭一条 WS 连接并清理资源。"""
    _ws_pend_del(conn)
    try:
        poller.unregister(conn)
    except Exception:
        pass
    try:
        conn.close()
    except Exception:
        pass
    if conn in _WS_CLIENTS:
        _WS_CLIENTS.remove(conn)


HTML = r"""
<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no"><title>ESP32-S2 虚拟键盘</title><script>setTimeout(function(){window.__kbdReady||location.reload()},3e3),document.addEventListener("dblclick",function(e){e.preventDefault()},!1),document.addEventListener("gesturestart",function(e){e.preventDefault()},!1),document.addEventListener("gesturechange",function(e){e.preventDefault()},!1),document.addEventListener("touchstart",function(e){e.touches.length>1&&e.preventDefault()},{passive:!1,capture:!0}),document.addEventListener("touchmove",function(e){e.touches.length>1&&e.preventDefault()},{passive:!1,capture:!0});</script><style> :root{--bg:#eef1f6;--card:#fff;--key:#fff;--keyb:#c9d2e0;--accent:#2b6cb0;--text:#1a202c;--pad1:#f7f9fc;--pad2:#e7edf6;--padA1:#dbe9f7;--padA2:#c3daf0;--sel:#ed8936;--selT:#222;--kh:44px;--kr:6px;--kw:clamp(19px,6.2vw,34px)}html[data-theme=dark]{--bg:#151a24;--card:#232b3a;--key:#283243;--keyb:#3d4a60;--accent:#5eb0ef;--text:#e6edf5;--pad1:#283243;--pad2:#151a24;--padA1:#1d4e7a;--padA2:#236a9e;--sel:#e07b39;--selT:#fff}html[data-theme=dusk]{--bg:#252839;--card:#34374f;--key:#3d4160;--keyb:#5a5f85;--accent:#b794f4;--text:#eef0fb;--pad1:#34374f;--pad2:#252839;--padA1:#5b3f8f;--padA2:#7c4fb8;--sel:#d69e2e;--selT:#fff}
html[data-theme=ocean]{--bg:#e6f3f7;--card:#fff;--key:#fff;--keyb:#a9cfdd;--accent:#0b7285;--text:#134e5e;--pad1:#f2fbfd;--pad2:#d8eef4;--padA1:#bfe6f0;--padA2:#9bd4e6;--sel:#dd6b20;--selT:#fff}
html[data-theme=forest]{--bg:#eaf4e6;--card:#fff;--key:#fff;--keyb:#b7d4a8;--accent:#2f7d32;--text:#1b3a1f;--pad1:#f6fbf3;--pad2:#e0efd9;--padA1:#cfe8c3;--padA2:#b0dba0;--sel:#c05621;--selT:#fff}
html[data-theme=sepia]{--bg:#f4ecdc;--card:#fffaf0;--key:#fffaf0;--keyb:#ddcfae;--accent:#976018;--text:#3f2f1c;--pad1:#fbf5e6;--pad2:#f0e4c9;--padA1:#f1e0bd;--padA2:#e6cfa1;--sel:#b7791f;--selT:#fff}
html[data-theme=graphite]{--bg:#16181b;--card:#24272b;--key:#2d3136;--keyb:#4a5058;--accent:#cbd5e0;--text:#edf2f7;--pad1:#24272b;--pad2:#101214;--padA1:#3c4249;--padA2:#565e68;--sel:#a0aec0;--selT:#16181b}*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}html,body{touch-action:pan-x pan-y;overscroll-behavior:none;height:100%;overflow:hidden}button{touch-action:pan-x pan-y}html{height:100%}body{margin:0 auto;height:100dvh;min-height:0;display:flex;flex-direction:column;font-family:Arial,sans-serif;background:var(--bg);color:var(--text);padding:10px;max-width:820px}.card{background:var(--card);border-radius:10px;padding:10px;margin-bottom:10px;box-shadow:0 1px 3px rgba(0,0,0,.08)}.row{display:flex;gap:6px;margin-top:8px;flex-wrap:wrap}button{font:inherit;font-size:14px;padding:8px 10px;border:1px solid var(--keyb);border-bottom-width:3px;border-radius:var(--kr);background:var(--key);color:var(--text);cursor:pointer;min-width:38px;user-select:none;-webkit-user-select:none;-webkit-touch-callout:none}button:active{transform:translateY(1px);filter:brightness(.92);box-shadow:inset 0 2px 4px rgba(0,0,0,.18)}.kbd{display:flex;flex-direction:column;gap:5px}.krow{display:flex;gap:4px;justify-content:center}.krow button{flex:1 1 0;min-width:0;height:44px;padding:8px 1px;font-size:13px;overflow:hidden;white-space:nowrap;touch-action:none}.krow button.dk{flex:0 0 var(--kw)}#status{font-size:12px;color:#2f855a;font-weight:normal;margin:0}.top{display:flex;align-items:center;justify-content:space-between;flex:none;gap:8px;margin-bottom:6px}#pagebtn{flex:none;width:40px;height:30px;min-width:0;padding:0;font-size:15px;line-height:1}.modes{display:flex;gap:4px;flex:none}.modes button{padding:0 7px;height:30px;min-width:0;font-size:12px;line-height:1;border-radius:6px}.modes button.sel{background:var(--sel);color:var(--selT);border-color:var(--sel)}body[data-mode=kbd] #pp,body[data-mode=pad] #pk{display:none}body[data-mode=swap] #page-kbd .split{flex-direction:column-reverse}.pane .krow{max-height:64px}.pane .kbd{justify-content:center}.seg button.sel{background:var(--sel);color:var(--selT);border-color:var(--sel)}#padSens{display:flex;align-items:center;gap:10px}#padSens input{flex:1;min-width:0;height:36px;accent-color:var(--accent);touch-action:pan-y}#sensLbl{flex:none;min-width:62px;font-size:13px;text-align:right}.set-group{margin-bottom:14px}.set-group h3{margin:0 0 8px;font-size:14px}.swatches{display:flex;gap:8px;flex-wrap:wrap}.swatches button{display:flex;flex-direction:column;align-items:center;gap:4px;padding:8px 10px}.swatch{width:26px;height:26px;border-radius:50%;border:2px solid #ccc}.swatches button.sel{border-color:var(--accent);box-shadow:0 0 0 2px var(--accent) inset}.seg{display:flex;gap:8px}.seg button{flex:1}.cgrid{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:6px}.cgrid label{display:flex;align-items:center;gap:6px;font-size:12px;padding:5px 6px;border:1px solid var(--keyb);border-radius:6px;background:var(--key)}.cgrid input[type=color]{width:34px;height:26px;padding:0;border:1px solid var(--keyb);border-radius:4px;background:none;cursor:pointer;flex:none}#cbox{display:none;margin-top:10px}#cbox.on{display:block}.page{display:none;flex:1;min-height:0;flex-direction:column}.page.on{display:flex}#page-set.on{overflow-y:auto}#page-kbd .split{flex:1;min-height:0;display:flex;flex-direction:column;gap:8px}.pane{flex:1 1 0;min-height:0;min-width:0;display:flex;flex-direction:column;overflow:hidden}.pane .kbd{flex:1;min-height:0}.pane .krow{flex:1 1 0;min-height:24px}.pane .krow button{height:auto;min-height:0}#pad{touch-action:none;position:relative;flex:1;min-height:0;width:100%;border:2px dashed var(--keyb);border-radius:12px;background:linear-gradient(135deg,var(--pad1),var(--pad2));display:flex;align-items:center;justify-content:center;text-align:center;color:#718096;font-size:14px;padding:16px;user-select:none;-webkit-user-select:none}#pad.active{background:linear-gradient(135deg,var(--padA1),var(--padA2));border-color:var(--accent)}#eh{position:absolute;inset:0;pointer-events:none}#eh i{position:absolute;opacity:.22;display:none}#eh i.on{display:block}#eh .l,#eh .r{background:var(--accent)}#eh .l{left:0;top:0;bottom:0;width:var(--ew)}#eh .r{right:0;top:0;bottom:0;width:var(--ew)}#padTip{position:relative;z-index:1;pointer-events:none}body.no-tip #padTip{display:none}.sensrow{display:flex;align-items:center;gap:10px}.sensrow input{flex:1;min-width:0;height:36px;accent-color:var(--accent);touch-action:pan-y}.sensrow span{flex:none;min-width:52px;font-size:13px;text-align:right}#mbtns{display:flex;flex:none;gap:6px;margin-top:6px}#mbtns button{flex:1;height:var(--kh);padding:8px 4px;touch-action:none}#mbtns button:active{transform:none;filter:none;box-shadow:none}#mbtns button.down{background:var(--accent);color:var(--selT);border-color:var(--accent);border-bottom-width:1px;transform:translateY(1px);filter:brightness(.95);box-shadow:inset 0 2px 4px rgba(0,0,0,.18)}@media(max-width:600px){#pad{font-size:12px}body{padding:6px}.card{padding:6px;border-radius:8px;margin-bottom:6px}.row{gap:4px;margin-top:6px}button{font-size:12px;padding:6px 2px}.krow{gap:2px}.krow button{font-size:12px;padding:6px 0;border-radius:4px}} @media(orientation:landscape){body{display:flex;flex-direction:column;height:100dvh;min-height:0;overflow:hidden;padding:4px 6px;max-width:none}.top{margin-bottom:4px}#pagebtn{height:24px}.modes button{height:24px;font-size:11px;padding:0 6px}body[data-mode=swap] #page-kbd .split{flex-direction:row-reverse}body[data-mode=kbd] .pane .krow button{font-size:16px}.page.on{display:block}#page-set.on{flex:1;min-height:0;overflow-y:auto}#page-kbd.on{display:flex;flex:1;min-height:0}#page-kbd .split{flex-direction:row}#pad{font-size:11px}#mbtns{gap:4px}.krow{gap:3px}.krow button{font-size:13px;padding:2px 0}}body[data-page=set] .modes{display:none}#dlg{position:fixed;top:0;left:0;right:0;bottom:0;background:rgba(0,0,0,.45);display:none;align-items:center;justify-content:center;z-index:99;padding:20px}#dlg.on{display:flex}.dlg-box{background:var(--card);color:var(--text);border-radius:12px;padding:18px;width:100%;max-width:320px;box-shadow:0 8px 30px rgba(0,0,0,.3)}.dlg-t{font-size:17px;font-weight:bold;margin-bottom:8px}.dlg-d{font-size:13px;opacity:.75;line-height:1.5;margin-bottom:18px}.dlg-b{display:flex;gap:10px}.dlg-b button{flex:1;height:44px;font-size:15px}#dlgSave{background:var(--accent);color:#fff;border-color:var(--accent)}</style></head><body><div class="top"><div id="status">就绪</div><div class="modes" id="modes"><button data-mode="kbd">键盘</button><button data-mode="pad">触摸板</button><button data-mode="both">同时</button><button data-mode="swap">交换</button></div><button id="pagebtn" onclick="showPage(page==='kbd'?'set':'kbd')">⚙</button></div><div class="page on" id="page-kbd"><div class="split"><div class="pane" id="pk"><div class="kbd" id="kbd"></div></div><div class="pane" id="pp"><div id="pad"><div id="eh"><i class="l"></i><i class="r"></i></div><div id="padTip">单指移动 · 轻点左键<br>双击按住拖动 · 双指点右键<br>双指/左右边缘滚动</div></div><div id="mbtns"><button data-mouse="1">左键</button><button data-mouse="4">中键</button><button data-mouse="2">右键</button></div></div></div></div><!-- /page-kbd --><div class="page" id="page-set"><div class="card"><div class="set-group"><h3>配色</h3><div class="swatches" id="themes"><button data-theme="light"><span class="swatch" style="background:linear-gradient(135deg,#eef1f6 50%,#fff 50%)"></span>浅色</button><button data-theme="dark"><span class="swatch" style="background:linear-gradient(135deg,#151a24 50%,#5eb0ef 50%)"></span>深色</button><button data-theme="dusk"><span class="swatch" style="background:linear-gradient(135deg,#252839 50%,#b794f4 50%)"></span>暮紫</button><button data-theme="ocean"><span class="swatch" style="background:linear-gradient(135deg,#e6f3f7 50%,#0b7285 50%)"></span>海洋</button><button data-theme="forest"><span class="swatch" style="background:linear-gradient(135deg,#eaf4e6 50%,#2f7d32 50%)"></span>森林</button><button data-theme="sepia"><span class="swatch" style="background:linear-gradient(135deg,#f4ecdc 50%,#976018 50%)"></span>怀旧</button><button data-theme="graphite"><span class="swatch" style="background:linear-gradient(135deg,#24272b 50%,#cbd5e0 50%)"></span>石墨</button><button data-theme="custom"><span class="swatch" style="background:conic-gradient(#f00,#ff0,#0f0,#0ff,#00f,#f0f,#f00)"></span>自定义</button></div><div id="cbox"><div class="cgrid" id="cgrid"></div><div class="row"><button id="creset">恢复默认色</button></div></div></div><div class="set-group"><h3>触摸板灵敏度</h3><div id="padSens"><input type="range" id="sensRange" min="0.2" max="3" step="0.1"><span id="sensLbl"></span></div></div><div class="set-group"><h3>滚动方向</h3><div class="seg" id="wheelDir"><button data-dir="1">自然（手指上滑内容上移）</button><button data-dir="-1">反向（手指上滑内容下移）</button></div></div><div class="set-group"><h3>滚动灵敏度</h3><div class="sensrow"><input type="range" id="wheelSensRange" min="0.5" max="2.5" step="0.1"><span id="wheelSensLbl"></span></div></div><div class="set-group"><h3>边缘单指滚动</h3><div class="seg" id="edgeDir"><button data-bit="4">左</button><button data-bit="8">右</button></div><div class="sensrow" style="margin-top:8px"><input type="range" id="edgeWRange" min="8" max="60" step="2"><span id="edgeWLbl"></span></div><div class="hint">沿左/右边缘上下滑动即可滚动。</div></div><div class="set-group"><h3>鼠标按键高度</h3><div class="sensrow"><input type="range" id="keyHRange" min="34" max="64" step="2"><span id="keyHLbl"></span></div></div><div class="set-group"><h3>按键圆角</h3><div class="sensrow"><input type="range" id="keyRRange" min="0" max="14" step="1"><span id="keyRLbl"></span></div></div><div class="set-group"><h3>触摸板提示文字</h3><div class="seg" id="tipToggle"><button data-tip="1">显示</button><button data-tip="0">隐藏</button></div></div><div class="hint">设置保存在本机浏览器中，刷新后依然有效。</div></div></div>
<!-- /page-set --><div id="dlg"><div class="dlg-box"><div class="dlg-t">保存设置？</div><div class="dlg-d">「保存」保留本次改动；「取消」放弃全部改动，恢复到进入设置前的状态。点空白处可继续编辑。</div><div class="dlg-b"><button id="dlgCancel" onclick="exitSettings(0)">取消</button><button id="dlgSave" onclick="exitSettings(1)">保存</button></div></div></div><script>const layout="Ins|49#Hm|4A#Pu|4B#Pd|4E#End|4D#Del|4C#C+C|E0,06#C+V|E0,19#C+A|E0,04~Esc|29#F1|3A#F2|3B#F3|3C#F4|3D#F5|3E#F6|3F#F7|40#F8|41#F9|42#F10|43#F11|44#F12|45~`|35#1|1E#2|1F#3|20#4|21#5|22#6|23#7|24#8|25#9|26#0|27#-|2D#=|2E#⌫|2A~Tab|2B#Q|14#W|1A#E|08#R|15#T|17#Y|1C#U|18#I|0C#O|12#P|13#[|2F#]|30#、|31~⇪|39#A|04#S|16#D|07#F|09#G|0A#H|0B#J|0D#K|0E#L|0F#;|33#'|34#↵|28|2~⇧|E1#Z|1D#X|1B#C|06#V|19#B|05#N|11#M|10#,|36#.|37#/|38#⇧|E5~Ctrl|E0#⊞|E3#Alt|E2#Space|2C|5#AltG|E6#Ctrl|E4#←|50#↑|52#↓|51#→|4F".split("~").map(e=>e.split("#").map(e=>{const t=e.split("|"),n=[t[0],t[1]];return t[2]&&(n[2]=+t[2]),n})),statusEl=document.getElementById("status");fetch("/status").then(e=>e.json()).then(e=>{e.mouse||(statusEl.textContent="鼠标未启用")}).catch(()=>{});let busy=!1,queue=[];var carryDirX=0,carryDirY=0,carryDwell=null,carryTimer=null,inSet=!1,setSnap=null;function pump(){if(busy||!queue.length)return;busy=!0;const e=queue.shift();run(e.url,e.msg,0)}function run(e,t,n){fetch(e).then(e=>{if(!e.ok)throw new Error("HTTP "+e.status);t&&(statusEl.textContent=t),busy=!1,pump()}).catch(()=>{n<2?setTimeout(()=>run(e,t,n+1),150):(statusEl.textContent="发送失败",busy=!1,pump())})}function enqueue(e,t){queue.push({url:e,msg:t}),pump()}// 按住多键发组合键：每根手指按住一个键；每次变化把"当前按住的完整集合"发给 /key?hold=1，
// 板子直接发对应的 HID 报告（不自动松开）；集合为空即全部释放。按住期间靠心跳续租。
const held=new Map(),mbHeld=new Map();let heldBtn=0;function heldCodes(){const m=[],a=[];held.forEach(c=>c.split(",").forEach(h=>{(h<"E0"?a:m).includes(h)||(h<"E0"?a:m).push(h)}));return[...m,...a].slice(0,7)}function holdUrl(){const c=heldCodes();return"/key"+(c.length?"?codes="+c.join(",")+"&hold=1":"")}function sendHeld(){queue.length&&(queue.length=0),enqueue(holdUrl(),"")}function keyDown(e){const b=e.currentTarget;e.button&&e.button!==0||(e.preventDefault(),b.setPointerCapture&&b.setPointerCapture(e.pointerId),held.set(e.pointerId,b.dataset.code),sendHeld())}function keyUp(e){held.delete(e.pointerId),sendHeld()}function releaseAll(){held.clear(),mbHeld.clear(),heldBtn=0,syncMbtn(),stopCarry(),wsSetBtn(0),fetch("/key").catch(()=>{}),fetch("/mouse?up=7").catch(()=>{})}setInterval(()=>{held.size&&enqueue(holdUrl(),"")},700),["pagehide","visibilitychange"].forEach(ev=>window.addEventListener(ev,releaseAll)),document.getElementById("kbd").addEventListener("contextmenu",e=>e.preventDefault());let ws=null,wsReady=!1;function connectWS(){try{const e=(location.protocol==="https:"?"wss://":"ws://")+location.host+"/ws",t=new WebSocket(e);t.binaryType="arraybuffer",t.onopen=()=>{wsReady=!0},t.onclose=()=>{wsReady=!1,setTimeout(connectWS,1200)},t.onerror=()=>{try{t.close()}catch(n){}},ws=t}catch(e){wsReady=!1,setTimeout(connectWS,2000)}}function wsSendMove(e,t,n,h){if(!wsReady||!ws||1!==ws.readyState)return!1;try{const L=127,s=Math.max(1,Math.ceil(Math.abs(e)/L),Math.ceil(Math.abs(t)/L));for(let k=0;k<s;k++){const qx=Math.trunc(e/s),rx=e-qx*s,qy=Math.trunc(t/s),ry=t-qy*s,dx=qx+(k<rx?1:k<-rx?-1:0),dy=qy+(k<ry?1:k<-ry?-1:0),o=v=>v>127?127:v<-127?-127:v,i=new Uint8Array(5);i[0]=0,i[1]=o(dx)&255,i[2]=o(dy)&255,i[3]=k?0:o(n)&255,i[4]=k?0:o(h)&255,ws.send(i)}return!0}catch(e){return!1}}connectWS();function wsSetBtn(e){if(wsReady&&ws&&1===ws.readyState)try{const t=new Uint8Array(1);return t[0]=e,ws.send(t),!0}catch(e){}return!1}let pendX=0,pendY=0,pendW=0,pendH=0,mouseSending=!1;function pumpMouse(){if(mouseSending||!(pendX||pendY||pendW||pendH))return;const e=pendX,t=pendY,n=pendW,o=pendH;pendX=pendY=pendW=pendH=0,mouseSending=!0,fetch("/mouse?x="+e+"&y="+t+(n?"&wheel="+n:"")+(o?"&hwheel="+o:"")).catch(()=>{}).then(()=>{mouseSending=!1,pumpMouse()})}function sendMove(e,t,n,h){wsSendMove(e,t,n,h)||(pendX+=e,pendY+=t,pendW+=n,pendH+=h||0,pumpMouse())}const kbd=document.getElementById("kbd");let page="kbd";function lsSet(k,v){if(!inSet)try{localStorage.setItem(k,v)}catch(e){}}function snapSettings(){setSnap={theme:theme,cc:Object.assign({},cc),wheelDir:wheelDir,padSens:padSens,wheelSens:wheelSens,edgeMask:edgeMask,edgeW:edgeW,keyH:keyH,keyR:keyR,showTip:showTip}}function persistSettings(){try{localStorage.setItem("theme",theme),localStorage.setItem("customColors",JSON.stringify(cc)),localStorage.setItem("wheelDir",""+wheelDir),localStorage.setItem("sens",""+padSens),localStorage.setItem("wheelSens",""+wheelSens),localStorage.setItem("edgeMask",""+edgeMask),localStorage.setItem("edgeW",""+edgeW),localStorage.setItem("keyH",""+keyH),localStorage.setItem("keyR",""+keyR),localStorage.setItem("showTip",""+showTip)}catch(e){}}function applyAllSettings(){CV.forEach(p=>CINP[p[0]].value=cc[p[0]]),applyTheme(theme),setWheelDir(wheelDir),setPadSens(padSens),setWheelSens(wheelSens),setEdgeMask(edgeMask),setEdgeW(edgeW),setKeyH(keyH),setKeyR(keyR),setTip(showTip)}function restoreSettings(){if(!setSnap)return;theme=setSnap.theme,cc=Object.assign({},setSnap.cc),wheelDir=setSnap.wheelDir,padSens=setSnap.padSens,wheelSens=setSnap.wheelSens,edgeMask=setSnap.edgeMask,edgeW=setSnap.edgeW,keyH=setSnap.keyH,keyR=setSnap.keyR,showTip=setSnap.showTip,applyAllSettings()}function settingsDirty(){if(!setSnap)return!1;return theme!=setSnap.theme||wheelDir!=setSnap.wheelDir||padSens!=setSnap.padSens||wheelSens!=setSnap.wheelSens||edgeMask!=setSnap.edgeMask||edgeW!=setSnap.edgeW||keyH!=setSnap.keyH||keyR!=setSnap.keyR||showTip!=setSnap.showTip||CV.some(p=>cc[p[0]]!=setSnap.cc[p[0]])}function openDlg(){document.getElementById("dlg").classList.add("on")}function closeDlg(){document.getElementById("dlg").classList.remove("on")}function exitSettings(save){save?persistSettings():restoreSettings(),inSet=!1,setSnap=null,closeDlg(),gotoPage("kbd")}function gotoPage(e){page=e,["kbd","set"].forEach(t=>document.getElementById("page-"+t).classList.toggle("on",t===e)),document.getElementById("pagebtn").textContent=e==="kbd"?"⚙":"⌨",document.body.dataset.page=e}function showPage(e){if("set"===e&&"kbd"===page){snapSettings(),inSet=!0,releaseAll()}if("kbd"===e&&"set"===page){if(settingsDirty()){openDlg();return}restoreSettings(),inSet=!1,setSnap=null,gotoPage("kbd");return}gotoPage(e)}document.getElementById("dlg").addEventListener("click",e=>{e.target.id==="dlg"&&closeDlg()})
let wheelDir=1;try{wheelDir=parseInt(localStorage.getItem("wheelDir")||"1",10)||1}catch(e){}let edgeMask=12,edgeW=18;try{edgeMask=(parseInt(localStorage.getItem("edgeMask")||"12",10)||0)&12}catch(e){}try{const v=parseInt(localStorage.getItem("edgeW")||"18",10);v>=8&&v<=60&&(edgeW=v)}catch(e){}let padSens=1.6;try{const v=parseFloat(localStorage.getItem("sens"));v>=0.2&&v<=3&&(padSens=v)}catch(e){}let wheelSens=1;try{const v=parseFloat(localStorage.getItem("wheelSens"));v>=0.5&&v<=2.5&&(wheelSens=v)}catch(e){}let keyH=44;try{const v=parseInt(localStorage.getItem("keyH")||"44",10);v>=34&&v<=64&&(keyH=v)}catch(e){}let keyR=6;try{const v=parseInt(localStorage.getItem("keyR")||"6",10);v>=0&&v<=14&&(keyR=v)}catch(e){}let showTip=1;try{showTip=parseInt(localStorage.getItem("showTip")||"1",10)?1:0}catch(e){}let mode="both";try{mode=localStorage.getItem("mode")||"both";["kbd","pad","both","swap"].includes(mode)||(mode="both")}catch(e){}let theme=localStorage.getItem("theme")||"light";const CV=[["bg","背景"],["card","卡片"],["key","按键"],["keyb","边框"],["accent","强调"],["text","文字"],["pad1","触摸板1"],["pad2","触摸板2"],["padA1","按下1"],["padA2","按下2"],["sel","选中"],["selT","选中字"]],CDEF={bg:"#eef1f6",card:"#ffffff",key:"#ffffff",keyb:"#c9d2e0",accent:"#2b6cb0",text:"#1a202c",pad1:"#f7f9fc",pad2:"#e7edf6",padA1:"#dbe9f7",padA2:"#c3daf0",sel:"#ed8936",selT:"#222222"};let cc=Object.assign({},CDEF);try{cc=Object.assign(cc,JSON.parse(localStorage.getItem("customColors")||"{}"))}catch(e){}const CINP={},cg=document.getElementById("cgrid");CV.forEach(p=>{const k=p[0],l=document.createElement("label"),i=document.createElement("input");l.textContent=p[1],i.type="color",i.value=cc[k],CINP[k]=i,i.oninput=()=>{cc[k]=i.value;applyTheme("custom");try{lsSet("customColors",JSON.stringify(cc))}catch(e){}},l.appendChild(i),cg.appendChild(l)});function applyTheme(t){const el=document.documentElement;if("custom"===t){el.removeAttribute("data-theme");CV.forEach(p=>el.style.setProperty("--"+p[0],cc[p[0]]))}else{el.setAttribute("data-theme",t);CV.forEach(p=>el.style.removeProperty("--"+p[0]))}document.getElementById("cbox").classList.toggle("on","custom"===t);document.querySelectorAll("#themes button").forEach(e=>e.classList.toggle("sel",e.dataset.theme===t));theme=t;try{lsSet("theme",t)}catch(e){}}function setWheelDir(d){wheelDir=d;document.querySelectorAll("#wheelDir button").forEach(e=>e.classList.toggle("sel",+e.dataset.dir===d));try{lsSet("wheelDir",""+d)}catch(e){}}function applyEdgeVisual(){const el=document.getElementById("eh");if(!el)return;document.documentElement.style.setProperty("--ew",edgeW+"px");[["l",4],["r",8]].forEach(p=>{const c=el.querySelector("."+p[0]);if(c)c.classList.toggle("on",!!(edgeMask&p[1]))})}function setEdgeMask(m){edgeMask=m;document.querySelectorAll("#edgeDir button").forEach(e=>e.classList.toggle("sel",!!(m&+e.dataset.bit)));try{lsSet("edgeMask",""+m)}catch(e){}applyEdgeVisual()}function setEdgeW(v){edgeW=v;document.getElementById("edgeWRange").value=v,document.getElementById("edgeWLbl").textContent=v+"px";try{lsSet("edgeW",""+v)}catch(e){}applyEdgeVisual()}function sensName(v){return v<1.2?"低":v<2?"中":v<2.6?"高":"极高"}function setPadSens(v){padSens=v,document.getElementById("sensRange").value=v,document.getElementById("sensLbl").textContent=sensName(v)+" "+v+"×";try{lsSet("sens",""+v)}catch(e){}}function setWheelSens(v){wheelSens=v,document.getElementById("wheelSensRange").value=v,document.getElementById("wheelSensLbl").textContent=v.toFixed(1)+"×";try{lsSet("wheelSens",""+v)}catch(e){}}function setKeyH(v){keyH=v;document.documentElement.style.setProperty("--kh",v+"px");document.getElementById("keyHRange").value=v,document.getElementById("keyHLbl").textContent=v+"px";try{lsSet("keyH",""+v)}catch(e){}}function setKeyR(v){keyR=v;document.documentElement.style.setProperty("--kr",v+"px");document.getElementById("keyRRange").value=v,document.getElementById("keyRLbl").textContent=v+"px";try{lsSet("keyR",""+v)}catch(e){}}function setTip(v){showTip=v;document.body.classList.toggle("no-tip",!v);document.querySelectorAll("#tipToggle button").forEach(e=>e.classList.toggle("sel",+e.dataset.tip===v));try{lsSet("showTip",""+v)}catch(e){}}function setMode(m){mode=m,document.body.dataset.mode=m,document.querySelectorAll("#modes button").forEach(e=>e.classList.toggle("sel",e.dataset.mode===m)),releaseAll();try{localStorage.setItem("mode",m)}catch(e){}}document.getElementById("creset").onclick=()=>{cc=Object.assign({},CDEF);CV.forEach(p=>CINP[p[0]].value=cc[p[0]]);applyTheme("custom");try{lsSet("customColors",JSON.stringify(cc))}catch(e){}};applyTheme(theme);setWheelDir(wheelDir);setPadSens(padSens);setWheelSens(wheelSens);setKeyH(keyH);setKeyR(keyR);setTip(showTip);setEdgeMask(edgeMask);setEdgeW(edgeW);setMode(mode);document.querySelectorAll("#modes button").forEach(e=>e.onclick=()=>setMode(e.dataset.mode));document.getElementById("sensRange").oninput=e=>setPadSens(parseFloat(e.target.value));document.getElementById("wheelSensRange").oninput=e=>setWheelSens(parseFloat(e.target.value));document.querySelectorAll("#themes button").forEach(e=>e.onclick=()=>applyTheme(e.dataset.theme));document.querySelectorAll("#wheelDir button").forEach(e=>e.onclick=()=>setWheelDir(+e.dataset.dir));document.getElementById("keyHRange").oninput=e=>setKeyH(+e.target.value);document.getElementById("keyRRange").oninput=e=>setKeyR(+e.target.value);document.querySelectorAll("#tipToggle button").forEach(e=>e.onclick=()=>setTip(+e.dataset.tip));document.querySelectorAll("#edgeDir button").forEach(e=>e.onclick=()=>setEdgeMask(edgeMask^+e.dataset.bit));document.getElementById("edgeWRange").oninput=e=>setEdgeW(+e.target.value);layout.forEach(e=>{const t=document.createElement("div");t.className="krow",e.forEach(([e,n,o])=>{const s=document.createElement("button");s.textContent=e,o?s.style.flex=o+" 1 0":(e.length===1&&!"⌫⇪↵⇧⊞←↑↓→".includes(e))&&s.classList.add("dk"),s.dataset.code=n,s.addEventListener("pointerdown",keyDown),["pointerup","pointercancel","lostpointercapture"].forEach(ev=>s.addEventListener(ev,keyUp)),t.appendChild(s)}),kbd.appendChild(t)});const pad=document.getElementById("pad"),SLOP=8,WHEEL_PX=18,MOVE_MS=16,DOUBLE_MS=340,HOLD_MS=110,TAP_MS=250,CARRY_ZONE=24,CARRY_SPEED=8,CARRY_DWELL=120;let ts=0,n0=0,moved=!1,mx=0,my=0,nx=0,ny=0,wacc=0,edgeDir=0,accX=0,accY=0,moveTimer=null,gestureDone=!1,inGesture=!1,lastTap=0,clickTimer=null,holdTimer=null,second=!1,secondAt=0,drag=!1,mouseChain=Promise.resolve();function mouseCmd(e,t){return t&&(statusEl.textContent=t),mouseChain=mouseChain.then(()=>fetch(e).catch(()=>{})),mouseChain}function syncMbtn(){document.querySelectorAll("#mbtns button").forEach(e=>e.classList.toggle("down",!!(heldBtn&+e.dataset.mouse)))}function setHeld(e,t){t!==!!(heldBtn&e)&&(heldBtn=t?heldBtn|e:heldBtn&~e,syncMbtn(),wsSetBtn(heldBtn),mouseCmd("/mouse?"+(t?"down=":"up=")+e,t?"按住":"释放"))}function mbRelease(e){const t=mbHeld.get(e.pointerId);if(void 0===t)return;const cancel=e.type==="pointercancel"||e.type==="lostpointercapture";if(cancel&&inGesture)return;mbHeld.delete(e.pointerId);let still=!1;for(const v of mbHeld.values())if(v===t){still=!0;break}still||setHeld(t,!1)}function pts(e){const a=[].filter.call(e.touches,t=>pad.contains(t.target));return a.length?a:inGesture&&1===n0&&1===e.touches.length?[e.touches[0]]:[]}function center(e){let t=0,n=0;for(const o of e)t+=o.clientX,n+=o.clientY;return{x:t/e.length,y:n/e.length}}function edgeAt(x,y){if(!edgeMask)return 0;const r=pad.getBoundingClientRect(),px=x-r.left,w=r.width,W=edgeW;if((edgeMask&4)&&px<W)return 4;if((edgeMask&8)&&px>w-W)return 8;return 0}function cancelClick(){clickTimer&&(clearTimeout(clickTimer),clickTimer=null)}function startDrag(){drag||(drag=!0,moved=!0,wsSetBtn(heldBtn|1),mouseCmd("/mouse?down=1","按住拖动"))}/* 拖动位移也走 WS：按住状态由板端 _MOUSE_HELD 保持，WS 帧 btn=0 不会松开鼠标；只有 WS 不可用时才降级 HTTP。*/function flushMove(){moveTimer=null;const e=Math.round(padSens*accX),t=Math.round(padSens*accY);accX=0,accY=0,(e||t)&&sendMove(e,t,0)}function addMove(e,t){accX+=e,accY+=t,moveTimer||(moveTimer=setTimeout(flushMove,MOVE_MS))}/* 手指滑到触摸板边缘（含越界）时按固定速度继续移动光标；进入边缘滚动带或多指时不启用。*/function stopCarry(){carryDwell&&(clearTimeout(carryDwell),carryDwell=null),carryTimer&&(clearInterval(carryTimer),carryTimer=null),carryDirX=carryDirY=0}function maybeCarry(x,y){const r=pad.getBoundingClientRect(),px=x-r.left,py=y-r.top;let dx=0,dy=0;if(px<=CARRY_ZONE||px<0)dx=-1;else if(px>=r.width-CARRY_ZONE||px>r.width)dx=1;if(py<=CARRY_ZONE||py<0)dy=-1;else if(py>=r.height-CARRY_ZONE||py>r.height)dy=1;if(!dx&&!dy)return stopCarry();if(carryDirX===dx&&carryDirY===dy)return;stopCarry(),carryDirX=dx,carryDirY=dy,carryDwell=setTimeout(()=>{carryDwell=null,carryTimer=setInterval(()=>{const a=Math.round(padSens*carryDirX*CARRY_SPEED),b=Math.round(padSens*carryDirY*CARRY_SPEED);(a||b)&&(sendMove(a,b,0),moved=!0)},MOVE_MS)},CARRY_DWELL)}function endDrag(){holdTimer&&(clearTimeout(holdTimer),holdTimer=null),moveTimer&&(clearTimeout(moveTimer),moveTimer=null,flushMove()),drag&&(drag=!1,wsSetBtn(heldBtn),mouseCmd("/mouse?up=1")),second=!1,lastTap=0,moved=!0}function padEnd(e){if(e.preventDefault(),stopCarry(),pts(e).length>0){moveTimer&&(clearTimeout(moveTimer),moveTimer=null,flushMove());return}if(gestureDone)return;gestureDone=!0,inGesture=!1,edgeDir=0,pad.classList.remove("active"),moveTimer&&(clearTimeout(moveTimer),moveTimer=null,flushMove());if(second){if(holdTimer&&(clearTimeout(holdTimer),holdTimer=null),drag)endDrag();else second=!1,lastTap=0,!moved&&!heldBtn&&Date.now()-secondAt<250&&(mouseCmd("/mouse?btn=1"),mouseCmd("/mouse?btn=1","双击"));lastTap=0;return}if(drag){endDrag();return}if(!moved&&!heldBtn){n0>=2?(mouseCmd("/mouse?btn=2","右键"),lastTap=0):Date.now()-ts<250?(lastTap=Date.now(),clickTimer=setTimeout(()=>{clickTimer=null,mouseCmd("/mouse?btn=1","左键"),lastTap=0},340)):(mouseCmd("/mouse?btn=1","左键"),lastTap=0)}else lastTap=0}document.querySelectorAll("#mbtns button").forEach(e=>{const t=parseInt(e.dataset.mouse,10);e.addEventListener("contextmenu",n=>n.preventDefault()),e.addEventListener("pointerdown",n=>{n.button&&0!==n.button||(n.preventDefault(),e.setPointerCapture&&e.setPointerCapture(n.pointerId),mbHeld.set(n.pointerId,t),setHeld(t,!0))}),["pointerup","pointercancel","lostpointercapture"].forEach(n=>e.addEventListener(n,mbRelease))}),document.addEventListener("pointerup",e=>mbRelease(e)),pad.addEventListener("touchstart",e=>{e.preventDefault();const a=pts(e),t=center(a),n=Date.now();if(!inGesture||gestureDone){inGesture=!0;gestureDone=!1;ts=n;n0=a.length;moved=!1;wacc=0;edgeDir=0;mx=nx=t.x;my=ny=t.y;accX=0;accY=0;if(moveTimer){clearTimeout(moveTimer);moveTimer=null}cancelClick();second=!1;if(heldBtn){lastTap=0;pad.classList.add("active");return}if(n0===1)edgeDir=edgeAt(t.x,t.y);if(edgeDir){moved=!0;lastTap=0}else if(n0===1&&n-lastTap<340){second=!0;secondAt=n;lastTap=0;holdTimer=setTimeout(startDrag,110)}else lastTap=0;pad.classList.add("active")}else{drag?endDrag():second&&(holdTimer&&(clearTimeout(holdTimer),holdTimer=null),second=!1,lastTap=0);n0=a.length;mx=nx=t.x;my=ny=t.y;ts=n}},{passive:!1});function emitWheel(v){if(!v)return;v*=-wheelDir;sendMove(0,0,v,0);moved=!0}function takeWheel(){const step=18/wheelSens;let v=0;for(;wacc>=step;)v++,wacc-=step;for(;wacc<=-step;)v--,wacc+=step;return v}pad.addEventListener("touchmove",e=>{e.preventDefault();const a=pts(e),t=center(a);if(a.length>=2){drag?endDrag():second&&(holdTimer&&(clearTimeout(holdTimer),holdTimer=null),second=!1,lastTap=0);const dY=t.y-my;nx=t.x;ny=t.y;my=t.y;wacc-=dY;emitWheel(takeWheel());moveTimer&&(clearTimeout(moveTimer),moveTimer=null,accX=0,accY=0)}else if(1===a.length&&edgeDir){const dY=t.y-ny;nx=t.x;ny=t.y;wacc-=dY;emitWheel(takeWheel());moveTimer&&(clearTimeout(moveTimer),moveTimer=null,accX=0,accY=0)}else if(1===a.length&&1===n0){const e=t.x-nx,n=t.y-ny;nx=t.x,ny=t.y,drag||second||!(Math.abs(t.x-mx)>8||Math.abs(t.y-my)>8)||(moved=!0),second&&!drag&&(Math.abs(t.x-mx)>8||Math.abs(t.y-my)>8||Date.now()-secondAt>=110)&&startDrag(),(moved||second||heldBtn)&&addMove(e,n),maybeCarry(t.x,t.y)}},{passive:!1}),pad.addEventListener("touchend",padEnd,{passive:!1}),pad.addEventListener("touchcancel",padEnd,{passive:!1}),window.__kbdReady=1;</script></body></html>
"""


def url_decode(s):
    out = bytearray()
    i = 0
    n = len(s)
    while i < n:
        c = s[i]
        if c == "+":
            out.append(0x20)
            i += 1
        elif c == "%" and i + 2 < n:
            try:
                out.append(int(s[i + 1:i + 3], 16))
                i += 3
            except ValueError:
                out.append(ord(c) & 0xFF)
                i += 1
        else:
            out.append(ord(c) & 0xFF)
            i += 1
    return out.decode("utf-8", "ignore")


def _send_all(conn, data):
    """小块可靠发送：检查 send() 返回值并补全未发完的字节。"""
    off = 0
    total = len(data)
    while off < total:
        piece = data[off:off + 256]
        plen = len(piece)
        p = 0
        ok = False
        for _ in range(10):
            try:
                n = conn.send(piece[p:])
                if n is None or n <= 0:
                    time.sleep(0.003)
                    continue
                p += n
                if p >= plen:
                    ok = True
                    break
            except Exception:
                time.sleep(0.005)
        if not ok:
            return False
        off += plen
        # 每 4 块稍长让出，降低 WiFi 缓冲区堆积导致的尾包丢失
        time.sleep(0.004 if (off // 256) % 4 == 0 else 0.0015)
    return True


def respond(conn, body, ctype="text/plain; charset=utf-8", code="200 OK"):
    data = body.encode("utf-8") if isinstance(body, str) else body
    head = (
        "HTTP/1.1 " + code + "\r\n"
        "Content-Type: " + ctype + "\r\n"
        "Content-Length: " + str(len(data)) + "\r\n"
        "Connection: close\r\n"
        "Cache-Control: no-store\r\n"
        "\r\n"
    ).encode("ascii")
    if len(head) + len(data) <= 768:
        # 小响应（ok / status）：一次发完，极短收尾即可，避免拖慢高频鼠标请求
        _send_all(conn, head + data)
        time.sleep(0.01)
        return
    # 大响应（首页 HTML）：分块慢发 + 足够收尾，避免 close 触发 RST 丢尾包
    _send_all(conn, head)
    _send_all(conn, data)
    time.sleep(0.25)


def handle(conn, data):
    text = data.decode("utf-8", "ignore")
    first = text.split("\r\n", 1)[0]
    parts = first.split(" ")
    path = parts[1] if len(parts) >= 2 else "/"
    query = ""
    if "?" in path:
        path, query = path.split("?", 1)
    params = {}
    for item in query.split("&"):
        if "=" in item:
            k, v = item.split("=", 1)
            params[k] = v

    _release_stale()
    # WebSocket 升级请求：握手后把连接交给主循环的 select 监听。
    if text.lower().find("upgrade: websocket") >= 0:
        key = ""
        for line in text.split("\r\n"):
            if line.lower().startswith("sec-websocket-key:"):
                key = line.split(":", 1)[1].strip()
                break
        if key:
            head = (
                "HTTP/1.1 101 Switching Protocols\r\n"
                "Upgrade: websocket\r\n"
                "Connection: Upgrade\r\n"
                "Sec-WebSocket-Accept: " + _ws_accept(key) + "\r\n"
                "\r\n"
            ).encode("ascii")
            try:
                # 关闭 Nagle：鼠标帧是小包，避免攒包等待 ACK 引入延迟
                # level=IPPROTO_TCP(6), optname=TCP_NODELAY(1)；失败不影响功能
                try:
                    conn.setsockopt(6, socketpool.TCP_NODELAY, 1)
                except Exception:
                    pass
                conn.send(head)
                _WS_CLIENTS.append(conn)
                return
            except Exception:
                return
    if path in ("/", "/index.html"):
        return respond(conn, HTML, "text/html; charset=utf-8")
    if path == "/status":
        import json
        respond(conn, json.dumps({"mouse": mouse is not None, "kbd": kbd is not None,
                                  "hpan": _HAS_HPAN}), "application/json")
        return
    if path == "/key":
        codes = url_decode(params.get("codes", "")).split(",")
        if params.get("hold"):
            # 按住：发报告不松开，由后续请求更新或释放
            respond(conn, "ok")
            hold_keys(codes)
        else:
            respond(conn, "ok")
            tap(codes)
        return
    if path == "/mouse":
        try:
            btn = int(params.get("btn", "0"))
        except Exception:
            btn = 0
        try:
            dx = int(params.get("x", "0"))
        except Exception:
            dx = 0
        try:
            dy = int(params.get("y", "0"))
        except Exception:
            dy = 0
        try:
            wheel = int(params.get("wheel", "0"))
        except Exception:
            wheel = 0
        try:
            hwheel = int(params.get("hwheel", "0"))
        except Exception:
            hwheel = 0
        try:
            down = int(params.get("down", "0"))
        except Exception:
            down = 0
        try:
            up = int(params.get("up", "0"))
        except Exception:
            up = 0
        respond(conn, "ok")
        mouse_action(btn, dx, dy, wheel, down, up, hwheel)
        return
    return respond(conn, "not found", code="404 Not Found")


print("starting AP", SSID)
wifi.radio.start_ap(SSID, PASSWORD)
print("AP IP:", wifi.radio.ipv4_address_ap)

pool = socketpool.SocketPool(wifi.radio)
srv = pool.socket()
srv.bind(("0.0.0.0", PORT))
srv.listen(4)
srv.setblocking(False)
print("HTTP+WS ready on port", PORT)


def _serve_http(conn):
    """处理一条 HTTP 连接（读完整请求头 → handle → 关闭）。"""
    try:
        conn.settimeout(1.0)
        req = bytearray()
        for _ in range(16):
            try:
                n = conn.recv_into(REQ_BUF, len(REQ_BUF))
            except Exception:
                break
            if n <= 0:
                break
            req.extend(REQ_BUF[:n])
            if b"\r\n\r\n" in req:
                break
        try:
            conn.settimeout(None)
        except Exception:
            pass
        if len(req) > 0:
            handle(conn, bytes(req))
    except Exception as e:
        print("http err:", repr(e))
    finally:
        # WS 升级的连接不能关闭；由 handle() 加入 _WS_CLIENTS
        if conn not in _WS_CLIENTS:
            try:
                conn.close()
            except Exception:
                pass


poller = select.poll()
poller.register(srv, select.POLLIN)

while True:
    try:
        _release_stale()
        try:
            events = poller.poll(10)  # 10ms 上限，WS 位移帧更快被处理
        except Exception as e:
            print("poll err:", repr(e))
            time.sleep(0.05)
            continue
        for sock, ev in events:
            if sock == srv:
                # 接受所有待处理连接（非阻塞）
                while True:
                    try:
                        conn, addr = srv.accept()
                    except Exception:
                        break
                    _serve_http(conn)
                    # 若升级为 WS，设为非阻塞并注册进 poller
                    if conn in _WS_CLIENTS:
                        try:
                            conn.setblocking(False)
                            conn.settimeout(0)
                            poller.register(conn, select.POLLIN)
                        except Exception:
                            pass
            else:
                # WS 客户端可读
                if not _ws_pump(sock):
                    _ws_close(sock)
        # 限流残留 drain：socket 可能已无新数据(poll 不再触发)，主动把待处理帧继续消化
        for sock in list(_WS_CLIENTS):
            # 仅对该连接确实有残留字节时 drain，避免无谓 recv
            for item in _WS_PENDING:
                if item[0] is sock and len(item[1]) >= 2:
                    if not _ws_pump(sock):
                        _ws_close(sock)
                    break
    except Exception as e:
        # 兜底：任何未预料异常都不能让 code.py 退出（否则设备失去响应=死机）
        print("loop err:", repr(e))
        time.sleep(0.05)
