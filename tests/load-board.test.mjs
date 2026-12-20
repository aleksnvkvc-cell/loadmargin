import test from 'node:test';
import assert from 'node:assert/strict';
import {createRequire} from 'node:module';
import {createGateway} from '../integrations/gateway.mjs';
const require=createRequire(import.meta.url);
const C=require('../assets/load-board-core.js');
const row={load_id:'A1',origin:'Chicago, IL',destination:'Dallas, TX',rate:2400,loaded_mi:800,deadhead_mi:100,status:'available',pickup_date:'2027-01-02'};
test('accept quoted CSV fields, escaped quotes, CRLF and normalize units',()=>{
  const csv='load_id,origin,destination,rate,loaded_mi,deadhead_mi,broker\r\nA1,"Chicago, IL","Dallas, TX",2400,800,100,"Example ""Broker"""\r\n';
  const {records,errors}=C.parseImport(csv,'csv','file-board');
  assert.equal(errors.length,0);assert.equal(records[0].broker,'Example "Broker"');assert.equal(records[0].deadhead,100);
});
test('missing deadhead is unscored and zero is explicit',()=>{
  const missing=C.normalize({...row,deadhead_mi:''},'file-board');
  assert.equal(missing.deadhead,null);assert.equal(C.canScore(missing),false);
  assert.throws(()=>C.toScoreInput(missing,'truck','driver',4));
  const zero=C.normalize({...row,deadhead_mi:0},'file-board');
  assert.equal(C.canScore(zero),true);assert.equal(C.toScoreInput(zero,'truck','driver',4).deadhead,0);
});
test('bad numeric values, invalid dates/status and currency rejected',()=>{
  for(const patch of [{rate:'-1'},{loaded_mi:'10abc'},{deadhead_mi:-1},{pickup_date:'2027-02-31'},{currency:'EUR'},{status:'somewhere'},{rate:Infinity}]){
    assert.throws(()=>C.normalize({...row,...patch},'file-board'));
  }
  assert.throws(()=>C.parseCSV('load_id,origin\nA,"closed'));
  assert.throws(()=>C.parseCSV('load_id,load_id\nA,B'));
});
test('duplicate references in a snapshot are errors and merge updates without duplicating',()=>{
  const {errors}=C.normalizeBatch([row,row],'file-board');
  assert.equal(errors.length,1);
  const old=C.merge([], [C.normalize(row,'file-board')],'2027-01-01T01:00:00Z');
  const next=C.merge(old,[C.normalize({...row,rate:2900},'file-board')],'2027-01-02T01:00:00Z');
  assert.equal(next.length,1);assert.equal(next[0].rate,2900);
  const upstream=C.normalize(row,'api-board');
  const mixed=C.merge(next,[upstream],'2027-01-02T01:00:00Z','api-board');
  assert.equal(mixed.length,2);
  assert.equal(C.merge(mixed,[],'2027-01-03T01:00:00Z','api-board').length,1);
});
test('dispatch JSON is a review draft and CSV escapes formula prefixes',()=>{
  assert.equal(C.dispatchDraft(C.normalize(row,'file-tms'),null).requires_review,true);
  assert.equal(C.csvCell('=cmd'),"\"'=cmd\"");
  assert.equal(C.csvCell(-42),'"-42"');
});
test('gateway requires authentication, returns validated snapshots, read-only and fail-closed',async()=>{
  const token='test-token-not-a-real-secret-1234567890';
  let seen=0;
  const server=createGateway({accessToken:token,board:{url:'https://example.test/authorized',token:'mock-upstream-token'},fetchImpl:async(url,opts)=>{
    seen++;assert.equal(url,'https://example.test/authorized');assert.equal(opts.headers.Authorization,'Bearer mock-upstream-token');assert.equal(opts.redirect,'error');return new Response(JSON.stringify({loads:[row]}),{status:200});
  }});
  await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
  try{
    const url='http://127.0.0.1:'+server.address().port;
    assert.equal((await fetch(url+'/api/board/loads')).status,401);
    assert.equal(seen,0);
    const headers={Authorization:'Bearer '+token};
    assert.equal((await fetch(url+'/api/board/loads',{method:'POST',headers})).status,405);
    assert.equal((await fetch(url+'/api/tms/loads',{headers})).status,503);
    const r=await fetch(url+'/api/board/loads',{headers});
    assert.equal(r.status,200);assert.equal(r.headers.get('cache-control'),'no-store');
    const payload=await r.json();assert.equal(payload.loads[0].externalRef,'A1');assert.equal(payload.source,'api-board');assert.equal(seen,1);
  }finally{await new Promise(resolve=>server.close(resolve));}
});
test('gateway rejects invalid credentials/config and invalid payloads',async()=>{
  assert.throws(()=>createGateway({accessToken:'short'}));
  assert.throws(()=>createGateway({accessToken:'long-enough-for-test-secret-value',board:{url:'http://example.test'}}));
  const token='test-long-token-for-invalid-data-9999';
  const server=createGateway({accessToken:token,board:{url:'https://example.test/loads'},fetchImpl:async()=>new Response(JSON.stringify({loads:[{...row,rate:-9}]}))});
  await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
  try{
    const r=await fetch('http://127.0.0.1:'+server.address().port+'/api/board/loads',{headers:{Authorization:'Bearer '+token}});
    assert.equal(r.status,502);const d=await r.json();assert.equal(d.loads,undefined);
  }finally{await new Promise(resolve=>server.close(resolve));}
});
