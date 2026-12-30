import type {Config,Design} from './studioTypes'
import type {Electrical} from './electricalTypes'
import type {SiteSurvey} from './siteSurvey'
import type {CostItem,Economics} from './economics'
import type {RoofStrength} from './roofStrength'

export const STEEP_ROOF_DEG=30, LONG_DC_RUN_M=30
export const LABOR_STORAGE_KEY='solaropt.labor-adders.v1'
export const ADDER_PREFIX='Phụ phí: ', MAX_COST_LINES=30, MAX_COST_NAME=180, MAX_ADDER_AMOUNT=1e12
export type Adder={id:string;name:string;unit:string;quantity:number|null;reason:string;applies:'yes'|'maybe'}
export type LaborThresholds={steepRoofDeg:number;longDcRunM:number}
export type LaborPreferences={prices:Record<string,number|null>;thresholds:LaborThresholds}
export type AdderSelection=Adder&{selected:boolean;unitPrice:number|null}
type StorageLike={getItem:(key:string)=>string|null;setItem:(key:string,value:string)=>void}
const IDS=['steep','height','tile','arrays','dc','reinforcement','moving','lifting','meter','travel']
const finite=(n:unknown,max=MAX_ADDER_AMOUNT):n is number=>typeof n==='number'&&Number.isFinite(n)&&n>=0&&n<=max
export const defaultLaborPreferences=():LaborPreferences=>({prices:{},thresholds:{steepRoofDeg:STEEP_ROOF_DEG,longDcRunM:LONG_DC_RUN_M}})

export function suggestAdders(config:Config,design:Design,survey:SiteSurvey|null|undefined,electrical:Electrical|null|undefined,thresholds:LaborThresholds=defaultLaborPreferences().thresholds,strength?:RoofStrength|null):Adder[]{
 const t={steepRoofDeg:finite(thresholds.steepRoofDeg,90)?thresholds.steepRoofDeg:STEEP_ROOF_DEG,longDcRunM:finite(thresholds.longDcRunM,1e9)?thresholds.longDcRunM:LONG_DC_RUN_M}
 const panels=design.panels??[],faces=config.roof_faces??[],result:Adder[]=[]
 const add=(id:string,name:string,unit:string,quantity:number|null,reason:string,yes=false)=>result.push({id,name,unit,quantity,reason,applies:yes?'yes':'maybe'})
 let steep=0,unknownTilt=0
 for(const p of panels){const face=p.face_id?faces.find(f=>f.id===p.face_id):null,tilt=p.face_id?face?.tilt_deg:config.roof_tilt_deg;if(!finite(tilt,90))unknownTilt++;else if(tilt>=t.steepRoofDeg)steep++}
 if(unknownTilt)add('steep','Thi công mái dốc','tấm',null,'Cần xác nhận độ dốc các mặt mái chưa có số đo trước khi chốt tổng số tấm trên mái dốc.')
 else if(steep)add('steep','Thi công mái dốc','tấm',steep,steep+' tấm trên mái từ '+t.steepRoofDeg+'°; ngưỡng do đơn vị lắp đặt chọn.',true)
 const height=finite(config.roof_elevation_m)&&config.roof_elevation_m>0?config.roof_elevation_m+' m':'chưa xác nhận'
 add('height','Làm việc trên cao','công',null,'Cao độ mái '+height+'; khảo sát số tầng và lối tiếp cận để xác nhận phụ phí.')
 if(survey?.roof_material==='tile'&&panels.length)add('tile','Móc mái ngói','tấm',panels.length,panels.length+' tấm trên mái được khảo sát là mái ngói.',true)
 else if(!survey||survey.roof_material==='unknown')add('tile','Móc mái ngói','tấm',null,'Cần xác nhận vật liệu mái trước khi tính móc ngói.')
 const arrays=new Set(panels.map(p=>p.face_id||'main')).size
 if(arrays>1)add('arrays','Thi công nhiều cụm mái','cụm',arrays-1,arrays+' mặt mái có tấm pin, tính '+(arrays-1)+' cụm thêm.',true)
 const strings=electrical?.strings??[],known=strings.filter(s=>finite(s.cable_m)),extra=known.reduce((sum,s)=>sum+Math.max(0,s.cable_m-t.longDcRunM),0)
 if(!electrical||known.length!==strings.length)add('dc','Đường dây DC dài','m',null,'Cần đo chiều dài đường dây của từng chuỗi tại công trình trước khi chốt tổng chiều dài vượt ngưỡng.')
 else if(extra>0)add('dc','Đường dây DC dài','m',extra,'Tổng chiều dài vượt '+t.longDcRunM+' m của từng chuỗi; ngưỡng do đơn vị lắp đặt chọn.',true)
 const requestsReinforcement=(s:string)=>/gia cường|thêm (xà gồ|ty giằng|gối đỡ)|tăng số chân bắt|nâng sức nhổ chân/i.test(s)&&!/không (cần|phải)|chưa|có cần|có phải|hay không|cần (khảo sát|kiểm tra)|để xác nhận/i.test(s)
 const checkedStrength=!!strength&&(strength.verdict==='too_weak'||strength.verdict==='near_limit')
 const fromStrength=checkedStrength&&[strength!.headline,...strength!.warning_signs,...strength!.suggestions.map(s=>s.text)].some(requestsReinforcement)
 const asksStrength=fromStrength||[...(design.warnings??[]),...(design.robustness_checks??[]).filter(c=>c.status!=='PASS').map(c=>c.name+' '+c.detail)].some(s=>/gia cường/i.test(s)&&requestsReinforcement(s))
 add('reinforcement','Gia cường mái','hạng mục',asksStrength?1:null,asksStrength?'Kết quả kiểm tra yêu cầu xem xét gia cường; xác nhận khối lượng với kỹ sư kết cấu.':survey?.roof_defects?'Mái có hư hỏng; cần kỹ sư kết cấu xác nhận có phải gia cường và khối lượng.':'Cần kết quả kiểm tra kết cấu để xác nhận có phải gia cường.',asksStrength)
 add('moving','Di dời bồn nước hoặc vật cản','hạng mục',null,'Khảo sát các vật cản và xác nhận có phải di dời, kèm khối lượng.')
 add('lifting','Cẩu hoặc giàn giáo','ca',null,'Kiểm tra lối vận chuyển, cao độ và biện pháp an toàn để chọn cẩu hoặc giàn giáo.')
 if(electrical?.phase==='three'||!electrical)add('meter','Nâng công tơ ba pha','hạng mục',null,'Xác nhận công tơ hiện hữu và yêu cầu đấu nối với điện lực trước khi tính phụ phí.')
 add('travel','Công trình xa hoặc làm đêm','công',null,'Xác nhận quãng đường vận chuyển và giờ thi công tại công trình.')
 return result
}

