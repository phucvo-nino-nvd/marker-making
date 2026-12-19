(()=>{
const $=id=>document.getElementById(id)
const red=$('ribbon').getContext('2d')
// One continuous strand, highlighted on top, threaded through a gold needle.
function thread(x,y,color){
 red.fillStyle=color
 red.fillRect(Math.round(x),Math.round(y),1,1)
}
for(let dy=3;dy>=0;dy--){
 const color=['#ff7972','#fa233e','#b00d32','#460f32'][dy]
 for(let i=0;i<147;i+=.35){
   const y=28+Math.sin(i*.077)*1.2+Math.cos(i*.14)
   thread(i+5,y+dy,color)
 }
 for(let i=0;i<6.29;i+=.05)thread(15+10*Math.cos(i),27+4*Math.sin(i)+2*Math.cos(i),color)
}
for(let i=0;i<31;i++){
 const y=34-Math.round(i*.48)
 thread(129+i,y+1,'#633445')
 thread(129+i,y,'#ffc14d')
 if(i>3)thread(129+i,y-1,'#fff2ae')
 if(i>20)thread(129+i,y-2,'#ffcf62')
 if(i>22&&i<29)thread(129+i,y-1,'#a62b37')
}
for(let i=-5;i<=5;i++){
 const d=Math.abs(i)<2?1:0
 red.fillStyle=Math.abs(i)<3?'#fffcce':'#ffbd4b'
 red.fillRect(162-d,15+i,1+d*2,1)
 red.fillRect(162+i,15-d,1,1+d*2)
}
function sprite(c,art,colors){
 c.width=c.height=16
 const a=c.getContext('2d')
 art.forEach((line,y)=>[...line].forEach((p,x)=>{
   if(colors[p]){a.fillStyle=colors[p];a.fillRect(x,y,1,1)}
 }))
}
const icons=[
 ['','  gggg    gggg',' ggwwwggggwwwgg',' gwwwwwwwwwwwwg',' gwbbbwggwbbbwg',' gwwwwwggwwwwwg',' gwbbbwggwbbbwg',' gwwwwwggwwwwwg',' gwbbwwggwbbwwg',' gwwwwwggwwwwwg',' gwwwwwggwwwwwg',' ggggggrrgggggg','     ggrrgg','       rr','       r'],

 ['','  wwwwwww',' wwwwwwwww','  bbbbbbb','   rrrgrr','   rrrgrr','   rrrgrr','   rrrrrr','   rrrrrrwwww','   rrrrrrrwww','   ggrrrrrwww','   ggrrrrwww','    ggrrwww','     bbbbb'],
 ['','       g','    ggggggg','  ggwwgggwwgg','  gwkkwgwkkwg',' ggwkkwgwkkwgg',' gggwwgggwwggg',' ggggggkgggggg',' gggwwgggwwggg',' ggwkkwgwkkwgg','  gwkkwgwkkwg','  ggwwgggwwgg','    ggggggggrrr','      ggg    rr'],
 ['','   rr    gg','  gggg  gggg',' gggggggggggg',' gwwggggggrrgw',' gwgggggggrrgw',' gggggggggrrgw','  gg    gggggw','  wk    ggggg','   w    ggggg','   w    gggrg','  rrrr  ggggg',' wwwwwwwwwwwww',' ggggggggggggg',' bbbbbbbbbbbbb']
]
document.querySelectorAll('.choices button canvas').forEach((c,i)=>{
 c.ariaHidden='true';sprite(c,icons[i],{w:'#fff6d6',g:'#ffc34e',r:'#f63b53',b:'#8999dc',k:'#172454'})
})
const pointer=document.createElement('canvas')
sprite(pointer,['kk','kwk','kwwk','krwwk','krrwwk','kwrrwwk','kwwrrwwk','krwwrrwwk','krrwwrrwwk','kwrrwwwwwwk','kwwrrwkkkkkk','kwkwwrwk gg','kk krwwkgrgg','   krrwwkgrg','    kwwk gg','     kk'],{k:'#210d34',w:'#fff7d9',r:'#ff4052',g:'#19cb9d'})
const arrow=document.createElement('canvas');arrow.width=arrow.height=32
const pen=arrow.getContext('2d');pen.imageSmoothingEnabled=false;pen.drawImage(pointer,0,0,32,32)
document.body.style.setProperty('--holly','url('+arrow.toDataURL()+') 1 1, auto')
const trail=document.createElement('canvas');trail.id='sparkles';trail.ariaHidden='true'
document.body.append(trail)
const stars=trail.getContext('2d')
let sparks=[],lastX=-100,lastY=0,trailId
function sparkle(t){
 stars.clearRect(0,0,trail.width,trail.height)
 sparks=sparks.filter(p=>t-p.start<440)
 for(const p of sparks){
   const k=Math.max(0,(t-p.start)/440)
   const x=Math.round(p.x+p.dx*k),y=Math.round(p.y+10*k*k-3*k)
   const r=Math.round((1-k)*p.r)
   stars.globalAlpha=1-k;stars.fillStyle=p.c
   stars.fillRect(x-r,y,2*r+1,1);stars.fillRect(x,y-r,1,2*r+1)
 }
 trailId=sparks.length?requestAnimationFrame(sparkle):0
}
document.addEventListener('pointermove',e=>{
 if(e.pointerType!=='mouse'||!play||reduce.matches||Math.hypot(lastX-e.clientX,lastY-e.clientY)<9)return
 if(trail.width!==Math.ceil(innerWidth/2)||trail.height!==Math.ceil(innerHeight/2)){
   trail.width=Math.ceil(innerWidth/2);trail.height=Math.ceil(innerHeight/2)
 }
 lastX=e.clientX;lastY=e.clientY
 sparks.push({x:lastX/2+6,y:lastY/2+9,dx:Math.random()*10-5,c:['#ffcf69','#fffbe7','#ff656c','#7ff8cc'][Math.floor(Math.random()*4)],start:performance.now(),r:Math.random()*2+.55})
 if(!trailId)trailId=requestAnimationFrame(sparkle)
})
const scene=$('lights'),ctx=scene.getContext('2d'),art=document.querySelector('.landscape img')
const reduce=matchMedia('(prefers-reduced-motion: reduce)'),toggle=$('motion')
let play=!reduce.matches,raf=0,time=0,last=0
const sin=Math.sin,cos=Math.cos
// Sample the illustration's luminous areas as the starting texture of the sky.
// The mask excludes stars, roofs, the moon and the lettering.
const patches=[]
function texture(x,y,w,h,kind,spread){
 const buf=document.createElement('canvas');buf.width=w;buf.height=h
 const a=buf.getContext('2d')
 a.drawImage(art,x*2,y*2,w*2,h*2,0,0,w,h)
 const bytes=a.getImageData(0,0,w,h).data,mask=new Float32Array(w*h)
 for(let j=0;j<h;j++)for(let i=0;i<w;i++){
   const ix=j*w+i,k=ix*4
   const soft=Math.min(1,i/10,(w-1-i)/12,(h-1-j)/8)
   let m=0
   if(kind==='light'){
     const path=x<600?128-i*.56+9*sin(i*.065):62-i*.45
     m=Math.min(1,(path+18-j)/22,(j-path+72)/32,(bytes[k+1]-bytes[k]-8)/42)
     if(x<600&&((i-55)**2+(j-49)**2<260||i>205&&j>54-(i-205)*.7))m=0
   }else{
     const u=(h-j)/h
     m=Math.min(1,(spread*(.5+u)-Math.abs(i-w*.25-u*w*.46))/4,(bytes[k+2]-60)/60)
   }
   mask[ix]=Math.max(0,soft*m)
 }
 patches.push({x,y,w,h,kind,a,buf,bytes,mask,frame:a.createImageData(w,h)})
}
function atmosphere(p,t){
 const {w,h,mask,bytes,kind,frame,buf,x,y,a}=p
 const dst=frame.data,light=kind==='light'
 for(let j=0;j<h;j++){
   const f=1-j/h
   const wind=sin(j*.085+t*1.4)+.55*cos(j*.18+t*1.95)
   for(let i=0;i<w;i++){
     const q=j*w+i,m=mask[q]
     if(!m)continue
     let dx,dy,gain
     if(light){
       const phase=i*.05+t*.66+sin(i*.022-t*.49)*2.2
       dx=6*sin(i*.032-t*.66)+3*cos(phase)+wind*1.6
       dy=7*cos(phase)+3*sin(i*.13+t*1.2)+1.7*sin(i*.24+t*.9)
       gain=.99+.16*sin(phase*1.4)+.08*sin(phase*3.1+j*.022-t)+.065*cos(i*.91-dy*.16)
     }else{
       const roll=sin(i*.24-t*1.65+j*.18)
       dx=f*w*.074*(wind+.32*roll)
       dy=h*.072*(sin(j*.2+t*1.8)+roll*.68)
       gain=1+.092*roll+.07*wind
     }
     const sx=Math.min(w-1.01,Math.max(0,i+m*dx)),sy=Math.min(h-1.01,Math.max(0,j+m*dy))
     const u=sx|0,v=sy|0,z=(v*w+u)*4,fx=sx-u,fy=sy-v
     for(let c=0;c<3;c++){
       const b=z+c,d=b+w*4
       dst[q*4+c]=gain*((bytes[b]*(1-fx)+bytes[b+4]*fx)*(1-fy)+(bytes[d]*(1-fx)+bytes[d+4]*fx)*fy)
     }
     dst[q*4+3]=255*m
   }
 }
 a.putImageData(frame,0,0);ctx.drawImage(buf,x,y)
}
function prepare(){
 if(!art.naturalWidth||patches.length)return
 try{
   texture(373,0,248,146,'light')
   texture(775,0,61,94,'light')
   texture(728,0,103,49,'smoke',18)
   texture(635,0,39,19,'smoke',7)
   texture(314,227,46,55,'smoke',7)
   texture(345,256,49,42,'smoke',7)
   texture(390,223,43,36,'smoke',7)
 }catch{ /* Some file URLs disallow texture reads. Snow still works offline. */ }
}
art.addEventListener('load',prepare);prepare()
const snow=Array.from({length:620},(_,i)=>{
 const z=Math.random()**2
 return {x:Math.random()*900,y:Math.random()*500,v:10+z*32,r:z>.77?2:1,z,phase:i*.876}
})
function draw(now){
 time+=Math.min(.05,(now-last)/1000);last=now
 const t=time
 ctx.clearRect(0,0,836,470)
 for(const p of patches)atmosphere(p,t)
 for(const p of snow){
   const {x,y,v,z,r,phase}=p
   const xx=Math.round((x+80+t*v*.24+(6+10*z)*sin(t*.72+phase)+8*sin(t*.34+phase*.1))%900)-32
   const yy=Math.round((y+t*v+4*cos(phase+t*.8))%500)-10
   ctx.globalAlpha=(.53+.32*z+.16*sin(t*1.5+phase))*(xx<360&&yy<420?.65:1)
   ctx.fillStyle=z>.65?'#fffaf0':'#c8eaff'
   ctx.fillRect(xx,yy,r,r)
   if(z>.97){ctx.globalAlpha*=.52;ctx.fillRect(xx-2,yy,6,1);ctx.fillRect(xx,yy-2,1,6)}
 }
 ctx.globalAlpha=1;raf=requestAnimationFrame(draw)
}
function sync(){
 cancelAnimationFrame(raf)
 toggle.setAttribute('aria-pressed',String(play))
 toggle.title=play?'Pause animation':'Enable animation';toggle.ariaLabel=toggle.title
 if(play&&!$('village').hidden&&!document.hidden){last=performance.now();raf=requestAnimationFrame(draw)}
 else if(!play)ctx.clearRect(0,0,836,470)
}
toggle.onclick=()=>{play=!play;sync()}
reduce.addEventListener('change',()=>{play=!reduce.matches;sync()})
document.addEventListener('visibilitychange',sync)
new MutationObserver(sync).observe($('village'),{attributes:true,attributeFilter:['hidden']})
sync()
})();
