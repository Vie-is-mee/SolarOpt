import test from 'node:test'
import assert from 'node:assert/strict'
import {loadTs} from './tsload.mjs'

const net=await loadTs('editor/sharpNet')
const tiles=await loadTs('editor/sharpTiles')

test('netUrl and parseNetUrl round-trip Esri template with query string',()=>{
 const tpl='https://services.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}?blankTile=false'
 const u=tiles.netUrl(tpl,19)
 assert.ok(u.startsWith('net://')&&u.endsWith('/{z}/{x}/{y}'))
 const concrete=u.replace('{z}','20').replace('{x}','835210').replace('{y}','491322')
 const p=tiles.parseNetUrl(concrete)
 assert.deepEqual(p,{template:tpl,z:20,x:835210,y:491322})
 assert.equal(tiles.parseNetUrl('https://example.com/19/1/2'),null)
})

test('child <-> parent tile mapping at z+1 and z+2',()=>{
 const px=417605,py=245661,native=19
 for(const cz of [20,21]){
  const scale=2**(cz-native)
  const kids=tiles.childTiles(native,px,py,cz)
  assert.equal(kids.length,scale*scale)
  const covered=new Set()
  for(const k of kids){
   const pRaw=tiles.parentTile(k.z,k.x,k.y,native,256)
   assert.equal(pRaw.z,native)
   assert.equal(pRaw.x,px)
   assert.equal(pRaw.y,py)
   assert.equal(pRaw.size,256/scale)
   const pSharp=tiles.parentTile(k.z,k.x,k.y,native,1024)
   assert.equal(pSharp.size,1024/scale)
   assert.equal(pSharp.sx,pSharp.ox*(1024/scale))
   assert.equal(pSharp.sy,pSharp.oy*(1024/scale))
   covered.add(`${pSharp.ox},${pSharp.oy}`)
  }
  assert.equal(covered.size,scale*scale)
 }
})

test('prioritizeTiles orders closest to center, prunes off-screen, and caps at 12',()=>{
 const all=[]
 for(let y=10;y<15;y++)for(let x=20;x<25;x++)all.push({z:19,x,y})
 const center={x:22.4,y:12.6}
 const bounds={minX:21,maxX:24,minY:11,maxY:14}
 const out=tiles.prioritizeTiles(all,center,bounds,12)
 assert.equal(out.length,12)
 // Every kept tile is within bounds.
 for(const t of out){
  assert.ok(t.x>=bounds.minX&&t.x<=bounds.maxX)
  assert.ok(t.y>=bounds.minY&&t.y<=bounds.maxY)
 }
 // First tile is the one containing center (22, 12).
 assert.deepEqual({x:out[0].x,y:out[0].y},{x:22,y:12})
 // Non-decreasing squared distance to center.
 let prev=-1
 for(const t of out){
  const d=(t.x+.5-center.x)**2+(t.y+.5-center.y)**2
  assert.ok(d>=prev-1e-12)
  prev=d
 }
})

