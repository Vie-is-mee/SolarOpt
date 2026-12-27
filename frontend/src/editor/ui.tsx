import {useEffect,useRef,useState} from 'react'
import {Icon} from '../components/Icon'

export function Field({label,value,onChange,unit,min,max,step=0.1,help,live=false}:{label:string;value:number;onChange:(n:number)=>void;unit?:string;min?:number;max?:number;step?:number;help?:string;live?:boolean}){
 const emitted=useRef<number|null>(null)
 const [text,setText]=useState(String(value));useEffect(()=>{if(emitted.current!==value)setText(String(value))},[value])
 function edit(next:string){setText(next);const n=Number(next);if(live&&next.trim()&&Number.isFinite(n)&&(min===undefined||n>=min)&&(max===undefined||n<=max)&&n!==value){emitted.current=n;onChange(n)}}
 function commit(){const n=Number(text);if(text.trim()&&Number.isFinite(n)&&(min===undefined||n>=min)&&(max===undefined||n<=max)){if(n!==value)onChange(n)}else setText(String(value))}
 return <label className="field"><span>{label}</span><div className="input-wrap"><input aria-label={label} type="number" value={text} min={min} max={max} step={step} onChange={e=>edit(e.target.value)} onBlur={()=>{commit();emitted.current=null}} onKeyDown={e=>{if(e.key==='Enter'){commit();e.currentTarget.blur()}}}/>{unit&&<small>{unit}</small>}</div>{help&&<em>{help}</em>}</label>
}
export function Badge({children,tone='green'}:{children:React.ReactNode;tone?:string}){return <span className={`badge ${tone}`}>{children}</span>}
export function Card({title,sub,icon,children,action}:{title:string;sub?:string;icon?:string;children:React.ReactNode;action?:React.ReactNode}){return <section className="card"><div className="card-heading"><div className="card-title">{icon&&<span className="card-icon"><Icon name={icon} size={18}/></span>}<div><h3>{title}</h3>{sub&&<p>{sub}</p>}</div></div>{action}</div>{children}</section>}
