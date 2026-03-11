"""
BotNest - Telegram Bot Hosting
Single-file: just upload app.py + Dockerfile + requirements.txt
No folders needed!
"""
import os, sys, time, json, threading, subprocess, re
from datetime import datetime
from pathlib import Path
from flask import Flask, request, jsonify, Response, stream_with_context
from werkzeug.utils import secure_filename

app = Flask(__name__)
app.config['MAX_CONTENT_LENGTH'] = 32 * 1024 * 1024
BOTS_DIR = Path(__file__).parent / 'bots'
BOTS_DIR.mkdir(exist_ok=True)

registry = {}
lock = threading.Lock()

def slugify(name):
    return re.sub(r'[^a-z0-9_]', '_', name.lower().strip())[:40]

def now():
    return datetime.now().strftime('%H:%M:%S')

def logline(bot_id, msg):
    entry = f'[{now()}] {msg}'
    with lock:
        if bot_id in registry:
            registry[bot_id]['logs'].append(entry)
            if len(registry[bot_id]['logs']) > 1000:
                registry[bot_id]['logs'] = registry[bot_id]['logs'][-1000:]
    try:
        with open(BOTS_DIR / f'{bot_id}.log', 'a', encoding='utf-8') as f:
            f.write(entry + '\n')
    except Exception:
        pass

def snapshot(bot_id):
    b = registry[bot_id]
    proc = b.get('process')
    pid = None
    if proc:
        try:
            if proc.poll() is None:
                pid = proc.pid
        except Exception:
            pass
    return {
        'id': bot_id, 'name': b['name'],
        'script': Path(b['script']).name,
        'status': b['status'],
        'restarts': b['restart_count'],
        'pid': pid, 'started': b.get('started_at'),
    }

def stream_proc(bot_id, proc):
    try:
        for raw in iter(proc.stdout.readline, b''):
            line = raw.decode('utf-8', errors='replace').rstrip()
            if line:
                logline(bot_id, line)
    except Exception:
        pass

def launch(bot_id):
    with lock:
        if bot_id not in registry:
            return False
        b = registry[bot_id]
        script = b['script']
        env_map = dict(b.get('env_vars', {}))
    if not Path(script).exists():
        logline(bot_id, f'X Script not found: {script}')
        return False
    try:
        env = {**os.environ, **env_map}
        proc = subprocess.Popen(
            [sys.executable, '-u', script],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            env=env, cwd=str(Path(script).parent),
        )
        with lock:
            registry[bot_id]['process'] = proc
            registry[bot_id]['status'] = 'running'
            registry[bot_id]['started_at'] = datetime.now().isoformat()
        threading.Thread(target=stream_proc, args=(bot_id, proc), daemon=True).start()
        return True
    except Exception as e:
        logline(bot_id, f'X Launch failed: {e}')
        return False

def watchdog(bot_id, stop_event):
    while not stop_event.is_set():
        with lock:
            if bot_id not in registry:
                return
            proc = registry[bot_id].get('process')
        if proc is None:
            time.sleep(1)
            continue
        ret = proc.wait()
        if stop_event.is_set():
            return
        with lock:
            if bot_id not in registry or registry[bot_id]['status'] == 'stopped':
                return
            registry[bot_id]['restart_count'] += 1
            rc = registry[bot_id]['restart_count']
            registry[bot_id]['status'] = 'restarting'
        logline(bot_id, f'[!] Exited (code {ret}). Auto-restarting in 3s... (#{rc})')
        time.sleep(3)
        if stop_event.is_set():
            return
        ok = launch(bot_id)
        if ok:
            logline(bot_id, f'[OK] Restarted (PID {registry[bot_id]["process"].pid})')
        else:
            with lock:
                if bot_id in registry:
                    registry[bot_id]['status'] = 'error'
            logline(bot_id, '[X] Restart failed.')
            return

def do_start(bot_id):
    stop_ev = threading.Event()
    with lock:
        registry[bot_id]['_stop'] = stop_ev
    ok = launch(bot_id)
    if not ok:
        return False
    threading.Thread(target=watchdog, args=(bot_id, stop_ev), daemon=True).start()
    return True

def do_stop(bot_id):
    with lock:
        if bot_id not in registry:
            return
        b = registry[bot_id]
        b['status'] = 'stopped'
        stop_ev = b.get('_stop')
        proc = b.get('process')
    if stop_ev:
        stop_ev.set()
    if proc and proc.poll() is None:
        try:
            proc.terminate()
            proc.wait(timeout=6)
        except subprocess.TimeoutExpired:
            proc.kill()
        except Exception:
            pass

# HTML is loaded from a separate file if it exists, otherwise embedded
HTML_FILE = Path(__file__).parent / 'index.html'

