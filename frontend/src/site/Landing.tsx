import {useEffect,useRef,useState,type FormEvent,type ReactNode} from 'react'
import SunHouse from './SunHouse'
import BillTiers from './BillTiers'
import {PRICES} from './prices'

const STUDIO='/studio/'
const start=(place='')=>STUDIO+'#/moi'+(place.trim()?'?noi='+encodeURIComponent(place.trim().slice(0,200)):'')
const money=(n:number)=>n.toLocaleString('vi-VN')

/* Picked on the photograph itself (2400 × 1348 px): the roof edge and the nineteen modules that are really there. */
const ROOF='757,506 1850,500 1863,660 1913,660 1937,994 722,985'
const TOP=[791,881,969,1061,1152,1244,1335,1428,1520,1614,1706,1800],MID=[784,875,966,1058,1151,1243,1335,1428,1521,1616,1710,1806],LOW=[775,866,959,1051,1144,0,0,1431,1524,1619,1716,1812]
const MODULES=[...Array.from({length:11},(_,i)=>`${TOP[i]},541 ${TOP[i+1]},542 ${MID[i+1]},714 ${MID[i]},712`),...[0,1,2,3,7,8,9,10].map(i=>`${MID[i]},718 ${MID[i+1]},718 ${LOW[i+1]},${i<4?892:902} ${LOW[i]},${i<4?891:898}`)]

function Mark(){return <img src="/solaropt-mark.svg" alt="" width={28} height={28}/>}
function Ask({id,label='Bắt đầu'}:{id:string;label?:string}){const [place,setPlace]=useState('')
 const go=(e:FormEvent)=>{e.preventDefault();window.location.href=start(place)}
 return <form className="lp-ask" onSubmit={go}><label htmlFor={id} className="lp-sr">Địa chỉ căn nhà</label>
  <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 21s7-6.1 7-11.5A7 7 0 0 0 5 9.5C5 14.9 12 21 12 21z"/><circle cx="12" cy="9.6" r="2.5"/></svg>
  <input id={id} value={place} onChange={e=>setPlace(e.target.value)} placeholder="Địa chỉ hoặc tọa độ căn nhà" maxLength={200} autoComplete="street-address"/><button className="lp-go">{label}</button></form>}
/** Reveals once, and never hides anything from a reader without motion or without the observer. */
function Seen({children,className='',as:Tag='section',id}:{children:ReactNode;className?:string;as?:'section'|'div';id?:string}){const ref=useRef<HTMLElement>(null)
 useEffect(()=>{const el=ref.current!;if(!('IntersectionObserver' in window)||matchMedia('(prefers-reduced-motion:reduce)').matches||el.getBoundingClientRect().top<innerHeight){return}
  el.classList.add('wait');const io=new IntersectionObserver(([e])=>{if(e.isIntersecting){el.classList.remove('wait');io.disconnect()}},{rootMargin:'0px 0px -12% 0px'});io.observe(el);return()=>io.disconnect()},[])
 return <Tag ref={ref as never} id={id} className={`lp-seen ${className}`}>{children}</Tag>}

const STAGES=[
 {name:'Tìm căn nhà',text:'Gõ địa chỉ, dán tọa độ hoặc quay quả địa cầu tới đúng nhà.',img:'/anh/app-tim.webp',alt:'Ảnh vệ tinh khu nhà trong SolarOpt'},
 {name:'Khoanh vùng đọc mái',text:'Kéo một khung quanh nhà. Mái, bồn nước, cây và nhà bên hiện ra để bạn nhận hoặc bỏ từng thứ.',img:'/anh/app-doc.webp',alt:'Danh sách vật đọc được trong vùng đã khoanh'},
 {name:'Xếp tấm và xem bóng',text:'Tấm nằm theo hàng, tránh bóng và lối đi. Kéo một tấm là số điện đổi theo.',img:'/anh/app-xep.webp',alt:'Mái nhà đã xếp tấm pin trong SolarOpt'},
 {name:'Xoay 3D cho chủ nhà xem',text:'Cùng một bản vẽ, nhìn từ mọi phía, nắng chạy theo giờ thật.',img:'/anh/app-3d.webp',alt:'Nhà và tấm pin ở chế độ 3D'},
]
function Stages(){const [i,setI]=useState(0),s=STAGES[i]
 return <div className="lp-stages"><ol>{STAGES.map((v,k)=><li key={v.name}><button type="button" aria-pressed={k===i} onClick={()=>setI(k)}><strong>{v.name}</strong><span>{v.text}</span></button></li>)}</ol>
  <figure><img key={s.img} src={s.img} alt={s.alt} width={1440} height={900} loading="lazy"/></figure></div>}

