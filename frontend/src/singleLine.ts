import type {BomItem, Electrical, StringPlan} from './electricalTypes'

export const DRAWING_LAYERS=['KHUNG','DC','AC','TIEP_DIA','THIET_BI','CHU'] as const
export type DrawingLayer=typeof DRAWING_LAYERS[number]
type Point={x:number;y:number}
export type Shape=({kind:'line';x1:number;y1:number;x2:number;y2:number}|{kind:'polyline';points:Point[];closed?:boolean}|{kind:'circle';x:number;y:number;radius:number}|{kind:'rect';x:number;y:number;width:number;height:number}|{kind:'text';x:number;y:number;height:number;text:string})&{layer:DrawingLayer}
export type Drawing={width:number;height:number;pages:Shape[][]}

const clean=(v:string)=>v.replace(/[\u0000-\u001f\u007f-\u009f]/g,' ').replace(/\s+/g,' ').trim()
const number=(v:number)=>Number.isFinite(v)?Number(v.toFixed(2)).toString():'chưa có'
function wrap(value:string,width:number,height:number){
 const limit=Math.max(1,Math.floor(width/(.6*height))),words=clean(value).split(' '),lines:string[]=[]
 let line=''
 for(let word of words){
  if(line.length+word.length+1>limit&&line){lines.push(line);line=''}
  while(word.length>limit){lines.push(word.slice(0,limit));word=word.slice(limit)}
  if(word)line+=(line?' ':'')+word
 }
 if(line)lines.push(line)
 return lines
}
const fit=(value:string,width:number,height:number)=>{const t=clean(value),limit=Math.floor(width/(.6*height));return t.length<=limit?t:t.slice(0,Math.max(0,limit-1))+'…'}
type StringGroup={strings:StringPlan[];lines?:string[]}
type Block={inverter:number;groups:StringGroup[];continued:boolean}
const stringLines=(g:StringGroup)=>{
 const s=g.strings[0],n=g.strings.length,ids=n===1?s.id:`${s.id}–${g.strings[n-1].id}`,mppts=[...new Set(g.strings.map(v=>v.mppt+1))].sort((a,c)=>a-c).join(',')
 return wrap(`${ids}: ${n===1?'':`${n} chuỗi × `}${s.panel_ids.length} tấm · Voc ${number(s.voc_cold_v)} V · Imp ${number(s.imp_a)} A · MPPT ${mppts}`,95,2.5)
}

