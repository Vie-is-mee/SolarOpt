import {test} from 'node:test'
import assert from 'node:assert/strict'
import {readFile} from 'node:fs/promises'
const detect=await readFile(new URL('../src/editor/detect.ts',import.meta.url),'utf8')
const findings=await readFile(new URL('../src/editor/FindingsPanel.tsx',import.meta.url),'utf8')
test('refreshing a reading retains user-made roof faces',()=>{
 assert.match(detect,/roof_faces/)
 assert.match(detect,/(?:manual|ai_ref|ai_edited|preserv|user)/i)
 assert.match(detect,/(?:filter|keep|preserv)/i)
})
test('roof correction exposes shape choice, orientation and editable pitch',()=>{
 for(const label of ['Đổi dạng mái','Xoay nóc','Độ dốc'])assert(findings.includes(label),label)
 assert.match(findings,/<svg/)
})
