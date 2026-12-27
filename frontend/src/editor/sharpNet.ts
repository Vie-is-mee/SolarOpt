// WebGPU SRVGGNetCompact (Real-ESRGAN general x4v3) runner using f16 mat4x4 convolutions.
export type Sharp={run(rgba:ImageData):Promise<ImageData>;dispose():void}

// Minimal structural WebGPU types so this file type-checks with or without @webgpu/types.
interface GpuBuf{destroy():void;mapAsync(mode:number,offset?:number,size?:number):Promise<void>;getMappedRange(offset?:number,size?:number):ArrayBuffer;unmap():void}
interface GpuPass{setPipeline(p:unknown):void;setBindGroup(i:number,bg:unknown):void;dispatchWorkgroups(x:number,y?:number,z?:number):void;end():void}
interface GpuEncoder{beginComputePass():GpuPass;copyBufferToBuffer(s:GpuBuf,so:number,d:GpuBuf,doff:number,sz:number):void;finish():unknown}
interface GpuPipe{getBindGroupLayout(i:number):unknown}
interface GpuDevice{
 limits:{minStorageBufferOffsetAlignment:number}
 lost:Promise<unknown>
 queue:{writeBuffer(b:GpuBuf,off:number,data:ArrayBufferView|ArrayBuffer,dataOff?:number,size?:number):void;submit(cmds:unknown[]):void;onSubmittedWorkDone():Promise<void>}
 createBuffer(d:{size:number;usage:number}):GpuBuf
 createShaderModule(d:{code:string}):unknown
 createComputePipeline(d:{layout:'auto';compute:{module:unknown;entryPoint:string}}):GpuPipe
 createBindGroup(d:{layout:unknown;entries:{binding:number;resource:{buffer:GpuBuf;offset?:number;size?:number}}[]}):unknown
 createCommandEncoder():GpuEncoder
 destroy():void}
interface GpuAdapter{features:{has(name:string):boolean};requestDevice(d:{requiredFeatures:string[]}):Promise<GpuDevice>}
interface GpuApi{requestAdapter(o?:{powerPreference?:string}):Promise<GpuAdapter|null>}

const USAGE_MAP_READ=0x0001,USAGE_COPY_SRC=0x0004,USAGE_COPY_DST=0x0008,USAGE_UNIFORM=0x0040,USAGE_STORAGE=0x0080,MAP_READ=0x0001

const MODEL_URL='/mo-hinh/lam-net.bin'
const MAX_SIDE=160
const BODY_LAYERS=32
const CH=64
const OUT_CH=48
const CHUNK_LAYERS=6
const EXPECTED_F16=64*3*9+64+64+BODY_LAYERS*(64*64*9+64+64)+48*64*9+48

/** IEEE-754 float16 bit pattern to float32. */
export function f16ToF32(h:number):number{
 const s=(h>>15)&1,e=(h>>10)&0x1f,m=h&0x3ff
 if(e===0)return m===0?(s?-0:0):(s?-1:1)*(m/1024)*2**-14
 if(e===31)return m===0?(s?-Infinity:Infinity):NaN
 return (s?-1:1)*(1+m/1024)*2**(e-15)}

/** Float32 to IEEE-754 float16 bit pattern (round-to-nearest-even). */
export function f32ToF16(v:number):number{
 if(Number.isNaN(v))return 0x7e00
 const sign=v<0||(v===0&&1/v<0)?0x8000:0,a=Math.abs(v)
 if(!Number.isFinite(a))return sign|0x7c00
 if(a===0)return sign
 if(a>=65504)return sign|0x7bff
 if(a<2**-14){const m=Math.round(a/2**-24);return sign|m}
 const exp=Math.floor(Math.log2(a)),base=2**exp
 let mant=Math.round((a/base-1)*1024),e=exp+15
 if(mant===1024){mant=0;e++}
 return sign|(e<<10)|mant}

/**
 * Repacks conv3x3 weights from [outCh][inCh][3][3] (f16 bits) into WGSL column-major mat4x4<f16> blocks.
 * Matrix index: ((ig * 9 + ky * 3 + kx) * outGroups + og), element [col * 4 + row] = W[og*4+row, ig*4+col, ky, kx].
 */
