/* LoadMargin normalized load-feed contract. No provider credentials or network access. */
(function(root,factory){
  const api=factory();
  if(typeof module==='object'&&module.exports) module.exports=api;
  else root.LMBoardCore=api;
})(typeof globalThis==='object'?globalThis:this,function(){
  'use strict';
  const MAX_ROWS=2000, MAX_BYTES=2*1024*1024;
  function value(x){return String(x??'').trim();}
  function text(x,n=200){const v=value(x);if(v.length>n||/[\u0000-\u001f\u007f]/.test(v))throw Error('Invalid text field');return v;}
  function money(x,field,{required=false,max=10000000,min=0}={}){
    if(x===null||x===undefined||value(x)===''){if(required)throw Error(field+' is required');return null;}
    if(!/^\d+(?:\.\d+)?$/.test(value(x)))throw Error(field+' must be a non-negative decimal');
    const n=Number(x);if(!Number.isFinite(n)||n<min||n>max)throw Error(field+' is outside the accepted range');return n;
  }
  function date(x){
    const v=value(x);if(!v)return '';
    if(!/^\d{4}-\d{2}-\d{2}$/.test(v))throw Error('Pickup date must be YYYY-MM-DD');
    const d=new Date(v+'T00:00:00Z');
    if(Number.isNaN(+d)||d.toISOString().slice(0,10)!==v)throw Error('Invalid pickup date');
    return v;
  }
  function normalize(row,channel){
    if(!row||typeof row!=='object'||Array.isArray(row))throw Error('Expected a load object');
    if(!['file-board','file-tms','api-board','api-tms'].includes(channel))throw Error('Unknown import channel');
    const externalRef=text(row.externalRef??row.load_id??row.id??'',100);
    const origin=text(row.origin), destination=text(row.destination??row.dest);
    if(!externalRef||!origin||!destination)throw Error('Load reference, origin and destination are required');
    const equipment=text(row.equipment||'Unspecified',40);
    const broker=text(row.broker??row.customer??'',120);
    const status=value(row.status||'unknown').toLowerCase();
    if(!['available','quoted','planned','dispatched','completed','cancelled','unknown'].includes(status))throw Error('Unrecognized status');
    const currency=value(row.currency||'USD').toUpperCase();
    if(currency!=='USD')throw Error('Only USD records are supported');
    const rate=money(row.rate,'Rate',{required:true,min:0.01});
    const loaded=money(row.loaded_mi??row.loaded,'Loaded miles',{required:true,min:0.01,max:100000});
    return {
      channel,externalRef,origin,destination,equipment,broker,status,currency,rate,loaded,
      deadhead:money(row.deadhead_mi??row.deadhead,'Deadhead miles',{max:100000}),
      fees:money(row.fees??row.extras,'Fees'),
      detention:money(row.detention_hrs??row.detention,'Detention hours',{max:1000}),
      pickup:date(row.pickup_date??row.pickup??row.date)
    };
  }
  // RFC 4180-style quoted field parser including escaped quotes and line breaks.
  function parseCSV(input){
    if(typeof input!=='string'||input.length>MAX_BYTES)throw Error('File is too large');
    const csv=input.replace(/^\uFEFF/,'');
    let rows=[],row=[],field='',quoted=false,closed=false;
    const endField=()=>{row.push(field);field='';closed=false;};
    const endRow=()=>{endField();if(row.some(x=>x!==''))rows.push(row);row=[];if(rows.length>MAX_ROWS+1)throw Error('Too many rows');};
    for(let i=0;i<csv.length;i++){
      const c=csv[i];
      if(quoted){if(c==='"'){if(csv[i+1]==='"'){field+='"';i++;}else{quoted=false;closed=true;}}else field+=c;continue;}
      if(c==='"'){if(field||closed)throw Error('Invalid CSV quoting');quoted=true;continue;}
      if(c===','){endField();continue;}
      if(c==='\n'||c==='\r'){if(c==='\r'&&csv[i+1]==='\n')i++;endRow();continue;}
      if(closed)throw Error('Expected separator after closing quote');
      field+=c;
    }
    if(quoted)throw Error('Unclosed CSV quote');
    if(field||row.length||closed)endRow();
    if(!rows.length)throw Error('CSV is empty');
    const headers=rows.shift().map(x=>value(x).toLowerCase());
    if(headers.some(x=>!x)||new Set(headers).size!==headers.length)throw Error('Blank or duplicate CSV headers');
    if(rows.some(x=>x.length!==headers.length))throw Error('CSV row has wrong number of fields');
    return rows.map(x=>Object.fromEntries(headers.map((h,i)=>[h,x[i]])));
  }
  function parseImport(input,format,channel){
    if(typeof input!=='string'||input.length>MAX_BYTES)throw Error('File is too large');
    let raw=format==='json'?JSON.parse(input):parseCSV(input);
    if(!Array.isArray(raw))raw=raw&&raw.loads;
    return normalizeBatch(raw,channel);
  }
  function normalizeBatch(raw,channel){
    if(!Array.isArray(raw)||raw.length>MAX_ROWS)throw Error('Expected at most '+MAX_ROWS+' load rows');
    const records=[],errors=[],seen=new Set();
    raw.forEach((r,i)=>{
      try{const n=normalize(r,channel);if(seen.has(n.externalRef))throw Error('Duplicate load reference');seen.add(n.externalRef);records.push(n);}
      catch(e){errors.push({row:i+1,message:e.message});}
    });
    return {records,errors};
  }
  function merge(existing,incoming,stamp,replaceChannel){
    const keyed=new Map();
    existing.forEach(r=>{if(r.channel!==replaceChannel)keyed.set(r.channel+'\u0000'+r.externalRef,r);});
    incoming.forEach(r=>keyed.set(r.channel+'\u0000'+r.externalRef,{...r,importedAt:stamp}));
    if(keyed.size>MAX_ROWS*4)throw Error('Board storage limit reached. Clear unused snapshots first.');
    return [...keyed.values()];
  }
  function canScore(r){return Number.isFinite(r.deadhead)&&r.deadhead>=0;}
  function toScoreInput(r,truckId,driverId,diesel){
    if(!canScore(r))throw Error('Enter deadhead miles before scoring');
    return {truckId,driverId,origin:r.origin,dest:r.destination,date:r.pickup,rate:r.rate,loaded:r.loaded,deadhead:r.deadhead,diesel,extras:r.fees??0,detentionHrs:r.detention??0,detentionPay:0};
  }
  // Export a review record, not a booked tender or external TMS write.
  function dispatchDraft(r,estimate){
    return {schema:'loadmargin.dispatch-draft.v1',requires_review:true,source:r.channel,source_reference:r.externalRef,source_status:r.status,currency:'USD',origin:r.origin,destination:r.destination,pickup_date:r.pickup,equipment:r.equipment,broker:r.broker,rate:r.rate,loaded_mi:r.loaded,deadhead_mi:r.deadhead,fees:r.fees,detention_hrs:r.detention,estimate:estimate?{cost:estimate.cost,net:estimate.net,margin:estimate.margin}:null};
  }
  function csvCell(v){
    let s=String(v??'');
    // Protect spreadsheet consumers against formula injection from imported text.
    if(typeof v!=='number'&&/^[\s\uFEFF]*[=+\-@]/.test(s))s="'"+s;
    return '"'+s.replace(/"/g,'""')+'"';
  }
  const template='load_id,origin,destination,equipment,broker,status,pickup_date,currency,rate,loaded_mi,deadhead_mi,fees,detention_hrs\r\n';
  return {MAX_ROWS,MAX_BYTES,normalize,normalizeBatch,parseCSV,parseImport,merge,canScore,toScoreInput,dispatchDraft,csvCell,template};
});
