/* Fleet reporting: period-filtered, weighted metrics; never attribute orphaned loads to another truck. */
(function(root,factory){const api=factory();if(typeof module==='object'&&module.exports)module.exports=api;else root.LMFleet=api;})(typeof globalThis==='object'?globalThis:this,function(){
  'use strict';
  const finite = x => typeof x==='number' && Number.isFinite(x);
  const dateOK = x => typeof x==='string' && /^\d{4}-\d{2}-\d{2}$/.test(x) && Number.isFinite(Date.parse(x)) && new Date(x).toISOString().slice(0,10)===x;
  function validateActual(a){
    if(!a || !['revenue','cost','loaded','dead','detention'].every(k=>finite(a[k])&&a[k]>=0)) return false;
    return a.loaded+a.dead>0;
  }
  const blank = () => ({loads:0,revenue:0,cost:0,net:0,miles:0,dead:0,days:0,detention:0,losses:0,actualLoads:0,actualRevenue:0,actualCost:0,actualNet:0,actualMiles:0,actualDead:0,actualDetention:0,pairedEstimateNet:0});
  function add(r,s,a){
    r.loads++;r.revenue+=s.revenue;r.cost+=s.cost;r.net+=s.net;r.miles+=s.miles;r.dead+=s.dead;r.days+=s.days;r.detention+=s.detHrs;
    if(s.net<0)r.losses++;
    if(validateActual(a)){r.actualLoads++;r.actualRevenue+=a.revenue;r.actualCost+=a.cost;r.actualNet+=a.revenue-a.cost;r.actualMiles+=a.loaded+a.dead;r.actualDead+=a.dead;r.actualDetention+=a.detention;r.pairedEstimateNet+=s.net;}
  }
  function metrics(r){return {...r,margin:r.revenue?r.net/r.revenue:null,perDay:r.days?r.net/r.days:null,deadPct:r.miles?r.dead/r.miles:null,actualMargin:r.actualRevenue?r.actualNet/r.actualRevenue:null,variance:r.actualLoads?r.actualNet-r.pairedEstimateNet:null};}
  function report(db, score, filters={}){
    const {from='',to='',truckId=''}=filters;
    if((from&&!dateOK(from))||(to&&!dateOK(to))||(from&&to&&from>to))throw new Error('Choose a valid start and end date.');
    const rows=new Map(db.trucks.filter(t=>!truckId||t.id===truckId).map(t=>[t.id,{id:t.id,name:t.name,...blank()}]));
    const total=blank(),details=[];let excluded=0,undated=0,missingDriver=0;
    for(const l of db.loads){
      if(truckId&&l.truckId!==truckId)continue;
      if(!dateOK(l.date)){undated++;if(from||to)continue;}
      else if((from&&l.date<from)||(to&&l.date>to))continue;
      const row=rows.get(l.truckId);
      if(!row){excluded++;continue;}
      if((l.driverId&&!db.drivers.some(d=>d.id===l.driverId))||(!l.driverId&&db.drivers.length)){excluded++;continue;}
      if(!l.driverId)missingDriver++;
      const s=score(l);
      if(!['revenue','cost','net','miles','dead','days','detHrs'].every(k=>finite(s[k]))||s.revenue<0||s.cost<0||s.miles<=0||s.dead<0||s.dead>s.miles||s.days<=0||s.detHrs<0){excluded++;continue;}
      const actual=validateActual(l.fleetActual)?l.fleetActual:null;
      add(row,s,actual);add(total,s,actual);details.push({load:l,truck:row.name,score:s,actual});
    }
    return {rows:[...rows.values()].map(metrics),total:metrics(total),details,excluded,undated,missingDriver};
  }
  function csv(rows){
    const columns=['Truck','Loads','Estimated revenue','Estimated cost','Estimated net','Estimated margin %','Miles','Deadhead %','Estimated profit / truck-day','Loss loads','Actual recorded loads','Actual revenue','Actual cost','Actual net','Actual margin %','Actual miles','Actual deadhead miles','Actual detention hours','Net variance on matched loads'];
    const q=v=>{let s=v==null?'':String(v);if(typeof v==='string'&&/^[\s\u0000-\u001f]*[=+@-]/.test(s))s="'"+s;return '"'+s.replace(/"/g,'""')+'"';};
    const f=v=>v==null?'':Number(v.toFixed(2));const p=v=>v==null?'':f(v*100);
    return [columns,...rows.map(r=>[r.name,r.loads,f(r.revenue),f(r.cost),f(r.net),p(r.margin),f(r.miles),p(r.deadPct),f(r.perDay),r.losses,r.actualLoads,r.actualLoads?f(r.actualRevenue):'',r.actualLoads?f(r.actualCost):'',r.actualLoads?f(r.actualNet):'',p(r.actualMargin),r.actualLoads?f(r.actualMiles):'',r.actualLoads?f(r.actualDead):'',r.actualLoads?f(r.actualDetention):'',f(r.variance)])].map(r=>r.map(q).join(',')).join('\r\n');
  }
  return {report,validateActual,csv};
});
