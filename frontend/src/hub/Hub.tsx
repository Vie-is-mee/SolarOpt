import {useCallback,useEffect,useMemo,useRef,useState,type ReactNode} from 'react'
import type {Session} from '../Account'
import {Icon} from '../components/Icon'
import {PlanCenter,type PlanView} from '../components/PlanCenter'
import {placedAway} from '../defaults'
import {vnd} from '../format'
import {adoptGuestProjects,createProjectStore,duplicateProject,listProjects,onProjectsChange,removeProject,saveProject,syncProjects,type Project,type ProjectPatch,type ProjectStatus} from '../projectStore'
import type {Version} from '../studioTypes'
import {studioApi} from '../services/studioApi'
import Still from './Still'
import type {Route} from './Studio'

const STATUS:Record<ProjectStatus,string>={draft:'Đang vẽ',quoted:'Đã báo giá',signed:'Đã ký',installed:'Đã lắp',lost:'Không làm'}
const ORDER=Object.keys(STATUS) as ProjectStatus[]
const nf=new Intl.NumberFormat('vi-VN',{maximumFractionDigits:1}),n=(v:number)=>nf.format(v)
const ago=(t:number)=>{const s=Date.now()/1000-t;if(s<60)return 'vừa xong';if(s<3600)return `${Math.floor(s/60)} phút trước`;if(s<86400)return `${Math.floor(s/3600)} giờ trước`;if(s<7*86400)return `${Math.floor(s/86400)} ngày trước`;return new Date(t*1000).toLocaleDateString('vi-VN')}
const plain=(t:string)=>t.normalize('NFD').replace(/[\u0300-\u036f]/g,'').replace(/đ/gi,'d').toLowerCase()
const kwp=(p:Project)=>p.summary.kwp?`${n(p.summary.kwp)} kWp`:'—'
const million=(v:number)=>v>=1e9?`${n(v/1e9)} tỷ`:`${Math.round(v/1e6).toLocaleString('vi-VN')} triệu`
const VIEWS:Record<string,PlanView>={goi:'plans','luu-tru':'storage',nhom:'team','quan-tri':'admin'}
type Toast={text:string;undo?:()=>void}
type Usage={plan:string;plan_name:string;limits:{projects:number|null};used:{projects:number};is_admin:boolean;storage_due:number}

function Thumb({p}:{p:Project}){const c=p.draft?.config,[bad,setBad]=useState(false)
 return <span className="hb-thumb">{p.thumb&&!bad?<img src={p.thumb} alt="" loading="lazy" onError={()=>setBad(true)}/>:c&&placedAway(c)?<Still latitude={c.latitude} longitude={c.longitude}/>:<svg viewBox="0 0 160 100" aria-hidden="true"><path d="M38 40 98 20l26 44-62 20z"/>{[[38,40],[98,20],[124,64],[62,84]].map(([x,y])=><rect key={x} x={x-3} y={y-3} width="6" height="6"/>)}</svg>}</span>}

function RowMenu({p,act}:{p:Project;act:(what:string,p:Project)=>void}){const [open,setOpen]=useState(false),box=useRef<HTMLDivElement>(null)
 useEffect(()=>{if(!open)return;const off=(e:Event)=>{if(e instanceof KeyboardEvent?e.key==='Escape':!box.current?.contains(e.target as Node)){setOpen(false);if(e instanceof KeyboardEvent)box.current?.querySelector('button')?.focus()}};document.addEventListener('pointerdown',off);document.addEventListener('keydown',off);return()=>{document.removeEventListener('pointerdown',off);document.removeEventListener('keydown',off)}},[open])
 const item=(what:string,label:string,cls='')=><button type="button" role="menuitem" className={cls} onClick={()=>{setOpen(false);act(what,p)}}>{label}</button>
 return <div className="hb-more" ref={box}><button type="button" aria-label={`Thao tác với ${p.name}`} aria-expanded={open} onClick={()=>setOpen(v=>!v)}><Icon name="more" size={18}/></button>
  {open&&<div className="hb-menu" role="menu">{item('rename','Đổi tên')}{item('copy','Nhân bản')}<p>Tình trạng</p>{ORDER.map(s=><button key={s} type="button" role="menuitemradio" aria-checked={p.status===s} onClick={()=>{setOpen(false);act('status:'+s,p)}}><i className={'dot '+s}/>{STATUS[s]}{p.status===s&&<Icon name="check" size={14}/>}</button>)}<hr/>{item(p.archived?'unarchive':'archive',p.archived?'Đưa về danh sách':'Cất vào kho')}{item('delete','Xóa dự án','red')}</div>}</div>}

