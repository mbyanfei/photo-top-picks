"""The Top Picks web UI: one self-contained page, no build step.

Served by `top-picks serve` from the engine process itself. The same page
is what the desktop wrapper will show later, and what a hosted review tier
would serve — build the review experience once.
"""

HTML = r"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Top Picks — automatic photo selection</title>
<style>
:root{--bg:#111418;--card:#1b2027;--line:#2c333d;--text:#e8ecf1;--muted:#9aa7b5;
--accent:#f5b942;--good:#4cc38a;--bad:#e5534b}
*{box-sizing:border-box}body{margin:0;font-family:system-ui,-apple-system,sans-serif;
background:var(--bg);color:var(--text)}
header{padding:18px 22px;border-bottom:1px solid var(--line);display:flex;
gap:14px;align-items:baseline;flex-wrap:wrap}
header h1{margin:0;font-size:22px}header span{color:var(--muted);font-size:14px}
main{max-width:1180px;margin:0 auto;padding:20px}
.card{background:var(--card);border:1px solid var(--line);border-radius:14px;
padding:18px;margin-bottom:18px}
h2{margin:0 0 12px;font-size:17px}.muted{color:var(--muted);font-size:14px}
.sources{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:10px}
.source{border:1.5px solid var(--line);border-radius:12px;padding:14px;text-align:left;
background:transparent;color:var(--text);cursor:pointer;font-size:15px}
.source b{display:block;margin-bottom:4px}.source span{color:var(--muted);font-size:13px}
.source.sel{border-color:var(--accent)}.source:disabled{opacity:.45;cursor:default}
label{display:block;font-size:13px;color:var(--muted);margin:12px 0 4px}
input[type=text]{width:100%;padding:10px;border-radius:8px;border:1px solid var(--line);
background:#12161c;color:var(--text);font-size:15px}
button.act{background:var(--accent);color:#1a1405;border:0;border-radius:10px;
padding:11px 20px;font-size:15px;font-weight:700;cursor:pointer;margin-top:16px}
button.ghost{background:transparent;color:var(--text);border:1px solid var(--line);
border-radius:10px;padding:10px 16px;font-size:14px;cursor:pointer;margin-top:16px}
.bar{height:12px;background:#12161c;border-radius:99px;overflow:hidden;margin:10px 0}
.bar i{display:block;height:100%;background:var(--accent);width:0;transition:width .3s}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(210px,1fr));gap:14px}
.gcard{background:var(--card);border:1px solid var(--line);border-radius:12px;
overflow:hidden;cursor:pointer;text-align:left;color:var(--text);padding:0}
.gcard img{width:100%;height:150px;object-fit:cover;display:block;background:#000}
.gcard .meta{padding:10px 12px;font-size:13px}.gcard .meta b{font-size:14px}
.badge{display:inline-block;border-radius:99px;padding:2px 9px;font-size:12px;
background:#3a2f14;color:var(--accent);margin-left:6px}
.badge.yours{background:#14301f;color:var(--good)}
.finalists{display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:14px}
.fin{border:2px solid var(--line);border-radius:12px;overflow:hidden;background:#12161c}
.fin.win{border-color:var(--accent)}.fin img{width:100%;height:220px;object-fit:cover;display:block}
.fin .meta{padding:10px 12px;font-size:13px}.score{font-weight:800;color:var(--accent)}
.cropwrap{position:relative;display:inline-block;max-width:100%}
.cropwrap img{max-width:100%;display:block;border-radius:10px}
.cropbox{position:absolute;border:3px solid var(--accent);border-radius:4px;
box-shadow:0 0 0 9999px rgba(0,0,0,.45);pointer-events:none}
select,input[type=range]{accent-color:var(--accent)}
.row{display:flex;gap:14px;align-items:center;flex-wrap:wrap}
.err{color:var(--bad)}.ok{color:var(--good)}
@media(max-width:640px){main{padding:12px}.fin img{height:180px}}
</style></head><body>
<header><h1>⭐ Top Picks</h1><span>automatic photo selection — originals are never touched</span></header>
<main>
<section class="card" id="setup">
<h2>1 · Where are the photos?</h2>
<div class="sources" id="sources"></div>
<label>Photo folder — a folder of photos, or a parent folder with
subfolders (e.g. one subfolder per day). Subfolders are found
automatically; the output folder is never scanned back in.</label>
<input type="text" id="input" placeholder="e.g. C:\Users\you\Pictures\Florida - Miami Key West Trip">
<label>Output folder (best shots + report go here; may sit inside the
photo folder, e.g. …\top-picks)</label>
<input type="text" id="output" placeholder="e.g. C:\Users\you\Pictures\Florida - Miami Key West Trip\top-picks">
<div class="row" style="margin-top:12px">
<label style="margin:0">Picks per scene
 <select id="density">
  <option value="fewer">Fewer — ~1 per 10 photos</option>
  <option value="balanced" selected>Balanced — ~2 per 10, ~3 per 20</option>
  <option value="more">More — ~4 per 20 photos</option>
 </select></label>
<label style="margin:0">Scene merging
 <select id="scenedist">
  <option value="22">Cautious</option>
  <option value="26" selected>Normal — same scenery, different poses</option>
  <option value="30">Aggressive — merge more</option>
 </select></label>
</div>
<div class="row"><button class="act" id="run">Find my top picks</button>
<button class="ghost" id="cancel" hidden>Cancel</button>
<span class="muted" id="status"></span></div>
<div class="bar" id="barwrap" hidden><i id="bar"></i></div>
<p class="muted" id="progress"></p>
</section>

<section class="card" id="results" hidden>
<div class="row" style="justify-content:space-between">
<h2 style="margin:0">2 · Review the picks</h2>
<label style="margin:0"><input type="checkbox" id="closeonly"> close calls only</label>
</div>
<p class="muted" id="summary"></p>
<div class="grid" id="grid"></div>
</section>

<section class="card" id="detail" hidden></section>

<section class="card" id="exportcard" hidden>
<h2>3 · Export</h2>
<p class="muted">Writes the best-shot copies, reframed copies and the report
into your output folder. Re-run any time after changing picks — originals
stay exactly where they are.</p>
<button class="act" id="export">Export picks</button>
<span class="muted" id="exportmsg"></span>
</section>
</main>
<script>
const $=id=>document.getElementById(id);
let state=null, groups=[], current=null;
async function api(path,opts){const r=await fetch(path,opts);
  const d=await r.json().catch(()=>({})); if(!r.ok) throw new Error(d.error||r.status); return d;}
async function loadSources(){
  const d=await api('/api/sources');
  $('sources').innerHTML=d.sources.map(s=>
   `<button class="source ${s.available?'sel':''}" ${s.available?'':'disabled'}>
    <b>${s.label}</b><span>${s.note}</span></button>`).join('');
}
async function poll(){
  try{ state=await api('/api/state'); }catch(e){ return; }
  if(state.input && !$('input').value) $('input').value=state.input;
  if(state.output && !$('output').value) $('output').value=state.output;
  const p=state.progress||{};
  $('status').textContent=state.status==='running'?'Working…':
    state.status==='error'?'':state.status==='cancelled'?'Cancelled — run again to resume from cache.':
    state.status==='done'?'Done.':'';
  $('status').className=state.status==='error'?'err':'muted';
  if(state.error) $('status').textContent=state.error;
  $('cancel').hidden=state.status!=='running';
  $('run').disabled=state.status==='running';
  if(p.total){ $('barwrap').hidden=false;
    $('bar').style.width=Math.round(100*p.done/p.total)+'%';
    $('progress').textContent=`${p.message||p.stage} — ${p.done}/${p.total}`+
      (p.cached?` (${p.cached} from cache)`:'');
  }
  if(state.status==='done' && !groups.length) loadGroups();
  if(state.status==='running') setTimeout(poll,600);
}
async function loadGroups(){
  const d=await api('/api/groups'); groups=d.groups;
  $('results').hidden=false; $('exportcard').hidden=false;
  $('summary').textContent=`${d.photo_count} photos → ${d.subgroup_count} burst groups → `+
    `${d.scene_count} scenes → ${d.pick_count} picks. `+
    `Click a scene to see its picks, finalists and burst groups.`;
  renderGrid();
}
function renderGrid(){
  const show=$('closeonly').checked?groups.filter(g=>g.close_call):groups;
  $('grid').innerHTML=show.map(g=>`
   <button class="gcard" onclick="openGroup('${g.id}')">
    <img loading="lazy" src="/api/thumb?name=${encodeURIComponent(g.pick_keys[0]||g.pick)}&size=480" alt="">
    <div class="meta"><b>${g.id}</b> · ${g.count} photos · ${g.subgroup_count} bursts
    ${g.folder?`<br><span class="muted">${g.folder}</span>`:''}
    ${g.close_call?'<span class="badge">close call</span>':''}
    ${g.override?'<span class="badge yours">your pick</span>':''}
    <br><span class="muted">${g.picks.length} pick${g.picks.length>1?'s':''}: ${g.pick_labels.join(', ')}</span></div></button>`).join('')
   ||'<p class="muted">No close calls — every winner won clearly.</p>';
}
$('closeonly').onchange=renderGrid;
async function openGroup(id){
  current=groups.find(g=>g.id===id); const g=current;
  $('detail').hidden=false;
  const pickKeys=new Set(g.pick_keys);
  $('detail').innerHTML=`<h2>${g.id} — one scene, ${g.count} photos in
   ${g.subgroup_count} burst group${g.subgroup_count>1?'s':''}${g.folder?` · ${g.folder}`:''}</h2>
   <p class="muted">${g.picks.length} pick${g.picks.length>1?'s':''} chosen for
   quality and variety (different poses/framing, eyes open first):
   <b>${g.pick_labels.join(', ')}</b></p>
   <div class="finalists">${g.ranked.map(r=>`
    <div class="fin ${pickKeys.has(r.key)?'win':''}">
     <img loading="lazy" src="/api/thumb?name=${encodeURIComponent(r.key)}&size=800" alt="">
     <div class="meta"><b>${r.label}</b> ${pickKeys.has(r.key)?'⭐ pick':''}
     <span class="muted">burst ${r.subgroup||''}</span><br>
     <span class="score">score ${r.score}</span>
     <span class="muted">${(r.reasons||[]).join('; ')||'solid frame'}</span><br>
     ${r.key!==g.pick_keys[0]?`<button class="ghost" onclick="overridePick('${r.key}')">Make this the first pick</button>`:''}
     </div></div>`).join('')}</div>
   ${g.override?'<button class="ghost" onclick="overridePick(null)">Undo my override</button>':''}
   <details style="margin-top:18px"><summary class="muted" style="cursor:pointer">
   Burst groups inside this scene (${g.subgroup_count})</summary>
   ${g.subgroups.map(sg=>`<p class="muted"><b>${sg.id}</b> · ${sg.count} photos
     ${sg.folder?`· ${sg.folder}`:''}<br>${sg.photos.join(', ')}</p>`).join('')}
   </details>
   <h2 style="margin-top:22px">Reframe preview — ${g.pick}</h2>
   <div class="row"><label style="margin:0">Aspect
     <select id="aspect"><option>original</option><option>1:1</option>
     <option>4:5</option><option>3:2</option><option>16:9</option></select></label>
    <label style="margin:0">Tighter <input type="range" id="tight" min="0" max="100" value="0"></label>
    <button class="ghost" style="margin:0" onclick="saveReframe()">Save reframed copy</button>
    <span class="muted" id="reframemsg"></span></div>
   <div class="cropwrap" style="margin-top:12px">
     <img id="cropimg" src="/api/thumb?name=${encodeURIComponent(g.pick_keys[0]||g.pick)}&size=1200" alt="">
     <div class="cropbox" id="cropbox"></div></div>`;
  $('detail').scrollIntoView({behavior:'smooth'});
  $('aspect').onchange=drawCrop; $('tight').oninput=drawCrop; drawCrop();
}
async function drawCrop(){
  const g=current; if(!g) return;
  const d=await api(`/api/reframe?name=${encodeURIComponent(g.pick)}`+
    `&aspect=${$('aspect').value}&tightness=${$('tight').value/100}`);
  const b=$('cropbox'), r=d.rect;
  b.style.left=(r.x*100)+'%'; b.style.top=(r.y*100)+'%';
  b.style.width=(r.w*100)+'%'; b.style.height=(r.h*100)+'%';
  $('reframemsg').textContent=r.framing_fine?'Framing already looks fine.':
    'Yellow box = suggested crop.';
  current._rect=r;
}
async function saveReframe(){
  const d=await api('/api/reframe',{method:'POST',
    headers:{'Content-Type':'application/json'},
    body:JSON.stringify({name:current.pick,rect:current._rect})});
  $('reframemsg').textContent='Saved: '+d.output;
}
async function overridePick(name){
  await api('/api/override',{method:'POST',
    headers:{'Content-Type':'application/json'},
    body:JSON.stringify({group_id:current.id,name})});
  groups=[]; await loadGroups(); openGroup(current.id);
}
$('run').onclick=async()=>{
  groups=[]; $('results').hidden=true; $('detail').hidden=true;
  try{ await api('/api/run',{method:'POST',
    headers:{'Content-Type':'application/json'},
    body:JSON.stringify({input:$('input').value,output:$('output').value,
      picks_density:$('density').value,
      scene_distance:parseInt($('scenedist').value)})});
  }catch(e){ $('status').textContent=e.message; $('status').className='err'; return; }
  poll();
};
$('cancel').onclick=()=>api('/api/cancel',{method:'POST'});
$('export').onclick=async()=>{
  const d=await api('/api/export',{method:'POST'});
  $('exportmsg').textContent=`Exported ${d.picks} picks from ${d.scenes} scenes to ${d.output_dir}`;
};
loadSources(); poll();
</script></body></html>
"""
