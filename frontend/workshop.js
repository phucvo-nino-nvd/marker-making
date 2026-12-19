
(()=>{
const $=id=>document.getElementById(id)
document.body.classList.add('solo')
const {shapes,rows,wall}=window.recording;

const marks={
 cut:'M5 8a3 3 0 1 1 .1 0M5 22a3 3 0 1 1 .1 0M7 7l14 12M7 17L21 5',
 chart:'M3 20V11H7V20ZM10 20V4H14V20ZM17 20V8H21V20Z',
 shield:'M12 2L21 5V11Q21 17 12 22Q3 17 3 11V5ZM8 12l3 3 5-6',
 file:'M5 2H14L19 7V22H5ZM14 2V8H19M9 12H15M9 16H14',
 prev:'M5 5V19M18 5L9 12L18 19Z',next:'M19 5V19M6 5L15 12L6 19Z',
 chev:'M6 9L12 15L18 9',fit:'M9 4H4V9M15 4H20V9M20 15V20H15M9 20H4V15',
 plus:'M5 12H19M12 5V19',minus:'M5 12H19',stop:'M7 5V19M16 5V19',play:'M6 4V20L19 12Z',
 replay:'M3 11A9 9 0 1 1 6 18M3 4V11H10'}
function icon(name,size=18){return '<svg aria-hidden="true" width="'+size+'" height="'+size+'" viewBox="0 0 24 24" stroke="currentColor" stroke-width="'+(name=='stop'?4:2)+'" fill="'+(['prev','next','play'].includes(name)?'currentColor':'none')+'" stroke-linecap="round" stroke-linejoin="round"><path d="'+marks[name]+'"/></svg>'}
document.querySelectorAll('[data-icon]').forEach(o=>o.outerHTML=icon(o.dataset.icon,o.closest('.foot')?15:18))
function sprite(c){
 let a=c.getContext('2d'),k='11142c',w='fff5cc',g='ffce48',f='f77e36',r='f54d64',b='a3274e',m='48e9bf',d='188b91'
 const px=(x,y,u,v,col)=>{a.fillStyle='#'+col;a.fillRect(x,y,u,v)}
 if(c.dataset.kind=='gift'){
 px(2,7,16,12,k);px(3,9,14,9,b);px(4,10,11,7,r);px(4,11,2,5,'ff9287');px(1,6,18,5,k);px(2,7,16,3,r);px(2,7,16,1,'ff9287');px(8,10,4,8,f);px(8,7,3,11,g);px(8,7,1,10,w)
 for(let x of [4,11]){px(x,2,5,4,g);px(x+1,3,3,2,b);px(x,2,3,1,w)}
 px(8,4,4,3,f);px(9,4,2,2,g);px(2,8,1,2,w)
 }else if(c.dataset.kind=='roll'){
 px(3,4,12,13,k);px(2,6,2,9,k);px(4,3,9,2,k)
 px(4,4,10,12,m);px(3,6,2,9,d);px(5,5,2,10,'baffde');px(7,4,2,7,'99ffcd');px(11,5,2,10,d)
 px(2,12,8,6,k);px(4,11,13,6,'27b6ac');px(4,15,12,2,'00738b');px(8,12,9,2,m);px(14,10,4,5,'87ffd1')
 px(2,5,12,3,d);px(4,3,9,6,d);px(4,3,9,5,m);px(3,4,11,3,'b5ffdb');px(5,4,7,3,'167581');px(6,4,5,2,k);px(7,5,3,1,d)
 }else if(c.dataset.kind=='cloth'){
 for(let j=0;j<3;j++){
 const y=11-j*4,col=['336886','c55a57','c7822e'][j],hi=['6fcbdd','ff8580','ffcf59'][j]
 px(2+j,y+1,15,6,k);px(2+j,y,13,5,col);px(3+j,y,11,4,hi);px(4+j,y+1,12,2,w);px(5+j,y+2,10,1,col);px(13+j,y,3,4,hi)
 }
 for(let j=0;j<5;j++)px(5+j*2,4-j%2,2,2,'ffdf7b');px(11,7,3,5,'feaf45');px(11,11,3,1,'8e4834');px(11,8,1,2,w)
 }else{
 px(4,3,12,14,k);px(2,6,16,9,k);px(3,5,14,11,'c44653');px(5,4,10,13,'fa6763')
 px(6,5,8,11,w);px(4,7,12,7,w);px(9,6,1,6,k);px(10,11,4,1,k);px(10,10,2,1,'ff565c')
 for(let x of [3,13]){px(x,2,4,3,f);px(x+1,1,3,2,g);px(x,3,2,1,w);px(x+1,16,2,2,g)}
 px(9,2,2,2,g);px(9,14,1,1,f)
 }}
document.querySelectorAll('[data-kind]').forEach(sprite)
const bg='#0b1428',colors=['#92e1ff','#ffbf52','#35cdae','#99b5f5','#a889f2','#fa6875','#ffe5a1']
const paths=shapes.map(ps=>{let p=new Path2D();ps.forEach(([x,y],j)=>j?p.lineTo(x,y):p.moveTo(x,y));p.closePath();return p})
const fmt=(x,n=2)=>x.toLocaleString('en-US',{minimumFractionDigits:n,maximumFractionDigits:n})
function area(q){return fmt(q.wa/1e6,3)}
// Each strip contains two walking poses. Hats, boots and parcels share a 22px grid.
const reduced=matchMedia('(prefers-reduced-motion: reduce)')
function troupe(container){
 const palette=[['#e9414d','#942243','#ed9b45','#ffdfad'],['#13b590','#07676c','#603742','#c47a54'],['#9781ff','#563589','#f39953','#ffd199'],['#ff9439','#b04136','#712b2d','#ed976f'],['#3db9ef','#26619b','#ffc25e','#ffdcaa'],['#f06096','#973769','#5e3444','#b66e4b']]
 return palette.map(([coat,dark,hair,skin],i)=>{
   const el=document.createElement('span'),sheet=document.createElement('canvas')
   el.className='elf';sheet.width=44;sheet.height=24
   const a=sheet.getContext('2d')
   for(let pose=0;pose<2;pose++){
     const ink='#142039',fur='#fff4ce',gold='#ffd253'
     const r=(x,y,w,h,c)=>{a.fillStyle=c;a.fillRect(x+22*pose,y,w,h)}
     const b=pose
     r(4,22,14,2,'#060e25aa')
     r(7-b,18,3,4,ink);r(12+b,18,3,4,ink)
     r(6-2*b,21,5,2,'#692d38');r(12+2*b,21,5,2,'#692d38')
     r(6-2*b,20,4,1,fur);r(12+2*b,20,4,1,fur)
     r(5,13+b,12,6,ink);r(6,13+b,10,6,dark);r(7,13+b,8,5,coat)
     r(6,17+b,10,1,'#563145');r(10,17+b,2,1,gold)
     r(6,6+b,10,8,ink);r(5,7+b,12,5,hair)
     r(3,9+b,16,2,skin);r(4,10+b,14,2,skin)
     r(7,8+b,8,5,skin);r(8,12+b,6,2,skin)
     r(7,8+b,4,1,hair);r(14,8+b,2,2,hair)
     r(8,9+b,1,2,ink);r(13,9+b,1,2,ink)
     r(7,11+b,2,1,'#e26959');r(13,11+b,2,1,'#e26959')
     r(10,12+b,2,1,'#99383d')
     r(5,5+b,12,3,dark);r(6,3+b,9,3,coat);r(7,2+b,6,2,coat)
     r(4,1+b,7,2,coat);r(3,2+b,4,2,dark);r(2,3+b,3,3,gold)
     r(8,3+b,4,1,'#ffffff66');r(4,6+b,14,2,fur)
     r(4,14+b,3,4,coat);r(15,14+b,3,4,coat)
     r(5,14+b,12,2,fur)
     r(7,15+b,8,4,colors[i]);r(10,15+b,2,4,fur)
     r(5,16+b,3,2,skin);r(14,16+b,3,2,skin)
   }
   el.append(sheet);el.style.setProperty('--i',i)
   el.style.left=(i+.5)/6*100+'%';el.style.animationDelay=(-i*.15)+'s'
   container.append(el);return el
 })
}
const elves=troupe($('crew'))

let deliveryFrame=0
function stopDelivery(){
 cancelAnimationFrame(deliveryFrame)
 $('delivery').hidden=true
 elves.forEach((el,j)=>{
   el.classList.remove('carrying')
   el.style.left=(j+.5)/6*100+'%'
 })
}
function lift(v,at){
 if(reduced.matches||zoom!==1||!at||view!=='work')return
 const layer=$('delivery'),a=layer.getContext('2d')
 layer.width=cloth.width;layer.height=cloth.height;layer.hidden=false
 const mini=at<=15
 const arrivals=mini?[v.poses.at(-1)]:v.poses.filter(p=>p[1]===v.n)
 const arriving=new Set(arrivals)
 draw(cloth,{...v,poses:v.poses.filter(p=>!arriving.has(p))},true)
 const k=layer.width/(mini?1500:6000)
 const flights=arrivals.map(([type,id,x,y,t],j)=>{
   const tx=mini?y/1000:x/1000,ty=mini?x/1000+24:1500-y/1000
   const helper=mini?(at-1)%6:j%6
   elves[helper].classList.add('carrying')
   return {type,id,tx,ty,theta:t/1e6,origin:(helper+.5)*layer.width/6,delay:Math.floor(j/6)*93}
 })
 const start=performance.now()
 function pass(now){
   a.clearRect(0,0,layer.width,layer.height)
   let finished=true
   for(const p of flights){
     const elapsed=(now-start)*(at>15?2:1)
     let f=Math.min(1,(elapsed-p.delay-160)/535)
     const lane=Math.floor(p.origin*6/layer.width)
     const target=Math.min(94,Math.max(6,p.tx*k/layer.width*100))
     const drift=Math.max(-6,Math.min(6,target-(lane+.5)/6*100))
     if(p.delay===0)elves[lane].style.left=(lane+.5)/6*100+drift*Math.sin(Math.PI*Math.min(1,elapsed/700))+'%'
     if(f<1)finished=false
     if(f<=0)continue
     const u=1-(1-f)**3
     const s=k*(.2+.8*u)
     a.save()
     a.translate((p.origin+drift*layer.width*.007)*(1-u)+k*p.tx*u,p.ty*k*f*(2-f))
     if(mini)a.transform(0,s,s,0,0,0);else a.scale(s,-s)
     a.rotate(p.theta)
     a.fillStyle=$('paint').value==='set'?'hsl('+((p.id*137.51)%360)+' 78% '+(59+(p.id%3)*6)+'%)':colors[p.type]
     a.fill(paths[p.type]);a.strokeStyle=f<1?'#fff0ac':bg;a.lineWidth=1.4*layer.width/cloth.clientWidth/s;a.stroke(paths[p.type]);a.restore()
   }
   if(!finished)deliveryFrame=requestAnimationFrame(pass)
   else{stopDelivery();draw(cloth,v,true);sound('put')}
 }
 sound('pick');deliveryFrame=requestAnimationFrame(pass)
}
// The first 15 steps reveal real pieces from set 1. Later steps reveal one complete
// set at a time. Only the original five records carry validation or elapsed time.
const pieceAreas=shapes.map(poly=>Math.abs(poly.reduce((s,[x,y],i)=>{
 const [u,v]=poly[(i+1)%poly.length];return s+x*v-y*u
},0))/2)
const first=rows[0].poses.filter(p=>p[1]===1).sort((a,b)=>pieceAreas[b[0]]-pieceAreas[a[0]])
const guideFrames=Array.from({length:47},(_,step)=>{
 const n=Math.max(0,step-14)
 const source=rows.find(r=>r.n>=n)
 if(source.n===n)return source
 const poses=step<=15?first.slice(0,step):source.poses.filter(p=>p[1]<=n)
 return {n,poses,illustrated:true,wa:9e6-poses.reduce((sum,p)=>sum+pieceAreas[p[0]],0)}
})
const list=()=>guideFrames,cur=()=>list()[+$('slider').value],cloth=$('cloth')
const detail=()=>+$('slider').value<=15
let view='work',timer=null,zoom=1,ox=0,oy=0,selected=0,drag=null,popTimer=null
function draw(c,q,main=false){
 c.setAttribute('aria-label',main?(detail()?q.poses.length+' of 15 pieces placed. Close-up of the first outfit.':q.n+' outfits. Use the left and right arrow keys to highlight an outfit. Escape clears it.'):q.n+' outfits on the fabric')
 let factor=main?zoom:1,zz=main?ox:0,zy=main?oy:0
 const mini=main&&detail()
 const W=Math.max(600,Math.min(3600,Math.round(c.clientWidth*Math.max(2,devicePixelRatio))))
 c.width=W;c.height=Math.round(W/4)
 let a=c.getContext('2d');a.fillStyle=bg;a.fillRect(0,0,W,c.height)
 a.setTransform(W/6000*factor,0,0,-c.height/1500*factor,-zz*W/6000*factor,c.height+zy*c.height/1500*factor)
 a.lineWidth=(main?1.25:1.1)*6000/(Math.max(c.clientWidth,320)*factor);a.lineJoin='round';a.strokeStyle=bg
 if(mini){
   const k=W/1500
   a.setTransform(0,k,k,0,0,24*k)
   a.lineWidth=1.2*1500/Math.max(c.clientWidth,320)
   if(q.poses.length<15){
     const [type,,x,y,t]=first[q.poses.length]
     a.save();a.translate(x/1000,y/1000);a.rotate(t/1e6)
     a.fillStyle=colors[type]+'20';a.fill(paths[type])
     a.strokeStyle=colors[type];a.setLineDash([10,6]);a.stroke(paths[type]);a.restore()
   }
 }
 let chosen=main?selected:0
 for(let i=0;i<q.poses.length;i++){
 const [type,id,x,y,theta]=q.poses[i]
 a.save();a.translate(x/1000,y/1000);a.rotate(theta/1e6);a.fillStyle=$('paint').value==='set'?('hsl('+((id*137.51)%360)+' 78% '+(59+(id%3)*6)+'%)'):colors[type]
 if(chosen&&id!==chosen)a.globalAlpha=.18
 a.fill(paths[type]);a.stroke(paths[type])
 if(chosen&&id===chosen){a.lineWidth*=1.35;a.strokeStyle='#fff2c5';a.stroke(paths[type])}
 a.restore()
 }
}
function locate(e){
 let r=cloth.getBoundingClientRect(),x=(e.clientX-r.left)/r.width*6000/zoom+ox,y=(1-(e.clientY-r.top)/r.height)*1500/zoom+oy
 if(detail())[x,y]=[(1-y/1500)*375-24,x/4]
 let a=cloth.getContext('2d');a.save();a.resetTransform()
 let out=null
 for(let [n,id,cx,cy,rot] of cur().poses){let u=x-cx/1000,v=y-cy/1000;if(Math.abs(u)>1200||Math.abs(v)>1200)continue
 let t=Math.cos(rot/1e6),s=Math.sin(rot/1e6)
 if(a.isPointInPath(paths[n],u*t+v*s,v*t-u*s)){out=[n,id];break}}
 a.restore();return out
}
function selection(){
 stopDelivery()
 $('palette').hidden=$('paint').value==='set'
 $('pick').textContent=selected?'Outfit '+selected+' · Clear':'Highlight an outfit'
 $('pieces').textContent=detail()?cur().poses.length+' of 15 pieces':selected?cur().poses.filter(p=>p[1]==selected).length+' pieces in this outfit':cur().poses.length+' pieces · 7 types'
 $('hint').hidden=true;draw(cloth,cur(),true)
}
function ruler(){
 let html=''
 for(let i=0;i<=120;i++){
 let x=100*i/120
 html+='<i class="'+(i%10?'':'big')+'" style="left:'+x+'%"></i>'
 if(i%(cloth.clientWidth<500?40:20)===0)html+='<span style="left:'+x+'%;'+(i===0?'transform:translateX(3px)':i===120?'transform:translateX(calc(-100% - 3px))':'')+'">'+fmt(detail()?i*12.5:ox+60*(i/1.2)/zoom,0)+'</span>'
 }
 $('rule').innerHTML=html
}
function canvasView(){
 ox=Math.max(0,Math.min(6000-6000/zoom,ox));oy=Math.max(0,Math.min(1500-1500/zoom,oy))
 $('scale').textContent=Math.round(100*zoom)+'%';$('minus').disabled=zoom===1;$('plus').disabled=zoom===4
 cloth.style.touchAction=zoom==1?'pan-y':'none';cloth.style.cursor=zoom===1?'crosshair':'grab'
 ruler();selection()
}
function adjust(k){
 let before=zoom;zoom=Math.max(1,Math.min(4,zoom*k));ox+=3000*(1/before-1/zoom);oy+=750*(1/before-1/zoom);canvasView()
}
$('plus').onclick=()=>adjust(2);$('minus').onclick=()=>adjust(.5);$('reset').onclick=()=>{zoom=1;ox=oy=0;canvasView()}
cloth.onpointerdown=e=>{if(e.button!==0)return;cloth.setPointerCapture(e.pointerId);drag={x:e.clientX,y:e.clientY,oldx:ox,oldy:oy,moved:false}}
cloth.onpointermove=e=>{
 if(drag){const dx=e.clientX-drag.x,dy=e.clientY-drag.y
 if(Math.abs(dx)+Math.abs(dy)>5)drag.moved=true
 if(drag.moved&&zoom>1){ox=drag.oldx-dx/cloth.clientWidth*6000/zoom;oy=drag.oldy+dy/cloth.clientHeight*1500/zoom;canvasView()}return}
 if(e.pointerType==='mouse'){const p=locate(e);$('hint').hidden=!p;if(p)$('hint').textContent=detail()?'Outfit 1 · Pattern '+(p[0]+1) :'Outfit '+p[1]+' · piece'+p[0]+' · Click to see all 15 pieces'}
}
cloth.onpointerup=e=>{if(!detail()&&drag&&!drag.moved){let p=locate(e);selected=p&&selected!==p[1]?p[1]:0;selection()}drag=null}
cloth.onpointercancel=()=>drag=null;cloth.onpointerleave=()=>$('hint').hidden=true
cloth.onkeydown=e=>{if(detail())return;if(e.key==='Escape')selected=0;else if(e.key==='ArrowRight')selected=selected%cur().n+1;else if(e.key==='ArrowLeft')selected=selected>1?selected-1:cur().n;else return;e.preventDefault();selection()}
$('pick').onclick=()=>{selected=selected?0:1;selection()}
$('palette').innerHTML=colors.map((c,n)=>'<i style="background:'+c+'" title="piece'+n+'"></i>').join('')

function mainButton(){
 const last=+$('slider').value===list().length-1
 $('play').innerHTML=icon(timer?'stop':last?'replay':'play')+(timer?(+$('slider').value>=15?'Pause · 2×':'Pause'):last?'Replay':+$('slider').value>=15?'Play · 2×':'Auto-play')
}
function pause(){clearTimeout(timer);timer=null;mainButton()}
function frame(at,animate=false){
 const previous=cur()
 let last=list().length-1;at=Math.min(last,Math.max(0,at));$('slider').value=at
 let v=cur()
 stopDelivery()
 clearTimeout(popTimer);let bubble=$('gain');bubble.hidden=true
 if(animate&&v.n>previous.n){
   bubble.textContent='+1 outfit'
   bubble.hidden=false;popTimer=setTimeout(()=>bubble.hidden=true,1030)
 }
 selected=0;zoom=1;ox=oy=0
 $('sets').textContent=v.n
 $('usage').innerHTML=fmt((1-v.wa/9e6)*100)+'<strong>%</strong>'
 $('waste').innerHTML=area(v)+' <strong>m²</strong>'
 $('evidence').textContent=v.illustrated?'Illustration':'Recorded · Verified'
 $('evidence').classList.toggle('verified',!v.illustrated)
 $('timeLabel').textContent=v.illustrated?'Pieces placed':'Recorded at'
 $('time').textContent=v.illustrated?v.poses.length:fmt(v.t)+' s'
 $('step').textContent=at===0?'Ready':at+' / '+last
 $('slider').setAttribute('aria-valuetext',v.poses.length+' pieces, '+v.n+' complete outfits'+(v.illustrated?', illustration':', recorded and verified'))
 $('prev').disabled=at===0
 $('next').textContent=at<15?(at===0?'Place first piece':'Place piece '+(at+1)):at===15?'See full sheet':at===last?'Get letter':'Add outfit '+(v.n+1)
 $('seek').style.setProperty('--at',at/last*100+'%')
 $('seek').querySelectorAll('i').forEach(o=>o.classList.toggle('later',+o.dataset.step>at))
 $('auditBtn').hidden=!!v.illustrated
 document.querySelector('[data-page="checks"]').disabled=!!v.illustrated
 $('sourceNote').textContent=v.illustrated?'Checks are available for the five saved layouts in Timeline.':'Our algorithm · Case 531 · Recorded layout'
 document.querySelector('#work .name p').textContent=detail()?'Close-up · sheet turned sideways':'6,000 × 1,500 mm'
 document.querySelector('#work .zoom').hidden=detail()
 $('pick').hidden=detail()
 if(at===last)pause()
 story(at,v)
 mainButton();canvasView()
 if(animate)lift(v,at)
 if(view==='work'&&!changingPage)writeRoute('work',true)
}
function setup(){
 const top=list().length-1
 $('slider').max=top
 for(const i of [0,15,...rows.map(r=>r.n+14)]){
   const tick=document.createElement('i')
   tick.style.left=i/top*100+'%';tick.dataset.step=i;$('seek').append(tick)
 }
 frame(0)
}
$('paint').onchange=()=>{selected=0;selection()}
$('slider').oninput=()=>{pause();frame(+$('slider').value)}
$('prev').onclick=()=>{pause();frame(+$('slider').value-1)}
$('next').onclick=()=>{
 pause()
 const at=+$('slider').value
 if(at===46){receiveLetter();return}
 frame(at+1,true)
}
function autoStep(){
 const at=+$('slider').value
 const baseDelay=[1,15,16,38,39,40,44,45].includes(at)?3200:at<=15?1200:1100
 const delay=at>=15?baseDelay/2:baseDelay
 timer=setTimeout(()=>{
   frame(at+1,true)
   if(timer)autoStep()
 },delay)
 mainButton()
}
$('play').onclick=()=>{
 if(timer){pause();return}
 if(+$('slider').value===46)frame(0)
 frame(+$('slider').value+1,true)
 if(+$('slider').value!==46)autoStep()
}
function progress(){
 $('journey').innerHTML=''
 rows.forEach((q,i)=>{
 let btn=document.createElement('button');btn.className='moment';btn.setAttribute('aria-current',String(q===cur()))
 btn.innerHTML='<canvas></canvas><span><b>'+q.n+' outfits</b><em>'+(i?'+'+(q.n-rows[i-1].n)+(q.n-rows[i-1].n===1?' outfit':' outfits'):'Start')+'</em><small>'+fmt(q.t)+' s</small></span><time>'+area(q)+' m² waste</time><u>'+fmt(100*(1-q.wa/9e6))+'%</u>'+icon('chev',18)
 $('journey').append(btn);draw(btn.querySelector('canvas'),q)
 btn.onclick=()=>{visit('work',q.n+14);$('slider').focus({preventScroll:true})}
 })
 $('delta').textContent='Case 531 · Seed 5101. The solver ran for '+fmt(wall)+' s and reduced waste by '+fmt((rows[0].wa-rows.at(-1).wa)/1e6,3)+' m² from the first layout. Only these five layouts have recorded times and checks. The other steps illustrate how the pieces fit.'
}
function audit(){
 let q=cur()
 $('proofTitle').textContent='Our algorithm · '+q.n+' outfits · Recorded at '+fmt(q.t)+' s'
 $('proof').innerHTML=[['Python',q.py],['Event demo worker',q.btc]].map(([label,num])=>'<tr><td>'+label+'</td><td>'+num+'</td><td>'+area(q)+'</td><td>Valid</td></tr>').join('')
 $('limits').innerHTML=[['Total pieces',fmt(q.poses.length,0)],['Minimum gap',fmt(q.gap,5)+' mm'],['Required gap','≥ 1 mm'],['Edge margin',fmt(q.edge,5)+' mm'],['Waste area',fmt(q.wa)+' mm²']].map(([a,b])=>'<dt>'+a+'</dt><dd>'+b+'</dd>').join('')
 $('digest').textContent='Kaggle · dev-03-531-5101 · SHA-256 '+q.sha+'. Checks used the original solution file. The display uses rounded coordinates.'
}
function open(key){
 pause();stopDelivery();view=key;$('gain').hidden=true
 for(let el of document.querySelectorAll('main>section'))el.hidden=el.id!==key
 document.querySelectorAll('[data-page]').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.page===key)))
 $('auditBtn').hidden=key!=='work'||!!cur().illustrated
 if(key==='work')canvasView();else if(key==='progress')progress();else if(key==='checks')audit()
 const replay=['work','checks','progress'].includes(key)
 document.querySelector('.navs').hidden=!replay
 document.querySelector('.foot').hidden=!replay||key==='progress'
 document.querySelector('.launch').hidden=key==='live'||key==='end'
}
document.querySelectorAll('[data-page]').forEach(b=>b.onclick=()=>visit(b.dataset.page,+$('slider').value))
$('auditBtn').onclick=()=>visit('checks',+$('slider').value);$('toWork').onclick=()=>visit('work',+$('slider').value)
function resize(){if(view==='work')canvasView();else if(view==='progress')progress()}
window.addEventListener('resize',resize)
document.addEventListener('visibilitychange',()=>{if(document.hidden)pause()})

