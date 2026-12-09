"""Browser view for the live demo: four columns, one per agent, tokens appear as they stream. Standard library only.

The page also has a box where a judge types a task (Arabic or English) to start a run, and a status
line that says what the run is doing: idle, running, success or failed. `Hub` is the sink the demo
writes to; every event is kept so a browser that connects late (or refreshes mid-run) still sees the
whole round.
"""
from __future__ import annotations

import json
import queue
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>MadAtAI live</title>
<style>
body{margin:0;background:#0b1020;color:#e8ecf5;font:16px system-ui,Segoe UI,sans-serif}
header{display:flex;gap:12px;align-items:center;padding:14px 20px;background:#121936}
h1{font-size:20px;margin:0 16px 0 0}input{flex:1;padding:10px;border-radius:8px;border:0;font-size:16px}
button{padding:10px 18px;border:0;border-radius:8px;background:#3b82f6;color:#fff;font-size:16px;cursor:pointer}
#status{font-size:14px;color:#8b95b5;min-width:11ch;text-align:right}
#cols{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;padding:16px}
.col{background:#121936;border-radius:12px;padding:12px;min-height:60vh;border-top:4px solid var(--c)}
.col h2{margin:0 0 2px;font-size:18px;color:var(--c);text-transform:capitalize}.col small{color:#8b95b5}
.msg{margin:10px 0;padding:10px;background:#1a2347;border-radius:8px;line-height:1.5;unicode-bidi:plaintext}
.fb{color:#8b95b5;font-size:12px}
#log{padding:0 20px 20px;color:#8b95b5;font:13px ui-monospace,Consolas,monospace;max-height:22vh;overflow:auto}
</style>
</head>
<body>
<header><h1>MadAtAI</h1><input id="t" dir="auto" placeholder="Task / المهمة: find the red bottle &nbsp;|&nbsp; هات لي الزجاجة الحمرا" value="find the red bottle">
<button onclick="go()">Run</button><span id="status">idle</span></header>
<div id="cols"></div><div id="log"></div>
<script>
const C={planner:'#60a5fa',vision:'#34d399',navigator:'#fbbf24',safety:'#f87171'};
const cols={};for(const a in C){const d=document.createElement('div');d.className='col';d.style.setProperty('--c',C[a]);
d.innerHTML='<h2>'+a+'</h2><small id="m-'+a+'"></small><div id="b-'+a+'"></div>';document.getElementById('cols').append(d);cols[a]=d}
let cur={};const log=document.getElementById('log'),st=document.getElementById('status');
function setStatus(t,c){st.textContent=t;st.style.color=c||'#8b95b5'}
function clearAll(){for(const a in C)document.getElementById('b-'+a).innerHTML='';log.innerHTML='';cur={}}
function go(){const task=document.getElementById('t').value;
 fetch('/run',{method:'POST',body:JSON.stringify({task:task})}).then(r=>{
   if(r.status==202){clearAll();setStatus('running','#fbbf24')}
   else if(r.status==409){setStatus('a run is already going','#f87171');note('a run is already going, wait for it to finish')}
   else if(r.status==400){setStatus('type a task first','#f87171');note('type a task first')}
   else{setStatus('could not start (HTTP '+r.status+')','#f87171')}
 }).catch(e=>{setStatus('cannot reach the demo server','#f87171');note(String(e))})}
function note(t){const p=document.createElement('div');p.textContent=t;log.append(p);log.scrollTop=1e9}
const es=new EventSource('/events');es.onmessage=e=>{const m=JSON.parse(e.data);
if(m.type=='start'){document.getElementById('m-'+m.agent).textContent=m.model;const d=document.createElement('div');d.className='msg';
document.getElementById('b-'+m.agent).append(d);cur[m.agent]=d}
else if(m.type=='token'){if(cur[m.agent])cur[m.agent].textContent+=m.text}
else if(m.type=='end'){if(cur[m.agent]){cur[m.agent].textContent=m.text;if(m.fallback){const f=document.createElement('div');f.className='fb';f.textContent='fallback line (model unavailable)';cur[m.agent].append(f)}}}
else if(m.type=='round'){note('--- round '+m.n+': '+m.topic+' ---')}
else if(m.type=='reset'){clearAll();setStatus('running','#fbbf24')}
else if(m.type=='finished'){setStatus(m.text.replace('finished: ',''),m.text.indexOf('success')>=0?'#34d399':'#f87171');note(m.text)}
else note(m.text||m.type)}
es.onerror=()=>setStatus('lost the demo server','#f87171');
</script></body></html>"""


class Hub:
    """Sink that records every event and fans it out to the connected browsers."""

    def __init__(self):
        self.events: list[dict] = []
        self.subs: list[queue.Queue] = []
        self.lock = threading.Lock()
        self.clients = threading.Event()

    def _push(self, ev: dict) -> None:
        with self.lock:
            self.events.append(ev)
            for q in self.subs:
                q.put(ev)

    def reset(self): self._push({"type": "reset"})
    def round(self, topic, n): self._push({"type": "round", "topic": topic, "n": n})
    def start(self, agent, model): self._push({"type": "start", "agent": agent, "model": model})
    def token(self, agent, text): self._push({"type": "token", "agent": agent, "text": text})
    def end(self, agent, text, fallback): self._push({"type": "end", "agent": agent, "text": text, "fallback": fallback})
    def note(self, text): self._push({"type": "note", "text": text})
    def event(self, text): self._push({"type": "event", "text": text})
    def finished(self, ok): self._push({"type": "finished", "text": "finished: " + ("success" if ok else "failed")})

    def subscribe(self) -> queue.Queue:
        q: queue.Queue = queue.Queue()
        with self.lock:
            for ev in self.events:
                q.put(ev)
            self.subs.append(q)
        self.clients.set()
        return q

    def wait_for_client(self, timeout: float) -> None:
        self.clients.wait(timeout)
        time.sleep(0.5)


def serve(hub: Hub, port: int, on_run) -> ThreadingHTTPServer:
    busy = threading.Lock()

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a): pass

        def do_GET(self):
            if self.path == "/events":
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-cache")
                self.end_headers()
                q = hub.subscribe()
                try:
                    while True:
                        try:
                            ev = q.get(timeout=15)
                            self.wfile.write(f"data: {json.dumps(ev, ensure_ascii=False)}\n\n".encode())
                        except queue.Empty:
                            self.wfile.write(b": keepalive\n\n")
                        self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, OSError):
                    pass
                finally:
                    with hub.lock:
                        if q in hub.subs:
                            hub.subs.remove(q)
            else:
                body = PAGE.encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)

        def do_POST(self):
            if self.path != "/run":
                self.send_error(404)
                return
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                n = 0
            try:
                task = str(json.loads(self.rfile.read(n) or b"{}").get("task", "")).strip()
            except (json.JSONDecodeError, AttributeError):
                task = ""
            if not task:  # nothing to run: say that, do not blame it on a busy server
                self.send_response(400)
                self.end_headers()
                return
            if not busy.acquire(blocking=False):  # one run at a time
                self.send_response(409)
                self.end_headers()
                return

            def runner():
                try:
                    hub.reset()
                    on_run(task, 1)
                except Exception as e:  # a run that dies must not leave the page saying "running"
                    hub.note(f"the run stopped with an error: {type(e).__name__}: {e}")
                    hub.finished(False)
                finally:
                    busy.release()

            threading.Thread(target=runner, daemon=True).start()
            self.send_response(202)
            self.end_headers()

    srv = ThreadingHTTPServer(("127.0.0.1", port), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv
