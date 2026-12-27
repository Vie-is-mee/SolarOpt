import test from 'node:test'
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import {PRICES} from '../src/site/prices.ts'

test('the public price list matches the plans the server sells',()=>{
 const source=readFileSync(new URL('../../backend/app/billing.py',import.meta.url),'utf8')
 const sold=[...source.matchAll(/^ {4}"(\w+)": \{"name": "([^"]+)", "price_vnd": ([\d_]+), "period": (None|"\w+"), "projects": (\d+), "ai_reads": (\d+), "chat": \d+, "seats": (\d+),([^\n]*)/gm)].filter(m=>!m[8].includes('"retired"'))
 const num=s=>Number(s.replaceAll('_',''))
 assert.deepEqual(sold.map(m=>[m[1],m[2],num(m[3]),m[4]==='None'?null:m[4].slice(1,-1),num(m[5]),num(m[6]),num(m[7])]),
  PRICES.map(p=>[p.id,p.name,p.price_vnd,p.period,p.projects,p.ai_reads,p.seats]))
})
