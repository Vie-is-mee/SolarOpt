// The sun as it stands now at the site (Việt Nam runs on UTC+7 all year, whatever clock the computer shows).
import type {Config,Design,Point,Scene} from '../studioTypes'
import {solarPosition} from '../solarPosition'
import {panelCorners} from '../layoutMeasurements'

export type Clock={date:string;hour:number}
export function localClock(now:Date,tz=7):Clock{const t=new Date(now.getTime()+tz*3600_000)
 return {date:t.toISOString().slice(0,10),hour:t.getUTCHours()+t.getUTCMinutes()/60}}
/** Darkness over the whole earth at an instant, as a Web-Mercator picture (transparent by day, soft through twilight). */
export function nightCanvas(canvas:HTMLCanvasElement,when:Date){const W=canvas.width=360,H=canvas.height=360,g=canvas.getContext('2d')!,image=g.createImageData(W,H),D=Math.PI/180
 const c=localClock(when,0),noon=solarPosition(0,0,c.date,c.hour,0),decl=noon.decl*D
 // At latitude 0, longitude 0 the hour angle follows from altitude and side of the sky.
 const ha=Math.acos(Math.max(-1,Math.min(1,Math.sin(noon.alt*D)/Math.cos(decl))))*(noon.az<180?-1:1)
 for(let y=0;y<H;y++){const lat=Math.atan(Math.sinh(Math.PI*(1-2*(y+.5)/H))),a=Math.sin(lat)*Math.sin(decl),b=Math.cos(lat)*Math.cos(decl)
  for(let x=0;x<W;x++){const alt=a+b*Math.cos(ha+((x+.5)/W*360-180)*D),t=Math.max(0,Math.min(1,(.08-alt)/.34)),o=(y*W+x)*4;image.data[o]=5;image.data[o+1]=12;image.data[o+2]=30;image.data[o+3]=255*t*t*(3-2*t)}}
 g.putImageData(image,0,0)}
/** Six-minute steps: the sun moves 1,5° at most, and the server is not asked again every minute. */
export const steady=(c:Clock):Clock=>({date:c.date,hour:Math.min(23.9,Math.round(c.hour*10)/10)})
export const hourText=(h:number)=>{const m=Math.round(h*60);return `${String(Math.floor(m/60)%24).padStart(2,'0')}:${String(m%60).padStart(2,'0')}`}
/** Sunrise and sunset to the minute (upper limb, standard refraction). */
export function daylight(lat:number,lon:number,date:string){let rise:number|null=null,set:number|null=null,prev=solarPosition(lat,lon,date,3).alt
 for(let m=181;m<=1260;m++){const alt=solarPosition(lat,lon,date,m/60).alt;if(prev<=-.833&&alt>-.833)rise??=m/60;if(prev>-.833&&alt<=-.833)set=m/60;prev=alt}
 return {rise,set}}
/** Representative days for looking at shade in other seasons. */
export const seasonDays=(year:number):[string,string][]=>[['Hôm nay',''],['Xuân phân',`${year}-03-20`],['Hạ chí',`${year}-06-21`],['Thu phân',`${year}-09-23`],['Đông chí',`${year}-12-22`]]

const inRing=(ring:number[][],p:Point)=>{let c=false;for(let i=0,j=ring.length-1;i<ring.length;j=i++){const [xi,yi]=ring[i],[xj,yj]=ring[j];if((yi>p.y)!==(yj>p.y)&&p.x<(xj-xi)*(p.y-yi)/(yj-yi)+xi)c=!c}return c}
/** Under a shadow a clear sky still gives about a fifth of the light (diffuse part). */
const DIFFUSE=.2
/** Clear-sky AC power of the layout at the scene's sun position, with the shadows on each panel sampled at nine points. */
export function powerNow(design:Design|null,scene:Scene|null,config:Config,panelW:number){
 if(!design?.panels.length||!scene||scene.sun.altitude_deg<=0)return null
 const regions=scene.shadows.flatMap(s=>s.regions||s.polygons.map(p=>({boundary:p,openings:[] as number[][][]}))),faces=new Map((scene.faces||[]).map(f=>[f.id,f]))
 let kw=0,shaded=0
 for(const p of design.panels){const [a,b,,d]=panelCorners(p);let hit=0
  for(const u of [.17,.5,.83])for(const v of [.17,.5,.83]){const q={x:a.x+(b.x-a.x)*u+(d.x-a.x)*v,y:a.y+(b.y-a.y)*u+(d.y-a.y)*v};if(regions.some(r=>inRing(r.boundary,q)&&!r.openings.some(o=>inRing(o,q))))hit++}
  const part=hit/9,sun=(p.face_id?faces.get(p.face_id)?.irradiance_w_m2:undefined)??scene.plane_irradiance_w_m2
  shaded+=part;kw+=panelW/1000*sun/1000*(1-part*(1-DIFFUSE))*config.performance_ratio}
 const peak=design.panels.length*panelW/1000
 return {kw,pctOfPeak:kw/peak*100,shadedPct:shaded/design.panels.length*100}}
