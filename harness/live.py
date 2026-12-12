"""Live comparison server (this computer only).

    python harness/live.py [--port 8790]   ->  http://127.0.0.1:8790/

GET /      the page; it polls /data every 2 s and redraws without reloading
GET /data  every run in runs/ (not runs/_archive) as JSON, read fresh each time
"""

import argparse
import json
import os
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
from compare import FAVICON, SERIES, label_of, load_run  # noqa: E402


def all_runs():
    out = []
    base = os.path.join(ROOT, "runs")
    for d in sorted(os.listdir(base)):
        p = os.path.join(base, d)
        if os.path.isdir(p) and d[:4].isdigit():
            try:
                r = load_run(p)
            except Exception as e:  # a run being written can be half a line behind
                print("skip", d, e)
                continue
            if r:
                r["label"] = label_of(r)
                if r["running"]:
                    # game time runs at ~1.0x wall time; scoring.jsonl is created right after the start state loads
                    sj = os.path.join(p, "scoring.jsonl")
                    if os.path.exists(sj):
                        r["duration_s"] = max(r["duration_s"], time.time() - os.path.getctime(sj))
                r["as_of"] = time.time()
                out.append(r)
    return out


PAGE = r"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<link rel="icon" href="data:image/svg+xml,__FAVICON__"><title>GamecubeBench live</title>
<style>
:root{--bg:#fcfcfb;--card:#ffffff;--fg:#0b0b0b;--muted:#52514e;--grid:#e6e5e1;--axis:#bdbcb7;__LIGHT__}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]){--bg:#1a1a19;--card:#222221;--fg:#f0efec;--muted:#c3c2b7;--grid:#2e2e2c;--axis:#4a4a47;__DARK__}}
:root[data-theme="dark"]{--bg:#1a1a19;--card:#222221;--fg:#f0efec;--muted:#c3c2b7;--grid:#2e2e2c;--axis:#4a4a47;__DARK__}
body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.5 system-ui,sans-serif}
main{max-width:1600px;margin:0 auto;padding:16px 16px 24px;text-align:center}
h1{font-size:clamp(18px,2vw,22px);margin:0 0 2px} .muted{color:var(--muted)}
.wrap{display:flex;justify-content:center}
svg{width:100%;height:auto;box-sizing:border-box;display:block;background:var(--card);border:1px solid var(--grid);border-radius:8px;margin-top:12px}
.grid{stroke:var(--grid)} .axis{stroke:var(--axis)} .tick{fill:var(--muted);font-size:11px}
.lbl{fill:var(--fg);font-size:12px;font-weight:600;paint-order:stroke;stroke:var(--card);stroke-width:4px;stroke-linejoin:round} .room{fill:var(--muted);font-size:10px}
.hit{fill:transparent}
.run,.lbl,.legend span{transition:opacity .15s} .lbl,.legend span{cursor:default}
svg.focus .run:not(.on),svg.focus .lbl:not(.on),.legend.focus span:not(.on){opacity:.18}
svg.focus .run.on path{stroke-width:4px}
#title{min-height:1.3em} p.muted:first-of-type{font-size:13px;max-width:900px;margin:0 auto}
.legend[hidden]{display:none} .legend{align-content:flex-start;display:flex;flex-wrap:wrap;justify-content:center;gap:6px 16px;margin-top:12px;font-size:13px}
.legend i,.sw{display:inline-block;width:12px;height:12px;border-radius:3px;margin-right:6px;vertical-align:-1px}
.tablewrap{overflow-x:auto;margin-top:20px} table{border-collapse:collapse;margin:0 auto;font-size:14px;text-align:left;white-space:nowrap}
td,th{padding:5px 10px;border-bottom:1px solid var(--grid)}
#tip{position:fixed;pointer-events:none;background:var(--fg);color:var(--bg);padding:4px 8px;border-radius:4px;font-size:13px;display:none}
.tabs{display:flex;justify-content:safe center;gap:8px;margin-bottom:12px;overflow-x:auto;scrollbar-width:thin;padding-bottom:2px}
.tabs button{font:inherit;font-size:14px;white-space:nowrap;flex:none;padding:5px 14px;border-radius:999px;border:1px solid var(--grid);background:var(--card);color:var(--fg);cursor:pointer}
.tabs button[aria-selected="true"]{background:var(--fg);color:var(--bg);border-color:var(--fg)}
.live{display:inline-block;width:8px;height:8px;border-radius:50%;background:#0ca30c;margin-right:6px;animation:p 1.5s infinite}
@keyframes p{50%{opacity:.3}}
</style></head><body><main>
<nav class="tabs" id="tabs"></nav>
<h1 id="title">Points over 10 minutes</h1>
<p class="muted"><span class="live"></span>Live, updated every 2 s. <span id="desc"></span>
Solid lines: human, dashed: models.</p>
<div class="legend" id="legend"></div>
<div class="wrap"><svg id="chart" viewBox="0 0 1120 620" role="img" aria-label="Points over time per run"></svg></div>
<div class="tablewrap"><table id="table"></table></div>
<p class="muted" id="stamp"></p>
</main><div id="tip"></div>
<script>
// The chart is drawn at the size it is shown, so text stays the same size on every
// screen: as wide as the page, as tall as what is left of the window (300-720 px).
// The margins for room names (left) and run names (right) are measured from the
// text; on a narrow screen both go and the legend above the chart takes over.
let W=1120,L=330,R=230,H=620; const T=16,B=40,XMAX=600;
const LBLF='600 12px system-ui,sans-serif', ROOMF='10px system-ui,sans-serif';
const ctx2d=document.createElement('canvas').getContext('2d');
const tw=(t,f)=>{ctx2d.font=f;return ctx2d.measureText(t).width};
const fit=(t,f,w)=>{if(tw(t,f)<=w)return t;while(t.length>1&&tw(t+'…',f)>w)t=t.slice(0,-1);return t+'…'};
const lblText=r=>`${r.label}: ${r.points}${r.running?' ●':''}`;
function layout(runs,g){
  W=Math.max(280,Math.floor(document.querySelector('.wrap').clientWidth));
  const wide=W>=720;
  document.getElementById('legend').hidden=wide;
  R=wide?Math.min(Math.max(60,...runs.map(r=>tw(lblText(r),LBLF)))+44,W*0.28):34;
  const rooms=g.nosteplabels?[]:runs.flatMap(r=>r.timeline.slice(1).map(x=>short(x[2])));
  L=wide&&rooms.length?Math.min(Math.max(...rooms.map(t=>tw(t,ROOMF)))+18,W*0.24):24;
  const top=document.getElementById('chart').getBoundingClientRect().top+scrollY;
  H=Math.round(Math.max(300,Math.min(W*0.62,innerHeight-top-16,720)));
  return wide;
}
const esc=s=>String(s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const short=l=>l.replace(/^room \d+: /,'');
const GAMES={"metroid-prime":{title:"Metroid Prime, frigate: points over 10 minutes",
  desc:"One point per room reached in route order, plus one per hangar step: each barrier node, the generator scan, each switch and the second barrier."},
 "simpsons-hit-and-run":{title:"The Simpsons: Hit & Run: points over 10 minutes",
  desc:"One point per new mission, plus one per new objective shown on screen."},
 "thps4-gt4p":{title:"Tony Hawk's Pro Skater 4: points over 10 minutes",
  desc:"One point per goal completed (the game's own goal count).", ylabel:"Goals completed", nosteplabels:true},
 "super-mario-all-stars-world-snes":{title:"Super Mario Bros. 3: points over 10 minutes",
  desc:"One point per 1,000 score, counted when a level is finished.", ylabel:"Score (x1,000)", nosteplabels:true},
 "spider-man-2":{title:"Spider-Man 2: points over 10 minutes",
  desc:"One point per new chapter and one per Hero Points reward (any size)."}};
let tab=location.hash.slice(1)||null; if(!tab){try{tab=localStorage.getItem('rtgb-tab')}catch(e){}}
function tabs(all){
  const keys=[...new Set(all.map(r=>r.suite_key))];
  if(!keys.includes(tab)) tab=keys[0];
  document.getElementById('tabs').innerHTML=keys.map(k=>`<button role="tab" aria-selected="${k===tab}" data-k="${k}">${esc((all.find(r=>r.suite_key===k)||{}).suite||k)}</button>`).join('');
  document.querySelectorAll('#tabs button').forEach(b=>b.onclick=()=>{tab=b.dataset.k;focus=null;try{localStorage.setItem('rtgb-tab',tab)}catch(e){};tick()});
  const g=GAMES[tab]||{title:'Points over 10 minutes',desc:''};
  document.getElementById('title').textContent=g.title; document.getElementById('desc').textContent=g.desc;
  return all.filter(r=>r.suite_key===tab);
}
function draw(runs){
  const ymax=Math.max(4,...runs.map(r=>r.points))+2;
  const wide=layout(runs,GAMES[tab]||{});
  const X=t=>L+Math.min(t,XMAX)/XMAX*(W-L-R), Y=v=>H-B-v/ymax*(H-T-B);
  let s='';
  const g=GAMES[tab]||{};
  if(wide) s+=`<text class="tick" transform="translate(${W-R+27},${(T+H-B)/2}) rotate(90)" text-anchor="middle">${esc(g.ylabel||'Points')}</text>`;
  const ystep=[1,2,5,10,20,50].find(k=>k*(H-T-B)/ymax>=18)||100;  // tick labels at least 18 px apart
  for(let v=0;v<=ymax;v+=ystep) s+=`<line class="grid" x1="${L}" x2="${W-R}" y1="${Y(v)}" y2="${Y(v)}"/><text class="tick" x="${W-R+8}" y="${Y(v)+4}">${v}</text>`;
  for(let m=0;m<=10;m+=2) s+=`<text class="tick" x="${X(m*60)}" y="${H-B+18}" text-anchor="middle">${m} min</text>`;
  s+=`<line class="axis" x1="${L}" x2="${W-R}" y1="${H-B}" y2="${H-B}"/>`;
  const used=[], ends=[];
  // the hovered run is drawn last so its line sits on top of the others
  const order=runs.map((r,i)=>i).sort((a,b)=>(a===focus)-(b===focus));
  order.forEach(i=>{
    const r=runs[i], c=`var(--s${i%8})`, tl=r.timeline;
    s+=`<g class="run${i===focus?' on':''}">`;
    let d=`M${X(0)},${Y(0)}`;
    for(const [t,p] of tl.slice(1)) d+=` H${X(t)} V${Y(p)}`;
    d+=` H${X(r.duration_s)}`;
    s+=`<path d="${d}" fill="none" stroke="${c}" stroke-width="${r.human?3:2}" ${r.human?'':'stroke-dasharray="6 4"'}/>`;
    for(const [t,p,lab] of tl.slice(1)){
      // room / event name in the left margin, outside the chart, level with its step;
      // a faint guide line runs from the name to the point
      const x=L-10, y=Y(p)+3;
      if(!used.some(u=>Math.abs(u[1]-y)<10 && Math.abs(u[0]-x)<200)){
        s+=`<line x1="${L-6}" x2="${X(t)}" y1="${Y(p)}" y2="${Y(p)}" stroke="${c}" stroke-opacity=".18" stroke-dasharray="2 3"/>`;
        if(!g.nosteplabels&&wide) s+=`<text class="room" x="${x}" y="${y}" text-anchor="end" style="fill:${c}">${esc(fit(short(lab),ROOMF,L-16))}</text>`; used.push([x,y]);
      }
      s+=`<circle class="hit" cx="${X(t)}" cy="${Y(p)}" r="9" data-tip="${esc(r.label+': '+(t/60).toFixed(1)+' min, '+p+' pts, '+short(lab))}"/>`;
      s+=`<circle cx="${X(t)}" cy="${Y(p)}" r="4" fill="${c}" stroke="var(--card)" stroke-width="2"/>`;
    }
    // ball at the end of the line (where the run is now, or where it stopped)
    s+=`<circle cx="${X(r.duration_s)}" cy="${Y(r.points)}" r="7" fill="${c}" stroke="var(--card)" stroke-width="2.5"/></g>`;
  });
  const ranked=runs.map((r,i)=>({r,i})).sort((a,b)=>b.r.points-a.r.points||a.r.duration_s-b.r.duration_s);
  // names in the right margin, in score order top to bottom, each as close to its
  // ball's height as possible: a name that would overlap the one above moves down
  let prev=-1e9;
  const placed=ranked.map(({r,i})=>{ const y=Math.max(Y(r.points)+4, prev+15); prev=y; return {r,i,y}; });
  const overflow=Math.max(0, prev-(H-4)); // keep the last one inside the picture
  if(wide) placed.forEach(({r,i,y})=>{
    s+=`<text class="lbl${i===focus?' on':''}" data-r="${i}" x="${W-R+34}" y="${y-overflow}" style="fill:var(--s${i%8})"><title>${esc(lblText(r))}</title>${esc(fit(lblText(r),LBLF,R-38))}</text>`;
  });
  const chart=document.getElementById('chart');
  chart.setAttribute('viewBox',`0 0 ${W} ${H}`);
  chart.innerHTML=s; chart.classList.toggle('focus',focus!=null);
  document.querySelectorAll('.hit').forEach(el=>{
    el.onmouseenter=()=>{tip.textContent=el.dataset.tip;tip.style.display='block'};
    el.onmousemove=e=>{tip.style.left=(e.clientX+12)+'px';tip.style.top=(e.clientY+12)+'px'};
    el.onmouseleave=()=>{tip.style.display='none'};
  });
  document.getElementById('legend').classList.toggle('focus',focus!=null);
  document.getElementById('legend').innerHTML=ranked.map(({r,i},k)=>`<span data-r="${i}"${i===focus?' class="on"':''}><i style="background:var(--s${i%8})"></i>${k+1}. ${esc(r.label)}: <b>${r.points}</b></span>`).join('');
  document.getElementById('table').innerHTML='<tr><th>Run</th><th>Points</th><th>Rooms</th><th>Events</th><th>Furthest room</th><th>First checkpoint</th><th>Length</th><th>Answers / cost</th></tr>'+
    ranked.map(({r,i})=>`<tr><td><i class="sw" style="background:var(--s${i%8})"></i>${esc(r.label)}</td><td>${r.points}</td><td>${r.rooms}</td><td>${r.events_tracked?r.events:'not tracked'}</td><td>${esc(r.furthest)}</td><td>${r.first_ms==null?'-':Math.round(r.first_ms/1000)+' s'}</td><td>${(r.duration_s/60).toFixed(1)} min${r.running?' (running)':r.stopped?' (stopped)':''}</td><td>${r.human?'':r.answers+' / $'+r.cost.toFixed(2)}</td></tr>`).join('');
  document.getElementById('stamp').textContent='Last update '+new Date().toLocaleTimeString();
}
const tip=document.getElementById('tip');
// Hovering a run's name (right of the chart, or in the legend above) lights up its
// line and dims the rest. The chart is redrawn every 100 ms, so the hovered run is
// kept in a variable and found by delegation rather than on the replaced elements.
let focus=null;
function hover(e){const el=e.target.closest&&e.target.closest('#chart [data-r],#legend [data-r]'); const f=el?+el.dataset.r:null;
  if(f!==focus){focus=f; frame()}}
// listened on the whole document: mouseleave does not fire reliably once the
// element under the pointer has been replaced by a redraw
document.addEventListener('mousemove',hover);
document.documentElement.addEventListener('mouseleave',()=>{if(focus!=null){focus=null;frame()}});
let last=null, fetchedAt=0;
function frame(){
  if(!last) return;
  const dt=Date.now()/1000-fetchedAt;
  draw(last.map(r=>r.running?Object.assign({},r,{duration_s:Math.min(600,r.duration_s+dt)}):r));
}
setInterval(frame,100);
async function tick(){try{last=tabs(await (await fetch('/data',{cache:'no-store'})).json()); fetchedAt=Date.now()/1000; frame()}catch(e){document.getElementById('stamp').textContent='Server not reachable: '+e}}
tick(); setInterval(tick,2000);
</script></body></html>"""


def page():
    light = ";".join(f"--s{i}:{l}" for i, (l, _) in enumerate(SERIES))
    dark = ";".join(f"--s{i}:{d}" for i, (_, d) in enumerate(SERIES))
    return (PAGE.replace("__FAVICON__", FAVICON).replace("__LIGHT__", light)
            .replace("__DARK__", dark)).encode("utf-8")


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.startswith("/data"):
            body, ctype = json.dumps(all_runs()).encode("utf-8"), "application/json"
        elif self.path in ("/", "/index.html"):
            body, ctype = page(), "text/html; charset=utf-8"
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8790)
    args = ap.parse_args()
    srv = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    print(f"live comparison on http://127.0.0.1:{args.port}/", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
