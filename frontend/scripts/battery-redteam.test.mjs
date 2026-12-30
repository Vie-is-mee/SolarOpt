import {test} from 'node:test'
import assert from 'node:assert/strict'
import {loadTs} from './tsload.mjs'

const {batteryDay,batteryFlow,batteryLimits,batteryFields}=await loadTs('battery')
const {defaultEconomics,calculateEconomics,calculateScenarios,compareBatteries,economicsErrors}=await loadTs('economics')
const {DAYS}=await loadTs('yieldLosses')
const {readDraft,writeDraft}=await loadTs('projectDraft')
const profile=Array.from({length:288},(_,i)=>{const h=i%24;return h>=9&&h<15?8:0})
const annual=profile.reduce((s,v,i)=>s+v*DAYS[Math.floor(i/24)],0)
const site={profile,latitude:10.78}
const input=()=>({...defaultEconomics(),monthly_use_kwh:500,load_profile:'away_day',battery_kwh:10,battery_price_kwh:2000000,years:5,price_growth_pct:0,discount_pct:0,degradation_pct:0,maintenance_year:0,replacement_cost:0})
const close=(a,b,tol=1e-6)=>assert(Math.abs(a-b)<=tol,`${a} should equal ${b}`)
const finiteTree=(value,path='result')=>{
 if(typeof value==='number')assert(Number.isFinite(value),`${path} must be finite, received ${value}`)
 else if(Array.isArray(value))value.forEach((v,i)=>finiteTree(v,`${path}[${i}]`))
 else if(value&&typeof value==='object')for(const [key,v] of Object.entries(value))finiteTree(v,`${path}.${key}`)
}

test('redteam: a cyclic night load consumes only stored solar and accounts for every joule',()=>{
 const pv=Array(24).fill(0),load=Array(24).fill(0)
 pv[12]=20;load[0]=3;load[23]=2
 const spec={kwh:10,dodPct:100,reservePct:0,efficiencyPct:80,powerKw:4},r=batteryDay(pv,load,spec,'residential')
 // The one solar hour supplies at most 4 input kWh, hence 3.2 delivered kWh/day.
 close(r.charge.reduce((a,b)=>a+b),4);close(r.discharge.reduce((a,b)=>a+b),3.2)
 close(r.soc.at(-1),r.startSoc,1e-9)
 for(let h=0;h<24;h++){
  const before=h===0?r.startSoc:r.soc[h-1]
  close(r.soc[h],before+.8*r.charge[h]-r.discharge[h])
  close(pv[h],r.direct[h]+r.charge[h]+r.exported[h])
  assert(r.charge[h]<=4&&r.discharge[h]<=4);assert(r.soc[h]>=0&&r.soc[h]<=10)
 }
 const dark=batteryDay(Array(24).fill(0),Array(24).fill(5),spec,'residential')
 assert.equal(dark.charge.reduce((a,b)=>a+b),0);assert.equal(dark.discharge.reduce((a,b)=>a+b),0)
})

test('redteam: business reserves its midday solar for later peak deficits, Sunday may discharge earlier',()=>{
 const pv=Array(24).fill(0),load=Array(24).fill(0),spec={kwh:5,dodPct:100,reservePct:0,efficiencyPct:100,powerKw:5}
 pv[12]=5;load[13]=5;load[18]=5
 const weekday=batteryDay(pv,load,spec,'business'),sunday=batteryDay(pv,load,spec,'business',true)
 assert.equal(weekday.discharge[13],0);assert.equal(weekday.discharge[18],5)
 assert.equal(sunday.discharge[13],5);assert.equal(sunday.discharge[18],0)
})

test('redteam: deterministic hostile day shapes preserve energy and never reward a smaller battery',()=>{
 let seed=701
 const random=()=>{seed=(Math.imul(seed,1664525)+1013904223)>>>0;return seed/4294967296}
 for(let sample=0;sample<120;sample++){
  const pv=Array.from({length:24},(_,h)=>h>=6&&h<19?random()*12:0),load=Array.from({length:24},()=>random()*5)
  for(const kind of ['residential','business']){
   let previous=0
   for(const kwh of [0,1,2,5,10,20,40]){
    const spec={kwh,efficiencyPct:50+sample%51,reservePct:sample%96,dodPct:1+sample%100},limits=batteryLimits(spec)
    const r=batteryDay(pv,load,spec,kind,sample%7===0),delivered=r.discharge.reduce((a,b)=>a+b)
    assert(delivered+1e-8>=previous,JSON.stringify({sample,kind,kwh,previous,delivered,pv,load,spec}))
    for(let h=0;h<24;h++){
     const before=h===0?r.startSoc:r.soc[h-1]
     close(pv[h],r.direct[h]+r.charge[h]+r.exported[h])
     close(r.soc[h],before+r.charge[h]*limits.eta-r.discharge[h])
     assert(r.soc[h]>=0&&r.soc[h]<=limits.usable+1e-9)
    }
    close(r.startSoc,r.soc[23],1e-9);previous=delivered
   }
  }
 }
})

