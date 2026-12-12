# offline human-in-the-loop review: one static HTML page, keyboard driven, decisions exported as JSON
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List

from . import images
from .config import Config
from .fetch import Request
from .report import REASON_LABEL, thumb_uri
from .store import Store

PAGE = """<!doctype html><html lang=en><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>gtin-forge review</title><style>
:root{--bg:#f8fafc;--card:#fff;--ink:#0f172a;--mut:#64748b;--line:#e2e8f0;--ok:#16a34a;--bad:#dc2626}
@media (prefers-color-scheme:dark){:root{--bg:#0b1220;--card:#111a2e;--ink:#e5edf9;--mut:#94a3b8;--line:#22304d}}
*{box-sizing:border-box}body{margin:0;font:15px/1.5 Inter,system-ui,sans-serif;background:var(--bg);color:var(--ink)}
.wrap{max-width:1100px;margin:0 auto;padding:22px}.top{display:flex;justify-content:space-between;align-items:baseline;gap:12px;flex-wrap:wrap}
h1{font-size:21px;margin:0}.bar{height:6px;background:var(--line);border-radius:9px;overflow:hidden;margin:10px 0 18px}.bar i{display:block;height:100%;background:var(--ok);width:0}
.exp{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:16px 18px;margin-bottom:14px}.exp b{font-size:19px}.mut{color:var(--mut)}
.cands{display:grid;grid-template-columns:repeat(auto-fit,minmax(230px,1fr));gap:14px}.c{background:var(--card);border:2px solid var(--line);border-radius:14px;padding:12px;cursor:pointer}
.c:hover{border-color:var(--ok)}.c.sel{border-color:var(--ok);box-shadow:0 0 0 3px #16a34a33}.c img{width:100%;aspect-ratio:1;object-fit:contain;background:#fff;border-radius:8px}
.k{display:inline-block;min-width:24px;text-align:center;background:var(--ink);color:var(--bg);border-radius:6px;font-weight:700;padding:0 6px;margin-right:6px}
.tag{display:inline-block;font-size:12px;padding:0 8px;border-radius:99px;background:var(--line);margin:2px 3px 0 0}.tag.v{background:#dc262622;color:var(--bad)}
.btns{margin-top:16px;display:flex;gap:10px;flex-wrap:wrap}button{font:inherit;border:1px solid var(--line);background:var(--card);color:var(--ink);padding:8px 14px;border-radius:10px;cursor:pointer}
button.p{background:var(--ok);border-color:var(--ok);color:#fff}button.d{border-color:var(--bad);color:var(--bad)}.done{opacity:.55}
</style><body><div class=wrap><div class=top><h1>Review queue <span class=mut id=pos></span></h1><div class=mut id=stat></div></div><div class=bar><i id=prog></i></div>
<div id=card></div><div class=btns><button onclick="go(-1)">&larr; prev</button><button onclick="go(1)">next &rarr;</button>
<button class=d onclick="decide('reject')">R &middot; none of these</button><button onclick="decide('skip')">S &middot; skip</button>
<button class=p onclick="exportJson()">E &middot; export decisions.json</button></div>
<p class=mut>Keys: <span class=k>1</span><span class=k>2</span><span class=k>3</span> accept that image &middot; <span class=k>R</span> reject all &middot; <span class=k>S</span> skip &middot; arrows to move &middot; <span class=k>E</span> export. Decisions are kept in this browser until exported.</p></div>
<script>
const Q=__DATA__;let i=0;let D={};try{D=JSON.parse(localStorage.getItem('gtinforge_review_'+__ID__)||'{}')}catch(e){}
function save(){try{localStorage.setItem('gtinforge_review_'+__ID__,JSON.stringify(D))}catch(e){}}
function esc(s){return String(s==null?'':s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]))}
function render(){const q=Q[i];if(!q){document.getElementById('card').innerHTML='<div class=exp>Queue is empty.</div>';return}
const d=D[q.barcode];let h='<div class="exp'+(d?' done':'')+'"><b>'+esc(q.title)+'</b><br><span class=mut>barcode '+esc(q.barcode)+' &middot; brand '+esc(q.brand||'?')+' &middot; expected size <b>'+esc(q.qty||'?')+'</b> &middot; in '+q.stores+' store row(s) &middot; reason: '+esc(q.reason)+'</span></div><div class=cands>';
q.cands.forEach((c,k)=>{const sel=d&&d.action==='accept'&&d.key===c.key;h+='<div class="c'+(sel?' sel':'')+'" onclick="decide(\\'accept\\','+k+')"><span class=k>'+(k+1)+'</span><b>'+(c.score*100).toFixed(0)+'%</b> <span class=mut>'+esc(c.domain)+'</span><br><img alt="" src="'+c.img+'"><div>'+esc(c.title)+'</div>'+(c.vetoes||[]).map(v=>'<span class="tag v">'+esc(v)+'</span>').join('')+(c.notes||[]).map(v=>'<span class=tag>'+esc(v)+'</span>').join('')+'</div>'});
h+='</div>';if(d)h+='<p class=mut>decision: <b>'+esc(d.action)+'</b></p>';document.getElementById('card').innerHTML=h;
const n=Object.keys(D).length;document.getElementById('pos').textContent='('+(i+1)+' / '+Q.length+')';document.getElementById('stat').textContent=n+' decided';document.getElementById('prog').style.width=(100*n/Q.length)+'%'}
function decide(a,k){const q=Q[i];if(!q)return;if(a==='accept'){const c=q.cands[k];if(!c)return;D[q.barcode]={action:'accept',key:c.key,url:c.url,gtin:q.gtin}}else if(a==='reject'){D[q.barcode]={action:'reject',gtin:q.gtin}}else{delete D[q.barcode]}save();if(a!=='skip'||true)go(1,true)}
function go(n,keep){i=Math.max(0,Math.min(Q.length-1,i+n));render()}
function exportJson(){const out=Object.entries(D).map(([b,v])=>Object.assign({barcode:b},v));const a=document.createElement('a');a.href=URL.createObjectURL(new Blob([JSON.stringify(out,null,2)],{type:'application/json'}));a.download='decisions.json';a.click()}
document.addEventListener('keydown',ev=>{const k=ev.key.toLowerCase();if('123'.includes(k)&&k)decide('accept',+k-1);else if(k==='r')decide('reject');else if(k==='s')decide('skip');else if(k==='e')exportJson();else if(k==='arrowright')go(1);else if(k==='arrowleft')go(-1)});render();
</script></body></html>"""