export function packConvWeights(src:ArrayLike<number>,outCh:number,inCh:number):Uint16Array{
 const outG=outCh>>2,inG=Math.ceil(inCh/4)
 const dst=new Uint16Array(inG*9*outG*16)
 for(let ig=0;ig<inG;ig++){
  for(let ky=0;ky<3;ky++){
   for(let kx=0;kx<3;kx++){
    const tap=ky*3+kx
    for(let og=0;og<outG;og++){
     const base=((ig*9+tap)*outG+og)*16
     for(let c=0;c<4;c++){
      const i=ig*4+c
      if(i>=inCh)continue
      for(let r=0;r<4;r++){
       const o=og*4+r
       dst[base+c*4+r]=src[((o*inCh+i)*3+ky)*3+kx]}}}}}}
 return dst}

/**
 * Keeps original colour tone by adding back the low-frequency difference (8x8 source block means,
 * bilinearly interpolated) to the upscaled RGBA output in place.
 */
export function preserveTone(src:Uint8ClampedArray,dst:Uint8ClampedArray,w:number,h:number,scale=4):void{
 const bw=Math.ceil(w/8),bh=Math.ceil(h/8),outW=w*scale,outH=h*scale
 const dr=new Float32Array(bw*bh),dg=new Float32Array(bw*bh),db=new Float32Array(bw*bh)
 for(let by=0;by<bh;by++){
  const sy0=by*8,sy1=Math.min(sy0+8,h)
  const dy0=sy0*scale,dy1=sy1*scale
  for(let bx=0;bx<bw;bx++){
   const sx0=bx*8,sx1=Math.min(sx0+8,w)
   const dx0=sx0*scale,dx1=sx1*scale
   let sr=0,sg=0,sb=0,sc=0
   for(let y=sy0;y<sy1;y++){
    let p=(y*w+sx0)*4
    for(let x=sx0;x<sx1;x++,p+=4){sr+=src[p];sg+=src[p+1];sb+=src[p+2];sc++}}
   let tr=0,tg=0,tb=0,tc=0
   for(let y=dy0;y<dy1;y++){
    let p=(y*outW+dx0)*4
    for(let x=dx0;x<dx1;x++,p+=4){tr+=dst[p];tg+=dst[p+1];tb+=dst[p+2];tc++}}
   const k=by*bw+bx
   dr[k]=sr/sc-tr/tc;dg[k]=sg/sc-tg/tc;db[k]=sb/sc-tb/tc}}
 const step=8*scale
 const x0a=new Int32Array(outW),x1a=new Int32Array(outW),txa=new Float32Array(outW)
 for(let ox=0;ox<outW;ox++){
  const fx=Math.max(0,Math.min(bw-1,(ox+.5)/step-.5))
  const x0=Math.floor(fx)
  x0a[ox]=x0;x1a[ox]=Math.min(x0+1,bw-1);txa[ox]=fx-x0}
 for(let oy=0;oy<outH;oy++){
  const fy=Math.max(0,Math.min(bh-1,(oy+.5)/step-.5))
  const y0=Math.floor(fy),y1=Math.min(y0+1,bh-1),ty=fy-y0,iy=1-ty
  const r0=y0*bw,r1=y1*bw
  let p=oy*outW*4
  for(let ox=0;ox<outW;ox++,p+=4){
   const x0=x0a[ox],x1=x1a[ox],tx=txa[ox],ix=1-tx
   const w00=ix*iy,w10=tx*iy,w01=ix*ty,w11=tx*ty
   const k00=r0+x0,k10=r0+x1,k01=r1+x0,k11=r1+x1
   dst[p]=Math.max(0,Math.min(255,Math.round(dst[p]+w00*dr[k00]+w10*dr[k10]+w01*dr[k01]+w11*dr[k11])))
   dst[p+1]=Math.max(0,Math.min(255,Math.round(dst[p+1]+w00*dg[k00]+w10*dg[k10]+w01*dg[k01]+w11*dg[k11])))
   dst[p+2]=Math.max(0,Math.min(255,Math.round(dst[p+2]+w00*db[k00]+w10*db[k10]+w01*db[k01]+w11*db[k11])))}}}

