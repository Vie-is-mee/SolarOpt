import {useEffect,useMemo,useRef,useState} from 'react'
import {solarPosition} from '../solarPosition'

/* A small house under the real sun of Ho Chi Minh City: every shadow below is projected from the computed sun,
   nothing is animated by hand. East is +x, north is +y, up is +z, metres. */
type P3=[number,number,number]
type Box={x:number;y:number;w:number;d:number;z:number;h:number;tone:[number,number,number]}
const LAT=10.78,LON=106.7,D=Math.PI/180,W=960,H=620,S=22,TURN=148*D,LIFT=Math.sin(38*D),RISE=Math.cos(38*D)
const ROOF=9.6
const HOUSE:Box={x:-4,y:-8,w:8,d:16,z:0,h:ROOF,tone:[236,232,222]}
const HUT:Box={x:-4,y:-8,w:8,d:3.6,z:ROOF,h:2.7,tone:[226,220,207]}
const TANK:Box={x:-3.7,y:6.1,w:1.6,d:1.6,z:ROOF,h:2.5,tone:[176,190,196]}
const NEXT:Box={x:4.9,y:-7,w:8.6,d:14,z:0,h:14.2,tone:[222,214,200]}
const LOW:Box={x:-13,y:-7,w:8,d:12,z:0,h:5.6,tone:[205,150,120]}
const GROUND:P3[]=[[-18,-14,0],[18,-14,0],[18,13,0],[-18,13,0]]
const PANELS=Array.from({length:6*4},(_,i)=>{const c=i%4,r=Math.floor(i/4);return {x:-2.1+c*1.36,y:-4+r*1.68+(r>2?.35:0),w:1.13,d:1.6}})
const MONTHS=['Th 1','Th 2','Th 3','Th 4','Th 5','Th 6','Th 7','Th 8','Th 9','Th 10','Th 11','Th 12']
const at=([x,y,z]:P3):[number,number]=>{const e=x*Math.cos(TURN)-y*Math.sin(TURN),n=x*Math.sin(TURN)+y*Math.cos(TURN);return [W/2+20+e*S,H*.66-n*S*LIFT-z*S*RISE]}
const path=(ps:P3[])=>'M'+ps.map(p=>at(p).map(v=>v.toFixed(1)).join(' ')).join('L')+'Z'
const rect=(b:{x:number;y:number;w:number;d:number},z:number):P3[]=>[[b.x,b.y,z],[b.x+b.w,b.y,z],[b.x+b.w,b.y+b.d,z],[b.x,b.y+b.d,z]]
function hull(pts:[number,number][]){const s=[...pts].sort((a,b)=>a[0]-b[0]||a[1]-b[1]),cross=(o:number[],a:number[],b:number[])=>(a[0]-o[0])*(b[1]-o[1])-(a[1]-o[1])*(b[0]-o[0])
 const half=(list:[number,number][])=>{const h:[number,number][]=[];for(const p of list){while(h.length>1&&cross(h[h.length-2],h[h.length-1],p)<=0)h.pop();h.push(p)}h.pop();return h}
 return [...half(s),...half([...s].reverse())]}
/** Where a box throws its shadow on the level z, or null when it does not rise above it. */
function shadowOn(b:Box,z:number,alt:number,az:number){const base=Math.max(0,b.z-z),top=b.z+b.h-z;if(top<=0||alt<=1)return null
 const k=1/Math.tan(alt*D),dx=-Math.sin(az*D)*k,dy=-Math.cos(az*D)*k
 return hull([base,top].flatMap(h=>rect(b,0).map(([x,y]):[number,number]=>[x+dx*h,y+dy*h])))}
const inside=(ring:[number,number][],x:number,y:number)=>ring.every(([ax,ay],i)=>{const [bx,by]=ring[(i+1)%ring.length];return (bx-ax)*(y-ay)-(by-ay)*(x-ax)>=0})
const clock=(h:number)=>`${Math.floor(h)}:${String(Math.round(h%1*60)).padStart(2,'0')}`

