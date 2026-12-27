// How the scene is lit at a moment: colour and strength of the sun and the sky, and the tone of the satellite picture
// under it. Only for looking; energy figures come from the calculation server.
import type {Config} from '../studioTypes'

type WeatherYear=NonNullable<Config['weather']>

const D=Math.PI/180,clamp=(v:number,a=0,b=1)=>Math.max(a,Math.min(b,v)),mix=(a:number,b:number,t:number)=>a+(b-a)*t
const smooth=(a:number,b:number,v:number)=>{const t=clamp((v-a)/(b-a));return t*t*(3-2*t)}
type RGB=[number,number,number]
const blend=(a:RGB,b:RGB,t:number):RGB=>[mix(a[0],b[0],t),mix(a[1],b[1],t),mix(a[2],b[2],t)]
/** Sunlight reddens as it crosses more air: [altitude°, colour 0..1]. */
const SUN:[number,RGB][]=[[0,[1,.5,.22]],[4,[1,.64,.36]],[10,[1,.78,.55]],[20,[1,.89,.74]],[40,[1,.955,.88]],[90,[1,.975,.93]]]
function sunColour(alt:number):RGB{for(let i=1;i<SUN.length;i++)if(alt<=SUN[i][0]){const [a,ca]=SUN[i-1],[b,cb]=SUN[i];return blend(ca,cb,clamp((alt-a)/(b-a)))}return SUN[SUN.length-1][1]}
/** Direct beam that reaches the ground under a clear sky, 1 = sun overhead (Meinel). */
export function beam(alt:number){if(alt<=0)return 0;const air=1/(Math.sin(alt*D)+.50572*(alt+6.07995)**-1.6364);return .7**(air**.678)/.7}

export type SkyMode='clear'|'month'|'grey'
/** Share of the clear-sky beam left at this month and hour, from the project's own typical-year weather. */
export function clearness(mode:SkyMode,weather:WeatherYear|null|undefined,month:number,hour:number,alt:number){
 if(mode==='clear')return 1
 if(mode==='grey')return .06
 if(!weather||alt<4)return 1
 const row=(month-1)*24,h=clamp(hour-.5,0,23),i=Math.floor(h),dni=mix(weather.dni[row+i],weather.dni[row+Math.min(23,i+1)],h-i)
 return clamp(dni/(900*beam(alt)),.06,1)}

export type SkyLight={sun:RGB;sunPower:number;top:RGB;bottom:RGB;skyPower:number;shine:number;exposure:number;shadow:number
 /** The satellite layer under the model, and a thin wash of light over it. */
 map:{max:number;saturation:number;contrast:number;wash:string;washOpacity:number}}
const css=(c:RGB,k=255)=>`rgb(${c.map(v=>Math.round(clamp(v)*k)).join(',')})`
/** Even light for working when no moment is being looked at. */
export const WORK_LIGHT:SkyLight={sun:[1,.945,.84],sunPower:3,top:[.9,.945,1],bottom:[.55,.61,.45],skyPower:.5,shine:.55,exposure:1.05,shadow:.42,map:{max:1,saturation:0,contrast:0,wash:'rgb(0,0,0)',washOpacity:0}}

export function skyLight(alt:number,clear=1):SkyLight{
 const day=smooth(-7,6,alt),high=clamp(Math.sin(Math.max(0,alt)*D)),direct=beam(alt)*clear,cloud=(1-clear)*day,low=1-smooth(6,24,alt)
 if(alt<=-7)return {sun:[.62,.72,1],sunPower:.32,top:[.3,.38,.6],bottom:[.12,.14,.18],skyPower:.3,shine:.08,exposure:.95,shadow:.2,map:{max:.3,saturation:-.45,contrast:0,wash:'rgb(16,26,58)',washOpacity:.34}}
 const blue:RGB=[.72,.84,1],grey:RGB=[.86,.89,.93],dusk:RGB=[1,.8,.66]
 const top=blend(blend(blue,dusk,low*.9*(1-cloud)),grey,cloud*.85)
 const ambient=mix(.14,mix(.34,.62,Math.sqrt(high)),day)+cloud*.55*Math.sqrt(high)
 return {sun:sunColour(alt),sunPower:alt>0?3.7*direct+.02:.25*day,top,bottom:blend([.5,.52,.42],[.32,.32,.36],low),skyPower:ambient,shine:mix(.08,.62,day*Math.sqrt(.12+.88*high))*mix(1,.85,cloud),
  // The eye adapts to a dim morning, though not all the way.
  exposure:mix(1.02,1.42,low*day)*mix(1,1.12,cloud),
  shadow:clamp(.62*direct/(direct+.3*(.35+high)+.5*cloud),.05,.6),
  map:{max:mix(.3,1,clamp(.2+.5*Math.sqrt(high)+.5*direct**.7))*mix(1,.86,cloud),saturation:-.3*cloud-.4*(1-day),contrast:-.08*cloud,
   wash:css(alt>0?blend(sunColour(alt),[.62,.68,.78],cloud):[.1,.14,.3]),washOpacity:alt>0?.085*low*(1-.6*cloud)+.04*cloud:mix(.34,.2,day)}}}
