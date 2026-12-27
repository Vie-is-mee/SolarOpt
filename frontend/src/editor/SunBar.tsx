// The sun over the site: play a day, a month or a year, or drag to any moment. Never changes the design.
import {useEffect,useMemo,useRef,useState} from 'react'
import {sharp} from './sharpTiles'
import {Icon} from '../components/Icon'
import {directionName} from '../orientation'
import {hourText,type Clock} from './liveSun'
import type {SkyMode} from './skyLight'
import {createPlayer,daylight,momentAt,progressOf,sunAt,sunShare,ticks,type SunSpan} from './sunTimeline'

const SKIES:Record<SkyMode,[string,string,SkyMode]>={month:['cloud','Trời theo khí hậu của tháng','clear'],clear:['sun','Trời quang','grey'],grey:['cloud','Trời âm u','month']}
const SPANS:[SunSpan,string,number][]=[['day','Ngày',14],['month','Tháng',26],['year','Năm',22]],SPEEDS=[.5,1,2,4]
const W=1000,H=100,n=(v:number,d=0)=>v.toLocaleString('vi-VN',{maximumFractionDigits:d})
const dayText=(d:string)=>{const [,m,v]=d.split('-').map(Number);return `${v} tháng ${m}`}

export type SunBarProps={latitude:number;longitude:number;now:Clock;preview:Clock|null;onPreview:(c:Clock|null)=>void;onMoving:(moving:boolean)=>void
 power:{kw:number;pctOfPeak:number;shadedPct:number}|null;irradiance:number|null;shadedPct:number|null;open:boolean;onOpen:(v:boolean)=>void
 /** What the 3D sky looks like; null hides the choice (the flat drawing has no sky). */
 sky:SkyMode|null;onSky:(m:SkyMode)=>void}