test('redteam: battery price is all-in after solar markup, contingency and VAT',()=>{
 const a={...input(),cost_mode:'itemized',costs:[{name:'Thiết bị',amount:10000000}],contingency_pct:10,markup_pct:20,vat_pct:8}
 const base=calculateEconomics({...a,battery_kwh:0},30000000,annual,10,site),withBattery=calculateEconomics(a,30000000,annual,10,site)
 close(base.total,40000000*1.1*1.2*1.08);close(withBattery.total-base.total,20000000)
 close(withBattery.costPerKwp,base.costPerKwp);close(withBattery.lcoe,base.lcoe)
 for(let y=1;y<withBattery.rows.length;y++){
  const row=withBattery.rows[y],b=base.rows[y]
  close(row.saving,b.saving);close(row.selfUse,b.selfUse);close(row.replacement,b.replacement)
  close(row.net-b.net,row.batterySaving+(row.exportRevenue-b.exportRevenue)-row.batteryReplacement)
  close(row.energy,row.selfUse+row.batteryCharge+row.exportEnergy)
  assert(row.exportEnergy>=0);assert(row.exportRevenue<=row.energy*.5*withBattery.resolved.sell_price+1e-6)
 }
})

test('redteam: charge fade resets at each replacement and replacement is paid only once',()=>{
 const a={...input(),years:8,battery_life_years:3,battery_fade_pct:20,sell_surplus:false}
 const base=calculateEconomics({...a,battery_kwh:0},0,annual,10,site),r=calculateEconomics(a,0,annual,10,site)
 const factors=[1,.8,.6,1,.8,.6,1,.8]
 for(let y=1;y<=8;y++){close(r.rows[y].batteryCharge,r.battery.chargedKwh*factors[y-1]);close(r.rows[y].batterySaving,r.battery.avoidedVnd*factors[y-1]);assert.equal(r.rows[y].batteryReplacement,[4,7].includes(y)?20000000:0)}
 // Eight years produce 6.6 first-year savings and require initial, year-4 and year-7 purchases.
 close(r.npv-base.npv,r.battery.avoidedVnd*6.6-60000000,.01)
})

test('redteam: rapid solar degradation caps every annual battery charge before paying export',()=>{
 const a={...input(),self_use_pct:95,degradation_pct:50,battery_life_years:2,battery_fade_pct:20,sell_price:1000}
 const r=calculateEconomics(a,0,annual,10,site)
 for(let y=1;y<=5;y++){
  const row=r.rows[y],available=annual*.5**(y-1)*.05,charge=Math.min(r.battery.chargedKwh*(1-.2*((y-1)%2)),available)
  close(row.batteryCharge,charge);close(row.batteryDischarge,r.battery.deliveredKwh*charge/r.battery.chargedKwh)
  close(row.exportEnergy,available-charge);close(row.exportRevenue,Math.min(available-charge,row.energy*.5)*1000)
 }
})

test('redteam: no-price batteries report energy but cannot contribute a free return',()=>{
 for(const customer_type of ['residential','business'])for(const price of [null,undefined]){
  const a={...input(),customer_type,load_profile:customer_type==='business'?'shop':'away_day',battery_price_kwh:price}
  const r=calculateEconomics(a,0,annual,10,site),base=calculateEconomics({...a,battery_kwh:0},0,annual,10,site)
  assert.equal(r.battery.status,'no_price');assert(r.battery.deliveredKwh>0)
  for(const key of ['total','npv','irr','payback','lcoe','costPerKwp'])assert.equal(r[key],base[key],key)
  assert.deepEqual(r.rows,base.rows)
 }
})

test('redteam: comparison first-year gain and NPV equal independent with-minus-without cash flows',()=>{
 const a={...input(),battery_kwh:7,battery_power_kw:.35,battery_life_years:2,battery_fade_pct:20,price_growth_pct:7,discount_pct:6,sell_price:900}
 const base=calculateEconomics({...a,battery_kwh:0},0,annual,10,site),comparison=compareBatteries(a,0,annual,10,site,[0,5,10])
 assert.deepEqual(comparison.rows.map(r=>r.kwh),[0,5,7,10])
 for(const row of comparison.rows){
  const r=calculateEconomics({...a,battery_kwh:row.kwh,battery_power_kw:row.kwh*.05||.35},0,annual,10,site)
  close(row.npv,r.npv-base.npv);close(row.firstYearGain,r.rows[1].net-base.rows[1].net)
  close(row.deliveredKwh,r.battery.deliveredKwh)
 }
 const noSale={...a,sell_surplus:false},noSaleRows=compareBatteries(noSale,0,annual,10,site,[0,7]).rows
 const r=calculateEconomics(noSale,0,annual,10,site)
 close(noSaleRows.find(x=>x.kwh===7).firstYearGain,r.battery.avoidedVnd)
})