const CONV0_WGSL=`
enable f16;
struct Params{w:u32,h:u32,outGroups:u32,usePrelu:u32};
@group(0) @binding(0) var<uniform> params:Params;
@group(0) @binding(1) var<storage,read> inPixels:array<u32>;
@group(0) @binding(2) var<storage,read> weights:array<mat4x4<f16>>;
@group(0) @binding(3) var<storage,read> bp:array<vec4<f16>>;
@group(0) @binding(4) var<storage,read_write> outFeat:array<vec4<f16>>;
var<workgroup> tile:array<vec4<f16>,100>;

@compute @workgroup_size(8,8,1)
fn main(@builtin(global_invocation_id) gid:vec3<u32>,@builtin(local_invocation_id) lid:vec3<u32>,@builtin(workgroup_id) wgid:vec3<u32>){
 let tid=lid.y*8u+lid.x;
 let w=params.w;
 let h=params.h;
 for(var idx=tid;idx<100u;idx+=64u){
  let ty=idx/10u;
  let tx=idx-ty*10u;
  let ix=i32(wgid.x*8u)+i32(tx)-1;
  let iy=i32(wgid.y*8u)+i32(ty)-1;
  if(ix>=0&&ix<i32(w)&&iy>=0&&iy<i32(h)){
   let p=unpack4x8unorm(inPixels[u32(iy)*w+u32(ix)]);
   tile[idx]=vec4<f16>(vec3<f16>(p.xyz),0.0h);
  }else{
   tile[idx]=vec4<f16>(0.0h);
  }
 }
 workgroupBarrier();
 let og=gid.z*4u;
 var a0=bp[og];
 var a1=bp[og+1u];
 var a2=bp[og+2u];
 var a3=bp[og+3u];
 let r0=lid.y*10u+lid.x;
 let r1=r0+10u;
 let r2=r0+20u;
 let v0=tile[r0];    let w0=og;       a0+=weights[w0]*v0;a1+=weights[w0+1u]*v0;a2+=weights[w0+2u]*v0;a3+=weights[w0+3u]*v0;
 let v1=tile[r0+1u]; let w1=16u+og;   a0+=weights[w1]*v1;a1+=weights[w1+1u]*v1;a2+=weights[w1+2u]*v1;a3+=weights[w1+3u]*v1;
 let v2=tile[r0+2u]; let w2=32u+og;   a0+=weights[w2]*v2;a1+=weights[w2+1u]*v2;a2+=weights[w2+2u]*v2;a3+=weights[w2+3u]*v2;
 let v3=tile[r1];    let w3=48u+og;   a0+=weights[w3]*v3;a1+=weights[w3+1u]*v3;a2+=weights[w3+2u]*v3;a3+=weights[w3+3u]*v3;
 let v4=tile[r1+1u]; let w4=64u+og;   a0+=weights[w4]*v4;a1+=weights[w4+1u]*v4;a2+=weights[w4+2u]*v4;a3+=weights[w4+3u]*v4;
 let v5=tile[r1+2u]; let w5=80u+og;   a0+=weights[w5]*v5;a1+=weights[w5+1u]*v5;a2+=weights[w5+2u]*v5;a3+=weights[w5+3u]*v5;
 let v6=tile[r2];    let w6=96u+og;   a0+=weights[w6]*v6;a1+=weights[w6+1u]*v6;a2+=weights[w6+2u]*v6;a3+=weights[w6+3u]*v6;
 let v7=tile[r2+1u]; let w7=112u+og;  a0+=weights[w7]*v7;a1+=weights[w7+1u]*v7;a2+=weights[w7+2u]*v7;a3+=weights[w7+3u]*v7;
 let v8=tile[r2+2u]; let w8=128u+og;  a0+=weights[w8]*v8;a1+=weights[w8+1u]*v8;a2+=weights[w8+2u]*v8;a3+=weights[w8+3u]*v8;
 if(gid.x<w&&gid.y<h){
  let z=vec4<f16>(0.0h);
  let dst=(gid.y*w+gid.x)*16u+og;
  outFeat[dst]=select(bp[16u+og]*a0,a0,a0>=z);
  outFeat[dst+1u]=select(bp[17u+og]*a1,a1,a1>=z);
  outFeat[dst+2u]=select(bp[18u+og]*a2,a2,a2>=z);
  outFeat[dst+3u]=select(bp[19u+og]*a3,a3,a3>=z);
 }
}
`

const CONV64_WGSL=`
enable f16;
struct Params{w:u32,h:u32,outGroups:u32,usePrelu:u32};
@group(0) @binding(0) var<uniform> params:Params;
@group(0) @binding(1) var<storage,read> inFeat:array<vec4<f16>>;
@group(0) @binding(2) var<storage,read> weights:array<mat4x4<f16>>;
@group(0) @binding(3) var<storage,read> bp:array<vec4<f16>>;
@group(0) @binding(4) var<storage,read_write> outFeat:array<vec4<f16>>;
var<workgroup> tile:array<vec4<f16>,400>;

@compute @workgroup_size(8,8,1)
fn main(@builtin(global_invocation_id) gid:vec3<u32>,@builtin(local_invocation_id) lid:vec3<u32>,@builtin(workgroup_id) wgid:vec3<u32>){
 let tid=lid.y*8u+lid.x;
 let w=params.w;
 let h=params.h;
 let outG=params.outGroups;
 let og=gid.z*4u;
 var a0=bp[og];
 var a1=bp[og+1u];
 var a2=bp[og+2u];
 var a3=bp[og+3u];
 let r0=lid.y*10u+lid.x;
 let r1=r0+10u;
 let r2=r0+20u;
 for(var igBase=0u;igBase<16u;igBase+=4u){
  for(var idx=tid;idx<100u;idx+=64u){
   let ty=idx/10u;
   let tx=idx-ty*10u;
   let ix=i32(wgid.x*8u)+i32(tx)-1;
   let iy=i32(wgid.y*8u)+i32(ty)-1;
   let tOff=idx*4u;
   if(ix>=0&&ix<i32(w)&&iy>=0&&iy<i32(h)){
    let src=(u32(iy)*w+u32(ix))*16u+igBase;
    tile[tOff]=inFeat[src];
    tile[tOff+1u]=inFeat[src+1u];
    tile[tOff+2u]=inFeat[src+2u];
    tile[tOff+3u]=inFeat[src+3u];
   }else{
    let z=vec4<f16>(0.0h);
    tile[tOff]=z;
    tile[tOff+1u]=z;
    tile[tOff+2u]=z;
    tile[tOff+3u]=z;
   }
  }
  workgroupBarrier();
  for(var d=0u;d<4u;d+=1u){
   let wBase=(igBase+d)*9u*outG+og;
   let v0=tile[r0*4u+d];        let w0=wBase;            a0+=weights[w0]*v0;a1+=weights[w0+1u]*v0;a2+=weights[w0+2u]*v0;a3+=weights[w0+3u]*v0;
   let v1=tile[(r0+1u)*4u+d];   let w1=wBase+outG;       a0+=weights[w1]*v1;a1+=weights[w1+1u]*v1;a2+=weights[w1+2u]*v1;a3+=weights[w1+3u]*v1;
   let v2=tile[(r0+2u)*4u+d];   let w2=wBase+2u*outG;    a0+=weights[w2]*v2;a1+=weights[w2+1u]*v2;a2+=weights[w2+2u]*v2;a3+=weights[w2+3u]*v2;
   let v3=tile[r1*4u+d];        let w3=wBase+3u*outG;    a0+=weights[w3]*v3;a1+=weights[w3+1u]*v3;a2+=weights[w3+2u]*v3;a3+=weights[w3+3u]*v3;
   let v4=tile[(r1+1u)*4u+d];   let w4=wBase+4u*outG;    a0+=weights[w4]*v4;a1+=weights[w4+1u]*v4;a2+=weights[w4+2u]*v4;a3+=weights[w4+3u]*v4;
   let v5=tile[(r1+2u)*4u+d];   let w5=wBase+5u*outG;    a0+=weights[w5]*v5;a1+=weights[w5+1u]*v5;a2+=weights[w5+2u]*v5;a3+=weights[w5+3u]*v5;
   let v6=tile[r2*4u+d];        let w6=wBase+6u*outG;    a0+=weights[w6]*v6;a1+=weights[w6+1u]*v6;a2+=weights[w6+2u]*v6;a3+=weights[w6+3u]*v6;
   let v7=tile[(r2+1u)*4u+d];   let w7=wBase+7u*outG;    a0+=weights[w7]*v7;a1+=weights[w7+1u]*v7;a2+=weights[w7+2u]*v7;a3+=weights[w7+3u]*v7;
   let v8=tile[(r2+2u)*4u+d];   let w8=wBase+8u*outG;    a0+=weights[w8]*v8;a1+=weights[w8+1u]*v8;a2+=weights[w8+2u]*v8;a3+=weights[w8+3u]*v8;
  }
  workgroupBarrier();
 }
 if(gid.x<w&&gid.y<h){
  if(params.usePrelu!=0u){
   let z=vec4<f16>(0.0h);
   a0=select(bp[outG+og]*a0,a0,a0>=z);
   a1=select(bp[outG+og+1u]*a1,a1,a1>=z);
   a2=select(bp[outG+og+2u]*a2,a2,a2>=z);
   a3=select(bp[outG+og+3u]*a3,a3,a3>=z);
  }
  let dst=(gid.y*w+gid.x)*16u+og;
  outFeat[dst]=a0;
  outFeat[dst+1u]=a1;
  outFeat[dst+2u]=a2;
  outFeat[dst+3u]=a3;
 }
}
`

