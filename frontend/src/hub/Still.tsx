import {useMemo} from 'react'
import {FALLBACK_MAP} from '../editor/mapImagery'

const TILES=FALLBACK_MAP.layers[0].tiles,D=Math.PI/180
/** A still of the satellite layer around one place, for pages that do not need the whole map. */
export default function Still({latitude,longitude,side=60,ratio=.625,label=''}:{latitude:number;longitude:number;side?:number;ratio?:number;label?:string}){
 const {tiles,box}=useMemo(()=>{
  const z=side>75?18:19,world=2**z,x=(longitude+180)/360*world,y=(1-Math.asinh(Math.tan(latitude*D))/Math.PI)/2*world
  const w=side/(40075016.7*Math.cos(latitude*D)/world),h=w*ratio,x0=x-w/2,y0=y-h/2,tiles:{x:number;y:number;url:string}[]=[]
  for(let ty=Math.floor(y0);ty<y0+h;ty++)for(let tx=Math.floor(x0);tx<x0+w;tx++)tiles.push({x:(tx-x0)*256,y:(ty-y0)*256,url:TILES.replace('{z}',String(z)).replace('{x}',String(tx)).replace('{y}',String(ty))})
  return {tiles,box:`0 0 ${w*256} ${h*256}`}},[latitude,longitude,side,ratio])
 return <svg className="still" viewBox={box} preserveAspectRatio="xMidYMid slice" role={label?'img':undefined} aria-label={label||undefined} aria-hidden={label?undefined:true}>{tiles.map(t=><image key={t.url} href={t.url} x={t.x} y={t.y} width="256.6" height="256.6"/>)}</svg>
}
