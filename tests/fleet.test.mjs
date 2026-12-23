import test from 'node:test';
import assert from 'node:assert/strict';
import fleet from '../assets/fleet-core.js';
const db={trucks:[{id:'a',name:'Unit A'},{id:'b',name:'Unit B'},{id:'c',name:'=unsafe'}],drivers:[{id:'d'}],loads:[
{id:'l1',truckId:'a',driverId:'d',date:'2026-12-01',s:{revenue:1000,cost:700,net:300,miles:500,dead:50,days:1,detHrs:2},fleetActual:{revenue:1000,cost:800,loaded:450,dead:60,detention:3}},
{id:'l2',truckId:'b',driverId:'d',date:'2026-12-02',s:{revenue:2000,cost:2100,net:-100,miles:1000,dead:300,days:2,detHrs:3}},
{id:'l3',truckId:'missing',driverId:'d',date:'2026-12-02'},
{id:'l4',truckId:'a',driverId:'missing',date:'2026-12-02'}]};
const score=l=>l.s;
test('counts multiple trucks, inactive units, lost loads, weighted margin, and matched actuals',()=>{
const r=fleet.report(db,score); assert.equal(r.total.loads,2); assert.equal(r.total.net,200); assert.equal(r.total.margin,200/3000); assert.equal(r.total.deadPct,350/1500); assert.equal(r.total.perDay,200/3); assert.equal(r.total.losses,1);assert.equal(r.rows[2].loads,0);assert.equal(r.rows[2].margin,null);assert.equal(r.excluded,2);assert.equal(r.total.actualLoads,1);assert.equal(r.total.actualNet,200);assert.equal(r.total.variance,-100);});
test('date filters inclusive, truck filter, invalid dates rejected',()=>{
assert.equal(fleet.report(db,score,{from:'2026-12-02',to:'2026-12-02'}).total.net,-100);
assert.equal(fleet.report(db,score,{truckId:'a'}).total.net,300);
assert.throws(()=>fleet.report(db,score,{from:'2026-12-03',to:'2026-12-02'}));
assert.throws(()=>fleet.report(db,score,{from:'2026-02-30'}));});
test('reject invalid actual data and preserve missing versus zero actuals',()=>{
assert.equal(fleet.validateActual({revenue:0,cost:0,loaded:0,dead:1,detention:0}),true);
assert.equal(fleet.validateActual({revenue:-1,cost:0,loaded:1,dead:0,detention:0}),false);
assert.equal(fleet.validateActual({revenue:1,cost:0,loaded:0,dead:0,detention:0}),false);
assert.equal(fleet.report(db,score).rows[1].variance,null);});
test('CSV escapes spreadsheet formulas and distinguishes missing actuals',()=>{
const c=fleet.csv(fleet.report(db,score).rows);assert.ok(c.includes('"\'=unsafe"'));assert.ok(c.includes('"Actual recorded loads"'));assert.equal(c.split('\r\n').length,4);});