const SHUFFLE_WGSL=`
enable f16;
struct Params{w:u32,h:u32,outGroups:u32,usePrelu:u32};
@group(0) @binding(0) var<uniform> params:Params;
@group(0) @binding(1) var<storage,read> inPixels:array<u32>;
@group(0) @binding(2) var<storage,read> inFeat:array<vec4<f16>>;
@group(0) @binding(3) var<storage,read_write> outPixels:array<u32>;

@compute @workgroup_size(8,8,1)
fn main(@builtin(global_invocation_id) gid:vec3<u32>){
 let px=gid.x;
 let py=gid.y;
 let w=params.w;
 let h=params.h;
 if(px>=w||py>=h){return;}
 let base=unpack4x8unorm(inPixels[py*w+px]);
 let fOff=(py*w+px)*16u;
 let outW=w*4u;
 let ox=px*4u;
 let oy=py*4u;
 for(var sy=0u;sy<4u;sy+=1u){
  let rv=vec4<f32>(inFeat[fOff+sy])+vec4<f32>(base.x);
  let gv=vec4<f32>(inFeat[fOff+4u+sy])+vec4<f32>(base.y);
  let bv=vec4<f32>(inFeat[fOff+8u+sy])+vec4<f32>(base.z);
  let row=(oy+sy)*outW+ox;
  outPixels[row]=pack4x8unorm(vec4<f32>(rv.x,gv.x,bv.x,1.0));
  outPixels[row+1u]=pack4x8unorm(vec4<f32>(rv.y,gv.y,bv.y,1.0));
  outPixels[row+2u]=pack4x8unorm(vec4<f32>(rv.z,gv.z,bv.z,1.0));
  outPixels[row+3u]=pack4x8unorm(vec4<f32>(rv.w,gv.w,bv.w,1.0));
 }
}
`

const alignUp=(n:number,a:number)=>Math.ceil(n/a)*a

