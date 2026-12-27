import {lazy,Suspense,useCallback,useEffect,useState} from 'react'
import Account,{type Session} from '../Account'
import {PlanCenter} from '../components/PlanCenter'
import {createProject,flushProjects,importOldDraft,openProject,saveProject,type Project} from '../projectStore'
import Hub from './Hub'
import NewProject,{type FirstStep} from './NewProject'
import './hub.css'

// What the new project should begin with; kept out of the address so a reload does not do it twice.
const firstSteps=new Map<string,FirstStep>()
const loadEditor=()=>import('./Editor'),Editor=lazy(loadEditor)
export const go=(path:string)=>{window.location.hash='#/'+path}
export type Route={page:string;id:string;query:URLSearchParams}
function readRoute():Route{const [path,query='']=window.location.hash.replace(/^#\/?/,'').split('?'),[page='',id='']=path.split('/');return {page,id:decodeURIComponent(id),query:new URLSearchParams(query)}}

export default function Studio(){return <Account>{session=><Rooms key={session.identity} session={session}/>}</Account>}

function Rooms({session}:{session:Session}){
 const [route,setRoute]=useState(readRoute),[ready,setReady]=useState(false)
 useEffect(()=>{const on=()=>{setRoute(readRoute());window.scrollTo(0,0)};window.addEventListener('hashchange',on);return()=>window.removeEventListener('hashchange',on)},[])
 // The single draft of older versions becomes the first project, once.
 useEffect(()=>{let on=true;importOldDraft().catch(()=>null).finally(()=>{if(on)setReady(true)});return()=>{on=false}},[])
 if(!ready)return <p className="hb-wait" role="status">Đang mở danh sách dự án…</p>
 if(route.page==='du-an'&&route.id)return <Desk key={route.id} id={route.id} session={session}/>
 return <Hub session={session} route={route} onCreate={()=>go('moi')} warm={()=>void loadEditor()}>{route.page==='moi'&&<NewProject place={route.query.get('noi')||''} onStart={async s=>{const p=await createProject({name:s.name,place:s.place,draft:s.draft});if(s.first)firstSteps.set(p.id,s.first);go(`du-an/${p.id}`)}}/>}</Hub>
}

/** One project on the drawing table. */
function Desk({id,session}:{id:string;session:Session}){
 const [project,setProject]=useState<Project|null|undefined>(undefined),[error,setError]=useState(''),[start]=useState(()=>firstSteps.get(id))
 useEffect(()=>{firstSteps.delete(id);let on=true;openProject(id).then(p=>{if(on)setProject(p)}).catch(e=>{if(on){setError((e as Error).message);setProject(null)}});return()=>{on=false}},[id])
 const save=useCallback((patch:Parameters<typeof saveProject>[1])=>saveProject(id,patch),[id])
 const leave=useCallback(()=>{void flushProjects().catch(()=>{});go('')},[])
 if(project===undefined)return <p className="hb-wait" role="status">Đang mở dự án…</p>
 if(!project)return <div className="hb-lost"><h1>Không mở được dự án này</h1><p>{error||'Dự án đã bị xóa, hoặc thuộc một tài khoản khác. Kiểm tra bạn đang đăng nhập đúng tài khoản.'}</p><button type="button" className="hb-btn main" onClick={()=>go('')}>Về danh sách dự án</button>{!session.email&&<button type="button" className="hb-btn" onClick={()=>session.login()}>Đăng nhập</button>}</div>
 return <Suspense fallback={<p className="hb-wait" role="status">Đang mở bản vẽ…</p>}>
  <Editor start={start} project={project} onSave={save} onExit={leave} account={<><PlanCenter signedIn={!!session.email} onLogin={()=>session.login('register')}/>
   {session.email?<button type="button" className="ed-who" title={session.email} onClick={leave}>{session.email[0].toUpperCase()}</button>:<button type="button" className="ed-btn" title="Đăng nhập để mở dự án từ máy khác" onClick={()=>session.login()}>Đăng nhập</button>}</>}/></Suspense>
}
