type Detection<R,O,F>={
 read:()=>Promise<R>;objects:(reading:R)=>Promise<O>;outline:()=>Promise<F|null>
 show:(reading:R,objects:O)=>void;refine:(outline:F)=>Promise<void>
 live:()=>boolean;status:(message:string)=>void
}

export function detectProgressively<R,O,F>(task:Detection<R,O,F>){
 let shown=false,outlined=false
 task.status('Đang đọc dạng mái…')
 const fine=Promise.resolve().then(task.outline).catch(()=>null).then(value=>{outlined=true;return value})
 const first=Promise.resolve().then(task.read).then(async reading=>{
  const objects=await task.objects(reading)
  if(!task.live())return
  task.show(reading,objects);shown=true
  if(!outlined)task.status('Đang làm nét viền mái…')
 })
 const settled=Promise.all([first,fine]).then(async([,outline])=>{if(shown&&outline&&task.live())await task.refine(outline)})
 return {first,settled}
}