export default function Hub({session,route,onCreate,warm,children}:{session:Session;route:Route;onCreate:()=>void;warm:()=>void;children?:ReactNode}){
 const [narrow,setNarrow]=useState(()=>localStorage.getItem('solaropt-nav')==='1'),[drawer,setDrawer]=useState(false),[usage,setUsage]=useState<Usage|null>(null)
 const [list,setList]=useState<Project[]|null>(null),[failed,setFailed]=useState(''),[gone,setGone]=useState<string[]>([]),[toast,setToast]=useState<Toast|null>(null),timers=useRef(new Map<string,number>())
 const say=useCallback((t:Toast)=>setToast(t),[])
 useEffect(()=>{if(!toast)return;const id=setTimeout(()=>setToast(null),toast.undo?8000:4000);return()=>clearTimeout(id)},[toast])
 const load=useCallback(()=>{listProjects().then(l=>{setList(l);setFailed('')}).catch(e=>{setList(l=>l??[]);setFailed((e as Error).message)})},[])
 useEffect(()=>{load();void syncProjects().catch(()=>{});return onProjectsChange(load)},[load])
 useEffect(()=>{fetch((import.meta.env.VITE_API_BASE||'')+'/api/account/usage',{credentials:'include'}).then(r=>r.ok?r.json():null).then(setUsage).catch(()=>{})},[route.page])
 useEffect(()=>{const id=setTimeout(warm,1500);return()=>clearTimeout(id)},[warm])
 useEffect(()=>setDrawer(false),[route])
 useEffect(()=>{const key=(e:KeyboardEvent)=>{const typing=(e.target as HTMLElement).closest('input,textarea,select,dialog');if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==='k'){e.preventDefault();document.querySelector<HTMLInputElement>('.hb-find input')?.focus()}else if(!typing&&!e.ctrlKey&&!e.altKey&&!e.metaKey&&e.key.toLowerCase()==='n'){e.preventDefault();onCreate()}};window.addEventListener('keydown',key);return()=>window.removeEventListener('keydown',key)},[onCreate])
 const change=useCallback(async(p:Project,patch:ProjectPatch,text:string,back:ProjectPatch)=>{try{await saveProject(p.id,patch);say({text,undo:()=>void saveProject(p.id,back)})}catch(e){say({text:(e as Error).message})}},[say])
 const act=useCallback((what:string,p:Project)=>{
  if(what==='copy')void duplicateProject(p.id).then(()=>say({text:`Đã nhân bản “${p.name}”.`})).catch(e=>say({text:(e as Error).message}))
  else if(what==='archive')void change(p,{archived:true},`Đã cất “${p.name}” vào kho.`,{archived:false})
  else if(what==='unarchive')void change(p,{archived:false},`Đã đưa “${p.name}” về danh sách.`,{archived:true})
  else if(what.startsWith('status:')){const s=what.slice(7) as ProjectStatus;if(s!==p.status)void change(p,{status:s},`${p.name}: ${STATUS[s].toLowerCase()}.`,{status:p.status})}
  else if(what==='delete'){
   // Hidden at once, erased only when the undo has passed; closing the tab before that keeps the project.
   setGone(g=>[...g,p.id]);timers.current.set(p.id,window.setTimeout(()=>{timers.current.delete(p.id);removeProject(p.id).catch(e=>{setGone(g=>g.filter(i=>i!==p.id));say({text:'Chưa xóa được: '+(e as Error).message})})},8000))
   say({text:`Đã xóa “${p.name}”.`,undo:()=>{clearTimeout(timers.current.get(p.id));timers.current.delete(p.id);setGone(g=>g.filter(i=>i!==p.id))}})}
 },[change,say])
 const shown=useMemo(()=>(list??[]).filter(p=>!gone.includes(p.id)),[list,gone]),active=shown.filter(p=>!p.archived),stored=shown.filter(p=>p.archived)
 const page=route.page,view=VIEWS[page]
 const link=(to:string,icon:string,label:string,extra?:ReactNode)=><a href={'#/'+to} aria-current={page===to||to===''&&page==='moi'?'page':undefined} title={narrow?label:undefined}><Icon name={icon} size={17}/><span>{label}</span>{extra!=null&&<em>{extra}</em>}</a>
 return <div className={`hb${narrow?' narrow':''}${drawer?' drawer':''}`}>
  <nav className="hb-nav" aria-label="Studio">
   <a className="hb-brand" href="/"><img src="/solaropt-mark.svg" alt="" width={26} height={26}/><span>SolarOpt</span></a>
   <div className="hb-links"><p>Việc</p>{link('','roof','Dự án',active.length||null)}{link('lich-su','history','Lịch sử')}{link('kho','file','Kho',stored.length||null)}
    <p>Công ty</p>{link('nhom','building','Nhóm')}{link('goi','bolt','Gói và giá')}{session.email&&link('luu-tru','save','Lưu trữ',usage?.storage_due||null)}{usage?.is_admin&&link('quan-tri','shield','Quản trị')}</div>
   <div className="hb-me">{session.email?<><b title={session.email}>{session.email}</b><small>{usage?`${usage.plan_name}${usage.limits.projects!=null?` · ${usage.used.projects}/${usage.limits.projects} dự án`:''}`:' '}</small><button type="button" disabled={session.busy} onClick={session.logout}>Đăng xuất</button></>:<><b>Chưa đăng nhập</b><small>Dự án chỉ nằm trên máy này</small><button type="button" onClick={()=>session.login()}>Đăng nhập</button></>}</div>
   <button type="button" className="hb-edge" aria-expanded={!narrow} aria-label={narrow?'Mở rộng danh mục':'Thu gọn danh mục'} onClick={()=>setNarrow(v=>{localStorage.setItem('solaropt-nav',v?'0':'1');return !v})}><svg viewBox="0 0 10 10"><path d="M3.5 1.5 7 5 3.5 8.5"/></svg></button>
  </nav>
  <div className="hb-scrim" onClick={()=>setDrawer(false)}/>
  <main className="hb-sheet"><div className="hb-bar"><button type="button" aria-label="Mở danh mục" onClick={()=>setDrawer(true)}><Icon name="list" size={20}/></button><a href="/"><img src="/solaropt-mark.svg" alt="" width={24} height={24}/>SolarOpt</a></div>
   {session.error&&<p className="hb-warn" role="alert">{session.error}</p>}
   {children||(view?<div className="hb-page"><PlanCenter key={view} view={view} signedIn={!!session.email} onLogin={()=>session.login('register')}/></div>
    :page==='lich-su'?<History session={session} projects={shown}/>
    :<Projects key={page} archive={page==='kho'} all={page==='kho'?stored:active} loading={list===null} failed={failed} retry={load} session={session} act={act} say={say} onCreate={onCreate}/>)}
  </main>
  {toast&&<div className="hb-toast" role="status"><span>{toast.text}</span>{toast.undo&&<button type="button" onClick={()=>{toast.undo!();setToast(null)}}>Hoàn tác</button>}<button type="button" aria-label="Đóng" onClick={()=>setToast(null)}><Icon name="close" size={14}/></button></div>}
 </div>
}

