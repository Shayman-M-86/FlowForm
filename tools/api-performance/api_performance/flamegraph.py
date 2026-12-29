"""Offline viewer for one Tachyon async-aware collapsed capture.

Async-aware sampling cannot emit binary captures. Render its retained stacks
without resampling or inferring call paths from flat function totals.
"""

import json
from pathlib import Path
from typing import Any


def render_collapsed(source: Path, destination: Path) -> None:
    root: dict[str, Any] = {"name": "all running-task samples", "count": 0, "children": {}}
    for line in source.read_text().splitlines():
        stack, value = line.rsplit(" ", 1)
        count = int(value)
        node = root
        node["count"] += count
        for frame in stack.split(";"):
            node = node["children"].setdefault(frame, {"name": frame, "count": 0, "children": {}})
            node["count"] += count
    data = json.dumps(root).replace("</", "<\\/")
    destination.write_text(
        """<!doctype html><meta charset="utf-8"><title>Tachyon running-task profile</title>
<style>body{font:14px system-ui;margin:24px}svg{width:100%;border:1px solid #ddd}rect{stroke:white;stroke-width:.5;cursor:pointer}text{font:11px monospace;pointer-events:none}button{margin:12px 0}</style>
<h1>Tachyon running-task wall-clock profile</h1><p>Frozen running-task snapshots. Width represents retained sample counts, not CPU time. Click a frame to zoom.</p>
<button id="reset">Reset zoom</button><div id="view"></div><script>
const root="""
        + data
        + """;
const ns='http://www.w3.org/2000/svg';
function draw(focus){
 const view=document.getElementById('view');view.textContent='';
 const svg=document.createElementNS(ns,'svg');let depth=1;
 function paint(node,x,y,width){
  if(width<.5)return;depth=Math.max(depth,y+1);
  const rect=document.createElementNS(ns,'rect');rect.setAttribute('x',x);rect.setAttribute('y',y*22);rect.setAttribute('width',width);rect.setAttribute('height',21);
  let hash=0;for(const c of node.name)hash=(hash*31+c.charCodeAt(0))|0;
  rect.setAttribute('fill',`hsl(${15+Math.abs(hash)%40} 85% 70%)`);
  const title=document.createElementNS(ns,'title');title.textContent=`${node.name}: ${node.count} samples (${(100*node.count/root.count).toFixed(2)}%)`;rect.appendChild(title);
  rect.onclick=()=>draw(node);svg.appendChild(rect);
  if(width>35){const text=document.createElementNS(ns,'text');text.setAttribute('x',x+3);text.setAttribute('y',y*22+15);text.textContent=node.name.slice(0,Math.max(0,Math.floor(width/7)-1));svg.appendChild(text);}
  let left=x;for(const child of Object.values(node.children).sort((a,b)=>b.count-a.count)){const w=width*child.count/node.count;paint(child,left,y+1,w);left+=w;}
 }
 paint(focus,0,0,1200);svg.setAttribute('viewBox',`0 0 1200 ${depth*22}`);view.appendChild(svg);
}
document.getElementById('reset').onclick=()=>draw(root);draw(root);
</script>"""
    )
