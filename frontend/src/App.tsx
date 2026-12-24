import {accountIdentity,draftKey} from './draftOwner'
import {lazy,Suspense,useEffect,useMemo,useRef,useState,type ReactNode} from 'react'
import {calculateEconomics,defaultEconomics,type Economics} from './economics'
// Older projects saved an itemised estimate with every line empty: that is no estimate at all, so start them on the market reference.
const migrateEconomics=(e?:Economics|null):Economics=>!e?defaultEconomics():(e.cost_mode??'itemized')==='itemized'&&e.costs.every(c=>c.amount==null)?{...e,cost_mode:'per_kwp'}:e
import {AssistantDrawer} from './components/AssistantDrawer'
import type {AssistantAction,ChatMessage} from './assistantTypes'
import {EconomicsPanel} from './components/EconomicsPanel'
import {InstallationGuide,type Datum} from './components/InstallationGuide'
import {ProjectReport} from './components/ProjectReport'
import {StressPreview} from './components/StressPreview'
import {EvidencePanel} from './components/EvidencePanel'
import {parseArchive,inputFingerprint,MAX_ARCHIVE_BYTES,type ProjectArchive} from './projectArchive'
import {readEvidence,writeEvidence} from './services/evidenceStore'
import {Icon} from './components/Icon'
import {ImageTracer,type TraceApplication} from './components/ImageTracer'
import {DataSources} from './components/DataSources'
import {ShadowInspector} from './components/ShadowInspector'
import {StressResults} from './components/StressResults'
import {RobustAuditPanel} from './components/RobustAuditPanel'
import {isAuditCurrent,robustAuditKey} from './robustAudit'
import {LayoutComparison} from './components/LayoutComparison'
import {DesignOptions,OBJECTIVES} from './components/DesignOptions'
import {AdvisorPanel,type AdvisorState} from './components/AdvisorPanel'
import {DemoGuide,DEMO_IMAGE,DEMO_NOTE,DEMO_SIZE,type DemoStep} from './components/DemoGuide'
import {emptyCustomer,type ApplyPlan,type Proposal,type Scenario} from './advisorTypes'
import {GeometryInspector} from './components/GeometryInspector'
import {MAX_ROOF_SIDE_M} from './imageCalibration'
import {PanelPicker} from './components/PanelPicker'
import {SizingAdvisor} from './components/SizingAdvisor'
import {RoofShapePicker} from './components/RoofShapePicker'
import {MountingPicker} from './components/MountingPicker'
import {draftsFromVision,mergeReading,reviewQueue,touchedPatch,withKind} from './aiPlacement'
import {insideRing,pasteObjects,ringArea,setEdgeLength} from './roofEdit'
import {panelLabel} from './layoutMeasurements'
import {nearestProfile} from './loadProfiles'
import {MoneyInput} from './components/MoneyInput'
import {vnd} from './format'
import {PRESETS,fromPreset,type AssetKind,type Preset} from './assets'
import {polygonObstacle,footprint,outerRoof} from './editorGeometry'
import {RoofCanvas} from './components/RoofCanvas'
import {studioApi as api} from './services/studioApi'
import {ElectricalPanel} from './components/ElectricalPanel'
import {YieldSource,mainPlane} from './components/YieldSource'
import {defaultLosses,performanceRatio} from './yieldLosses'
import {HandoverSummary} from './components/HandoverSummary'
import {SiteReview} from './components/SiteReview'
import {SunPathChart} from './components/SunPathChart'
import {directionName,rotateHouse} from './orientation'
import {Badge,Card,Field} from './editor/ui'
import {LayersMenu,Menu,MenuItem,SearchBox,Sheet,SunLegend,SunStrip,ViewControls,type Found} from './editor/Chrome'
import {HOUSE_ZOOM,MapStage,TILT_3D,tilt,useMapMoves,type BaseLayer,type GeoMap,type Grab} from './editor/MapStage'
import {StageEditor} from './editor/StageEditor'
import {DEFAULT_LAYERS,TOOL_HINTS,type Layers,type Tool} from './editor/tools'
import {FALLBACK_MAP,captureGround,dataUrlToFile,imageryInfo,mapApi,type Building,type ImageryInfo,type MapConfig} from './editor/mapImagery'
import {gapTo,housesInPicture,lngLatToPct,nearest,pctToLngLat,pictureSide,readFaces,readHouses,readObjects,readTrees,squareFrame,toPct,type Reading} from './editor/readPlace'
import {carryConfig,carryObstacles,carryPanels,centreOf,frameFromRing,frameToLngLat,lngLatToFrame,metresPerDegree,outsideFrame,ringContains,sameFrame,toEN,type FrameRef,type LngLat} from './editor/geo'
import {localClock,powerNow,steady,type Clock} from './editor/liveSun'
import {paintNow,paintYear,type SunMap,type SunMode} from './editor/sunPaint'
import {ghostSlots,type Slot} from './editor/panelGrid'
import type {SiteReview as SiteReviewResult,SiteSurvey} from './siteSurvey'
import {defaultElectricalSettings,type Electrical} from './electricalTypes'
import type {Config,Obstacle,Panel,Scene,Design,Verification,Stress,RobustAuditResult,Repair,Vision,Health,Version,Objective,Point,ProjectEvidence,CalibrationRecord} from './studioTypes'

