export type Point = { x:number; y:number }
export type CalibrationRecord={captured_at:string;method:string;image_width_px:number;image_height_px:number;reference_points:Point[];reference_m:number|null;check_points:Point[];check_m:number|null;measured_width_m:number|null;measured_length_m:number|null;result_width_m:number;result_height_m:number;frame_error_pct:number;check_error_pct:number|null}
import type {Economics} from './economics'
import type {Datum} from './components/InstallationGuide'
import type {SiteSurvey} from './siteSurvey'
export type ProjectEvidence={economic_assumptions?:Economics|null;layout_datum?:Datum|null;site_survey?:SiteSurvey|null;source_name:string;input_kind:'drone'|'plan'|'partial';source_image:string|null;reference_image:string|null;calibration:CalibrationRecord|null}
export type RoofFace = {id:string;label:string;polygon:Point[];elevation_m:number;tilt_deg:number;azimuth_deg:number;installable:boolean;group?:string|null}
export type Obstacle = {
  id:string; label:string; x:number; y:number; width_m:number; depth_m:number; height_m:number;
  scope:'roof'|'neighbor'; source:'manual'|'groq'|'ollama'|'gemini'|'openai'|'demo'; confidence:number;
  confirmed:boolean; floors?:number|null;
  shape?:'rect'|'ellipse'|'polygon';rotation_deg?:number;points?:Point[];base_elevation_m?:number|null;top_installable?:boolean;kind?:string|null;
  roof_exit?:boolean|null;ai_ref?:string|null;ai_edited?:boolean;height_assumed?:boolean;position_assumed?:boolean;
  // Open height under a tree crown: low sun passes below it. 0 = solid down to the ground (the safe assumption).
  clear_height_m?:number;
}
import type {WeatherYear,YieldLosses} from './yieldLosses'
export type Config = {
  weather?:WeatherYear|null;yield_losses?:YieldLosses|null;
  irradiance_reference_tilt_deg?:number;irradiance_reference_azimuth_deg?:number;
  target_energy_kwh_year?:number|null;
  layout_edge_reserve_m?:number;
  layout_angle_deg?:number|null;
  // Fire Police guidance 3288/C07-P4: 3 m from roof exits, groups ≤ 40 × 40 m, 2,5 m from a parapet.
  fire_code?:boolean;parapet?:boolean;
  mounting?:'flush'|'tilted_rack'|'tracker';rack_tilt_deg?:number;rack_azimuth_deg?:number;tracker_gcr?:number;tracker_max_angle_deg?:number;
  dimensions_source?: 'assumed'|'reference'|'measured'; dimensions_verified?: boolean; calibration_reference_m?: number|null;
  measurement_image_width_px?: number|null; measurement_image_height_px?: number|null;
  project_name:string; latitude:number; longitude:number; roof_width_m:number; roof_height_m:number;
  roof_azimuth_deg:number; roof_tilt_deg:number; north_rotation_deg:number; roof_elevation_m:number;
  roof_polygon:Point[]; geometry_confirmed:boolean; setback_m:number; panel_gap_m:number;
  roof_faces:RoofFace[];roof_openings:Point[][];
  obstacle_clearance_m:number; annual_irradiance_kwh_m2:number; performance_ratio:number; budget_vnd:number;
}
export type Panel = {manufacturer:string;model:string;width_m:number;height_m:number;power_w:number;price_vnd:number;voc_v:number;vmp_v:number;imp_a:number}
export type Sun = {altitude_deg:number;azimuth_deg:number;zenith_deg:number;source:string}
export type Scene = {
  sun:Sun;shadows:{id:string;label:string;polygons:number[][][];regions?:{boundary:number[][];openings:number[][][]}[];area_m2?:number}[];
  obstacle_elevations?:{id:string;label:string;base_source:'explicit'|'ground'|'roof';source_label:string;base_min_m:number;base_max_m:number;top_min_m:number;top_max_m:number;roof_min_m?:number;roof_max_m?:number;height_m:number;warnings:string[]}[];
  cells:{x:number;y:number;width_m:number;height_m:number;irradiance_w_m2:number;shade_fraction:number}[];
  roof_polygons:number[][][];usable_polygons:number[][][];shaded_area_m2:number;shaded_pct:number;
  plane_irradiance_w_m2:number;irradiance_source:string;notes:string[];
  faces?:{id:string;label:string;polygons:number[][][];elevation_m:number;tilt_deg:number;irradiance_w_m2:number;diffuse_w_m2?:number;area_m2:number;installable:boolean;direct_sunlight?:boolean}[];
}
export type PlacedPanel = {rotation_deg?:number;face_id?:string|null;id:string;x:number;y:number;width_m:number;height_m:number;annual_energy_kwh:number;shading_loss_pct:number;preserved:boolean}
export type LayoutTrial={search_stage?:'coarse'|'refined';angle_deg:number;offset_x_m:number;offset_y_m:number;candidate_count:number;geometry_candidate_count?:number;shading_rejected_count?:number;robustness_rejected_count?:number;target_met?:boolean|null;panel_count:number;annual_energy_kwh:number;objective_score:number;selected:boolean}
export type Design = {objective?:Objective;target_energy_kwh_year?:number|null;target_met?:boolean|null;robustness_checks?:{id:string;name:string;status:"PASS"|"WARN"|"FAIL";detail:string}[];layout_trials?:LayoutTrial[];panels:PlacedPanel[]; metrics:{panel_count:number;peak_power_kwp:number;annual_energy_kwh:number;annual_energy_mwh:number;estimated_cost_vnd:number;average_shading_loss_pct:number;maximum_shading_loss_pct?:number;roof_utilization_pct:number;preserved_panel_count:number;layout_preservation_rate_pct:number;usable_area_m2?:number|null;area_upper_bound_panels?:number|null}; warnings:string[];solver_status:string;monthly_energy_kwh?:number[];month_hour_kwh?:number[]}
export type Verification = {valid:boolean;checks:{id:string;label:string;status:'PASS'|'FAIL'|'WARN';detail:string;affected_panel_ids?:string[]}[]}
export type ReviewQuestion = {question_id:string;criticality:'CRITICAL'|'HIGH'|'MEDIUM';trigger_code:string;scenario_witness_id:string;metric_value:number;prompt:string}
export type Stress = {passed:number;warned?:number;failed?:number;total:number;review_gate?:'ASK_ENGINEER'|'PROCEED_WITH_ADVISORY_CHECKS';review_triggers?:string[];ranked_questions?:ReviewQuestion[];worst_case_energy_kwh?:number|null;energy_swing_pct?:number;scenarios:{id:string;name:string;status:'PASS'|'WARN'|'FAIL';panel_count:number;annual_energy_kwh:number;detail:string;failed_checks?:{id:string;label:string;detail:string}[];warning_checks?:{id:string;label:string;detail:string}[];recommendations?:string[];affected_panel_ids?:string[]}[]}
export type RobustAuditArmSummary = {arm_id:string;raw_status:string;panel_count:number;nominal_energy_kwh:number;price_of_robustness_pct:number;design_hard_feasible_rate:number;heldout_hard_feasible_rate:number;design_worst_case_kwh:number;heldout_worst_case_kwh:number;solve_ms:number}
export type RobustAuditResult = {scope:string;n_candidates:number;n_conflict_edges:number;design_scenario_count:number;heldout_scenario_count:number;nominal:RobustAuditArmSummary;robust_maxmin:RobustAuditArmSummary;robust_panels:PlacedPanel[];review_gate:'ASK_ENGINEER'|'PROCEED_WITH_ADVISORY_CHECKS';review_triggers:string[];ranked_questions:ReviewQuestion[];caveats:string[]}
export type Repair = {impact:{changed_input:string;affected_nodes:string[];reused_nodes:string[];recomputation_ratio_pct:number};design:Design;verification:Verification}
export type Vision = {
  mode:'groq'|'ollama'|'gemini'|'openai'|'manual';model:string;roof_width_m:number|null;roof_height_m:number|null;roof_confidence:number;
  obstacles:{id:string;label:string;kind?:string;scope?:'roof'|'around';x_pct:number;y_pct:number;width_pct:number;depth_pct:number;height_m:number|null;confidence:number;observation:string;requires_placement:boolean}[];
  roof_polygon_pct:Point[];extracted_text:string[];notes:string[];events:{stage:string;status:string;detail:string}[];cached:boolean;elapsed_ms:number;preview_data_url:string|null;replay?:string;
  roof_polygon_image_pct?:Point[];roof_aspect_ratio?:number|null;roof_crop_data_url?:string|null;coordinate_version?:number;relevant?:boolean;image_type?:string;reject_reason?:string;dimensions?:DimensionCheck|null;roof_shape?:string;ridge_axis?:'horizontal'|'vertical'|'unknown';rise_m?:number|null;
}
export type DimensionCheck={labels:{text:string;value_m:number|null;interpretation:string;axis:'horizontal'|'vertical'|'other';length_px:number|null;m_per_px:number|null;outlier:boolean}[];scale_m_per_px:number|null;scale_spread_pct:number|null;consistent:boolean|null;suggested_width_m:number|null;suggested_height_m:number|null;width_basis:string;height_basis:string;notes:string[]}
export type TraceResult={algorithm:string;polygon_image_pct:Point[];roof_polygon_pct:Point[];openings_image_pct?:Point[][];roof_openings_pct?:Point[][];discarded_regions?:number;roof_bbox_image_pct:number[];roof_aspect_ratio:number;roof_width_px:number;roof_height_px:number;straighten_deg?:number;image_width_px:number;image_height_px:number;roof_crop_data_url:string;overlay_data_url:string;elapsed_ms:number;notes:string[];rectified?:boolean;image_data_url?:string;width_px?:number;height_px?:number}
export type Health = {status:string;ai:{provider:string;model:string;configured:boolean;local:boolean;status_detail:string}}
export type Version = {id:number;version_label:string;reason:string;created_at:string;has_evidence?:boolean;payload:{config:Config;panel:Panel;obstacles:Obstacle[];design:Design;verification?:Verification;evidence?:ProjectEvidence|null}}
export type Objective = 'balanced'|'max_energy'|'durability'|'min_cost'|'robust'

export type StressPreviewData={config:Config;panel:Panel;obstacles:Obstacle[];design:Design;scene:Scene;base_scene:Scene;result:Stress['scenarios'][number]}
