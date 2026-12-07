# ESP32-S2 WiFi 虚拟键盘 - CircuitPython 10.x
# 零外部依赖：仅用内置 wifi / socketpool / usb_hid
# 配合 boot.py 启用 USB HID 键盘；原生 USB 口接 N1。
# 手机连 AP "ESP32S2-KEYBOARD" / 12345678，打开 http://192.168.4.1

import time
import wifi
import socketpool
import usb_hid

SSID = "ESP32S2-KEYBOARD"
PASSWORD = "12345678"
PORT = 80
MAX_TEXT = 200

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

def send_report(mods, keys):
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
    try:
        time.sleep(0.05)
        kbd.send_report(_ZERO)
    except Exception:
        pass


# 鼠标报告：4 字节 [buttons, dx, dy, wheel]
# buttons: bit0=左键 bit1=右键 bit2=中键；dx/dy/wheel 为有符号位移
_MRPT = bytearray(4)

def _clip(v):
    if v > 127:
        return 127
    if v < -127:
        return -127
    return v


_MOUSE_HELD = 0


def _mouse_report(btn=0, dx=0, dy=0, wheel=0):
    _MRPT[0] = btn & 0x07
    _MRPT[1] = _clip(dx) & 0xFF
    _MRPT[2] = _clip(dy) & 0xFF
    _MRPT[3] = _clip(wheel) & 0xFF
    mouse.send_report(_MRPT)


def mouse_action(btn=0, dx=0, dy=0, wheel=0, down=0, up=0):
    """发送点击、位移、滚轮，或按住/释放按键；按住状态跨请求保持。"""
    global _MOUSE_HELD
    if mouse is None:
        return
    try:
        _MOUSE_HELD = (_MOUSE_HELD | (down & 0x07)) & ~(up & 0x07)
        if btn:
            _mouse_report(_MOUSE_HELD | (btn & 0x07))
            time.sleep(0.03)
            _mouse_report(_MOUSE_HELD)
        if dx or dy or wheel:
            _mouse_report(_MOUSE_HELD, dx, dy, wheel)
            _mouse_report(_MOUSE_HELD)
        elif down or up:
            _mouse_report(_MOUSE_HELD)
    except Exception:
        pass


def tap(hex_codes):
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


BASE = {
    " ": 0x2C, "-": 0x2D, "=": 0x2E, "[": 0x2F, "]": 0x30,
    "\\": 0x31, ";": 0x33, "'": 0x34, "`": 0x35, ",": 0x36,
    ".": 0x37, "/": 0x38,
}
SHIFTED = {
    "!": 0x1E, "@": 0x1F, "#": 0x20, "$": 0x21, "%": 0x22,
    "^": 0x23, "&": 0x24, "*": 0x25, "(": 0x26, ")": 0x27,
    "_": 0x2D, "+": 0x2E, "{": 0x2F, "}": 0x30, "|": 0x31,
    ":": 0x33, '"': 0x34, "~": 0x35, "<": 0x36, ">": 0x37, "?": 0x38,
}


def type_text(s):
    for ch in s[:MAX_TEXT]:
        o = ord(ch)
        if 0x61 <= o <= 0x7A:
            send_report(0, [o - 0x61 + 0x04])
        elif 0x41 <= o <= 0x5A:
            send_report(LSHIFT, [o - 0x41 + 0x04])
        elif 0x31 <= o <= 0x39:
            send_report(0, [o - 0x31 + 0x1E])
        elif o == 0x30:
            send_report(0, [0x27])
        elif ch in BASE:
            send_report(0, [BASE[ch]])
        elif ch in SHIFTED:
            send_report(LSHIFT, [SHIFTED[ch]])
        elif ch == "\n":
            send_report(0, [0x28])
        time.sleep(0.01)


REQ_BUF = bytearray(2048)