const FAQ:[string,string][]=[
 ['Có cần lên mái đo nữa không?','Có. Ảnh vệ tinh đủ để báo giá sơ bộ và chọn phương án. Trước khi thi công vẫn phải đo mép mái, chiều cao và xà gồ. SolarOpt đánh dấu số nào là ước tính để đội khảo sát biết cần đo gì.'],
 ['Máy tự đọc mái có đúng không?','Đọc tốt nhà đứng riêng và mái lớn. Nhà ống sát vách hay bị gộp chung, vật nhỏ dưới một mét thường không thấy. Vì vậy mọi thứ máy đọc đều chờ bạn nhận hoặc sửa.'],
 ['Phần kết cấu có thay kỹ sư không?','Không. Đây là bước sàng lọc: cho biết mái dư sức, sát ngưỡng hay thiếu số liệu, và nên đo gì trước. Hồ sơ kết cấu vẫn do kỹ sư có chứng chỉ ký.'],
 ['Có dùng ảnh drone hoặc bản vẽ được không?','Được. Đưa ảnh JPG, PNG, WebP hoặc bản vẽ mặt bằng rồi nhập một cạnh đo thật để lấy tỷ lệ.'],
 ['Dữ liệu dự án ở đâu?','Khách dùng thử lưu ngay trên trình duyệt. Có tài khoản thì lưu trên máy chủ và mở được từ máy khác.'],
]