/** Loads the WebGPU f16 sharpening network, or returns null when WebGPU / shader-f16 is unavailable. */
export async function createSharp(modelUrl=MODEL_URL):Promise<Sharp|null>{
 const gpu=typeof navigator!=='undefined'?(navigator as unknown as {gpu?:GpuApi}).gpu:undefined
 if(!gpu)return null
 let adapter:GpuAdapter|null=null
 try{adapter=await gpu.requestAdapter({powerPreference:'high-performance'})}catch{return null}
 if(!adapter||!adapter.features.has('shader-f16'))return null
 let device:GpuDevice
 try{device=await adapter.requestDevice({requiredFeatures:['shader-f16']})}catch{return null}
 let lost=false,disposed=false
 void device.lost.then(()=>{lost=true})
 const resp=await fetch(modelUrl)
 if(!resp.ok){device.destroy();throw new Error(`Model fetch failed (${resp.status})`)}
 const rawBuf=await resp.arrayBuffer()
 if(rawBuf.byteLength!==EXPECTED_F16*2){device.destroy();throw new Error(`Unexpected model size (${rawBuf.byteLength})`)}
 if(lost){device.destroy();throw new Error('WebGPU device lost')}

 const raw=new Uint16Array(rawBuf)
 const align=Math.max(256,device.limits.minStorageBufferOffsetAlignment)
 type LayerSpec={inCh:number;outCh:number;prelu:boolean}
 const specs:LayerSpec[]=[{inCh:3,outCh:CH,prelu:true}]
 for(let i=0;i<BODY_LAYERS;i++)specs.push({inCh:CH,outCh:CH,prelu:true})
 specs.push({inCh:CH,outCh:OUT_CH,prelu:false})

 // Pack all weights and bias/prelu vectors into two aligned GPU storage buffers.
 const wChunks:Uint16Array[]=[],bpChunks:Uint16Array[]=[]
 const wOffs:number[]=[],bpOffs:number[]=[]
 let cursor=0,wTotal=0,bpTotal=0
 for(const s of specs){
  const wCount=s.outCh*s.inCh*9
  const packed=packConvWeights(raw.subarray(cursor,cursor+wCount),s.outCh,s.inCh)
  cursor+=wCount
  const bpLen=s.prelu?s.outCh*2:s.outCh
  const bp=raw.slice(cursor,cursor+bpLen)
  cursor+=bpLen
  wOffs.push(wTotal);wChunks.push(packed);wTotal+=alignUp(packed.byteLength,align)
  bpOffs.push(bpTotal);bpChunks.push(bp);bpTotal+=alignUp(bp.byteLength,align)}

 const wHost=new Uint8Array(wTotal),bpHost=new Uint8Array(bpTotal)
 for(let i=0;i<specs.length;i++){
  wHost.set(new Uint8Array(wChunks[i].buffer,wChunks[i].byteOffset,wChunks[i].byteLength),wOffs[i])
  bpHost.set(new Uint8Array(bpChunks[i].buffer,bpChunks[i].byteOffset,bpChunks[i].byteLength),bpOffs[i])}

 const mkBuf=(size:number,usage:number)=>device.createBuffer({size,usage})
 const wBuf=mkBuf(wTotal,USAGE_STORAGE|USAGE_COPY_DST)
 const bpBuf=mkBuf(bpTotal,USAGE_STORAGE|USAGE_COPY_DST)
 device.queue.writeBuffer(wBuf,0,wHost)
 device.queue.writeBuffer(bpBuf,0,bpHost)

 const maxInPx=MAX_SIDE*MAX_SIDE,maxOutPx=maxInPx*16
 const inBuf=mkBuf(maxInPx*4,USAGE_STORAGE|USAGE_COPY_DST)
 const featA=mkBuf(maxInPx*16*8,USAGE_STORAGE)
 const featB=mkBuf(maxInPx*16*8,USAGE_STORAGE)
 const outBuf=mkBuf(maxOutPx*4,USAGE_STORAGE|USAGE_COPY_SRC)
 const stagingBuf=mkBuf(maxOutPx*4,USAGE_MAP_READ|USAGE_COPY_DST)
 const uBody=mkBuf(16,USAGE_UNIFORM|USAGE_COPY_DST)
 const uLast=mkBuf(16,USAGE_UNIFORM|USAGE_COPY_DST)
 const allBufs=[wBuf,bpBuf,inBuf,featA,featB,outBuf,stagingBuf,uBody,uLast]

 const mkPipe=(code:string)=>device.createComputePipeline({layout:'auto',compute:{module:device.createShaderModule({code}),entryPoint:'main'}})
 const pipe0=mkPipe(CONV0_WGSL)
 const pipe64=mkPipe(CONV64_WGSL)
 const pipeShuf=mkPipe(SHUFFLE_WGSL)

 type Step={pipe:GpuPipe;bg:unknown;z:number}
 const steps:Step[]=[]
 // Layer 0: inPixels -> featA
 steps.push({pipe:pipe0,z:4,bg:device.createBindGroup({layout:pipe0.getBindGroupLayout(0),entries:[
  {binding:0,resource:{buffer:uBody}},
  {binding:1,resource:{buffer:inBuf}},
  {binding:2,resource:{buffer:wBuf,offset:wOffs[0],size:wChunks[0].byteLength}},
  {binding:3,resource:{buffer:bpBuf,offset:bpOffs[0],size:bpChunks[0].byteLength}},
  {binding:4,resource:{buffer:featA}}]})})
 // Body layers 1..32 ping-pong between featA and featB; 32 is even so result ends in featA.
 for(let i=1;i<=BODY_LAYERS;i++){
  const srcF=i%2===1?featA:featB,dstF=i%2===1?featB:featA
  steps.push({pipe:pipe64,z:4,bg:device.createBindGroup({layout:pipe64.getBindGroupLayout(0),entries:[
   {binding:0,resource:{buffer:uBody}},
   {binding:1,resource:{buffer:srcF}},
   {binding:2,resource:{buffer:wBuf,offset:wOffs[i],size:wChunks[i].byteLength}},
   {binding:3,resource:{buffer:bpBuf,offset:bpOffs[i],size:bpChunks[i].byteLength}},
   {binding:4,resource:{buffer:dstF}}]})})}
 // Final conv (48 ch, no PReLU): featA -> featB
 const lastIdx=specs.length-1
 steps.push({pipe:pipe64,z:3,bg:device.createBindGroup({layout:pipe64.getBindGroupLayout(0),entries:[
  {binding:0,resource:{buffer:uLast}},
  {binding:1,resource:{buffer:featA}},
  {binding:2,resource:{buffer:wBuf,offset:wOffs[lastIdx],size:wChunks[lastIdx].byteLength}},
  {binding:3,resource:{buffer:bpBuf,offset:bpOffs[lastIdx],size:bpChunks[lastIdx].byteLength}},
  {binding:4,resource:{buffer:featB}}]})})
 // PixelShuffle 4x + nearest residual: featB + inPixels -> outBuf
 const shufBg=device.createBindGroup({layout:pipeShuf.getBindGroupLayout(0),entries:[
  {binding:0,resource:{buffer:uBody}},
  {binding:1,resource:{buffer:inBuf}},
  {binding:2,resource:{buffer:featB}},
  {binding:3,resource:{buffer:outBuf}}]})

 let chain:Promise<unknown>=Promise.resolve()
 const checkAlive=()=>{if(lost)throw new Error('WebGPU device lost');if(disposed)throw new Error('Sharp disposed')}

 const execute=async(rgba:ImageData):Promise<ImageData>=>{
  checkAlive()
  const {width:w,height:h}=rgba
  if(w<=0||h<=0||w>MAX_SIDE||h>MAX_SIDE)throw new Error(`Input size ${w}x${h} exceeds ${MAX_SIDE}`)
  if(rgba.data.byteLength!==w*h*4)throw new Error('Invalid ImageData buffer length')
  device.queue.writeBuffer(inBuf,0,rgba.data.buffer,rgba.data.byteOffset,rgba.data.byteLength)
  device.queue.writeBuffer(uBody,0,new Uint32Array([w,h,16,1]))
  device.queue.writeBuffer(uLast,0,new Uint32Array([w,h,12,0]))
  const wgX=Math.ceil(w/8),wgY=Math.ceil(h/8)
  const outW=w*4,outH=h*4,outBytes=outW*outH*4

  // Split layer dispatches across multiple queue.submit calls so the map stays responsive.
  for(let start=0;start<steps.length;start+=CHUNK_LAYERS){
   checkAlive()
   const end=Math.min(start+CHUNK_LAYERS,steps.length)
   const enc=device.createCommandEncoder()
   for(let i=start;i<end;i++){
    const s=steps[i],pass=enc.beginComputePass()
    pass.setPipeline(s.pipe);pass.setBindGroup(0,s.bg);pass.dispatchWorkgroups(wgX,wgY,s.z);pass.end()}
   if(end===steps.length){
    const pass=enc.beginComputePass()
    pass.setPipeline(pipeShuf);pass.setBindGroup(0,shufBg);pass.dispatchWorkgroups(wgX,wgY,1);pass.end()
    enc.copyBufferToBuffer(outBuf,0,stagingBuf,0,outBytes)}
   device.queue.submit([enc.finish()])
   if(end<steps.length)await device.queue.onSubmittedWorkDone()}

  checkAlive()
  await stagingBuf.mapAsync(MAP_READ,0,outBytes)
  let outData:Uint8ClampedArray
  try{
   const view=new Uint8Array(stagingBuf.getMappedRange(0,outBytes))
   outData=new Uint8ClampedArray(outBytes)
   outData.set(view)
  }finally{try{stagingBuf.unmap()}catch{}}
  checkAlive()
  preserveTone(rgba.data,outData,w,h,4)
  return new ImageData(outData as Uint8ClampedArray<ArrayBuffer>,outW,outH)}

 return{
  run(rgba:ImageData){
   const next=chain.then(()=>execute(rgba))
   chain=next.catch(()=>{})
   return next},
  dispose(){
   if(disposed)return
   disposed=true
   for(const b of allBufs)try{b.destroy()}catch{}
   try{device.destroy()}catch{}}}}