HTML = r"""
<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no"><title>ESP32-S2 虚拟键盘</title><script>setTimeout(function(){window.__kbdReady||location.reload()},3e3),document.addEventListener("dblclick",function(e){e.preventDefault()},!1),document.addEventListener("gesturestart",function(e){e.preventDefault()},!1),document.addEventListener("gesturechange",function(e){e.preventDefault()},!1),document.addEventListener("touchstart",function(e){e.touches.length>1&&e.preventDefault()},{passive:!1,capture:!0}),document.addEventListener("touchmove",function(e){e.touches.length>1&&e.preventDefault()},{passive:!1,capture:!0});</script><style> :root{--bg:#f5f6f8;--card:#fff;--key:#fff;--keyb:#d9dce1;--accent:#2b6cb0;--text:#1a202c;--pad1:#fafbfc;--pad2:#eef1f5;--padA1:#e6f0fa;--padA2:#d9e8f7;--sel:#f6ad55;--selT:#222}html[data-theme=dark]{--bg:#1a202c;--card:#2d3748;--key:#2d3748;--keyb:#4a5568;--accent:#63b3ed;--text:#e2e8f0;--pad1:#2d3748;--pad2:#1a202c;--padA1:#2c5282;--padA2:#2b6cb0;--sel:#dd6b20;--selT:#fff}html[data-theme=dusk]{--bg:#2d3142;--card:#3f445c;--key:#4a5068;--keyb:#6b7191;--accent:#9f7aea;--text:#edf2f7;--pad1:#3f445c;--pad2:#2d3142;--padA1:#553c7a;--padA2:#6b46c1;--sel:#b7791f;--selT:#fff}
html[data-theme=ocean]{--bg:#e8f4f8;--card:#fff;--key:#fff;--keyb:#b8d8e8;--accent:#0e7490;--text:#134e4a;--pad1:#f0fafd;--pad2:#d8eef5;--padA1:#c3e8f5;--padA2:#9fd5e8;--sel:#f59e0b;--selT:#222}
html[data-theme=forest]{--bg:#eef5e9;--card:#fff;--key:#fff;--keyb:#c3ddb0;--accent:#3f7d20;--text:#1e3a1e;--pad1:#f5fbf0;--pad2:#e2efd8;--padA1:#d5ebc7;--padA2:#b9dc9f;--sel:#dd6b20;--selT:#fff}
html[data-theme=sepia]{--bg:#f5efe4;--card:#fffaf0;--key:#fffaf0;--keyb:#e0d4b8;--accent:#975a16;--text:#3d2c1e;--pad1:#faf4e8;--pad2:#efe3cc;--padA1:#f3e4c8;--padA2:#e8d3ab;--sel:#c05621;--selT:#fff}
html[data-theme=graphite]{--bg:#1a1a1a;--card:#262626;--key:#303030;--keyb:#4d4d4d;--accent:#a3a3a3;--text:#e5e5e5;--pad1:#262626;--pad2:#141414;--padA1:#3d3d3d;--padA2:#525252;--sel:#737373;--selT:#fff}html[data-theme=light]{--bg:#f5f6f8;--card:#fff;--key:#fff;--keyb:#d9dce1;--accent:#2b6cb0;--text:#1a202c;--pad1:#fafbfc;--pad2:#eef1f5;--padA1:#e6f0fa;--padA2:#d9e8f7;--sel:#f6ad55;--selT:#222}*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}html,body{touch-action:pan-x pan-y;overscroll-behavior:none}button,textarea{touch-action:pan-x pan-y}html{height:100%}body{margin:0 auto;min-height:100dvh;display:flex;flex-direction:column;font-family:Arial,sans-serif;background:var(--bg);color:var(--text);padding:10px;max-width:820px}.card{background:var(--card);border-radius:10px;padding:10px;margin-bottom:10px;box-shadow:0 1px 3px rgba(0,0,0,.08)}textarea{width:100%;min-height:66px;font-size:16px;padding:8px;border:1px solid #ccc;border-radius:6px;resize:vertical}.row{display:flex;gap:6px;margin-top:8px;flex-wrap:wrap}button{font:inherit;font-size:14px;padding:8px 10px;border:1px solid var(--keyb);border-bottom-width:3px;border-radius:6px;background:var(--key);color:var(--text);cursor:pointer;min-width:38px;user-select:none;-webkit-user-select:none;-webkit-touch-callout:none}button:active{transform:translateY(1px);border-bottom-width:1px}button.primary{background:var(--accent);color:#fff;border-color:#1f5a99}button.mod.active{background:var(--sel);color:var(--selT);border-color:var(--sel)}button.wide{flex:1}.kbd{display:flex;flex-direction:column;gap:5px}.krow{display:flex;gap:4px;justify-content:center}.krow button{flex:1 1 0;min-width:0;height:44px;padding:8px 1px;font-size:13px;overflow:hidden;white-space:nowrap}#status{font-size:12px;color:#2f855a;font-weight:normal;margin:2px 0 6px}.tabs{display:flex;gap:6px;margin-bottom:10px}.tabs button{flex:1;padding:10px;font-size:14px;border-radius:8px}.tabs button.active{background:var(--accent);color:#fff;border-color:#1f5a99}.set-group{margin-bottom:14px}.set-group h3{margin:0 0 8px;font-size:14px}.swatches{display:flex;gap:8px;flex-wrap:wrap}.swatches button{display:flex;flex-direction:column;align-items:center;gap:4px;padding:8px 10px}.swatch{width:26px;height:26px;border-radius:50%;border:2px solid #ccc}.swatches button.sel{border-color:var(--accent);box-shadow:0 0 0 2px var(--accent) inset}.seg{display:flex;gap:8px}.seg button{flex:1}.cgrid{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:6px}.cgrid label{display:flex;align-items:center;gap:6px;font-size:12px;padding:5px 6px;border:1px solid var(--keyb);border-radius:6px;background:var(--key)}.cgrid input[type=color]{width:34px;height:26px;padding:0;border:1px solid var(--keyb);border-radius:4px;background:none;cursor:pointer;flex:none}#cbox{display:none;margin-top:10px}#cbox.on{display:block}.page{display:none;flex:1;min-height:0;flex-direction:column}.page.on{display:flex} #page-kbd>.card:first-child{flex:1;min-height:0;display:flex;flex-direction:column}#page-kbd>.card:first-child textarea{flex:1;min-height:52px} #page-pad>.card{flex:1;min-height:0;display:flex;flex-direction:column}#page-pad #pad{flex:1;min-height:0}#pad{touch-action:none;position:relative;width:100%;height:60vh;min-height:340px;border:2px dashed var(--keyb);border-radius:12px;background:linear-gradient(135deg,var(--pad1),var(--pad2));display:flex;align-items:center;justify-content:center;text-align:center;color:#718096;font-size:14px;padding:16px;user-select:none;-webkit-user-select:none}#pad.active{background:linear-gradient(135deg,var(--padA1),var(--padA2));border-color:var(--accent)}#mbtns{display:flex;gap:6px;margin-top:8px}#mbtns button{flex:1;padding:10px 4px;touch-action:none}@media(max-width:600px){.tabs{margin-bottom:6px}.tabs button{padding:8px;font-size:13px}#pad{height:64vh;min-height:300px;font-size:12px}body{padding:6px}.card{padding:6px;border-radius:8px;margin-bottom:6px}textarea{min-height:52px;font-size:16px;padding:6px}.row{gap:4px;margin-top:6px}button{font-size:12px;padding:6px 2px}.krow{gap:2px}.krow button{height:42px;font-size:12px;padding:6px 0;border-radius:4px}} @media(orientation:landscape){body{display:block;height:auto;min-height:0;overflow:visible;padding:4px 6px;max-width:none}.tabs{flex-direction:column;position:fixed;left:4px;top:4px;bottom:4px;width:44px;margin:0;gap:6px;z-index:10}.tabs button{flex:1;min-height:0;padding:4px 2px;font-size:12px;writing-mode:vertical-rl;text-orientation:upright;letter-spacing:2px}.page{padding-left:54px;padding-right:56px}.page.on{display:block}.card{padding:4px;margin-bottom:4px}#page-kbd>.card:first-child textarea{min-height:52px}#page-pad #pad{height:calc(100vh - 16px);min-height:340px}.krow{gap:3px}.krow button{height:38px;font-size:12px;padding:2px 0}}</style></head><body><div id="status">就绪</div><div class="tabs"><button id="tab-kbd" class="active" onclick="showPage('kbd')">⌨ 键盘</button><button id="tab-pad" onclick="showPage('pad')">▣ 触摸板</button><button id="tab-set" onclick="showPage('set')">⚙ 设置</button></div><div class="page on" id="page-kbd"><div class="card"><textarea id="text" placeholder="输入英文、数字、符号后点发送，将在 N1 上逐字键入（不支持中文）。"></textarea><div class="row"><button class="primary wide" id="send">发送文本</button><button id="enter">回车</button><button id="clear">清空</button></div></div><div class="card"><div class="krow" id="mods"><button class="mod" data-mod="E0">Ctrl</button><button class="mod" data-mod="E1">⇧</button><button class="mod" data-mod="E2">Alt</button><button class="mod" data-mod="E3">⊞</button><button class="mod" data-mod="E4">RCtrl</button><button class="mod" data-mod="E5">R⇧</button><button class="mod" data-mod="E6">AltG</button></div><div class="hint">修饰键为粘滞模式：点亮后再点字母即为组合键，再点一次取消。</div><div class="kbd" id="kbd"></div></div></div><!-- /page-kbd --><div class="page" id="page-pad"><div class="card"><div id="pad"><div>单指滑动=移动<br>轻点=左键<br>双击第二下按住=拖动<br>双指轻点=右键<br>双指滑动=滚动</div></div><div id="mbtns"><button data-mouse="1">左键</button><button data-mouse="4">中键</button><button data-mouse="2">右键</button></div></div></div><!-- /page-pad --><div class="page" id="page-set"><div class="card"><div class="set-group"><h3>配色</h3><div class="swatches" id="themes"><button data-theme="light"><span class="swatch" style="background:linear-gradient(135deg,#f5f6f8 50%,#fff 50%)"></span>浅色</button><button data-theme="dark"><span class="swatch" style="background:linear-gradient(135deg,#1a202c 50%,#2d3748 50%)"></span>深色</button><button data-theme="dusk"><span class="swatch" style="background:linear-gradient(135deg,#2d3142 50%,#9f7aea 50%)"></span>暮紫</button><button data-theme="ocean"><span class="swatch" style="background:linear-gradient(135deg,#e8f4f8 50%,#0e7490 50%)"></span>海洋</button><button data-theme="forest"><span class="swatch" style="background:linear-gradient(135deg,#eef5e9 50%,#3f7d20 50%)"></span>森林</button><button data-theme="sepia"><span class="swatch" style="background:linear-gradient(135deg,#f5efe4 50%,#975a16 50%)"></span>怀旧</button><button data-theme="graphite"><span class="swatch" style="background:linear-gradient(135deg,#262626 50%,#a3a3a3 50%)"></span>石墨</button><button data-theme="custom"><span class="swatch" style="background:conic-gradient(#f00,#ff0,#0f0,#0ff,#00f,#f0f,#f00)"></span>自定义</button></div><div id="cbox"><div class="cgrid" id="cgrid"></div><div class="row"><button id="creset">恢复默认色</button></div></div></div><div class="set-group"><h3>双指滚动方向</h3><div class="seg" id="wheelDir"><button data-dir="1">自然（手指上滑内容上移）</button><button data-dir="-1">反向（手指上滑内容下移）</button></div></div><div class="hint">设置保存在本机浏览器中，刷新后依然有效。</div></div></div>
<!-- /page-set --><script>const layout="Ins|49;Hm|4A;Pu|4B;Pd|4E;End|4D;Del|4C;C+C|E0,06;C+V|E0,19;C+A|E0,04~Esc|29;F1|3A;F2|3B;F3|3C;F4|3D;F5|3E;F6|3F;F7|40;F8|41;F9|42;F10|43;F11|44;F12|45~`|35;1|1E;2|1F;3|20;4|21;5|22;6|23;7|24;8|25;9|26;0|27;-|2D;=|2E;⌫|2A~Tab|2B;Q|14;W|1A;E|08;R|15;T|17;Y|1C;U|18;I|0C;O|12;P|13;[|2F;]|30;|31~⇪|39;A|04;S|16;D|07;F|09;G|0A;H|0B;J|0D;K|0E;L|0F;|33;'|34;↵|28|2~⇧|E1;Z|1D;X|1B;C|06;V|19;B|05;N|11;M|10;,|36;.|37;/|38;⇧|E5~Ctrl|E0;⊞|E3;Alt|E2;Space|2C|5;AltG|E6;Ctrl|E4;←|50;↑|52;↓|51;→|4F".split("~").map(e=>e.split(";").map(e=>{const t=e.split("|"),n=[t[0],t[1]];return t[2]&&(n[2]=+t[2]),n})),activeMods=new Set,statusEl=document.getElementById("status");fetch("/status").then(e=>e.json()).then(e=>{e.mouse||(statusEl.textContent="鼠标未启用")}).catch(()=>{});let busy=!1,queue=[];function pump(){if(busy||!queue.length)return;busy=!0;const e=queue.shift();run(e.url,e.msg,0)}function run(e,t,n){fetch(e).then(e=>{if(!e.ok)throw new Error("HTTP "+e.status);statusEl.textContent=t||"已发送",busy=!1,pump()}).catch(()=>{n<2?setTimeout(()=>run(e,t,n+1),150):(statusEl.textContent="发送失败",busy=!1,pump())})}function enqueue(e,t){queue.push({url:e,msg:t}),pump()}function send(e){enqueue("/key?codes="+e,"已发送")}function withMods(e){return[...activeMods,...e.split(",")].join(",")}let pendX=0,pendY=0,pendW=0,mouseSending=!1;function pumpMouse(){if(mouseSending||!(pendX||pendY||pendW))return;const e=pendX,t=pendY,n=pendW;pendX=pendY=pendW=0,mouseSending=!0,fetch("/mouse?x="+e+"&y="+t+(n?"&wheel="+(n>0?1:-1):"")).catch(()=>{}).then(()=>{mouseSending=!1,pumpMouse()})}function sendMove(e,t,n){pendX+=e,pendY+=t,pendW+=n,pumpMouse()}const kbd=document.getElementById("kbd");function showPage(e){["kbd","pad","set"].forEach(t=>{document.getElementById("page-"+t).classList.toggle("on",t===e),document.getElementById("tab-"+t).classList.toggle("active",t===e)})}
let wheelDir=1;try{wheelDir=parseInt(localStorage.getItem("wheelDir")||"1",10)||1}catch(e){}let theme=localStorage.getItem("theme")||"light";const CV=[["bg","背景"],["card","卡片"],["key","按键"],["keyb","边框"],["accent","强调"],["text","文字"],["pad1","触摸板1"],["pad2","触摸板2"],["padA1","按下1"],["padA2","按下2"],["sel","选中"],["selT","选中字"]],CDEF={bg:"#f5f6f8",card:"#ffffff",key:"#ffffff",keyb:"#d9dce1",accent:"#2b6cb0",text:"#1a202c",pad1:"#fafbfc",pad2:"#eef1f5",padA1:"#e6f0fa",padA2:"#d9e8f7",sel:"#f6ad55",selT:"#222222"};let cc=Object.assign({},CDEF);try{cc=Object.assign(cc,JSON.parse(localStorage.getItem("customColors")||"{}"))}catch(e){}const CINP={},cg=document.getElementById("cgrid");CV.forEach(p=>{const k=p[0],l=document.createElement("label"),i=document.createElement("input");l.textContent=p[1],i.type="color",i.value=cc[k],CINP[k]=i,i.oninput=()=>{cc[k]=i.value;applyTheme("custom");try{localStorage.setItem("customColors",JSON.stringify(cc))}catch(e){}},l.appendChild(i),cg.appendChild(l)});function applyTheme(t){const el=document.documentElement;if("custom"===t){el.removeAttribute("data-theme");CV.forEach(p=>el.style.setProperty("--"+p[0],cc[p[0]]))}else{el.setAttribute("data-theme",t);CV.forEach(p=>el.style.removeProperty("--"+p[0]))}document.getElementById("cbox").classList.toggle("on","custom"===t);document.querySelectorAll("#themes button").forEach(e=>e.classList.toggle("sel",e.dataset.theme===t));theme=t;try{localStorage.setItem("theme",t)}catch(e){}}function setWheelDir(d){wheelDir=d;document.querySelectorAll("#wheelDir button").forEach(e=>e.classList.toggle("sel",+e.dataset.dir===d));try{localStorage.setItem("wheelDir",""+d)}catch(e){}}document.getElementById("creset").onclick=()=>{cc=Object.assign({},CDEF);CV.forEach(p=>CINP[p[0]].value=cc[p[0]]);applyTheme("custom");try{localStorage.setItem("customColors",JSON.stringify(cc))}catch(e){}};applyTheme(theme);setWheelDir(wheelDir);document.querySelectorAll("#themes button").forEach(e=>e.onclick=()=>applyTheme(e.dataset.theme));document.querySelectorAll("#wheelDir button").forEach(e=>e.onclick=()=>setWheelDir(+e.dataset.dir));layout.forEach(e=>{const t=document.createElement("div");t.className="krow",e.forEach(([e,n,o])=>{const s=document.createElement("button");s.textContent=e,o&&(s.style.flex=o+" 1 0"),s.onclick=()=>send(withMods(n)),t.appendChild(s)}),kbd.appendChild(t)}),document.querySelectorAll("#mods button").forEach(e=>{e.onclick=()=>{const t=e.dataset.mod;activeMods.has(t)?(activeMods.delete(t),e.classList.remove("active")):(activeMods.add(t),e.classList.add("active"))}}),document.getElementById("send").onclick=()=>{const e=document.getElementById("text").value;e&&(/[^\x00-\x7F]/.test(e)?statusEl.textContent="不支持中文，请用英文/拼音":enqueue("/type?text="+encodeURIComponent(e),"已发送 "+e.length+" 字符"))},document.getElementById("enter").onclick=()=>send("28"),document.getElementById("clear").onclick=()=>{document.getElementById("text").value=""};const pad=document.getElementById("pad"),SENS=2.5,SLOP=8,WHEEL_PX=18,MOVE_MS=25,DOUBLE_MS=340,HOLD_MS=110,TAP_MS=250;let ts=0,n0=0,moved=!1,mx=0,my=0,nx=0,ny=0,wacc=0,accX=0,accY=0,moveTimer=null,gestureDone=!1,inGesture=!1,lastTap=0,clickTimer=null,holdTimer=null,second=!1,secondAt=0,drag=!1,heldBtn=0,mouseChain=Promise.resolve();function mouseCmd(e,t){return t&&(statusEl.textContent=t),mouseChain=mouseChain.then(()=>fetch(e).catch(()=>{})),mouseChain}function setHeld(e,t){t!==!!(heldBtn&e)&&(heldBtn=t?heldBtn|e:heldBtn&~e,mouseCmd("/mouse?"+(t?"down=":"up=")+e,t?"按住":"释放"))}function pts(e){return[].filter.call(e.touches,t=>pad.contains(t.target))}function center(e){let t=0,n=0;for(const o of e)t+=o.clientX,n+=o.clientY;return{x:t/e.length,y:n/e.length}}function cancelClick(){clickTimer&&(clearTimeout(clickTimer),clickTimer=null)}function startDrag(){drag||(drag=!0,moved=!0,mouseCmd("/mouse?down=1","按住拖动"))}function flushMove(){moveTimer=null;const e=Math.round(2.5*accX),t=Math.round(2.5*accY);accX=0,accY=0,(e||t)&&(drag||heldBtn?mouseCmd("/mouse?x="+e+"&y="+t):sendMove(e,t,0))}function addMove(e,t){accX+=e,accY+=t,moveTimer||(moveTimer=setTimeout(flushMove,25))}function endDrag(){holdTimer&&(clearTimeout(holdTimer),holdTimer=null),moveTimer&&(clearTimeout(moveTimer),moveTimer=null,flushMove()),drag&&(drag=!1,mouseCmd("/mouse?up=1")),second=!1,lastTap=0,moved=!0}function padEnd(e){if(e.preventDefault(),pts(e).length>0){moveTimer&&(clearTimeout(moveTimer),moveTimer=null,flushMove());return}if(gestureDone)return;gestureDone=!0,inGesture=!1,pad.classList.remove("active"),moveTimer&&(clearTimeout(moveTimer),moveTimer=null,flushMove());if(second){if(holdTimer&&(clearTimeout(holdTimer),holdTimer=null),drag)endDrag();else second=!1,lastTap=0,!moved&&Date.now()-secondAt<250&&(mouseCmd("/mouse?btn=1"),mouseCmd("/mouse?btn=1","双击"));lastTap=0;return}if(drag){endDrag();return}if(!moved&&!heldBtn){n0>=2?(mouseCmd("/mouse?btn=2","右键"),lastTap=0):Date.now()-ts<250?(lastTap=Date.now(),clickTimer=setTimeout(()=>{clickTimer=null,mouseCmd("/mouse?btn=1","左键"),lastTap=0},340)):(mouseCmd("/mouse?btn=1","左键"),lastTap=0)}else lastTap=0}document.querySelectorAll("#mbtns button").forEach(e=>{const t=parseInt(e.dataset.mouse,10);e.addEventListener("contextmenu",n=>n.preventDefault()),e.addEventListener("pointerdown",n=>{n.preventDefault(),e.setPointerCapture&&e.setPointerCapture(n.pointerId),setHeld(t,!0)}),["pointerup","pointercancel","lostpointercapture"].forEach(n=>e.addEventListener(n,e=>{e.preventDefault(),setHeld(t,!1)}))}),pad.addEventListener("touchstart",e=>{e.preventDefault();const a=pts(e),t=center(a),n=Date.now();if(!inGesture||gestureDone){if(inGesture=!0,gestureDone=!1,ts=n,n0=a.length,moved=!1,wacc=0,mx=nx=t.x,my=ny=t.y,accX=0,accY=0,moveTimer&&(clearTimeout(moveTimer),moveTimer=null),cancelClick(),second=!1,heldBtn)return lastTap=0,void pad.classList.add("active");1===n0&&n-lastTap<340?(second=!0,secondAt=n,lastTap=0,holdTimer=setTimeout(startDrag,110)):lastTap=0,pad.classList.add("active")}else drag?endDrag():second&&(holdTimer&&(clearTimeout(holdTimer),holdTimer=null),second=!1,lastTap=0),n0=a.length,mx=nx=t.x,my=ny=t.y,ts=n},{passive:!1}),pad.addEventListener("touchmove",e=>{e.preventDefault();const a=pts(e),t=center(a);if(a.length>=2){drag?endDrag():second&&(holdTimer&&(clearTimeout(holdTimer),holdTimer=null),second=!1,lastTap=0);const e=t.y-my;my=t.y,nx=t.x,ny=t.y,wacc-=e;let n=0;for(;wacc>=18;)n++,wacc-=18;for(;wacc<=-18;)n--,wacc+=18;n&&(n*=wheelDir,heldBtn?mouseCmd("/mouse?wheel="+(n>0?1:-1)):sendMove(0,0,n),moved=!0),moveTimer&&(clearTimeout(moveTimer),moveTimer=null,accX=0,accY=0)}else if(1===a.length&&1===n0){const e=t.x-nx,n=t.y-ny;nx=t.x,ny=t.y,drag||second||!(Math.abs(t.x-mx)>8||Math.abs(t.y-my)>8)||(moved=!0),second&&!drag&&(Math.abs(t.x-mx)>8||Math.abs(t.y-my)>8||Date.now()-secondAt>=110)&&startDrag(),(moved||second||heldBtn)&&addMove(e,n)}},{passive:!1}),pad.addEventListener("touchend",padEnd,{passive:!1}),pad.addEventListener("touchcancel",padEnd,{passive:!1}),window.__kbdReady=1;</script></body></html>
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

    if path in ("/", "/index.html"):
        return respond(conn, HTML, "text/html; charset=utf-8")
    if path == "/status":
        import json
        respond(conn, json.dumps({"mouse": mouse is not None, "kbd": kbd is not None}),
                "application/json")
        return
    if path == "/key":
        codes = url_decode(params.get("codes", "")).split(",")
        respond(conn, "ok")
        tap(codes)
        return
    if path == "/type":
        txt = url_decode(params.get("text", ""))
        respond(conn, "ok")
        type_text(txt)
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
            down = int(params.get("down", "0"))
        except Exception:
            down = 0
        try:
            up = int(params.get("up", "0"))
        except Exception:
            up = 0
        respond(conn, "ok")
        mouse_action(btn, dx, dy, wheel, down, up)
        return
    return respond(conn, "not found", code="404 Not Found")


print("starting AP", SSID)
wifi.radio.start_ap(SSID, PASSWORD)
print("AP IP:", wifi.radio.ipv4_address_ap)

pool = socketpool.SocketPool(wifi.radio)
srv = pool.socket()
srv.bind(("0.0.0.0", PORT))
srv.listen(2)
print("HTTP ready on port", PORT)

while True:
    try:
        conn, addr = srv.accept()
    except Exception as e:
        print("accept err:", e)
        time.sleep(0.1)
        continue
    try:
        # 读到完整请求头(\r\n\r\n)再响应，避免未读数据触发 RST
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
        # 读完请求后取消超时，避免大响应发送被超时截断
        try:
            conn.settimeout(None)
        except Exception:
            pass
        if len(req) > 0:
            handle(conn, bytes(req))
    except Exception as e:
        print("http err:", repr(e))
    finally:
        try:
            conn.close()
        except Exception:
            pass