export default function SunHouse(){
 const [hour,setHour]=useState(8.5),[month,setMonth]=useState(11),[playing,setPlaying]=useState(false),host=useRef<HTMLDivElement>(null)
 const touched=useRef(false)
 useEffect(()=>{if(matchMedia('(prefers-reduced-motion:reduce)').matches)return
  const io=new IntersectionObserver(([e])=>{if(e.isIntersecting){if(!touched.current)setPlaying(true)}else setPlaying(false)},{threshold:.45});io.observe(host.current!);return()=>io.disconnect()},[])
 useEffect(()=>{if(!playing)return;let id=0,last=performance.now();const step=(t:number)=>{const dt=Math.min(.1,(t-last)/1000);last=t;setHour(h=>{const n=h+dt*1.1;return n>18?6:n});id=requestAnimationFrame(step)};id=requestAnimationFrame(step);return()=>cancelAnimationFrame(id)},[playing])
 const date=`2026-${String(month+1).padStart(2,'0')}-21`
 const sun=solarPosition(LAT,LON,date,hour),alt=sun.alt,az=sun.az,up=alt>1
 const arc=useMemo(()=>{const pts:string[]=[];for(let h=5.4;h<=18.6;h+=.2){const s=solarPosition(LAT,LON,date,h);if(s.alt<0)continue;pts.push(dome(s.alt,s.az).map(v=>v.toFixed(1)).join(' '))}return 'M'+pts.join('L')},[date])
 const lightDir:P3=[Math.sin(az*D)*Math.cos(alt*D),Math.cos(az*D)*Math.cos(alt*D),Math.sin(alt*D)]
 const lit=(n:P3)=>up?.74+.26*Math.max(0,n[0]*lightDir[0]+n[1]*lightDir[1]+n[2]*lightDir[2]):.6
 const tint=(c:[number,number,number],k:number)=>`rgb(${c.map(v=>Math.round(v*k)).join(' ')})`
 const roofShadows=[HUT,TANK,NEXT].map(b=>shadowOn(b,ROOF,alt,az)).filter(r=>r!==null)
 const ground=[HOUSE,NEXT,LOW].map(b=>shadowOn(b,0,alt,az)).filter(r=>r!==null)
 const shaded=PANELS.map(p=>up&&roofShadows.some(r=>inside(r,p.x+p.w/2,p.y+p.d/2)))
 const bad=shaded.filter(Boolean).length,[sx,sy]=dome(Math.max(alt,0),az)
 const solid=(b:Box,key:string)=><g key={key}><path d={path([[b.x,b.y+b.d,b.z],[b.x+b.w,b.y+b.d,b.z],[b.x+b.w,b.y+b.d,b.z+b.h],[b.x,b.y+b.d,b.z+b.h]])} fill={tint(b.tone,lit([0,1,0])*.95)}/><path d={path([[b.x,b.y,b.z],[b.x,b.y+b.d,b.z],[b.x,b.y+b.d,b.z+b.h],[b.x,b.y,b.z+b.h]])} fill={tint(b.tone,lit([-1,0,0])*.88)}/><path d={path(rect(b,b.z+b.h))} fill={tint(b.tone,lit([0,0,1]))}/></g>
 const flat=(ring:[number,number][],z:number,i:number)=><path key={i} d={path(ring.map(([x,y]):P3=>[x,y,z]))}/>
 const windows=Array.from({length:3},(_,f)=>[-2.9,.4].map(x=>path([[x,8,1.6+f*3.2],[x+2.4,8,1.6+f*3.2],[x+2.4,8,3.1+f*3.2-.1],[x,8,3.1+f*3.2-.1]]))).flat()
 const take=(fn:()=>void)=>{touched.current=true;setPlaying(false);fn()}
 return <div className="lp-sunhouse" ref={host}>
  <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={`Nhà mẫu lúc ${clock(hour)}, ${MONTHS[month]}: ${bad} trên ${PANELS.length} tấm bị bóng`}>
   <defs><clipPath id="lp-roof"><path d={path(rect(HOUSE,ROOF))}/></clipPath><clipPath id="lp-land"><path d={path(GROUND)}/></clipPath><clipPath id="lp-low"><path d={path(rect(LOW,LOW.h))}/></clipPath><radialGradient id="lp-sun"><stop offset="0" stopColor="#ffd566"/><stop offset=".4" stopColor="#f6b42c"/><stop offset="1" stopColor="#f6b42c" stopOpacity="0"/></radialGradient></defs>
   <path d={arc} className="lp-arc"/>
   {up&&<><circle cx={sx} cy={sy} r="46" fill="url(#lp-sun)" opacity=".55"/><circle cx={sx} cy={sy} r="15" fill="#f6b42c"/></>}
   <path d={path(GROUND)} className="lp-ground"/>
   <g className="lp-shadow" clipPath="url(#lp-land)">{ground.map((r,i)=>flat(r,0,i))}</g>
   {solid(NEXT,'next')}{solid(HOUSE,'house')}
   {windows.map((d,i)=><path key={i} d={d} className="lp-window"/>)}
   {PANELS.map((p,i)=><g key={i} className={shaded[i]?'lp-pv dark':'lp-pv'}><path d={path(rect(p,ROOF+.12))}/><path d={path([[p.x+.03,p.y+p.d/2,ROOF+.12],[p.x+p.w-.03,p.y+p.d/2,ROOF+.12]])} className="mid"/></g>)}
   <g clipPath="url(#lp-roof)" className="lp-shadow roof">{roofShadows.map((r,i)=>flat(r,ROOF,i))}</g>
   {solid(HUT,'hut')}{solid(TANK,'tank')}{solid(LOW,'low')}
   <g clipPath="url(#lp-low)" className="lp-shadow roof">{[HOUSE,NEXT].map((b,i)=>{const r=shadowOn(b,LOW.h,alt,az);return r&&flat(r,LOW.h,i)})}</g>
  </svg>
  <div className="lp-sunbar">
   <button type="button" className="lp-play" aria-label={playing?'Dừng':'Chạy một ngày'} onClick={()=>{touched.current=true;setPlaying(p=>!p)}}>{playing?<svg viewBox="0 0 20 20"><path d="M6 4h3v12H6zM11 4h3v12h-3z"/></svg>:<svg viewBox="0 0 20 20"><path d="M6 3.5v13l10-6.5z"/></svg>}</button>
   <label><span className="lp-sr">Giờ trong ngày</span><input type="range" min={6} max={18} step={.05} value={hour} onChange={e=>take(()=>setHour(Number(e.target.value)))}/></label>
   <output>{clock(hour)}</output>
   <p aria-live="off"><b>{up?`${PANELS.length-bad}/${PANELS.length}`:'0'}</b> tấm đang có nắng</p>
  </div>
  <div className="lp-months" role="group" aria-label="Chọn tháng">{MONTHS.map((m,i)=><button type="button" key={m} aria-pressed={i===month} onClick={()=>{touched.current=true;setMonth(i)}}>{m}</button>)}</div>
 </div>
}
function dome(alt:number,az:number):[number,number]{const R=17,a=alt*D,[x,y]=at([Math.sin(az*D)*Math.cos(a)*R,Math.cos(az*D)*Math.cos(a)*R,Math.sin(a)*R*.92+3]);return [x,y]}