EMBEDDED_HTML = open(HTML_FILE).read() if HTML_FILE.exists() else """<!DOCTYPE html>
<html><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>BotNest</title>
<link href="https://fonts.googleapis.com/css2?family=IBM+Plex+Mono:wght@400;600;700&family=Syne:wght@400;600;700;800&display=swap" rel="stylesheet">
<style>
*{margin:0;padding:0;box-sizing:border-box}
:root{--bg:#070a0f;--s1:#0c1018;--s2:#111724;--s3:#18202e;--b1:#1c2638;--b2:#26334d;--acc:#00ffb3;--acd:rgba(0,255,179,.1);--acg:rgba(0,255,179,.22);--red:#ff4466;--ylw:#ffcc00;--txt:#dde6f5;--t2:#7b90b8;--t3:#3a4a68;--mono:'IBM Plex Mono',monospace;--sans:'Syne',sans-serif;}
html,body{height:100%;overflow:hidden;background:var(--bg);color:var(--txt);font-family:var(--sans)}
*::-webkit-scrollbar{width:4px}*::-webkit-scrollbar-track{background:transparent}*::-webkit-scrollbar-thumb{background:var(--b2);border-radius:2px}
body::before{content:'';position:fixed;inset:0;pointer-events:none;background-image:linear-gradient(rgba(0,255,179,.03) 1px,transparent 1px),linear-gradient(90deg,rgba(0,255,179,.03) 1px,transparent 1px);background-size:40px 40px;z-index:0}
#topbar{position:relative;z-index:10;height:52px;display:flex;align-items:center;justify-content:space-between;padding:0 18px;border-bottom:1px solid var(--b1);background:var(--s1);flex-shrink:0}
.logo{display:flex;align-items:center;gap:9px;font-family:var(--mono);font-weight:700;font-size:15px}
.logo-sq{width:28px;height:28px;background:var(--acc);border-radius:6px;display:flex;align-items:center;justify-content:center;color:#000;font-size:14px}
.logo em{color:var(--acc);font-style:normal}
.top-r{display:flex;align-items:center;gap:10px}
#runBadge{font-family:var(--mono);font-size:11px;background:var(--acd);border:1px solid rgba(0,255,179,.2);color:var(--acc);padding:3px 11px;border-radius:100px;display:flex;align-items:center;gap:6px}
.pdot{width:6px;height:6px;border-radius:50%;background:var(--acc);animation:pls 2s ease infinite}
@keyframes pls{0%,100%{opacity:1;transform:scale(1)}50%{opacity:.2;transform:scale(.7)}}
#clk{font-family:var(--mono);font-size:11px;color:var(--t3)}
#shell{display:flex;height:calc(100vh - 52px);overflow:hidden;position:relative;z-index:1}
#sb{width:246px;flex-shrink:0;border-right:1px solid var(--b1);background:var(--s1);display:flex;flex-direction:column;overflow:hidden}
#sb-inner{flex:1;overflow-y:auto}
.sb-sec{padding:14px 14px 5px;font-size:9px;letter-spacing:2px;text-transform:uppercase;color:var(--t3);font-weight:700}
#addBtn{margin:10px 12px 4px;width:calc(100% - 24px);background:var(--acc);color:#000;border:none;border-radius:8px;padding:10px 0;font-family:var(--sans);font-size:13px;font-weight:700;cursor:pointer;display:flex;align-items:center;justify-content:center;gap:7px;transition:opacity .15s,transform .15s}
#addBtn:hover{opacity:.85;transform:translateY(-1px)}
#botList{padding-bottom:8px}
.bi{display:flex;align-items:center;gap:9px;padding:9px 14px;cursor:pointer;border-left:3px solid transparent;transition:background .1s}
.bi:hover{background:var(--s2)}.bi.on{background:rgba(0,255,179,.07);border-left-color:var(--acc)}
.bi-av{width:32px;height:32px;border-radius:8px;background:var(--s3);display:flex;align-items:center;justify-content:center;font-size:15px;flex-shrink:0}
.bi-info{flex:1;min-width:0}
.bi-name{font-size:12px;font-weight:700;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.bi-file{font-family:var(--mono);font-size:10px;color:var(--t3);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.sd{width:7px;height:7px;border-radius:50%;flex-shrink:0}
.sr{background:var(--acc);animation:pls 2s infinite}.ss{background:var(--t3)}.se{background:var(--red)}.sy{background:var(--ylw);animation:pls .7s infinite}
.sb-none{padding:18px 16px;font-size:12px;color:var(--t3);text-align:center;line-height:1.7}
#main{flex:1;overflow-y:auto;padding:18px;display:flex;flex-direction:column;gap:14px}
#welcome{flex:1;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:12px;text-align:center}
.we-ic{font-size:56px;opacity:.18}.we-ti{font-size:20px;font-weight:800;color:var(--t2)}
.we-su{font-size:13px;color:var(--t3);line-height:1.8;max-width:340px}
.we-bt{background:var(--acc);color:#000;border:none;border-radius:8px;padding:11px 26px;font-family:var(--sans);font-size:14px;font-weight:700;cursor:pointer;margin-top:6px;transition:all .15s}
.we-bt:hover{opacity:.85;transform:translateY(-1px)}
#det{display:none;flex-direction:column;gap:14px;animation:fup .25s ease}
@keyframes fup{from{opacity:0;transform:translateY(8px)}to{opacity:1;transform:none}}
.dh{display:flex;align-items:flex-start;justify-content:space-between;flex-wrap:wrap;gap:10px}
.dh-l{display:flex;align-items:center;gap:12px}
.d-av{width:46px;height:46px;border-radius:11px;background:var(--s2);border:1px solid var(--b2);display:flex;align-items:center;justify-content:center;font-size:22px}
.d-nm{font-size:21px;font-weight:800;letter-spacing:-.4px}
.d-mt{font-family:var(--mono);font-size:11px;color:var(--t2);margin-top:3px}
.chip{display:inline-flex;align-items:center;gap:5px;padding:3px 10px;border-radius:100px;font-family:var(--mono);font-size:10px;font-weight:700;letter-spacing:.5px;border:1px solid transparent;margin-top:5px}
.cr{background:var(--acd);color:var(--acc);border-color:rgba(0,255,179,.25)}.cs{background:rgba(60,70,90,.2);color:var(--t2);border-color:var(--b2)}.ce{background:rgba(255,68,102,.1);color:var(--red);border-color:rgba(255,68,102,.25)}.cy{background:rgba(255,204,0,.1);color:var(--ylw);border-color:rgba(255,204,0,.25)}
.acts{display:flex;gap:7px;flex-wrap:wrap}
.btn{display:inline-flex;align-items:center;gap:5px;padding:8px 15px;border-radius:7px;border:1px solid transparent;font-family:var(--sans);font-size:12px;font-weight:700;cursor:pointer;transition:all .15s}
.btn:disabled{opacity:.28;cursor:not-allowed}
.bg{background:var(--acc);color:#000}.bg:hover:not(:disabled){box-shadow:0 0 20px var(--acg);transform:translateY(-1px)}
.bs{background:rgba(255,68,102,.1);color:var(--red);border-color:rgba(255,68,102,.2)}.bs:hover:not(:disabled){background:rgba(255,68,102,.18)}
.br{background:rgba(255,204,0,.1);color:var(--ylw);border-color:rgba(255,204,0,.2)}.br:hover:not(:disabled){background:rgba(255,204,0,.18)}
.bd{background:transparent;color:var(--t3);border-color:var(--b2)}.bd:hover:not(:disabled){color:var(--red);border-color:rgba(255,68,102,.3)}
.srow{display:grid;grid-template-columns:repeat(4,1fr);gap:10px}
.sc{background:var(--s1);border:1px solid var(--b1);border-radius:10px;padding:13px 15px}
.sc-l{font-size:9px;letter-spacing:1.8px;text-transform:uppercase;color:var(--t3);font-weight:700;margin-bottom:5px}
.sc-v{font-family:var(--mono);font-size:18px;color:var(--txt)}.sc-v.g{color:var(--acc)}.sc-v.r{color:var(--red)}.sc-v.y{color:var(--ylw)}
.lp{background:var(--s1);border:1px solid var(--b1);border-radius:10px;display:flex;flex-direction:column;overflow:hidden;min-height:260px;max-height:380px}
.lph{display:flex;align-items:center;justify-content:space-between;padding:9px 13px;border-bottom:1px solid var(--b1);background:var(--s2);flex-shrink:0}
.lph-l{display:flex;align-items:center;gap:7px;font-size:10px;font-weight:700;color:var(--t2);text-transform:uppercase;letter-spacing:1px}
.lb{font-family:var(--mono);font-size:9px;font-weight:700;background:rgba(255,68,102,.12);border:1px solid rgba(255,68,102,.3);color:var(--red);padding:2px 6px;border-radius:4px;animation:pls 2s infinite}
.lb.off{background:rgba(60,70,90,.2);color:var(--t3);border-color:var(--b2);animation:none}
.lph-r{display:flex;gap:5px}
.tb{background:var(--s3);border:1px solid var(--b2);color:var(--t2);padding:3px 9px;border-radius:5px;font-family:var(--sans);font-size:11px;font-weight:600;cursor:pointer;transition:all .12s}
.tb:hover{background:var(--b2);color:var(--txt)}
#logbody{flex:1;overflow-y:auto;padding:9px 13px;font-family:var(--mono);font-size:11.5px;line-height:1.9;background:var(--bg)}
.ll{display:flex;gap:10px;word-break:break-all}
.ll .ts{color:var(--t3);flex-shrink:0;user-select:none;min-width:55px}.ll .ms{color:#7a8eaa}
.ll.ok .ms{color:#5eead4}.ll.wn .ms{color:#fbbf24}.ll.er .ms{color:#f87171}.ll.sy .ms{color:#93c5fd}
.ep{background:var(--s1);border:1px solid var(--b1);border-radius:10px;overflow:hidden}
.eph{display:flex;align-items:center;justify-content:space-between;padding:9px 13px;border-bottom:1px solid var(--b1);background:var(--s2);font-size:10px;font-weight:700;color:var(--t2);text-transform:uppercase;letter-spacing:1px}
.epb{padding:11px 13px}
.eta{width:100%;background:var(--bg);border:1px solid var(--b2);border-radius:7px;color:var(--txt);font-family:var(--mono);font-size:11.5px;padding:9px 11px;resize:vertical;min-height:84px;outline:none;transition:border-color .2s}
.eta:focus{border-color:var(--acc)}.ehi{font-size:10px;color:var(--t3);margin-top:5px;font-family:var(--mono)}
#ov{position:fixed;inset:0;background:rgba(0,0,0,.78);backdrop-filter:blur(8px);z-index:200;display:none;align-items:center;justify-content:center}
#ov.open{display:flex}
.modal{background:var(--s1);border:1px solid var(--b2);border-radius:15px;padding:26px 26px 22px;width:460px;max-width:calc(100vw - 28px);animation:fup .2s ease}
.mo-ti{font-size:19px;font-weight:800;margin-bottom:20px;letter-spacing:-.3px}
.fg{margin-bottom:14px}.fl{display:block;font-size:10px;font-weight:700;letter-spacing:1.5px;text-transform:uppercase;color:var(--t2);margin-bottom:6px}
.fi{width:100%;background:var(--bg);border:1px solid var(--b2);border-radius:7px;color:var(--txt);font-family:var(--sans);font-size:13px;padding:10px 12px;outline:none;transition:border-color .2s}.fi:focus{border-color:var(--acc)}
.dz{border:2px dashed var(--b2);border-radius:10px;padding:24px;text-align:center;cursor:pointer;transition:all .2s;background:var(--bg)}.dz:hover,.dz.over{border-color:var(--acc);background:var(--acd)}
.dz-ic{font-size:28px;margin-bottom:7px}.dz-tx{font-size:13px;color:var(--t2)}.dz-sb{font-size:11px;color:var(--t3);margin-top:3px;font-family:var(--mono)}.dz-fn{font-size:12px;color:var(--acc);font-family:var(--mono);margin-top:5px;font-weight:700}
.mo-bt{display:flex;gap:8px;margin-top:18px}
.mb{flex:1;padding:11px;border-radius:7px;font-family:var(--sans);font-size:13px;font-weight:700;cursor:pointer;border:1px solid var(--b2);background:transparent;color:var(--t2);transition:all .15s}.mb:hover{border-color:var(--acc);color:var(--acc)}
.mb-go{background:var(--acc);color:#000;border-color:transparent}.mb-go:hover{box-shadow:0 0 20px var(--acg)}.mb-go:disabled{opacity:.4;cursor:not-allowed;box-shadow:none}
#toasts{position:fixed;bottom:18px;right:18px;display:flex;flex-direction:column;gap:7px;z-index:300}
.toast{background:var(--s2);border:1px solid var(--b2);border-radius:9px;padding:10px 15px;font-size:12px;font-weight:600;display:flex;align-items:center;gap:7px;box-shadow:0 8px 24px rgba(0,0,0,.4);animation:fup .2s ease}
.toast.ok{border-color:rgba(0,255,179,.3)}.toast.er{border-color:rgba(255,68,102,.3)}
@media(max-width:640px){#sb{width:48px}.bi-info,.sb-sec,.sb-none{display:none}.bi{justify-content:center;padding:9px 6px}.srow{grid-template-columns:1fr 1fr}}
</style></head>
<body>
<div id="topbar"><div class="logo"><div class="logo-sq">&#x2B21;</div>Bot<em>Nest</em></div>
<div class="top-r"><div id="runBadge"><div class="pdot"></div><span id="runTxt">0 running</span></div><span id="clk"></span></div></div>
<div id="shell">
<div id="sb"><div id="sb-inner"><div class="sb-sec">Bots</div>
<button id="addBtn" onclick="openModal()">+ Deploy Bot</button>
<div id="botList"><div class="sb-none">No bots yet.<br>Click Deploy Bot.</div></div></div></div>
<div id="main">
<div id="welcome"><div class="we-ic">&#x1F916;</div><div class="we-ti">No bot running</div>
<div class="we-su">Upload your real Telegram bot .py script. It runs 24/7 with auto-restart.</div>
<button class="we-bt" onclick="openModal()">+ Deploy your first bot</button></div>
<div id="det">
<div class="dh"><div class="dh-l"><div class="d-av" id="d_av">&#x1F916;</div>
<div><div class="d-nm" id="d_nm">-</div><div class="d-mt" id="d_mt">-</div><div id="d_chip"></div></div></div>
<div class="acts" id="d_acts"></div></div>
<div class="srow">
<div class="sc"><div class="sc-l">Status</div><div class="sc-v" id="st_s">-</div></div>
<div class="sc"><div class="sc-l">Restarts</div><div class="sc-v" id="st_r">0</div></div>
<div class="sc"><div class="sc-l">Uptime</div><div class="sc-v" id="st_u">-</div></div>
<div class="sc"><div class="sc-l">PID</div><div class="sc-v" id="st_p">-</div></div></div>
<div class="lp"><div class="lph"><div class="lph-l">Live Logs <span class="lb" id="liveBadge">LIVE</span></div>
<div class="lph-r"><button class="tb" onclick="clearLogs()">Clear</button><button class="tb" onclick="saveLogs()">Save</button></div></div>
<div id="logbody"></div></div>
<div class="ep"><div class="eph">Environment Variables <button class="tb" onclick="saveEnv()">Save</button></div>
<div class="epb"><textarea class="eta" id="envEdit" placeholder="BOT_TOKEN=7123456789:AAH...&#10;ADMIN_ID=123456789"></textarea>
<div class="ehi">One KEY=VALUE per line. Restart to apply.</div></div></div>
</div></div></div>
<div id="ov"><div class="modal"><div class="mo-ti">&#x1F680; Deploy Real Bot</div>
<div class="fg"><label class="fl">Bot Name</label><input class="fi" id="m_nm" placeholder="e.g. KingGenerator" autocomplete="off"></div>
<div class="fg"><label class="fl">Python Script (.py)</label>
<div class="dz" id="dz" onclick="document.getElementById('fi').click()">
<div class="dz-ic">&#x1F4C4;</div><div class="dz-tx">Drop your .py file here or click to browse</div>
<div class="dz-sb">.py files only</div><div class="dz-fn" id="dz_fn"></div></div>
<input type="file" id="fi" accept=".py" style="display:none" onchange="onFilePick(this)"></div>
<div class="fg"><label class="fl">Environment Variables</label>
<textarea class="fi" id="m_env" placeholder="BOT_TOKEN=your_token_here&#10;ADMIN_ID=123456789" style="min-height:76px;font-family:var(--mono);font-size:11.5px;resize:vertical"></textarea></div>
<div class="mo-bt"><button class="mb" onclick="closeModal()">Cancel</button>
<button class="mb mb-go" id="depBtn" onclick="doDeploy()">&#x1F680; Deploy &amp; Start</button></div>
</div></div>
<div id="toasts"></div>
<script>
var selId=null,selFile=null,evsrc=null;
async function api(m,p,b){var o={method:m};if(b instanceof FormData){o.body=b;}else if(b){o.headers={'Content-Type':'application/json'};o.body=JSON.stringify(b);}var r=await fetch(p,o);return r.json();}
async function pollBots(){try{var bots=await api('GET','/api/bots');var running=bots.filter(function(b){return b.status==='running';}).length;document.getElementById('runTxt').textContent=running+' running';renderSidebar(bots);if(selId){var cur=bots.find(function(b){return b.id===selId;});if(cur)updateStats(cur);}}catch(e){}}
function renderSidebar(bots){var list=document.getElementById('botList');if(!bots.length){list.innerHTML='<div class="sb-none">No bots yet.<br>Click Deploy Bot.</div>';return;}list.innerHTML=bots.map(function(b){return'<div class="bi'+(b.id===selId?' on':'')+'" onclick="selectBot(\''+b.id+'\')">'+'<div class="bi-av">'+emoji(b.name)+'</div>'+'<div class="bi-info"><div class="bi-name">'+esc(b.name)+'</div><div class="bi-file">'+esc(b.script)+'</div></div>'+'<div class="sd '+dotCls(b.status)+'"></div></div>';}).join('');}
async function selectBot(id){selId=id;document.getElementById('welcome').style.display='none';document.getElementById('det').style.display='flex';var logs=await api('GET','/api/bots/'+id+'/logs');var bots=await api('GET','/api/bots');var cur=bots.find(function(x){return x.id===id;});if(cur)renderDetail(cur);var body=document.getElementById('logbody');body.innerHTML='';(logs.logs||[]).forEach(appendLine);body.scrollTop=body.scrollHeight;startStream(id);renderSidebar(bots);}
function renderDetail(b){document.getElementById('d_av').textContent=emoji(b.name);document.getElementById('d_nm').textContent=b.name;document.getElementById('d_mt').textContent=b.script+'   PID: '+(b.pid||'-');document.getElementById('d_chip').innerHTML=chipHtml(b.status);updateStats(b);renderActions(b.id,b.status);}
function updateStats(b){var ss=document.getElementById('st_s');ss.textContent=b.status;ss.className='sc-v '+statusClr(b.status);var sr=document.getElementById('st_r');sr.textContent=b.restarts||0;sr.className='sc-v '+(b.restarts>0?'y':'');document.getElementById('st_p').textContent=b.pid||'-';var uel=document.getElementById('st_u');if(!b.started){uel.textContent='-';return;}var sec=Math.floor((Date.now()-new Date(b.started).getTime())/1000);uel.textContent=fmtUp(sec);}
function renderActions(id,status){var run=status==='running'||status==='restarting';document.getElementById('d_acts').innerHTML='<button class="btn bg" onclick="doStart(\''+id+'\')" '+(run?'disabled':'')+'>&#x25B6; Start</button>'+'<button class="btn bs" onclick="doStop(\''+id+'\')" '+(!run?'disabled':'')+'>&#x23F9; Stop</button>'+'<button class="btn br" onclick="doRestart(\''+id+'\')">&#x1F504; Restart</button>'+'<button class="btn bd" onclick="doDelete(\''+id+'\')">&#x1F5D1; Delete</button>';}
function startStream(id){if(evsrc){evsrc.close();evsrc=null;}var badge=document.getElementById('liveBadge');evsrc=new EventSource('/api/bots/'+id+'/logs/stream');evsrc.onmessage=function(e){appendLine(JSON.parse(e.data));};evsrc.onopen=function(){if(badge){badge.textContent='LIVE';badge.className='lb';}};evsrc.onerror=function(){if(badge){badge.textContent='RECONNECTING';badge.className='lb off';}};}
function appendLine(entry){var body=document.getElementById('logbody');if(!body)return;var m=entry.match(/^\[(\d{2}:\d{2}:\d{2})\] (.*)$/);var t=m?m[1]:'',ms=m?m[2]:entry,cls='',up=ms.toUpperCase();if(ms.indexOf('[OK]')>=0||up.indexOf('INFO')>=0)cls='ok';else if(ms.indexOf('[!]')>=0||up.indexOf('WARN')>=0)cls='wn';else if(ms.indexOf('[X]')>=0||up.indexOf('ERR')>=0||up.indexOf('TRACEBACK')>=0)cls='er';else if(up.indexOf('DEBUG')>=0||ms.indexOf('Restart')>=0)cls='sy';var d=document.createElement('div');d.className='ll '+cls;d.innerHTML='<span class="ts">'+esc(t)+'</span><span class="ms">'+esc(ms)+'</span>';body.appendChild(d);while(body.children.length>1000)body.removeChild(body.firstChild);body.scrollTop=body.scrollHeight;}
function clearLogs(){document.getElementById('logbody').innerHTML='';}
async function saveLogs(){if(!selId)return;var data=await api('GET','/api/bots/'+selId+'/logs');var a=document.createElement('a');a.href='data:text/plain;charset=utf-8,'+encodeURIComponent((data.logs||[]).join('\n'));a.download=selId+'.log';a.click();}
async function doStart(id){var r=await api('POST','/api/bots/'+id+'/start');if(r.error){toast(r.error,'er');return;}toast('Bot started!','ok');pollBots();}
async function doStop(id){await api('POST','/api/bots/'+id+'/stop');toast('Bot stopped','ok');pollBots();}
async function doRestart(id){await api('POST','/api/bots/'+id+'/restart');toast('Bot restarted','ok');pollBots();}
async function doDelete(id){if(!confirm('Delete this bot?'))return;await api('DELETE','/api/bots/'+id);selId=null;if(evsrc){evsrc.close();evsrc=null;}document.getElementById('det').style.display='none';document.getElementById('welcome').style.display='flex';toast('Bot deleted','ok');pollBots();}
async function saveEnv(){if(!selId)return;var env=document.getElementById('envEdit').value.trim();var r=await api('PUT','/api/bots/'+selId+'/env',{env_vars:env});if(r.ok)toast('Saved - restart to apply','ok');else toast('Failed','er');}
async function doDeploy(){var name=document.getElementById('m_nm').value.trim();var env=document.getElementById('m_env').value.trim();if(!name){toast('Bot name required','er');return;}if(!selFile){toast('Select a .py file','er');return;}var btn=document.getElementById('depBtn');btn.disabled=true;btn.textContent='Deploying...';var fd=new FormData();fd.append('name',name);fd.append('script',selFile);fd.append('env_vars',env);fd.append('autostart','true');var r=await fetch('/api/bots',{method:'POST',body:fd}).then(function(x){return x.json();});btn.disabled=false;btn.innerHTML='&#x1F680; Deploy &amp; Start';if(r.error){toast(r.error,'er');return;}toast(name+' deployed!','ok');closeModal();await pollBots();selectBot(r.id);}
function openModal(){document.getElementById('ov').classList.add('open');setTimeout(function(){document.getElementById('m_nm').focus();},80);}
function closeModal(){document.getElementById('ov').classList.remove('open');document.getElementById('m_nm').value='';document.getElementById('m_env').value='';document.getElementById('dz_fn').textContent='';selFile=null;}
document.getElementById('ov').addEventListener('click',function(e){if(e.target===this)closeModal();});
function onFilePick(inp){if(inp.files[0]){selFile=inp.files[0];document.getElementById('dz_fn').textContent=selFile.name;}}
var dz=document.getElementById('dz');
dz.addEventListener('dragover',function(e){e.preventDefault();dz.classList.add('over');});
dz.addEventListener('dragleave',function(){dz.classList.remove('over');});
dz.addEventListener('drop',function(e){e.preventDefault();dz.classList.remove('over');var f=e.dataTransfer.files[0];if(f&&f.name.endsWith('.py')){selFile=f;document.getElementById('dz_fn').textContent=f.name;}else toast('Only .py files','er');});
function toast(msg,type){var tc=document.getElementById('toasts'),t=document.createElement('div');t.className='toast '+(type||'ok');t.textContent=(type==='er'?'X ':'OK ')+msg;tc.appendChild(t);setTimeout(function(){t.remove();},3200);}
function esc(s){return String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');}
function emoji(name){var list=['&#x1F916;','&#x1F3AE;','&#x26A1;','&#x1F6E1;','&#x1F3AF;','&#x1F525;','&#x1F48E;','&#x1F31F;','&#x1F680;','&#x2699;'];var h=0;for(var i=0;i<name.length;i++)h=(h*31+name.charCodeAt(i))&0xffff;return list[h%list.length];}
function dotCls(s){return{running:'sr',stopped:'ss',error:'se',restarting:'sy'}[s]||'ss';}
function statusClr(s){return{running:'g',error:'r',restarting:'y'}[s]||'';}
function chipHtml(s){var map={running:'cr',stopped:'cs',error:'ce',restarting:'cy'};return'<span class="chip '+(map[s]||'cs')+'"><div class="sd '+dotCls(s)+'" style="width:5px;height:5px"></div>'+s.toUpperCase()+'</span>';}
function fmtUp(s){if(s<60)return s+'s';if(s<3600)return Math.floor(s/60)+'m '+(s%60)+'s';return Math.floor(s/3600)+'h '+Math.floor((s%3600)/60)+'m';}
function tick(){var d=new Date();document.getElementById('clk').textContent=[d.getHours(),d.getMinutes(),d.getSeconds()].map(function(x){return String(x).padStart(2,'0')}).join(':');}
setInterval(tick,1000);tick();
document.addEventListener('keydown',function(e){if(e.key==='n'&&!e.target.matches('input,textarea'))openModal();if(e.key==='Escape')closeModal();});
pollBots();setInterval(pollBots,3000);
</script></body></html>"""

@app.route('/')
def index():
    return EMBEDDED_HTML

@app.route('/health')
def health():
    return jsonify({'ok': True, 'bots': len(registry)})

@app.route('/api/bots')
def api_list():
    with lock:
        ids = list(registry.keys())
    return jsonify([snapshot(i) for i in ids])

@app.route('/api/bots/<bot_id>')
def api_get(bot_id):
    with lock:
        if bot_id not in registry:
            return jsonify({'error': 'Not found'}), 404
    return jsonify(snapshot(bot_id))

@app.route('/api/bots', methods=['POST'])
def api_create():
    name    = (request.form.get('name') or '').strip()
    env_raw = (request.form.get('env_vars') or '').strip()
    autostart = request.form.get('autostart', 'true') == 'true'
    if not name:
        return jsonify({'error': 'Name required'}), 400
    if 'script' not in request.files:
        return jsonify({'error': 'No script file'}), 400
    f = request.files['script']
    if not f.filename.endswith('.py'):
        return jsonify({'error': 'Only .py files allowed'}), 400
    bot_id = slugify(name)
    with lock:
        if bot_id in registry and registry[bot_id]['status'] == 'running':
            return jsonify({'error': f'Bot "{name}" already running'}), 409
    script = str(BOTS_DIR / secure_filename(f'{bot_id}.py'))
    f.save(script)
    env_vars = {}
    for line in env_raw.splitlines():
        if '=' in line:
            k, _, v = line.partition('=')
            env_vars[k.strip()] = v.strip()
    with lock:
        registry[bot_id] = {
            'name': name, 'script': script,
            'process': None, 'status': 'stopped',
            'logs': [], 'restart_count': 0,
            'started_at': None, 'env_vars': env_vars, '_stop': None,
        }
    logline(bot_id, f'[OK] Script uploaded: {Path(script).name}')
    if env_vars:
        logline(bot_id, f'[OK] {len(env_vars)} env var(s) configured')
    if autostart:
        ok = do_start(bot_id)
        if ok:
            logline(bot_id, f'[OK] Bot started (PID {registry[bot_id]["process"].pid})')
        else:
            logline(bot_id, '[X] Start failed - check BOT_TOKEN and script')
    return jsonify(snapshot(bot_id)), 201

