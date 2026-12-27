// Sunlight painted on the roof, one picture shared by the flat drawing and the 3D model.
// "Now" comes from the live scene (exact shadow outlines); "year" from the server's yearly map.
import type {Config,Point,Scene} from '../studioTypes'

export type SunMode='now'|'year'
export type SunMap={x0:number;y0:number;cell_m:number;rows:number;cols:number;low_kwh_m2:number;high_kwh_m2:number;mean_kwh_m2:number;levels:number;values:string}
export type SunPaint={canvas:HTMLCanvasElement;url:string;low:number;high:number;unit:string;valueAt:(p:Point)=>number|null}
type Size=Pick<Config,'roof_width_m'|'roof_height_m'>

/** Night blue through leaf green to midday sun; lightness only rises, so it still reads in grey or with colour blindness. */
const STOPS=[[20,38,66],[28,86,104],[84,140,92],[224,168,44],[255,238,168]]
export function sunColour(t:number):[number,number,number]{const x=Math.max(0,Math.min(1,t))*(STOPS.length-1),i=Math.min(STOPS.length-2,Math.floor(x)),k=x-i
 return STOPS[i].map((v,j)=>Math.round(v+(STOPS[i+1][j]-v)*k)) as [number,number,number]}
export const sunGradient=`linear-gradient(90deg,${STOPS.map(c=>`rgb(${c.join(',')})`).join(',')})`
const css=(t:number)=>`rgb(${sunColour(t).join(',')})`

const inRing=(ring:number[][],p:Point)=>{let c=false;for(let i=0,j=ring.length-1;i<ring.length;j=i++){const [xi,yi]=ring[i],[xj,yj]=ring[j];if((yi>p.y)!==(yj>p.y)&&p.x<(xj-xi)*(p.y-yi)/(yj-yi)+xi)c=!c}return c}
type Region={boundary:number[][];openings:number[][][]}
const inRegion=(r:Region,p:Point)=>inRing(r.boundary,p)&&!r.openings.some(h=>inRing(h,p))
const regionsOf=(v:{regions?:Region[];polygons:number[][][]}):Region[]=>v.regions||v.polygons.map(boundary=>({boundary,openings:[]}))

/** Live light: every roof plane at its own strength, only sky light inside the shadows. Fixed 0–1.100 W/m² scale, so
 * morning, noon and evening can be compared by eye. */
export function paintNow(scene:Scene|null,size:Size):SunPaint|null{
 if(!scene?.faces?.length||scene.sun.altitude_deg<=0)return null
 const W=size.roof_width_m,H=size.roof_height_m,k=Math.min(48,1200/Math.max(W,H)),high=1100
 const canvas=document.createElement('canvas');canvas.width=Math.max(2,Math.round(W*k));canvas.height=Math.max(2,Math.round(H*k));const g=canvas.getContext('2d')!
 const trace=(r:Region)=>{for(const ring of [r.boundary,...r.openings]){ring.forEach(([x,y],i)=>i?g.lineTo(x*k,(H-y)*k):g.moveTo(x*k,(H-y)*k));g.closePath()}}
 const shadows=scene.shadows.flatMap(regionsOf),faces=scene.faces.map(f=>({regions:regionsOf(f as never),sun:f.irradiance_w_m2??scene.plane_irradiance_w_m2,sky:(f as {diffuse_w_m2?:number}).diffuse_w_m2??(f.irradiance_w_m2??0)*.2}))
 for(const f of faces){g.save();g.beginPath();f.regions.forEach(trace)
  g.fillStyle=g.strokeStyle=css(f.sun/high);g.fill('evenodd');g.lineWidth=2;g.stroke();g.clip('evenodd')
  g.fillStyle=css(f.sky/high);for(const s of shadows){g.beginPath();trace(s);g.fill('evenodd')}
  g.restore()}
 return {canvas,url:canvas.toDataURL(),low:0,high,unit:'W/m²',valueAt:p=>{const f=faces.find(v=>v.regions.some(r=>inRegion(r,p)));return f?shadows.some(r=>inRegion(r,p))?f.sky:f.sun:null}}
}

/** Sunlight over the whole year, scaled between the darkest and the brightest spot of this roof. */
export function paintYear(map:SunMap|null,size:Size):SunPaint|null{
 if(!map||!map.rows||!map.cols)return null
 const raw=atob(map.values),W=size.roof_width_m,H=size.roof_height_m,step=(map.high_kwh_m2-map.low_kwh_m2)/map.levels
 // An evenly lit roof must not be stretched into strong colours: the scale always spans at least a fifth of the best spot.
 const high=map.high_kwh_m2,low=Math.min(map.low_kwh_m2,high*.8),at=(r:number,c:number)=>raw.charCodeAt(r*map.cols+c)
 const small=document.createElement('canvas');small.width=map.cols;small.height=map.rows
 const s=small.getContext('2d')!,image=s.createImageData(map.cols,map.rows)
 for(let r=0;r<map.rows;r++)for(let c=0;c<map.cols;c++){let v=at(r,c)
  // Cells just outside take a neighbour's value, so the edge stays clean once the picture is smoothed.
  if(v>map.levels){v=-1;for(const [i,j] of [[0,1],[0,-1],[1,0],[-1,0],[1,1],[1,-1],[-1,1],[-1,-1]]){const y=r+i,x=c+j;if(y>=0&&x>=0&&y<map.rows&&x<map.cols&&at(y,x)<=map.levels){v=at(y,x);break}}}
  const o=((map.rows-1-r)*map.cols+c)*4;if(v<0)continue
  const [R,G,B]=sunColour((map.low_kwh_m2+v*step-low)/(high-low||1));image.data[o]=R;image.data[o+1]=G;image.data[o+2]=B;image.data[o+3]=255}
 s.putImageData(image,0,0)
 const k=Math.min(48,1200/Math.max(W,H)),canvas=document.createElement('canvas');canvas.width=Math.max(2,Math.round(W*k));canvas.height=Math.max(2,Math.round(H*k))
 const g=canvas.getContext('2d')!;g.imageSmoothingQuality='high'
 g.drawImage(small,map.x0*k,(H-map.y0-map.rows*map.cell_m)*k,map.cols*map.cell_m*k,map.rows*map.cell_m*k)
 return {canvas,url:canvas.toDataURL(),low,high,unit:'kWh/m²/năm',valueAt:p=>{const c=Math.floor((p.x-map.x0)/map.cell_m),r=Math.floor((p.y-map.y0)/map.cell_m);if(r<0||c<0||r>=map.rows||c>=map.cols)return null;const v=at(r,c);return v>map.levels?null:map.low_kwh_m2+v*step}}
}
