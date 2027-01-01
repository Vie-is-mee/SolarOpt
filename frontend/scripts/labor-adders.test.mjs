import test from 'node:test'
import assert from 'node:assert/strict'
import {loadTs} from './tsload.mjs'
const {suggestAdders,adderAmount,applyLaborAdders,readLaborPreferences,writeLaborPreferences,LABOR_STORAGE_KEY,STEEP_ROOF_DEG,LONG_DC_RUN_M}=await loadTs('laborAdders')
const config={roof_tilt_deg:0,roof_elevation_m:0,roof_faces:[]}
const panel=(id,face_id)=>({id,face_id})
const design={panels:[panel('p1'),panel('p2')],warnings:[]}
const survey={roof_material:'metal',roof_defects:false}
const electrical={phase:'single',strings:[{cable_m:30}]}
const economics={cost_mode:'itemized',costs:[{name:'Nhân công',amount:100}]}
const selection=(overrides={})=>({id:'steep',name:'Thi công mái dốc',unit:'tấm',quantity:2,reason:'Mái dốc cần biện pháp thi công.',applies:'yes',selected:true,unitPrice:123.4,...overrides})
test('flat metal roof has no confirmed extra charges, missing survey is safe',()=>{
 assert.equal(suggestAdders(config,design,survey,electrical).filter(s=>s.applies==='yes').length,0)
 assert.doesNotThrow(()=>suggestAdders(config,design,null,null))
 assert.equal(suggestAdders(config,design,null,null).find(s=>s.id==='tile').quantity,null)
})
test('35 degree tiled roof counts exactly the panels on the pitched faces',()=>{
 const c={...config,roof_faces:[{id:'a',tilt_deg:35},{id:'b',tilt_deg:0}]}
 const d={...design,panels:[panel('1','a'),panel('2','a'),panel('3','b')]}
 const adders=suggestAdders(c,d,{...survey,roof_material:'tile'},electrical)
 assert.equal(adders.find(s=>s.id==='steep').quantity,2)
 assert.equal(adders.find(s=>s.id==='tile').quantity,3)
 assert.equal(adders.find(s=>s.id==='arrays').quantity,1)
 assert.ok(!adders.some(s=>/roof_|face_id|cable_m|storeys|NaN|undefined/.test(s.reason)))
})
test('editable thresholds and per-string DC excess, unknown face slope stays unknown',()=>{
 assert.equal(STEEP_ROOF_DEG,30);assert.equal(LONG_DC_RUN_M,30)
 const e={...electrical,strings:[{cable_m:40},{cable_m:25},{cable_m:31}]}
 assert.equal(suggestAdders(config,design,survey,e).find(s=>s.id==='dc').quantity,11)
 assert.equal(suggestAdders(config,design,survey,e,{steepRoofDeg:20,longDcRunM:20}).find(s=>s.id==='dc').quantity,36)
 assert.equal(suggestAdders(config,{...design,panels:[panel('x','missing')]},survey,e).find(s=>s.id==='steep').quantity,null)
 assert.equal(suggestAdders(config,design,survey,{...e,strings:[{cable_m:40},{}]}).find(s=>s.id==='dc').quantity,null)
 const mixed={...config,roof_faces:[{id:'a',tilt_deg:35}]}
 assert.equal(suggestAdders(mixed,{...design,panels:[panel('1','a'),panel('2','unknown')]},survey,e).find(s=>s.id==='steep').quantity,null)
})
test('explicit reinforcement request is confirmed, a negative finding is not',()=>{
 assert.equal(suggestAdders(config,{...design,warnings:['Cần gia cường mái trước khi lắp.']},survey,electrical).find(s=>s.id==='reinforcement').applies,'yes')
 assert.equal(suggestAdders(config,{...design,warnings:['Không cần gia cường mái.']},survey,electrical).find(s=>s.id==='reinforcement').applies,'maybe')
 for(const warning of ['Chưa biết có cần gia cường mái hay không.','Cần khảo sát để xác nhận có cần gia cường mái hay không.']){
  const result=suggestAdders(config,{...design,robustness_checks:[{name:'Sức chịu mái',status:'WARN',detail:warning}]},survey,electrical).find(s=>s.id==='reinforcement')
  assert.equal(result.applies,'maybe');assert.equal(result.quantity,null)
 }
})
test('actual roof strength results drive reinforcement only for an adverse measured verdict requesting work',()=>{
 const strength={verdict:'too_weak',headline:'Không nên lắp 20 tấm: xà gồ chịu uốn xuống 123% sức chịu. Cần gia cường mái trước khi lắp.',utilisation:{bending_down:{value:123,limit:100,ratio:1.23,now_ratio:.8,added:.43,text:'Uốn xuống'},deflection_down:null,bending_up:null,feet_pullout:null},ratio_low:1.23,ratio_high:1.23,max_extra_load_kg_m2:0,max_panels:0,max_purlin_span_m:2,panel_count:20,loads:{},suggestions:[],per_panel:[],measure_next:[],warning_signs:[],assumptions:[],sources:[]}
 const reinforcement=s=>suggestAdders(config,design,survey,electrical,undefined,s).find(a=>a.id==='reinforcement')
 assert.equal(reinforcement(strength).applies,'yes');assert.equal(reinforcement(strength).quantity,1)
 assert.equal(reinforcement({...strength,verdict:'near_limit',headline:'Mái cũ đã chịu 98% sức chịu trước khi lắp pin, cần kỹ sư kiểm tra.',suggestions:[{text:'Thêm ty giằng có neo hai đầu.',ratio:.75}]}).applies,'yes')
 assert.equal(reinforcement({...strength,headline:'Không nên lắp 20 tấm. Tối đa 12 tấm.',suggestions:[{text:'Bỏ bớt tấm giữa nhịp để giảm một nửa tải pin trên thanh.',ratio:.9}]}).applies,'maybe')
 assert.equal(reinforcement({...strength,headline:'Không cần gia cường mái.'}).applies,'maybe')
 for(const verdict of ['enough','unknown','needs_measure']){const result=reinforcement({...strength,verdict});assert.equal(result.applies,'maybe');assert.equal(result.quantity,null)}
 assert.equal(reinforcement(null).applies,'maybe')
})
test('apply is idempotent, unticking removes previous adders and preserves other lines',()=>{
 const first=applyLaborAdders(economics,[selection()]);assert.deepEqual(first.errors,[])
 assert.equal(first.value.costs[1].amount,247)
 assert.deepEqual(applyLaborAdders(first.value,[selection()]).value,first.value)
 assert.deepEqual(applyLaborAdders(first.value,[selection({selected:false})]).value,economics)
 assert.deepEqual(economics.costs,[{name:'Nhân công',amount:100}])
})
test('line count and full name length are checked without silent truncation',()=>{
 const full={...economics,costs:Array.from({length:30},(_,i)=>({name:'Mục '+i,amount:0}))}
 const result=applyLaborAdders(full,[selection()]);assert.equal(result.value,full);assert.match(result.errors.join(' '),/30 dòng/)
 assert.ok(applyLaborAdders(economics,[selection({name:'a'.repeat(180)})]).errors.length)
 assert.ok(applyLaborAdders(economics,[selection({name:'a\n0'})]).errors.length)
 assert.deepEqual(applyLaborAdders({...full,costs:full.costs.slice(0,29)},[selection()]).errors,[])
})
test('per-kWp estimate is untouched and missing prices never become zero',()=>{
 const per={...economics,cost_mode:'per_kwp'};assert.equal(applyLaborAdders(per,[selection()]).value,per)
 const missing=applyLaborAdders(economics,[selection({unitPrice:null})]);assert.equal(missing.missingPrices,1);assert.equal(missing.value,economics)
 assert.equal(applyLaborAdders(economics,[selection({unitPrice:0})]).value.costs[1].amount,0)
})
test('negative, NaN, infinity and huge quantities or prices are refused',()=>{
 for(const n of [-1,NaN,Infinity,1e20])for(const key of ['quantity','unitPrice']){assert.equal(adderAmount(key==='quantity'?n:1,key==='unitPrice'?n:1),null);assert.ok(applyLaborAdders(economics,[selection({[key]:n})]).errors.length)}
 assert.equal(adderAmount(1e9,1e9),null);assert.equal(adderAmount(null,1),null)
})
test('storage uses one key, survives missing/broken storage and sanitizes loaded values',()=>{
 assert.doesNotThrow(()=>readLaborPreferences())
 assert.equal(readLaborPreferences({getItem:()=>'{bad'}).thresholds.steepRoofDeg,30)
 assert.equal(readLaborPreferences({getItem:()=>{throw Error('denied')}}).thresholds.longDcRunM,30)
 let key,raw;const store={getItem:()=>raw,setItem:(k,v)=>{key=k;raw=v}}
 const prefs={prices:{steep:200,tile:0},thresholds:{steepRoofDeg:35,longDcRunM:40}}
 assert.equal(writeLaborPreferences(prefs,store),true);assert.equal(key,LABOR_STORAGE_KEY);assert.deepEqual(readLaborPreferences(store),prefs)
 raw=JSON.stringify({prices:{steep:-1,tile:1e20,moving:'200'},thresholds:{steepRoofDeg:100,longDcRunM:-1}})
 assert.deepEqual(readLaborPreferences(store),{prices:{},thresholds:{steepRoofDeg:30,longDcRunM:30}})
 assert.equal(writeLaborPreferences(prefs,{setItem:()=>{throw Error('full')}}),false)
})