def build_review(store: Store, cfg: Config, limit: int = 200) -> Path:
    rows = store.q("SELECT * FROM items WHERE status='uncertain' ORDER BY weight DESC, ABS(COALESCE(score,0)-?) LIMIT ?",
                   ((cfg.scoring.accept + cfg.scoring.reject) / 2, limit))
    queue: List[Dict[str, Any]] = []
    for r in rows:
        cands = []
        for c in store.cands_for(r["gtin"]):
            if len(cands) >= 3:
                break
            vet = json.loads(c["vetoes_json"] or "[]")
            if vet or (c["score"] or 0) < cfg.scoring.reject * 0.5:
                continue
            feats = json.loads(c["features_json"] or "{}")
            notes = feats.get("_notes", {})
            tags = []
            if "gtin_page" in feats:
                tags.append("GTIN on page")
            q = (notes.get("qty_text") or ["", ""])
            if q[0] == "match":
                tags.append(f"size {q[1]}")
            if "consensus" in feats:
                tags.append("seen on 2+ sites")
            if notes.get("swap"):
                tags.append("variant words differ")
            cands.append({"key": c["key"], "url": c["url"], "domain": c["domain"], "title": c["title"],
                          "score": c["score"] or 0, "vetoes": vet, "notes": tags, "img": thumb_uri(store, c["url"], 260)})
        if cands:
            queue.append({"barcode": r["display"], "gtin": r["gtin"], "title": r["title"], "brand": r["brand"],
                          "qty": r["qty_text"], "stores": r["n_rows"],
                          "reason": REASON_LABEL.get(r["reason"] or "", r["reason"] or ""), "cands": cands})
    page = PAGE.replace("__DATA__", json.dumps(queue, ensure_ascii=False)).replace("__ID__", json.dumps(cfg.output.dir))
    out = store.out / "review.html"
    out.write_text(page, encoding="utf-8")
    return out


def apply_decisions(store: Store, cfg: Config, path: Path) -> int:
    decisions = json.loads(Path(path).read_text(encoding="utf-8"))
    n = 0
    for d in decisions:
        gtin = d.get("gtin")
        row = store.get_item(gtin) if gtin else None
        if row is None:
            continue
        if d["action"] == "accept":
            hit = store.cache_get(Request(d["url"]).cache_key())
            if not hit or hit.status != 200:
                continue
            im = images.decode(hit.body)
            paths = images.export_webp(im, store.out, row["display"], cfg.output.image_sizes, cfg.output.webp_quality)
            store.finish(gtin, "matched", score=1.0, reason="manual_accept", decided_by="manual",
                         chosen_url=d["url"], chosen_key=d["key"], image_path=paths[0])
            n += 1
        elif d["action"] == "reject":
            store.finish(gtin, "unmatched", score=row["score"], reason="manual_reject", decided_by="manual")
            n += 1
    return n