const SORTS={recent:'Sửa gần đây',name:'Tên A–Z',power:'Công suất lớn',value:'Giá trị lớn'} as const
function Projects({archive,all,loading,failed,retry,session,act,say,onCreate}:{archive:boolean;all:Project[];loading:boolean;failed:string;retry:()=>void;session:Session;act:(what:string,p:Project)=>void;say:(t:Toast)=>void;onCreate:()=>void}){
 const [q,setQ]=useState(''),[only,setOnly]=useState<ProjectStatus|null>(null),[sort,setSort]=useState<keyof typeof SORTS>('recent'),[rows,setRows]=useState(()=>localStorage.getItem('solaropt-list')==='1'),[renaming,setRenaming]=useState<string|null>(null),[guests,setGuests]=useState(0)
 useEffect(()=>{if(!session.email)return;createProjectStore({identity:()=>'guest'}).listProjects().then(l=>setGuests(l.length)).catch(()=>{})},[session.email])
 const list=useMemo(()=>{const words=plain(q).split(/\s+/).filter(Boolean),l=all.filter(p=>(!only||p.status===only)&&words.every(w=>plain(p.name+' '+p.place).includes(w)))
  return l.sort(sort==='name'?(a,b)=>a.name.localeCompare(b.name,'vi'):sort==='power'?(a,b)=>(b.summary.kwp||0)-(a.summary.kwp||0):sort==='value'?(a,b)=>(b.summary.cost_vnd||0)-(a.summary.cost_vnd||0):(a,b)=>b.updated_at-a.updated_at)},[all,q,only,sort])
 const waiting=all.filter(p=>p.status==='quoted'),worth=waiting.reduce((t,p)=>t+(p.summary.cost_vnd||0),0),count=(s:ProjectStatus)=>all.filter(p=>p.status===s).length
 const plainView=!archive&&!q&&!only&&sort==='recent',latest=plainView&&all.length>2?list[0]:null,rest=latest?list.slice(1):list
 const doing=(what:string,p:Project)=>what==='rename'?setRenaming(p.id):act(what,p)
 const name=(p:Project)=>renaming===p.id?<input className="hb-rename" autoFocus defaultValue={p.name} maxLength={80} aria-label="Tên mới" onClick={e=>e.preventDefault()} onFocus={e=>e.target.select()} onKeyDown={e=>{if(e.key==='Enter')e.currentTarget.blur();if(e.key==='Escape'){e.currentTarget.value=p.name;e.currentTarget.blur()}}} onBlur={e=>{const v=e.target.value.trim();setRenaming(null);if(v&&v!==p.name)saveProject(p.id,{name:v}).then(()=>say({text:`Đã đổi tên thành “${v}”.`,undo:()=>void saveProject(p.id,{name:p.name})})).catch(x=>say({text:(x as Error).message}))}}/>:<b>{p.name}</b>
 const sync=(p:Project)=>p.sync==='conflict'?'Có hai bản khác nhau':p.sync_error?`Chưa lên máy chủ: ${p.sync_error}`:''
 if(loading)return <div className="hb-page" aria-busy="true"><h1>{archive?'Kho':'Dự án'}</h1><div className="hb-grid">{[0,1,2].map(i=><div key={i} className="hb-ghost"/>)}</div></div>
 return <div className="hb-page">
  <header className="hb-head"><div><h1>{archive?'Kho':'Dự án'}</h1><p className="hb-sub">{archive?'Dự án đã xong hoặc tạm gác. Vẫn mở và sửa được.':waiting.length?`${waiting.length} dự án chờ khách trả lời${worth?`, khoảng ${million(worth)} đồng tiền tấm pin`:''}.`:all.length?`${all.length} dự án${session.email?'':' trên máy này'}.`:'Mỗi căn nhà là một dự án, có bản vẽ và báo cáo riêng.'}</p></div>{!archive&&all.length>0&&<button type="button" className="hb-btn main" title="Phím N" onClick={onCreate}><Icon name="plus" size={16}/>Dự án mới</button>}</header>
  {failed&&<p className="hb-warn" role="alert">Chưa đọc được danh sách: {failed} <button type="button" onClick={retry}>Thử lại</button></p>}
  {guests>0&&!archive&&<p className="hb-note">Máy này có {guests} dự án làm lúc chưa đăng nhập. <button type="button" onClick={()=>void adoptGuestProjects().then(k=>{setGuests(0);say({text:`Đã đưa ${k} dự án vào tài khoản.`})}).catch(e=>say({text:(e as Error).message}))}>Đưa vào tài khoản này</button></p>}
  {all.length===0?<div className="hb-empty">{archive?<p>Kho đang trống. Cất một dự án từ nút ba chấm ở danh sách.</p>:<><svg viewBox="0 0 320 190" aria-hidden="true"><path d="M70 82 196 40l54 84-128 44z"/>{[[70,82],[196,40],[250,124],[122,168]].map(([x,y])=><rect key={x} x={x-5} y={y-5} width="10" height="10"/>)}</svg><h2>Bắt đầu từ một mái nhà</h2><p>Gõ địa chỉ, khoanh mái rồi xếp tấm. Bản vẽ tự lưu.</p><button type="button" className="hb-btn main" onClick={onCreate}>Tạo dự án đầu tiên</button></>}</div>:<>
  {latest&&<a className="hb-latest" href={'#/du-an/'+latest.id}><Thumb p={latest}/><span className="t"><small>Làm tiếp</small>{name(latest)}<span>{latest.place||'Chưa có địa chỉ'}</span><dl><div><dt>Tấm pin</dt><dd>{latest.summary.panels??'—'}</dd></div><div><dt>Công suất</dt><dd>{kwp(latest)}</dd></div><div><dt>Điện mỗi năm</dt><dd>{latest.summary.kwh_year?`${n(Math.round(latest.summary.kwh_year))} kWh`:'—'}</dd></div></dl><em>{latest.summary.step||'Mở bản vẽ'} · sửa {ago(latest.updated_at)}</em></span></a>}
  <div className="hb-tools"><label className="hb-find"><Icon name="search" size={16}/><input value={q} onChange={e=>setQ(e.target.value)} placeholder="Tìm tên hoặc địa chỉ" aria-label="Tìm dự án"/><kbd>Ctrl K</kbd></label>
   <div className="hb-seg" role="group" aria-label="Lọc theo tình trạng"><button type="button" aria-pressed={!only} onClick={()=>setOnly(null)}>Tất cả</button>{ORDER.filter(s=>count(s)||only===s).map(s=><button key={s} type="button" aria-pressed={only===s} onClick={()=>setOnly(s)}>{STATUS[s]} {count(s)}</button>)}</div><span/>
   <select aria-label="Xếp theo" value={sort} onChange={e=>setSort(e.target.value as keyof typeof SORTS)}>{Object.entries(SORTS).map(([k,v])=><option key={k} value={k}>{v}</option>)}</select>
   <div className="hb-seg icon"><button type="button" aria-label="Dạng ảnh" aria-pressed={!rows} onClick={()=>{setRows(false);localStorage.setItem('solaropt-list','0')}}><Icon name="grid" size={16}/></button><button type="button" aria-label="Dạng danh sách" aria-pressed={rows} onClick={()=>{setRows(true);localStorage.setItem('solaropt-list','1')}}><Icon name="list" size={16}/></button></div></div>
  {list.length===0?<p className="hb-none">Không có dự án nào khớp. <button type="button" onClick={()=>{setQ('');setOnly(null)}}>Bỏ lọc</button></p>
   :rows?<ul className="hb-rows">{(latest?list:rest).map(p=><li key={p.id}><a href={'#/du-an/'+p.id}><Thumb p={p}/><span className="t">{name(p)}<small>{sync(p)||p.place||'Chưa có địa chỉ'}</small></span><span className="s"><i className={'dot '+p.status}/>{STATUS[p.status]}</span><span>{kwp(p)}</span><span>{p.summary.cost_vnd?vnd(p.summary.cost_vnd):'—'}</span><small>{ago(p.updated_at)}</small></a><RowMenu p={p} act={doing}/></li>)}</ul>
   :<ul className="hb-grid">{rest.map(p=><li key={p.id}><a href={'#/du-an/'+p.id}><Thumb p={p}/>{name(p)}<small>{sync(p)||p.place||p.summary.step||'Chưa có địa chỉ'}</small><span className="m"><span><i className={'dot '+p.status}/>{STATUS[p.status]}</span><span>{kwp(p)}</span><span>{ago(p.updated_at)}</span></span></a><RowMenu p={p} act={doing}/></li>)}</ul>}
  </>}
 </div>
}