@app.route('/api/bots/<bot_id>/start', methods=['POST'])
def api_start(bot_id):
    with lock:
        if bot_id not in registry:
            return jsonify({'error': 'Not found'}), 404
        if registry[bot_id]['status'] == 'running':
            return jsonify({'error': 'Already running'}), 409
    ok = do_start(bot_id)
    if not ok:
        return jsonify({'error': 'Failed to start'}), 500
    logline(bot_id, f'[OK] Started (PID {registry[bot_id]["process"].pid})')
    return jsonify(snapshot(bot_id))

@app.route('/api/bots/<bot_id>/stop', methods=['POST'])
def api_stop(bot_id):
    with lock:
        if bot_id not in registry:
            return jsonify({'error': 'Not found'}), 404
    do_stop(bot_id)
    logline(bot_id, '[--] Stopped by user.')
    return jsonify(snapshot(bot_id))

@app.route('/api/bots/<bot_id>/restart', methods=['POST'])
def api_restart(bot_id):
    with lock:
        if bot_id not in registry:
            return jsonify({'error': 'Not found'}), 404
    do_stop(bot_id)
    time.sleep(0.8)
    with lock:
        if bot_id in registry:
            registry[bot_id]['status'] = 'stopped'
    logline(bot_id, '[>>] Restarting...')
    ok = do_start(bot_id)
    if not ok:
        return jsonify({'error': 'Restart failed'}), 500
    logline(bot_id, f'[OK] Restarted (PID {registry[bot_id]["process"].pid})')
    return jsonify(snapshot(bot_id))

