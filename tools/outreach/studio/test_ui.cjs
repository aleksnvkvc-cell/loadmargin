// Optional integration test: jsdom is needed for tests only, never by the app.
// Run against a fresh Studio server with sending disabled.
const {JSDOM, VirtualConsole} = require('jsdom');
const fs = require('node:fs');
const assert = require('node:assert/strict');
const base = process.env.STUDIO_TEST_URL || 'http://127.0.0.1:8765';
const errors = [];
const wait = async predicate => { for(let n=0;n<100;n++){if(predicate())return; await new Promise(r=>setTimeout(r,20));} throw Error('Timed out waiting for UI state'); };
(async()=>{
 const html = fs.readFileSync(__dirname+'/static/index.html','utf8');
 const virtualConsole = new VirtualConsole(); virtualConsole.on('jsdomError',e=>errors.push(e.message));
 const dom = new JSDOM(html,{url:base,runScripts:'outside-only',virtualConsole});
 const w=dom.window, d=w.document;
 w.fetch=(url,options={})=>fetch(base+url,{...options,headers:{...options.headers,...(options.method==='POST'?{'Origin':base}:{})}});
 w.HTMLDialogElement.prototype.showModal=function(){this.setAttribute('open','');};
 w.HTMLDialogElement.prototype.close=function(value=''){this.returnValue=value;this.removeAttribute('open');this.dispatchEvent(new w.Event('close'));};
 w.eval(fs.readFileSync(__dirname+'/static/app.js','utf8'));
 const el=id=>d.getElementById(id), click=selector=>d.querySelector(selector).click();
 const fill=(id,value)=>{el(id).value=value;el(id).dispatchEvent(new w.Event('input',{bubbles:true}));};
 const submit=id=>el(id).dispatchEvent(new w.Event('submit',{bubbles:true,cancelable:true}));
 try {
  await wait(()=>el('metrics').children.length===4);
  click('#main-action');
  fill('campaign-name','UI integration campaign');
  submit('campaign-form');
  await wait(()=>!el('campaign-dialog').hasAttribute('open'));
  click('[data-page="contacts"]');click('#main-action');
  fill('contact-company','Example <script>window.__injected=true</script>');
  fill('contact-name','Alex');fill('contact-email','ui-test@example.com');
  submit('contact-form');
  await wait(()=>!el('contact-dialog').hasAttribute('open'));
  assert.equal(w.__injected,undefined,'contact content must be escaped');
  const checkbox=d.querySelector('[data-select]');checkbox.checked=true;checkbox.dispatchEvent(new w.Event('change',{bubbles:true}));
  el('enroll-campaign').selectedIndex=1;el('enroll-campaign').dispatchEvent(new w.Event('change'));
  click('#enroll-button');
  await wait(()=>el('toast').textContent.includes('1 contacts enrolled'));
  click('[data-page="campaigns"]');click('[data-edit]');
  el('preview-contact').selectedIndex=1;el('preview-contact').dispatchEvent(new w.Event('input'));
  assert.match(el('preview-body').textContent,/Hi Alex,/);
  assert.equal(el('preview-to').textContent,'ui-test@example.com');
  el('campaign-dialog').close();
  click('[data-toggle]');
  await wait(()=>el('confirm-dialog').hasAttribute('open'));
  el('confirm-dialog').close('confirm');
  await wait(()=>el('toast').textContent.includes('Sending is disabled'));
  click('[data-page="contacts"]');
  const status=d.querySelector('[data-contact-status]');status.value='stop';status.dispatchEvent(new w.Event('change',{bubbles:true}));
  await wait(()=>el('confirm-dialog').hasAttribute('open'));el('confirm-dialog').close('confirm');
  await wait(()=>el('contacts-table').textContent.includes('Opt-out preserved'));
  click('[data-page="settings"]');fill('sender-name','Alex');fill('sender-address','Test street 1');fill('daily-cap','10');submit('settings-form');
  await wait(()=>el('toast').textContent==='Sender settings saved.');
  assert.equal(errors.length,0,errors.join('\n'));
  console.log('PASS: UI startup, campaign creation, contact creation, XSS escaping, enrollment, personalized preview, activation gate, permanent opt-out, sender settings. No DOM errors.');
 } finally {dom.window.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
