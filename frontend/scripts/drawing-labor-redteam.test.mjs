import test from 'node:test'
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import ts from 'typescript'
import * as jsxRuntime from 'react/jsx-runtime'
import {loadTs} from './tsload.mjs'
const {singleLine,DRAWING_LAYERS}=await loadTs('singleLine'),{toDxf}=await loadTs('dxf')
const labor=await loadTs('laborAdders')
const {suggestAdders,applyLaborAdders,adderAmount,readLaborPreferences,writeLaborPreferences}=labor
const info={project:'Nhà kiểm thử',date:'30/12/2026'}
const part=(group,name,spec,quantity=1)=>({group,name,spec,quantity,unit:'bộ',unit_price_vnd:0,amount_vnd:0})
function electrical(inverters=1,perInverter=1){
 const strings=Array.from({length:inverters*perInverter},(_,i)=>({id:'S'+(i+1),inverter:Math.floor(i/perInverter),mppt:i%2,face_id:'a',orientation:'Nam',panel_ids:Array.from({length:14},(_,j)=>'P'+i+'-'+j),length:14,voc_cold_v:647.83,vmp_hot_v:400,vmp_cold_v:550,imp_a:12.34,shading_spread_pct:0,cable_m:30}))
 return {valid:true,inverter:{id:'custom',manufacturer:'Hãng',model:'Model 8K',phase:'three',ac_rated_w:8000,mppt_count:2},inverter_count:inverters,phase:'three',dc_kwp:strings.length*7.7,ac_kw:inverters*8,strings,mppts:[],checks:[],unassigned_panel_ids:[],bom:[part('dc','CB DC 2 cực','19 A, 849 V DC',strings.length),part('dc','Cáp DC solar','11 mm², 1,3 kV DC'),part('ac','CB AC','47 A 4P',inverters),part('ac','Cáp AC','Cu/XLPE 5 × 11 mm²'),part('ac','Tủ điện AC','vỏ IP65',inverters),part('earthing','Cọc tiếp địa','Điện trở do kỹ sư xác nhận')]}
}
const textOf=d=>d.pages.flat().filter(s=>s.kind==='text').map(s=>s.text)
const config={roof_tilt_deg:0,roof_elevation_m:0,roof_faces:[]},design={panels:[{id:'P1'},{id:'P2'}],warnings:[],robustness_checks:[]},survey={roof_material:'metal',roof_defects:false}
const economy={cost_mode:'itemized',costs:[{name:'Khung giá đỡ',amount:42}]}
const selection=(patch={})=>({id:'steep',name:'Thi công mái dốc',unit:'tấm',quantity:2,reason:'Mái đã khảo sát.',applies:'yes',selected:true,unitPrice:100,...patch})
const props=(patch={})=>({value:economy,onChange:()=>{},config:{...config,roof_tilt_deg:35},design,survey,electrical:electrical(),...patch})
function memoryStorage(initial){let raw=initial;return {getItem:()=>raw,setItem:(_key,value)=>{raw=value},get raw(){return raw}}}
// Exercise the actual TSX event handlers without a browser or another React renderer.
function mountLabor(p,store=memoryStorage()){
 const states=[],effects=[];let cursor=0
 const react={useState(initial){const index=cursor++;if(!(index in states))states[index]=typeof initial==='function'?initial():initial;return [states[index],next=>{states[index]=typeof next==='function'?next(states[index]):next}]},useMemo:fn=>fn(),useEffect:fn=>effects.push(fn)}
 const source=readFileSync(new URL('../src/components/LaborAdders.tsx',import.meta.url),'utf8')
 const compiled=ts.transpileModule(source,{compilerOptions:{module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022,jsx:ts.JsxEmit.ReactJSX}}).outputText,exports={}
 const require=name=>name==='react'?react:name==='react/jsx-runtime'?jsxRuntime:name==='../laborAdders'?labor:name==='../format'?{grouped:String}:(()=>{throw Error('Unexpected dependency '+name)})()
 new Function('require','exports','window',compiled)(require,exports,{localStorage:store})
 const render=()=>{cursor=0;effects.length=0;const tree=exports.LaborAdders(p);for(const effect of effects)effect();return tree}
 const walk=(node,out=[])=>{if(Array.isArray(node))for(const child of node)walk(child,out);else if(node&&typeof node==='object'&&node.props){out.push(node);walk(node.props.children,out)}return out}
 return {render,walk,store,input:(tree,label)=>walk(tree).find(node=>node.type==='input'&&node.props['aria-label']===label)}
}
test('BOM truth retains supplied ratings and omits absent or zero-quantity optional devices',()=>{
 const e=electrical();e.bom.push(part('ac','Đồng hồ chống phát ngược','KHÔNG ĐƯỢC CHỌN',0))
 const labels=textOf(singleLine(e,info)).join('\n')
 for(const expected of ['19 A, 849 V DC','11 mm², 1,3 kV DC','47 A 4P','647.83 V','12.34 A','theo hồ sơ điện lực'])assert(labels.includes(expected),expected)
 assert(!/KHÔNG ĐƯỢC CHỌN|Chống phát ngược|Giám sát|ắc quy|lưu trữ/i.test(labels))
})
test('every unrestricted string identifier and its wired panel count survives the drawing',()=>{
 const e=electrical();e.strings[0].id='CHUOI-'+('A'.repeat(105));const labels=textOf(singleLine(e,info))
 assert(labels.join('').includes(e.strings[0].id),'String ID is lost through truncation')
 assert(labels.some(label=>/14 tấm/.test(label)),'Wired panel count is lost through truncation')
})
test('forty different strings are accounted exactly once across continuation pages',()=>{
 const e=electrical(1,40);e.strings.forEach((s,i)=>{s.length=8+i;s.panel_ids=Array.from({length:s.length},(_,j)=>i+'-'+j);s.cable_m=31+i})
 const d=singleLine(e,info),labels=textOf(d).filter(text=>/^S\d+:/.test(text))
 assert.equal(labels.length,40);assert.equal(new Set(labels.map(text=>text.split(':')[0])).size,40)
 assert.equal(labels.reduce((sum,label)=>sum+Number(label.match(/: (\d+) tấm/)[1]),0),e.strings.reduce((sum,s)=>sum+s.panel_ids.length,0));assert(d.pages.length>=2)
})
test('nine inverters paginate into three pages with all title blocks and string IDs',()=>{
 const d=singleLine(electrical(9,2),info),labels=textOf(d);assert.equal(d.pages.length,3)
 for(let i=1;i<=18;i++)assert(labels.some(text=>text.startsWith('S'+i+':')),'S'+i)
 for(let i=1;i<=3;i++)assert(labels.includes('Trang '+i+'/3'))
})
const bounds=s=>({l:s.x,r:s.x+.6*s.height*s.text.length,t:s.y-s.height,b:s.y})
const overlap=(a,b)=>a.l<b.r-1e-7&&a.r>b.l+1e-7&&a.t<b.b-1e-7&&a.b>b.t+1e-7
function checkGeometry(d){
 for(const page of d.pages){
  const labels=page.filter(s=>s.kind==='text'),devices=page.filter(s=>s.kind==='rect'&&s.layer==='THIET_BI')
  for(const s of devices)assert(s.width>0&&s.height>0,'Device has invalid dimensions '+s.width+' × '+s.height)
  for(let i=0;i<labels.length;i++){const b=bounds(labels[i]);assert(b.l>=8&&b.r<=412&&b.t>=8&&b.b<=289,labels[i].text)
   for(let j=i+1;j<labels.length;j++)assert(!overlap(b,bounds(labels[j])),'Overlapping labels: '+labels[i].text+' / '+labels[j].text)
   for(const s of devices)assert(!overlap(b,{l:s.x,r:s.x+s.width,t:s.y,b:s.y+s.height}),'Text over a device: '+labels[i].text)
  }
 }
}
test('long BOM specifications and failure labels paginate with safe geometry',()=>{
 const e=electrical(9,1);e.valid=false;e.checks=Array.from({length:70},(_,i)=>({id:'F'+i,status:'FAIL',label:'Kiểm tra '+i+': cần kỹ sư xác nhận trước khi đóng điện.'}));e.bom[0].spec='Thông số cần xác nhận '.repeat(40)
 const d=singleLine(e,{...info,project:'Tên công trình '.repeat(40),address:'Địa chỉ '.repeat(60)})
 const labels=textOf(d);assert(labels.some(text=>text==='Thiết kế còn mục chưa đạt'));assert(d.pages.length>=3)
 for(let i=0;i<70;i++)assert(labels.some(text=>text.startsWith('Kiểm tra '+i+':')),'Missing failure '+i)
 checkGeometry(d)
})
test('expanded DC BOM never creates negative-width devices or overlapping labels',()=>{
 const e=electrical();e.bom=Array.from({length:28},(_,i)=>part('dc','Bảo vệ DC '+(i+1),(16+i)+' A'));checkGeometry(singleLine(e,info))
})
function parseDxf(text){
 assert(!/[^\x00-\x7f]/.test(text));assert(!text.replaceAll('\r\n','').includes('\n'));assert(text.endsWith('0\r\nEOF\r\n'))
 const raw=text.slice(0,-2).split('\r\n');assert.equal(raw.length%2,0);const pairs=[]
 for(let i=0;i<raw.length;i+=2){assert(/^\d+$/.test(raw[i]),raw[i]);pairs.push([Number(raw[i]),raw[i+1]])}
 assert.deepEqual(pairs.flatMap(([code,value],i)=>code===0&&value==='SECTION'?[pairs[i+1][1]]:[]),['HEADER','TABLES','ENTITIES'])
 const start=pairs.findIndex(([code,value],i)=>code===0&&value==='SECTION'&&pairs[i+1]?.[1]==='ENTITIES')+2
 const end=pairs.findIndex(([code,value],i)=>i>=start&&code===0&&value==='ENDSEC'),entities=[]
 for(const pair of pairs.slice(start,end)){if(pair[0]===0)entities.push([pair]);else entities.at(-1).push(pair)}
 return {pairs,entities}
}
test('DXF entities preserve counts, layers, coordinate flip, and hostile text safety',()=>{
 const shapes=[{kind:'line',layer:'DC',x1:10,y1:20,x2:30,y2:40},{kind:'polyline',layer:'AC',points:[{x:1,y:2},{x:3,y:4}],closed:false},{kind:'rect',layer:'THIET_BI',x:40,y:50,width:8,height:9},{kind:'circle',layer:'TIEP_DIA',x:20,y:30,radius:3},{kind:'text',layer:'CHU',x:10,y:10,height:2,text:'Nhà “Hòa”\n0\nLINE\r<script>\\U+000A\u0000\u0085'}]
 const {pairs,entities}=parseDxf(toDxf(shapes,420,297)),count=kind=>entities.filter(entity=>entity[0][1]===kind).length
 for(const [kind,n] of [['LINE',1],['POLYLINE',2],['VERTEX',6],['SEQEND',2],['CIRCLE',1],['TEXT',1]])assert.equal(count(kind),n,kind)
 for(const entity of entities){assert(DRAWING_LAYERS.includes(entity.find(([code])=>code===8)[1]));for(const [code,value] of entity)if([10,11,20,21,30,31,40].includes(code))assert(Number.isFinite(Number(value)))}
 assert(entities[0].some(([code,value])=>code===20&&value==='277'))
 for(const layer of DRAWING_LAYERS)assert(pairs.some(([code,value],i)=>code===0&&value==='LAYER'&&pairs[i+1]?.[1]===layer))
 assert(entities.find(entity=>entity[0][1]==='TEXT').find(([code])=>code===1)[1].includes('\\U+00E0'))
})
test('labor unknown quantities stay null and missing prices never become zero',()=>{
 const suggestions=suggestAdders(config,design,null,null)
 for(const id of ['height','tile','dc','moving','lifting','meter','travel']){const s=suggestions.find(s=>s.id===id);assert.equal(s.applies,'maybe',id);assert.equal(s.quantity,null,id)}
 const missing=applyLaborAdders(economy,[selection({unitPrice:null}),selection({id:'height',name:'Làm việc trên cao',quantity:null})])
 assert.equal(missing.value,economy);assert.equal(missing.missingPrices,1);assert(missing.errors.length>=2)
})
test('labor thresholds use actual faces with inclusive pitch and exclusive DC excess',()=>{
 const c={...config,roof_tilt_deg:60,roof_faces:[{id:'a',tilt_deg:29.99},{id:'b',tilt_deg:30}]},d={...design,panels:[{id:'P1',face_id:'a'},{id:'P2',face_id:'b'},{id:'P3',face_id:'b'}]},e={phase:'single',strings:[{cable_m:30},{cable_m:30.5},{cable_m:29.9}]}
 const at=suggestAdders(c,d,survey,e);assert.equal(at.find(s=>s.id==='steep').quantity,2);assert.equal(at.find(s=>s.id==='dc').quantity,.5)
 const changed=suggestAdders(c,d,survey,e,{steepRoofDeg:31,longDcRunM:30.5});assert(!changed.some(s=>s.id==='steep'));assert(!changed.some(s=>s.id==='dc'))
 assert(at.every(s=>!/(roof_|face_id|cable_m|undefined|NaN)/.test(s.reason)))
})
test('an unresolved structural warning must not confirm a reinforcement requirement',()=>{
 const d={...design,robustness_checks:[{id:'structure',name:'Sức chịu mái',status:'WARN',detail:'Cần khảo sát để xác nhận có cần gia cường mái hay không.'}]}
 const result=suggestAdders(config,d,survey,electrical()).find(s=>s.id==='reinforcement')
 assert.equal(result.applies,'maybe','A question about reinforcement is not a confirmed requirement');assert.equal(result.quantity,null)
})
test('labor replacement is idempotent and respects exact name and line boundaries',()=>{
 const full={...economy,costs:[...Array.from({length:29},(_,i)=>({name:'Mục '+i,amount:i})),{name:'Phụ phí: Cũ',amount:900}]},chosen=selection({name:'x'.repeat(180-labor.ADDER_PREFIX.length)})
 const applied=applyLaborAdders(full,[chosen]);assert.deepEqual(applied.errors,[]);assert.equal(applied.value.costs.length,30)
 assert.deepEqual(applyLaborAdders(applied.value,[chosen]).value,applied.value);assert.equal(applyLaborAdders(applied.value,[selection({selected:false})]).value.costs.length,29)
 const overflow=applyLaborAdders({...full,costs:full.costs.map(c=>({...c,name:c.name.replace('Phụ phí: ','Khác: ')}))},[chosen]);assert(overflow.errors.length);assert.equal(overflow.value.costs.length,30)
 assert(applyLaborAdders(economy,[selection({name:'x'.repeat(181-labor.ADDER_PREFIX.length)})]).errors.length)
})
test('labor rejects invalid amounts and protects per-kWp input',()=>{
 for(const n of [-1,NaN,Infinity,1e12+1,null]){assert.equal(adderAmount(n,1),null);assert.equal(adderAmount(1,n),null)}
 assert.equal(adderAmount(1,1e12),1e12);assert.equal(adderAmount(2,1e12),null);assert.equal(adderAmount(.5,1),1)
 const per={...economy,cost_mode:'per_kwp'};assert.equal(applyLaborAdders(per,[selection()]).value,per)
})
test('storage round-trips prices and thresholds and ignores corrupt data',()=>{
 const store=memoryStorage(),prefs={prices:{steep:0,height:110.5},thresholds:{steepRoofDeg:0,longDcRunM:100}}
 assert.equal(writeLaborPreferences(prefs,store),true);assert.deepEqual(readLaborPreferences(store),prefs)
 for(const raw of ['null','[]','false','{bad',JSON.stringify({prices:{steep:-1,height:1e30},thresholds:{steepRoofDeg:91,longDcRunM:-1}})])assert.deepEqual(readLaborPreferences(memoryStorage(raw)),{prices:{},thresholds:{steepRoofDeg:30,longDcRunM:30}})
 assert.doesNotThrow(()=>readLaborPreferences({getItem(){throw Error('blocked')}}));assert.equal(writeLaborPreferences(prefs,{setItem(){throw Error('blocked')}}),false)
})
test('mounted labor panel preserves unknown quantities and disables per-kWp apply',()=>{
 const view=mountLabor(props()),tree=view.render();assert.equal(view.input(tree,'Khối lượng Làm việc trên cao').props.value,'')
 assert(view.walk(tree).some(node=>node.type==='p'&&String(node.props.children).includes('chưa nhập đơn giá')))
 const per=mountLabor(props({value:{...economy,cost_mode:'per_kwp'}})),button=per.walk(per.render()).find(node=>node.type==='button'&&node.props.children==='Đưa vào dự toán');assert.equal(button.props.disabled,true)
})
test('mounted labor panel refuses negative price and keeps the valid stored price',()=>{
 const store=memoryStorage(JSON.stringify({prices:{steep:100},thresholds:{steepRoofDeg:30,longDcRunM:30}})),view=mountLabor(props(),store),tree=view.render()
 view.input(tree,'Đơn giá Thi công mái dốc').props.onChange({target:{value:'-5'}})
 const after=view.render();assert.equal(view.input(after,'Đơn giá Thi công mái dốc').props.value,100,'Negative input was accepted into state');assert.equal(JSON.parse(store.raw).prices.steep,100)
})
test('mounted labor panel refuses over-limit quantity instead of accepting an edit',()=>{
 const view=mountLabor(props()),tree=view.render();view.input(tree,'Khối lượng Thi công mái dốc').props.onChange({target:{value:'1000000000001'}})
 assert.equal(view.input(view.render(),'Khối lượng Thi công mái dốc').props.value,2,'Over-limit quantity was accepted into state')
})