export function singleLine(e:Electrical,info:{project:string;address?:string;date:string}):Drawing{
 const blocks:Block[]=[]
 for(let inverter=0;inverter<e.inverter_count;inverter++){
  const strings=e.strings.filter(s=>s.inverter===inverter),groups:StringGroup[]=[]
  for(const s of strings){
   const same=strings.length>6?groups.find(g=>{const a=g.strings[0];return a.length===s.length&&a.panel_ids.length===s.panel_ids.length&&a.cable_m===s.cable_m&&a.voc_cold_v===s.voc_cold_v&&a.imp_a===s.imp_a}):undefined
   if(same)same.strings.push(s);else groups.push({strings:[s]})
  }
  let current:Block={inverter,groups:[],continued:false},rows=0
  for(const g of groups){
   const lines=stringLines(g)
   for(let i=0;i<lines.length;){
    if(rows===6){blocks.push(current);current={inverter,groups:[],continued:true};rows=0}
    const part=lines.slice(i,i+6-rows);current.groups.push({...g,lines:part});rows+=part.length;i+=part.length
   }
  }
  blocks.push(current)
 }
 const items=e.bom.filter(b=>b.quantity>0&&['dc','ac','earthing'].includes(b.group)),counts:Record<string,number>={}
 const tagged=items.map(item=>({item,code:({dc:'D',ac:'A',earthing:'E'} as Record<string,string>)[item.group]+(counts[item.group]=(counts[item.group]||0)+1)}))
 const dc=tagged.filter(v=>v.item.group==='dc'),earth=tagged.filter(v=>v.item.group==='earthing')
 const legend:string[]=[]
 if(!e.valid){legend.push('Thiết kế còn mục chưa đạt');for(const c of e.checks.filter(c=>c.status==='FAIL'))legend.push(...wrap(c.label,106,2.5))}
 legend.push(...wrap(`Inverter: ${e.inverter.manufacturer} ${e.inverter.model}`,106,2.5))
 legend.push('Vật tư theo thiết kế điện')
 tagged.forEach(({item,code})=>{legend.push(...wrap(`${code} · ${item.name}`,106,2.5),...wrap(item.spec||'Chưa có thông số',106,2.5))})
 const dcColumns=Math.max(1,Math.min(6,Math.floor(54/(Math.max(3,...dc.map(v=>v.code.length))*1.5+3)))),dcCapacity=dcColumns*4
 const legendCapacity=Math.floor((220-46)/3.8),pageCount=Math.max(1,Math.ceil(blocks.length/4),Math.ceil(legend.length/legendCapacity),Math.ceil(dc.length/dcCapacity)),pages:Shape[][]=[]
 for(let page=0;page<pageCount;page++){
  const shapes:Shape[]=[],line=(x1:number,y1:number,x2:number,y2:number,layer:DrawingLayer)=>shapes.push({kind:'line',x1,y1,x2,y2,layer})
  const text=(x:number,y:number,value:string,height=2.5,width=390)=>shapes.push({kind:'text',x,y,height:Math.max(2.5,height),text:fit(value,width,Math.max(2.5,height)),layer:'CHU'})
  const rect=(x:number,y:number,width:number,height:number,layer:DrawingLayer='THIET_BI')=>shapes.push({kind:'rect',x,y,width,height,layer})
  rect(8,8,404,281,'KHUNG');line(8,272,412,272,'KHUNG')
  text(12,14,'SƠ ĐỒ MỘT SỢI',3.2,280);text(330,14,info.date,2.1,76)
  text(12,21,info.project||'Chưa có tên công trình',2.5,394)
  if(info.address)text(12,26,info.address,2,394)
  text(12,32,`${number(e.dc_kwp)} kWp DC · ${number(e.ac_kw)} kW AC · Lưới ${e.phase==='three'?'3':'1'} pha`,2.3,394)
  if(!e.valid)text(12,38,'Thiết kế còn mục chưa đạt — xem các mục bên phải',2,280)
  const legendPart=legend.length<=legendCapacity?legend:legend.slice(page*legendCapacity,(page+1)*legendCapacity)
  legendPart.forEach((s,i)=>text(300,46+i*3.8,s,2.5,106))
  const pageBlocks=blocks.slice(page*4,(page+1)*4),pageDc=dc.slice(page*dcCapacity,(page+1)*dcCapacity)
  pageBlocks.forEach((b,row)=>{
   const y=46+row*42
   let stringRow=0
   b.groups.forEach(g=>{
    const firstRow=stringRow
    for(const label of g.lines||stringLines(g))text(12,y+4+stringRow++*4.5,label,1.7,95)
    line(109,y+3+firstRow*4.5,114,y+3+firstRow*4.5,'DC');line(114,y+3+firstRow*4.5,114,y+33,'DC')
   })
   if(!b.groups.length)text(12,y+8,'Chưa chia được chuỗi',1.8,95)
   if(pageDc.length){
    text(120,y+4,'Cáp, bảo vệ DC',1.7,58)
    const columns=Math.min(dcColumns,pageDc.length),step=54/columns,rows=Math.ceil(pageDc.length/columns),rowStep=27/rows
    pageDc.forEach((v,i)=>{const x=120+i%columns*step,top=y+8+Math.floor(i/columns)*rowStep;
     text(x,top,v.code,Math.min(1.5,rowStep*.3),step-1);rect(x,top+Math.max(1,rowStep*.2),step-2,Math.min(rowStep*.4,rowStep-4));line(i%columns?x-2:114,top+rowStep*.4,x,top+rowStep*.4,'DC')
    })
    line(172,y+33,205,y+33,'DC')
   }
   else{text(120,y+26,dc.length?'Vật tư DC ở trang trước':'Chưa có vật tư DC',1.7,58);line(114,y+33,205,y+33,'DC')}
   text(182,y+5,`Inverter ${b.inverter+1}${b.continued?' (tiếp)':''} · ${number(e.inverter.ac_rated_w/1000)} kW`,2,104)
   const model=wrap(`${e.inverter.manufacturer} ${e.inverter.model}`,104,2.5)
   model.slice(0,2).forEach((s,i)=>text(182,y+10+i*3,s,1.8,104))
   const usedMppts=[...new Set(b.groups.flatMap(g=>g.strings.map(s=>s.mppt)))].sort((a,c)=>a-c)
   const mppts=usedMppts.length?usedMppts:Array.from({length:e.inverter.mppt_count},(_,i)=>i)
   text(182,y+20,`MPPT: ${mppts.map(m=>m+1).join(', ')}`,1.7,104)
   rect(205,y+27,47,9)
   mppts.forEach((_,i)=>line(202,y+28+(i+1)*6/(mppts.length+1),205,y+28+(i+1)*6/(mppts.length+1),'DC'))
   line(252,y+33,286,y+33,'AC')
   if(earth.length){line(230,y+36,230,y+38,'TIEP_DIA');line(230,y+38,294,y+38,'TIEP_DIA');line(294,y+38,294,260,'TIEP_DIA')}
  })
  if(!pageBlocks.length&&pageDc.length){
   text(12,50,'Vật tư DC (tiếp)',2.5,270)
   pageDc.forEach((v,i)=>{const x=12+i%dcColumns*44,y=58+Math.floor(i/dcColumns)*12;text(x,y,v.code,2.5,40);rect(x,y+2,40,5)})
  }
  if(pageBlocks.length){
   line(286,79,286,220,'AC');shapes.push({kind:'polyline',points:[{x:286,y:220},{x:10,y:220},{x:10,y:240}],layer:'AC'})
   const ac=tagged.filter(v=>v.item.group==='ac'),rank=(item:BomItem)=>/^CB AC/i.test(item.name)?0:/Chống sét AC/i.test(item.name)?1:/^Cáp AC/i.test(item.name)?2:/chống phát ngược/i.test(item.name)?3:/Giám sát/i.test(item.name)?4:/Tủ điện AC/i.test(item.name)?6:5
   const stages:{label:string;ref:string;meter?:boolean}[]=ac.sort((a,b)=>rank(a.item)-rank(b.item)).map(v=>({label:/chống phát ngược/i.test(v.item.name)?'Chống phát ngược':/Giám sát/i.test(v.item.name)?'Giám sát':/Ngắt khẩn cấp/i.test(v.item.name)?'Ngắt khẩn cấp':v.item.name,ref:v.code}))
   stages.push({label:'Điện kế',ref:'theo hồ sơ điện lực',meter:true},{label:`Lưới ${e.phase==='three'?'3':'1'} pha`,ref:'theo hồ sơ điện lực'})
   const widths=stages.map(s=>Math.max(24,Math.min(90,Math.max(s.label.length,s.ref.length)*1.5+4))),total=widths.reduce((sum,w)=>sum+w,0),step=390/stages.length
   stages.forEach((s,i)=>{
    const x=12+(total<=390?widths.slice(0,i).reduce((sum,w)=>sum+w,0):i*step),w=(total<=390?widths[i]:step)-4
    wrap(s.label,w,2.5).slice(0,3).forEach((t,j)=>text(x,226+j*3,t,1.8,w))
    if(s.meter)shapes.push({kind:'circle',x:x+w/2,y:240,radius:3,layer:'THIET_BI'});else rect(x,237,w,6)
    line(i===0?10:x-4,240,s.meter?x+w/2-3:x,240,'AC')
    if(s.meter)line(x+w/2+3,240,x+w,240,'AC')
    text(x,249,s.ref,1.7,w)
   })
  }
  if(earth.length){line(20,260,294,260,'TIEP_DIA');line(20,260,20,263,'TIEP_DIA');line(16,263,24,263,'TIEP_DIA');line(17,265,23,265,'TIEP_DIA');line(18,267,22,267,'TIEP_DIA');text(30,257,`Tiếp địa: ${earth.map(v=>v.code).join(', ')}`,1.8,256)}
  else text(12,260,'Chưa có vật tư tiếp địa trong thiết kế điện.',1.8,280)
  text(12,280,'Bản sơ bộ, cần kỹ sư điện kiểm tra và ký',2.6,335);text(365,285,`Trang ${page+1}/${pageCount}`,2.2,41)
  pages.push(shapes)
 }
 return {width:420,height:297,pages}
}