export function adderAmount(quantity:number|null,unitPrice:number|null):number|null{
 if(!finite(quantity)||!finite(unitPrice)||quantity*unitPrice>MAX_ADDER_AMOUNT)return null
 return Math.round(quantity*unitPrice)
}

export function applyLaborAdders(value:Economics,selections:AdderSelection[]):{value:Economics;errors:string[];missingPrices:number}{
 const errors:string[]=[],chosen=selections.filter(s=>s.selected),missingPrices=chosen.filter(s=>s.unitPrice==null).length
 if(value.cost_mode==='per_kwp')return {value,errors:['Giá trọn gói theo kWp đã gồm nhân công; chuyển sang dự toán chi tiết để thêm phụ phí.'],missingPrices}
 const lines:CostItem[]=[],names=new Set<string>()
 for(const s of chosen){
  const name=ADDER_PREFIX+s.name
  if(!s.name.trim()||name.length>MAX_COST_NAME||[...name].some(c=>c.charCodeAt(0)<32||c.charCodeAt(0)===127)){errors.push('Tên phụ phí phải có từ 1 đến '+MAX_COST_NAME+' ký tự, gồm cả tiền tố.');continue}
  if(names.has(name)){errors.push('Phụ phí bị trùng tên: '+s.name+'.');continue}names.add(name)
  if(s.unitPrice==null){errors.push('Chưa nhập đơn giá: '+s.name+'.');continue}
  const amount=adderAmount(s.quantity,s.unitPrice)
  if(amount==null){errors.push('Khối lượng hoặc đơn giá không hợp lệ: '+s.name+'; thành tiền tối đa 1.000 tỷ đồng.');continue}
  lines.push({name,amount})
 }
 const costs=[...value.costs.filter(c=>!c.name.startsWith(ADDER_PREFIX)),...lines]
 if(costs.length>MAX_COST_LINES)errors.push('Dự toán có '+costs.length+' dòng, vượt giới hạn '+MAX_COST_LINES+' dòng; cần gộp các dòng trước khi thêm phụ phí.')
 return {value:errors.length?value:{...value,costs},errors,missingPrices}
}

export function readLaborPreferences(storage?:StorageLike|null):LaborPreferences{
 const result=defaultLaborPreferences()
 try{
  const raw=storage?.getItem(LABOR_STORAGE_KEY);if(!raw)return result
  const data=JSON.parse(raw)
  if(!data||typeof data!=='object'||Array.isArray(data))return result
  if(data.prices&&typeof data.prices==='object'&&!Array.isArray(data.prices))for(const id of IDS)if(finite(data.prices[id]))result.prices[id]=data.prices[id]
  if(finite(data.thresholds?.steepRoofDeg,90))result.thresholds.steepRoofDeg=data.thresholds.steepRoofDeg
  if(finite(data.thresholds?.longDcRunM,1e9))result.thresholds.longDcRunM=data.thresholds.longDcRunM
 }catch{/* Storage is optional on shared or restricted machines. */}
 return result
}
export function writeLaborPreferences(value:LaborPreferences,storage?:StorageLike|null):boolean{
 try{if(!storage)return false;storage.setItem(LABOR_STORAGE_KEY,JSON.stringify(value));return true}catch{return false}
}
