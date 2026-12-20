/* Load board / TMS workspace. Uses the existing Fleet Console cost engine. */
(function(){
  'use strict';
  const C=window.LMBoardCore;
  const by=id=>document.getElementById(id);
  const channels={'file-board':'Load board file','file-tms':'TMS file','api-board':'Load board API snapshot','api-tms':'TMS API snapshot'};
  let busy=false;
  const controls=['boardSearch','boardStatus','boardEquipment','boardSource','boardSort','boardTruck','boardDriver'];
  function notice(message,bad=false){const n=by('boardNotice');n.textContent=message;n.classList.toggle('neg',bad);}
  function records(){return Array.isArray(DB.boardLoads)?DB.boardLoads.flatMap(r=>{try{const valid=C.normalize(r,r.channel);return [{...valid,importedAt:Number.isFinite(Date.parse(r.importedAt))?r.importedAt:''}];}catch(e){return [];}}):[];}
  function node(tag,content,cls){const x=document.createElement(tag);if(content!=null)x.textContent=String(content);if(cls)x.className=cls;return x;}
  function optionList(select,items,preferred){
    const v=select.value;select.replaceChildren();
    items.forEach(([key,label])=>{const o=node('option',label);o.value=key;select.append(o);});
    if(items.some(x=>x[0]===v))select.value=v;
    else if(items.some(x=>x[0]===preferred))select.value=preferred;
  }
  function hydrateControls(){
    optionList(by('boardTruck'),DB.trucks.length?DB.trucks.map(t=>[t.id,t.name]):[['','No truck configured']]);
    optionList(by('boardDriver'),DB.drivers.length?DB.drivers.map(d=>[d.id,d.name]):[['','No driver pay configured']]);
    optionList(by('boardEquipment'),[['','All equipment'],...Array.from(new Set(records().map(r=>r.equipment))).sort().map(v=>[v,v])]);
  }
  function estimate(r){
    const truckId=by('boardTruck').value,driverId=by('boardDriver').value;
    if(!DB.trucks.some(t=>t.id===truckId)||!C.canScore(r))return null;
    return score(C.toScoreInput(r,truckId,driverId,DB.settings.diesel));
  }
  function visible(){
    const query=by('boardSearch').value.toLowerCase().trim(),status=by('boardStatus').value,eq=by('boardEquipment').value,source=by('boardSource').value;
    const list=records().filter(r=>(!query||[r.origin,r.destination,r.broker,r.externalRef].some(v=>v.toLowerCase().includes(query)))&&(!status||r.status===status)&&(!eq||r.equipment===eq)&&(!source||r.channel===source)).map(r=>({r,s:estimate(r)}));
    const mode=by('boardSort').value;
    if(mode==='recent')list.sort((a,b)=>String(b.r.importedAt).localeCompare(String(a.r.importedAt)));
    else if(mode==='rate')list.sort((a,b)=>b.r.rate-a.r.rate);
    else list.sort((a,b)=>(b.s?b.s[mode]:-Infinity)-(a.s?a.s[mode]:-Infinity)||a.r.externalRef.localeCompare(b.r.externalRef));
    return list;
  }
  function button(text,fn,kind='btn-ghost'){const b=node('button',text,'btn btn-sm '+kind);b.type='button';b.addEventListener('click',fn);return b;}
  function cell(tr,value,cls){const td=node('td',value,cls);tr.append(td);return td;}
  function metric(parent,label,value,detail){
    const t=node('div',null,'tile');t.append(node('div',label,'l'),node('div',value,'v'),node('div',detail,'d'));parent.append(t);
  }
  function showTimestamp(r){
    const t=new Date(r.importedAt);return Number.isNaN(+t)?'Unknown import time':t.toLocaleString();
  }
  function markStale(r){const t=Date.parse(r.importedAt);return !Number.isFinite(t)||Date.now()-t>30*60*1000;}
  function openScore(r){
    if(!C.canScore(r)){notice('Enter deadhead miles first. Missing deadhead is not treated as zero.',true);return;}
    if(!DB.trucks.length){notice('Configure a truck in Fleet & Data before scoring.',true);return;}
    const truckId=by('boardTruck').value,driverId=by('boardDriver').value;
    go('score');
    by('s_truck').value=truckId;if(driverId)by('s_driver').value=driverId;by('s_cust').value='';
    by('s_origin').value=r.origin;by('s_dest').value=r.destination;
    by('s_date').value=r.pickup||new Date().toISOString().slice(0,10);
    by('s_rate').value=r.rate;by('s_loaded').value=r.loaded;by('s_dead').value=r.deadhead;
    by('s_diesel').value=DB.settings.diesel;by('s_extras').value=r.fees??0;by('s_det').value=r.detention??0;
    scoreNow();toast('Load copied for review. No external booking was made.');
  }
  function editDeadhead(r,value){
    try{
      const normalized=C.normalize({...r,deadhead:value},r.channel);
      DB.boardLoads=records().map(x=>x.channel===r.channel&&x.externalRef===r.externalRef?{...normalized,importedAt:x.importedAt}:x);
      save();renderBoard();
    }catch(e){notice(e.message,true);renderBoard();}
  }
  function exportDraft(r,s){
    download('loadmargin-dispatch-review.json',JSON.stringify(C.dispatchDraft(r,s),null,2),'application/json');
    notice('Dispatch review JSON saved. Your TMS must explicitly accept the format; no external order was created.');
  }
  function exportVisible(){
    const v=visible();if(!v.length){notice('No visible loads to export.',true);return;}
    const header=['source','load_id','origin','destination','equipment','broker','status','pickup_date','currency','rate','loaded_mi','deadhead_mi','fees','detention_hrs','estimated_cost','estimated_net','estimated_margin_pct','snapshot_at'];
    const rows=v.map(({r,s})=>[r.channel,r.externalRef,r.origin,r.destination,r.equipment,r.broker,r.status,r.pickup,r.currency,r.rate,r.loaded,r.deadhead,r.fees,r.detention,s?Number(s.cost.toFixed(2)):'',s?Number(s.net.toFixed(2)):'',s?Number((s.margin*100).toFixed(2)):'',r.importedAt]);
    download('loadmargin-board-review.csv',[header,...rows].map(row=>row.map(C.csvCell).join(',')).join('\r\n'),'text/csv');
    notice('Review CSV exported. No loads have been sent or booked.');
  }
  window.renderBoard=function(){
    hydrateControls();
    by('boardModelWarning').textContent=DB.demoFleet?'DEMO FLEET: profitability estimates use illustrative truck and driver costs, not your actual business data.':'';
    const list=visible(),scored=list.filter(x=>x.s),tiles=by('boardTiles');tiles.replaceChildren();
    metric(tiles,'Visible loads',list.length,records().length+' stored snapshots');
    metric(tiles,'Scored loads',scored.length,DB.trucks.length?'Selected truck model':'Configure truck costs');
    metric(tiles,'At target',scored.filter(x=>x.s.margin>=DB.settings.targetMargin&&x.s.net>=0).length,'Estimated, not guaranteed');
    const best=scored.length?Math.max(...scored.map(x=>x.s.net)):null;
    metric(tiles,'Best estimated net',best===null?'—':money(best),'Before acceptance');
    const table=by('boardRows');table.replaceChildren();
    if(!list.length){by('boardLimit').textContent='';const tr=node('tr'),td=cell(tr,'No matching loads. Import an authorized file or sync a configured feed.');td.colSpan=11;table.append(tr);return;}
    list.slice(0,500).forEach(({r,s})=>{
      const tr=node('tr');
      const lane=cell(tr,r.origin+' → '+r.destination);
      lane.append(node('div',r.externalRef+' · '+r.equipment,'hint'));
      cell(tr,r.broker||'—');
      cell(tr,r.pickup||'—');
      const src=cell(tr,channels[r.channel]||'Unknown');
      src.append(node('div',showTimestamp(r)+(markStale(r)?' · stale':'')+' · '+r.status,'hint'));
      cell(tr,money(r.rate));
      cell(tr,Math.round(r.loaded).toLocaleString());
      const d=cell(tr,null);const input=node('input');input.type='number';input.min='0';input.max='100000';input.step='any';input.value=r.deadhead===null?'':r.deadhead;input.placeholder='Required';input.setAttribute('aria-label','Deadhead miles for '+r.externalRef);input.style.width='96px';
      input.addEventListener('change',()=>editDeadhead(r,input.value));d.append(input);
      cell(tr,s?money2(s.rpm):'—');
      cell(tr,s?money(s.net):'—',s&&s.net<0?'neg':'');
      const mar=cell(tr,s?pct(s.margin):'—',s&&s.margin<0?'neg':'');if(s)mar.append(node('div',s.verdict,'hint'));
      const action=cell(tr,null);action.append(button('Review',()=>openScore(r),'btn-gold'),button('TMS draft',()=>exportDraft(r,s)));
      if(r.fees===null||r.detention===null)action.append(node('div','Missing fees / delay assumed zero','hint'));
      table.append(tr);
    });
    by('boardLimit').textContent=list.length>500?'Showing first 500 of '+list.length+' filtered rows. CSV includes all filtered rows.':'';
  };
  async function importFile(event,channel){
    const input=event.currentTarget,f=input.files&&input.files[0];if(!f)return;
    try{
      if(f.size>C.MAX_BYTES)throw Error('File exceeds 2 MB');
      const format=/\.json$/i.test(f.name)?'json':/\.csv$/i.test(f.name)?'csv':null;
      if(!format)throw Error('Choose a CSV or JSON file');
      const parsed=C.parseImport(await f.text(),format,channel);
      if(parsed.errors.length)throw Error('Import stopped: row '+parsed.errors[0].row+' — '+parsed.errors[0].message+'. '+parsed.errors.length+' invalid row(s); nothing changed.');
      DB.boardLoads=C.merge(records(),parsed.records,new Date().toISOString());save();renderBoard();
      notice(parsed.records.length+' rows imported / updated. Source status is not independently verified.'+(storageOK?'':' Storage failed; export your data before closing.'),!storageOK);
    }catch(e){notice(e.message,true);}finally{input.value='';}
  }
  async function sync(channel){
    if(busy)return;busy=true;notice('Requesting an authorized snapshot…');
    by('syncBoard').disabled=true;by('syncTms').disabled=true;
    try{
      const path=channel==='api-board'?'/api/board/loads':'/api/tms/loads';
      const response=await fetch(path,{credentials:'same-origin',cache:'no-store',headers:{Accept:'application/json'},signal:AbortSignal.timeout(15000)});
      if(!response.ok)throw Error('Feed unavailable (HTTP '+response.status+'). No change to prior data.');
      const payload=await response.json();
      if(!payload||!Array.isArray(payload.loads)||!Number.isFinite(Date.parse(payload.fetched_at)))throw Error('Invalid gateway response');
      const parsed=C.normalizeBatch(payload.loads,channel);
      if(parsed.errors.length)throw Error('Feed validation failed; retained prior snapshot.');
      DB.boardLoads=C.merge(records(),parsed.records,payload.fetched_at,channel);save();renderBoard();
      notice(parsed.records.length+' rows synchronized from configured source. Verify availability before booking.'+(storageOK?'':' Storage failed; export your data before closing.'),!storageOK);
    }catch(e){notice('Sync not completed: '+e.message+' On GitHub Pages a gateway must be deployed first.',true);}
    finally{busy=false;by('syncBoard').disabled=false;by('syncTms').disabled=false;}
  }
  document.addEventListener('DOMContentLoaded',()=>{
    controls.forEach(id=>by(id).addEventListener(id==='boardSearch'?'input':'change',renderBoard));
    by('boardFile').addEventListener('change',e=>importFile(e,'file-board'));
    by('tmsFile').addEventListener('change',e=>importFile(e,'file-tms'));
    by('boardTemplate').addEventListener('click',()=>download('loadmargin-load-import-template.csv',C.template,'text/csv'));
    by('boardExport').addEventListener('click',exportVisible);
    by('syncBoard').addEventListener('click',()=>sync('api-board'));
    by('syncTms').addEventListener('click',()=>sync('api-tms'));
    by('boardClear').addEventListener('click',()=>{if(confirm('Clear all board/TMS snapshots? Existing booked loads are kept.')){DB.boardLoads=[];save();renderBoard();notice('Board snapshots cleared.');}});
  });
})();