const village=$('village')
const choices=Array.from(document.querySelectorAll('.choices button'))
function story(i,v){
 let title,explanation
 if(i===0){
   title='Let’s cut one outfit'
   explanation='One outfit takes 15 pieces. This is a close-up of the empty fabric. Choose Place first piece to fill the outline, or Auto-play to let the elves work.'
 }else if(i<15){
   title='Piece '+i+' of 15'
   explanation=i===1?'The first piece is down. The outline shows where the next piece goes. The elves can turn a piece, but they can’t flip it.':
    i<6?'The elves place the larger pieces first. Look for the matching curve along the next outline.':
    i<12?'Notice the thin strips of fabric between pieces. Every pair must stay at least 1 mm apart.':
    'The little pieces count too. This outfit is still incomplete until all 15 are on the sheet.'
 }else if(i===15){
   title='One complete outfit!'
   explanation='All 15 pieces fit. Now zoom out to the full 6 m × 1.5 m sheet and add a second outfit.'
 }else if(i<=37){
   title=v.n+' outfits on the full sheet'
   explanation=i===16?'Your first outfit is on the far left. Each new outfit adds another 15 pieces. Use Highlight an outfit to find them.':
    i<26?'The elves repeat the pattern across the sheet. Each new outfit fills more of the dark space.':
    'Watch the space on the right shrink. Can another full set of 15 pieces fit in the gaps?'
 }else if(i===38){
   title='The first saved layout'
   explanation='This is the first layout the solver saved. Both checks passed for 24 outfits. To fit more, the solver can move pieces it already placed.'
 }else if(i===39){
   title='Making room for outfit 25'
   explanation='Compare this with the previous step. The solver has changed the positions and angles of the pieces to fit another full outfit.'
 }else if(i<44){
   title='Building up to 30 outfits'
   explanation='The next saved layout contains 30 outfits. The elves are showing it one outfit at a time so you can follow the new arrangement.'
 }else if(i===44){
   title='30 outfits, 450 pieces'
   explanation='Look at the rows of matching colors. Turning the pieces lets their curved edges nest together and leaves fewer gaps.'
 }else if(i===45){
   title='One more in the gaps'
   explanation='At 14 seconds the solver had room for 31 outfits. Highlight an outfit to see how its pieces can be spread across the sheet.'
 }else{
   title='32 outfits on one sheet'
   explanation='That’s eight more than the first saved layout. Both checks passed. Choose Get letter to open Santa’s gift.'
 }
 $('chapter').textContent=title
 $('explain').textContent=explanation
 $('finishLine').hidden=i!==46
}
const local=document.documentElement.hasAttribute('data-server')
let active=0
function highlight(i){
 active=i
 $('ribbon').style.transform='translateY('+i*100+'%)'
 choices.forEach((c,j)=>c.classList.toggle('selected',i===j))
}
choices.forEach((c,i)=>{
 c.onpointerenter=c.onfocus=()=>highlight(i)
 c.onpointermove=()=>{if(i!==active)highlight(i)}
})
highlight(0)
// A shared URL contains only a screen and a public replay step, never a file or live job.
const routes={home:'/',how:'/how-to-play',game:'/puzzle',compareView:'/compare',work:'/demo',progress:'/timeline',checks:'/checks',live:'/solver',end:'/letter'}
const titles={home:'',how:'How to play',game:'Puzzle',compareView:'Compare layouts',work:'Our algorithm',progress:'Timeline',checks:'Checks',live:'Run solver',end:'A letter from Santa'}
const routed=location.protocol.startsWith('http')&&[...Object.values(routes),'/index.html'].includes(location.pathname.replace(/\/$/,'')||'/')
let changingPage=true
function writeRoute(where,replace){
 document.title=(titles[where]?titles[where]+' · ':'')+'Santa’s Pixel Atelier'
 if(!routed)return
 const step=+$('slider').value
 const showStep=(where==='checks'&&step!==46)||(['work','progress'].includes(where)&&step!==0)
 const path=routes[where]+(showStep?'?step='+step:'')
 if(location.pathname+location.search!==path)history[replace?'replaceState':'pushState'](null,'',path)
}
function restoreRoute(){
 if(!routed)return
 const path=location.pathname.replace(/\/$/,'')||'/'
 const where=Object.keys(routes).find(k=>routes[k]===path)||'home'
 const step=Number(new URLSearchParams(location.search).get('step'))
 visit(where,Number.isInteger(step)&&step>=0&&step<list().length?step:0,true)
}
function visit(where,step=0,restore=false){
 if(!restore&&!$('village').hidden&&where!=='home')sound('walk')
 if(where==='live'&&local){location.assign('/solve');return}
 if(where==='live')loadLimits()
 changingPage=true
 pause();stopDelivery()
 $('gain').hidden=true
 village.hidden=where!=='home'
 if(!village.hidden){
   view='home'
   if(!restore||document.activeElement!==document.body)choices[active].focus({preventScroll:true})
 }else{
   if(['work','progress','checks'].includes(where)){
     if(where==='checks'&&list()[step].illustrated)step=list().length-1
     frame(step)
   }
   if(where==='compareView')renderComparison()
   if(where==='end'){
     $('post').hidden=false;$('letter').hidden=$('farewell').hidden=true
     $('unwrap').setAttribute('aria-expanded','false')
     $('unwrap').classList.remove('untying')
   }
   open(where)
   if(where==='game'){hover=-1;renderGame()}
   $(where).querySelector('h2')?.focus({preventScroll:true})
 }
 changingPage=false
 writeRoute(where,restore)
 window.scrollTo(0,0)
}
window.addEventListener('popstate',restoreRoute)
document.querySelectorAll('[data-dest]').forEach(b=>b.onclick=()=>visit(b.dataset.dest))
$('back').onclick=() =>visit('home')
document.querySelector('.launch').onclick=()=>visit('live')
document.addEventListener('keydown',e=>{
 if(e.defaultPrevented)return
 if(village.hidden){
   if(view==='work'&&e.target!==cloth&&!e.target.matches('input,select')&&['ArrowRight','ArrowLeft'].includes(e.key)){
     e.preventDefault();if(e.key!=='ArrowRight'||+$('slider').value<46)$(e.key==='ArrowRight'?'next':'prev').click();return
   }
   if(e.key==='Escape'&&e.target!==cloth)visit('home')
   return
 }
 if(['ArrowDown','ArrowUp'].includes(e.key)){
   e.preventDefault()
   highlight((active+(e.key==='ArrowDown'?1:choices.length-1))%choices.length)
   choices[active].focus()
 }
 if(e.key==='Enter'&&(document.activeElement===document.body||choices.includes(document.activeElement))){
   e.preventDefault();choices[active].click()
 }
})
// A stocking occupies four cells. The 2 mm inset gap is implicit in the board.
const boot=[[0,0],[0,1],[1,1],[2,1]], scarf=[[0,0],[1,0],[2,0],[3,0]]
const labels=['Red stocking','Mint stocking','Gold scarf'],dyes=['#fa6575','#55daba','#ffc755']
let placed=[],picked=0,angle=0,hover=-1
function pattern(i=picked,k=angle){
 let a=i===2?scarf:boot
 for(let j=0;j<k;j++){
   let m=Math.max(...a.map(([x,y])=>y))
   a=a.map(([x,y])=>[m-y,x])
 }
 return a
}
function footprint(n){
 if(n<0||picked<0)return []
 const cells=pattern(),w=Math.max(...cells.map(([x])=>x)),h=Math.max(...cells.map(([,y])=>y))
 if(w>3||h>2)return []
 let best=[]
 for(const [dx,dy]of cells){
   const x=n%4-dx,y=Math.floor(n/4)-dy
   if(x<0||x+w>=4||y<0||y+h>=3)continue
   const ids=cells.map(([a,b])=>(b+y)*4+x+a)
   if(!best.length)best=ids
   if(!overlap(ids))return ids
 }
 return best
}
const overlap=ids=>placed.some(o=>o.ids.some(n=>ids.includes(n)))
const tiles=Array.from({length:12},(_,n)=>{
 const b=document.createElement('button')
 b.ariaLabel='Row '+(1+Math.floor(n/4))+', column '+(n%4+1)
 b.onpointerenter=b.onfocus=()=>{hover=n;paintBoard()}
 b.onclick=()=>place(n)
 b.onkeydown=e=>{
   const d={ArrowLeft:-1,ArrowRight:1,ArrowUp:-4,ArrowDown:4}[e.key]
   if(d){e.preventDefault();tiles[(n+12+d)%12].focus()}
   if(e.key.toLowerCase()==='r')$('rotate').click()
 }
 $('board').append(b);return b
})
$('board').onpointerleave=()=>{hover=-1;paintBoard()}
function paintBoard(){
 const startHere=hover<0&&!placed.length&&picked===0&&angle===0
 const ids=footprint(startHere?0:hover),bad=overlap(ids)
 tiles.forEach((b,n)=>{
   const p=placed.find(o=>o.ids.includes(n))
   const preview=ids.includes(n)
   b.style.setProperty('--dye',p?dyes[p.i]:preview?(bad?'#bc4260':dyes[picked])+'88':'transparent')
   b.className=p?'laid':startHere&&n===0?'ghost startHere':preview?'ghost':''
   b.setAttribute('aria-description',p?labels[p.i]:'Empty fabric')
 })
}
function place(n){
 const ids=footprint(n)
 if(picked<0)return
 if(!ids.length||overlap(ids)){
   sound('miss')
   $('guide').textContent='That won’t fit here. Rotate the piece, try another square or undo your last move.'
   return
 }
 sound('put');placed.push({i:picked,ids,angle})
 picked=labels.findIndex((_,i)=>!placed.some(p=>p.i===i))
 angle=0;hover=-1;renderGame()
}
function renderGame(){
 $('count').textContent=placed.length+' of 3 placed'
 $('rotate').disabled=picked<0
 $('clear').disabled=$('undo').disabled=!placed.length
 $('guide').textContent=picked<0?'All three fit! Compare your layout with the solver’s.':
   (picked===2&&angle%2?'Rotate the scarf to lay it across the fabric.':
   placed.length===1&&picked!==2?'Rotate the second stocking so its toe points the other way. Tap an empty square to place it.':
   picked===2?'Tap an empty row to place the scarf.':
   !placed.length&&picked===0&&angle===0?'Tap the marked square to place the red stocking, or choose another piece below.':
   'Tap the fabric to place this piece. Use Rotate to change its direction.')
 $('compare').classList.toggle('go',placed.length===3)
 $('compare').textContent=placed.length===3?'Compare layouts':'Show the solution'
 for(let i=0;i<3;i++){
   const btn=$('patterns').children[i],done=placed.find(p=>p.i===i)
   btn.disabled=!!done;btn.setAttribute('aria-pressed',String(i===picked))
   const c=btn.firstChild,a=c.getContext('2d'),p=pattern(i,done?.angle??(picked===i?angle:0))
   a.clearRect(0,0,48,48)
   const x0=(4-Math.max(...p.map(([x])=>x))-1)*6,y0=(4-Math.max(...p.map(([,y])=>y))-1)*6
   for(const [x,y]of p){
     a.fillStyle=dyes[i];a.fillRect(x0+x*12,y0+y*12,12,12)
     a.fillStyle='#fff4';a.fillRect(x0+x*12,y0+y*12,12,2)
   }
 }
 paintBoard()
}
labels.forEach((name,i)=>{
 const btn=document.createElement('button')
 btn.innerHTML='<canvas width="48" height="48"></canvas>'+name
 btn.onclick=()=>{sound('pick');picked=i;angle=0;hover=-1;renderGame()}
 $('patterns').append(btn)
})
$('rotate').onclick=()=>{sound('turn');angle=(angle+1)%4;renderGame()}
$('undo').onclick=()=>{sound('pick');const p=placed.pop();picked=p.i;angle=p.angle;hover=-1;renderGame()}
function resetGame(){placed=[];picked=0;angle=0;hover=-1;renderGame()}
$('clear').onclick=resetGame
function renderResult(canvas,input,result,palette){
 canvas.hidden=false;canvas.width=1680;canvas.height=Math.round(canvas.width*input.W/input.L)
 const a=canvas.getContext('2d'),k=canvas.width/input.L
 a.setTransform(k,0,0,-k,0,canvas.height)
 a.fillStyle=bg;a.fillRect(0,0,input.L,input.W)
 result.placements.forEach(({piece_id,vertices},i)=>{
   a.beginPath()
   for(const [x,y]of vertices)a.lineTo(x,y)
   a.closePath()
   a.fillStyle=palette?palette[i]:colors[input.pieces.findIndex(p=>p.id===piece_id)%colors.length]
   a.fill();a.strokeStyle=bg;a.lineWidth=input.L/1100;a.stroke()
 })
}
function renderComparison(){
 $('comparisonTitle').textContent=placed.length?'Your layout and ours':'Here’s one way to fit all three'
 $('hand').closest('figure').hidden=!placed.length
 $('retry').textContent=placed.length?'Try again':'Try it yourself'
 const c=$('hand');c.width=420;c.height=320
 const a=c.getContext('2d');a.fillStyle=bg;a.fillRect(0,0,420,320)
 for(const {i,ids}of placed){
   a.fillStyle=dyes[i]
   for(const n of ids){
     let x=n%4*100+11,y=Math.floor(n/4)*100+11
     a.fillRect(x,y,98,98)
     if(ids.includes(n+1)&&n%4!==3)a.fillRect(x+98,y,2,98)
     if(ids.includes(n+4))a.fillRect(x,y+98,98,2)
   }
 }
 $('yours').textContent='You · '+placed.length+' of 3'
 $('compareText').textContent=(placed.length===3?'You matched the solver! ':'Look at the toes. ')+'The solver turned one stocking halfway around and tucked the scarf underneath. All three fit with at least 1 mm between them.'
 renderResult($('mini'),{L:420,W:320},{"placements":[{"set_id":1,"piece_id":"boot","vertices":[[0.0523954424,100.3772014252],[298.0523954424,100.3772017232],[298.0523953444,198.3772017232],[98.0523953444,198.3772015232],[98.0523952444,298.3772015232],[0.0523952444,298.3772014252]]},{"set_id":1,"piece_id":"boot","vertices":[[397.210660379,298.0158846576],[99.210660379,298.0158577116],[99.2106692405,200.0158577116],[299.2106692405,200.0158757962],[299.2106782827,100.0158757962],[397.2106782827,100.0158846576]]},{"set_id":1,"piece_id":"scarf","vertices":[[398.0135344557,98.9758559795],[0.0135344557,98.9758203892],[0.0135432191,0.9758203892],[398.0135432191,0.9758559795]]}],"meta":{"solver":"nest-sparrow","mode":"direct","n":1,"time_s":0.103,"seed":1}},dyes)
}
$('compare').onclick=()=>visit('compareView')
$('begin').onclick=$('retry').onclick=()=>visit('game')
$('skip').onclick=$('demo').onclick=$('liveDemo').onclick=()=>visit('work')
$('startLive').onclick=()=>visit('live')
$('liveEnd').onclick=receiveLetter
function receiveLetter(){
 $('recap').textContent=view==='work'?'From the first piece to the last, you helped us fit 32 outfits on a single sheet of fabric.':$('result').dataset.summary||''
 visit('end')
}
$('unwrap').onclick=()=>{
 $('unwrap').setAttribute('aria-expanded','true')
 if($('unwrap').classList.contains('untying'))return
 $('unwrap').classList.add('untying')
 sound('open')
 setTimeout(()=>{
   if(view!=='end')return
   $('post').hidden=true;$('letter').hidden=$('farewell').hidden=false
   $('letter').querySelector('h2').focus({preventScroll:true});window.scrollTo(0,0)
 },reduced.matches?0:350)
}
$('return').onclick=()=>{resetGame();highlight(0);visit('home')}
$('again').onclick=()=>{resetGame();visit('game')}
// Only completed layouts travel back from the solver. The queue lives in this tab.
const outfitCount=n=>n+(n===1?' outfit':' outfits')
let cases=[],downloadURL,busy=false,stopping=false,limitsRead=false
const sampleCase={name:'set_000531.json',sample:true}
function clearResults(){
 $('download').hidden=$('fresh').hidden=$('batch').hidden=$('liveEnd').hidden=true
 if(downloadURL)URL.revokeObjectURL(downloadURL)
 downloadURL=null
 for(const c of cases)c.state.textContent=c.box.checked?'Ready':'Skipped'
 $('result').replaceChildren()
 delete $('result').dataset.summary
}
function updateSelection(){
 const sample=$('sample').getAttribute('aria-pressed')==='true'
 const total=sample?1:cases.filter(c=>c.box.checked).length
 $('selection').hidden=sample
 $('chosen').textContent=total+' of '+cases.length+' selected'
 $('allFiles').checked=total===cases.length&&total>0
 $('allFiles').indeterminate=total>0&&total<cases.length
 $('workers').disabled=busy||total<2
 if(total<2)$('workers').value='1'
 $('run').disabled=busy||!total
 $('run').textContent=busy?'Running…':total>1?'Run '+total+' files':'Run solver'
 $('capacity').textContent=total>1?
  'Each worker solves one file at a time. Keep this tab open until the batch finishes.':
  'One file uses one worker. Choose a different seed to try another layout.'
}
async function loadLimits(){
 if(limitsRead||local||location.protocol==='file:')return
 limitsRead=true
 try{
   const response=await fetch('/api/solve')
   if(!response.ok)return
   const settings=await response.json()
   for(const [id,limit] of [['threads',settings.threadLimit],['workers',settings.workerLimit]]){
     if(!Number.isInteger(limit)||limit<1)continue
     for(const opt of [...$(id).options])if(+opt.value>limit)opt.remove()
   }
   $('seconds').max=settings.secondsLimit
 }catch{/* Safe defaults are also enforced in the server function. */}
}
function chooseFiles(list){
 if(busy||!list.length)return
 clearResults()
 const picked=Array.from(list).filter(file=>/\.json$/i.test(file.name))
 const names=new Set()
 const items=document.createDocumentFragment()
 cases=picked.map(file=>{
   const row=document.createElement('label'),box=document.createElement('input')
   const label=document.createElement('span'),state=document.createElement('span')
   const path=file.webkitRelativePath||file.name
   const base=file.name.slice(0,-5).replace(/[^-a-z0-9_. ]/gi,'_').slice(0,160)||'case'
   let name=base
   for(let i=2;names.has(name.toLowerCase());i++)name=base+'_'+i
   names.add(name.toLowerCase())
   box.type='checkbox';box.checked=true
   box.onchange=()=>{clearResults();updateSelection()}
   label.textContent=label.title=path
   state.className='jobState';state.textContent='Ready'
   row.append(box,label,state);items.append(row)
   return {file,name:name+'.json',box,state}
 })
 $('sample').setAttribute('aria-pressed','false')
 $('caseList').replaceChildren(items)
 updateSelection()
 if(!picked.length)$('result').textContent='No JSON files found. Choose a folder with pattern files or try case 531.'
}
$('filesBtn').onclick=()=>$('upload').click()
$('folderBtn').onclick=()=>$('folder').click()
for(const id of ['upload','folder'])$(id).onchange=e=>{chooseFiles(e.target.files);e.target.value=''}
if(!('webkitdirectory' in $('folder')))$('folderBtn').hidden=true
$('sample').onclick=()=>{
 clearResults();cases=[];$('caseList').replaceChildren()
 $('sample').setAttribute('aria-pressed','true');updateSelection()
}
$('allFiles').onchange=()=>{
 for(const c of cases)c.box.checked=$('allFiles').checked
 clearResults();updateSelection()
}
$('stop').onclick=()=>{
 stopping=true;$('stop').disabled=true
 $('result').textContent='Finishing active files. No more files will start.'
}
function lockQueue(value){
 busy=value
 for(const el of $('search').elements)el.disabled=value
 $('stop').disabled=false
 updateSelection()
}
// Uncompressed ZIP32. The browser writes each JSON once and keeps duplicate names distinct.
function makeZip(entries){
 const encoder=new TextEncoder(),parts=[],directory=[]
 let offset=0,size=0
 const table=Uint32Array.from({length:256},(_,n)=>{
   for(let i=0;i<8;i++)n=(n>>>1)^((n&1)?0xedb88320:0)
   return n
 })
 const put=(buf,at,n)=>buf.setUint32(at,n,true)
 const short=(buf,at,n)=>buf.setUint16(at,n,true)
 for(const entry of entries){
   const name=encoder.encode(entry.outputName),bytes=entry.bytes
   let crc=-1
   for(const b of bytes)crc=(crc>>>8)^table[(crc^b)&255]
   const head=new DataView(new ArrayBuffer(30)),ref=new DataView(new ArrayBuffer(46))
   put(head,0,0x04034b50);short(head,4,20);short(head,6,2048);short(head,12,33)
   put(head,14,~crc);put(head,18,bytes.length);put(head,22,bytes.length);short(head,26,name.length)
   put(ref,0,0x02014b50);short(ref,4,20)
   new Uint8Array(ref.buffer,6,26).set(new Uint8Array(head.buffer,4))
   put(ref,42,offset)
   parts.push(head,name,bytes);directory.push(ref,name)
   offset+=30+name.length+bytes.length;size+=46+name.length
 }
 const end=new DataView(new ArrayBuffer(22))
 put(end,0,0x06054b50);short(end,8,entries.length);short(end,10,entries.length)
 put(end,12,size);put(end,16,offset)
 return new Blob([...parts,...directory,end],{type:'application/zip'})
}
async function solveOne(job,settings){
 let input
 if(!job.sample){
   if(job.file.size>64000)throw Error('File exceeds 64 KB')
   try{input=JSON.parse(await job.file.text())}catch{throw Error('Invalid JSON')}
   if(!Array.isArray(input?.pieces))throw Error('Missing pattern pieces')
 }
 const request={method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({...settings,sample:!!job.sample,input})}
 let response
 for(let attempt=0;attempt<3;attempt++){
   response=await fetch('/api/solve',{...request,signal:AbortSignal.timeout(25000)})
   if(response.status!==429||stopping||attempt===2)break
   await new Promise(done=>setTimeout(done,900*(attempt+1)))
 }
 if(!response.ok){
   const err=await response.json().catch(()=>({}))
   throw Error(err.error||'Server busy. Retry this file.')
 }
 const data=await response.json()
 const placements=data.result.placements
 if(!placements.length)throw Error('No complete outfit found')
 const count=new Set(placements.map(p=>p.set_id)).size
 return {...data,count,input:input||{L:6000,W:1500,pieces:shapes.map((_,i)=>({id:'piece'+i}))}}
}
$('search').onsubmit=async e=>{
 e.preventDefault()
 if(busy)return
 const sample=$('sample').getAttribute('aria-pressed')==='true'
 const jobs=sample?[sampleCase]:cases.filter(c=>c.box.checked)
 if(!jobs.length)return
 clearResults()
 const msg=$('result')
 if(location.protocol==='file:'){msg.textContent='Open the hosted website or start the local server to run a search.';return}
 if(jobs.length>1000){msg.textContent='Choose at most 1,000 patterns per batch.';return}
 const batch=jobs.length>1,parallel=Math.min(jobs.length,+$('workers').value)
 const settings={seed:+$('seed').value,threads:+$('threads').value,seconds:+$('seconds').value}
 stopping=false
 lockQueue(true)
 $('stop').hidden=$('batch').hidden=!batch
 $('batchBar').max=jobs.length;$('batchBar').value=0
 for(const c of cases)c.state.textContent=c.box.checked?'Queued':'Skipped'
 const outputs=[]
 let index=0,done=0,failed=0,total=0,running=0
 function progress(){
   $('batchBar').value=done
   $('batchSummary').textContent=done+' / '+jobs.length+' processed · '+running+' running · '+failed+' failed'
 }
 async function worker(){
   while(!stopping&&index<jobs.length){
     const i=index++,job=jobs[i]
     running++;progress()
     if(job.state)job.state.textContent='Running…'
     try{
       const {result,input,count,ms}=await solveOne(job,settings)
       if(!batch){
         renderResult($('fresh'),input,result)
         msg.dataset.summary='Your search found '+count+' complete '+(count===1?'outfit':'outfits')+' in '+fmt(ms/1000)+' s.'
         const tally=document.createElement('strong'),details=document.createElement('span')
         tally.textContent=outfitCount(count)+' · '+result.placements.length+(result.placements.length===1?' piece':' pieces')
         details.textContent='Seed '+settings.seed+' · '+fmt(ms/1000)+' s · Not independently checked'
         msg.replaceChildren(tally,details)
       }
       total+=count
       outputs.push({i,outputName:job.name.slice(0,-5)+'_output.json',bytes:new TextEncoder().encode(JSON.stringify(result))})
       if(job.state)job.state.textContent=outfitCount(count)+' · '+fmt(ms/1000)+' s'
     }catch(err){
       failed++
       const why=err.name==='TimeoutError'?'Request timed out. Retry this file.':err.message
       if(job.state)job.state.textContent=why
       if(!batch)msg.textContent=why
     }finally{running--;done++;progress()}
   }
 }
 try{
   msg.textContent=batch?'Processing selected patterns…':'Finding room for complete outfits…'
   await Promise.all(Array.from({length:parallel},worker))
   for(const job of jobs.slice(index))job.state.textContent='Stopped'
   if(batch){
     const summary=outputs.length+' of '+jobs.length+' files solved · '+outfitCount(total)
     msg.textContent=summary+(stopping&&index<jobs.length?' · '+(jobs.length-index)+' stopped':'')+(outputs.length?' · Not independently checked':'')
     msg.dataset.summary=summary
   }
   if(!outputs.length)return
   const blob=batch?makeZip(outputs.sort((a,b)=>a.i-b.i)):new Blob([outputs[0].bytes],{type:'application/json'})
   $('download').download=batch?'submissions.zip':outputs[0].outputName
   $('download').textContent=batch?'Download ZIP ('+outputs.length+')':'Save layout JSON'
   $('download').href=downloadURL=URL.createObjectURL(blob)
   $('liveEnd').hidden=$('download').hidden=false
   sound('ping')
 }finally{
   lockQueue(false);$('stop').hidden=true
 }
}
updateSelection()
// A small music box, with independent gains for the score and the workshop.
let audio,score,fx,musicTimer,beat=0,buffer,melodyAt=0
let musicOn=true,effectsOn=true
try{
 musicOn=localStorage.getItem('atelier.music')!=='off'
 effectsOn=localStorage.getItem('atelier.sfx')!=='off'
}catch{}
function soundLabels(){
 for(const [id,on,name] of [['music',musicOn,'Jingle Bells'],['effects',effectsOn,'sound effects']]){
   $(id).setAttribute('aria-pressed',String(on))
   $(id).title=(on?'Mute ':'Enable ')+name
 }
}
function wakeAudio(){
 if(!window.AudioContext)return
 if(!audio){
   audio=new AudioContext()
   score=audio.createGain();score.connect(audio.destination);score.gain.value=musicOn?.22:0
   fx=audio.createGain();fx.connect(audio.destination);fx.gain.value=effectsOn?.54:0
   buffer=audio.createBuffer(1,audio.sampleRate,audio.sampleRate)
   const wave=buffer.getChannelData(0)
   for(let i=0;i<wave.length;i++)wave[i]=Math.random()*2-1
   scheduleMusic()
 }
 if(audio.state==='suspended'&&!document.hidden)audio.resume().catch(()=>{})
}
function note(bus,freq,t,dur,volume,end=freq,wave='sine'){
 const tone=audio.createOscillator(),level=audio.createGain()
 tone.type=wave;tone.frequency.setValueAtTime(freq,t)
 tone.frequency.exponentialRampToValueAtTime(end,t+dur)
 level.gain.setValueAtTime(.0001,t)
 level.gain.exponentialRampToValueAtTime(volume,t+.009)
 level.gain.exponentialRampToValueAtTime(.0001,t+dur)
 tone.connect(level);level.connect(bus)
 tone.start(t);tone.stop(t+dur+.01)
}
function rustle(t,dur,hz,gain){
 const source=audio.createBufferSource(),filter=audio.createBiquadFilter(),level=audio.createGain()
 source.buffer=buffer;filter.type='bandpass';filter.frequency.value=hz;filter.Q.value=.7
 level.gain.setValueAtTime(0,t);level.gain.linearRampToValueAtTime(gain,t+dur*.17)
 level.gain.exponentialRampToValueAtTime(.0001,t+dur)
 source.connect(filter);filter.connect(level);level.connect(fx)
 source.start(t,Math.random()*.35,dur)
}
function bell(bus,f,t,g){
 note(bus,f,t,.78,g)
 note(bus,f*2.01,t,.32,g*.23)
 note(bus,f*3.02,t,.21,g*.07)
}
// Jingle Bells, James Lord Pierpont. Original synthesized music-box arrangement.
const tune=['EEE-EEE-','EGCDE---','FFFFFEEE','EDDED-G-','EEE-EEE-','EGCDE---','FFFFFEEE','GGFDC---','--------','--------']
const pitch={C:523.25,D:587.33,E:659.25,F:698.46,G:783.99}
function scheduleMusic(){
 clearTimeout(musicTimer)
 if(!audio||document.hidden||!musicOn)return
 if(melodyAt<audio.currentTime)melodyAt=audio.currentTime+.12
 while(melodyAt<audio.currentTime+.25){
   const bar=Math.floor(beat/8)%tune.length,pos=beat%8
   const f=pitch[tune[bar][pos]]
   if(f)bell(score,f,melodyAt,.19)
   if(bar<8&&pos%2===0){
     const root=[130.81,130.81,174.61,196,130.81,130.81,174.61,130.81][bar]
     note(score,root*(pos%4===2?1.5:1),melodyAt,.64,.12,undefined,'triangle')
   }
   beat++;melodyAt+=.265
 }
 musicTimer=setTimeout(scheduleMusic,110)
}
function sound(name){
 if(!effectsOn)return
 wakeAudio()
 if(!audio)return
 const t=audio.currentTime+.008
 if(name==='walk'){
   for(let i=0;i<4;i++){
     const s=t+i*.285
     rustle(s,.32,i%2?720:540,.52);rustle(s+.04,.2,3550,.115)
     note(fx,112,s,.21,.16,57)
     for(let n=0;n<8;n++)rustle(s+n*.012,.035,1600+Math.random()*4000,.06)
   }
 }else if(name==='pick'){
   rustle(t,.19,1550,.19);note(fx,440,t,.13,.11,760)
 }else if(name==='put'){
   rustle(t,.14,810,.38);note(fx,260,t,.18,.22,105,'triangle')
 }else if(name==='open'){
   rustle(t,.48,2050,.3);rustle(t+.17,.37,780,.25)
   ;[523,659,784,1046].forEach((f,i)=>bell(fx,f,t+.15+i*.14,.17))
 }else if(name==='turn')note(fx,550,t,.1,.13,690)
 else if(name==='miss')note(fx,240,t,.19,.14,155,'triangle')
 else bell(fx,880,t,.07)
}
for(const evt of ['pointerdown','keydown'])document.addEventListener(evt,e=>{
 if(e.isTrusted&&(musicOn||effectsOn))wakeAudio()
},{capture:true})
for(const id of ['music','effects'])$(id).onclick=()=>{
 wakeAudio()
 if(id==='music')musicOn=!musicOn
 else effectsOn=!effectsOn
 if(audio){
   score.gain.setTargetAtTime(musicOn?.22:0,audio.currentTime,.025)
   fx.gain.setTargetAtTime(effectsOn?.54:0,audio.currentTime,.012)
   if(id==='music')scheduleMusic()
   else sound('ping')
 }
 try{localStorage.setItem('atelier.music',musicOn?'on':'off');localStorage.setItem('atelier.sfx',effectsOn?'on':'off')}catch{}
 soundLabels()
}
document.addEventListener('visibilitychange',()=>{
 if(!audio)return
 if(document.hidden){clearTimeout(musicTimer);audio.suspend().catch(()=>{})}
 else{wakeAudio();scheduleMusic()}
})
soundLabels()
setup()
changingPage=false
restoreRoute()
})();
