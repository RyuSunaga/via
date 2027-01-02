// 横に出したサイトの中で動く部品。クリックした所を調べて via に伝え、番号の印を出す。サイトのファイルには書き込まない
(()=>{
const me=document.currentScript,home=me.dataset.home,since=me.dataset.since;
if(parent===window||parent!==top)return;
// 動画を1つだけ出すページなら、その動画
const film=()=>document.querySelector('video[data-via]');
const say=m=>parent.postMessage(m,home),cut=(s,n)=>(s||'').replace(/\s+/g,' ').trim().slice(0,n);
let on=false,pins=[],over=null;
// サイトの見た目とぶつからないよう、印は別の箱（shadow）の中に描く
const host=document.createElement('div'),root=host.attachShadow({mode:'closed'});host.style.cssText='all:initial;position:fixed;inset:0;pointer-events:none;z-index:2147483647';
root.innerHTML='<style>div{position:fixed;box-sizing:border-box}#f{border:2px solid #ffa066;display:none}#f span{position:absolute;left:-2px;top:100%;background:#000;color:#fff;font:11px/1.6 monospace;padding:0 6px;white-space:nowrap}#f.up span{top:auto;bottom:100%}.p{width:22px;height:22px;border-radius:50%;background:#ffa066;color:#000;font:700 12px/22px monospace;text-align:center;box-shadow:0 0 0 2px #000}.h{background:#ffe14d;color:#000;border:1px solid #000;font:700 12px/16px monospace;padding:0 3px;text-transform:uppercase}</style><div id="f"><span></span></div><section></section><article></article>';
const frame=root.querySelector('#f'),tag=frame.firstChild,box=root.querySelector('section'),tips=root.querySelector('article');
const find=s=>{try{return document.querySelector(s)}catch(e){return null}};
// その要素だけに当たる、なるべく短い書き方（CSSセレクタ）
function path(e){const E=CSS.escape,one=s=>{try{return document.querySelectorAll(s).length==1}catch(x){return false}};let s='';
  for(let n=e;n&&n.nodeType==1;n=n.parentElement){const t=n.localName;if(n.id&&one('#'+E(n.id)))return'#'+E(n.id)+(s&&' > '+s);
    let p=E(t)+[...n.classList].slice(0,2).map(c=>'.'+E(c)).join('');const same=n.parentElement?[...n.parentElement.children].filter(x=>x.localName==t):[];
    if(same.length>1&&same.filter(x=>x.matches(p)).length>1)p+=`:nth-of-type(${same.indexOf(n)+1})`;s=p+(s&&' > '+s);if(one(s))return s}return s}
function show(e){over=e;if(!e||!on){frame.style.display='none';return}const r=e.getBoundingClientRect();Object.assign(frame.style,{display:'block',left:r.left+'px',top:r.top+'px',width:r.width+'px',height:r.height+'px'});
  frame.className=r.bottom>innerHeight-24?'up':'';tag.textContent=`${e.localName} ${Math.round(r.width)}×${Math.round(r.height)}`}
function draw(){const M=film();if(!host.isConnected)document.documentElement.append(host);
  box.replaceChildren(...pins.flatMap(p=>{const e=find(p.sel);if(!e)return[];let r=e.getBoundingClientRect();if(!r.width&&!r.height)return[];if(M&&p.time!=null)r={left:r.left+16+(r.width-40)*p.time/(M.duration||1),top:r.bottom-74};const d=document.createElement('div');d.className='p';d.textContent=p.n;d.style.left=Math.max(0,Math.min(r.left-8,innerWidth-24))+'px';d.style.top=(r.top<0&&r.top>-8?0:r.top-8)+'px';return[d]}))}
const at=e=>{const t=e.composedPath()[0];return t.nodeType==1&&t!=host?(t.getRootNode()==document?t:t.getRootNode().host):null};
const stop=e=>{e.preventDefault();e.stopImmediatePropagation()};
for(const k of['pointerdown','mousedown','pointerup','mouseup','touchstart','touchend','dblclick','auxclick','submit'])addEventListener(k,e=>{if(on)stop(e)},{capture:true,passive:false});
addEventListener('mousemove',e=>{if(on)show(at(e))},true);document.addEventListener('mouseleave',()=>show(null));
const pick=t=>{const r=t.getBoundingClientRect();
  say({via:'pick',sel:path(t),tag:t.localName,text:cut(t.innerText||t.alt||t.value||t.placeholder||t.getAttribute('aria-label'),60),src:cut(t.currentSrc&&!t.currentSrc.startsWith('data:')?t.currentSrc.replace(location.origin,''):'',200),
    path:location.pathname+location.search,width:innerWidth,rect:{left:r.left,top:r.top,bottom:r.bottom}})};
addEventListener('click',e=>{if(!on)return;stop(e);const t=at(e);if(t)pick(t)},true);
// 札（f）: 押せる所（コメント中は、コメントできる所）に文字の札を出し、打った札の所を選ぶ
let hints=null,typed='';const ABC='asdfghjkleiruwo',AREA='h1,h2,h3,h4,h5,h6,p,li,img,picture,video,iframe,figure,blockquote,td,th,dt,dd,label,section,header,footer,nav,article',PUSH='a[href],button,input:not([type=hidden]),select,textarea,summary,[role=button],[onclick]';
function hintsOn(){const M=film(),I=document.querySelector('img[data-via]');if(M){M.pause();const r=M.getBoundingClientRect();say({via:'pick',sel:'video',tag:'video',text:cut(document.title,60),src:'',path:location.pathname,width:innerWidth,time:Math.round(M.currentTime*100)/100,rect:{left:r.left,top:0,bottom:0}});return}if(I&&on){say({via:'hints'});pick(I);return}const W=innerWidth,H=innerHeight,L=[];
  for(const e of document.querySelectorAll(on?PUSH+','+AREA:PUSH)){const r=e.getBoundingClientRect(),l=Math.max(r.left,0),t=Math.max(r.top,0),x=Math.min(r.right,W),b=Math.min(r.bottom,H);if(x-l<4||b-t<4)continue;
    const c=document.elementFromPoint((l+x)/2,(t+b)/2);if(!c||!(e.contains(c)||c.contains(e)))continue; // ほかの物の下に隠れている所は出さない
    if(L.some(o=>o.e.contains(e)&&Math.abs(o.r.left-r.left)+Math.abs(o.r.top-r.top)+Math.abs(o.r.right-r.right)+Math.abs(o.r.bottom-r.bottom)<6))continue; // 同じ大きさで重なる中身は1つにまとめる
    L.push({e,r,l,t});if(L.length==ABC.length**2)break}
  const two=L.length>ABC.length,used=[],w=two?24:16;
  L.forEach((o,i)=>{o.k=two?ABC[Math.floor(i/ABC.length)]+ABC[i%ABC.length]:ABC[i];let x=Math.min(o.l,W-w),y=Math.min(o.t,H-18);while(used.some(([a,b])=>Math.abs(a-x)<w&&Math.abs(b-y)<17)){x+=w;if(x>W-w){x=0;y+=17}}used.push([x,y]);
    o.d=document.createElement('div');o.d.className='h';o.d.style.left=x+'px';o.d.style.top=y+'px';o.d.textContent=o.k});
  typed='';hints=L;show(null);if(!host.isConnected)document.documentElement.append(host);tips.replaceChildren(...L.map(o=>o.d));if(!L.length)hintsOff()}
function hintsOff(){if(!hints)return;const none=!hints.length;hints=null;tips.replaceChildren();say({via:'hints',none})}
function hintKey(k){if(!hints)return;if(k=='Backspace')typed=typed.slice(0,-1);else if(k.length==1)typed+=k.toLowerCase();else return hintsOff();
  const L=hints.filter(o=>o.k.startsWith(typed)),o=L.find(o=>o.k==typed);if(!L.length)return hintsOff();hints.forEach(o=>o.d.style.display=L.includes(o)?'':'none');if(!o)return;hintsOff();const e=o.e;
  if(on){pick(e);return}if(e.matches('textarea,select,input:not([type=button],[type=submit],[type=reset],[type=checkbox],[type=radio],[type=image],[type=file])')){const go=()=>setTimeout(()=>e.focus());document.hasFocus()?go():addEventListener('focus',go,{once:true});say({via:'typing'});return}
  if(e.localName=='a'&&e.target&&e.origin==location.origin)location.href=e.href;else e.click()}
// 動かす所。ページ全体が動かない作りなら、真ん中にある動く箱を動かす
function area(){const d=document.scrollingElement||document.documentElement;if(d.scrollHeight>innerHeight+4)return d;for(let n=document.elementFromPoint(innerWidth/2,innerHeight/2);n;n=n.parentElement)if(n.scrollHeight>n.clientHeight+4&&/auto|scroll/.test(getComputedStyle(n).overflowY))return n;return d}
function move(k){const M=film();if(M){const s={j:1,k:-1,d:5,u:-5}[k];if(k=='play')M.paused?M.play().catch(()=>{}):M.pause();else M.currentTime=Math.max(0,Math.min((M.duration||0)-.05,s?M.currentTime+s:k=='G'?1e9:0));return}const a=area(),h=innerHeight,by={j:80,k:-80,d:h/2,u:-h/2}[k];if(by)a.scrollBy({top:by,behavior:'instant'});else a.scrollTo({top:k=='G'?a.scrollHeight:0,behavior:'instant'})}
// サイトの側にカーソルがあるときも同じキーが効くように、via に渡す。文字を書く欄では Esc だけ
addEventListener('keydown',e=>{if(e.isComposing||e.ctrlKey||e.altKey||e.metaKey)return;const t=e.composedPath()[0],w=t.isContentEditable||/^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName);
  if(w){if(e.key=='Escape'){t.blur();say({via:'esc'})}return}
  const k=/^Key/.test(e.code)?e.shiftKey?e.code[3]:e.code[3].toLowerCase():e.key;if(hints||film()&&k==' '||/^([jkdugGHLfhleEwzZ]|Escape)$/.test(k)&&!/^(Shift|Tab)$/.test(k)){stop(e);say({via:'key',k,repeat:e.repeat})}},true);
addEventListener('mousedown',()=>{if(!on)say({via:'in'})},true);
addEventListener('scroll',()=>{draw();show(null);hintsOff()},{capture:true,passive:true});addEventListener('resize',draw);setInterval(()=>{if(pins.length)draw()},700);
addEventListener('message',e=>{if(e.source!==parent||e.origin!==home)return;const d=e.data||{};
  if(d.via=='set'){on=!!d.on&&!film();pins=d.pins||[];draw();if(!on)show(null);document.documentElement.style.cursor=on?'crosshair':''}
  else if(d.via=='go'){const t=find(d.sel);if(film()&&d.time!=null){film().pause();film().currentTime=d.time}else if(t)t.scrollIntoView({block:'center'})}
  else if(d.via=='move')move(d.k);else if(d.via=='hint')d.k?hintKey(String(d.k)):hintsOn();else if(d.via=='to'){if(/^\/(?!\/)/.test(d.path))location.replace(d.path)}
  else if(d.via=='reload')location.reload()});
// 読んだファイルが直されたら、自分で読み直す（スクロールの位置は残る）
setInterval(async()=>{if(document.hidden)return;try{const r=await fetch('/__via/new?since='+since,{cache:'no-store'});if((await r.json()).new)location.reload()}catch(e){}},1000);
const hi=()=>{draw();const M=film();if(M){const key='via-time';try{M.currentTime=+sessionStorage[key]||0}catch(e){}addEventListener('pagehide',()=>{sessionStorage[key]=M.currentTime});M.onloadedmetadata=draw;M.onerror=()=>M.replaceWith('この形式の動画は、ここでは再生できません。')}
  say({via:'ready',film:!!M,path:location.pathname+location.search,title:cut(document.title,80)})};
document.readyState=='loading'?addEventListener('DOMContentLoaded',hi):hi();
})();