export default function Landing(){
 const [open,setOpen]=useState(false)
 return <div className="lp">
  <header className="lp-nav"><a className="lp-brand" href="/"><Mark/>SolarOpt</a>
   <nav className={open?'open':''} aria-label="Trang chủ">{[['#cach-lam','Cách làm'],['#nang','Bóng nắng'],['#ket-cau','Sức chịu mái'],['#bao-cao','Báo cáo'],['#gia','Bảng giá']].map(([h,t])=><a key={h} href={h} onClick={()=>setOpen(false)}>{t}</a>)}</nav>
   <a className="lp-btn" href={STUDIO}>Mở studio</a>
   <button type="button" className="lp-burger" aria-expanded={open} aria-label="Danh mục" onClick={()=>setOpen(v=>!v)}><i/><i/></button></header>

  <main>
   <section className="lp-hero">
    <div className="lp-hero-head"><h1>Thiết kế điện mặt trời <span>ngay trên mái nhà thật</span></h1>
     <div><p>Cho đội lắp đặt ở Việt Nam: khoanh mái, xếp tấm, xem bóng, kiểm sức chịu của mái rồi đưa khách bản báo cáo để ký.</p><Ask id="noi-1"/></div></div>
    <div className="lp-roof"><div className="lp-roof-in">
     <img src="/anh/mai-drone.webp" srcSet="/anh/mai-drone-1200.webp 1200w, /anh/mai-drone.webp 2400w" sizes="(max-width:760px) 215vw, 100vw" width={2400} height={1348} alt="Mái nhà nhìn từ trên cao, có 19 tấm pin mặt trời" fetchPriority="high"/>
     <svg viewBox="0 0 2400 1348" aria-hidden="true">
      <polygon className="fill" points={ROOF}/><polygon className="line" points={ROOF} pathLength={1}/>
      <g className="mods">{MODULES.map((p,i)=><polygon key={i} points={p} style={{animationDelay:`${2.1+i*.06}s`}}/>)}</g>
      <g className="nodes">{ROOF.split(' ').map((p,i)=>{const [x,y]=p.split(',').map(Number);return <rect key={p} x={x-11} y={y-11} width={22} height={22} style={{animationDelay:`${.25+i*.26}s`}}/>})}</g>
     </svg></div>
     <p className="lp-tag"><b>19 tấm</b> trên một mặt mái</p></div>
   </section>

   <Seen id="cach-lam" className="lp-pad"><h2>Từ địa chỉ tới bản vẽ <span>trên một màn hình</span></h2><Stages/></Seen>

   <Seen id="nang" className="lp-sun"><div className="lp-wrap"><div className="lp-sun-text"><h2>Bóng của nhà bên <span>che mất mấy tấm?</span></h2>
     <p>Kéo giờ, đổi tháng. Mặt trời dưới đây tính cho Thành phố Hồ Chí Minh, bóng chiếu từ bể nước, tum và nhà cao bên cạnh.</p>
     <p>Trong studio cũng vậy, nhưng trên đúng căn nhà của khách.</p></div><SunHouse/></div></Seen>

   <Seen id="ket-cau" className="lp-load"><figure><img src="/anh/tho-tren-mai.webp" alt="Hai thợ đặt tấm pin lên mái ngói dốc" width={1500} height={1125} loading="lazy"/></figure>
    <div><h2>Mái này có đỡ nổi <span>từng đó tấm không?</span></h2>
     <p>Câu chủ nhà nào cũng hỏi. SolarOpt cộng tải của tấm, khung và gió theo vùng, so với sức đỡ của xà gồ hoặc sàn, rồi trả lời một trong ba:</p>
     <dl><div><dt>Còn dư sức</dt><dd>Kèm số cân mái còn chịu thêm được.</dd></div><div><dt>Sát ngưỡng</dt><dd>Gợi ý thêm chân, đổi hướng ray hoặc bớt tấm, và tính lại ngay.</dd></div><div><dt>Chưa đủ số liệu</dt><dd>Chỉ ra số nào cần đo trước để có câu trả lời.</dd></div></dl>
     <p className="lp-small">Bước sàng lọc trước khi báo giá, không thay hồ sơ kết cấu do kỹ sư ký.</p></div></Seen>

   <Seen className="lp-pad lp-tariff"><h2>Pin cắt từ <span>bậc điện đắt nhất</span></h2><BillTiers/></Seen>

   <Seen id="bao-cao" className="lp-sign"><div className="lp-wrap"><div className="lp-sign-head"><h2>Đưa khách một bản <span>đọc hiểu và ký được</span></h2>
     <p>Mặt bằng, sản lượng từng tháng, dòng tiền 25 năm, sức chịu mái và tọa độ từng tấm. Số nào lấy từ đâu đều ghi ngay bên cạnh.</p></div>
     <div className="lp-sign-pics"><img className="a" src="/anh/ky-truoc-nha.webp" alt="Khách ký giấy tờ trên bìa kẹp trước cửa nhà" width={1500} height={1000} loading="lazy"/><img className="b" src="/anh/bao-cao.webp" alt="Trang đầu một báo cáo SolarOpt" width={900} height={1273} loading="lazy"/><img className="c" src="/anh/phieu-kiem.webp" alt="Thợ mặc áo phản quang cầm phiếu kiểm tra" width={1000} height={667} loading="lazy"/></div></div></Seen>

   <Seen id="gia" className="lp-pad"><h2>Trả theo dự án, <span>không theo đầu người dùng</span></h2>
    <div className="lp-prices" role="table" aria-label="Bảng giá">{PRICES.map(p=><a role="row" key={p.id} href={p.id==='free'?start():STUDIO+'#/goi'}>
     <strong role="cell">{p.name}</strong><span role="cell">{p.note}</span><span role="cell">{p.projects} dự án<small>{p.seats} kỹ sư · {money(p.ai_reads)} lượt AI đọc ảnh</small></span>
     <b role="cell">{p.price_vnd?money(p.price_vnd)+' đ':'0 đ'}<small>{p.period==='year'?'mỗi năm':p.period?'30 ngày':'không cần thẻ'}</small></b></a>)}</div></Seen>

   <Seen className="lp-pad lp-faq"><h2>Hỏi trước <span>khi dùng</span></h2><div>{FAQ.map(([q,a])=><details key={q}><summary>{q}</summary><p>{a}</p></details>)}</div></Seen>

   <section className="lp-end"><img src="/anh/ha-noi.webp" alt="Mái nhà san sát ở Hà Nội" width={1600} height={1067} loading="lazy"/><div><h2>Thử với một mái bạn đang báo giá</h2><Ask id="noi-2" label="Mở căn nhà"/></div></section>
  </main>

  <footer className="lp-foot"><a className="lp-brand" href="/"><Mark/>SolarOpt</a>
   <details><summary>Nguồn ảnh và dữ liệu</summary><p>Ảnh: Kelly L, Thirdman, RDNE Stock project (Pexels); Stefan Thiesen (CC BY-SA 3.0), Richard Mortel (CC BY 2.0) trên Wikimedia Commons. Ảnh đã thu nhỏ, không chỉnh nội dung. Người và công trình trong ảnh không liên quan tới SolarOpt.</p><p>Giá điện: Quyết định 2892/QĐ-BCT. Vị trí mặt trời: công thức NOAA. Font Geist, giấy phép OFL.</p></details>
   <a href={STUDIO}>Mở studio</a></footer>
 </div>
}