export function SunBar({latitude:la,longitude:lo,now,preview,onPreview,onMoving,power,irradiance,shadedPct,open,onOpen,sky,onSky}:SunBarProps){
 const shown=preview??now,sun=sunAt(shown,la,lo),[span,setSpan]=useState<SunSpan>('day'),[playing,setPlaying]=useState(false),[speed,setSpeed]=useState(1)
 const at=progressOf(span,shown,la,lo),live=useRef({shown,onPreview,onMoving,la,lo});live.current={shown,onPreview,onMoving,la,lo}
 const settle=useRef<ReturnType<typeof setTimeout>|null>(null),held=useRef(false)
 const moving=(on:boolean)=>{if(settle.current)clearTimeout(settle.current);settle.current=null;if(on)live.current.onMoving(true);else settle.current=setTimeout(()=>live.current.onMoving(false),120)}
 const show=(t:number,s=span)=>{const v=live.current,base=s==='year'&&!(v.shown.hour>6.5&&v.shown.hour<17.5)?{...v.shown,hour:9}:v.shown;v.onPreview(momentAt(s,t,base,v.la,v.lo))}
 const player=useMemo(()=>createPlayer({seconds:SPANS.find(s=>s[0]===span)![2],loop:span!=='day',onFrame:t=>show(t,span),onEnd:()=>{setPlaying(false);moving(false)}}),[span])
 useEffect(()=>player.setSpeed(speed),[player,speed])
 useEffect(()=>()=>{player.pause();if(settle.current)clearTimeout(settle.current);live.current.onMoving(false)},[player])
 // The player stops by itself when the tab is hidden; the button has to follow.
 useEffect(()=>{const on=()=>{if(document.hidden){setPlaying(false);moving(false)}};document.addEventListener('visibilitychange',on);return()=>document.removeEventListener('visibilitychange',on)},[])
 useEffect(()=>{sharp.pause(playing);return()=>sharp.pause(false)},[playing])
 const stop=()=>{player.pause();setPlaying(false);moving(false)}
 const toggle=()=>{if(playing)return stop();const from=!sun.up&&span!=='year'||at>=.995?0:at;setPlaying(true);moving(true);player.play(from)}
 const pickSpan=(s:SunSpan)=>{if(s===span)return;stop();setSpan(s)}
 const drag=(t:number)=>{if(playing){player.pause();setPlaying(false)}moving(true);show(t);if(!held.current)moving(false)}
 const base=span==='day'?shown.date:span==='month'?shown.date.slice(0,7):shown.date.slice(0,4)
 const {line,marks,bands}=useMemo(()=>{const steps=span==='day'?56:span==='month'?168:52,m={date:shown.date,hour:shown.hour},pts:string[]=[]
  for(let i=0;i<=steps;i++){const t=i/steps,q=momentAt(span,t,m,la,lo),v=span==='year'?.15+.8*Math.max(0,(sunShare(q.date,la,lo)-.6)/.4):Math.max(0,sunAt(q,la,lo).altitude)/92;pts.push(`${(t*W).toFixed(1)},${(H-v*(H-8)).toFixed(1)}`)}
  return {line:pts.join(' '),marks:ticks(span,m,la,lo),bands:span==='month'?[1,2,3,4,5].map(i=>i/6*W):[]}},[span,base,la,lo])
 const height=span==='year'?.15+.8*Math.max(0,(sunShare(shown.date,la,lo)-.6)/.4):Math.max(0,sun.altitude)/92
 if(!open)return <button type="button" className="sb-chip" onClick={()=>onOpen(true)} title="Mở thanh mặt trời"><Icon name={sun.up?'sun':'moon'} size={17}/><b>{hourText(shown.hour)}</b><span>{dayText(shown.date)}</span></button>
 const {rise,set}=daylight(shown.date,la,lo)
 return <section className={`sb${preview?' preview':''}`} aria-label="Mặt trời theo thời gian">
  <button type="button" className="sb-play" aria-label={playing?'Dừng':`Chạy cả ${span==='day'?'ngày':span==='month'?'tháng':'năm'}`} title={playing?'Dừng':'Xem nắng và bóng chạy'} onClick={toggle}><Icon name={playing?'pause':'play'} size={16}/></button>
  <div className="sb-set"><div className="ed-seg" role="group" aria-label="Khoảng thời gian">{SPANS.map(([id,name])=><button key={id} type="button" className={span===id?'on':''} aria-pressed={span===id} onClick={()=>pickSpan(id)}>{name}</button>)}</div>
   <div><input type="date" aria-label="Ngày xem thử" value={shown.date} onChange={e=>{if(/^\d{4}-\d\d-\d\d$/.test(e.target.value)){stop();onPreview({date:e.target.value,hour:sun.up?shown.hour:9})}}}/><button type="button" className="sb-speed" title="Tốc độ chạy" onClick={()=>setSpeed(s=>SPEEDS[(SPEEDS.indexOf(s)+1)%SPEEDS.length])}>{n(speed,1)}×</button></div></div>
  <div className="sb-track"><svg viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" aria-hidden="true">{bands.map(x=><line key={x} x1={x} x2={x} y1="0" y2={H}/>)}<polygon points={`0,${H} ${line} ${W},${H}`}/><polyline points={line}/></svg>
   <i className={'sb-sun'+(sun.up?'':' down')} style={{left:`${at*100}%`,bottom:8.5+height*31}}/><i className="sb-now" style={{left:`${at*100}%`}}/>
   <input type="range" min={0} max={1} step={span==='day'?1/144:span==='month'?1/360:1/365} value={at} aria-label="Kéo để đổi thời điểm" aria-valuetext={`${hourText(shown.hour)}, ${dayText(shown.date)}`} onPointerDown={()=>{held.current=true;moving(true)}} onPointerUp={()=>{held.current=false;moving(false)}} onPointerCancel={()=>{held.current=false;moving(false)}} onChange={e=>drag(Number(e.target.value))}/>
   <div className="sb-ticks" aria-hidden="true">{marks.filter(t=>span!=='year'||!t.strong).map(t=><span key={t.label} className={t.strong?'strong':''} style={{left:`${t.t*100}%`}}>{span==='day'?t.label.replace(' giờ',':00'):span==='month'?t.label.replace('Ngày ',''):t.label.replace('Thg ','T')}</span>)}{span==='year'&&marks.filter(t=>t.strong).map(t=><em key={t.label} title={t.label} style={{left:`${t.t*100}%`}}/>)}</div></div>
  <div className="sb-read" aria-live="off"><b>{hourText(shown.hour)}<small>{dayText(shown.date)}</small></b>
   {sun.up?<span>cao {n(sun.altitude)}°, {directionName(Math.round(sun.azimuth)).replace(/ *\(.*/,'')}</span>:<span>mọc {hourText(rise)}, lặn {hourText(set)}</span>}
   {sun.up&&!playing&&(power?<span className="kw">{n(power.kw,1)} kW · {n(power.pctOfPeak)}% công suất</span>:shadedPct!=null&&irradiance!=null?<span className="kw">{n(irradiance)} W/m² · bóng {n(shadedPct)}%</span>:null)}</div>
  <div className="sb-end">{sky&&<button type="button" className={`ed-btn sb-sky ${sky}`} title={`${SKIES[sky][1]}. Bấm để đổi. Chỉ đổi hình 3D, không đổi số liệu.`} aria-label={`${SKIES[sky][1]}, bấm để đổi`} onClick={()=>onSky(SKIES[sky][2])}><Icon name={SKIES[sky][0]} size={16}/>{sky==='month'?'Theo tháng':sky==='clear'?'Quang':'Âm u'}</button>}{preview&&<button type="button" className="ed-btn" onClick={()=>{stop();onPreview(null)}} title="Về đúng giờ hiện tại">Lúc này</button>}<button type="button" className="ed-x" aria-label="Thu gọn thanh mặt trời" onClick={()=>{stop();onOpen(false)}}><Icon name="chevron" size={16}/></button></div>
 </section>
}
