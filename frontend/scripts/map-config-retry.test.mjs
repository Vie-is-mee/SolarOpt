import {test} from 'node:test'
import assert from 'node:assert/strict'
import {loadTs} from './tsload.mjs'
const {loadWithRetry}=await loadTs('editor/mapImagery')
test('a sleeping server is asked again until it answers, then left alone',async()=>{
 let asked=0;const waited=[],pause=async ms=>{waited.push(ms)}
 assert.equal(await loadWithRetry(async()=>{if(++asked<3)throw new Error('asleep');return 'ready'},[1,2,3],pause),'ready')
 assert.equal(asked,3);assert.deepEqual(waited,[1,2])
 asked=0;assert.equal(await loadWithRetry(async()=>{asked++;throw new Error('down')},[1,2],pause),null);assert.equal(asked,3)
})