test('redteam: scenarios recompute battery flow at the changed load and changed solar yield',()=>{
 const spread={capex_pct:25,yield_pct:-40,self_use_pts:0,load_pct:80,buy_price_pct:0,price_growth_pts:0,degradation_pts:0,sell_price_pct:0,om_pct:0,discount_pts:0}
 const a={...input(),battery_kwh:30,monthly_use_kwh:250,spread_low:spread}
 const low=calculateScenarios(a,0,annual,10,site)[0]
 const independent=calculateEconomics({...a,monthly_use_kwh:450,battery_price_kwh:2500000},0,annual*.6,10,site)
 close(low.result.battery.capex,75000000);close(low.result.battery.chargedKwh,independent.battery.chargedKwh)
 close(low.result.battery.deliveredKwh,independent.battery.deliveredKwh);close(low.result.battery.avoidedVnd,independent.battery.avoidedVnd)
})

test('redteam regression: a valid upper-bound battery price stays priced in a more expensive scenario',()=>{
 const spread={capex_pct:15,yield_pct:0,self_use_pts:0,load_pct:0,buy_price_pct:0,price_growth_pts:0,degradation_pts:0,sell_price_pct:0,om_pct:0,discount_pts:0}
 const a={...input(),battery_kwh:1,battery_price_kwh:1000000000,spread_low:spread}
 const [low,base]=calculateScenarios(a,0,annual,10,site)
 assert.equal(base.result.battery.status,'ok')
 assert.equal(low.result.battery.status,'ok','a derived scenario price must not silently disable a valid priced battery')
 close(low.result.battery.capex,1150000000,.01)
 close(low.result.total-low.result.direct,1150000000,.01)
})

test('redteam: absent output or consumption prevents battery cash flows',()=>{
 const a=input(),cases=[{a,site:undefined},{a,site:{profile:profile.slice(0,287),latitude:10.78}},{a:{...a,monthly_use_kwh:null,monthly_bill_vnd:null},site}]
 for(const item of cases){
  const r=calculateEconomics(item.a,0,annual,10,item.site),base=calculateEconomics({...item.a,battery_kwh:0},0,annual,10,item.site)
  assert.equal(r.battery.status,'no_hourly');assert.equal(r.total,base.total);assert.deepEqual(r.rows,base.rows)
 }
})

for(const [name,badValue] of [['NaN',NaN],['Infinity',Infinity],['negative',-1]])test(`redteam regression: ${name} hourly output is unavailable, not a priced battery`,()=>{
 const broken=[...profile];broken[12]=badValue
 const r=calculateEconomics(input(),0,annual,10,{...site,profile:broken})
 assert.equal(r.battery.status,'no_hourly','all 288 hourly values must be finite and nonnegative before charging or pricing a battery')
 finiteTree(r)
})

test('redteam regression: malformed hourly output never puts NaN in public economics results',()=>{
 const broken=[...profile];broken[12]=NaN
 const r=calculateEconomics(input(),0,annual,10,{...site,profile:broken})
 finiteTree(r)
})

test('redteam: hostile battery fields retain an error label and finite physics and cash flows',()=>{
 for(const [key,label,,lo,hi] of batteryFields)for(const value of [-1,NaN,Infinity,1e12,lo-.001,hi+.001,...(key==='battery_life_years'?[0,1.25]:[])]){
  const r=calculateEconomics({...input(),[key]:value},0,annual,10,site)
  assert(economicsErrors(r.resolved).includes(label),`${key}=${value} requires the Vietnamese field label`)
  finiteTree({battery:r.battery,rows:r.rows,npv:r.npv,total:r.total})
 }
 const full=calculateEconomics({...input(),self_use_pct:100},0,annual,10,site)
 assert.equal(full.battery.chargedKwh,0);assert(full.rows.every(r=>r.batteryCharge===0&&r.batterySaving===0))
})

test('redteam: saved old economics acquire no battery, while every new nullable field round-trips',()=>{
 const defaults={config:{roof_width_m:10,roof_height_m:10,latitude:10.78,longitude:106.7,roof_polygon:[],roof_faces:[]},panel:{manufacturer:'Test',model:'Test',width_m:1,height_m:2,power_w:500,price_vnd:1000000}}
 const legacy=defaultEconomics(),old=readDraft({extras:{economics:legacy}},defaults)
 const oldSaved=writeDraft(old)
 for(const [key] of batteryFields){assert(!Object.hasOwn(old.extras.economics,key),key);assert(!Object.hasOwn(oldSaved.evidence.economic_assumptions,key),key)}
 const values={battery_kwh:7.25,battery_dod_pct:87,battery_efficiency_pct:94,battery_reserve_pct:13,battery_power_kw:.65,battery_price_kwh:1234567,battery_life_years:7,battery_fade_pct:3.5}
 for(const selected of [values,Object.fromEntries(Object.keys(values).map(k=>[k,null]))]){
  const state=readDraft({extras:{economics:{...legacy,...selected}}},defaults)
  const restored=readDraft(JSON.parse(JSON.stringify(writeDraft(state))),defaults)
  for(const [key,value] of Object.entries(selected))assert.equal(restored.extras.economics[key],value,key)
 }
})
