import test from 'node:test'
import assert from 'node:assert/strict'
import {Vector3} from 'three'
import {moduleUrl} from './tsload.mjs'

// Bare imports cannot resolve relative to a data URL.
const source=Buffer.from(moduleUrl('components/panelField').split(',')[1],'base64').toString()
const code=source.replace(/from ['"]three['"]/,()=>`from '${import.meta.resolve('three')}'`)
const {panelPose,panelRows,railEnds}=await import('data:text/javascript;base64,'+Buffer.from(code).toString('base64'))
const seat=(x,y=0,rotation_deg=0,face='a')=>({p:{x,y,width_m:1,height_m:2,rotation_deg},face,roof:()=>4})
const near=(a,b)=>assert.ok(Math.abs(a-b)<1e-8,`${a} != ${b}`)

test('rows sort without closing real gaps or crossing roof seams',()=>{
 const seats=[seat(1.03),seat(0),seat(3.09),seat(2.06,0,0,'b'),seat(0,2.03)]
 assert.deepEqual(panelRows(seats,.03),[[1,0],[2],[3],[4]])
 const [a,b]=railEnds(panelPose(seats[1],0),panelPose(seats[0],0),1)
 near(a.x,-.06);near(b.x,2.09);near(a.y,4.075);near(b.z,-1.56)
})
test('rows follow rotated local axes and keep tracker pivots independent',()=>{
 const pair=[seat(2,1.02,90),seat(2,0,90)]
 assert.deepEqual(panelRows(pair,.02),[[1,0]])
 assert.deepEqual(panelRows(pair.map(s=>({...s,mount:'tracker'})),.02),[[0],[1]])
})
test('flush frame has 90 mm normal clearance on a sloped roof',()=>{
 const pose=panelPose({...seat(3,2,27),roof:(x,y)=>4+.25*x-.1*y},0)
 const normal=new Vector3(-.25,1,-.1).normalize()
 for(const c of pose.corners)near(c.clone().sub(new Vector3(0,4.005,0)).dot(normal)-.03,.09)
 near(pose.n.dot(normal),1)
})
test('landscape glass maps its long edge to texture V and sits below the rim',()=>{
 const s=seat(3);s.p.width_m=2;s.p.height_m=1
 const {glass}=panelPose(s,0)
 near(new Vector3().setFromMatrixColumn(glass,1).length(),1.978)
 near(new Vector3().setFromMatrixColumn(glass,0).length(),.978)
 near(new Vector3().applyMatrix4(glass).y,4.1235)
 assert.ok(glass.determinant()>0)
})
test('rack uses the drawn footprint and raises the low edge by 30 cm',()=>{
 const {corners}=panelPose({...seat(0),mount:'tilted_rack',tilt:30,az:180},0)
 near(corners[0].y,4.3);near(corners[2].y,4.3+2*Math.tan(Math.PI/6))
 near(corners[0].z-corners[2].z,2)
})
test('tracker follows east and west, clamps, and parks flat at night',()=>{
 const pose=(azimuth_deg,altitude_deg)=>panelPose({...seat(0),mount:'tracker'},0,{azimuth_deg,altitude_deg},30)
 const east=pose(90,5),west=pose(270,5)
 near(east.w,1);near(east.n.x,.5);near(west.n.x,-.5)
 near(east.at(0,0,0).y,5.1);near(east.corners[1].x-east.corners[0].x,Math.cos(Math.PI/6))
 near(pose(270,-1).n.y,1)
})