@app.route('/api/bots/<bot_id>', methods=['DELETE'])
def api_delete(bot_id):
    with lock:
        if bot_id not in registry:
            return jsonify({'error': 'Not found'}), 404
    do_stop(bot_id)
    with lock:
        b = registry.pop(bot_id, None)
    if b:
        try: Path(b['script']).unlink(missing_ok=True)
        except Exception: pass
        try: (BOTS_DIR / f'{bot_id}.log').unlink(missing_ok=True)
        except Exception: pass
    return jsonify({'ok': True})

@app.route('/api/bots/<bot_id>/env', methods=['PUT'])
def api_env(bot_id):
    with lock:
        if bot_id not in registry:
            return jsonify({'error': 'Not found'}), 404
    data = request.get_json(silent=True) or {}
    env_vars = {}
    for line in data.get('env_vars', '').splitlines():
        if '=' in line:
            k, _, v = line.partition('=')
            env_vars[k.strip()] = v.strip()
    with lock:
        registry[bot_id]['env_vars'] = env_vars
    logline(bot_id, f'[OK] Env vars updated ({len(env_vars)} vars) - restart to apply')
    return jsonify({'ok': True})

@app.route('/api/bots/<bot_id>/logs')
def api_logs(bot_id):
    with lock:
        if bot_id not in registry:
            return jsonify({'error': 'Not found'}), 404
        logs = list(registry[bot_id]['logs'])
    return jsonify({'logs': logs})

@app.route('/api/bots/<bot_id>/logs/stream')
def api_stream(bot_id):
    def generate():
        with lock:
            if bot_id not in registry:
                return
            existing = list(registry[bot_id]['logs'])
            cursor = len(existing)
        for e in existing:
            yield f'data: {json.dumps(e)}\n\n'
        while True:
            with lock:
                if bot_id not in registry:
                    break
                new = registry[bot_id]['logs'][cursor:]
                cursor2 = len(registry[bot_id]['logs'])
            for e in new:
                yield f'data: {json.dumps(e)}\n\n'
            cursor = cursor2
            time.sleep(0.4)
    return Response(stream_with_context(generate()),
                    mimetype='text/event-stream',
                    headers={'Cache-Control': 'no-cache', 'X-Accel-Buffering': 'no'})

if __name__ == '__main__':
    port = int(os.environ.get('PORT', 8000))
    app.run(host='0.0.0.0', port=port, threaded=True)
