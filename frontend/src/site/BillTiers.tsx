import {useState} from 'react'
import {RESIDENTIAL_TIERS,VAT_PCT,residentialBill,residentialKwh} from '../tariff'

const whole=(n:number)=>Math.round(n).toLocaleString('vi-VN')
const CAP=900                              // kWh drawn at full width; bigger bills keep the last tier filling
/** The household tariff as a staircase: solar takes the dearest steps off first. */
export default function BillTiers(){
 const [bill,setBill]=useState(2_500_000),[share,setShare]=useState(40)
 const use=residentialKwh(bill),cut=use*share/100,left=use-cut,saved=bill-residentialBill(left)
 const width=Math.max(CAP,use*1.02);let start=0
 const steps=RESIDENTIAL_TIERS.map(([size,price])=>{const from=start,to=Math.min(width,from+size);start=to;return {from,to,price}}).filter(s=>s.to>s.from)
 const top=RESIDENTIAL_TIERS[RESIDENTIAL_TIERS.length-1][1]
 return <div className="lp-bill">
  <div className="lp-steps" role="img" aria-label={`Dùng ${whole(use)} kWh mỗi tháng; pin thay ${whole(cut)} kWh ở các bậc giá cao nhất`}>
   {steps.map((s,i)=>{const w=s.to-s.from,paid=Math.max(0,Math.min(left,s.to)-s.from),sun=Math.max(0,Math.min(use,s.to)-Math.max(left,s.from))
    return <div key={i} style={{width:`${w/width*100}%`}}><div className="bar" style={{height:`${s.price/top*100}%`}}><i className="paid" style={{width:`${paid/w*100}%`}}/><i className="sun" style={{left:`${paid/w*100}%`,width:`${sun/w*100}%`}}/></div><b>{whole(s.price)} đ</b></div>})}
  </div>
  <div className="lp-bill-side">
   <label><span>Tiền điện mỗi tháng <b>{whole(bill)} đ</b></span><input type="range" min={300_000} max={8_000_000} step={100_000} value={bill} onChange={e=>setBill(Number(e.target.value))}/></label>
   <label><span>Phần điện ban ngày lấy từ pin <b>{share}%</b></span><input type="range" min={10} max={70} step={5} value={share} onChange={e=>setShare(Number(e.target.value))}/></label>
   <p className="lp-saved">Bớt khoảng <strong>{whole(Math.round(saved/10_000)*10_000)} đ</strong> mỗi tháng</p>
   <p className="lp-small">Nhà dùng {whole(use)} kWh mỗi tháng. Giá bán lẻ điện sinh hoạt theo Quyết định 2892/QĐ-BCT, cộng thuế {VAT_PCT}%. Phần pin tự dùng cắt từ bậc đắt nhất xuống. Chưa trừ tiền lắp đặt.</p>
  </div>
 </div>
}