const LABEL:Record<string,string>={approved:'Kỹ sư duyệt',repair:'Cập nhật, giữ tấm cũ'}
/** What happened, day by day: every layout the server computed or an engineer approved. */
function History({session,projects}:{session:Session;projects:Project[]}){
 const [versions,setVersions]=useState<Version[]|null>(null),[error,setError]=useState('')
 const load=useCallback(()=>{setError('');studioApi.history().then(setVersions).catch(e=>setError((e as Error).message))},[])
 useEffect(()=>{if(session.email)load()},[session.email,load])
 const days=useMemo(()=>{const m=new Map<string,Version[]>();for(const v of versions??[]){const d=new Date(v.created_at.replace(' ','T')+'Z'),k=d.toLocaleDateString('vi-VN',{weekday:'long',day:'numeric',month:'long',year:'numeric'});m.set(k,[...(m.get(k)??[]),v])}return [...m]},[versions])
 const find=(v:Version)=>projects.find(p=>p.name===v.payload.config.project_name)
 return <div className="hb-page"><header className="hb-head"><div><h1>Lịch sử</h1><p className="hb-sub">50 lần xếp tấm và duyệt gần nhất. Mở dự án để khôi phục một phiên bản.</p></div></header>
  {!session.email?<div className="hb-empty"><h2>Đăng nhập để có lịch sử</h2><p>Mỗi lần xếp tấm hoặc duyệt sẽ được giữ lại trên máy chủ, mở được từ máy khác.</p><button type="button" className="hb-btn main" onClick={()=>session.login()}>Đăng nhập</button></div>
  :error?<p className="hb-warn" role="alert">{error} <button type="button" onClick={load}>Thử lại</button></p>:!versions?<p className="hb-sub" role="status">Đang tải…</p>:!versions.length?<div className="hb-empty"><h2>Chưa có phiên bản nào</h2><p>Xếp tấm pin trong một dự án, bản đầu tiên sẽ hiện ở đây.</p></div>
  :<div className="hb-days">{days.map(([day,vs])=><section key={day}><h2>{day}</h2><ol>{vs.map(v=>{const p=find(v),m=v.payload.design?.metrics,body=<><time>{new Date(v.created_at.replace(' ','T')+'Z').toLocaleTimeString('vi-VN',{hour:'2-digit',minute:'2-digit'})}</time><i className={v.version_label==='approved'?'ok':''}/><span><b>{LABEL[v.version_label]||'Xếp tấm'} · {v.payload.config.project_name}</b><small>{v.reason}</small></span><em>{m?`${m.panel_count} tấm · ${n(m.peak_power_kwp)} kWp`:''}</em></>;return <li key={v.id}>{p?<a href={'#/du-an/'+p.id}>{body}</a>:<div title="Dự án này không còn trong danh sách">{body}</div>}</li>})}</ol></section>)}</div>}</div>
}
