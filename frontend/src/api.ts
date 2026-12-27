import {accountIdentity} from './draftOwner'
import type {Config,Design,Panel} from './studioTypes'
import type {SiteSurvey} from './siteSurvey'
import type {RoofMeasurements,RoofStrength} from './roofStrength'

export type StrengthInputs={config:Config;panel:Panel;design:Design|null;survey:SiteSurvey|null;measured:RoofMeasurements;panelMass:number|null}
export async function roofStrength({panelMass,...inputs}:StrengthInputs,signal:AbortSignal):Promise<RoofStrength>{
 const identity=accountIdentity()
 const response=await fetch((import.meta.env?.VITE_API_BASE||'')+'/api/site/strength',{
  method:'POST',credentials:'include',signal:AbortSignal.any([signal,AbortSignal.timeout(120000)]),
  headers:{'Content-Type':'application/json','X-SolarOpt-Request':'1','X-SolarOpt-User':identity},
  body:JSON.stringify({...inputs,panel_mass_kg:panelMass})
 })
 if(response.status===401)window.dispatchEvent(new CustomEvent('solaropt-auth-required',{detail:identity}))
 if(response.status===422)throw new Error('Kiểm tra lại đơn vị, kích thước mái và tấm pin, loại xà gồ, mép gập và thứ tự nhịp ngắn, nhịp dài.')
 if(!response.ok)throw new Error('Chưa kiểm tra được sức chịu của mái. Hãy thử lại.')
 return response.json()
}
