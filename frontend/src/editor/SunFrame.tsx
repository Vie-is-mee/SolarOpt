import {useSyncExternalStore,type ReactNode} from 'react'
import type {Clock} from './liveSun'
import {sunAt} from './sunTimeline'
import type {Config,Scene} from '../studioTypes'

// Only the stage and the bar subscribe to animation frames. App commits the
// final time once, when playback or scrubbing stops.
export function previewClock(){
 let value:Clock|null=null
 const listeners=new Set<()=>void>()
 return {get:()=>value,set:(next:Clock|null)=>{value=next;listeners.forEach(fn=>fn())},
  subscribe:(fn:()=>void)=>{listeners.add(fn);return()=>listeners.delete(fn)}}
}
export function SunFrame({clock,children}:{clock:ReturnType<typeof previewClock>;children:(preview:Clock|null)=>ReactNode}){
 return children(useSyncExternalStore(clock.subscribe,clock.get))
}

// Only Stage3D reads this scene (sun direction). Numeric fields are required
// by Scene. Never feed these unavailable values to measurements or reports.
export function previewScene(clock:Clock,config:Config,previous:Scene|null):Scene{
 const {altitude,azimuth}=sunAt(clock,config.latitude,config.longitude)
 return {sun:{altitude_deg:altitude,azimuth_deg:azimuth,zenith_deg:90-altitude,source:'preview'},
  obstacle_elevations:previous?.obstacle_elevations,
  faces:previous?.faces?.map(f=>({...f,irradiance_w_m2:NaN,diffuse_w_m2:undefined,direct_sunlight:undefined})),
  roof_polygons:previous?.roof_polygons??[],usable_polygons:previous?.usable_polygons??[],
  shadows:[],cells:[],notes:[],irradiance_source:'',shaded_area_m2:NaN,shaded_pct:NaN,plane_irradiance_w_m2:NaN}
}