test('patchPlan and assemblePatchPixels stitch neighbors and replicate missing edges',()=>{
 const plan=tiles.patchPlan(256,128,12)
 assert.equal(plan.length,4)
 for(const p of plan){
  assert.equal(p.width,152)
  assert.equal(p.height,152)
  assert.equal(p.cropX,12)
  assert.equal(p.cropY,12)
  assert.equal(p.cropSize,128)
  assert.equal(p.sources.length,4)
 }

 // Synthetic 16x16 tiles split into 4 patches of 8 with pad=2 (12x12 padded).
 const tileSize=16,patchSize=8,pad=2,pw=12
 const makeTile=(tx,ty)=>{
  const buf=new Uint8ClampedArray(tileSize*tileSize*4)
  for(let y=0;y<tileSize;y++)for(let x=0;x<tileSize;x++){
   const i=(y*tileSize+x)*4
   buf[i]=(tx+1)*60+x
   buf[i+1]=(ty+1)*60+y
   buf[i+2]=((tx+1)*3+(ty+1))*20
   buf[i+3]=255
  }
  return buf
 }
 const grid=new Map()
 for(let dy=-1;dy<=1;dy++)for(let dx=-1;dx<=1;dx++)grid.set(`${dx},${dy}`,makeTile(dx,dy))

 // Full neighborhood: top-left patch (0,0) gets left (-1,0), top (0,-1), corner (-1,-1).
 const p00=tiles.assemblePatchPixels(tileSize,patchSize,pad,0,0,(dx,dy)=>grid.get(`${dx},${dy}`)??null)
 const p10=tiles.assemblePatchPixels(tileSize,patchSize,pad,1,0,(dx,dy)=>grid.get(`${dx},${dy}`)??null)
 const px=(buf,x,y)=>{const i=(y*pw+x)*4;return [buf[i],buf[i+1],buf[i+2],buf[i+3]]}

 // Corner pixel (0,0) of p00 comes from (-1,-1) at (14,14).
 assert.deepEqual(px(p00,0,0),[0*60+14,0*60+14,0,255])
 // Overlap between p00 (cols 8..11) and p10 (cols 0..3) must be bit-for-bit identical.
 for(let y=0;y<pw;y++)for(let dx=0;dx<pad*2;dx++){
  assert.deepEqual(px(p00,patchSize+dx,y),px(p10,dx,y))
 }

 // Missing all neighbors: margin pixels replicate the nearest edge of centre tile (0,0).
 const pMiss=tiles.assemblePatchPixels(tileSize,patchSize,pad,0,0,(dx,dy)=>dx===0&&dy===0?grid.get('0,0'):null)
 const centerTopLeft=px(pMiss,pad,pad)
 assert.deepEqual(px(pMiss,0,0),centerTopLeft)
 assert.deepEqual(px(pMiss,0,pad+3),px(pMiss,pad,pad+3))
 assert.deepEqual(px(pMiss,pad+5,0),px(pMiss,pad+5,pad))

 // Only left neighbor present, top & corner missing: corner replicates top row of left neighbor.
 const pHalf=tiles.assemblePatchPixels(tileSize,patchSize,pad,0,0,(dx,dy)=>(dx===0&&dy===0)||(dx===-1&&dy===0)?grid.get(`${dx},${dy}`):null)
 assert.deepEqual(px(pHalf,0,0),px(pHalf,0,pad))
 assert.deepEqual(px(pHalf,1,1),px(pHalf,1,pad))

 // Left and top neighbors present, only corner (-1,-1) missing: corner blends adjacent edges (never black).
 const pNoCorner=tiles.assemblePatchPixels(tileSize,patchSize,pad,0,0,(dx,dy)=>dx===-1&&dy===-1?null:grid.get(`${dx},${dy}`)??null)
 const a=px(pNoCorner,0,pad),b=px(pNoCorner,pad,0)
 assert.deepEqual(px(pNoCorner,0,0),[(a[0]+b[0])>>1,(a[1]+b[1])>>1,(a[2]+b[2])>>1,255])
})

test('packConvWeights matches naive 3x3 pad-1 convolution via WGSL column-major mat4x4',()=>{
 // Test both 3->8 (channel-padded like conv0) and 8->12 (like body / conv_last).
 for(const [inCh,outCh] of [[3,8],[8,12]]){
  const w=5,h=4
  const rng=(seed=>{let s=seed;return()=>{s=(s*1664525+1013904223)>>>0;return (s/4294967296-.5)*1.5}})(inCh*31+outCh)
  const input=new Float32Array(h*w*inCh)
  for(let i=0;i<input.length;i++)input[i]=net.f16ToF32(net.f32ToF16(rng()))

  const rawF32=new Float32Array(outCh*inCh*9)
  const rawF16=new Uint16Array(rawF32.length)
  for(let i=0;i<rawF32.length;i++){
   rawF16[i]=net.f32ToF16(rng())
   rawF32[i]=net.f16ToF32(rawF16[i])
  }
  const bias=new Float32Array(outCh)
  for(let o=0;o<outCh;o++)bias[o]=net.f16ToF32(net.f32ToF16(rng()*.2))

  // Naive 3x3 pad-1 convolution.
  const naive=new Float32Array(h*w*outCh)
  for(let y=0;y<h;y++)for(let x=0;x<w;x++)for(let o=0;o<outCh;o++){
   let sum=bias[o]
   for(let ky=0;ky<3;ky++)for(let kx=0;kx<3;kx++){
    const iy=y+ky-1,ix=x+kx-1
    if(iy<0||iy>=h||ix<0||ix>=w)continue
    for(let i=0;i<inCh;i++)sum+=rawF32[((o*inCh+i)*3+ky)*3+kx]*input[(iy*w+ix)*inCh+i]
   }
   naive[(y*w+x)*outCh+o]=sum
  }

  // Packed mat4x4<f16> convolution using WGSL column-major layout: mat[col*4 + row] * vec[col].
  const packed=net.packConvWeights(rawF16,outCh,inCh)
  const outG=outCh>>2,inG=Math.ceil(inCh/4)
  const got=new Float32Array(h*w*outCh)
  for(let y=0;y<h;y++)for(let x=0;x<w;x++){
   for(let og=0;og<outG;og++){
    const acc=[bias[og*4],bias[og*4+1],bias[og*4+2],bias[og*4+3]]
    for(let ig=0;ig<inG;ig++){
     for(let ky=0;ky<3;ky++)for(let kx=0;kx<3;kx++){
      const iy=y+ky-1,ix=x+kx-1
      if(iy<0||iy>=h||ix<0||ix>=w)continue
      const vec=[0,0,0,0]
      for(let c=0;c<4;c++)if(ig*4+c<inCh)vec[c]=input[(iy*w+ix)*inCh+ig*4+c]
      const mBase=((ig*9+ky*3+kx)*outG+og)*16
      for(let c=0;c<4;c++){
       const vc=vec[c]
       for(let r=0;r<4;r++)acc[r]+=net.f16ToF32(packed[mBase+c*4+r])*vc
      }
     }
    }
    for(let r=0;r<4;r++)got[(y*w+x)*outCh+og*4+r]=acc[r]
   }
  }

  let maxErr=0
  for(let i=0;i<naive.length;i++)maxErr=Math.max(maxErr,Math.abs(naive[i]-got[i]))
  assert.ok(maxErr<1e-4,`inCh=${inCh} outCh=${outCh} maxErr=${maxErr}`)
 }
})

