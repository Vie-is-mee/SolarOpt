const size=1024,stride=size*3

// Both axes have the same scale. Repeat the edge of the crop, even inside a larger image.
function cubicAxis(w:number){
 const index=new Int32Array(size*4),weight=new Float32Array(size*4),a=-.75
 for(let i=0;i<size;i++){
  const p=(i+.5)*w/size-.5,j=Math.floor(p),t=p-j,u=1-t,k=i*4
  for(let d=0;d<4;d++)index[k+d]=Math.min(w-1,Math.max(0,j+d-1))
  weight[k]=a*t*u*u
  weight[k+1]=1+((a+2)*t-(a+3))*t*t
  weight[k+2]=1+((a+2)*u-(a+3))*u*u
  weight[k+3]=a*u*t*t
 }
 return {index,weight}
}

export function cubicTile(rgba:Uint8ClampedArray|Uint8Array,n:number,[x,y,w]:[number,number,number]){
 if(![n,x,y,w].every(Number.isInteger)||rgba.length!==4*n*n||w<1||x<0||y<0||x+w>n||y+w>n)throw new RangeError('Invalid outline crop')
 const rgb=new Float32Array(size*stride)
 if(w===size){
  for(let j=0,k=0;j<w;j++){
   let p=4*((y+j)*n+x)
   for(let i=0;i<w;i++,p+=4){rgb[k++]=rgba[p];rgb[k++]=rgba[p+1];rgb[k++]=rgba[p+2]}
  }
  return rgb
 }
 const {index,weight}=cubicAxis(w)
 // Only four horizontal rows are live. Keep their overshoot until the vertical pass.
 const rows=Array.from({length:4},()=>new Float32Array(stride)),seen=[-1,-1,-1,-1]
 function row(j:number){
  const slot=j%4,r=rows[slot]
  if(seen[slot]===j)return r
  const start=4*((y+j)*n+x)
  for(let i=0,k=0;i<index.length;i+=4){
   const a=start+4*index[i],b=start+4*index[i+1],c=start+4*index[i+2],d=start+4*index[i+3]
   for(let l=0;l<3;l++)r[k++]=rgba[a+l]*weight[i]+rgba[b+l]*weight[i+1]+rgba[c+l]*weight[i+2]+rgba[d+l]*weight[i+3]
  }
  seen[slot]=j
  return r
 }
 for(let i=0,k=0;i<index.length;i+=4){
  const a=row(index[i]),b=row(index[i+1]),c=row(index[i+2]),d=row(index[i+3])
  for(let j=0;j<stride;j++){
   const v=a[j]*weight[i]+b[j]*weight[i+1]+c[j]*weight[i+2]+d[j]*weight[i+3]
   rgb[k++]=Math.max(0,Math.min(255,Math.round(v)))
  }
 }
 return rgb
}

export function packMasks(low:Float32Array){
 if(low.length!==4*256*256)throw new RangeError('Invalid outline masks')
 const data=new DataView(new ArrayBuffer(low.length*2)),bytes=new Uint8Array(data.buffer)
 for(let i=0;i<low.length;i++){
  const v=low[i]
  if(!Number.isFinite(v))throw new Error('Invalid mask value')
  // Coarser steps move the straightened outline: 8 bits changed 2 roofs in 20 beyond recognition.
  data.setInt16(i*2,Math.sign(v)*Math.max(1,Math.min(32767,Math.round(Math.abs(v)*1000))),true)
 }
 let binary=''
 for(let i=0;i<bytes.length;i+=8192)binary+=String.fromCharCode(...bytes.subarray(i,i+8192))
 return btoa(binary)
}
