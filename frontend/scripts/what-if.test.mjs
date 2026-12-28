import {test} from 'node:test'
import assert from 'node:assert/strict'
import {loadTs} from './tsload.mjs'
const {applyIdeas,clash,customerFor,findings,running,worksOf,signed,span}=await loadTs('whatIf')
const {emptyCustomer}=await loadTs('advisorTypes')
const {readRoof}=await loadTs('projectDraft')

const outcome=panel_count=>({panel_count,peak_power_kwp:0,annual_energy_kwh:0,shading_loss_pct:0,investment_vnd:0,annual_saving_vnd:0,payback_years:null,npv_vnd:0})
const f=(id,changes,extra={})=>({idea:{id,title:id,changes,evidence:'',who:'',cost_low_vnd:0,cost_high_vnd:0,doubt:''},pitch:'',tested:{idea_id:id,status:'ok',reason:'',outcome:outcome(8),delta_panels:3,delta_energy_kwh:0,delta_saving_vnd:0,delta_npv_vnd:0,net_low_vnd:0,net_high_vnd:0,moved_to:{},...extra}})
const config={mounting:'tilted_rack',budget_vnd:5}
const objects=[{id:'a',x:1,y:1,height_m:2,clear_height_m:0},{id:'b',x:3,y:3,height_m:9,clear_height_m:4},{id:'c',x:5,y:5,height_m:2}]

test('chosen ideas change only what they name',()=>{
 const before=structuredClone([config,objects]),r=applyIdeas(config,objects,{},emptyCustomer(),[f('N1',[{kind:'move_obstacle',obstacle_id:'a'},{kind:'mounting',mounting:'flush'}],{moved_to:{a:[.2,.4]}}),f('N2',[{kind:'lower_obstacle',obstacle_id:'b',new_height_m:3},{kind:'remove_obstacle',obstacle_id:'c'}])],10)
 assert.deepEqual(r.obstacles.map(o=>[o.id,o.x,o.y,o.height_m,o.clear_height_m]),[['a',.2,.4,2,0],['b',3,3,3,3]])
 assert.equal(r.config.mounting,'flush');assert.deepEqual([config,objects],before)
})
test('the panel budget makes room for the larger layout and is never cut',()=>{
 assert.equal(applyIdeas(config,objects,{},emptyCustomer(),[f('N1',[{kind:'remove_obstacle',obstacle_id:'c'}])],10).config.budget_vnd,80)
 assert.equal(applyIdeas({...config,budget_vnd:999},objects,{},emptyCustomer(),[f('N1',[{kind:'remove_obstacle',obstacle_id:'c'}])],10).config.budget_vnd,999)
})
test('ideas on the same object or setting clash',()=>{
 const a=f('N1',[{kind:'move_obstacle',obstacle_id:'a'}]).idea,b=f('N2',[{kind:'remove_obstacle',obstacle_id:'a'}]).idea,c=f('N3',[{kind:'mounting',mounting:'flush'}]).idea
 assert.equal(clash(a,b),true);assert.equal(clash(a,c),false);assert.equal(clash(a,a),false)
})
test('picks come first, in the order given, and the rest by worth',()=>{
 const all=[f('N1',[],{net_low_vnd:1}),f('N2',[],{net_low_vnd:5}),f('N3',[],{net_low_vnd:9})]
 const r=findings({ideas:all.map(v=>v.idea),tested:all.map(v=>v.tested),picks:[{idea_id:'N1',pitch:'x',refs:[]},{idea_id:'gone',pitch:'',refs:[]}]})
 assert.deepEqual([r.picks.map(v=>v.idea.id),r.rest.map(v=>v.idea.id)],[['N1'],['N3','N2']])
})
test('the bill typed in finance is used when the advisor has none',()=>{
 const c=customerFor(emptyCustomer(),{customer_type:'industrial',monthly_use_kwh:900,load_profile:'factory_1'})
 assert.equal(c.monthly_kwh,900);assert.equal(c.tariff,'business');assert.ok(c.daytime_share_pct>50)
 assert.equal(customerFor({...emptyCustomer(),monthly_bill_vnd:7},{monthly_use_kwh:900}).monthly_kwh,null)
})
test('small helpers',()=>{
 assert.equal(running({status:'computing'}),true);assert.equal(running({status:'done'}),false);assert.equal(running(null),false)
 assert.equal(signed(-1200),'−1.200');assert.equal(span(5e6,5e6).includes('đến'),false)
})
test('site work stays with the project until ticked off',()=>{
 const tank=f('N1',[{kind:'move_obstacle',obstacle_id:'a'}]),rack=f('N2',[{kind:'mounting',mounting:'flush'}])
 tank.idea.cost_low_vnd=2e6;tank.idea.cost_high_vnd=4e6
 const works=worksOf([tank,rack])
 assert.equal(works.length,1);assert.match(works[0],/ước tính .* đến /)
 assert.deepEqual(readRoof(JSON.parse(JSON.stringify({measured:{},panelMass:null,works}))).works,works)
 assert.equal('works' in readRoof({works:[1,' ']}),false)
})
