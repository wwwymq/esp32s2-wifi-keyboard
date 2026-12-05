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


def mouse_action(btn=0, dx=0, dy=0, wheel=0):
    """发送一次鼠标动作：按键点击和/或位移/滚轮。

    鼠标相对位移一帧即可表达（限幅 ±127），不再拆成多帧，
    减少 USB HID 报告数量以降低延迟。小位移用 &0xFF 保留有符号值。
    """
    if mouse is None:
        return
    try:
        # 位移/滚轮：单次 report + 归零帧
        if dx or dy or wheel:
            _MRPT[0] = 0
            _MRPT[1] = _clip(dx) & 0xFF
            _MRPT[2] = _clip(dy) & 0xFF
            _MRPT[3] = _clip(wheel) & 0xFF
            mouse.send_report(_MRPT)
            _MRPT[1] = 0
            _MRPT[2] = 0
            _MRPT[3] = 0
            mouse.send_report(_MRPT)
        # 按键点击：按下→释放
        if btn:
            _MRPT[0] = btn & 0x07
            _MRPT[1] = 0
            _MRPT[2] = 0
            _MRPT[3] = 0
            mouse.send_report(_MRPT)
            time.sleep(0.03)
            _MRPT[0] = 0
            mouse.send_report(_MRPT)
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
<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no">
<title>ESP32-S2 虚拟键盘</title>
<script>
// 页面若被截断（JS 未执行到底），3 秒后自动重载自愈
setTimeout(function(){ if(!window.__kbdReady) location.reload(); }, 3000);
</script>
<style>
  :root{--bg:#f5f6f8;--card:#fff;--key:#fff;--keyb:#d9dce1;--accent:#2b6cb0;--text:#1a202c}
  *{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
  html{height:100%}
  body{margin:0 auto;min-height:100vh;min-height:100dvh;display:flex;flex-direction:column;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,"Helvetica Neue",Arial,sans-serif;background:var(--bg);color:var(--text);padding:10px;max-width:820px}
  h1{font-size:16px;margin:4px 0 10px}
  .card{background:var(--card);border-radius:10px;padding:10px;margin-bottom:10px;box-shadow:0 1px 3px rgba(0,0,0,.08)}
  textarea{width:100%;min-height:66px;font-size:16px;padding:8px;border:1px solid #ccc;border-radius:6px;resize:vertical}
  .row{display:flex;gap:6px;margin-top:8px;flex-wrap:wrap}
  button{font:inherit;font-size:14px;padding:8px 10px;border:1px solid var(--keyb);border-bottom-width:3px;border-radius:6px;background:var(--key);color:var(--text);cursor:pointer;min-width:38px}
  button:active{transform:translateY(1px);border-bottom-width:1px}
  button.primary{background:var(--accent);color:#fff;border-color:#1f5a99}
  button.mod.active{background:#f6ad55;color:#222;border-color:#c05621}
  button.wide{flex:1}
  .kbd{display:flex;flex-direction:column;gap:5px}
  .krow{display:flex;gap:4px;justify-content:center}
  .krow button{flex:1 1 0;min-width:0;height:44px;padding:8px 1px;font-size:13px;overflow:hidden;white-space:nowrap}
  .hint{font-size:12px;color:#666;margin-top:6px;line-height:1.5}
  #status{font-size:12px;color:#2f855a;font-weight:normal}
  .tabs{display:flex;gap:6px;margin-bottom:10px}
  .tabs button{flex:1;padding:10px;font-size:14px;border-radius:8px}
  .tabs button.active{background:var(--accent);color:#fff;border-color:#1f5a99}
  .page{display:none;flex:1;min-height:0;flex-direction:column}
  .page.on{display:flex}
  /* 键盘页：文本框吃掉剩余高度自适应，按钮保持固定高度不拉伸 */
  #page-kbd>.card:first-child{flex:1;min-height:0;display:flex;flex-direction:column}
  #page-kbd>.card:first-child textarea{flex:1;min-height:52px}
  /* 触摸板页：pad 填满剩余高度 */
  #page-pad>.card{flex:1;min-height:0;display:flex;flex-direction:column}
  #page-pad #pad{flex:1;min-height:0}
  #pad{touch-action:none;position:relative;width:100%;height:60vh;min-height:340px;
       border:2px dashed var(--keyb);border-radius:12px;background:linear-gradient(135deg,#fafbfc,#eef1f5);
       display:flex;align-items:center;justify-content:center;text-align:center;
       color:#718096;font-size:14px;padding:16px;user-select:none;-webkit-user-select:none}
  #pad.active{background:linear-gradient(135deg,#e6f0fa,#d9e8f7);border-color:var(--accent)}
  @media(max-width:600px){
    .tabs{margin-bottom:6px}
    .tabs button{padding:8px;font-size:13px}
    #pad{height:64vh;min-height:300px;font-size:12px}
    body{padding:6px}
    h1{font-size:14px;margin:2px 0 6px}
    .card{padding:6px;border-radius:8px;margin-bottom:6px}
    textarea{min-height:52px;font-size:16px;padding:6px}
    .row{gap:4px;margin-top:6px}
    button{font-size:12px;padding:6px 2px}
    .krow{gap:2px}
    .krow button{height:42px;font-size:12px;padding:6px 0;border-radius:4px}
    .hint{font-size:10px}
  }
  /* 横屏：切换键竖排靠左；不做高度自适应（浏览器标签栏占用无法用 CSS 消除），
     按内容自然排布、页面可滚动 */
  @media(orientation:landscape){
    body{display:block;height:auto;min-height:0;overflow:visible;
         padding:4px 6px;max-width:none}
    h1{display:none}
    .tabs{flex-direction:column;position:fixed;left:4px;top:4px;bottom:4px;
          width:44px;margin:0;gap:6px;z-index:10}
    .tabs button{flex:1;min-height:0;padding:4px 2px;font-size:12px;
                 writing-mode:vertical-rl;text-orientation:upright;letter-spacing:2px}
    .page{padding-left:54px}
    .page.on{display:block}
    .card{padding:4px;margin-bottom:4px}
    #page-kbd>.card:first-child textarea{min-height:52px}
    #page-pad #pad{height:300px;min-height:0}
    .hint{display:none}
    .krow{gap:3px}
    .krow button{height:38px;font-size:12px;padding:2px 0}
  }
</style>
</head>
<body>
<h1>ESP32-S2 虚拟键盘 <span id="status">就绪</span></h1>

<div class="tabs">
  <button id="tab-kbd" class="active" onclick="showPage('kbd')">⌨ 键盘</button>
  <button id="tab-pad" onclick="showPage('pad')">▣ 触摸板</button>
</div>

<div class="page on" id="page-kbd">
<div class="card">
  <textarea id="text" placeholder="输入英文、数字、符号后点发送，将在 N1 上逐字键入（不支持中文）。"></textarea>
  <div class="row">
    <button class="primary wide" id="send">发送文本</button>
    <button id="enter">回车</button>
    <button id="clear">清空</button>
  </div>
  <div class="hint">仅支持 ASCII 字符（英文/数字/符号）；换行转为回车。中文请在 N1 上用输入法，或改用拼音字母。</div>
</div>

<div class="card">
  <div class="krow" id="mods">
    <button class="mod" data-mod="E0">Ctrl</button>
    <button class="mod" data-mod="E1">⇧</button>
    <button class="mod" data-mod="E2">Alt</button>
    <button class="mod" data-mod="E3">⊞</button>
    <button class="mod" data-mod="E4">RCtrl</button>
    <button class="mod" data-mod="E5">R⇧</button>
    <button class="mod" data-mod="E6">AltG</button>
  </div>
  <div class="hint">修饰键为粘滞模式：点亮后再点字母即为组合键，再点一次取消。</div>
  <div class="kbd" id="kbd"></div>
</div>
</div><!-- /page-kbd -->

<div class="page" id="page-pad">
  <div class="card">
    <div id="pad">
      <div>单指滑动 = 移动光标<br>单指轻点 = 左键<br>双指轻点 = 右键<br>双指上下滑 = 滚动</div>
    </div>
    <div class="hint">像手机触摸板一样操作。单指滑动移动光标、轻点是左键；两指轻点是右键，两指一起上下滑是滚动。</div>
  </div>
</div><!-- /page-pad -->

<script>
const layout = [
  [['Esc','29'],['F1','3A'],['F2','3B'],['F3','3C'],['F4','3D'],['F5','3E'],['F6','3F'],['F7','40'],['F8','41'],['F9','42'],['F10','43'],['F11','44'],['F12','45']],
  [['`','35'],['1','1E'],['2','1F'],['3','20'],['4','21'],['5','22'],['6','23'],['7','24'],['8','25'],['9','26'],['0','27'],['-','2D'],['=','2E'],['⌫','2A']],
  [['Tab','2B'],['Q','14'],['W','1A'],['E','08'],['R','15'],['T','17'],['Y','1C'],['U','18'],['I','0C'],['O','12'],['P','13'],['[','2F'],[']','30'],['\\','31']],
  [['⇪','39'],['A','04'],['S','16'],['D','07'],['F','09'],['G','0A'],['H','0B'],['J','0D'],['K','0E'],['L','0F'],[';','33'],["'",'34'],['↵','28',2]],
  [['⇧','E1'],['Z','1D'],['X','1B'],['C','06'],['V','19'],['B','05'],['N','11'],['M','10'],[',','36'],['.','37'],['/','38'],['⇧','E5']],
  [['Ctrl','E0'],['⊞','E3'],['Alt','E2'],['AltG','E6'],['Ctrl','E4'],['←','50'],['↑','52'],['↓','51'],['→','4F']],
  [['Ins','49'],['Hm','4A'],['Pu','4B'],['Pd','4E'],['End','4D'],['Space','2C',5],['Del','4C'],['C+C','E0,06'],['C+V','E0,19'],['C+A','E0,04']]
];
const activeMods = new Set();
const statusEl = document.getElementById('status');

// 探测鼠标 HID 是否就绪，未就绪时给出明确提示（需改 boot.py 并硬复位）
fetch('/status').then(r=>r.json()).then(j=>{
  if(!j.mouse) statusEl.textContent='鼠标未启用';
}).catch(()=>{});

// 串行请求队列：ESP32 单线程，避免并发 fetch 造成请求堆积/失败
let busy = false, queue = [];
function pump(){
  if(busy || !queue.length) return;
  busy = true;
  const job = queue.shift();
  run(job.url, job.msg, 0);
}
function run(url, msg, attempt){
  fetch(url).then(r=>{
    if(!r.ok) throw new Error('HTTP ' + r.status);
    statusEl.textContent = msg || '已发送';
    busy = false; pump();
  }).catch(()=>{
    if(attempt < 2) setTimeout(()=>run(url, msg, attempt + 1), 150);
    else { statusEl.textContent = '发送失败'; busy = false; pump(); }
  });
}
function enqueue(url, msg){ queue.push({url:url, msg:msg}); pump(); }
function send(codes){ enqueue('/key?codes=' + codes, '已发送'); }
function withMods(base){ return [...activeMods, ...base.split(',')].join(','); }

// 鼠标快速通道：高频、可丢弃，不进可靠队列、不重试。
// 位移持续累积，通道空闲时才取用（pull 模型）；最多一个在途请求，绝不丢位移、不堆积。
let pendX=0,pendY=0,pendW=0,mouseSending=false;
function pumpMouse(){
  if(mouseSending || !(pendX||pendY||pendW)) return;
  const x=pendX,y=pendY,w=pendW; pendX=pendY=pendW=0; mouseSending=true;
  const url='/mouse?x='+x+'&y='+y+(w?('&wheel='+(w>0?1:-1)):'');
  fetch(url).catch(()=>{}).then(()=>{ mouseSending=false; pumpMouse(); });
}
function sendMove(x,y,w){ pendX+=x; pendY+=y; pendW+=w; pumpMouse(); }

const kbd = document.getElementById('kbd');
layout.forEach(row=>{
  const div = document.createElement('div'); div.className='krow';
  row.forEach(([label,codes,flex])=>{
    const b = document.createElement('button');
    b.textContent = label;
    if(flex) b.style.flex = flex+' 1 0';
    b.onclick = ()=>send(withMods(codes));
    div.appendChild(b);
  });
  kbd.appendChild(div);
});

document.querySelectorAll('#mods button').forEach(b=>{
  b.onclick = ()=>{
    const m = b.dataset.mod;
    if(activeMods.has(m)){ activeMods.delete(m); b.classList.remove('active'); }
    else { activeMods.add(m); b.classList.add('active'); }
  };
});

document.getElementById('send').onclick = ()=>{
  const t = document.getElementById('text').value;
  if(!t) return;
  // HID 键盘无法可靠输入中文；有非 ASCII 字符时明确提示，不静默失效
  if(/[^\x00-\x7F]/.test(t)){
    statusEl.textContent='不支持中文，请用英文/拼音';
    return;
  }
  enqueue('/type?text=' + encodeURIComponent(t), '已发送 ' + t.length + ' 字符');
};
document.getElementById('enter').onclick = ()=>send('28');
document.getElementById('clear').onclick = ()=>{ document.getElementById('text').value=''; };

// ===== 页面切换 =====
function showPage(which){
  document.getElementById('page-kbd').classList.toggle('on', which==='kbd');
  document.getElementById('page-pad').classList.toggle('on', which==='pad');
  document.getElementById('tab-kbd').classList.toggle('active', which==='kbd');
  document.getElementById('tab-pad').classList.toggle('active', which==='pad');
}

// ===== 触摸板手势 =====
// 单指滑动=移动光标，单指轻点=左键，双指轻点=右键，双指上下滑=滚轮
const pad=document.getElementById('pad');
const SENS=2.5;            // 移动灵敏度：手指像素 -> HID 增量
const SLOP=8;              // 判定"轻点"允许的手指抖动像素
const WHEEL_PX=18;         // 每滚动一格对应的手指位移像素（越小越灵敏）
const MOVE_MS=25;          // 移动节流：25ms (~40Hz)
let ts=0,n0=0,moved=false,mx=0,my=0,nx=0,ny=0,wacc=0;
let accX=0,accY=0,moveTimer=null,gestureDone=false,inGesture=false;

function center(e){
  let x=0,y=0;
  for(let i=0;i<e.touches.length;i++){x+=e.touches[i].clientX;y+=e.touches[i].clientY;}
  return {x:x/e.touches.length,y:y/e.touches.length};
}
function flushMove(){
  moveTimer=null;
  const x=Math.round(accX*SENS),y=Math.round(accY*SENS);
  accX=0;accY=0;
  if(x||y) sendMove(x,y,0);
}
function addMove(dx,dy){
  accX+=dx;accY+=dy;
  if(!moveTimer) moveTimer=setTimeout(flushMove,MOVE_MS);
}
pad.addEventListener('touchstart',e=>{
  e.preventDefault();
  const c=center(e);
  if(!inGesture || gestureDone){
    // 新手势（含上一手势已结束）：完整初始化
    inGesture=true; gestureDone=false;
    ts=Date.now(); n0=e.touches.length; moved=false; wacc=0;
    mx=nx=c.x; my=ny=c.y; accX=0; accY=0;
    if(moveTimer){clearTimeout(moveTimer);moveTimer=null;}
    pad.classList.add('active');
  }else{
    // 后续手指落下：更新手指数、基准点和起点时间（双指先后落下也宽容）
    n0=e.touches.length; mx=nx=c.x; my=ny=c.y; ts=Date.now();
  }
},{passive:false});
pad.addEventListener('touchmove',e=>{
  e.preventDefault();
  const c=center(e);
  if(e.touches.length>=2){
    // 双指：上下滑动 -> 滚轮
    const dy=c.y-my; my=c.y; nx=c.x; ny=c.y;
    wacc-=dy;
    let w=0;
    while(wacc>=WHEEL_PX){w++;wacc-=WHEEL_PX;}
    while(wacc<=-WHEEL_PX){w--;wacc+=WHEEL_PX;}
    if(w){ sendMove(0,0,w); moved=true; }
    if(moveTimer){clearTimeout(moveTimer);moveTimer=null;accX=0;accY=0;}
  }else if(e.touches.length===1 && n0===1){
    // 单指：滑动 -> 移动光标
    const dx=c.x-nx,dy=c.y-ny; nx=c.x; ny=c.y;
    if(Math.abs(c.x-mx)>SLOP||Math.abs(c.y-my)>SLOP) moved=true;
    if(moved) addMove(dx,dy);
  }
},{passive:false});
function padEnd(e){
  e.preventDefault();
  // 还有手指未离开（如双指先抬一根）时不判定，避免中途误触发
  if(e.touches.length>0){
    if(moveTimer){clearTimeout(moveTimer);moveTimer=null;flushMove();}
    return;
  }
  // 所有手指已离开：整个手势只判定一次（防 touchend/cancel 重复）
  if(gestureDone) return;
  gestureDone=true;
  inGesture=false;   // 手势结束，允许下一手势重新初始化
  pad.classList.remove('active');
  if(moveTimer){clearTimeout(moveTimer);moveTimer=null;flushMove();}
  if(!moved && Date.now()-ts<500){
    const btn=n0>=2?2:1; enqueue('/mouse?btn='+btn,btn===2?'右键':'左键');
  }
}
pad.addEventListener('touchend',padEnd,{passive:false});
pad.addEventListener('touchcancel',padEnd,{passive:false});
window.__kbdReady=1;
</script>
</body>
</html>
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
        respond(conn, "ok")
        mouse_action(btn, dx, dy, wheel)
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