const Stage3D=lazy(()=>import('./editor/Stage3D'))
/** The whole earth, turned to Việt Nam, sized to the window. */
const GLOBE=()=>({centre:[106.2,15.5] as LngLat,zoom:Math.log2(.53*Math.min(window.innerWidth,window.innerHeight-94)*2*Math.PI*.964/512)})
const placed0=(c:Config)=>Math.abs(c.latitude-DEFAULT_CONFIG.latitude)>1e-6||Math.abs(c.longitude-DEFAULT_CONFIG.longitude)>1e-6
const isTreeKind=(o:Obstacle)=>!!o.kind?.startsWith('tree'),centreOfRing=(ring:LngLat[]):LngLat=>[(Math.min(...ring.map(p=>p[0]))+Math.max(...ring.map(p=>p[0])))/2,(Math.min(...ring.map(p=>p[1]))+Math.max(...ring.map(p=>p[1])))/2]
const DEFAULT_CONFIG:Config={irradiance_reference_tilt_deg:0,irradiance_reference_azimuth_deg:180,project_name:'Dự án mới',dimensions_source:'assumed',dimensions_verified:false,calibration_reference_m:null,latitude:10.7769,longitude:106.7009,roof_width_m:12,roof_height_m:9,roof_azimuth_deg:180,roof_tilt_deg:0,north_rotation_deg:0,roof_elevation_m:6,roof_polygon:[],roof_faces:[],roof_openings:[],geometry_confirmed:false,setback_m:.35,panel_gap_m:.08,obstacle_clearance_m:.25,annual_irradiance_kwh_m2:1581,performance_ratio:.82,budget_vnd:120_000_000}
const DEFAULT_PANEL:Panel={manufacturer:'LONGi',model:'Hi-MO 6 · 580 W',width_m:1.134,height_m:2.278,power_w:580,price_vnd:2_650_000,voc_v:52.21,vmp_v:44.06,imp_a:13.17}
const SAMPLE_OBS:Obstacle[]=[{id:'tank',kind:'tank',label:'Bồn nước',x:8.6,y:8.2,width_m:1.6,depth_m:1.4,height_m:1.2,scope:'roof',source:'demo',confidence:1,confirmed:false},{id:'stair',kind:'stair',label:'Tum thang',x:1,y:8.6,width_m:2.5,depth_m:2,height_m:2.7,scope:'roof',source:'demo',confidence:1,confirmed:false}]
/** A community centre in Hồ Chí Minh City (outline from OpenStreetMap). */
const SAMPLE_RING:LngLat[]=[[106.6973692,10.7777426],[106.697438,10.7776804],[106.6973407,10.7775766],[106.6972743,10.7776367]]
const SHEETS={advisor:'Trợ lý đề xuất phương án',compare:'So sánh phương án',electrical:'Thiết kế điện',finance:'Dự toán và dòng tiền',handover:'Kiểm tra và bàn giao'} as const
type SheetId=keyof typeof SHEETS
const nf=new Intl.NumberFormat('vi-VN',{maximumFractionDigits:1})
const number=(n:number)=>nf.format(n)
// Lengths in settings summaries keep centimetres (0,35 m must not read as 0,4 m).
const m2=(n:number)=>n.toLocaleString('vi-VN',{maximumFractionDigits:2})
const money=(n:number)=>vnd(n)
const r2=(v:number)=>String(Math.round(v*100)/100)
const sideValid=(t:string)=>!!t.trim()&&Number(t)>=.1&&Number(t)<=MAX_ROOF_SIDE_M
const r3=(v:number)=>Math.round(v*1000)/1000
/** Rough height of a street tree from its crown; always marked as assumed. */
const treeHeight=(crown:number)=>Math.round(Math.min(16,Math.max(3,crown*.9+2.5))*10)/10
const near=(t:string,v:number)=>Math.abs(Number(t)-v)<=.006
const clone=<T,>(v:T):T=>JSON.parse(JSON.stringify(v))
const keyOf=(config:Config,obstacles:Obstacle[],panel:Panel,objective:Objective)=>JSON.stringify({config,obstacles,panel,objective})
type Snapshot={config:Config;obstacles:Obstacle[];panel:Panel;objective:Objective}
type DesignState={result:Design;key:string;snapshot:Snapshot}
type Log={id:number;title:string;detail:string;tone:'ok'|'warn'|'error';time:string}
function loadDraft(){try{const d=JSON.parse(localStorage.getItem(draftKey())||'null');if(d?.config&&Array.isArray(d.obstacles)&&typeof d.config.roof_width_m==='number'&&d.config.roof_width_m>0&&d.panel){return {...d,config:{...DEFAULT_CONFIG,...d.config},panel:{...DEFAULT_PANEL,...d.panel}}}}catch{}return {config:clone(DEFAULT_CONFIG),obstacles:[],panel:clone(DEFAULT_PANEL),sample:false}}
function download(name:string,content:string,type:string){const url=URL.createObjectURL(new Blob([content],{type}));const a=document.createElement('a');a.href=url;a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(url),1000)}
export default function App({account}:{account?:ReactNode}={}){
 const [initial]=useState(loadDraft)
 const [config,setConfig]=useState<Config>(initial.config),[obstacles,setObstacles]=useState<Obstacle[]>(initial.obstacles),[panel,setPanel]=useState<Panel>(initial.panel),[sample,setSample]=useState<boolean>(initial.sample)
 const [step,setStepUnsafe]=useState(1),[selected,setSelected]=useState<string|null>(null),[tool,setToolState]=useState<Tool>('select'),[sheet,setSheet]=useState<SheetId|null>(null),[fly,setFly]=useState<string|null>(null)
 // Roof size is asked as the longest side (required) and the shortest side (a check, or required only when no
 // outline from the photo fixes the proportions). Orientation on the drawing comes from the outline itself.
 const measuredInitially=['measured','reference'].includes(initial.config.dimensions_source||'')
 const [actualLong,setActualLong]=useState(measuredInitially?r2(Math.max(initial.config.roof_width_m,initial.config.roof_height_m)):''),[actualShort,setActualShort]=useState(measuredInitially?r2(Math.min(initial.config.roof_width_m,initial.config.roof_height_m)):'')
 const hasImageShape=!!config.measurement_image_width_px&&!!config.measurement_image_height_px
 const inputDimensionsValid=sideValid(actualLong)&&(actualShort.trim()?sideValid(actualShort):hasImageShape)
 const frameLong=Math.max(config.roof_width_m,config.roof_height_m),frameShort=Math.min(config.roof_width_m,config.roof_height_m)
 // A roof outlined on the map (or restored with one) already has its scale; only a loose photo needs a measured side.
 const hasRoof=config.roof_polygon.length>=3||!!config.roof_faces?.length||['measured','reference'].includes(config.dimensions_source||'')
 const dimensionsReady=config.dimensions_source!=='assumed'&&config.roof_polygon.length>=3||inputDimensionsValid&&['measured','reference'].includes(config.dimensions_source||'')&&near(actualLong,frameLong)&&(hasImageShape||near(actualShort,frameShort))
 const shortFromImage=hasImageShape&&sideValid(actualLong)?Number(actualLong)*frameShort/frameLong:null
 async function goToStep(next:number){
  if(next>=2&&!hasRoof&&!file){setStepUnsafe(1);setNotice('Tìm căn nhà rồi khoanh mái trên bản đồ trước.');return}
  if(next>0&&(file||image)&&!dimensionsReady){if(!inputDimensionsValid){setError(hasImageShape?`Nhập cạnh dài nhất của mái (0,1–${MAX_ROOF_SIDE_M} m) ở bước 1.`:`Nhập cạnh dài và cạnh ngắn của mái (0,1–${MAX_ROOF_SIDE_M} m) ở bước 1, hoặc trích biên mái từ ảnh để chỉ cần cạnh dài.`);setStepUnsafe(0);return}if(!await applyMeasuredDimensions(Number(actualLong),actualShort.trim()?Number(actualShort):null))return}setStepUnsafe(next);if(next===4)setSheet(v=>v&&v!=='advisor'&&v!=='compare'?v:'handover');else if(next!==3)setSheet(null)}
 useEffect(()=>{if(['measured','reference'].includes(config.dimensions_source||'')){setActualLong(r2(Math.max(config.roof_width_m,config.roof_height_m)));setActualShort(r2(Math.min(config.roof_width_m,config.roof_height_m)))}},[config.roof_width_m,config.roof_height_m,config.dimensions_source])
 const [health,setHealth]=useState<Health|null>(null),[backendError,setBackendError]=useState(false),[busy,setBusy]=useState<string|null>(null),[error,setError]=useState('')
 const [sceneRun,setSceneRun]=useState<{scene:Scene;config:Config}|null>(null),[sceneLoading,setSceneLoading]=useState(false),[sceneError,setSceneError]=useState('')
 // The sun follows the real clock at the site; `preview` is a temporary look at another time.
 const [now,setNow]=useState(()=>localClock(new Date())),[preview,setPreview]=useState<Clock|null>(null),[sunOpen,setSunOpen]=useState(false)
 useEffect(()=>{const id=setInterval(()=>setNow(localClock(new Date())),20_000);return()=>clearInterval(id)},[])
 const {date,hour}=preview??steady(now)
 // A result drawn for another frame would sit in the wrong place, so it waits for the new one.
 const scene=sceneRun&&sameFrame(sceneRun.config,config)?sceneRun.scene:null
 const [kind,setKind]=useState<'drone'|'plan'|'partial'>('drone'),[file,setFile]=useState<File|null>(null),[context,setContext]=useState<File[]>([]),[image,setImage]=useState<string|null>(null)
 const [vision,setVision]=useState<Vision|null>(null),[visionApplied,setVisionApplied]=useState(false),[logs,setLogs]=useState<Log[]>([])
 const [objective,setObjective]=useState<Objective>('max_energy'),[designState,setDesignState]=useState<DesignState|null>(null),[options,setOptions]=useState<Partial<Record<Objective,Design>>>({})
 const [verification,setVerification]=useState<Verification|null>(null),[stress,setStress]=useState<Stress|null>(null),[robustAuditRun,setRobustAuditRun]=useState<{key:string;result:RobustAuditResult}|null>(null),[repair,setRepair]=useState<Repair|null>(null),[versions,setVersions]=useState<Version[]>([]),[approved,setApproved]=useState<number|null>(null)
 const [repairBaseline,setRepairBaseline]=useState<Design|null>(null)
 const [irradianceSource,setIrradianceSource]=useState('Giả định ban đầu · có thể thay bằng PVGIS'),[notice,setNotice]=useState(''),[showHistory,setShowHistory]=useState(false),[showSources,setShowSources]=useState(false),[showReport,setShowReport]=useState(false),[uncertainty,setUncertainty]=useState('')
 const [referenceImage,setReferenceImage]=useState<string|null>(null)
 const [sourceName,setSourceName]=useState(''),[calibrationRecord,setCalibrationRecord]=useState<CalibrationRecord|null>(null),[evidenceReady,setEvidenceReady]=useState(false),[saveStatus,setSaveStatus]=useState('Đang khôi phục ảnh…')
 const history=useRef<{past:(Snapshot&{sample:boolean;referenceImage:string|null;evidence:ProjectEvidence})[];future:(Snapshot&{sample:boolean;referenceImage:string|null;evidence:ProjectEvidence})[]}>({past:[],future:[]})
 const draftGeneration=useRef(0)
 // Hand edits of the panel layout keep their own history (a layout and its checks per step); Ctrl+Z undoes
 // whichever kind of edit came last. lastEdit is set by remember() for inputs and by panel edits for panels.
 const panelHistory=useRef<{past:{design:Design;verification:Verification|null}[];future:{design:Design;verification:Verification|null}[]}>({past:[],future:[]}),lastEdit=useRef<'input'|'panel'>('input'),panelSequence=useRef(0)
 const [panelEdits,setPanelEdits]=useState(0)
 const inputSequence=useRef(0),editBackup=useRef<{config:Config;obstacles:Obstacle[]}|null>(null)
 const [layers,setLayers]=useState<Layers>(DEFAULT_LAYERS),[base,setBase]=useState<BaseLayer>('satellite'),[mapConfig,setMapConfig]=useState<MapConfig>(FALLBACK_MAP),[map,setMap]=useState<GeoMap|null>(null),[tilted,setTilted]=useState(false)
 const [buildings,setBuildings]=useState<Building[]>([]),[pin,setPin]=useState<LngLat|null>(null),[groundPhoto,setGroundPhoto]=useState<{frame:FrameRef;url:string}|null>(null),[aroundPhoto,setAroundPhoto]=useState<{frame:FrameRef;url:string;side:number}|null>(null),[imagery,setImagery]=useState<ImageryInfo|null>(null),[scanned,setScanned]=useState(false),[showLogs,setShowLogs]=useState(false)
 // The editor's furniture waits until single houses can be seen: over the globe there is only the search box above it.
 const [closeUp,setCloseUp]=useState(hasRoof),[mapFailed,setMapFailed]=useState(false),[touched,setTouched]=useState(false),grab=useRef<Grab|null>(null),probe=useRef<((x:number,y:number)=>Point|null)|null>(null)
 const exploring=!closeUp&&!mapFailed&&!sheet
 const [sunMode,setSunMode]=useState<SunMode>('now'),[sunMap,setSunMap]=useState<{key:string;map:SunMap|null}|null>(null)
 const snapshot3d=useRef<(()=>void)|null>(null),[canSnap,setCanSnap]=useState(false)
 const widthInputRef=useRef<HTMLInputElement>(null),lengthInputRef=useRef<HTMLInputElement>(null)
 const [traceVisible,setTraceVisible]=useState(false)
 const traceSectionRef=useRef<HTMLDivElement>(null)
 const repairCardRef=useRef<HTMLDivElement>(null)
 // The outline as the AI last set it: a later reading replaces it only if the engineer has not edited it since.
 const aiOutline=useRef<string|null>(null)
 useEffect(()=>{if(traceVisible){traceSectionRef.current?.scrollIntoView({behavior:window.matchMedia('(prefers-reduced-motion: reduce)').matches?'auto':'smooth',block:'start'});traceSectionRef.current?.focus({preventScroll:true})}},[traceVisible])
 const fileRef=useRef<HTMLInputElement>(null),contextRef=useRef<HTMLInputElement>(null),importRef=useRef<HTMLInputElement>(null),requestVersion=useRef(0)
 const [economics,setEconomics]=useState<Economics>(defaultEconomics)
 // The electrical design belongs to one layout: a new or repaired layout hides it until it is redone.
 const [electricalSettings,setElectricalSettings]=useState(defaultElectricalSettings),[electricalRun,setElectricalRun]=useState<{design:Design;result:Electrical;key:string}|null>(null)
 // Site survey answers (project evidence) and the screening built on them; the electrical design follows the survey and the export choice.
 const [siteSurvey,setSiteSurvey]=useState<SiteSurvey|null>(null),[siteReviewRun,setSiteReviewRun]=useState<{design:Design;survey:SiteSurvey|null;result:SiteReviewResult}|null>(null)
 const [datum,setDatum]=useState<Datum>({vertex_index:0,description:''})
 const [highlightedStress,setHighlightedStress]=useState<string|null>(null)
 const suggestedReserve=Math.min(5,Math.max((config.layout_edge_reserve_m||0)+.15,Math.ceil((.15+.02*Math.max(config.roof_width_m,config.roof_height_m)+.01*Math.max(panel.width_m,panel.height_m))*100)/100))
 const [optionsKey,setOptionsKey]=useState('')
 const [advisor,setAdvisor]=useState<AdvisorState>(()=>({need:'min_cost',customer:emptyCustomer(),rounds:[]})),[autoRun,setAutoRun]=useState(false)
 // Stage mode for pitches: replays recorded AI answers when the inputs match and shows the presenter's checklist.
 const [demo,setDemo]=useState(()=>{try{return localStorage.getItem('solaropt-demo')==='1'}catch{return false}})
 useEffect(()=>{try{localStorage.setItem('solaropt-demo',demo?'1':'0')}catch{}},[demo])
 const [chat,setChat]=useState<ChatMessage[]>([])
 const inputKey=robustAuditKey(config,obstacles,panel),liveInput=useRef(inputKey);liveInput.current=inputKey
 const evidence:ProjectEvidence={economic_assumptions:economics,layout_datum:datum,site_survey:siteSurvey,source_name:sourceName,input_kind:kind,source_image:image?.startsWith('data:')?image:null,reference_image:referenceImage,calibration:calibrationRecord}
 function applyEvidence(value?:ProjectEvidence|null){setEconomics(migrateEconomics(value?.economic_assumptions));setSiteSurvey(value?.site_survey??null);setDatum(value?.layout_datum||{vertex_index:0,description:''});setSourceName(value?.source_name||'');setKind(value?.input_kind==='plan'?'plan':'drone');setImage(value?.source_image||null);setReferenceImage(value?.reference_image||null);setCalibrationRecord(value?.calibration||null)}
 const optionsReady=optionsKey===inputKey
 const currentKey=keyOf(config,obstacles,panel,objective),stale=!!designState&&designState.key!==currentKey
 // An outdated layout is drawn where its panels really are, even after the roof frame was moved or turned.
 const design=useMemo(()=>{if(!designState)return null;const from=designState.snapshot.config;return sameFrame(from,config)?designState.result:{...designState.result,panels:carryPanels(from,config,designState.result.panels)}},[designState,config])
 const robustAudit=robustAuditRun&&isAuditCurrent(robustAuditRun.key,inputKey)?robustAuditRun.result:null
 const siteReview=siteReviewRun&&design&&siteReviewRun.design===design&&siteReviewRun.survey===siteSurvey?siteReviewRun.result:null
 const electricalKey=JSON.stringify({survey:siteSurvey,zero:economics.sell_surplus===false})
 const electrical=electricalRun&&electricalRun.design===design&&electricalRun.key===electricalKey&&!stale?electricalRun.result:null
 const confirmed=config.geometry_confirmed&&obstacles.every(o=>o.confirmed)
 const needsDesign=!design||stale
 const selectedObs=obstacles.find(o=>o.id===selected)
 const pending=obstacles.filter(o=>!o.confirmed).length
 const unsure=obstacles.filter(o=>!o.confirmed&&(o.position_assumed||o.ai_ref&&o.height_assumed)).length
 const log=(title:string,detail:string,tone:Log['tone']='ok')=>setLogs(prev=>[{id:Date.now()+Math.random(),title,detail,tone,time:new Date().toLocaleTimeString('vi-VN',{hour:'2-digit',minute:'2-digit',second:'2-digit'})},...prev].slice(0,30))
 useEffect(()=>{let active=true;const check=()=>api.health().then(h=>{if(active){setHealth(h);setBackendError(false)}}).catch(()=>{if(active){setBackendError(true);setHealth(null)}});check();const id=setInterval(check,15000);return()=>{active=false;clearInterval(id)}},[])
 useEffect(()=>{let active=true;const before=liveInput.current,sequence=inputSequence.current;readEvidence().then(saved=>{if(!active)return;if(saved&&before===liveInput.current&&sequence===inputSequence.current&&saved.fingerprint===inputFingerprint(JSON.parse(before)))applyEvidence(saved.evidence);else if(saved)setNotice('Ảnh lưu trước không khớp bản nháp hiện tại; hãy nhập gói dự án hoặc chọn lại ảnh.');}).catch(()=>{if(active)setNotice('Chưa mở được kho ảnh trên trình duyệt. Hãy lưu gói dự án để giữ ảnh.');}).finally(()=>{if(active)setEvidenceReady(true)});return()=>{active=false}},[])
 useEffect(()=>{if(!evidenceReady)return;const storageKey=draftKey();let active=true;const generation=++draftGeneration.current;setSaveStatus('Đang lưu bản nháp…');const id=setTimeout(async()=>{if(generation!==draftGeneration.current)return;if(image?.startsWith('blob:')){setSaveStatus('Đang chuẩn hóa ảnh; chưa lưu ảnh nguồn.');return}try{await writeEvidence({fingerprint:inputFingerprint({config,obstacles,panel}),evidence});if(active&&generation===draftGeneration.current){localStorage.setItem(storageKey,JSON.stringify({config,obstacles,panel,sample}));setSaveStatus('Đã lưu bản nháp và ảnh trên máy này')}}catch{if(active&&generation===draftGeneration.current){try{localStorage.setItem(storageKey,JSON.stringify({config,obstacles,panel,sample}))}catch{}setSaveStatus('Chưa lưu đủ bản nháp và ảnh; hãy bấm Lưu dự án.')}}},400);return()=>{active=false;clearTimeout(id)}},[config,obstacles,panel,sample,image,referenceImage,sourceName,calibrationRecord,kind,evidenceReady,economics,datum,siteSurvey])
 useEffect(()=>{if(!health||!hasRoof){setSceneRun(null);setSceneLoading(false);return}const controller=new AbortController(),requestId=++requestVersion.current;setSceneLoading(true);const timer=setTimeout(()=>api.scene(config,obstacles,date,hour,controller.signal,false).then(s=>{if(requestId===requestVersion.current){setSceneRun({scene:s,config});setSceneError('')}}).catch(e=>{if(e.name!=='AbortError'&&requestId===requestVersion.current){setSceneRun(null);setSceneError(e.message)}}).finally(()=>{if(requestId===requestVersion.current)setSceneLoading(false)}),180);return()=>{clearTimeout(timer);controller.abort()}},[config,obstacles,date,hour,health?.status,hasRoof])
 useEffect(()=>{if(repair&&sheet==='handover')repairCardRef.current?.scrollIntoView({block:'center'})},[repair])
 useEffect(()=>{setVerification(null);setStress(null);setApproved(null);setUncertainty('');setHighlightedStress(null)},[currentKey])
 useEffect(()=>{setRobustAuditRun(null)},[inputKey])
 useEffect(()=>{setApproved(null)},[economics,datum])
 useEffect(()=>{if(!image?.startsWith('blob:'))return;return()=>URL.revokeObjectURL(image)},[image])
 useEffect(()=>{if(!notice)return;const id=setTimeout(()=>setNotice(''),6000);return()=>clearTimeout(id)},[notice])
 function remember(){lastEdit.current='input';const snap={config:clone(config),obstacles:clone(obstacles),panel:clone(panel),objective,sample,referenceImage,evidence};const last=history.current.past.at(-1);if(!last||JSON.stringify(last)!==JSON.stringify(snap)){history.current.past.push(snap);if(history.current.past.length>40)history.current.past.shift()}history.current.future=[]}
 function undo(redo=false){const from=redo?history.current.future:history.current.past,to=redo?history.current.past:history.current.future;const prev=from.pop();if(!prev){setNotice('Không còn thao tác để '+(redo?'làm lại.':'hoàn tác.'));return}to.push({config:clone(config),obstacles:clone(obstacles),panel:clone(panel),objective,sample,referenceImage,evidence});setConfig({...prev.config,geometry_confirmed:false,dimensions_verified:false});setObstacles(prev.obstacles.map(o=>({...o,confirmed:false})));setPanel(prev.panel);setObjective(prev.objective);setSample(prev.sample);applyEvidence(prev.evidence);setFile(null);setContext([]);setError('')}
 // Shortcuts outside text fields. Drawing tools and selected panels are handled first by the map editor.
 useEffect(()=>{const handler=(e:KeyboardEvent)=>{const t=e.target as HTMLElement;if(e.defaultPrevented||['INPUT','TEXTAREA','SELECT'].includes(t.tagName)||t.isContentEditable)return
  const k=e.key.toLowerCase(),mod=e.ctrlKey||e.metaKey
  if(showReport){if(k==='escape')setShowReport(false);return}
  if(document.querySelector('[aria-modal=true],dialog[open]')){if(k==='escape'){setShowHistory(false);setShowLogs(false);if(step===0)setStepUnsafe(1)}return}
  if(mod&&(k==='z'||k==='y')&&design&&!stale&&lastEdit.current==='panel'){e.preventDefault();undoPanels(k==='y'||e.shiftKey)}
  else if(mod&&k==='z'){e.preventDefault();undo(e.shiftKey)}
  else if(mod&&k==='y'){e.preventDefault();undo(true)}
  else if(mod&&k==='s'){e.preventDefault();exportProject()}
  else if(mod&&k==='d'&&selected&&obstacles.some(o=>o.id===selected)){e.preventDefault();duplicateObstacle(selected)}
  else if((k==='delete'||k==='backspace')&&selected){const o=obstacles.find(o=>o.id===selected);if(!o)return;e.preventDefault();deleteObstacle(o.id);setNotice(`Đã xóa ${o.label}. Nhấn Ctrl Z để hoàn tác.`)}
  else if(k==='escape'){if(fly)setFly(null);else if(selected)setSelected(null);else if(sheet)closeSheet()}
  else if(mod||e.altKey)return
  else if(k==='/'){e.preventDefault();document.querySelector<HTMLInputElement>('.ed-search input')?.focus()}
  else if(k==='h')goHome()
  else if(exploring)return
  else if(k==='x'&&hasRoof)toggleHeat()
  else if(k==='2'||k==='3'){if(map)tilt(map,k==='3')}
  else if(k==='a')pickTool('box')
  else if(k==='r')pickTool('roof')
  else if(k==='v')pickTool('select')
  else if(k==='m')pickTool('measure')
  else if(hasRoof){const next=({f:'face',o:'opening',p:'move-house',t:'place:tree_round',c:'object',b:'place:tank',g:'panel'} as Record<string,Tool>)[k];if(next)pickTool(next)}}
  window.addEventListener('keydown',handler);return()=>window.removeEventListener('keydown',handler)})
 function beginCanvasEdit(){remember();editBackup.current={config:clone(config),obstacles:clone(obstacles)}}
 async function endCanvasEdit(){const backup=editBackup.current;editBackup.current=null;try{await api.scene(config,obstacles,date,hour,undefined,false)}catch(e){if(backup){setConfig({...backup.config,geometry_confirmed:false});setObstacles(backup.obstacles.map(o=>({...o,confirmed:false})))}setError(e instanceof Error?e.message:'Hình học không hợp lệ; đã khôi phục trước thao tác kéo.')}}
 async function patchGeometry(patch:Partial<Config>){remember();const next={...config,...patch,geometry_confirmed:false,dimensions_verified:false};try{await api.scene(next,obstacles,date,hour,undefined,false);setConfig(next);setError('')}catch(e){setError(e instanceof Error?e.message:'Hình học không hợp lệ; thao tác chưa được áp dụng.')}}
 async function addPolygon(points:Point[]){remember();const id=crypto.randomUUID(),object={id,label:'Vật thể đa giác',height_m:1,scope:'roof',source:'manual',confidence:1,confirmed:false,...polygonObstacle(points)} as Obstacle;try{await api.scene(config,[...obstacles,object],date,hour,undefined,false);setObstacles(a=>[...a,object]);setSelected(id);setConfig(c=>({...c,geometry_confirmed:false}));setError('')}catch(e){setError(e instanceof Error?e.message:'Biên vật thể không hợp lệ.')}}
 function duplicateObstacle(id:string){const o=obstacles.find(o=>o.id===id);if(!o)return;remember();const copy={...clone(o),id:crypto.randomUUID(),label:o.label+' · bản sao',x:o.x+.5,y:o.y+.5,confirmed:false};setObstacles(a=>[...a,copy]);setSelected(copy.id);setConfig(c=>({...c,geometry_confirmed:false}))}
 function pasteCopies(items:Obstacle[],pasteNumber:number){remember();const made=pasteObjects(items,obstacles,pasteNumber,{width:config.roof_width_m,height:config.roof_height_m},()=>crypto.randomUUID());setObstacles(a=>[...a,...made]);setSelected(made[made.length-1]?.id??null);setConfig(c=>({...c,geometry_confirmed:false}));setNotice(`Đã dán ${made.length} vật thể; kiểm tra vị trí và xác nhận lại.`);return made.map(o=>o.id)}
 function moveMany(moves:{id:string;x:number;y:number}[]){const at=new Map(moves.map(m=>[m.id,m]));setObstacles(prev=>prev.map(o=>{const m=at.get(o.id);return m?{...o,...touchedPatch(o,{x:m.x,y:m.y}),x:m.x,y:m.y,confirmed:false}:o}));setConfig(c=>({...c,geometry_confirmed:false}))}
 function deleteMany(ids:string[]){remember();setObstacles(a=>a.filter(o=>!ids.includes(o.id)));setSelected(null);setConfig(c=>({...c,geometry_confirmed:false}));setNotice(`Đã xóa ${ids.length} vật thể. Nhấn Ctrl+Z để hoàn tác.`)}
 function deleteObstacle(id:string){remember();setObstacles(a=>a.filter(o=>o.id!==id));setSelected(null);setConfig(c=>({...c,geometry_confirmed:false}))}
 async function applyTrace(v:TraceApplication){
  const requestKey=liveInput.current,sequence=inputSequence.current
  if(v.target==='obstacle'){
   if(v.result.roof_openings_pct?.length){setError('Vật cản có khoảng trống chưa được hỗ trợ. Hãy vẽ thành các vật cản riêng.');return}
   const points=v.result.roof_polygon_pct.map(p=>({x:p.x/100*v.width+1,y:p.y/100*v.height+1}));await addPolygon(points);setNotice('Đã thêm chi tiết từ ảnh; cần đặt vị trí và nhập chiều cao.');setStepUnsafe(1);return
  }
  const map=(p:Point)=>({x:p.x/100*v.width,y:p.y/100*v.height})
  // A straightened trace turned the drawing; north turns with it so the sun stays where it was.
  const turn=v.result.straighten_deg||0,north=Math.round(((config.north_rotation_deg+turn)%360+360)%360*10)/10%360
  const next:Config={...config,north_rotation_deg:north,roof_width_m:v.width,roof_height_m:v.height,dimensions_source:v.calibrated?'reference':'measured',dimensions_verified:false,calibration_reference_m:v.referenceLength??null,measurement_image_width_px:v.result.roof_width_px,measurement_image_height_px:v.result.roof_height_px,roof_polygon:v.result.roof_polygon_pct.map(map),roof_faces:[],roof_openings:(v.result.roof_openings_pct||[]).map(h=>h.map(map)),geometry_confirmed:false}
  const nextObstacles=obstacles.map(o=>({...o,confirmed:false}))
  try{await api.validateProject(next,panel,nextObstacles)}catch(e){setError(e instanceof Error?e.message:'Biên chưa hợp lệ; chưa thay bản vẽ.');return}
  if(requestKey!==liveInput.current||sequence!==inputSequence.current){setNotice('Đầu vào đã thay đổi trong lúc kiểm tra biên; hãy áp dụng lại.');return}
  remember();setConfig(next);setActualLong(r2(Math.max(v.width,v.height)));setActualShort(r2(Math.min(v.width,v.height)));setObstacles(nextObstacles);setReferenceImage(v.result.roof_crop_data_url);setImage(v.sourceImage);setCalibrationRecord(v.calibrationRecord);setSample(false);setError('');setNotice(`Đã áp dụng biên và khoảng trống, giữ nguyên tỷ lệ ảnh.${turn?` Bản vẽ được xoay thẳng ${number(Math.abs(turn))}° theo cạnh mái; hướng trục trên bản vẽ đổi thành ${number(north)}°, hãy kiểm tra lại hướng Bắc.`:''} Kiểm tra vật cản và xác nhận lại trước khi tính.`);setStepUnsafe(1)
  log('Trích biên theo điểm ảnh',`${v.result.algorithm} · ${v.result.roof_polygon_pct.length} đỉnh · ${next.roof_openings?.length||0} khoảng trống · ${number(v.width)} × ${number(v.height)} m · ${v.calibrated?'theo đoạn tham chiếu':'theo chiều rộng, đã đối chiếu chiều dài'}.`,'warn')
 }

 async function applyMeasuredDimensions(long:number,short:number|null){return await action('Áp dụng số đo mái',async()=>{
  const W=config.roof_width_m,H=config.roof_height_m;let fx:number,fy:number,check=''
  if(hasImageShape){
   // The outline came from the photo: one scale from the longest side; never stretch it to fit a second number.
   fx=fy=long/Math.max(W,H)
   const derived=Math.min(W,H)*fx
   if(short&&Math.abs(derived-short)/short>.03)check=` Cạnh ngắn theo tỷ lệ ảnh là ${number(derived)} m, khác số bạn nhập ${number(short)} m (${number(Math.abs(derived-short)/short*100)}%): bản vẽ giữ tỷ lệ ảnh, hãy xem lại biên mái hoặc số đo.`
  }else{
   if(!short)throw new Error('Chưa có biên mái lấy từ ảnh nên cần cả cạnh ngắn; hoặc trích biên từ ảnh để chỉ cần cạnh dài.')
   const [w,h]=W>=H?[long,short]:[short,long];fx=w/W;fy=h/H
  }
  const map=(p:Point)=>({x:p.x*fx,y:p.y*fy});
  const next:Config={...config,roof_width_m:W*fx,roof_height_m:H*fy,roof_polygon:config.roof_polygon.map(map),roof_faces:(config.roof_faces||[]).map(f=>({...f,polygon:f.polygon.map(map)})),roof_openings:(config.roof_openings||[]).map(h=>h.map(map)),dimensions_source:'measured',dimensions_verified:false,calibration_reference_m:null,geometry_confirmed:false};
  const nextObstacles=obstacles.map(o=>({...o,...((o.rotation_deg||0)!==0&&Math.abs(fx-fy)>1e-8?polygonObstacle(footprint(o).map(map)):{x:o.x*fx,y:o.y*fy,width_m:o.width_m*fx,depth_m:o.depth_m*fy,points:o.points?.map(map)}),confirmed:false}));
  await api.validateProject(next,panel,nextObstacles);remember();setConfig(next);setObstacles(nextObstacles);setActualShort(r2(Math.min(next.roof_width_m,next.roof_height_m)));setNotice('Đã quy đổi mái theo số đo thực tế; xác nhận lại vật cản và tính lại phương án.'+check);log('Áp dụng số đo thực tế',`${number(next.roof_width_m)} × ${number(next.roof_height_m)} m · ${hasImageShape?'một tỷ lệ theo cạnh dài, giữ tỷ lệ ảnh':`hệ số ngang ${fx.toFixed(3)} · dọc ${fy.toFixed(3)}`}. Kích thước tấm pin giữ nguyên.${check}`,check?'warn':'ok');
 })}
 function updateConfig<K extends keyof Config>(key:K,value:Config[K]){remember();if(key==='north_rotation_deg'){setConfig(c=>rotateHouse(c,Number(value)));return}if((key==='latitude'||key==='longitude')&&config.weather&&Math.abs(Number(value)-Number(config[key]))>.05){setConfig(c=>({...c,[key]:value,weather:null}));setIrradianceSource('Mô hình trời quang · tải lại thời tiết cho vị trí mới');setNotice('Đã đổi vị trí nên bỏ dữ liệu thời tiết của vị trí cũ; tải lại thời tiết PVGIS ở bước Nắng và bóng che.');return}if(key==='roof_width_m'||key==='roof_height_m'){const factor=Number(value)/Number(config[key]),axis=key==='roof_width_m'?'x':'y',dim=key==='roof_width_m'?'width_m':'depth_m';const rescale=(p:Point)=>({...p,[axis]:p[axis]*factor});setConfig(c=>({...c,[key]:value,dimensions_source:'assumed',dimensions_verified:false,calibration_reference_m:null,roof_polygon:c.roof_polygon.map(rescale),roof_faces:(c.roof_faces||[]).map(f=>({...f,polygon:f.polygon.map(rescale)})),roof_openings:(c.roof_openings||[]).map(h=>h.map(rescale)),geometry_confirmed:false}));setObstacles(a=>a.map(o=>({...o,[axis]:o[axis]*factor,[dim]:o[dim]*factor,points:o.points?.map(rescale),confirmed:false})));return}setConfig(prev=>({...prev,[key]:value,...(['roof_polygon','roof_faces','roof_openings','north_rotation_deg','roof_elevation_m','roof_tilt_deg','roof_azimuth_deg'].includes(key)?{geometry_confirmed:false}:{}),...(key==='roof_polygon'?{dimensions_verified:false}:{})}))}
 function setLocation(latitude:number,longitude:number){remember();const moved=Math.abs(latitude-config.latitude)>.05||Math.abs(longitude-config.longitude)>.05;setConfig(c=>({...c,latitude,longitude,...(moved&&c.weather?{weather:null}:{})}));if(moved&&config.weather){setIrradianceSource('Mô hình trời quang · tải lại thời tiết cho vị trí mới');setNotice('Đã đổi vị trí nên bỏ dữ liệu thời tiết của vị trí cũ; tải lại thời tiết PVGIS ở bước Nắng và bóng che.')}}
 function updateObs(id:string,patch:Partial<Obstacle>,record=true){if(record)remember();setObstacles(prev=>prev.map(o=>{if(o.id!==id)return o;const points='points' in patch?patch.points:o.points?.map(p=>({x:p.x*(patch.width_m??o.width_m)/o.width_m,y:p.y*(patch.depth_m??o.depth_m)/o.depth_m}));return {...o,...touchedPatch(o,patch),...patch,points,...('confirmed'in patch?{}:{confirmed:false})}}));setConfig(c=>({...c,geometry_confirmed:false}))}
 async function action(name:string,fn:()=>Promise<void>){if(busy)return false;setBusy(name);setError('');try{await fn();return true}catch(e){const text=e instanceof Error?e.message:'Không xử lý được yêu cầu.';setError(text);log(name,text,'error');return false}finally{setBusy(null)}}
 function setInput(f:File|undefined){if(!f||busy)return;if(f.size>12*1024*1024){setError('Mỗi tệp tối đa 12 MB.');return}if(!['image/jpeg','image/png','image/webp','application/pdf'].includes(f.type)){setError('Chọn JPG, PNG, WEBP hoặc PDF.');return}remember();const sequence=++inputSequence.current;setReferenceImage(null);setCalibrationRecord(null);setSourceName(f.name.slice(0,180));setError('');setFile(f);setVision(null);setVisionApplied(false);setImage(f.type.startsWith('image/')?URL.createObjectURL(f):null);setSample(false);setObstacles([]);setConfig(c=>({...c,roof_polygon:[],roof_faces:[],roof_openings:[],geometry_confirmed:false,dimensions_source:'assumed',dimensions_verified:false,calibration_reference_m:null,measurement_image_width_px:null,measurement_image_height_px:null}));setDesignState(null);setOptions({});setRepair(null);setRobustAuditRun(null);setSelected(null);log('Đã nhận tệp',`${f.name} · ${number(f.size/1024)} KB; chưa được AI phân tích. Khung kích thước hiện tại cần được kiểm tra lại.`);api.prepare(f).then(p=>{if(sequence===inputSequence.current)setImage(p.image_data_url)}).catch(()=>{if(f.type==='application/pdf')setError('Chưa đọc được trang đầu PDF; kiểm tra kết nối máy chủ.')})}
 async function readDrawingDimensions(){if(!file||kind!=='plan')return;await action('Đọc kích thước bản vẽ',async()=>{log('Đọc số đo trên bản vẽ',`${health?.ai.model||'AI'}; số đo kỹ sư đã nhập vẫn được giữ.`);const result=await api.analyze(file,context,kind,{...config,roof_width_m:inputDimensionsValid?Number(actualLong):0,roof_height_m:inputDimensionsValid?Number(actualShort):0});setVision(result);setVisionApplied(false);result.events.forEach(e=>log('Nhật ký xử lý',e.detail,e.status==='complete'?'ok':'warn'));const found=result.dimensions?.labels.filter(l=>l.value_m).length||0;setNotice(result.relevant===false?'Ảnh có vẻ không phải bản vẽ mái; không đọc số đo.':found?`Đọc được ${found} số đo trên bản vẽ; xem gợi ý bên phải.`:'Không tìm thấy số đo trên bản vẽ; hãy nhập thủ công.')})}
 async function analyze(){if(!file)return;await action('Đọc ảnh bằng AI',async()=>{log('Gửi yêu cầu đọc ảnh',`${health?.ai.model||'AI'} · ${1+context.length} tệp; đang chờ phản hồi.`);const result=await api.analyze(file,context,kind,{...config,roof_width_m:sideValid(actualLong)?Number(actualLong):0,roof_height_m:sideValid(actualShort)?Number(actualShort):0},demo);setVision(result);setVisionApplied(false);if(result.preview_data_url)setImage(result.preview_data_url);result.events.forEach(e=>log(e.stage==='validation'?'Kiểm tra đầu ra AI':e.stage==='cache'?'Dùng lại kết quả':e.stage==='demo'?'Phát lại bản ghi demo':'Nhật ký xử lý',e.detail,e.status==='needs_configuration'?'warn':'ok'));if(result.mode==='manual')setNotice('Chưa có khóa AI. Bạn vẫn có thể vẽ và nhập vật cản thủ công.');else{log('Trích xuất hoàn tất',`${result.obstacles.length} vật cản · ${number(result.elapsed_ms/1000)} giây${result.cached?' · bộ nhớ đệm':''}; chờ kỹ sư duyệt.`)
   // Everything is ready as drafts unless the scale is missing, which only the engineer can give.
   if(result.relevant===false)return
   if(sideValid(actualLong)&&(result.roof_aspect_ratio||sideValid(actualShort)))applyVision(result)
   else{setNotice('AI đã đọc xong. Nhập cạnh dài nhất của mái để đặt vật thể lên bản vẽ.');focusActualMeasurements()}}})}
 function applyVision(reading:Vision|null=vision){if(!reading||reading.mode==='manual')return;const vision=reading;const ratio=vision.roof_aspect_ratio&&vision.roof_aspect_ratio>0?vision.roof_aspect_ratio:null;if(!sideValid(actualLong)||(!ratio&&!sideValid(actualShort))){setError(ratio?'Nhập cạnh dài nhất của mái để quy đổi kết quả AI ra mét.':'AI chưa tách được biên theo ảnh; nhập cả cạnh dài và cạnh ngắn, hoặc dùng công cụ trích biên.');focusActualMeasurements();return}remember();const long=Number(actualLong),short=sideValid(actualShort)?Number(actualShort):null
 // Both sides measured on site beat the proportions of an AI outline (a drone photo a few degrees off nadir
 // stretches one axis); with only the long side, the outline's own proportions give the other one.
 const [measuredWidth,depth]=short!=null?(ratio==null||ratio>=1?[long,short]:[short,long]):(ratio??1)>=1?[long,long/(ratio??1)]:[long*(ratio??1),long]
 const photoGap=short!=null&&ratio?Math.abs(Math.max(ratio,1/ratio)/(long/short)-1):0;if(Math.min(measuredWidth,depth)<.1){setError('Tỷ lệ ảnh cho cạnh ngắn dưới 0,1 m; hãy trích biên lại.');return}const drafts=draftsFromVision(vision.obstacles,measuredWidth,depth,vision.mode as Obstacle['source'],String(Date.now())),merged=mergeReading(obstacles,drafts);setObstacles(merged.objects)
  const polygon=vision.roof_polygon_pct.map(p=>({x:p.x/100*measuredWidth,y:p.y/100*depth}))
  // A roof outline the engineer reshaped after an earlier reading is their work; a new reading leaves it and its faces alone.
  const outlineEdited=aiOutline.current!=null&&JSON.stringify(config.roof_polygon)!==aiOutline.current,useOutline=!outlineEdited&&polygon.length>=3
  if(useOutline)aiOutline.current=JSON.stringify(polygon)
  setConfig(prev=>({...prev,...(outlineEdited?{}:{roof_width_m:measuredWidth,roof_height_m:depth,dimensions_source:'measured' as const,dimensions_verified:false,calibration_reference_m:null,measurement_image_width_px:ratio||short!=null?measuredWidth*1000:null,measurement_image_height_px:ratio||short!=null?depth*1000:null,roof_polygon:useOutline?polygon:prev.roof_polygon,roof_faces:[],roof_openings:[]}),geometry_confirmed:false}));setCalibrationRecord(null);setReferenceImage(vision.roof_crop_data_url||null);setVisionApplied(true);setSelected(reviewQueue(merged.objects)[0]?.id||null);setStepUnsafe(1);setSample(false);setNotice(`AI đặt ${merged.added} vật lên bản vẽ${merged.kept?`, giữ ${merged.kept} vật đã có`:''}. Duyệt ở cột bên phải.`);log('Áp dụng đề xuất AI',`Chưa xác nhận. Khung ${number(measuredWidth)} × ${number(depth)} m ${short!=null?'theo hai số đo thực tế':'theo cạnh dài và tỷ lệ ảnh'}${photoGap>.03?`; tỷ lệ biên AI lệch ${number(photoGap*100)}% so với số đo, kiểm tra ảnh có chụp xiên hoặc biên ôm cả mép mái`:''}.${outlineEdited?' Giữ nguyên biên mái kỹ sư đã sửa.':''} Chiều cao AI không đọc được lấy theo thư viện và ghi là giả định; phải duyệt trước khi bố trí.`,'warn')}
 function placePreset(p:Preset,at:Point,size?:number){remember();const o=fromPreset(p,config.roof_width_m,config.roof_height_m),w=size&&p.shape==='ellipse'?size:p.w,d=size&&p.shape==='ellipse'?size:p.d,item:Obstacle={...o,x:r3(at.x-w/2),y:r3(at.y-d/2),width_m:r3(w),depth_m:r3(d),height_assumed:p.scope==='neighbor'}
  if(p.kind.startsWith('tree')&&size)item.height_m=treeHeight(size)
  setObstacles(prev=>[...prev,item]);setSelected(o.id);setConfig(c=>({...c,geometry_confirmed:false}));if(p.scope==='roof')setToolState('select')
  log('Thêm vật thể',`${p.label}: kiểm tra vị trí và nhập chiều cao thực tế.`,'warn')}
 function confirmAll(value:boolean){const open=value?obstacles.filter(o=>!o.confirmed&&(o.height_assumed||o.position_assumed)):[];if(open.length){setSelected(open[0].id);setNotice(`Còn ${open.length} vật có chiều cao hoặc vị trí giả định. Xem từng vật ở cột bên phải, hoặc bấm “Giữ … chiều cao giả định”, rồi xác nhận.`);return}setConfig(c=>({...c,geometry_confirmed:value}));setObstacles(prev=>prev.map(o=>({...o,confirmed:value})));if(value)log('Kỹ sư xác nhận đầu vào','Đã xác nhận kích thước mái, hướng Bắc, vị trí và chiều cao tất cả vật cản.')}
 async function resetProject(){
  if(hasRoof&&!window.confirm('Bắt đầu dự án mới? Bản đang vẽ trên máy này sẽ bị xóa. Phiên bản đã lưu trên máy chủ vẫn còn.'))return
  draftGeneration.current++
  const emptyDraft={config:{...clone(DEFAULT_CONFIG),project_name:'Dự án mới',measurement_image_width_px:null,measurement_image_height_px:null},panel:clone(DEFAULT_PANEL),obstacles:[],sample:false};
  try{localStorage.setItem(draftKey(),JSON.stringify(emptyDraft))}catch{setError('Không thể xóa bản nháp trên trình duyệt. Kiểm tra quyền lưu trữ rồi thử lại.');return}
  inputSequence.current++;requestVersion.current++;history.current={past:[],future:[]};
  try{await writeEvidence(null)}catch{}
  window.location.reload();
 }
 function loadSample(){setTraceVisible(false);remember();inputSequence.current++;applyEvidence(null);const {frame,polygon}=frameFromRing(SAMPLE_RING)
  setConfig({...clone(DEFAULT_CONFIG),...frame,project_name:'Dự án mẫu',roof_polygon:polygon,dimensions_source:'reference',measurement_image_width_px:frame.roof_width_m*100,measurement_image_height_px:frame.roof_height_m*100,target_energy_kwh_year:12000})
  setPanel(clone(DEFAULT_PANEL));setObstacles(clone(SAMPLE_OBS));setSample(true);setFile(null);setContext([]);setImage(null);setVision(null);setDesignState(null);setOptions({});setRepair(null);setRobustAuditRun(null);setSelected(null);setPin(null);setScanned(true);setStepUnsafe(1);setSheet(null);flyTo(centreOf(frame),frame)
  setNotice('Đã mở dự án mẫu: nền nhà thật từ OpenStreetMap, bồn nước và tum thang là vật giả định.');log('Nạp dữ liệu mẫu','Nền nhà lấy từ OpenStreetMap; bồn nước 1,2 m và tum thang 2,7 m là giả định để minh họa.','warn')}
 function focusActualMeasurements(){setStepUnsafe(0);requestAnimationFrame(()=>{const input=!sideValid(actualLong)?widthInputRef.current:lengthInputRef.current;input?.scrollIntoView({behavior:window.matchMedia('(prefers-reduced-motion: reduce)').matches?'auto':'smooth',block:'center'});input?.focus({preventScroll:true})})}
 // With a photo the next step is tracing it (only the long side is needed, and it can be typed in the tracer);
 // without one the two sides make a rectangular frame to draw on.
 async function confirmDimensionsAndTrace(){if(busy)return;if(!image){if(!inputDimensionsValid){focusActualMeasurements();return}if(!dimensionsReady&&!await applyMeasuredDimensions(Number(actualLong),actualShort.trim()?Number(actualShort):null))return;setStepUnsafe(1);return}setTraceVisible(true);traceSectionRef.current?.scrollIntoView({behavior:window.matchMedia('(prefers-reduced-motion: reduce)').matches?'auto':'smooth',block:'start'});traceSectionRef.current?.focus({preventScroll:true})}
 // The optimiser's layout is a starting point: the engineer may shift or drop panels by hand. The new
 // layout is shown at once, then the server re-measures every panel (face, slope footprint, shading,
 // energy) and runs the checks, so collisions and overhangs are named on the drawing.
 async function commitPanels(next:Design['panels'],label:string){if(!designState||stale)return
  const before={design:designState.result,verification},m0=designState.result.metrics,each=m0.annual_energy_kwh/Math.max(1,m0.panel_count),kwh=next.reduce((t,p)=>t+(p.annual_energy_kwh||each),0)
  // Count, power and panel cost are exact at once; energy is the known per-panel sum until the server has recomputed shading.
  const optimistic={...designState.result,panels:next,metrics:{...m0,panel_count:next.length,peak_power_kwp:next.length*panel.power_w/1000,estimated_cost_vnd:next.length*panel.price_vnd,annual_energy_kwh:kwh,annual_energy_mwh:kwh/1000}}
  panelHistory.current.past.push(before);if(panelHistory.current.past.length>60)panelHistory.current.past.shift();panelHistory.current.future=[];lastEdit.current='panel';setPanelEdits(v=>v+1)
  setDesignState({...designState,result:optimistic});setStress(null);setApproved(null)
  const sequence=++panelSequence.current
  try{const r=await api.evaluateLayout(config,panel,obstacles,optimistic);if(sequence!==panelSequence.current)return
   setDesignState(d=>d?{...d,result:r.design}:d);setVerification(r.verification)
   const bad=r.verification.checks.filter(c=>c.status==='FAIL'&&c.id!=='solver')
   log('Chỉnh tay bố trí',`${label} · ${r.design.metrics.panel_count} tấm · ${number(r.design.metrics.annual_energy_kwh)} kWh/năm${bad.length?` · chưa đạt: ${bad.map(c=>c.label.toLowerCase()).join('; ')}`:' · đạt các kiểm tra hình học'}.`,bad.length?'warn':'ok')
   if(bad.length)setNotice(`Chưa đạt: ${bad.map(c=>c.label.toLowerCase()).join('; ')}. Dời lại các tấm viền đỏ, hoặc Ctrl+Z để hoàn tác.`)
  }catch(e){if(sequence===panelSequence.current)setError(e instanceof Error?e.message:'Chưa tính lại được bố trí sau khi dời tấm.')}
 }
 function movePanels(moves:{id:string;x:number;y:number}[]){if(!design)return;const at=new Map(moves.map(m=>[m.id,m]));void commitPanels(design.panels.map(p=>{const m=at.get(p.id);return m?{...p,x:m.x,y:m.y,preserved:false}:p}),moves.length===1?`dời ${panelLabel(design.panels.findIndex(p=>p.id===moves[0].id))}`:`dời ${moves.length} tấm`)}
 function deletePanels(ids:string[]){if(!design||!ids.length)return;void commitPanels(design.panels.filter(p=>!ids.includes(p.id)),`bỏ ${ids.length} tấm`);setNotice(`Đã bỏ ${ids.length} tấm. Ctrl+Z để hoàn tác.`)}
 function undoPanels(redo=false){const from=redo?panelHistory.current.future:panelHistory.current.past,to=redo?panelHistory.current.past:panelHistory.current.future,prev=from.pop()
  if(!prev||!designState){setNotice('Không còn thao tác chỉnh tấm để '+(redo?'làm lại.':'hoàn tác.'));return}
  panelSequence.current++;to.push({design:designState.result,verification});setDesignState({...designState,result:prev.design});setVerification(prev.verification);setStress(null);setApproved(null);setPanelEdits(v=>v+(redo?1:-1));setNotice(redo?'Đã làm lại thao tác chỉnh tấm.':'Đã hoàn tác thao tác chỉnh tấm.')}
 function resetPanels(){const first=panelHistory.current.past[0];if(!first||!designState)return;panelSequence.current++;panelHistory.current.future=[...panelHistory.current.future,{design:designState.result,verification},...panelHistory.current.past.slice(1).reverse()];panelHistory.current.past=[];setDesignState({...designState,result:first.design});setVerification(first.verification);setPanelEdits(0);setNotice('Đã trở về bố trí của bộ tối ưu; Ctrl+Y để làm lại các thao tác chỉnh tay.')}
 // A new or recomputed layout starts a fresh hand-edit history.
 // Hand edits keep the snapshot object; generate, repair and choosing another option make a new one.
 useEffect(()=>{panelHistory.current={past:[],future:[]};panelSequence.current++;setPanelEdits(0)},[designState?.snapshot])
 async function generate(){
  if(!dimensionsReady){await goToStep(1);return}
  if(!confirmed){setError('Xác nhận biên mái, hướng và tất cả vật cản trước khi bố trí.');goToStep(1);return}
  // Without a stated need only the two options that do not depend on it can be compared.
  const goals=OBJECTIVES.filter(o=>o.id!=='min_cost'||config.target_energy_kwh_year),main:Objective=goals.some(o=>o.id===objective)?objective:'max_energy'
  // The chosen goal is solved and drawn first; the others fill in behind it for comparison.
  goals.sort((a,b)=>Number(b.id===main)-Number(a.id===main))
  const requestKey=inputKey,sequence=inputSequence.current;
  await action('Tối ưu bố trí',async()=>{
   setVerification(null);setStress(null);setApproved(null);setOptions({});setOptionsKey('');setDesignState(null);setRepair(null);setStepUnsafe(3);setSheet(null);
   const results:Partial<Record<Objective,Design>>={};
   for(const item of goals){
    setBusy(`Tối ưu bố trí · ${Object.keys(results).length+1}/${goals.length} · ${item.name}`);
    const start=performance.now();results[item.id]=await api.design(config,panel,obstacles,item.id,evidence);
    if(liveInput.current!==requestKey||inputSequence.current!==sequence){setNotice('Đầu vào đã thay đổi trong lúc tính. Nhấn Tính phương án.');return}
    setOptions({...results});setOptionsKey(requestKey);
    if(item.id===main){setObjective(main);setDesignState({result:results[main]!,key:keyOf(config,obstacles,panel,main),snapshot:{config:clone(config),obstacles:clone(obstacles),panel:clone(panel),objective:main}})}
    log(item.name,`${results[item.id]!.metrics.panel_count} tấm · ${number((performance.now()-start)/1000)} giây · ${results[item.id]!.solver_status}`)
   }
   setOptions(results);setOptionsKey(requestKey);
   setNotice(`Đã xếp ${results[main]!.metrics.panel_count} tấm. Đổi mục tiêu ở thanh trên để so các phương án.`);await refreshVersions()
  })
 }
 // "Áp dụng" from the advisor: take the scenario's settings, then run the design on the next render, once state holds them.
 function applyAdvice(plan:ApplyPlan,scenario:Scenario,proposal:Proposal){
  setConfig(c=>({...c,budget_vnd:plan.budget_vnd,layout_edge_reserve_m:plan.layout_edge_reserve_m,target_energy_kwh_year:plan.target_energy_kwh_year??proposal.consumption.annual_kwh??c.target_energy_kwh_year??Math.round(scenario.annual_energy_kwh)}))
  const c=advisor.customer,kind:'business'|'residential'=c.tariff==='business'?'business':'residential'
  // The bill and usage fill only empty fields; a daytime load the applied scenario assumes (e.g. EV charging
  // from the engineer's note) is part of that scenario, so it follows whichever scenario is applied last.
  const extra=scenario.params.extra_daytime_kwh_year?scenario.params.extra_daytime_kwh_year/12:null
  setEconomics(e=>{const filled=e.monthly_use_kwh!=null||e.monthly_bill_vnd!=null?e:{...e,customer_type:kind,monthly_use_kwh:c.monthly_kwh??null,monthly_bill_vnd:c.monthly_kwh?null:c.monthly_bill_vnd??null,load_profile:e.load_profile??nearestProfile(kind,proposal.consumption.daytime_share_pct)};return extra?{...filled,extra_daytime_kwh_month:extra}:filled})
  setObjective(plan.objective);setAutoRun(true)
  log('Áp dụng đề xuất của trợ lý',`${scenario.id} · ${scenario.label}: ${scenario.panel_count} tấm dự kiến, mục tiêu ${plan.objective}${plan.layout_edge_reserve_m?`, lùi mép ${plan.layout_edge_reserve_m} m`:''}.`)
 }
 useEffect(()=>{if(autoRun){setAutoRun(false);setSheet(null);void generate()}},[autoRun])
 function chooseObjective(id:Objective){
  if(busy||!optionsReady||!options[id])return;
  setObjective(id);setVerification(null);setStress(null);setApproved(null);setUncertainty('');
  setDesignState({result:options[id]!,key:keyOf(config,obstacles,panel,id),snapshot:{config:clone(config),obstacles:clone(obstacles),panel:clone(panel),objective:id}});setRepair(null)
 }
 async function repairDesign(){if(!dimensionsReady){await goToStep(1);return}if(!designState||!confirmed)return;await action('Cập nhật phương án',async()=>{const old=designState.result;setRepairBaseline(clone(old));const from=designState.snapshot.config,placed=sameFrame(from,config)?old:{...old,panels:carryPanels(from,config,old.panels)};const result=await api.repair(config,panel,carryObstacles(from,config,designState.snapshot.obstacles),obstacles,placed,objective,carryConfig(from,config),designState.snapshot.panel,evidence);setRepair(result);setDesignState({result:result.design,key:currentKey,snapshot:{config:clone(config),panel:clone(panel),obstacles:clone(obstacles),objective}});setOptions({[objective]:result.design});setOptionsKey(inputKey);setVerification(result.verification);log('Sửa phương án hoàn tất',`${result.design.metrics.preserved_panel_count}/${old.metrics.panel_count} vị trí giữ lại · ${result.design.metrics.panel_count} tấm sau cập nhật. Đã chạy lại bộ bố trí có ưu tiên giữ vị trí.`);setNotice(`Đã giữ ${result.design.metrics.preserved_panel_count}/${old.metrics.panel_count} vị trí tấm cũ. Báo cáo thay đổi nằm trong Bàn giao.`);await refreshVersions()})}
 async function refreshVersions(){try{setVersions(await api.history())}catch{}}
 async function check(){if(!design||stale)return;await action('Kiểm tra phương án',async()=>{const result=await api.verify(config,panel,obstacles,design,null);setVerification(result);log('Kiểm tra hoàn tất',`${result.checks.filter(c=>c.status==='PASS').length}/${result.checks.length} điều kiện đạt; ${result.checks.filter(c=>c.status==='WARN').length} cảnh báo.`,result.valid?'ok':'warn')})}
 async function checkStress(){if(!design||stale)return;await action('Kiểm tra sai số',async()=>{const result=await api.stress(config,panel,obstacles,design,null);setStress(result);log('Kiểm tra bố trí gốc',`${result.passed}/${result.total} đạt không cảnh báo · ${result.warned??0} có cảnh báo · ${result.failed??0} không đạt. Giữ bố trí gốc khi thử.`,result.passed===result.total?'ok':'warn')})}
 async function runRobustAudit(){if(!design||stale)return;const requestKey=inputKey,sequence=inputSequence.current;await action('Phân tích độ bền Max-Min',async()=>{const result=await api.robustAudit(config,panel,obstacles,objective);if(liveInput.current!==requestKey||inputSequence.current!==sequence){setNotice('Đầu vào đã thay đổi trong lúc chạy phân tích Max-Min; kết quả cũ đã bị bỏ qua.');return}setRobustAuditRun({key:requestKey,result});log('Phân tích độ bền Max-Min',`R0 → R2 ngoài mẫu: ${Math.round(result.nominal.heldout_hard_feasible_rate*100)}% → ${Math.round(result.robust_maxmin.heldout_hard_feasible_rate*100)}% · ${result.robust_maxmin.panel_count} tấm · ${result.review_gate==='ASK_ENGINEER'?'cần kỹ sư rà soát':'đạt sàng lọc sơ bộ'}.`,result.review_gate==='ASK_ENGINEER'?'warn':'ok')})}
 async function approve(){if(!design||stale)return;await action('Lưu bản duyệt',async()=>{const result=await api.approve(config,panel,obstacles,design,null,evidence);setApproved(result.version_id);log('Đã lưu bản duyệt',`Phiên bản #${result.version_id}. ${result.scope}`);setNotice(`Đã lưu phiên bản duyệt #${result.version_id}.`);await refreshVersions()})}
 function exportProject(){try{if(image?.startsWith('blob:'))throw new Error('Ảnh đang chuẩn hóa; hãy chờ hoặc áp dụng biên trước khi lưu gói dự án.');const content=JSON.stringify({format:'solaropt-project-v3',exported_at:new Date().toISOString(),sample,config,panel,obstacles,objective,evidence,scope:'Thiết kế sơ bộ, cần kỹ sư xác nhận.'});parseArchive(content);download('SolarOpt-du-an.json',content,'application/json');setNotice('Đã tạo gói dự án có ảnh và hồ sơ số đo.')}catch(e){setError(e instanceof Error?e.message:'Không đóng gói được dự án.')}}
 function restoreArchive(data:ProjectArchive,message:string){inputSequence.current++;requestVersion.current++;history.current={past:[],future:[]};setConfig({...DEFAULT_CONFIG,...data.config,geometry_confirmed:false,dimensions_verified:false});setActualLong(['measured','reference'].includes(data.config.dimensions_source||'')?r2(Math.max(data.config.roof_width_m,data.config.roof_height_m)):'');setActualShort(['measured','reference'].includes(data.config.dimensions_source||'')?r2(Math.min(data.config.roof_width_m,data.config.roof_height_m)):'');setPanel(data.panel);setObstacles(data.obstacles.map(o=>({...o,confirmed:false})));setSample(!!data.sample);setObjective(data.objective||'max_energy');applyEvidence(data.evidence);setIrradianceSource('Giá trị từ bản lưu; cần kiểm tra nguồn nắng năm.');setDesignState(null);setOptions({});setOptionsKey('');setFile(null);setContext([]);setVision(null);setVisionApplied(false);setVerification(null);setStress(null);setRobustAuditRun(null);setApproved(null);setRepair(null);setSelected(null);setTraceVisible(false);setStepUnsafe(1);setSheet(null);setPin(null);setScanned(true);setError('');setNotice(message);const c={...DEFAULT_CONFIG,...data.config};flyTo(centreOf(c),c)}
 async function importProject(f:File|undefined){if(!f||busy)return;await action('Nhập gói dự án',async()=>{if(f.size>MAX_ARCHIVE_BYTES)throw new Error('Gói dự án tối đa 10 MB.');const data=parseArchive(await f.text());await api.validateProject(data.config,data.panel,data.obstacles,data.evidence);restoreArchive(data,data.evidence?'Đã nhập hình học, ảnh và hồ sơ đo. Xác nhận lại trước khi tính.':'Đã nhập dự án cũ không kèm ảnh; hãy chọn ảnh đối chiếu nếu có.');if(importRef.current)importRef.current.value=''})}

 function exportSvg(){const el=document.querySelector('.ed-handover-drawing .roof-svg');if(!el){setError('Mở Bàn giao để có bản vẽ trước khi xuất.');return;}const copy=el.cloneNode(true) as SVGElement;copy.setAttribute('xmlns','http://www.w3.org/2000/svg');download('SolarOpt-ban-ve-so-bo.svg',new XMLSerializer().serializeToString(copy),'image/svg+xml')}
 async function setRoof(points:Point[]){if(tool==='roof'){await action('Khoanh mái',()=>applyRing(points.map(p=>frameToLngLat(config,p)),'Biên vẽ tay'));return}
  if(ringArea(points)<1){setError('Biên mái cần ít nhất 3 điểm và diện tích từ 1 m².');return}
  // The frame follows the outline, so a corner can be pulled past the old edge; everything else keeps its place on the ground.
  const {frame,polygon}=frameFromRing(points.map(p=>frameToLngLat(config,p)),config.north_rotation_deg)
  if(Math.max(frame.roof_width_m,frame.roof_height_m)>MAX_ROOF_SIDE_M){setError(`Mái tối đa ${MAX_ROOF_SIDE_M} m mỗi cạnh.`);return}
  const grown=outsideFrame(config,points)||Math.abs(frame.roof_width_m-config.roof_width_m)>.02||Math.abs(frame.roof_height_m-config.roof_height_m)>.02
  const next:Config=grown?{...carryConfig(config,frame),roof_polygon:polygon,measurement_image_width_px:frame.roof_width_m*100,measurement_image_height_px:frame.roof_height_m*100}:{...config,roof_polygon:points},moved=grown?carryObstacles(config,frame,obstacles):obstacles
  try{await api.scene({...next,geometry_confirmed:false},moved,date,hour,undefined,false)}catch(e){setError(e instanceof Error?e.message:'Biên mái không hợp lệ.');return}
  remember();setConfig({...next,geometry_confirmed:false,dimensions_verified:false});if(grown){setObstacles(moved);setReferenceImage(null)}
  const out=moved.filter(o=>o.scope==='roof'&&!insideRing(next.roof_polygon,{x:o.x+o.width_m/2,y:o.y+o.depth_m/2}));if(out.length)setNotice(`${out.length} vật đang nằm ngoài biên mái mới: ${out.slice(0,3).map(o=>o.label).join(', ')}. Dời hoặc xóa trước khi xác nhận.`)}
 async function restore(v:Version){await action('Khôi phục phiên bản',async()=>{const full=await api.version(v.payload.config.project_name,v.id);const data:ProjectArchive={format:'solaropt-project-v3',...full.payload,objective:full.payload.design?.objective,sample:full.payload.obstacles.some(o=>o.source==='demo')};await api.validateProject(data.config,data.panel,data.obstacles,data.evidence);restoreArchive(data,`Đã khôi phục phiên bản #${v.id}${data.evidence?.source_image?' cùng ảnh và hồ sơ đo':' (không có ảnh nguồn)'}. Cần xác nhận và tính lại.`);setShowHistory(false)})}

 // The AI names the roof shape; the engineer rebuilds clean faces from it instead of keeping the traced outline.
 async function buildDemoRoof(){await action('Dựng mặt mái theo dạng AI nhận ra',async()=>{const shape=vision?.roof_shape&&['flat','shed','gable','hip','barrel','parabolic'].includes(vision.roof_shape)?vision.roof_shape:'hip';const r=await api.roofTemplate({config:{...config,roof_polygon:[],roof_faces:[]},shape,ridge_axis:vision?.ridge_axis==='vertical'?'y':'x',rise_m:vision?.rise_m||2,low_side:'start',panel_pitch_m:Math.min(panel.width_m,panel.height_m)+config.panel_gap_m});updateConfig('roof_polygon',[]);updateConfig('roof_faces',r.roof_faces);setStepUnsafe(1);setNotice(`Đã dựng ${r.roof_faces.length} mặt mái. Kiểm tra vật cản rồi đánh dấu đã kiểm tra.`)})}
 async function loadDemoImage(){try{const blob=await (await fetch(DEMO_IMAGE)).blob();setKind('drone');setInput(new File([blob],'anh-drone-mai-nha.png',{type:'image/png'}));setActualLong(DEMO_SIZE.width);setActualShort(DEMO_SIZE.length);setStepUnsafe(0)}catch{setError('Chưa tải được ảnh drone mẫu.')}}
 const demoSteps:DemoStep[]=[
  {id:'image',title:'Nạp ảnh drone mẫu',hint:`Ảnh chụp thẳng mái 4 dốc ở TP.HCM; khung mái ${DEMO_SIZE.width} × ${DEMO_SIZE.length} m.`,done:sourceName==='anh-drone-mai-nha.png'&&!!file,action:{label:'Nạp ảnh',run:()=>void loadDemoImage(),disabled:!!busy}},
  {id:'vision',title:'AI đọc ảnh mái',hint:'Nhận dạng dạng mái, vật cản và số đo in trên ảnh; kỹ sư kiểm tra lại.',done:!!vision&&vision.mode!=='manual',action:{label:'Đọc ảnh',run:()=>void analyze(),disabled:!file||!!busy}},
  {id:'confirm',title:'Áp dụng, dựng mái và xác nhận',hint:'Áp dụng kết quả AI, dựng các mặt mái theo dạng AI nhận ra, kiểm tra vật cản rồi đánh dấu đã kiểm tra.',done:confirmed&&config.roof_faces.length>0,action:!visionApplied?{label:'Áp dụng',run:()=>applyVision(),disabled:!vision||vision.mode==='manual'}:!config.roof_faces.length?{label:'Dựng mái',run:()=>void buildDemoRoof(),disabled:!!busy}:obstacles.some(o=>!o.confirmed&&o.height_assumed&&!o.position_assumed)?{label:'Giữ chiều cao giả định',run:acceptHeights}:unsure?{label:'Duyệt vật',run:confirmSite}:{label:'Xác nhận',run:confirmSite}},
  {id:'sun',title:'Nắng và bóng che 3D',hint:'Kéo thời gian trong ngày để xem bóng bồn nước, dàn nóng.',done:step>=2||!!design,action:{label:'Mô phỏng',run:()=>{setSunOpen(true);setStepUnsafe(2);if((scene?.sun.altitude_deg??0)<=5)setPreview({date:now.date,hour:9});map?.easeTo({pitch:58,bearing:-25,duration:700})},disabled:!confirmed}},
  {id:'advisor',title:'Trợ lý đề xuất theo nhu cầu khách',hint:'Khách mẫu: tiền điện 2,5 triệu/tháng, dùng ban ngày 40%, cần giảm chi phí.',done:advisor.rounds.length>0,action:{label:'Điền khách mẫu',run:()=>{setAdvisor({need:'min_cost',customer:{...emptyCustomer(),monthly_bill_vnd:2_500_000,daytime_share_pct:40,notes:'Gia đình 4 người, có người làm việc tại nhà ban ngày'},rounds:[]});setStepUnsafe(3);setSheet('advisor')},disabled:!confirmed}},
  {id:'feedback',title:'Góp ý, trợ lý soạn lại',hint:`Bấm gợi ý “${DEMO_NOTE}”, rồi Soạn lại đề xuất.`,done:advisor.rounds.length>1},
  {id:'apply',title:'Áp dụng và xếp pin lên mái',hint:'Áp dụng kịch bản khuyến nghị; bộ tối ưu xếp tấm và tính sản lượng.',done:!!design&&!stale},
  {id:'electrical',title:'Thiết kế điện, dự toán và báo cáo',hint:'Chuỗi, inverter, bảng vật tư; đưa vào dự toán rồi mở báo cáo.',done:!!electrical,action:{label:'Đến bàn giao',run:()=>void goToStep(4),disabled:!design}},
  {id:'assistant',title:'Hỏi trợ lý về phương án',hint:'Bấm nút Trợ lý ở góc phải, chọn câu gợi ý “Vì sao…”, “Nếu bỏ bồn nước…”, rồi “Dời dàn nóng…”; bấm nút áp dụng ở cuối vì dời vật cản sẽ cần xác nhận và tính lại.',done:chat.some(m=>m.role==='assistant')},
 ]
 // The assistant reads what the engineer sees: the current layout and the estimate as the app computes it.
 function assistantContext(){
  const live=design&&!stale?design:null
  let economicsSummary:Record<string,number|string|null>={}
  if(live){const e=calculateEconomics(economics,live.metrics.estimated_cost_vnd,live.metrics.annual_energy_kwh,live.metrics.peak_power_kwp,{profile:live.month_hour_kwh,latitude:config.latitude});economicsSummary=e.missing.length?{missing:e.missing.slice(0,6).join(', ')}:{total_vnd:Math.round(e.total),payback_years:e.payback===null?null:Math.round(e.payback*10)/10,npv_vnd:Math.round(e.npv)}}
  return {config,panel,obstacles,design:live,economics:economicsSummary,step}
 }
 function runAssistantAction(a:AssistantAction){
  const v=Number(a.params.value)
  if(a.kind==='go_to_step'){void goToStep(Number(a.params.step));return}
  if(a.kind==='run_electrical'){setStepUnsafe(4);setSheet('electrical');return}
  if(a.kind==='run_design'){void generate();return}
  if(a.kind==='set_target_energy')updateConfig('target_energy_kwh_year',v)
  if(a.kind==='set_budget')updateConfig('budget_vnd',v)
  if(a.kind==='set_edge_reserve')updateConfig('layout_edge_reserve_m',v)
  if(a.kind==='set_obstacle'){const {id,...patch}=a.params;updateObs(String(id),patch as Partial<Obstacle>);setSelected(String(id))}
  setNotice(a.kind==='set_obstacle'?`Đã áp dụng: ${a.label}. Kiểm tra vị trí, xác nhận lại vật cản rồi tính lại phương án.`:`Đã áp dụng: ${a.label}. Tính lại phương án để thấy kết quả mới.`)
 }
 const assistantSuggestions=demo&&design?['Vì sao mái này chỉ lắp được bấy nhiêu tấm?','Nếu bỏ bồn nước thì lắp thêm được mấy tấm?','Dời dàn nóng sang phải 1 m']:!design?['Mái này có những vật cản nào?','Tôi cần làm gì để có phương án?']:step===4?['Inverter nào được chọn, có lưu ý gì?','Hoàn vốn bao lâu?','Bóng che ảnh hưởng thế nào?']:['Vì sao chỉ có bấy nhiêu tấm?','Bóng che ảnh hưởng thế nào?','Nếu lùi mép 30 cm thì sao?']
 const reportView=<ProjectReport siteReview={stale?null:siteReview} siteSurvey={siteSurvey} electrical={electrical} config={config} panel={panel} obstacles={obstacles} design={stale?null:design} options={stale?{}:options} objective={objective} verification={stale?null:verification} stress={stale?null:stress} economics={economics} datum={datum} scene={scene} approved={approved} sample={sample} stale={stale} confirmed={confirmed} irradianceSource={irradianceSource} calibration={calibrationRecord}
  aiNote={health?.ai.configured?`AI ${health.ai.model} hỗ trợ đọc ảnh mái; hình học, bố trí và sản lượng do bộ tính toán thực hiện, không do AI tạo ra.`:'Chưa cấu hình AI; dữ liệu do kỹ sư nhập hoặc dữ liệu mẫu.'}/>

 /* ---- Map: finding the house, outlining it, scanning around it ------------------------------------ */
 const activeLayer=mapConfig.layers.find(l=>l.id===base&&l.id!=='street')||mapConfig.layers.find(l=>l.id!=='street')||FALLBACK_MAP.layers[0]
 useEffect(()=>{let on=true;mapApi.config().then(c=>{if(!on||!c.layers.length)return;setMapConfig(c);if(c.layers[0].id==='custom')setBase('custom')}).catch(()=>{});return()=>{on=false}},[])
 useEffect(()=>{if(!map)return;const move=()=>setTilted(map.getPitch()>TILT_3D);map.on('move',move);move();return()=>{map.off('move',move)}},[map])
 useEffect(()=>{if(!map)return;const look=()=>{const z=map.getZoom();setCloseUp(v=>z>=HOUSE_ZOOM||v&&z>=HOUSE_ZOOM-1)},hand=()=>setTouched(true);map.on('zoom',look);map.on('dragstart',hand);map.on('wheel',hand);look();return()=>{map.off('zoom',look);map.off('dragstart',hand);map.off('wheel',hand)}},[map])
 // Sunlight on the roof: the live picture follows the clock, the yearly one is asked once per roof and set of objects.
 const sunKey=useMemo(()=>JSON.stringify([config.latitude,config.longitude,config.north_rotation_deg,config.roof_width_m,config.roof_height_m,config.roof_elevation_m,config.roof_tilt_deg,config.roof_azimuth_deg,config.roof_polygon,config.roof_faces,config.roof_openings,config.annual_irradiance_kwh_m2,config.weather?.annual_ghi_kwh_m2,config.mounting,config.rack_tilt_deg,obstacles.map(o=>[o.x,o.y,o.width_m,o.depth_m,o.height_m,o.rotation_deg,o.base_elevation_m,o.clear_height_m,o.points,o.kind,o.shape])]),[config,obstacles])
 useEffect(()=>{if(!layers.heat||sunMode!=='year'||!hasRoof||!health||sunMap?.key===sunKey)return;const stop=new AbortController(),t=setTimeout(()=>api.sunMap(config,obstacles,stop.signal).then(m=>setSunMap({key:sunKey,map:m})).catch(e=>{if(!stop.signal.aborted){setSunMap({key:sunKey,map:null});setError(e instanceof Error?e.message:'Chưa tính được nắng cả năm.')}}),350);return()=>{clearTimeout(t);stop.abort()}},[layers.heat,sunMode,sunKey,hasRoof,!!health,sunMap?.key])
 const heat=useMemo(()=>!layers.heat||!hasRoof?null:sunMode==='now'?paintNow(scene,config):paintYear(sunMap?.map??null,config),[layers.heat,hasRoof,sunMode,scene,sunMap,config.roof_width_m,config.roof_height_m])
 function toggleHeat(){if(!layers.heat&&(scene?.sun.altitude_deg??0)<=0)setSunMode('year');setLayers(l=>({...l,heat:!l.heat}))}
 // Building outlines follow the view; the open service is asked once per place, not on every pan.
 const askedAt=useRef<LngLat|null>(null)
 useEffect(()=>{if(!map)return;let timer=0;const look=()=>{clearTimeout(timer);timer=window.setTimeout(()=>{if(map.getZoom()<17.5)return;const c=map.getCenter(),at:LngLat=[c.lng,c.lat],last=askedAt.current;if(last){const d=toEN(last,at);if(Math.hypot(d.x,d.y)<70)return}void loadBuildings(at)},900)}
  map.on('moveend',look);look();return()=>{clearTimeout(timer);map.off('moveend',look)}},[map])
 async function loadBuildings(at:LngLat){askedAt.current=at;try{const r=await mapApi.buildings(at[1],at[0],110);if(askedAt.current===at)setBuildings(r.buildings);return r.buildings}catch{if(askedAt.current===at)askedAt.current=null;return []}}
 // The provider says when its picture was taken: an old picture may miss a new storey or tank.
 const infoKey=hasRoof?`${config.latitude.toFixed(4)},${config.longitude.toFixed(4)}`:pin?`${pin[1].toFixed(4)},${pin[0].toFixed(4)}`:''
 useEffect(()=>{setImagery(null);if(!infoKey||!activeLayer.dated)return;const stop=new AbortController(),[lat,lon]=infoKey.split(',').map(Number);void imageryInfo([lon,lat],stop.signal).then(v=>{if(!stop.signal.aborted)setImagery(v)});return()=>stop.abort()},[infoKey,activeLayer.id])
 // Satellite cut-out of the roof, used as the roof's surface in 3D when there is no drone photo.
 const frameKey=`${config.latitude}|${config.longitude}|${config.north_rotation_deg}|${config.roof_width_m}|${config.roof_height_m}`
 useEffect(()=>{if(!hasRoof||referenceImage||!tilted)return;let on=true;const frame:FrameRef=config;if(groundPhoto&&sameFrame(groundPhoto.frame,frame))return
  const t=setTimeout(()=>captureGround(activeLayer,centreOf(frame),frame.roof_width_m,frame.roof_height_m,frame.north_rotation_deg,1000).then(g=>{if(on)setGroundPhoto({frame,url:g.dataUrl})}).catch(()=>{}),400);return()=>{on=false;clearTimeout(t)}},[frameKey,hasRoof,referenceImage,tilted,activeLayer.id])
 // The same for the neighbours: one wider square, shown on their roofs.
 const wantsAround=hasRoof&&tilted&&placed0(config)&&obstacles.some(o=>o.scope==='neighbor'&&!o.kind)
 useEffect(()=>{if(!wantsAround)return;let on=true;const frame:FrameRef=config,side=pictureSide(frame);if(aroundPhoto&&sameFrame(aroundPhoto.frame,frame))return
  const t=setTimeout(()=>captureGround(activeLayer,centreOf(frame),side,side,frame.north_rotation_deg,Math.min(1800,Math.round(side*14))).then(g=>{if(on)setAroundPhoto({frame,url:g.dataUrl,side})}).catch(()=>{}),500);return()=>{on=false;clearTimeout(t)}},[frameKey,wantsAround,activeLayer.id])
 // Typical-year weather replaces the clear-sky assumption as soon as the site is known, before anything is laid out.
 const weatherAsked=useRef('')
 useEffect(()=>{const key=`${config.latitude.toFixed(2)},${config.longitude.toFixed(2)}`;if(!health||!hasRoof||config.weather||designState||weatherAsked.current===key)return
  const t=setTimeout(async()=>{weatherAsked.current=key;const plane=mainPlane(config),base=config.yield_losses||defaultLosses()
   try{const r=await api.weather({latitude:config.latitude,longitude:config.longitude,tilt_deg:Math.min(60,Math.max(0,plane.tilt)),azimuth_deg:((plane.azimuth%360)+360)%360,mounting:plane.mounting,temp_coeff_pct:base.temp_coeff_pct}),losses={...base,temperature_pct:r.losses.temperature_pct}
    setConfig(c=>c.weather||`${c.latitude.toFixed(2)},${c.longitude.toFixed(2)}`!==key?c:{...c,weather:r.weather,annual_irradiance_kwh_m2:r.weather.annual_ghi_kwh_m2,irradiance_reference_tilt_deg:0,irradiance_reference_azimuth_deg:180,yield_losses:losses,performance_ratio:performanceRatio(losses)})
    setIrradianceSource(`${r.weather.source} · ${number(r.weather.annual_ghi_kwh_m2)} kWh/m²/năm (mặt ngang)`);log('Đã tải thời tiết năm điển hình',`${r.weather.source}: ${number(r.weather.annual_ghi_kwh_m2)} kWh/m²/năm tại vị trí công trình.`)
   }catch(e){log('Chưa tải được thời tiết PVGIS',`${e instanceof Error?e.message:''} Đang dùng nắng trời quang; thử lại trong mục Nắng và tổn thất.`,'warn')}},900)
  return()=>clearTimeout(t)},[config.latitude,config.longitude,hasRoof,health?.status,config.weather,!!designState])

 function flyTo(at:LngLat,frame?:FrameRef|null,zoom=20){if(!map)return;const box=map.getContainer(),fit=frame?Math.log2(Math.max(160,Math.min(box.clientWidth-(sheet?Math.min(780,box.clientWidth*.58)+270:560),box.clientHeight-220))/(Math.max(frame.roof_width_m,frame.roof_height_m)*1.25)*metresPerDegree(at[1]).lon*360/512):zoom
  map.flyTo({center:at,zoom:Math.min(21.6,Math.max(3,fit)),bearing:0,pitch:0,duration:window.matchMedia('(prefers-reduced-motion: reduce)').matches?0:Math.min(3400,1200+120*Math.abs(map.getZoom()-(frame?fit:zoom))),essential:true})}
 // A reopened project starts framed on its roof; an open sheet pushes the roof into the part of the map still visible.
 // A roof from a photo, a file or a restored version may sit far from the current view.
 const roofSpot=hasRoof?`${config.latitude.toFixed(4)},${config.longitude.toFixed(4)}`:''
 useEffect(()=>{if(!map||!roofSpot)return;const c=map.getCenter(),d=toEN([c.lng,c.lat],centreOf(config));if(first.current||map.getZoom()<17||Math.hypot(d.x,d.y)>200)flyTo(centreOf(config),config);first.current=false},[map,roofSpot])
 useEffect(()=>{if(!map)return;const wide=map.getContainer().clientWidth;if(wide<=900)return;map.easeTo({padding:sheet?{left:250,right:Math.min(780,wide*.58),top:0,bottom:0}:{left:0,right:0,top:0,bottom:0},...(sheet&&hasRoof?{center:centreOf(config)}:{}),duration:350})},[map,!!sheet])
 const first=useRef(true)
 // Photos and drawings carry no position: the roof waits at the default spot until an address is searched.
 const placed=!hasRoof?!!pin:sample||Math.abs(config.latitude-DEFAULT_CONFIG.latitude)>1e-6||Math.abs(config.longitude-DEFAULT_CONFIG.longitude)>1e-6
 function goHome(){if(hasRoof)flyTo(centreOf(config),config);else if(pin)flyTo(pin)}
 function pickTool(next:Tool){setFly(null);const drawing=next!=='select';if(drawing){setSheet(null);if(map&&(map.getPitch()>.5||next==='box'&&Math.abs(map.getBearing())>.5))map.easeTo({pitch:0,...(next==='box'?{bearing:0}:{}),duration:450})}
  if(next==='panel'&&(!design||stale)){setNotice(design?'Cập nhật phương án trước khi thêm hoặc bớt tấm.':'Xếp tấm pin trước, rồi mới thêm hoặc bớt từng tấm.');return}
  if(next==='box'&&map&&map.getZoom()<17){setNotice('Tìm căn nhà hoặc phóng to tới nơi thấy rõ mái nhà trước.');document.querySelector<HTMLInputElement>('.ed-search input')?.focus();return}
  setToolState(next);if(drawing&&next!=='panel')setSelected(null)}
 async function findPlace(f:Found){setSample(false);const at:LngLat=[f.longitude,f.latitude];setPin(at);setTool0();flyTo(at,null,f.exact?20:18)
  if(!hasRoof)setConfig(c=>({...c,latitude:Math.round(f.latitude*1e7)/1e7,longitude:Math.round(f.longitude*1e7)/1e7,project_name:c.project_name==='Dự án mới'?f.label.slice(0,80):c.project_name,...(c.weather?{weather:null}:{})}))
  const found=await loadBuildings(at),own=found.find(b=>b.contains)
  if(hasRoof)setNotice('Đang xem vị trí mới. Khoanh mái ở đây để chuyển dự án sang căn nhà này.')
  else setNotice(own?'Đã thấy nền căn nhà này trên bản đồ (viền vàng). Bấm vào để dùng, hoặc kéo khung quanh mái.':f.exact?'Đây là vị trí bạn tìm. Kéo một khung quanh mái nhà.':'Địa chỉ này chỉ tới con đường. Tìm đúng căn nhà trên ảnh rồi kéo khung quanh mái.')
  if(!hasRoof&&!own&&f.exact)setToolState('box')}
 function setTool0(){setToolState('select');setSelected(null);setFly(null)}
 /** A roof outline in map coordinates becomes the drawing: frame aligned with the house, scale from the map. */
 async function applyRing(ring:LngLat[],source:string,height?:number|null,known:Building[]=buildings){const {frame,polygon}=frameFromRing(ring)
  if(ringArea(polygon)<4){setError('Khung này quá nhỏ để là một mái nhà.');return}
  if(Math.max(frame.roof_width_m,frame.roof_height_m)>MAX_ROOF_SIDE_M){setError(`Mái tối đa ${MAX_ROOF_SIDE_M} m mỗi cạnh. Chia khu mái lớn thành nhiều phần.`);return}
  const shift=toEN(centreOf(config),centreOf(frame)),far=hasRoof&&Math.hypot(shift.x,shift.y)>60,moved=!hasRoof||far?[]:carryObstacles(config,frame,obstacles).map(o=>({...o,confirmed:false}))
  const next:Config={...config,...frame,roof_polygon:polygon,roof_faces:[],roof_openings:[],roof_tilt_deg:0,dimensions_source:'reference',dimensions_verified:false,calibration_reference_m:null,measurement_image_width_px:frame.roof_width_m*100,measurement_image_height_px:frame.roof_height_m*100,geometry_confirmed:false,...(height?{roof_elevation_m:Math.round(height*10)/10}:{}),...(far||!hasRoof?{weather:null}:{})}
  try{await api.validateProject(next,panel,moved)}catch(e){setError(e instanceof Error?e.message:'Biên mái không hợp lệ; hãy khoanh lại.');return}
  remember();inputSequence.current++;setConfig(next);setObstacles(moved);setSample(false);setFile(null);setImage(null);setReferenceImage(null);setCalibrationRecord(null);setSourceName('');setVision(null);aiOutline.current=null
  if(far){setDesignState(null);setOptions({});setRepair(null)}
  setPin(null);setToolState('select');setSelected('roof');setScanned(false);setStepUnsafe(1);setError('')
  setNotice(`Mái ${number(frame.roof_width_m)} × ${number(frame.roof_height_m)} m, ${number(ringArea(polygon))} m². Kéo các góc cho khớp ảnh, bấm số đo để nhập chiều dài thật.`)
  log('Khoanh mái trên bản đồ',`${source} · ${polygon.length} góc · ${number(frame.roof_width_m)} × ${number(frame.roof_height_m)} m. Tỷ lệ theo ảnh vệ tinh, cần đối chiếu số đo thật.`,'warn')
  flyTo(centreOf(frame),frame)
  if(mapConfig.reader)await readInto(next,moved,'all',known,height!=null)}
 /** One look at the satellite picture around this roof: its planes, what stands on it, trees and neighbours. */
 async function readInto(c:Config,have:Obstacle[],what:'all'|'roof'|'objects'|'trees'|'houses',known:Building[]=buildings,keepHeight=false){setBusy('Đọc mái và khu vực xung quanh')
  try{const side=pictureSide(c),ground=await captureGround(activeLayer,centreOf(c),side,side,c.north_rotation_deg,Math.round(side/.15)),own=known.filter(b=>!ringContains(b.ring,centreOf(c))),r=await mapApi.read({image_data_url:ground.dataUrl,width_m:side,roof:outerRoof(c).map(toPct(c,side)),houses:housesInPicture(c,side,own)})
   const all=what==='all',eave=keepHeight||!r.roof_height_m?c.roof_elevation_m:r.roof_height_m,faces=all||what==='roof'?readFaces(r,c,side,eave):[],same=(a:Obstacle)=>(b:Obstacle)=>a.scope===b.scope&&Math.hypot(a.x+a.width_m/2-b.x-b.width_m/2,a.y+a.depth_m/2-b.y-b.depth_m/2)<Math.max(1,Math.min(a.width_m,b.width_m)*.5)
   const things=all||what==='objects'?readObjects(r,c,side):[],trees=all||what==='trees'?nearest(c,readTrees(r,c,side),16,18).map((o,i)=>({...o,label:`Cây ${i+1}`})):[],houses=all||what==='houses'?nearest(c,readHouses(r,c,side,own),24,18):[]
   const fresh=[...things,...houses,...trees].filter(o=>!have.some(same(o))).slice(0,Math.max(0,100-have.length)),list=[...have,...fresh]
   let next:Config={...c,...(all||what==='roof'?{roof_elevation_m:eave,...(faces.length?{roof_faces:faces}:{})}:{}),geometry_confirmed:false}
   try{await api.validateProject(next,panel,list)}catch{next={...next,roof_faces:c.roof_faces}}
   setConfig(next);setObstacles(list);if(all)setScanned(true)
   const built=next.roof_faces===c.roof_faces?0:faces.length,n=(f:(o:Obstacle)=>boolean)=>fresh.filter(f).length,parts=[built?`${built} mặt mái dốc`:all||what==='roof'?'mái bằng':'',...([[n(o=>o.scope==='roof'),'vật trên mái'],[n(isTreeKind),'cây'],[n(o=>o.scope==='neighbor'&&!isTreeKind(o)),'nhà bên']] as const).map(([k,name])=>k?`${k} ${name}`:'')].filter(Boolean)
   setNotice(`${parts.length?`Đọc được từ ảnh: ${parts.join(', ')}.`:'Không thấy thêm vật nào trên ảnh.'} Chiều cao là ước tính. Bấm 3D để xem, kéo để sửa.`)
   log('Đọc ảnh vệ tinh',`${parts.join(', ')||'Không có vật mới'}. Hướng dốc và chiều cao do mô hình ước tính, cần kỹ sư xem lại.`,'warn')
  }catch(e){setNotice('Đã có biên mái. Chưa đọc được mặt mái và khu vực xung quanh; bấm Quét xung quanh để thử lại.');log('Chưa đọc được ảnh vệ tinh',e instanceof Error?e.message:'','warn')}}
 /** Mapped outlines sit metres off the picture in most places: move them onto the roofs that are seen. */
 async function alignBuildings(at:LngLat,list:Building[]):Promise<Building[]>{if(!mapConfig.reader||!list.length)return list
  try{const side=112,f=squareFrame(at,side),ground=await captureGround(activeLayer,at,side,side,0,Math.round(side/.15)),r=await mapApi.read({image_data_url:ground.dataUrl,width_m:side,houses:housesInPicture(f,side,list)})
   const moved=new Map(r.houses.filter(h=>h.id&&h.seen>.45).map(h=>[h.id,h.ring.map(p=>pctToLngLat(f,side,p))])),next=list.map(b=>{const ring=moved.get(b.id);return ring?{...b,ring,contains:ringContains(ring,at)}:b});setBuildings(next);return next}catch{return list}}
 /** Box around a roof: trace the edge inside it; fall back to the mapped footprint, then to the box itself. */
 async function outlineInBox(box:LngLat[]){await action('Dò đường biên mái',async()=>{
  const lons=box.map(p=>p[0]),lats=box.map(p=>p[1]),centre:LngLat=[(Math.min(...lons)+Math.max(...lons))/2,(Math.min(...lats)+Math.max(...lats))/2],half=toEN(centre,[Math.max(...lons),Math.max(...lats)]),W=half.x*2,H=half.y*2
  if(Math.max(W,H)>MAX_ROOF_SIDE_M)throw new Error(`Khung rộng ${number(Math.max(W,H))} m. Mái tối đa ${MAX_ROOF_SIDE_M} m mỗi cạnh: phóng to rồi kéo khung sát căn nhà.`)
  const pad=1.4,toLL=(x:number,y:number):LngLat=>{const m=metresPerDegree(centre[1]);return [centre[0]+x/m.lon,centre[1]+y/m.lat]}
  let ring:LngLat[]|null=null,source=''
  if(mapConfig.reader)try{const side=Math.min(220,Math.max(96,Math.ceil(Math.max(W,H)+30))),f=squareFrame(centre,side),ground=await captureGround(activeLayer,centre,side,side,0,Math.round(side/.15)),r:Reading=await mapApi.read({image_data_url:ground.dataUrl,width_m:side,at:lngLatToPct(f,side,centre)})
   const found=r.outline?.map(p=>pctToLngLat(f,side,p)),en=found?.map(p=>toEN(centre,p))
   // Its outline must fill the box and stay near it: a whole row of houses is not the roof that was asked for.
   if(found&&en){const share=ringArea(en)/(W*H),out=Math.max(...en.map(p=>Math.max(Math.abs(p.x)-W/2,Math.abs(p.y)-H/2)));if(share>.3&&share<1.25&&out<Math.max(1.5,Math.min(W,H)*.2)){ring=found;source='Mô hình đọc mái trên ảnh vệ tinh'}}}catch{}
  if(!ring)try{const ground=await captureGround(activeLayer,centre,W*pad,H*pad,0,1000),edge=(1-1/pad)*50
   const r=await api.trace({image_data_url:ground.dataUrl,method:'grabcut',rect:[edge,edge,100/pad,100/pad],regularize:'orthogonal',detail:.006,straighten:false})
   const pts=r.polygon_image_pct.map(p=>({x:(p.x/100-.5)*W*pad,y:(.5-p.y/100)*H*pad})),share=ringArea(pts)/(W*H)
   if(pts.length>=3&&pts.length<=40&&share>.35&&share<1.05){ring=pts.map(p=>toLL(p.x,p.y));source='Tự dò theo màu mái trên ảnh vệ tinh'}}catch{}
  if(!ring){const near=buildings.find(b=>{const c=b.ring.reduce((s,p)=>[s[0]+p[0]/b.ring.length,s[1]+p[1]/b.ring.length],[0,0]);return ringContains(box,c as LngLat)&&b.area_m2>W*H*.35});if(near){ring=near.ring;source='Nền nhà từ OpenStreetMap'}}
  if(!ring){ring=box;source='Khung chữ nhật bạn kéo (chưa dò được biên)'}
  await applyRing(ring,source)})}
 function useBuilding(b:Building){const d=toEN(centreOf(config),b.ring[0]);if(!hasRoof||Math.hypot(d.x,d.y)>60||ringContains(b.ring,centreOf(config))){void action('Lấy nền nhà và đọc mái',async()=>{const list=await alignBuildings(centreOfRing(b.ring),buildings),own=list.find(v=>v.id===b.id)??b;await applyRing(own.ring,'Nền nhà từ OpenStreetMap'+(own===b?'':', đã nắn theo ảnh'),b.height_m,list)});return}
  remember();const o=neighbourFrom(b);setObstacles(a=>[...a,o]);setSelected(o.id);setConfig(c=>({...c,geometry_confirmed:false}));setNotice('Đã thêm nhà bên cạnh. Nhập số tầng để tính bóng cho đúng.')}
 function neighbourFrom(b:Building):Obstacle{const at=toEN(centreOf(config),b.ring[0]);return {id:crypto.randomUUID(),label:(b.name||`Nhà phía ${directionName(Math.round((Math.atan2(at.x,at.y)*180/Math.PI+360)%360)).replace(/ \(.*/,'')}`).slice(0,60),height_m:b.height_m??6.6,floors:b.height_m?Math.max(1,Math.round(b.height_m/3.3)):2,scope:'neighbor',source:'manual',confidence:.6,confirmed:false,height_assumed:b.height_m==null,...polygonObstacle(b.ring.map(p=>lngLatToFrame(config,p)))} as Obstacle}
 const already=(o:Obstacle)=>obstacles.some(v=>v.scope===o.scope&&Math.hypot(v.x+v.width_m/2-o.x-o.width_m/2,v.y+v.depth_m/2-o.y-o.depth_m/2)<Math.max(1.5,Math.min(v.width_m,o.width_m)*.5))
 const gapToRoof=(o:Obstacle)=>gapTo(config,o)
 async function foundTrees():Promise<Obstacle[]>{const S=Math.max(config.roof_width_m,config.roof_height_m)+44,ground=await captureGround(activeLayer,centreOf(config),S,S,config.north_rotation_deg,Math.min(1400,Math.round(S*14))),ox=(S-config.roof_width_m)/2,oy=(S-config.roof_height_m)/2
  const r=await mapApi.trees({image_data_url:ground.dataUrl,width_m:S,exclude:outerRoof(config).slice(0,50).map(p=>({x:(p.x+ox)/S*100,y:100-(p.y+oy)/S*100}))})
  return r.trees.map(t=>{const d=Math.round(t.crown_diameter_m*10)/10;return {id:crypto.randomUUID(),label:'Cây xanh',kind:'tree_round',x:r3(t.x_pct/100*S-ox-d/2),y:r3((1-t.y_pct/100)*S-oy-d/2),width_m:d,depth_m:d,height_m:treeHeight(d),scope:'neighbor' as const,shape:'ellipse' as const,source:'manual' as const,confidence:.6,confirmed:false,height_assumed:true}}).filter(o=>o.width_m>=1.6&&gapToRoof(o)<16).sort((a,b)=>b.height_m-gapToRoof(b)*.5-a.height_m+gapToRoof(a)*.5).slice(0,14).map((o,i)=>({...o,label:`Cây ${i+1}`}))}
 function foundNeighbours(list:Building[]):Obstacle[]{const roof=outerRoof(config);return list.filter(b=>!ringContains(b.ring,centreOf(config))).map(neighbourFrom).filter(o=>gapToRoof(o)<22&&!insideRing(roof,{x:o.x+o.width_m/2,y:o.y+o.depth_m/2})).sort((a,b)=>gapToRoof(a)-gapToRoof(b)).slice(0,14)}
 async function scanAround(what:'all'|'trees'|'houses'='all'){if(!hasRoof)return;setFly(null);if(!placed){setNotice('Mái này chưa có vị trí thật. Tìm địa chỉ, đưa mái tới đúng chỗ rồi mới quét cây và nhà xung quanh.');return}
  if(mapConfig.reader){await action('Đọc ảnh vệ tinh',async()=>{const c=centreOf(config),d=askedAt.current?toEN(askedAt.current,c):{x:999,y:0},list=buildings.length&&Math.hypot(d.x,d.y)<60?buildings:await loadBuildings(c);remember();await readInto(config,obstacles,what,list,true)});return}
  await action('Quét cây và nhà xung quanh',async()=>{const notes:string[]=[]
  const [trees,houses]=await Promise.all([what==='houses'?[]:foundTrees().catch(()=>{notes.push('chưa đọc được ảnh vệ tinh để tìm cây');return [] as Obstacle[]}),what==='trees'?[]:(async()=>{const c=centreOf(config),d=askedAt.current?toEN(askedAt.current,c):{x:999,y:0},list=buildings.length&&Math.hypot(d.x,d.y)<60?buildings:await loadBuildings(c);if(!list.length)notes.push('bản đồ mở chưa có nền nhà quanh đây');return foundNeighbours(list)})()])
  const room=Math.max(0,100-obstacles.length),fresh=[...houses,...trees].filter(o=>!already(o)).slice(0,room);setScanned(true)
  if(fresh.length){remember();setObstacles(a=>[...a,...fresh]);setConfig(c=>({...c,geometry_confirmed:false}));setSelected(null)}
  const t=fresh.filter(o=>o.kind).length,h=fresh.length-t
  setNotice(fresh.length?`Đã thêm ${t} cây và ${h} nhà. Chiều cao là giả định: chỉnh những vật gần mái, còn lại có thể giữ.`:`Không thêm vật nào${notes.length?`: ${notes.join('; ')}`:'. Có thể đặt cây và nhà bằng tay'}.`)
  log('Quét xung quanh',`${t} cây theo ảnh vệ tinh, ${h} nền nhà từ OpenStreetMap. Chiều cao chưa đo, ghi là giả định.`,'warn')})}
 function readAgain(what:'roof'|'objects'){setFly(null);remember();void action('Đọc ảnh vệ tinh',()=>readInto(config,obstacles,what,buildings,what!=='roof'))}
 /** AI reads the satellite cut-out of this roof and proposes the objects standing on it. */
 async function aiRoofObjects(){setFly(null);if(!placed){setNotice('Tìm địa chỉ và đưa mái tới đúng căn nhà trước, để AI đọc đúng ảnh vệ tinh.');return}if(accountIdentity()==='guest'){setNotice('Đăng nhập (góc trên bên phải) để dùng AI đọc ảnh. Đặt vật cản bằng tay thì không cần tài khoản.');return}await action('AI tìm vật cản trên mái',async()=>{const m=Math.max(2,Math.max(config.roof_width_m,config.roof_height_m)*.08),W=config.roof_width_m+2*m,H=config.roof_height_m+2*m,ground=await captureGround(activeLayer,centreOf(config),W,H,config.north_rotation_deg,1400)
  const v=await api.analyze(await dataUrlToFile(ground.dataUrl,'mai-nha-ve-tinh.jpg'),[],'drone',{...config,roof_width_m:0,roof_height_m:0})
  if(v.mode==='manual')throw new Error('Máy chủ chưa cấu hình AI đọc ảnh. Đặt vật cản bằng tay trong mục này.')
  const box=v.roof_polygon_image_pct?.length?v.roof_polygon_image_pct:[{x:0,y:0},{x:100,y:100}],x0=Math.min(...box.map(p=>p.x)),x1=Math.max(...box.map(p=>p.x)),y0=Math.min(...box.map(p=>p.y)),y1=Math.max(...box.map(p=>p.y))
  // Object boxes are relative to the outline the reader found; put them back on the picture, then on this roof.
  const items=v.obstacles.map(o=>({...o,x_pct:((x0+o.x_pct/100*(x1-x0))/100*W-m)/config.roof_width_m*100,y_pct:((100-y1+o.y_pct/100*(y1-y0))/100*H-m)/config.roof_height_m*100,width_pct:o.width_pct/100*(x1-x0)/100*W/config.roof_width_m*100,depth_pct:o.depth_pct/100*(y1-y0)/100*H/config.roof_height_m*100}))
  const merged=mergeReading(obstacles,draftsFromVision(items,config.roof_width_m,config.roof_height_m,v.mode as Obstacle['source'],String(Date.now())));remember();setObstacles(merged.objects);setVision(v);setConfig(c=>({...c,geometry_confirmed:false}));setSelected(reviewQueue(merged.objects)[0]?.id||null)
  setNotice(merged.added?`AI đặt ${merged.added} vật lên mái. Duyệt từng vật ở cột bên phải.`:'AI không thấy vật cản rõ ràng trên mái. Ảnh vệ tinh chỉ thấy vật từ khoảng 1 m.');log('AI đọc ảnh vệ tinh',`${merged.added} vật mới, chờ kỹ sư duyệt.`,'warn')})}
 /** Slides or turns the roof with everything on it; trees and neighbours keep their place on the ground,
  * and are left behind when the roof goes to another site. */
 function moveHouse(dx:number,dy:number,turn:number){remember();const [lon,lat]=frameToLngLat(config,{x:config.roof_width_m/2+dx,y:config.roof_height_m/2+dy}),next:Config={...rotateHouse(config,config.north_rotation_deg+turn),latitude:Math.round(lat*1e7)/1e7,longitude:Math.round(lon*1e7)/1e7,geometry_confirmed:false},around=new Map(carryObstacles(config,next,obstacles.filter(o=>o.scope==='neighbor')).map(o=>[o.id,o]))
  setConfig(next);const far=Math.hypot(dx,dy)>60;if(far)setScanned(false)
  setObstacles(a=>a.filter(o=>!far||o.scope==='roof').map(o=>({...(around.get(o.id)??o),confirmed:false})));setDesignState(d=>d&&{...d,snapshot:{...d.snapshot,config:{...d.snapshot.config,latitude:next.latitude,longitude:next.longitude,north_rotation_deg:next.north_rotation_deg}}})}
 function bringRoofHere(){if(!pin)return;const p=lngLatToFrame(config,pin);moveHouse(p.x-config.roof_width_m/2,p.y-config.roof_height_m/2,0);setPin(null);setToolState('move-house');setNotice('Đã đưa mái tới đây. Kéo và xoay cho khớp căn nhà trên ảnh.')}
 const slots=useMemo(()=>tool==='panel'?ghostSlots(design,scene,config,obstacles):[],[tool,design,scene,config,obstacles])
 function addPanel(s:Slot){if(!design||stale)return;void commitPanels([...design.panels,{...s,id:'m-'+crypto.randomUUID().slice(0,8),annual_energy_kwh:0,shading_loss_pct:0,preserved:false}],'thêm 1 tấm')}
 function closeSheet(){setSheet(null);setHighlightedStress(null);if(step===4)setStepUnsafe(3)}
 const openSheet=(id:SheetId)=>{setFly(null);setToolState('select');if(['electrical','finance','handover'].includes(id)){if(!design){setNotice('Xếp tấm pin trước, rồi mở phần này.');return}setStepUnsafe(4)}setSheet(id)}

 /* ---- What the engineer should do next, in one button ---------------------------------------------- */
 const openReviews=obstacles.filter(o=>!o.confirmed&&(o.height_assumed||o.position_assumed)).length
 const next=!hasRoof?(pin||closeUp?{label:'Khoanh mái nhà',icon:'crop',run:()=>pickTool('box')}:{label:'Tìm căn nhà',icon:'search',run:()=>document.querySelector<HTMLInputElement>('.ed-search input')?.focus()})
  :!design&&!scanned&&placed&&!obstacles.some(o=>o.scope==='neighbor')?{label:'Quét xung quanh',icon:'tree',run:()=>void scanAround()}
  :!confirmed?{label:unsure?`Duyệt ${unsure} vật AI đặt`:'Xác nhận mặt bằng',icon:'check',run:confirmSite}
  :!design?{label:'Xếp tấm pin',icon:'grid',run:()=>void generate(),server:true}
  :stale?{label:'Cập nhật, giữ tấm cũ',icon:'history',run:()=>void repairDesign(),server:true}
  :sheet==='handover'?{label:'Xuất báo cáo',icon:'file',run:()=>setShowReport(true)}
  :{label:'Kiểm tra và bàn giao',icon:'shield',run:()=>openSheet('handover')}
 const money1=useMemo(()=>design&&!stale?calculateEconomics(economics,design.metrics.estimated_cost_vnd,design.metrics.annual_energy_kwh,design.metrics.peak_power_kwp,{profile:design.month_hour_kwh,latitude:config.latitude}):null,[design,stale,economics,config.latitude])
 const saving=money1&&!money1.missing.length&&money1.rows[1]?money1.rows[1].saving+money1.rows[1].exportRevenue:null
 const useYear=economics.monthly_use_kwh?economics.monthly_use_kwh*12:config.target_energy_kwh_year||null,offset=design&&useYear?design.metrics.annual_energy_kwh/useYear*100:null
 const power=useMemo(()=>powerNow(stale?null:design,scene,config,panel.power_w),[design,stale,scene,config,panel.power_w])
 const sunUp=(scene?.sun.altitude_deg??0)>0,dayHour=sunUp?hour:9
 const panelPicked=selected?.startsWith('panel:')?design?.panels.find(p=>'panel:'+p.id===selected)??null:null
 const roofPicked=selected==='roof'||!!selected?.startsWith('face:')
 const editable=!sheet&&!busy&&!tilted
 const inspector=<GeometryInspector config={config} obstacles={[]} selected={null} onSelect={setSelected} onPatch={updateObs} onConfig={updateConfig} onGeometry={patchGeometry} onUndo={()=>undo()} onRedo={()=>undo(true)} onDuplicate={duplicateObstacle} onDelete={deleteObstacle}/>
 const tools=(list:[Tool,string,string,string?][])=><div className="ed-tools">{list.map(([id,label,icon,key])=><MenuItem key={id} icon={icon} hint={key} onClick={()=>pickTool(id)}>{label}</MenuItem>)}</div>
 const presetTools=(kinds:AssetKind[],key?:Record<string,string>)=>tools(kinds.map(k=>[`place:${k}` as Tool,PRESETS.find(p=>p.kind===k)!.label.replace('Nhà 1 tầng','Nhà bên cạnh'),k.startsWith('tree')?'tree':['house','tower','wall'].includes(k)?'building':'cube',key?.[k]]))
 const count=(f:(o:Obstacle)=>boolean)=>obstacles.filter(f).length,isTree=isTreeKind
 const siteRows:{id:string;icon:string;title:string;value:string;need?:boolean;body:ReactNode}[]=[
  {id:'roof',icon:'roof',title:'Mái nhà',value:hasRoof?`${number(ringArea(outerRoof(config)))} m² · cao ${number(config.roof_elevation_m)} m`:'Chưa khoanh',body:<>{tools([['box','Kéo khung, tự dò biên','crop','A'],['roof','Vẽ từng góc','pen','R'],...(hasRoof?[['face','Phần mái cao hoặc thấp hơn','layers','F'],['opening','Giếng trời, khoảng trống','minus','O'],['move-house','Di chuyển, xoay cả mái','move','P']] as [Tool,string,string,string][]:[])])}{hasRoof&&<><MenuItem icon="settings" onClick={()=>{setFly(null);setSelected('roof')}}>Độ cao, độ dốc, dạng mái</MenuItem>{mapConfig.reader&&<MenuItem icon="sparkles" disabled={!!busy||!placed} onClick={()=>readAgain('roof')}>Tự đọc các mặt mái dốc</MenuItem>}</>}<hr/><MenuItem icon="upload" onClick={()=>{setFly(null);setStepUnsafe(0)}}>Dùng ảnh drone hoặc bản vẽ</MenuItem></>},
  {id:'objects',icon:'cube',title:'Vật cản trên mái',value:count(o=>o.scope==='roof')?`${count(o=>o.scope==='roof')} vật`:'Chưa có',body:<>{mapConfig.reader&&<MenuItem icon="sparkles" disabled={!!busy||!hasRoof||!placed} onClick={()=>readAgain('objects')}>Tự tìm vật trên mái</MenuItem>}<MenuItem icon="sparkles" disabled={!!busy||!hasRoof||!health?.ai.configured} onClick={()=>void aiRoofObjects()}>{mapConfig.reader?'Nhờ AI gọi tên từng vật':'AI tìm trên ảnh vệ tinh'}</MenuItem>{!health?.ai.configured&&!mapConfig.reader&&<p className="ed-note">Máy chủ chưa có khóa AI nên mục này đang tắt.</p>}<hr/>{presetTools(['tank','tank_flat','stair','ac','chimney','skylight','solar_heater','hatch','parapet','vent_turbine','dish','lightning','cooling','sign','drying'],{tank:'B'})}{tools([['object','Hình bất kỳ','pen','C']])}</>},
  {id:'trees',icon:'tree',title:'Cây xanh',value:count(isTree)?`${count(isTree)} cây`:'Chưa có',body:<><MenuItem icon="sparkles" disabled={!!busy||!hasRoof} onClick={()=>void scanAround('trees')}>Tự tìm cây trên ảnh vệ tinh</MenuItem><hr/>{presetTools(['tree_round','tree_cone','tree_palm'],{tree_round:'T'})}<p className="ed-note">Bấm vào giữa tán cây và kéo ra mép để lấy đúng đường kính.</p></>},
  {id:'around',icon:'building',title:'Nhà xung quanh',value:count(o=>o.scope==='neighbor'&&!isTree(o))?`${count(o=>o.scope==='neighbor'&&!isTree(o))} công trình`:'Chưa có',body:<><MenuItem icon="sparkles" disabled={!!busy||!hasRoof} onClick={()=>void scanAround('houses')}>Lấy nền nhà từ bản đồ</MenuItem><hr/>{presetTools(['house','tower','wall','pole'])}</>},
 ]
 const systemRows:typeof siteRows=[
  {id:'need',icon:'bolt',title:'Nhu cầu điện',value:useYear?`${number(useYear)} kWh/năm`:'Không bắt buộc',body:<div className="ed-form"><Field label="Điện dùng mỗi tháng" value={economics.monthly_use_kwh??0} min={0} max={1e6} step={10} unit="kWh" onChange={v=>{setEconomics(e=>({...e,monthly_use_kwh:v||null,monthly_bill_vnd:null}));updateConfig('target_energy_kwh_year',v?Math.round(v*12):null)}}/><MoneyInput label="Hoặc tiền điện mỗi tháng" value={economics.monthly_bill_vnd??null} onChange={v=>setEconomics(e=>({...e,monthly_bill_vnd:v||null,monthly_use_kwh:null}))}/><Field label="Điện muốn hệ tạo ra mỗi năm" value={config.target_energy_kwh_year??0} min={0} max={1e7} step={100} unit="kWh" help="Để tính phương án ít tấm nhất vẫn đủ nhu cầu." onChange={v=>updateConfig('target_energy_kwh_year',v||null)}/></div>},
  {id:'panel',icon:'grid',title:'Tấm pin',value:`${panel.manufacturer} ${panel.power_w} W`,body:<div className="ed-form"><PanelPicker panel={panel} onChange={setPanel}/><div className="field-grid"><Field label="Công suất" value={panel.power_w} min={1} max={2000} unit="W" onChange={v=>setPanel(p=>({...p,power_w:v}))}/><MoneyInput label="Giá một tấm" value={panel.price_vnd} min={1} onChange={v=>{if(v)setPanel(p=>({...p,price_vnd:v}))}}/><Field label="Rộng" value={panel.width_m} min={.1} max={10} unit="m" onChange={v=>setPanel(p=>({...p,width_m:v}))}/><Field label="Dài" value={panel.height_m} min={.1} max={10} unit="m" onChange={v=>setPanel(p=>({...p,height_m:v}))}/></div></div>},
  {id:'mount',icon:'layers',title:'Cách lắp',value:(config.mounting||'flush')==='flush'?'Sát mái':config.mounting==='tilted_rack'?`Giá nghiêng ${config.rack_tilt_deg??15}°`:'Pin xoay theo nắng',body:<div className="ed-form"><MountingPicker config={config} panel={panel} obstacles={obstacles} onChange={patch=>setConfig(c=>({...c,...patch}))}/></div>},
  {id:'angle',icon:'compass',title:'Hướng xếp',value:config.layout_angle_deg==null?'Tự chọn':`${config.layout_angle_deg}°`,body:<div className="ed-form"><div className="ed-seg"><button type="button" className={config.layout_angle_deg==null?'on':''} onClick={()=>updateConfig('layout_angle_deg',null)}>Tự chọn</button><button type="button" className={config.layout_angle_deg!=null?'on':''} onClick={()=>updateConfig('layout_angle_deg',config.layout_angle_deg??0)}>Nhập góc</button></div>{config.layout_angle_deg!=null&&<Field label="Góc xếp so với cạnh mái" value={config.layout_angle_deg} min={-180} max={180} step={1} unit="°" onChange={v=>updateConfig('layout_angle_deg',v)}/>}<p className="ed-note">Tự chọn sẽ thử xếp ngang, dọc và theo từng cạnh mái.</p></div>},
  {id:'gaps',icon:'ruler',title:'Khoảng cách an toàn',value:`Lùi mép ${m2(config.setback_m)} m${config.fire_code?' · PCCC':''}`,body:<div className="ed-form"><div className="field-grid"><Field label="Lùi mép mái" value={config.setback_m} min={0} max={10} step={.05} unit="m" onChange={v=>updateConfig('setback_m',v)}/><Field label="Cách vật cản" value={config.obstacle_clearance_m} min={0} max={10} step={.05} unit="m" onChange={v=>updateConfig('obstacle_clearance_m',v)}/><Field label="Khe giữa tấm" value={config.panel_gap_m} min={.02} max={5} step={.01} unit="m" onChange={v=>updateConfig('panel_gap_m',v)}/><Field label="Dự phòng sai số" value={config.layout_edge_reserve_m||0} min={0} max={5} step={.05} unit="m" onChange={v=>updateConfig('layout_edge_reserve_m',v)}/></div><label className="check-line"><input type="checkbox" checked={!!config.fire_code} onChange={e=>updateConfig('fire_code',e.target.checked)}/>Theo khuyến cáo PCCC (207/C07-P4): cách lối ra mái 3 m, nhóm tấm tối đa 40 × 40 m</label>{config.fire_code&&<label className="check-line"><input type="checkbox" checked={!!config.parapet} onChange={e=>updateConfig('parapet',e.target.checked)}/>Mái có lan can: cách lan can 2,5 m</label>}</div>},
  {id:'budget',icon:'chart',title:'Ngân sách tấm pin',value:vnd(config.budget_vnd),body:<div className="ed-form"><MoneyInput label="Ngân sách tấm pin" value={config.budget_vnd} onChange={v=>updateConfig('budget_vnd',v??0)}/><p className="ed-note">Chưa gồm inverter, khung, dây và nhân công. Dự toán đầy đủ ở mục Tài chính.</p></div>},
  {id:'weather',icon:'cloud',title:'Nắng và tổn thất',value:config.weather?`${number(config.weather.annual_ghi_kwh_m2)} kWh/m²/năm`:'Tính theo trời quang',body:<div className="ed-form"><YieldSource config={config} disabled={!!busy||!health} onLog={log} onConfig={(patch,source)=>{remember();setConfig(c=>({...c,...patch}));if(source)setIrradianceSource(source)}}/>{!config.weather&&<><Field label="Nắng năm trên mặt ngang" value={config.annual_irradiance_kwh_m2} min={1} max={4000} unit="kWh/m²" onChange={v=>{updateConfig('annual_irradiance_kwh_m2',v);setIrradianceSource('Kỹ sư nhập thủ công')}}/>{!config.yield_losses&&<Field label="Hệ số hiệu năng" value={config.performance_ratio} min={.1} max={1} step={.01} onChange={v=>updateConfig('performance_ratio',v)}/>}<details className="face-detail"><summary>Dữ liệu nắng đo trên mặt nghiêng</summary><Field label="Độ dốc mặt đo" value={config.irradiance_reference_tilt_deg??0} min={0} max={60} unit="°" onChange={v=>updateConfig('irradiance_reference_tilt_deg',v)}/><Field label="Hướng mặt đo" value={config.irradiance_reference_azimuth_deg??180} min={0} max={360} unit="°" onChange={v=>updateConfig('irradiance_reference_azimuth_deg',v)}/></details></>}</div>},
 ]
 const systemTab=step===3||step===4,rows=systemTab?systemRows:siteRows,openRow=rows.find(v=>v.id===fly)
 const steps:[string,boolean,()=>void][]=[['Tìm căn nhà',placed,()=>document.querySelector<HTMLInputElement>('.ed-search input')?.focus()],['Khoanh mái',hasRoof,()=>pickTool('box')],['Quét cây và nhà xung quanh',hasRoof&&(scanned||obstacles.some(o=>o.scope==='neighbor')),()=>void scanAround()],['Xác nhận mặt bằng',hasRoof&&confirmed,confirmSite],['Xếp tấm pin',!!design&&!stale,()=>stale?void repairDesign():void generate()],['Điện và dự toán',!!electrical,()=>openSheet('electrical')],['Kiểm tra và bàn giao',!!approved,()=>openSheet('handover')]]
 const current=steps.findIndex(([,done],i)=>!done&&!(i===0&&hasRoof))
 const placedIn=(o:Obstacle)=>isTree(o)?'tree':o.scope==='neighbor'?'building':'cube'

 const objectPanel=selectedObs&&<section className="ed-panel-box" key={selectedObs.id}><header><Icon name={placedIn(selectedObs)} size={17}/><input className="ed-title" aria-label="Tên vật thể" value={selectedObs.label} maxLength={60} onChange={e=>updateObs(selectedObs.id,{label:e.target.value})}/><button type="button" className="ed-x" aria-label="Bỏ chọn" onClick={()=>setSelected(null)}><Icon name="close" size={15}/></button></header>
  <label className="field"><span>Loại</span><select value={selectedObs.kind||''} onChange={e=>updateObs(selectedObs.id,withKind(selectedObs,e.target.value))}><option value="">Khác</option>{PRESETS.filter((p,i,a)=>p.scope===selectedObs.scope&&a.findIndex(q=>q.kind===p.kind)===i).map(p=><option key={p.kind} value={p.kind}>{p.kind==='house'?'Nhà':p.label}</option>)}</select></label>
  {selectedObs.scope==='neighbor'&&!isTree(selectedObs)&&!['wall','pole'].includes(selectedObs.kind||'')&&<Field live label="Số tầng" value={selectedObs.floors??Math.max(1,Math.round(selectedObs.height_m/3.3))} min={1} max={100} step={1} unit="tầng" onChange={v=>updateObs(selectedObs.id,{floors:v,height_m:Math.round(v*33)/10})}/>}
  <div className="ed-height"><Field live label={`Chiều cao${selectedObs.height_assumed?' (giả định)':''}`} value={selectedObs.height_m} min={0} max={500} step={.1} unit="m" onChange={v=>updateObs(selectedObs.id,{height_m:v})}/><input type="range" min={0} max={selectedObs.scope==='roof'?6:40} step={.1} value={Math.min(selectedObs.scope==='roof'?6:40,selectedObs.height_m)} aria-label="Kéo để chỉnh chiều cao" onPointerDown={remember} onChange={e=>updateObs(selectedObs.id,{height_m:Number(e.target.value)},false)}/></div>
  {isTree(selectedObs)?<div className="field-grid"><Field live label="Đường kính tán" value={selectedObs.width_m} min={.3} max={60} step={.1} unit="m" onChange={v=>updateObs(selectedObs.id,{x:r3(selectedObs.x+(selectedObs.width_m-v)/2),y:r3(selectedObs.y+(selectedObs.depth_m-v)/2),width_m:v,depth_m:v})}/><Field live label="Hở dưới tán" value={selectedObs.clear_height_m??0} min={0} max={100} step={.1} unit="m" onChange={v=>updateObs(selectedObs.id,{clear_height_m:v})}/></div>
   :<div className="field-grid"><Field live label="Rộng" value={selectedObs.width_m} min={.05} max={200} unit="m" onChange={v=>updateObs(selectedObs.id,{width_m:v})}/><Field live label="Dài" value={selectedObs.depth_m} min={.05} max={200} unit="m" onChange={v=>updateObs(selectedObs.id,{depth_m:v})}/><Field live label="Xoay" value={selectedObs.rotation_deg??0} min={-360} max={360} step={1} unit="°" onChange={v=>updateObs(selectedObs.id,{rotation_deg:v})}/></div>}
  {isTree(selectedObs)&&<p className="ed-note">Hở dưới tán là khoảng trống từ đất tới lá thấp nhất. Để 0 nếu chưa biết: tán được tính kín tới đất, bóng không bị thiếu.</p>}
  <label className="check-line"><input type="checkbox" checked={selectedObs.base_elevation_m!=null} onChange={e=>updateObs(selectedObs.id,{base_elevation_m:e.target.checked?(selectedObs.scope==='neighbor'?0:config.roof_elevation_m):null})}/>Nhập cao độ chân</label>{selectedObs.base_elevation_m!=null&&<Field live label="Cao độ chân từ mặt đất" value={selectedObs.base_elevation_m} min={0} max={500} unit="m" onChange={v=>updateObs(selectedObs.id,{base_elevation_m:v})}/>}
  {selectedObs.scope==='roof'&&<><label className="check-line"><input type="checkbox" checked={!!selectedObs.top_installable} onChange={e=>updateObs(selectedObs.id,{top_installable:e.target.checked})}/>Cho đặt pin trên nóc (nóc phẳng, chịu được tải)</label><label className="check-line"><input type="checkbox" checked={selectedObs.roof_exit??(selectedObs.kind==='stair'||selectedObs.kind==='hatch'||/thang|cửa sập|lối lên|lối ra mái/i.test(selectedObs.label))} onChange={e=>updateObs(selectedObs.id,{roof_exit:e.target.checked})}/>Là lối ra mái (PCCC giữ 3 m quanh)</label></>}
  <details className="ed-more"><summary>Bóng và cao độ lúc này</summary><ShadowInspector scene={scene} selected={selected} onSelect={setSelected} loading={sceneLoading}/></details>
  <footer>{!selectedObs.confirmed&&<button type="button" className="ed-btn primary" onClick={()=>{remember();const rest=reviewQueue(obstacles).find(v=>v.id!==selectedObs.id);setObstacles(a=>a.map(v=>v.id===selectedObs.id?{...v,confirmed:true,position_assumed:false,label:v.label.replace(/ · vị trí tạm$/,'')}:v));setSelected(rest?.id??null)}}><Icon name="check" size={15}/>{openReviews>1?'Đúng, xem vật tiếp':'Đúng'}</button>}<button type="button" className="ed-btn" onClick={()=>duplicateObstacle(selectedObs.id)} title="Ctrl D">Nhân đôi</button><button type="button" className="ed-btn danger" aria-label="Xóa vật thể" title="Xóa (Delete)" onClick={()=>deleteObstacle(selectedObs.id)}><Icon name="trash" size={15}/></button></footer>
  {openReviews>1&&<button type="button" className="text-button" onClick={acceptHeights}>Giữ {openReviews} chiều cao giả định làm ước lượng</button>}</section>
 /** Objects taken from the map may keep their estimated heights; anything the AI placed is looked at first. */
 function confirmSite(){if(unsure){setSelected(reviewQueue(obstacles).find(o=>o.position_assumed||o.ai_ref)?.id??null);return}
  const kept=obstacles.filter(o=>o.height_assumed).length;setSelected(null);setObstacles(a=>a.map(o=>({...o,confirmed:true})));setConfig(c=>({...c,geometry_confirmed:true}))
  if(kept)setNotice(`Đã xác nhận. ${kept} vật dùng chiều cao giả định, báo cáo sẽ ghi rõ cần đo lại.`);log('Kỹ sư xác nhận mặt bằng',kept?`${kept} vật giữ chiều cao giả định, cần đo tại hiện trường.`:'Đã xác nhận biên mái, hướng, vị trí và chiều cao vật cản.',kept?'warn':'ok')}
 function acceptHeights(){remember();const ids=reviewQueue(obstacles).filter(o=>o.height_assumed&&!o.position_assumed).map(o=>o.id);setObstacles(a=>a.map(o=>ids.includes(o.id)?{...o,confirmed:true}:o));setSelected(null);log('Giữ chiều cao giả định',`${ids.length} vật dùng chiều cao ước lượng; cần đo tại hiện trường.`,'warn')}
 const roofPanel=<section className="ed-panel-box"><header><Icon name="roof" size={17}/><strong>Mái nhà</strong><button type="button" className="ed-x" aria-label="Bỏ chọn" onClick={()=>setSelected(null)}><Icon name="close" size={15}/></button></header>
  <dl className="ed-facts"><div><dt>Diện tích</dt><dd>{number(ringArea(outerRoof(config)))} m²</dd></div><div><dt>Khung</dt><dd>{number(config.roof_width_m)} × {number(config.roof_height_m)} m</dd></div></dl>
  <div className="field-grid"><Field label="Số tầng" value={Math.max(1,Math.round(config.roof_elevation_m/3.3))} min={1} max={60} step={1} unit="tầng" onChange={v=>updateConfig('roof_elevation_m',Math.round(v*33)/10)}/><Field label="Cao mái" value={config.roof_elevation_m} min={0} max={300} step={.1} unit="m" onChange={v=>updateConfig('roof_elevation_m',v)}/>
  {!config.roof_faces.length&&<><Field label="Độ dốc" value={config.roof_tilt_deg} min={0} max={60} step={1} unit="°" onChange={v=>updateConfig('roof_tilt_deg',v)}/><Field label="Dốc xuống hướng" value={config.roof_azimuth_deg} min={0} max={360} step={1} unit="°" onChange={v=>updateConfig('roof_azimuth_deg',v)}/></>}</div>
  <Field label="Cạnh dài nhất đo thực tế" value={r3(frameLong)} min={.5} max={MAX_ROOF_SIDE_M} step={.01} unit="m" help="Cả mái co giãn theo số này, giữ đúng tỷ lệ." onChange={v=>void applyMeasuredDimensions(v,null)}/>
  <RoofShapePicker config={config} panel={panel} vision={vision} onFaces={(faces,notes)=>{void notes;updateConfig('roof_faces',faces);setNotice(faces.length?`Đã dựng ${faces.length} mặt mái. Bấm 3D để xem.`:'Đã xóa các mặt mái.')}}/>
  {(config.roof_faces.length>0||config.roof_openings.length>0)&&inspector}
  <details className="ed-more"><summary>Hướng nhà và đường đi mặt trời</summary><Field label="Cạnh trên của mái quay về" value={config.north_rotation_deg} min={0} max={359.9} step={.5} unit="°" help={`Hướng ${directionName(config.north_rotation_deg)}. Lấy từ bản đồ; xoay trực tiếp bằng công cụ Di chuyển.`} onChange={v=>moveHouse(0,0,v-config.north_rotation_deg)}/><SunPathChart config={config} date={date} hour={dayHour} onRotate={deg=>moveHouse(0,0,deg-config.north_rotation_deg)}/></details></section>
 const ranked=panelPicked&&design?design.panels.filter(p=>p.annual_energy_kwh>panelPicked.annual_energy_kwh).length+1:0
 const panelCard=panelPicked&&design&&<section className="ed-panel-box"><header><Icon name="grid" size={17}/><strong>Tấm {panelLabel(design.panels.indexOf(panelPicked))}</strong><button type="button" className="ed-x" aria-label="Bỏ chọn" onClick={()=>setSelected(null)}><Icon name="close" size={15}/></button></header>
  <dl className="ed-facts"><div><dt>Điện mỗi năm</dt><dd>{number(panelPicked.annual_energy_kwh)} kWh</dd></div><div><dt>Mất vì bóng</dt><dd>{number(panelPicked.shading_loss_pct)}%</dd></div><div><dt>Xếp hạng</dt><dd>{ranked}/{design.panels.length}</dd></div><div><dt>Kích thước</dt><dd>{panelPicked.width_m} × {panelPicked.height_m} m</dd></div></dl>
  <p className="ed-note">Kéo để dời; mũi tên dịch 5 cm, giữ Shift dịch 50 cm.</p><footer><button type="button" className="ed-btn" disabled={stale||!!busy} onClick={()=>pickTool('panel')}>Thêm, bớt tấm</button><button type="button" className="ed-btn danger" aria-label="Bỏ tấm này" disabled={stale||!!busy} onClick={()=>{deletePanels([panelPicked.id]);setSelected(null)}}><Icon name="trash" size={15}/></button></footer></section>
 const resultCard=design&&<section className="ed-panel-box"><header><Icon name="grid" size={17}/><strong>Phương án</strong>{stale&&<Badge tone="amber">Đã cũ</Badge>}</header><dl className="ed-facts"><div><dt>Số tấm</dt><dd>{design.metrics.panel_count}</dd></div><div><dt>Mất vì bóng</dt><dd>{number(design.metrics.average_shading_loss_pct)}%</dd></div><div><dt>Phủ mặt mái</dt><dd>{number(design.metrics.roof_utilization_pct)}%</dd></div><div><dt>Tiền tấm pin</dt><dd>{money(design.metrics.estimated_cost_vnd)}</dd></div></dl>
  {design.metrics.area_upper_bound_panels?<p className="ed-note">Nhiều nhất về diện tích là {design.metrics.area_upper_bound_panels} tấm, chưa tính khe, bóng và ngân sách.</p>:null}
  <footer><button type="button" className="ed-btn" disabled={stale||!!busy} onClick={()=>pickTool('panel')} title="Phím G">Thêm, bớt tấm</button><button type="button" className="ed-btn" onClick={()=>openSheet('compare')}>So sánh</button></footer>
  {design.warnings.length>0&&<details className="ed-more"><summary>Lưu ý khi đọc số ({design.warnings.length})</summary>{design.warnings.map((w,i)=><p className="ed-note" key={i}>{w}</p>)}</details>}
  {panelEdits>0&&<button type="button" className="text-button" onClick={resetPanels}>Bỏ {panelEdits} chỉnh tay, về bố trí tối ưu</button>}</section>
 const progress=<section className="ed-panel-box"><header><Icon name="list" size={17}/><strong>Tiến trình</strong><span className="ed-count">{steps.filter(([,d])=>d).length}/{steps.length}</span></header><ol className="ed-steps">{steps.map(([name,done,run],i)=><li key={name} className={done?'done':i===current?'now':''}><button type="button" disabled={!!busy||i>current&&current>=0&&!done&&i>0} onClick={run}><i>{done?<Icon name="check" size={12}/>:i+1}</i>{name}</button></li>)}</ol>
  {hasRoof&&<label className="check-line ed-confirm"><input type="checkbox" checked={confirmed} onChange={e=>e.target.checked?confirmSite():confirmAll(false)}/><span>Tôi đã kiểm tra biên mái, vị trí và chiều cao vật cản{openReviews?` (${openReviews} chiều cao còn là giả định)`:''}</span></label>}
  {openReviews>0&&<button type="button" className="text-button" onClick={()=>setSelected(reviewQueue(obstacles)[0]?.id??null)}>Xem lại từng vật</button>}</section>

 const importDialog=step===0&&<div className="modal-backdrop" onClick={()=>setStepUnsafe(1)}><section className="ed-dialog" role="dialog" aria-modal="true" aria-label="Dùng ảnh drone hoặc bản vẽ" onClick={e=>e.stopPropagation()}><header><h2>Dùng ảnh drone hoặc bản vẽ</h2><button className="ed-x" onClick={()=>setStepUnsafe(1)} aria-label="Đóng"><Icon name="close" size={18}/></button></header>
  {error&&<div role="alert" className="banner error-banner"><Icon name="alert" size={18}/><span>{error}</span></div>}
  <div className="ed-import"><div><div className="ed-seg">{([['drone','Ảnh chụp thẳng xuống'],['plan','Bản vẽ mái']] as const).map(([id,title])=><button key={id} type="button" className={kind===id?'on':''} disabled={!!busy} onClick={()=>{setKind(id);setVision(null);setVisionApplied(false)}}>{title}</button>)}</div>
   <button className={`upload-zone ${file?'has-file':''}`} onClick={()=>fileRef.current?.click()} onDragOver={e=>e.preventDefault()} onDrop={e=>{e.preventDefault();setInput(e.dataTransfer.files[0])}}><span className="upload-symbol"><Icon name={file?'file':'upload'} size={22}/></span><strong>{file?file.name:'Kéo ảnh vào đây hoặc chọn tệp'}</strong><span>{file?`${number(file.size/1024)} KB · nhấn để thay`:'JPG, PNG, WEBP, PDF · tối đa 12 MB'}</span></button>
   <div className="upload-extra"><button className="text-button" onClick={()=>contextRef.current?.click()}><Icon name="plus" size={14}/>Thêm ảnh chi tiết ({context.length}/2)</button>{context.length>0&&<button className="text-button" onClick={()=>{setContext([]);setVision(null);setVisionApplied(false)}}>Xóa ảnh bổ sung</button>}</div>{context.map(f=><p className="attached-file" key={f.name}><Icon name="file" size={13}/>{f.name}</p>)}
   <div className="field-grid"><label className="field"><span>Cạnh dài nhất của mái *</span><div className="input-wrap"><input ref={widthInputRef} aria-label="Cạnh dài nhất của mái" type="number" min=".1" max={MAX_ROOF_SIDE_M} step=".01" value={actualLong} placeholder="Ví dụ 18,5" onChange={e=>setActualLong(e.target.value)}/><small>m</small></div></label><label className="field"><span>Cạnh ngắn {hasImageShape||image?'(để đối chiếu)':'*'}</span><div className="input-wrap"><input ref={lengthInputRef} aria-label="Cạnh ngắn của mái" type="number" min=".1" max={MAX_ROOF_SIDE_M} step=".01" value={actualShort} placeholder={shortFromImage?`Theo ảnh ≈ ${number(shortFromImage)}`:'Không bắt buộc'} onChange={e=>setActualShort(e.target.value)}/><small>m</small></div></label></div>
   {shortFromImage&&sideValid(actualShort)&&Math.abs(shortFromImage-Number(actualShort))/Number(actualShort)>.03&&<p className="muted-note tracer-warn">Cạnh ngắn theo ảnh ≈ {number(shortFromImage)} m, khác số bạn nhập {Math.round(Math.abs(shortFromImage-Number(actualShort))/Number(actualShort)*100)}%. Kiểm tra lại biên mái.</p>}
   {file&&<button className="ed-btn primary full" disabled={!!busy||!health?.ai.configured} onClick={()=>void analyze()}><Icon name="sparkles" size={16}/>{busy==='Đọc ảnh bằng AI'?'AI đang đọc ảnh…':'AI đọc ảnh và đặt vật thể lên mái'}</button>}{file&&kind==='plan'&&<button className="ed-btn full" disabled={!!busy||!health?.ai.configured} onClick={readDrawingDimensions}><Icon name="ruler" size={16}/>Đọc số đo ghi trên bản vẽ</button>}{file&&!health?.ai.configured&&<p className="muted-note">Máy chủ chưa có khóa AI; vẫn khoanh biên và đặt vật thể bằng tay được.</p>}
   <button className="ed-btn full" disabled={(!image&&!inputDimensionsValid)||!!busy} onClick={confirmDimensionsAndTrace}><Icon name="crop" size={16}/>{image?'Khoanh biên mái trên ảnh':'Tạo mái chữ nhật theo số đo'}</button>
   {vision?.dimensions&&<p className="muted-note">Số đo đọc được: {vision.dimensions.labels.filter(l=>l.value_m).map(l=>`${l.text} → ${number(l.value_m!)} m`).join(' · ')||'không có'}{vision.dimensions.suggested_width_m&&vision.dimensions.suggested_height_m&&<> <button className="text-button" onClick={()=>{const a=vision.dimensions!.suggested_width_m!,b=vision.dimensions!.suggested_height_m!;setActualLong(r2(Math.max(a,b)));setActualShort(r2(Math.min(a,b)))}}>Dùng {number(vision.dimensions.suggested_width_m)} × {number(vision.dimensions.suggested_height_m)} m</button></>}</p>}
   <EvidencePanel evidence={evidence}/></div>
   <div className="ed-import-view">{image?<div className="source-image"><img src={image} alt="Ảnh nguồn của công trình"/></div>:<div className="ed-import-empty"><Icon name="roof" size={34}/><p>Ảnh drone chụp thẳng xuống rõ hơn ảnh vệ tinh: thấy được bồn nước, dàn nóng, ống khói.</p></div>}</div></div>
  {traceVisible&&image&&<div ref={traceSectionRef} className="trace-section" tabIndex={-1} aria-label="Khoanh biên mái"><ImageTracer image={image} kind={kind} measuredLong={sideValid(actualLong)?Number(actualLong):undefined} measuredShort={sideValid(actualShort)&&!hasImageShape?Number(actualShort):undefined} onLongChange={setActualLong} onApply={applyTrace}/></div>}
 </section></div>

 const drawing=design&&<div className="ed-handover-drawing"><RoofCanvas idPrefix="handover" sunDate={date} datumIndex={datum.vertex_index} config={config} obstacles={obstacles.filter(o=>o.scope==='roof')} scene={scene} design={design} selected={null} onSelect={()=>{}} onRoof={()=>{}} onMove={()=>{}} mode="plan" setMode={()=>{}} editable={false} loading={false} sample={sample} referenceImage={referenceImage} highlightPanels={stress?.scenarios.find(v=>v.id===highlightedStress)?.affected_panel_ids||[]}/></div>
 const sheetBody=sheet==='advisor'?<AdvisorPanel value={advisor} onChange={setAdvisor} config={config} panel={panel} obstacles={obstacles} confirmed={confirmed} disabled={!!busy||!health} onApply={applyAdvice} demo={demo} demoNote={demo?DEMO_NOTE:undefined}/>
  :sheet==='compare'?<><DesignOptions options={options} objective={objective} ready={optionsReady} busy={!!busy} weather={!!config.weather} onChoose={chooseObjective}/>{design&&<LayoutComparison design={design}/>}</>
  :!design?null:sheet==='electrical'?<ElectricalPanel config={config} panel={panel} design={design} obstacles={obstacles} stale={stale} result={electrical} onResult={r=>setElectricalRun(r?{design,result:r,key:electricalKey}:null)} survey={siteSurvey} siteKey={electricalKey} settings={electricalSettings} onSettings={setElectricalSettings} economics={economics} onEconomics={setEconomics} disabled={!!busy||!health}/>
  :sheet==='finance'?<><EconomicsPanel value={economics} onChange={setEconomics} design={design} latitude={config.latitude}/><details className="handover-more"><summary><Icon name="chart" size={16}/>Nên lắp bao nhiêu tấm thì lời nhất?</summary><SizingAdvisor latitude={config.latitude} economics={economics} onEconomics={setEconomics} design={design} options={options} panelPrice={panel.price_vnd} budget={config.budget_vnd} onBudget={v=>{updateConfig('budget_vnd',v);setNotice('Đã đặt ngân sách tấm pin theo gợi ý. Cập nhật phương án để áp dụng.')}}/></details></>
  :<><HandoverSummary design={design} economics={economics} electrical={electrical} verification={verification} stale={stale} latitude={config.latitude}/>
   <div className="ed-handover-actions"><button className="ed-btn" disabled={!!busy||stale||!health} onClick={check}><Icon name="shield" size={16}/>{busy==='Kiểm tra phương án'?'Đang kiểm tra…':'Chạy kiểm tra'}</button><button className="ed-btn primary" onClick={approve} disabled={!!busy||stale||!confirmed||!verification?.valid||!health}><Icon name="check" size={16}/>Lưu bản kỹ sư duyệt</button><button className="ed-btn" onClick={()=>setShowReport(true)} disabled={stale}><Icon name="file" size={16}/>Báo cáo PDF</button><button className="ed-btn" onClick={exportSvg} disabled={stale}><Icon name="download" size={16}/>Bản vẽ SVG</button>{approved&&<Badge><Icon name="check" size={12}/>Bản duyệt #{approved}</Badge>}</div>
   {!verification&&<p className="muted-note">Chạy kiểm tra trước, đạt rồi mới lưu được bản duyệt.</p>}
   {verification&&<Card title="Kiểm tra phương án" icon="shield"><div className="check-results">{verification.checks.map(c=><div key={c.id}><span className={`check-symbol ${c.status.toLowerCase()}`}><Icon name={c.status==='PASS'?'check':'alert'} size={14}/></span><div><strong>{c.label}</strong><p>{c.detail}</p></div><Badge tone={c.status==='PASS'?'green':c.status==='WARN'?'amber':'red'}>{c.status==='PASS'?'Đạt':c.status==='WARN'?'Lưu ý':'Chưa đạt'}</Badge></div>)}</div></Card>}
   {drawing}
   {repair&&<div ref={repairCardRef}><Card title="Thay đổi sau khi cập nhật" icon="history">{repairBaseline&&<div className="before-after"><div><span>Trước</span><strong>{repairBaseline.metrics.panel_count} tấm</strong><small>{number(repairBaseline.metrics.annual_energy_mwh)} MWh/năm · {money(repairBaseline.metrics.estimated_cost_vnd)}</small></div><Icon name="arrow" size={20}/><div><span>Sau</span><strong>{repair.design.metrics.panel_count} tấm</strong><small>{number(repair.design.metrics.annual_energy_mwh)} MWh/năm · {money(repair.design.metrics.estimated_cost_vnd)}</small></div></div>}<div className="repair-summary"><div><strong>{repair.design.metrics.preserved_panel_count}</strong><span>vị trí giữ lại</span></div><div><strong>{number(repair.design.metrics.layout_preservation_rate_pct)}%</strong><span>tỷ lệ giữ bố trí</span></div><div><strong>{number(repair.design.metrics.annual_energy_mwh)}</strong><span>MWh/năm sau sửa</span></div></div></Card></div>}
   <SiteReview config={config} panel={panel} obstacles={obstacles} design={design} stale={stale} survey={siteSurvey} onSurvey={setSiteSurvey} economics={economics} onEconomics={setEconomics} electrical={electrical} inputKind={kind} review={siteReview} onReview={r=>setSiteReviewRun(r&&design?{design,survey:siteSurvey,result:r}:null)} disabled={!health} onConfig={(patch,note)=>{remember();setConfig(c=>({...c,...patch}));setSheet(null);setStepUnsafe(3);setNotice(note)}}/>
   <details className="handover-more"><summary><Icon name="compass" size={16}/>Định vị lắp đặt ngoài hiện trường</summary><InstallationGuide config={config} design={design} datum={datum} onDatum={setDatum}/></details>
   <details className="handover-more"><summary><Icon name="layers" size={16}/>Thử 8 tình huống sai số đo đạc</summary><Card title="Khả năng chịu sai số" sub="Thử trên bố trí hiện tại, không tự xếp lại" icon="layers" action={<button className="button secondary small" disabled={!!busy||stale||!health} onClick={checkStress}>Thử 8 tình huống</button>}>{stress?<StressResults stress={stress} reserve={suggestedReserve} onHighlight={setHighlightedStress} onReserve={()=>{updateConfig('layout_edge_reserve_m',Math.max(config.layout_edge_reserve_m||0,suggestedReserve));setSheet(null);setStepUnsafe(3);setNotice('Đã thêm dự phòng. Cập nhật phương án rồi thử lại.')}}/>:<p className="empty-note">Chưa chạy.</p>}</Card></details>
   <details className="handover-more"><summary><Icon name="shield" size={16}/>Phân tích độ bền nâng cao (20 kịch bản)</summary><RobustAuditPanel audit={robustAudit} busy={busy} disabled={stale||!health} onRun={()=>{void runRobustAudit()}} onApplyPanels={panels=>{if(!design||stale||busy||!panels.length)return;void commitPanels(panels,'áp dụng bố trí Max-Min');setNotice(`Đã đưa bố trí ${panels.length} tấm lên bản vẽ và đang kiểm tra lại; Ctrl Z để hoàn tác.`)}}/></details>
   <details className="handover-more"><summary><Icon name="help" size={16}/>Chiều cao đo chưa chắc thì sao?</summary><select aria-label="Vật cản cần thử" value={selectedObs?.id||''} onChange={e=>setSelected(e.target.value||null)}><option value="">Chọn vật cản</option>{obstacles.map(o=><option key={o.id} value={o.id}>{o.label}</option>)}</select><button className="ed-btn full" disabled={!selectedObs||!!busy||stale} onClick={()=>action('Kiểm tra độ nhạy chiều cao',async()=>{if(!selectedObs)return;const r=await api.uncertainty(config,panel,obstacles,selectedObs.id,Math.max(0,selectedObs.height_m-.3),selectedObs.height_m+.3);setUncertainty(r.explanation);log('Độ nhạy chiều cao',r.explanation,r.action==='ASK_ENGINEER'?'warn':'ok')})}>Thử lệch ±0,3 m</button>{uncertainty&&<p className="muted-note">{uncertainty}</p>}</details>
   <p className="muted-note">Bản sơ bộ cho đánh giá thiết kế. Kỹ sư có chứng chỉ cần xác nhận kết cấu, gió bão, phòng cháy và thủ tục tại chỗ trước khi thi công.</p></>

 // An outline already turned into the roof or a neighbour is not offered again.
 const shownBuildings=useMemo(()=>!hasRoof?buildings:buildings.filter(b=>{const mid=lngLatToFrame(config,b.ring.reduce((t,p)=>[t[0]+p[0]/b.ring.length,t[1]+p[1]/b.ring.length] as LngLat,[0,0] as LngLat)),inside=insideRing(outerRoof(config),mid)||ringContains(b.ring,centreOf(config));return !inside&&!obstacles.some(o=>o.scope==='neighbor'&&!o.kind?.startsWith('tree')&&insideRing(footprint(o),mid))}),[buildings,hasRoof,config,obstacles])
 const startView=useRef(hasRoof?{centre:centreOf(config),zoom:19.5}:GLOBE())
 const goal=OBJECTIVES.find(o=>o.id===objective)
 return <><div className={`studio-app ed-app${exploring?' exploring':''}`}>
  <header className="ed-top">
   <div className="ed-top-left"><Menu icon="grid" label="Dự án" className="brand">{close=><>
     <MenuItem icon="plus" onClick={()=>{close();void resetProject()}}>Dự án mới</MenuItem><MenuItem icon="save" hint="Ctrl S" disabled={!evidenceReady||!!busy||!hasRoof} onClick={()=>{close();exportProject()}}>Lưu tệp dự án</MenuItem><MenuItem icon="upload" onClick={()=>{close();importRef.current?.click()}}>Mở tệp dự án</MenuItem><MenuItem icon="roof" onClick={()=>{close();loadSample()}}>Mở dự án mẫu</MenuItem><hr/>
     <MenuItem icon="history" onClick={()=>{close();setShowHistory(true);void refreshVersions()}}>Lịch sử phiên bản</MenuItem><MenuItem icon="list" onClick={()=>{close();setShowLogs(true)}}>Nhật ký xử lý</MenuItem><MenuItem icon="info" onClick={()=>{close();setShowSources(true)}}>Nguồn lấy số liệu</MenuItem><MenuItem icon="play" onClick={()=>{close();setDemo(v=>!v)}}>{demo?'Tắt kịch bản trình bày':'Kịch bản trình bày'}</MenuItem></>}</Menu>
    <label className="ed-name"><input value={config.project_name} maxLength={80} aria-label="Tên dự án" onChange={e=>updateConfig('project_name',e.target.value)}/><small role="status" title={saveStatus}>{approved?`Bản duyệt #${approved}`:saveStatus.startsWith('Đã lưu')?'Đã lưu nháp':saveStatus.startsWith('Chưa')?'Chưa lưu được nháp':'Đang lưu…'}</small></label></div>
   {exploring?<p className="ed-ask">Căn nhà cần lắp pin ở đâu?</p>:<nav className="ed-modes" aria-label="Khu vực làm việc">{([[null,'Thiết kế'],['electrical','Điện'],['finance','Tài chính'],['handover','Bàn giao']] as [SheetId|null,string][]).map(([id,name])=><button key={name} type="button" className={sheet===id||id===null&&(sheet==='advisor'||sheet==='compare')?'on':''} aria-current={sheet===id?'page':undefined} onClick={()=>id?openSheet(id):closeSheet()}>{name}</button>)}</nav>}
   <div className="ed-top-right">{account}</div>
  </header>
  <div className="ed-bar" role="toolbar" aria-label="Công cụ">{exploring?<><span className="spacer"/><SearchBox big near={null} onFound={f=>void findPlace(f)}/><div className="ed-starts">{hasRoof?<button type="button" onClick={goHome}><Icon name="home" size={15}/>Về mái đang vẽ</button>:<><button type="button" onClick={loadSample}>Dự án mẫu</button><button type="button" onClick={()=>setStepUnsafe(0)}>Ảnh drone, bản vẽ</button><button type="button" onClick={()=>importRef.current?.click()}>Mở tệp</button></>}</div></>:<>
   <button type="button" className="ed-tool" aria-label="Hoàn tác" title="Hoàn tác (Ctrl Z)" onClick={()=>design&&!stale&&lastEdit.current==='panel'?undoPanels():undo()}><Icon name="undo" size={17}/></button><button type="button" className="ed-tool" aria-label="Làm lại" title="Làm lại (Ctrl Y)" onClick={()=>design&&!stale&&lastEdit.current==='panel'?undoPanels(true):undo(true)}><Icon name="redo" size={17}/></button><i className="sep"/>
   <LayersMenu layers={layers} onLayers={setLayers} base={base} onBase={setBase} config={mapConfig} hasPhoto={!!referenceImage}/><button type="button" className={`ed-tool${tool==='measure'?' on':''}`} aria-pressed={tool==='measure'} aria-label="Đo khoảng cách" title="Đo khoảng cách (M)" onClick={()=>pickTool(tool==='measure'?'select':'measure')}><Icon name="ruler" size={17}/></button><i className="sep"/>
   <SearchBox near={hasRoof?config:pin?{latitude:pin[1],longitude:pin[0]}:null} onFound={f=>void findPlace(f)}/>
   <span className="spacer"/>
   {design&&<div className="ed-live"><Menu icon="grid" label={goal?.name||'Mục tiêu'} text title="Đổi mục tiêu phương án">{close=><div className="ed-goals">{OBJECTIVES.map(o=>{const r=optionsReady?options[o.id]:undefined;return <button key={o.id} type="button" className={`ed-item${objective===o.id?' on':''}`} disabled={!r||!!busy} onClick={()=>{chooseObjective(o.id);close()}}><Icon name={o.icon} size={16}/><span><b>{o.name}</b><small>{r?`${r.metrics.panel_count} tấm · ${number(r.metrics.annual_energy_kwh)} kWh/năm · ${money(r.metrics.estimated_cost_vnd)}`:o.id==='min_cost'&&!config.target_energy_kwh_year?'Nhập nhu cầu điện để tính':'Cần tính lại'}</small></span></button>})}<hr/><MenuItem icon="history" disabled={!confirmed||!!busy||!health} onClick={()=>{close();void generate()}}>Xếp lại từ đầu</MenuItem><MenuItem icon="chart" onClick={()=>{close();openSheet('compare')}}>So sánh chi tiết</MenuItem></div>}</Menu>
    <dl className={stale?'old':''} title={stale?'Đầu vào đã đổi, số này thuộc phương án cũ':undefined}><div><dt>Công suất</dt><dd>{number(design.metrics.peak_power_kwp)} kWp</dd></div><div><dt>Sản lượng năm</dt><dd>{number(design.metrics.annual_energy_kwh)} kWh</dd></div><div><dt>Đáp ứng</dt><dd>{offset!=null?`${Math.round(offset)}%`:<button type="button" className="link" onClick={()=>{setStepUnsafe(3);setSheet(null);setFly('need')}}>nhập nhu cầu</button>}</dd></div><div><dt>Tiết kiệm năm đầu</dt><dd>{saving!=null?money(Math.round(saving/1000)*1000):'—'}</dd></div></dl></div>}
   <button type="button" className="ed-btn primary main" disabled={!!busy||!!next.server&&!health} onClick={next.run}><Icon name={next.icon} size={16}/>{next.label}</button></>}
  </div>
  <main className={`ed-stage${sheet?' with-sheet':''}`}>
   <MapStage layers={mapConfig} base={base} centre={startView.current.centre} zoom={startView.current.zoom} onMap={setMap} onFail={()=>setMapFailed(true)} orbit={tool==='select'} grab={grab}>{m=>exploring?null:<>
     {tilted?<Suspense fallback={null}><Stage3D around={wantsAround&&aroundPhoto&&sameFrame(aroundPhoto.frame,config)?aroundPhoto:null} map={m} editable={!sheet&&!busy} heat={heat} grab={grab} probe={probe} onEditStart={beginCanvasEdit} onPatch={(id,p)=>updateObs(id,p,false)} onEditEnd={()=>void endCanvasEdit()} config={config} obstacles={obstacles} scene={scene} design={design} photo={referenceImage||(groundPhoto&&sameFrame(groundPhoto.frame,config)?groundPhoto.url:null)} layers={layers} date={date} selected={selected} hasRoof={hasRoof} onSelect={setSelected} onSnapshot={fn=>{snapshot3d.current=fn;setCanSnap(!!fn)}}/></Suspense>
      :<StageEditor map={m} config={config} obstacles={obstacles} scene={scene} design={design} stale={stale} selected={selected} tool={tool} layers={layers} hasRoof={hasRoof} heat={heat?.url??null} editable={editable} panelsEditable={!!design&&!stale&&!busy} photo={referenceImage} buildings={shownBuildings} pin={pin} slots={slots} highlight={[...(stress?.scenarios.find(v=>v.id===highlightedStress)?.affected_panel_ids||[]),...(panelEdits?verification?.checks.filter(c=>c.status==='FAIL').flatMap(c=>c.affected_panel_ids||[])||[]:[])]} clock={{date,hour}}
       onSelect={setSelected} onTool={setToolState} onNotice={setNotice} onBuilding={useBuilding} onBox={b=>void outlineInBox(b)} onRoof={p=>void setRoof(p)} onEdge={(i,length)=>{const r=setEdgeLength(outerRoof(config),i,1,length,{width:1e4,height:1e4});if(r.ok)void setRoof(r.ring);else setNotice(r.reason)}} onGeometry={p=>void patchGeometry(p)} onAddPolygon={p=>void addPolygon(p)} onPlace={placePreset} onPatch={(id,p)=>updateObs(id,p,false)} onMoveMany={moveMany} onDeleteMany={deleteMany} onPaste={pasteCopies} onEditStart={beginCanvasEdit} onEditEnd={()=>void endCanvasEdit()} onPanelsMove={movePanels} onPanelsDelete={deletePanels} onAddPanel={addPanel} onMoveHouse={moveHouse}/>}</>}</MapStage>

   {!exploring&&<>
   <aside className="ed-left" aria-label="Dữ liệu thiết kế"><div className="ed-tabs" role="tablist"><button type="button" role="tab" aria-selected={!systemTab} onClick={()=>{setFly(null);setSheet(null);setStepUnsafe(1)}}>Hiện trạng</button><button type="button" role="tab" aria-selected={systemTab} disabled={!hasRoof} onClick={()=>{setFly(null);if(sheet)closeSheet();setStepUnsafe(3)}}>Hệ pin</button></div>
    {rows.map(v=><button key={v.id} type="button" className={`ed-row${fly===v.id?' on':''}`} aria-expanded={fly===v.id} disabled={!hasRoof&&v.id!=='roof'} onClick={()=>setFly(f=>f===v.id?null:v.id)}><Icon name={v.icon} size={18}/><span><strong>{v.title}</strong><small>{v.value}</small></span><i className="go"/></button>)}
    {systemTab?<div className="ed-left-foot"><button type="button" className="ed-btn full" onClick={()=>openSheet('advisor')}><Icon name="sparkles" size={15}/>Trợ lý đề xuất</button><button type="button" className="ed-btn full" disabled={!design||stale} onClick={()=>pickTool('panel')} title="Phím G"><Icon name="plus" size={15}/>Thêm, bớt tấm</button></div>
     :hasRoof&&<div className="ed-left-foot"><button type="button" className="ed-btn full" disabled={!!busy} onClick={()=>void scanAround()}><Icon name="sparkles" size={15}/>Quét xung quanh</button></div>}
    {!systemTab&&obstacles.length>0&&<div className="ed-objects">{obstacles.map(o=><button key={o.id} type="button" className={selected===o.id?'on':''} onClick={()=>setSelected(o.id)}><Icon name={placedIn(o)} size={15}/><span>{o.label}</span><small>{number(o.height_m)} m{o.height_assumed?' ?':''}</small><i className={o.confirmed?'ok':''} title={o.confirmed?'Đã duyệt':'Chờ duyệt'}/></button>)}</div>}
   </aside>
   {openRow&&<aside className="ed-fly" aria-label={openRow.title}><header><strong>{openRow.title}</strong><button type="button" className="ed-x" aria-label="Đóng" onClick={()=>setFly(null)}><Icon name="close" size={15}/></button></header>{openRow.body}</aside>}
   {!sheet&&<aside className="ed-right" aria-label="Thuộc tính">{objectPanel||(roofPicked&&hasRoof?roofPanel:null)||panelCard||<>{progress}{resultCard}</>}</aside>}
   </>}
   {!exploring&&!placed&&hasRoof&&!busy&&!pin&&!demo&&<div className="ed-pin-card"><span>Mái này chưa có vị trí thật</span><button type="button" className="ed-btn primary" onClick={()=>document.querySelector<HTMLInputElement>('.ed-search input')?.focus()}>Tìm địa chỉ</button></div>}
   {!exploring&&pin&&hasRoof&&!busy&&<div className="ed-pin-card"><span>Đang xem vị trí khác</span><button type="button" className="ed-btn primary" onClick={()=>pickTool('box')}>Khoanh mái mới ở đây</button><button type="button" className="ed-btn" onClick={bringRoofHere}>Đưa mái đang vẽ tới đây</button><button type="button" className="ed-btn" onClick={()=>{setPin(null);goHome()}}>Quay lại</button></div>}

   <div className="ed-bottom-left">{!exploring&&hasRoof&&layers.heat&&map&&<SunLegend map={map} frame={config} paint={heat} mode={sunMode} onMode={setSunMode} waiting={sunMode==='year'&&sunMap?.key!==sunKey} night={!sunUp} probe={probe} onClose={toggleHeat}/>}{!exploring&&hasRoof&&<SunStrip latitude={config.latitude} longitude={config.longitude} now={now} preview={preview} onPreview={setPreview} irradiance={scene?.plane_irradiance_w_m2??null} power={power} shadedPct={scene?.shaded_pct??null} open={sunOpen} onOpen={setSunOpen}/>}
    <small className="ed-credit">{base==='none'?'Không dùng ảnh nền':<>{mapConfig.layers.find(l=>l.id===base)?.attribution}{imagery&&base!=='street'&&<b> · chụp {imagery.date}</b>}</>}{buildings.length>0&&' · Nền nhà © OpenStreetMap'}</small></div>
   {exploring&&map&&<><p className="ed-hint">{touched?'Phóng gần tiếp, tới khi thấy rõ từng mái nhà':'Kéo để xoay trái đất, lăn chuột để tới gần nhà bạn'}</p><div className="ed-zoom"><button type="button" onClick={()=>{setTouched(true);map.zoomTo(map.getZoom()+1.5,{duration:350})}} aria-label="Phóng to"><Icon name="plus" size={17}/></button><button type="button" onClick={()=>map.zoomTo(map.getZoom()-1.5,{duration:350})} aria-label="Thu nhỏ"><Icon name="minus" size={17}/></button></div></>}
   {!exploring&&map&&<ViewControls map={map} heat={layers.heat} onHeat={hasRoof?toggleHeat:null} onHome={goHome} sunUp={sunUp} onSnapshot={canSnap?()=>snapshot3d.current?.():null} onSun={()=>{if(!scene)return;map.easeTo({center:centreOf(config),bearing:(scene.sun.azimuth_deg+180)%360,pitch:Math.min(78,Math.max(8,90-scene.sun.altitude_deg)),duration:900})}}/>}

   {demo&&<div className="ed-demo"><DemoGuide steps={demoSteps} guest={accountIdentity()==='guest'} onClose={()=>setDemo(false)}/></div>}
   {sheet&&sheetBody&&<Sheet title={SHEETS[sheet]} onClose={closeSheet}>{stale&&<p className="tracer-error">Đầu vào đã thay đổi. Cập nhật phương án trước khi dùng các số này.</p>}{sheetBody}</Sheet>}

   <div className="ed-toasts">
    {error&&step!==0&&<div role="alert" className="bad"><Icon name="alert" size={16}/><span>{error}</span><button onClick={()=>setError('')} aria-label="Đóng thông báo"><Icon name="close" size={14}/></button></div>}
    {sceneError&&!error&&<div className="bad"><Icon name="alert" size={16}/><span>Chưa tính được bóng: {sceneError}</span></div>}
    {backendError&&<div><Icon name="info" size={16}/><span>Chưa kết nối máy chủ tính toán. Vẫn xem bản đồ và khoanh mái được; phần tính sẽ chạy khi máy chủ phản hồi.</span></div>}
    {stale&&!busy&&<div><Icon name="history" size={16}/><span>Mặt bằng đã đổi, phương án đang hiện là bản cũ.</span>{!confirmed?<button className="act" onClick={confirmSite}>Xác nhận mặt bằng</button>:<button className="act" disabled={!health} onClick={()=>void repairDesign()}>Cập nhật, giữ tấm cũ</button>}</div>}
    {tool!=='select'&&!busy&&<div className="hint"><span>{tool.startsWith('place:')?`Bấm lên bản đồ để đặt ${PRESETS.find(p=>'place:'+p.kind===tool)?.label.replace('Nhà 1 tầng','nhà').toLowerCase()}. Kéo để chọn cỡ, Esc khi xong.`:TOOL_HINTS[tool]}</span><button className="act" onClick={()=>setToolState('select')}>Xong</button></div>}
    {notice&&<div role="status"><span>{notice}</span><button onClick={()=>setNotice('')} aria-label="Đóng"><Icon name="close" size={14}/></button></div>}
    {busy&&<div role="status"><span className="spinner"/><span>{busy}…</span></div>}
   </div>
  </main>
  {importDialog}
  <input ref={fileRef} type="file" accept="image/jpeg,image/png,image/webp,application/pdf" hidden onChange={e=>setInput(e.target.files?.[0])}/><input ref={contextRef} disabled={!!busy} type="file" accept="image/jpeg,image/png,image/webp,application/pdf" multiple hidden onChange={e=>{const files=Array.from(e.target.files||[]);if(files.length>2||files.some(f=>f.size>12*1024*1024)){setError('Tối đa hai tệp bổ sung, mỗi tệp không quá 12 MB.');return}setContext(files);setVision(null);setVisionApplied(false)}}/><input ref={importRef} type="file" accept="application/json,.json" hidden onChange={e=>importProject(e.target.files?.[0])}/>
  {!exploring&&<AssistantDrawer messages={chat} onMessages={setChat} context={assistantContext} demo={demo} suggestions={assistantSuggestions} onAction={runAssistantAction} disabled={!!busy}/>}
  {showSources&&<DataSources onClose={()=>setShowSources(false)}/>}
  {showLogs&&<div className="modal-backdrop" onClick={()=>setShowLogs(false)}><section className="history-modal" role="dialog" aria-modal="true" aria-label="Nhật ký xử lý" onClick={e=>e.stopPropagation()}><div className="card-heading"><h2>Nhật ký xử lý</h2><button className="icon-button" onClick={()=>setShowLogs(false)} aria-label="Đóng nhật ký"><Icon name="close"/></button></div><p className="muted-note">{health?.ai.configured?`AI đọc ảnh: ${health.ai.model}.`:'Máy chủ chưa cấu hình AI đọc ảnh.'} AI chỉ gợi ý; hình học, bố trí và sản lượng do bộ tính toán làm.</p><div className="activity-list">{logs.length?logs.map(l=><div className={`activity-item ${l.tone}`} key={l.id}><span className="activity-dot"/><div><strong>{l.title}</strong><p>{l.detail}</p></div><time>{l.time}</time></div>):<p className="empty-note">Chưa có thao tác nào.</p>}</div></section></div>}
  {showHistory&&<div className="modal-backdrop" onClick={()=>setShowHistory(false)}><section className="history-modal" role="dialog" aria-modal="true" aria-label="Lịch sử phiên bản" onClick={e=>e.stopPropagation()}><div className="card-heading"><h2>Lịch sử phiên bản</h2><button className="icon-button" onClick={()=>setShowHistory(false)} aria-label="Đóng lịch sử"><Icon name="close"/></button></div><p className="muted-note">50 phiên bản gần nhất của tài khoản, lưu trên máy chủ. Khôi phục xong cần xác nhận và tính lại.</p>{versions.length?versions.map(v=><div className="version-row" key={v.id}><span className="version-number">#{v.id}</span><div><strong>{v.version_label==='approved'?'Kỹ sư đã duyệt':v.version_label==='repair'?'Cập nhật phương án':'Tạo phương án'}</strong><small>{v.payload.config.project_name} · {v.created_at} UTC · {v.reason}</small></div><button className="text-button" disabled={!!busy} onClick={()=>restore(v)}>Khôi phục</button></div>):<p className="empty-note">Chưa có phiên bản. Đăng nhập rồi xếp tấm pin để lưu lịch sử riêng.</p>}</section></div>}
 </div>
 {highlightedStress&&design&&!stale&&<StressPreview datumIndex={datum.vertex_index} key={highlightedStress} config={config} panel={panel} obstacles={obstacles} design={design} scenario={highlightedStress} date={date} hour={dayHour} onClose={()=>setHighlightedStress(null)}/>}
 <article className="print-report">{reportView}</article>
 {showReport&&<div className="report-preview" role="dialog" aria-modal="true" aria-label="Xem trước báo cáo"><div className="report-toolbar"><div><h2>Xem trước báo cáo</h2><p>Khổ A4 · chọn “Lưu dưới dạng PDF” trong hộp thoại in</p></div><span className="spacer"/><button className="button secondary" onClick={()=>setShowReport(false)}>Đóng</button><button className="button primary" onClick={()=>window.print()}><Icon name="download" size={16}/>In / Lưu PDF</button></div>{reportView}</div>}</>
}
