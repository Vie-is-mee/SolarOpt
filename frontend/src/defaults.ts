import type {Config,Panel} from './studioTypes'

/** What an untouched project starts from; the editor and the project list share it. */
export const DEFAULT_CONFIG:Config={irradiance_reference_tilt_deg:0,irradiance_reference_azimuth_deg:180,project_name:'Dự án mới',dimensions_source:'assumed',dimensions_verified:false,calibration_reference_m:null,latitude:10.7769,longitude:106.7009,roof_width_m:12,roof_height_m:9,roof_azimuth_deg:180,roof_tilt_deg:0,north_rotation_deg:0,roof_elevation_m:6,roof_polygon:[],roof_faces:[],roof_openings:[],geometry_confirmed:false,setback_m:.35,panel_gap_m:.08,obstacle_clearance_m:.25,annual_irradiance_kwh_m2:1581,performance_ratio:.82,budget_vnd:120_000_000}
export const DEFAULT_PANEL:Panel={manufacturer:'LONGi',model:'Hi-MO 6 · 580 W',width_m:1.134,height_m:2.278,power_w:580,price_vnd:2_650_000,voc_v:52.21,vmp_v:44.06,imp_a:13.17}
/** True once the project sits on a real address instead of the starting point. */
export const placedAway=(c:Pick<Config,'latitude'|'longitude'>)=>Math.abs(c.latitude-DEFAULT_CONFIG.latitude)>1e-6||Math.abs(c.longitude-DEFAULT_CONFIG.longitude)>1e-6
