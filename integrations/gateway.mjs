// Optional single-operator, read-only feed gateway. Not a public multi-tenant SaaS.
import {createServer} from 'node:http';
import {timingSafeEqual} from 'node:crypto';
import {pathToFileURL} from 'node:url';
import {createRequire} from 'node:module';
const require=createRequire(import.meta.url);
const Core=require('../assets/load-board-core.js');
const LIMIT=2*1024*1024;
const routes={'/api/board/loads':'api-board','/api/tms/loads':'api-tms'};
function validConfig(raw){
  if(!raw?.url)return null;
  const url=new URL(raw.url);
  if(url.protocol!=='https:'||url.username||url.password||url.hash)throw Error('Configured source must be an HTTPS URL without embedded credentials or fragment');
  return {url:url.href,token:raw.token||''};
}
function equalSecret(a,b){
  const x=Buffer.from(a||''),y=Buffer.from(b||'');
  return x.length===y.length&&timingSafeEqual(x,y);
}
function respond(res,status,obj){
  const data=JSON.stringify(obj);
  res.writeHead(status,{'Content-Type':'application/json; charset=utf-8','Cache-Control':'no-store','X-Content-Type-Options':'nosniff'});
  res.end(data);
}
async function limitedText(response){
  if(!response.body)throw Error('Empty upstream response');
  const chunks=[];let size=0;
  for await(const chunk of response.body){
    size+=chunk.length;if(size>LIMIT)throw Error('Upstream payload too large');
    chunks.push(Buffer.from(chunk));
  }
  return Buffer.concat(chunks,size).toString('utf8');
}
export function createGateway({accessToken,board,tms,fetchImpl=fetch}){
  if(typeof accessToken!=='string'||accessToken.length<32)throw Error('LM_GATEWAY_TOKEN must be a strong secret of at least 32 characters');
  const configs={'api-board':validConfig(board),'api-tms':validConfig(tms)};
  const inFlight=new Set();
  return createServer(async(req,res)=>{
    const channel=routes[req.url];
    if(!channel)return respond(res,404,{error:'Not found'});
    if(req.method!=='GET')return respond(res,405,{error:'Read-only endpoint'});
    if(!equalSecret(req.headers.authorization,'Bearer '+accessToken))return respond(res,401,{error:'Unauthorized'});
    const config=configs[channel];
    if(!config)return respond(res,503,{error:'Source is not configured'});
    if(inFlight.has(channel))return respond(res,429,{error:'Sync already running'});
    inFlight.add(channel);
    try{
      const headers={Accept:'application/json'};
      if(config.token)headers.Authorization='Bearer '+config.token;
      const response=await fetchImpl(config.url,{method:'GET',headers,redirect:'error',signal:AbortSignal.timeout(10000)});
      if(!response.ok)throw Error('Upstream error');
      const payload=JSON.parse(await limitedText(response));
      const raw=Array.isArray(payload)?payload:payload.loads;
      const parsed=Core.normalizeBatch(raw,channel);
      if(parsed.errors.length)throw Error('Upstream schema validation failed');
      return respond(res,200,{source:channel,fetched_at:new Date().toISOString(),loads:parsed.records});
    }catch{
      // Never disclose provider response bodies, URLs, tokens or internal errors.
      return respond(res,502,{error:'Configured source unavailable or invalid'});
    }finally{inFlight.delete(channel);}
  });
}
if(process.argv[1]&&import.meta.url===pathToFileURL(process.argv[1]).href){
  const server=createGateway({
    accessToken:process.env.LM_GATEWAY_TOKEN,
    board:{url:process.env.LM_FEED_URL,token:process.env.LM_FEED_TOKEN},
    tms:{url:process.env.LM_TMS_URL,token:process.env.LM_TMS_TOKEN}
  });
  const port=Number(process.env.LM_GATEWAY_PORT||8787);
  if(!Number.isInteger(port)||port<1||port>65535)throw Error('Invalid port');
  server.listen(port,'127.0.0.1',()=>console.log('LoadMargin internal gateway listening on loopback port '+port));
}
