import type {AssetKind} from '../assets'
export type Tool='select'|'pick'|'pick-add'|'pick-cut'|'box'|'detect'|'roof'|'face'|'opening'|'object'|'move-house'|'measure'|'panel'|`place:${AssetKind}`
export type Layers={photo:boolean;setbacks:boolean;shadows:boolean;heat:boolean;dimensions:boolean;labels:boolean;sunPath:boolean;outlines:boolean;loss:boolean}
export const DEFAULT_LAYERS:Layers={photo:true,setbacks:true,shadows:true,heat:false,dimensions:true,labels:false,sunPath:false,outlines:true,loss:false}
export const LAYER_NAMES:[keyof Layers,string][]=[['setbacks','Vùng lùi mép'],['shadows','Bóng che'],['heat','Bức xạ trên mái'],['loss','Tổn thất bóng từng tấm'],['dimensions','Kích thước'],['labels','Tên vật thể'],['sunPath','Đường đi mặt trời'],['outlines','Nền nhà từ bản đồ'],['photo','Ảnh tự chụp của mái']]
const DRAW_BACK='Backspace hoặc chuột phải để lùi 1 điểm, Esc để bỏ hết.'
/** What the current tool expects, shown as one short line at the bottom of the stage. */
export const TOOL_HINTS:Partial<Record<Tool,string>>={
 pick:'Bấm vào giữa mái nhà. Phần mềm tự dò đường biên theo ảnh.',
 'pick-add':'Bấm vào phần mái còn thiếu. Bấm bao nhiêu lần cũng được, Esc khi xong.',
 'pick-cut':'Bấm vào phần lấy thừa để bỏ ra. Esc khi xong.',
 box:'Kéo một khung quanh mái nhà. Phần mềm tự dò đường biên trong khung.',
 detect:'Kéo khung chữ nhật quanh vùng cần nhận diện, hoặc giữ Alt kéo tự do. Esc để hủy.',
 roof:`Bấm từng góc mái, bấm lại góc đầu để khép. Giữ Shift vẽ tự do. ${DRAW_BACK}`,
 face:`Bấm từng góc của phần mái cao hoặc thấp hơn, bấm lại góc đầu. ${DRAW_BACK}`,
 opening:`Bấm quanh giếng trời hoặc khoảng trống trên mái, bấm lại góc đầu. ${DRAW_BACK}`,
 object:`Bấm quanh vật cản có hình bất kỳ, bấm lại góc đầu. ${DRAW_BACK}`,
 'move-house':'Kéo mái về đúng chỗ trên ảnh. Kéo chấm tròn phía trên để xoay. Nhấn Esc khi xong.',
 measure:'Bấm hai điểm để đo khoảng cách.',
 panel:'Bấm ô trống để thêm tấm, bấm tấm có sẵn để bỏ. Nhấn Esc khi xong.',
}