test('preserveTone removes low-frequency colour drift while keeping high-frequency detail',()=>{
 const w=16,h=16,scale=4,outW=w*scale,outH=h*scale
 const src=new Uint8ClampedArray(w*h*4)
 const dst=new Uint8ClampedArray(outW*outH*4)

 // 1) Constant colour shift across the whole image is cancelled cleanly.
 for(let y=0;y<h;y++)for(let x=0;x<w;x++){
  const i=(y*w+x)*4
  src[i]=100;src[i+1]=140;src[i+2]=80;src[i+3]=255
 }
 for(let y=0;y<outH;y++)for(let x=0;x<outW;x++){
  const i=(y*outW+x)*4
  // Add +18, -22, +12 tint plus zero-mean +-10 high-frequency detail.
  const hf=((x+y)&1)?10:-10
  dst[i]=100+18+hf;dst[i+1]=140-22+hf;dst[i+2]=80+12-hf;dst[i+3]=255
 }
 net.preserveTone(src,dst,w,h,scale)
 for(let y=0;y<outH;y++)for(let x=0;x<outW;x++){
  const i=(y*outW+x)*4,hf=((x+y)&1)?10:-10
  assert.ok(Math.abs(dst[i]-(100+hf))<=1)
  assert.ok(Math.abs(dst[i+1]-(140+hf))<=1)
  assert.ok(Math.abs(dst[i+2]-(80-hf))<=1)
  assert.equal(dst[i+3],255)
 }

 // 2) Spatially varying tint between left and right 8x8 blocks interpolates smoothly without hard seam.
 const src2=new Uint8ClampedArray(w*h*4)
 const dst2=new Uint8ClampedArray(outW*outH*4)
 for(let i=0;i<src2.length;i+=4){src2[i]=120;src2[i+1]=120;src2[i+2]=120;src2[i+3]=255}
 for(let y=0;y<outH;y++)for(let x=0;x<outW;x++){
  const i=(y*outW+x)*4
  const shift=x<outW/2?30:-30
  dst2[i]=120+shift;dst2[i+1]=120;dst2[i+2]=120;dst2[i+3]=255
 }
 net.preserveTone(src2,dst2,w,h,scale)
 // At left block centre (x=16) and right block centre (x=48), colour is restored to ~120.
 const leftCenter=dst2[(16*outW+16)*4],rightCenter=dst2[(16*outW+48)*4]
 assert.ok(Math.abs(leftCenter-120)<=1,`leftCenter=${leftCenter}`)
 assert.ok(Math.abs(rightCenter-120)<=1,`rightCenter=${rightCenter}`)

 // 3) Non-multiple-of-8 image size (5x6) runs without NaN or bounds errors.
 const sw=5,sh=6,s3=new Uint8ClampedArray(sw*sh*4).fill(90),d3=new Uint8ClampedArray(sw*4*sh*4*4).fill(110)
 net.preserveTone(s3,d3,sw,sh,4)
 assert.ok(Math.abs(d3[0]-90)<=1)
})
