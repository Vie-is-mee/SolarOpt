import {test} from 'node:test'
import assert from 'node:assert/strict'
import {loadTs} from './tsload.mjs'
const {singleLine,DRAWING_LAYERS}=await loadTs('singleLine')
const {toDxf}=await loadTs('dxf')
const CRLF=String.fromCharCode(13,10),NL=String.fromCharCode(10),BS=String.fromCharCode(92)
const bom=(group,name,spec)=>({group,name,spec,quantity:1,unit:'bộ',unit_price_vnd:0,amount_vnd:0})
function electrical(count=1,n=1,phase='single'){
 const strings=Array.from({length:count*n},(_,i)=>({id:'S'+(i+1),inverter:Math.floor(i/n),mppt:i%2,face_id:'roof',orientation:'Nam',panel_ids:Array.from({length:14},(_,j)=>'P'+(i*14+j+1)),length:14,voc_cold_v:650,vmp_hot_v:490,vmp_cold_v:560,imp_a:13.2,shading_spread_pct:0,cable_m:30}))
 return {valid:true,inverter:{id:'inv',manufacturer:'Hãng',model:'Inverter 8K',phase,ac_rated_w:8000,mppt_count:2},inverter_count:count,phase,dc_kwp:strings.length*14*.55,ac_kw:count*8,strings,mppts:[],checks:[],bom:[bom('dc','Cáp DC solar','4 mm², 1,5 kV DC, chống UV'),bom('dc','Đầu nối MC4','cặp đực/cái'),bom('dc','CB DC 2 cực','20 A, ≥ 650 V DC'),bom('dc','Chống sét DC (SPD loại II)','≥ 1.000 V DC'),bom('dc','Tủ điện DC','vỏ IP65 kèm thanh cái'),bom('ac','Cáp AC','Cu/XLPE 5 × 6 mm²'),bom('ac','CB AC','50 A 4P'),bom('ac','Chống sét AC (SPD loại II)','275 V AC'),bom('ac','Tủ điện AC','vỏ IP65'),bom('earthing','Dây tiếp địa','Cu bọc vàng-xanh ≥ 4 mm², nối khung và vỏ thiết bị'),bom('earthing','Cọc tiếp địa','bộ 3 cọc mạ đồng, điện trở ≤ 10 Ω')]}
}
const box=s=>({left:s.x,right:s.x+.6*s.height*s.text.length,top:s.y-s.height,bottom:s.y})
const overlaps=(a,b)=>a.left<b.right-1e-7&&a.right>b.left+1e-7&&a.top<b.bottom-1e-7&&a.bottom>b.top+1e-7
function checkDrawing(d,e){
 assert.equal(d.width,420);assert.equal(d.height,297)
 const labels=d.pages.flat().filter(s=>s.kind==='text'&&/ tấm · Voc /.test(s.text))
 const panels=labels.reduce((sum,s)=>{const g=s.text.match(/: ([0-9]+) chuỗi × ([0-9]+) tấm/),one=s.text.match(/: ([0-9]+) tấm/);return sum+(g?Number(g[1])*Number(g[2]):Number(one?.[1]||0))},0)
 assert.equal(panels,e.strings.reduce((sum,s)=>sum+s.panel_ids.length,0),'all wired panels represented once')
 for(const s of e.strings){
  const found=labels.some(t=>{if(t.text.startsWith(s.id+':'))return true;const m=t.text.match(/^S([0-9]+)–S([0-9]+): ([0-9]+) chuỗi/);return m&&Number(s.id.slice(1))>=Number(m[1])&&Number(s.id.slice(1))<=Number(m[2])})
  assert(found,'missing '+s.id)
 }
 for(const page of d.pages){
  const text=page.filter(s=>s.kind==='text')
  for(let i=0;i<text.length;i++){
   const b=box(text[i]);assert(b.left>=8&&b.right<=412+1e-8&&b.top>=8&&b.bottom<=289,'text inside frame: '+text[i].text)
   for(let j=i+1;j<text.length;j++)assert(!overlaps(b,box(text[j])),'text overlap: '+text[i].text+' / '+text[j].text)
   for(const r of page.filter(s=>s.kind==='rect'&&s.layer==='THIET_BI'))assert(!overlaps(b,{left:r.x,right:r.x+r.width,top:r.y,bottom:r.y+r.height}),'text over device: '+text[i].text)
  }
  checkDxf(page,d.width,d.height)
 }
}
function checkDxf(shapes,width,height){
 const dxf=toDxf(shapes,width,height)
 assert([...dxf].every(c=>c.charCodeAt(0)<128));assert(!dxf.split(CRLF).join('').includes(NL));assert(dxf.endsWith('0'+CRLF+'EOF'+CRLF))
 const lines=dxf.trimEnd().split(CRLF),pairs=[]
 assert.equal(lines.length%2,0)
 for(let i=0;i<lines.length;i+=2){assert(/^[0-9]+$/.test(lines[i]),'group code '+lines[i]);pairs.push([Number(lines[i]),lines[i+1]])}
 const sections=[]
 for(let i=0;i<pairs.length;i++)if(pairs[i][0]===0&&pairs[i][1]==='SECTION')sections.push(pairs[i+1][1])
 assert.deepEqual(sections,['HEADER','TABLES','ENTITIES'])
 assert(pairs.some(([c,v],i)=>c===9&&v==='$ACADVER'&&pairs[i+1][1]==='AC1009'))
 assert(!pairs.some(([c,v])=>c===9&&['$INSUNITS','$MEASUREMENT'].includes(v)),'release 12 does not know these header variables')
 const start=pairs.findIndex(([c,v],i)=>c===0&&v==='SECTION'&&pairs[i+1]?.[1]==='ENTITIES')+2
 const records=[]
 for(const p of pairs.slice(start,pairs.findIndex(([c,v],i)=>i>start&&c===0&&v==='ENDSEC'))){if(p[0]===0)records.push([p]);else records.at(-1).push(p)}
 const count=kind=>records.filter(r=>r[0][1]===kind).length
 for(const [shape,entity] of [['line','LINE'],['text','TEXT'],['circle','CIRCLE']])assert.equal(count(entity),shapes.filter(s=>s.kind===shape).length)
 const polys=shapes.filter(s=>s.kind==='rect'||s.kind==='polyline')
 assert.equal(count('POLYLINE'),polys.length);assert.equal(count('SEQEND'),polys.length)
 assert.equal(count('VERTEX'),polys.reduce((sum,s)=>sum+(s.kind==='rect'?4:s.points.length),0))
 for(const layer of DRAWING_LAYERS)assert(pairs.some(([c,v],i)=>c===0&&v==='LAYER'&&pairs[i+1]?.[1]===layer),'declared '+layer)
 for(const r of records){
  assert(DRAWING_LAYERS.includes(r.find(p=>p[0]===8)?.[1]))
  for(const [code,value] of r){if([10,11,20,21,30,31,40,50,66,70].includes(code))assert(Number.isFinite(Number(value)));if([10,11].includes(code))assert(Number(value)>=0&&Number(value)<=width);if([20,21].includes(code))assert(Number(value)>=0&&Number(value)<=height)}
 }
 const expected=shapes.filter(s=>s.kind==='text').map(s=>s.text.split(BS).join('/'))
 const actual=records.filter(r=>r[0][1]==='TEXT').map(r=>r.find(p=>p[0]===1)[1].replace(new RegExp(BS.repeat(2)+'U'+BS+'+([0-9A-F]{4})','g'),(_,hex)=>String.fromCharCode(parseInt(hex,16))))
 assert.deepEqual(actual,expected)
}
for(const [name,count,strings,phase] of [['one inverter',1,1,'single'],['three phase two inverters',2,2,'three'],['forty strings grouped',1,40,'three'],['nine inverters',9,2,'three']])test(name,()=>{
 const e=electrical(count,strings,phase),d=singleLine(e,{project:'Nhà ở Việt Nam',address:'Địa chỉ công trình',date:'30/12/2026'})
 checkDrawing(d,e);assert.equal(d.pages.length,Math.ceil(count/4))
 if(strings===40)assert(d.pages[0].some(s=>s.kind==='text'&&s.text.includes('40 chuỗi × 14 tấm')))
 if(phase==='three')assert(d.pages[0].some(s=>s.kind==='text'&&s.text==='Lưới 3 pha'))
})
test('invalid design lists failed labels',()=>{
 const e=electrical();e.valid=false;e.checks=[{id:'voc',label:'Điện áp chuỗi quá cao',status:'FAIL'},{id:'mppt',label:'Không đủ ngõ vào MPPT',status:'FAIL'}]
 const d=singleLine(e,{project:'Cần kiểm tra',date:'30/12/2026'});checkDrawing(d,e)
 const text=d.pages.flat().filter(s=>s.kind==='text').map(s=>s.text);assert(text.includes('Thiết kế còn mục chưa đạt'));assert(text.includes('Điện áp chuỗi quá cao'));assert(text.includes('Không đủ ngõ vào MPPT'))
})
test('hostile names cannot create DXF groups',()=>{
 const e=electrical(),d=singleLine(e,{project:'Nhà '+String.fromCharCode(34)+'Hòa'+String.fromCharCode(34)+NL+'0'+NL+'LINE'+NL+'<script>alert(1)</script>'+BS+'U+000A',date:'30/12/2026'})
 checkDrawing(d,e);const title=d.pages[0].find(s=>s.kind==='text'&&s.y===21)
 assert(!title.text.includes(NL));assert(title.text.includes('<script>'));assert(toDxf(d.pages[0],420,297).includes(BS+'U+00E0'))
})
test('only listed optional devices and ratings are drawn',()=>{
 const e=electrical(),base=singleLine(e,{project:'A',date:'30/12/2026'}).pages.flat().filter(s=>s.kind==='text').map(s=>s.text).join(NL)
 assert(!base.includes('Chống phát ngược'));assert(!base.includes('Giám sát'));assert(!base.toLowerCase().includes('pin lưu trữ'));assert(base.includes('theo hồ sơ điện lực'));assert(base.includes('50 A 4P'))
 e.bom.push(bom('ac','Đồng hồ chống phát ngược','công tơ thông minh 3 pha + CT'),bom('ac','Giám sát, kết nối điều độ phân phối','bộ thu thập dữ liệu theo yêu cầu EVN'),bom('dc','Ngắt khẩn cấp phía DC','cầu dao cách ly DC tại inverter'))
 const d=singleLine(e,{project:'A',date:'30/12/2026'});checkDrawing(d,e)
 const text=d.pages.flat().filter(s=>s.kind==='text').map(s=>s.text).join(NL);assert(text.includes('Chống phát ngược'));assert(text.includes('Giám sát'));assert(text.includes('công tơ thông minh 3 pha + CT'))
})
test('forty distinct strings continue without losing data',()=>{
 const e=electrical(1,40);e.strings.forEach((s,i)=>{s.cable_m=20+i;s.panel_ids=Array.from({length:8+i},(_,j)=>'p'+i+'-'+j);s.length=s.panel_ids.length})
 const d=singleLine(e,{project:'A',date:'30/12/2026'});assert(d.pages.length>1);checkDrawing(d,e)
})
test('long titles, specifications and failure lists paginate inside frame',()=>{
 const e=electrical();e.valid=false;e.checks=Array.from({length:60},(_,i)=>({id:String(i),status:'FAIL',label:'Mục chưa đạt '+(i+1)+': cần kỹ sư điện xác nhận thông số trước khi thi công'}));e.bom[0].spec='Kiểm tra '.repeat(90)
 const d=singleLine(e,{project:'Nhà ở '.repeat(80),address:'Địa chỉ '.repeat(100),date:'30/12/2026'});assert(d.pages.length>1);checkDrawing(d,e)
})
test('long string identifiers wrap visibly without losing panels or geometry',()=>{
 const e=electrical();e.strings[0].id='CHUOI-'+'A'.repeat(105)
 const d=singleLine(e,{project:'A',date:'30/12/2026'}),labels=d.pages.flat().filter(s=>s.kind==='text')
 assert(labels.map(s=>s.text).join('').includes(e.strings[0].id));assert(labels.some(s=>s.text.includes('14 tấm')))
 for(const page of d.pages){const text=page.filter(s=>s.kind==='text');for(let i=0;i<text.length;i++){const b=box(text[i]);assert(b.left>=8&&b.right<=412&&b.top>=8&&b.bottom<=289);for(let j=i+1;j<text.length;j++)assert(!overlaps(b,box(text[j])))}}
})
test('expanded DC protection uses positive device dimensions and retains every choice',()=>{
 const e=electrical();e.bom=Array.from({length:28},(_,i)=>bom('dc','Bảo vệ DC '+(i+1),(16+i)+' A'))
 const d=singleLine(e,{project:'A',date:'30/12/2026'});checkDrawing(d,e)
 const labels=d.pages.flat().filter(s=>s.kind==='text').map(s=>s.text)
 for(let i=1;i<=28;i++)assert(labels.includes('D'+i))
 for(const s of d.pages.flat().filter(s=>s.kind==='rect'))assert(s.width>0&&s.height>0)
})


test('all A3 and DXF labels have physical height at least 2.5 mm',()=>{
 const e=electrical(4,6),d=singleLine(e,{project:'Chữ đọc được',date:'31/12/2026'})
 for(const page of d.pages){for(const s of page.filter(s=>s.kind==='text'))assert(s.height>=2.5,s.text);checkDxf(page,d.width,d.height)}
})

test('large DC material list gets continuation pages with legible devices',()=>{
 const e=electrical();e.bom=Array.from({length:100},(_,i)=>bom('dc','Bảo vệ DC '+(i+1),'40 A'));const d=singleLine(e,{project:'A',date:'01/01/2027'});checkDrawing(d,e);assert(d.pages.length>1);for(let i=1;i<=100;i++)assert(d.pages.some(p=>p.some(s=>s.kind==='text'&&s.text==='D'+i)));for(const p of d.pages)for(const s of p)if(s.kind==='text')assert(s.height>=2.5)
})
