import {test} from 'node:test'
import assert from 'node:assert/strict'
import {loadTs} from './tsload.mjs'

const S=await loadTs('editor/skyLight')
const flat=v=>Object.values(v).flatMap(x=>typeof x==='object'?Object.values(x).filter(n=>typeof n==='number'):[x])

test('every sun height gives finite light within range, without jumps',()=>{
 let last=null
 for(let alt=-20;alt<=90;alt+=.25)for(const clear of [1]){const L=S.skyLight(alt,clear)
  assert.ok(flat(L).every(Number.isFinite),`alt ${alt}`)
  assert.ok(L.map.max>0&&L.map.max<=1&&L.shadow>=0&&L.shadow<=.6&&L.map.washOpacity<.4)
  if(last&&alt>-6)assert.ok(Math.abs(L.map.max-last.map.max)<.06&&Math.abs(L.skyPower-last.skyPower)<.05,`jump at ${alt}`)
  last=L}})
test('low sun is weaker and warmer than noon',()=>{const a=S.skyLight(5),b=S.skyLight(70)
 assert.ok(a.sunPower<b.sunPower*.5&&a.sun[2]/a.sun[0]<b.sun[2]/b.sun[0]-.3)})
test('overcast keeps the ground lit and nearly removes shadows',()=>{const a=S.skyLight(60,.06),b=S.skyLight(60,1)
 assert.ok(a.shadow<b.shadow*.4&&a.skyPower>b.skyPower&&a.map.saturation<0)})
test('clearness reads the month and hour, and never invents clouds without weather',()=>{
 const w={dni:Array.from({length:288},(_,i)=>i<24?800:100)}
 assert.equal(S.clearness('month',null,1,12,60),1);assert.equal(S.clearness('clear',w,6,12,60),1)
 assert.ok(S.clearness('month',w,1,12,60)>.8&&S.clearness('month',w,6,12,60)<.2)
 for(const h of [0,.2,11.99,23.9])assert.ok(S.clearness('month',w,12,h,30)<=1)})
