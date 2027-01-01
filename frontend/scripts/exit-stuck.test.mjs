import {test} from 'node:test'
import assert from 'node:assert/strict'
import {readFile} from 'node:fs/promises'
import ts from 'typescript'

const app=await readFile(new URL('../src/App.tsx',import.meta.url),'utf8'),tree=ts.createSourceFile('App.tsx',app,ts.ScriptTarget.Latest,true,ts.ScriptKind.TSX)
let reset,warning
function visit(n){
 if(ts.isFunctionDeclaration(n)&&n.name?.text==='resetProject')reset=n
 if(ts.isJsxExpression(n)&&n.expression?.getText(tree).startsWith('exitStuck&&onExit&&'))warning=n.expression
 ts.forEachChild(n,visit)
}
visit(tree);assert(reset&&warning)
const source=ts.transpileModule(reset.getText(tree)+'\nfunction renderWarning(){return '+warning.getText(tree)+'}',{compilerOptions:{target:ts.ScriptTarget.ES2022,jsx:ts.JsxEmit.React}}).outputText
const React={createElement:(type,props,...children)=>({type,props:props??{},children})}
const make=(flush,onExit)=>new Function('React','Icon','flushDraftNow','onExit','let exitStuck=false;function setExitStuck(v){exitStuck=v};'+source+';return {resetProject,renderWarning}')(React,()=>null,flush,onExit)
const buttons=node=>node?.type==='button'?[node]:(node?.children??[]).flatMap(buttons)

test('failed save offers Vẫn thoát and that click exits without retrying or clearing the draft',async()=>{
 let saves=0,exits=0
 const h=make(async()=>{saves++;return false},()=>exits++)
 assert.equal(h.renderWarning(),false)
 await h.resetProject();assert.equal(exits,0);assert.equal(saves,1)
 const alert=h.renderWarning();assert.equal(alert.props.role,'alert')
 const force=buttons(alert).find(b=>b.children.includes('Vẫn thoát'));assert(force)
 force.props.onClick();assert.equal(exits,1);assert.equal(saves,1)
})

test('retry saves again and only exits after success; no warning without an exit callback',async()=>{
 let saves=0,exits=0
 const h=make(async()=>++saves>1,()=>exits++)
 await h.resetProject()
 buttons(h.renderWarning()).find(b=>b.children.includes('Lưu lại rồi thoát')).props.onClick()
 await new Promise(resolve=>setImmediate(resolve))
 assert.equal(saves,2);assert.equal(exits,1);assert.equal(h.renderWarning(),false)
 assert.equal(make(async()=>false,undefined).renderWarning(),false)
})
