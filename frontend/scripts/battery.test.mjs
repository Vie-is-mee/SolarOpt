import {test} from 'node:test'
import assert from 'node:assert/strict'
import {loadTs} from './tsload.mjs'
const {batteryFlow,batteryDay,batteryLimits,batteryFields}=await loadTs('battery')
const {defaultEconomics,calculateEconomics,calculateScenarios,compareBatteries,economicsErrors}=await loadTs('economics')
const {hourlyLoads,DAY_TYPES,DAY_KINDS}=await loadTs('loadProfiles')
const {DAYS}=await loadTs('yieldLosses')
const season=[1,1.15,1.25,1.25,1.05,1.05,.95,.9,.9,.95,.8,.9]
const profile=Array.from({length:288},(_,i)=>{const m=Math.floor(i/24),h=i%24+.5;return h>6&&h<18?season[m]*7.6*Math.sin(Math.PI*(h-6)/12):0})
const annual=profile.reduce((s,v,i)=>s+v*DAYS[Math.floor(i/24)],0),site={profile,latitude:10.78}
const c={kind:'residential',profile:'away_day',monthlyKwh:500,voltage:'low',latitude:10.78}
const a={...defaultEconomics(),monthly_use_kwh:500,load_profile:'away_day'}
const near=(actual,expected,tolerance=1e-6)=>assert(Math.abs(actual-expected)<=tolerance,actual+' != '+expected)
const references=[
 [c,{kwh:5},1642.5,1478.25,4483340.66],
 [c,{kwh:10},3285,2956.5,8013338.12],
 [c,{kwh:30},4166.4644,3749.818,9649123.07],
 [c,{kwh:10,powerKw:1},3284.8009,2956.3208,8012970.18],
 [c,{kwh:10,efficiencyPct:100,dodPct:100,reservePct:0},3562.0658,3562.0658,9263652.90],
 [{...c,profile:'home_day'},{kwh:10},3224.2403,2901.8163,7129067.41],
 [{...c,kind:'business',profile:'shop',monthlyKwh:3000},{kwh:5},445.4541,400.9087,1626593.78],
 [{...c,kind:'business',profile:'shop',monthlyKwh:3000},{kwh:10},772.7173,695.4455,2663407.19],
 [{...c,kind:'business',profile:'shop',monthlyKwh:3000},{kwh:30},1142.2501,1028.0251,3383096.21],
 [{...c,kind:'industrial',profile:'continuous',monthlyKwh:9000},{kwh:10},0,0,0],
]
test('all independent battery reference figures',()=>{for(const [load,b,charge,delivered,avoided] of references){const r=batteryFlow(profile,load,b);near(r.chargedKwh,charge,.01);near(r.deliveredKwh,delivered,.01);near(r.avoidedVnd,avoided,1);near(r.lossKwh,r.chargedKwh-r.deliveredKwh)}})
test('every day conserves solar and keeps state of charge within its usable range',()=>{
 for(const load of [c,{...c,kind:'business',profile:'shop',monthlyKwh:3000}])for(const kwh of [0,5,10,30]){
  const spec={kwh},U=batteryLimits(spec).usable,loads=hourlyLoads(load)
  for(let m=0;m<12;m++)for(const [type,,sunday] of DAY_TYPES)for(const [k] of DAY_KINDS){
   const pv=profile.slice(m*24,m*24+24).map(v=>v*k),r=batteryDay(pv,loads(m,type),spec,load.kind,sunday)
   near(r.soc[23],r.startSoc,1e-9)
   for(let h=0;h<24;h++){near(pv[h],r.direct[h]+r.charge[h]+r.exported[h]);assert(r.exported[h]>=0);assert(r.soc[h]>=0&&r.soc[h]<=U+1e-9)}
  }
 }
})
test('larger batteries do not deliver less; extra daytime demand is part of the load',()=>{
 for(const load of [c,{...c,kind:'business',profile:'shop',monthlyKwh:3000}]){let last=0;for(const kwh of [0,5,10,15,20,30,100]){const r=batteryFlow(profile,load,{kwh});assert(r.deliveredKwh>=last-1e-8);last=r.deliveredKwh}}
 assert(batteryFlow(profile,{...c,extraDaytimeKwhYear:20000},{kwh:10}).chargedKwh<batteryFlow(profile,c,{kwh:10}).chargedKwh)
})
test('off and unpriced batteries leave solar economics and cash flow untouched',()=>{
 for(const customer_type of ['residential','business']){const input={...a,customer_type},base=calculateEconomics(input,0,annual,10,site);for(const battery_kwh of [0,null,undefined]){
  const off=calculateEconomics({...input,battery_kwh},0,annual,10,site),clean=v=>JSON.parse(JSON.stringify({...v,resolved:Object.fromEntries(Object.entries(v.resolved).filter(([k])=>!k.startsWith('battery_')))}))
  assert.deepEqual(clean(off),clean(base))
 }
  const unpriced=calculateEconomics({...input,battery_kwh:10},0,annual,10,site);assert.equal(unpriced.battery.status,'no_price');assert(unpriced.battery.deliveredKwh>0);for(const key of ['npv','irr','total','lcoe','costPerKwp'])assert.equal(unpriced[key],base[key]);assert.deepEqual(unpriced.rows,base.rows)
 }
})
test('cash flow uses all-in battery cost, displaces export, pays replacements once per life',()=>{
 const base=calculateEconomics(a,0,annual,10,site),r=calculateEconomics({...a,battery_kwh:10,battery_price_kwh:2e6,battery_life_years:3,years:8},0,annual,10,site)
 near(r.total-base.total,20e6);assert.equal(r.costPerKwp,base.costPerKwp);assert.equal(r.lcoe,calculateEconomics({...a,years:8},0,annual,10,site).lcoe)
 assert.deepEqual(r.rows.filter(x=>x.batteryReplacement>0).map(x=>x.year),[4,7])
 for(const row of r.rows.slice(1)){near(row.energy,row.selfUse+row.batteryCharge+row.exportEnergy);assert(row.exportEnergy>=0);assert(row.exportRevenue<=row.energy*.5*r.resolved.sell_price*(1+r.resolved.price_growth_pct/100)**(row.year-1)+1e-6);near(row.net,row.saving+row.exportRevenue+row.batterySaving-row.maintenance-row.replacement-row.batteryReplacement-row.debt)}
 const full=calculateEconomics({...a,self_use_pct:100,battery_kwh:10,battery_price_kwh:2e6},0,annual,10,site);assert.equal(full.battery.chargedKwh,0);assert(full.rows.every(x=>x.batteryCharge===0))
})
test('five-year incremental calculation agrees with hand-derived amounts',()=>{
 // 5 kWh costs 5,000 VND; 90% DoD x 90% reserve-range use gives 4.05 kWh delivered daily.
 // Year-one reference saves 4,483,340.66 VND. Fade 10% yields factors 1,.9,1,.9,1 for life 2.
 // Without sale, price growth or discount: NPV = saving x 4.8 - 3 purchases x 5,000.
 const input={...a,battery_kwh:5,battery_price_kwh:1000,battery_life_years:2,battery_fade_pct:10,years:5,sell_surplus:false,price_growth_pct:0,discount_pct:0,degradation_pct:0}
 const r=calculateEconomics(input,0,annual,10,site),base=calculateEconomics({...input,battery_kwh:0},0,annual,10,site)
 const saving=batteryFlow(profile,c,{kwh:5}).avoidedVnd
 near(r.npv-base.npv,saving*4.8-15000,.01);near(r.rows[2].batterySaving,saving*.9);near(r.rows[3].batteryReplacement,5000)
})
test('comparison isolates cash flows, includes typed size and scales typed power',()=>{
 const input={...a,battery_kwh:7,battery_power_kw:.7,battery_price_kwh:500000},comparison=compareBatteries(input,0,annual,10,site),base=calculateEconomics({...input,battery_kwh:0},0,annual,10,site)
 assert(comparison.rows.some(x=>x.kwh===7));for(const row of comparison.rows){const r=calculateEconomics({...input,battery_kwh:row.kwh,battery_power_kw:row.kwh?row.kwh*.1:.7},0,annual,10,site);near(row.npv,r.npv-base.npv);near(row.firstYearGain,r.rows[1].batterySaving+r.rows[1].exportRevenue-base.rows[1].exportRevenue)}
 const unpriced=compareBatteries({...a,battery_kwh:7},0,annual,10,site);assert.equal(unpriced.best,null);assert(unpriced.rows.every(x=>x.capex===null&&x.npv===null&&x.payback===null));assert(unpriced.rows.find(x=>x.kwh===5).firstYearGain>0)
})
test('scenarios move battery price and recompute physical flow from output and load',()=>{
 const scenarios=calculateScenarios({...a,battery_kwh:30,battery_price_kwh:2e6},0,annual,10,site),[low,base,high]=scenarios
 near(low.econ.battery_price_kwh,2e6*1.15);near(high.econ.battery_price_kwh,2e6*.9);assert.notEqual(low.result.battery.chargedKwh,base.result.battery.chargedKwh);assert.notEqual(high.result.battery.chargedKwh,base.result.battery.chargedKwh)
})
test('missing hourly data and hostile battery inputs remain explicit and finite',()=>{
 assert.equal(calculateEconomics({...a,battery_kwh:10,battery_price_kwh:1},0,annual,10).battery.status,'no_hourly')
 for(const [key,label] of batteryFields)for(const value of [-1,NaN,1e12,...(key==='battery_life_years'?[0,1.5]:[])]){
  const input={...a,battery_kwh:10,battery_price_kwh:1,[key]:value},r=calculateEconomics(input,0,annual,10,site);assert(economicsErrors(r.resolved).includes(label),key);for(const x of [r.total,r.npv,r.battery.chargedKwh,...r.rows.flatMap(x=>[x.batteryCharge,x.batterySaving,x.net])])assert(Number.isFinite(x),key)
 }
})
