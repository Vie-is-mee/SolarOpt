// The public price list. backend/app/billing.py is the source; scripts/prices.test.mjs fails when the two differ,
// so the landing page can show prices at once instead of waiting for the server to wake.
export type Price={id:string;name:string;price_vnd:number;period:'month'|'year'|null;projects:number;seats:number;ai_reads:number;note:string}
export const PRICES:Price[]=[
 {id:'free',name:'Dùng thử',price_vnd:0,period:null,projects:1,seats:1,ai_reads:5,note:'Làm thử trọn một căn nhà'},
 {id:'single',name:'Dự án lẻ',price_vnd:5_990_000,period:'month',projects:1,seats:1,ai_reads:20,note:'Một công trình trong 30 ngày'},
 {id:'start',name:'Start',price_vnd:17_900_000,period:'year',projects:8,seats:2,ai_reads:160,note:'Đội nhỏ, vài công trình mỗi quý'},
 {id:'team',name:'Team',price_vnd:34_900_000,period:'year',projects:24,seats:5,ai_reads:480,note:'Đội lắp đều hai công trình mỗi tháng'},
 {id:'pro',name:'Pro',price_vnd:54_900_000,period:'year',projects:60,seats:10,ai_reads:1200,note:'Nhiều đội, nhiều tỉnh'},
]
