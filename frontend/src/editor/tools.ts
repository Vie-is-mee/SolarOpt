import type {AssetKind} from '../assets'
export type Tool='select'|'box'|'roof'|'face'|'opening'|'object'|'move-house'|'measure'|'panel'|`place:${AssetKind}`
export type Layers={photo:boolean;setbacks:boolean;shadows:boolean;heat:boolean;dimensions:boolean;labels:boolean;sunPath:boolean;outlines:boolean;loss:boolean}
export const DEFAULT_LAYERS:Layers={photo:true,setbacks:true,shadows:true,heat:false,dimensions:true,labels:false,sunPath:false,outlines:true,loss:false}
export const LAYER_NAMES:[keyof Layers,string][]=[['setbacks','Vùng lùi mép'],['shadows','Bóng che'],['heat','Bức xạ trên mái'],['loss','Tổn thất bóng từng tấm'],['dimensions','Kích thước'],['labels','Tên vật thể'],['sunPath','Đường đi mặt trời'],['outlines','Nền nhà từ bản đồ'],['photo','Ảnh tự chụp của mái']]
/** What the current tool expects, shown as one short line at the bottom of the stage. */
export const TOOL_HINTS:Partial<Record<Tool,string>>={
 box:'Kéo một khung quanh mái nhà. Phần mềm tự dò đường biên trong khung.',
 roof:'Bấm từng góc mái, bấm lại góc đầu để khép. Cạnh tự bắt góc vuông, giữ Shift để vẽ tự do.',
 face:'Bấm từng góc của phần mái cao hoặc thấp hơn, rồi bấm lại góc đầu.',
 opening:'Bấm quanh giếng trời hoặc khoảng trống trên mái, rồi bấm lại góc đầu.',
 object:'Bấm quanh vật cản có hình bất kỳ, rồi bấm lại góc đầu.',
 'move-house':'Kéo mái về đúng chỗ trên ảnh. Kéo chấm tròn phía trên để xoay. Nhấn Esc khi xong.',
 measure:'Bấm hai điểm để đo khoảng cách.',
 panel:'Bấm ô trống để thêm tấm, bấm tấm có sẵn để bỏ. Nhấn Esc khi xong.',
}
