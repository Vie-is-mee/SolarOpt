import {DRAWING_LAYERS, type Shape} from './singleLine'

const ascii=(value:string)=>value.replace(/[\u0000-\u001f\u007f-\u009f]/g,' ').replace(/\\/g,'/').replace(/[^\x20-\x7e]/g,c=>'\\U+'+c.charCodeAt(0).toString(16).toUpperCase().padStart(4,'0'))
export function toDxf(page:Shape[],width:number,height:number):string{
 if(!Number.isFinite(width)||!Number.isFinite(height)||width<=0||height<=0)throw new Error('Kích thước bản vẽ không hợp lệ.')
 const out:string[]=[],pair=(code:number,value:string|number)=>{if(typeof value==='number'&&!Number.isFinite(value))throw new Error('Tọa độ bản vẽ không hợp lệ.');out.push(String(code),typeof value==='number'?String(Number(value.toFixed(6))):value)}
 const start=(type:string,layer:string)=>{pair(0,type);pair(8,layer)}
 const point=(x:number,y:number)=>{pair(10,x);pair(20,height-y);pair(30,0)}
 const polyline=(points:{x:number;y:number}[],layer:string,closed=false)=>{start('POLYLINE',layer);pair(66,1);pair(70,closed?1:0);point(0,height);for(const p of points){start('VERTEX',layer);point(p.x,p.y)}start('SEQEND',layer)}
 pair(0,'SECTION');pair(2,'HEADER');pair(9,'$ACADVER');pair(1,'AC1009');pair(9,'$EXTMIN');point(0,height);pair(9,'$EXTMAX');point(width,0);pair(0,'ENDSEC')
 pair(0,'SECTION');pair(2,'TABLES');pair(0,'TABLE');pair(2,'LTYPE');pair(70,1);pair(0,'LTYPE');pair(2,'CONTINUOUS');pair(70,0);pair(3,'Solid line');pair(72,65);pair(73,0);pair(40,0);pair(0,'ENDTAB')
 pair(0,'TABLE');pair(2,'LAYER');pair(70,DRAWING_LAYERS.length)
 const colours=[7,1,3,2,7,7]
 DRAWING_LAYERS.forEach((layer,i)=>{pair(0,'LAYER');pair(2,layer);pair(70,0);pair(62,colours[i]);pair(6,'CONTINUOUS')});pair(0,'ENDTAB')
 pair(0,'TABLE');pair(2,'STYLE');pair(70,1);pair(0,'STYLE');pair(2,'STANDARD');pair(70,0);pair(40,0);pair(41,1);pair(50,0);pair(71,0);pair(42,2.5);pair(3,'txt');pair(4,'');pair(0,'ENDTAB');pair(0,'ENDSEC')
 pair(0,'SECTION');pair(2,'ENTITIES')
 for(const s of page){
  if(s.kind==='line'){start('LINE',s.layer);point(s.x1,s.y1);pair(11,s.x2);pair(21,height-s.y2);pair(31,0)}
  else if(s.kind==='polyline')polyline(s.points,s.layer,s.closed)
  else if(s.kind==='rect')polyline([{x:s.x,y:s.y},{x:s.x+s.width,y:s.y},{x:s.x+s.width,y:s.y+s.height},{x:s.x,y:s.y+s.height}],s.layer,true)
  else if(s.kind==='circle'){start('CIRCLE',s.layer);point(s.x,s.y);pair(40,s.radius)}
  else{start('TEXT',s.layer);point(s.x,s.y);pair(40,s.height);pair(1,ascii(s.text));pair(7,'STANDARD');pair(50,0)}
 }
 pair(0,'ENDSEC');pair(0,'EOF')
 return out.join('\r\n')+'\r\n'
}
