import {DAY_KINDS,DAY_TYPES,hourlyLoads,type Consumption,type CustomerKind} from './loadProfiles'
import {bandShares,hourPrice,residentialBill,TOU,VAT_PCT} from './tariff'
import {DAYS} from './yieldLosses'

export type BatteryFields={battery_kwh?:number|null;battery_dod_pct?:number|null;battery_efficiency_pct?:number|null;battery_reserve_pct?:number|null;battery_power_kw?:number|null;battery_price_kwh?:number|null;battery_life_years?:number|null;battery_fade_pct?:number|null}
export const batteryFields:[keyof BatteryFields,string,string,number,number,number|null][]=[
 ['battery_kwh','Dung lượng pin danh định','kWh',0,10000,null],
 ['battery_dod_pct','Độ sâu xả pin','%',1,100,90],
 ['battery_efficiency_pct','Hiệu suất vòng pin','%',50,100,90],
 ['battery_reserve_pct','Dự trữ cho mất điện','%',0,95,10],
 ['battery_power_kw','Công suất nạp và xả pin','kW',0,10000,null],
 ['battery_price_kwh','Giá pin lắp đặt gồm thuế','đ/kWh',0,1e9,null],
 ['battery_life_years','Tuổi thọ thay pin','năm',1,40,12],
 ['battery_fade_pct','Suy giảm dung lượng pin mỗi năm','%',0,20,2],
]
export type BatterySpec={kwh?:number|null;dodPct?:number|null;efficiencyPct?:number|null;reservePct?:number|null;powerKw?:number|null}
const bounded=(v:number|null|undefined,fallback:number,lo:number,hi:number)=>v!=null&&Number.isFinite(v)?Math.max(lo,Math.min(hi,v)):fallback
export function batterySpec(a:BatteryFields):BatterySpec{return {kwh:a.battery_kwh,dodPct:a.battery_dod_pct,efficiencyPct:a.battery_efficiency_pct,reservePct:a.battery_reserve_pct,powerKw:a.battery_power_kw}}
export function batteryLimits(b:BatterySpec){
 const kwh=bounded(b.kwh,0,0,10000),eta=bounded(b.efficiencyPct,90,50,100)/100
 return {kwh,eta,usable:kwh*bounded(b.dodPct,90,1,100)/100*(1-bounded(b.reservePct,10,0,95)/100),power:bounded(b.powerKw,kwh/2,0,10000)}
}
const finite=(v:number|undefined)=>Number.isFinite(v)?Math.max(0,v!):0
/** Repeat each planning day to a fixed point so overnight discharge uses real stored solar energy. */
export function batteryDay(production:number[],load:number[],b:BatterySpec,kind:CustomerKind,sunday=false){
 const {eta,usable,power}=batteryLimits(b),pv=Array.from({length:24},(_,h)=>finite(production[h])),demand=Array.from({length:24},(_,h)=>finite(load[h]))
 const direct=pv.map((v,h)=>Math.min(v,demand[h])),charge=Array(24).fill(0) as number[],discharge=[...charge],soc=[...charge]
 const keep=Array(24).fill(0) as number[]
 if(kind!=='residential')for(let h=22;h>=0;h--)keep[h]=keep[h+1]+(bandShares(h+1,sunday).peak>0?Math.min(power,Math.max(0,demand[h+1]-pv[h+1])):0)
 let stored=0,startSoc=0
 for(let pass=0;pass<400;pass++){
  startSoc=stored
  for(let h=0;h<24;h++){
   const surplus=pv[h]-demand[h]
   charge[h]=surplus>0?Math.min(surplus,power,Math.max(0,usable-stored)/eta):0
   discharge[h]=surplus<0?Math.min(-surplus,power,Math.max(0,stored-(kind==='residential'||bandShares(h,sunday).peak>0?0:keep[h]))):0
   stored=Math.max(0,Math.min(usable,stored+charge[h]*eta-discharge[h]));soc[h]=stored
  }
  if(Math.abs(stored-startSoc)<1e-9)break
 }
 return {charge,discharge,soc,direct,exported:pv.map((v,h)=>Math.max(0,v-direct[h]-charge[h])),startSoc}
}
export function batteryFlow(production:number[],c:Consumption,b:BatterySpec){
 const zero={chargedKwh:0,deliveredKwh:0,lossKwh:0,avoidedVnd:0}
 if(batteryLimits(b).usable<=0||!Number.isFinite(c.monthlyKwh)||c.monthlyKwh<=0||production.length!==288)return zero
 const loadOf=hourlyLoads({...c,extraDaytimeKwhYear:finite(c.extraDaytimeKwhYear)}),prices=c.kind==='residential'?null:TOU[c.kind][c.voltage]
 let chargedKwh=0,deliveredKwh=0,avoidedVnd=0
 for(let m=0;m<12;m++){
  let mLoad=0,mDirect=0,mDelivered=0
  for(const [type,share,sunday] of DAY_TYPES){
   const load=loadOf(m,type)
   for(const [k,pk] of DAY_KINDS){
    const weight=DAYS[m]*share*pk,r=batteryDay(production.slice(m*24,m*24+24).map(v=>finite(v)*k),load,b,c.kind,sunday)
    for(let h=0;h<24;h++){
     chargedKwh+=weight*r.charge[h];deliveredKwh+=weight*r.discharge[h]
     mLoad+=weight*load[h];mDirect+=weight*r.direct[h];mDelivered+=weight*r.discharge[h]
     if(prices)avoidedVnd+=weight*r.discharge[h]*hourPrice(prices,h,sunday)*(1+VAT_PCT/100)
    }
   }
  }
  if(!prices)avoidedVnd+=residentialBill(mLoad-mDirect)-residentialBill(mLoad-mDirect-mDelivered)
 }
 return {chargedKwh,deliveredKwh,lossKwh:Math.max(0,chargedKwh-deliveredKwh),avoidedVnd}
}
