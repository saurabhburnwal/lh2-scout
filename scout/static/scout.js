'use strict';
const $ = selector => document.querySelector(selector);
const icons = {
  clock: 'M12 7v5l3 2 M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0',
  sheet: 'M14 3H5v18h14V8l-5-5ZM14 3v5h5M8 12h8v5H8zM12 12v5M8 14.5h8',
  external: 'M14 4h6v6m0-6-9 9m-1-8H4v15h15v-6',
  play: 'M7 4v16l13-8z', search: 'M16 16l5 5M18 10.5a7.5 7.5 0 1 1-15 0 7.5 7.5 0 1 1 15 0',
  x:'M6 6l12 12M18 6 6 18',back:'M20 12H4m7-7-7 7 7 7',right:'M9 5l7 7-7 7',
  link:'M10 14l4-4m-7 1L5 13a4.25 4.25 0 0 0 6 6l2-2M11 7l2-2a4.25 4.25 0 0 1 6 6l-2 2',
  down:'M5 9l7 7 7-7',check:'M5 12l5 5 9-10',list:'M4 6h16M4 12h12M4 18h8',
  monitor:'M3 4h18v13H3zM8 21h8m-4-4v4'
};
function draw(el) {
  const name = el.dataset.icon;
  const svg = document.createElementNS('http://www.w3.org/2000/svg','svg');
  const path = document.createElementNS(svg.namespaceURI,'path');
  svg.setAttribute('viewBox','0 0 24 24');
  svg.setAttribute('aria-hidden','true');
  path.setAttribute('stroke','currentColor');
  path.setAttribute('stroke-width', '1.8');
  path.setAttribute('stroke-linecap','round');
  path.setAttribute('stroke-linejoin','round');
  path.setAttribute('fill',name === 'play' ? 'currentColor' : 'none');
  path.setAttribute('d',icons[name]);
  svg.append(path);
  el.replaceChildren(svg);
  return el;
}
document.querySelectorAll('[data-icon]').forEach(draw);
function node(name, cls, text) {
  const el = document.createElement(name);
  if (cls) el.className = cls;
  if (text != null) el.textContent = text;
  return el;
}
function icon(name, cls) {
  const el = node('span',cls);
  el.dataset.icon = name;
  return draw(el);
}
function field(name, value, tag='span', cls='') {
  const el = node(tag,cls,value);
  el.dataset.field = name;
  return el;
}
function link(url,text) {
  const el = node('a','',text);
  el.href = url;
  return el;
}
const words = {
  COMPLETE:'Complete', NEEDS_IDENTITY:'Needs identification', COLLECTION_INCOMPLETE:'Collection incomplete',
  INSUFFICIENT_EVIDENCE:'Insufficient evidence', UNCERTAIN:'Unconfirmed request', PROVIDER_ERROR:'Provider error',
  INVALID_OUTPUT:'Invalid output', EVALUATING:'Evaluating', workflow_dispatch:'Manual', schedule:'Scheduled'
};
const label = value => words[value] || (value ? value[0].toUpperCase()+value.slice(1).toLowerCase() : '—');
const format = time => time ? new Date(time).toLocaleString('en-GB',{month:'short',day:'numeric',hour:'2-digit',minute:'2-digit'}) : '—';
const badge = fit => field('fit',label(fit),'span','fit '+fit);
const activity = $('#activity'), report = $('#report'), detail = $('#detail'), auth = $('#auth');
let companies = [], activeFilter = 'All', mode, polling, selectedId;
const fits = ['PRIORITIZE','INVESTIGATE','DEPRIORITIZE'];
const statusOf = c => c.primary.fit || c.status;
const matches = (c,key) => key==='All'||statusOf(c)===key||(key==='Other'&&!fits.includes(statusOf(c)));
const search = $('.search input');

async function request(path, body) {
  const options = body ? {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)} : {};
  let res;
  try { res = await fetch(path,{...options,signal:AbortSignal.timeout(25000)}); }
  catch { throw new Error('Connection timed out. Check run history before trying again.'); }
  const data = await res.json().catch(()=>null);
  if(!res.ok || !data) throw new Error(typeof data?.detail==='string' ? data.detail : 'Service unavailable. Please try again.');
  return data;
}
function notice(message) {
  $('#alert').textContent = message;
  $('#alert').hidden = !message;
}
function renderCompanies() {
  const group = $('.filters');
  group.replaceChildren();
  for(const key of ['All',...fits,'Other']) {
    const btn = node('button','',key==='Other'?'Needs review':label(key));
    btn.append(node('span','',companies.filter(c=>matches(c,key)).length));
    btn.setAttribute('aria-pressed',activeFilter===key);
    btn.onclick=()=>{ activeFilter=key;renderCompanies();group.querySelector('[aria-pressed="true"]').focus(); };
    group.append(btn);
  }
  const visible = companies.filter(c => matches(c,activeFilter) &&
    (c.company+' '+c.domain).toLowerCase().includes(search.value.trim().toLowerCase()));
  const rows = $('#rows');
  rows.replaceChildren();
  for(const c of visible) {
    const tr=node('tr');
    const identity=node('div','company');
    const initials=node('span','initials',c.company.split(/\s+/).slice(0,2).map(w=>w.charAt(0)).join('').toUpperCase());
    initials.setAttribute('aria-hidden','true');
    initials.dataset.shade=String(c.company.charCodeAt(0)%4);
    const name=node('div');
    const a=link('/?company='+c.id,c.company);
    name.append(a,node('small','',c.domain||'No verified domain'));
    identity.append(initials,name);
    for(const value of [identity,c.primary.dataset||c.reason||c.primary.why||'—',badge(statusOf(c)),
      label(c.primary.confidence),String(c.opportunity_count),format(c.updated_at),icon('right')]) {
      const td=node('td');
      td.append(value);
      tr.append(td);
    }
    tr.onclick=event=>{
      if(event.ctrlKey||event.metaKey||event.shiftKey||window.getSelection().toString()) return;
      event.preventDefault();
      a.focus();
      history.pushState({drawer:true},'',a.href);
      route();
    };
    rows.append(tr);
  }
  const empty=$('#empty');
  empty.hidden=visible.length>0;
  if(!visible.length) {
    const action = node('button','',companies.length?'Clear filters':'Open Sheet');
    action.onclick=()=>{if(!companies.length) return promptFor('sheet');search.value='';activeFilter='All';renderCompanies();};
    empty.replaceChildren(icon(companies.length?'search':'sheet'),
      node('h3','',companies.length?'No matching companies':'No companies reviewed yet'),
      node('p','',companies.length?'Try a different name or decision.':'Add a company to the Sheet, then run a scan or wait for the next scheduled check.'),action);
  }
  $('#totals').textContent=companies.length?visible.length+' of '+companies.length+' companies · Select a company to inspect all opportunities.':'';
}
function runName(run) {
  return label(run.trigger)+' run · '+label(run.status);
}
function runLink(run) {
  if(!run.url) return node('span','', '#'+run.id);
  const a=link(run.url,'#'+run.id);
  a.target='_blank';
  a.rel='noopener noreferrer';
  return a;
}
function renderActivity(run) {
  const current=node('div','current'), summary=node('div');
  activity.replaceChildren(current);
  current.append(icon(!run?'clock':run.status==='complete'?'check':run.status==='failed'?'x':'clock','run-icon '+(run?.status||'')),summary);
  summary.append(node('strong','',run?runName(run):'Waiting for the first scan'));
  const sub=node('p');
  summary.append(sub);
  if(!run) { sub.textContent='Scheduled scans and manual runs will appear here.'; return; }
  sub.append(runLink(run), ' · '+(run.ended_at?format(run.ended_at):run.stage||'Queued'));
  if (run.error||run.status==='failed') summary.append(node('p','',run.error||run.stage));
  if (run.model_calls==null) return;
  const metrics=node('div','stats');
  for(const [key,name] of [['new_rows','Researched'],['synced','Synced'],['skipped','Skipped'],['failed','Failed'],['model_calls','Model calls'],['opportunities','Opportunities']]){
    const item=node('div');
    item.append(node('strong','',run[key]),node('span','',name));
    metrics.append(item);
  }
  activity.append(metrics);
}
function renderRuns(data) {
  $('#recent').replaceChildren();
  for(const [name,run] of [['Last successful schedule',data.last_schedule],['Latest manual run',data.runs.find(r=>r.trigger==='workflow_dispatch')]]) {
    const item=node('div');
    item.append(node('h3','',name));
    if(run) item.append(runLink(run),' · '+label(run.status)+' · '+format(run.started_at));
    else item.append('No run recorded');
    $('#recent').append(item);
  }
  const rows=$('#run-rows');
  rows.replaceChildren();
  $('#run-empty').hidden=data.history.length>0;
  for(const r of data.history) {
    const tr=node('tr');
    for(const val of [runLink(r),format(r.started_at),runName(r),r.synced,r.skipped,r.failed,r.model_calls,r.opportunities]){
      const td=node('td');td.append(val);tr.append(td);
    }
    rows.append(tr);
  }
}
function citations(ids,sources) {
  const group=node('div','fact-links');
  for(const id of ids) {
    const e=sources.find(x=>x.id===id);
    if(!e) continue;
    const btn=node('button');
    btn.dataset.citation=id;
    btn.append(icon(e.method==='playwright'?'monitor':'link'),id+' · '+e.publisher);
    btn.onclick=()=>{
      const target=document.getElementById('source-'+id);
      target.open=true;target.focus();target.scrollIntoView({block:'center'});
    };
    group.append(btn);
  }
  return group;
}
function opportunity(item,index,sources) {
  const box=node('details','candidate');
  box.open=index===0;
  const summary=node('summary');
  const title=node('div');
  title.append(node('div','label',(index===0?'Primary · ':'')+'Opportunity '+(index+1)),field('dataset',item.dataset,'h3'));
  summary.append(title,badge(item.fit),icon('down'));
  const content=node('div','content');
  const conf=node('p');
  conf.append(field('confidence',label(item.confidence),'strong'),' confidence');
  content.append(conf,field('confidence_reason',item.confidence_reason,'p','reason'));
  for (const note of [...(item.adjustments||[]),...(item.review_flags||[])]) content.append(node('p','reason',note));
  content.append(node('h3','','What we observed'));
  const facts=node('ul');
  for(const fact of item.facts) {
    const li=node('li','fact');li.append(field('claim',fact.claim),citations(fact.evidence_ids,sources));facts.append(li);
  }
  content.append(facts,node('h3','','What it suggests'));
  for(const [key,title] of [['workflow','Workflow'],['ai_task','AI task']]) {
    const p=node('p');
    p.append(node('strong','',title+' · '),field(key,item[key]));
    content.append(p);
  }
  content.append(field('rationale',item.rationale,'p'),node('h3','','What could change our mind'),
    field('limitation',item.limitation,'p'),node('h3','','Ask next'),field('follow_up',item.follow_up,'p','question'));
  box.append(summary,content);
  return box;
}
function renderReport(c) {
  const heading=node('div','byline');
  heading.append(c.domain||'No verified domain', ' · '+format(c.updated_at));
  const count=node('div','aside');
  count.append(node('h3','',c.opportunity_count+' '+(c.opportunity_count===1?'opportunity':'opportunities')),
    node('span','mini',c.model ? c.model.requests+' model request'+(c.model.requests===1?'':'s')+' · '+c.model.model : 'No model request'));
  report.replaceChildren(node('h2','',c.company),heading,count);
  c.opportunities.forEach((item,index)=>report.append(opportunity(item,index,c.evidence)));
  if(!c.opportunity_count){
    const status=node('div','aside');
    status.append(badge(statusOf(c)),field('confidence',c.primary.confidence?label(c.primary.confidence):''));
    report.append(status,field('reason',c.primary.why,'p'),citations(c.primary.evidence_ids,c.evidence));
    if(c.primary.follow_up) report.append(node('h3','','Ask next'),field('follow_up',c.primary.follow_up,'p','question'));
  }
  if(!c.evidence.length) return;
  const area=node('section','sources');
  area.append(node('h3','','Source passages · '+c.evidence.length));
  for(const source of c.evidence){
    const box=node('details');box.id='source-'+source.id;box.tabIndex=-1;
    const summary=node('summary');
    summary.append(node('b','',source.id),source.publisher,node('span','mini',source.method==='playwright'?'Playwright':'HTTP'),icon('down'));
    const meta=node('div','byline');
    meta.append(format(source.fetched_at));
    if(source.interaction) meta.append(' · '+source.interaction);
    if(/^https?:\/\//i.test(source.url)){
      const url=link(source.url,'Open source ↗');
      url.target='_blank';url.rel='noopener noreferrer';meta.append(url);
    }
    box.append(summary,node('blockquote','',source.passage),meta);
    area.append(box);
  }
  report.append(area);
}
async function route(){
  const params=new URLSearchParams(location.search);
  const runs=params.get('view')==='runs';
  $('#work').hidden=runs;
  $('#runs').hidden=!runs;
  $('#title').textContent=runs?'Run history':'Partnership research';
  $('#intro').textContent=runs?'Compare scheduled scans and manual requests.':'Review potential datasets and decide which conversations to start.';
  $(runs?'#overview':'#history').removeAttribute('aria-current');
  $(runs?'#history':'#overview').setAttribute('aria-current','page');
  const id=params.get('company');
  selectedId=id;
  if(!id){ detail.close(); return; }
  report.textContent='Loading assessment…';
  if(!detail.open) detail.showModal();
  detail.scrollTop=0;
  try {
    const c=await request('/companies/'+encodeURIComponent(id));
    if(selectedId===id) renderReport(c);
  } catch(err){ if(selectedId===id) report.textContent=err.message; }
}
function dismiss() {
  if (auth.open){auth.close();return;}
  if(history.state?.drawer) history.back();
  else { history.replaceState({},'','/');route(); }
}
detail.oncancel=e=>{e.preventDefault();dismiss();};
window.onpopstate=route;
document.querySelectorAll('.close').forEach(btn=>btn.onclick=dismiss);
for(const modal of [auth,detail]) modal.onclick=e=>{
  if(e.target===modal && !modal.matches(':hover')) dismiss();
  else if(e.target===modal){
    const rect=modal.getBoundingClientRect();
    if(e.clientX<rect.left||e.clientX>rect.right||e.clientY<rect.top||e.clientY>rect.bottom) dismiss();
  }
};
$('#copy').onclick=async()=>{
  const message=$('#copy span:last-child');
  try{await navigator.clipboard.writeText(location.href);message.textContent='Copied';}
  catch{message.textContent='Copy from address bar';}
  setTimeout(()=>{message.textContent='Copy link';},2000);
};

async function reload(){
  try {
    const data=await request('/companies');
    companies=data.companies;
    renderCompanies();renderRuns(data);
    if(!polling) renderActivity(data.history[0]);
    notice('');
    const pending=data.history.find(r=>r.status==='running');
    if(pending&&!polling) watch(pending);
  }catch(err){notice(err.message);activity.textContent='Unable to load the latest run.';}
}
async function watch(run) {
  polling=run.id;
  renderActivity(run);
  $('#run').disabled=true;
  try{
    while(!['complete','failed'].includes(run.status)){
      await new Promise(resolve=>setTimeout(resolve,5000));
      run=await request('/runs/'+run.id);
      renderActivity(run);
    }
    if(run.status==='complete') await reload();
    else notice(run.stage||'Scan failed. Check run history.');
  }catch(err){notice(err.message);}
  finally{polling=null;$('#run').disabled=false;}
}
function promptFor(action) {
  mode=action;
  const run=mode==='run';
  $('#action-title').textContent=run?'Run a scan':'Open the input Sheet';
  $('#purpose').textContent=run?'Check for new or edited companies and retry pending writes.':'Add company names and optional websites in the first three columns.';
  $('#error').textContent='';
  $('#confirm').textContent=run?'Start scan':'Unlock Sheet';
  $('#confirm').hidden=false;
  $('#sheet-link').hidden=true;
  $('#sheet-link').removeAttribute('href');
  $('#code').value='';
  auth.showModal();$('#code').focus();
}
auth.onclose=()=>{ $('#code').value='';$('#sheet-link').removeAttribute('href'); };
$('#sheet').onclick=()=>promptFor('sheet');
$('#run').onclick=()=>promptFor('run');
$('#access').onsubmit=async event=>{
  event.preventDefault();
  const btn=$('#confirm');
  if(btn.disabled||btn.hidden) return;
  btn.disabled=true;$('#error').textContent='Checking access…';
  const action=mode;
  try{
    const data=await request(action==='run'?'/runs':'/sheet',{code:$('#code').value});
    $('#code').value='';$('#error').textContent='';
    if(action==='run'){auth.close();watch(data);}
    else if(auth.open&&mode===action){
      btn.hidden=true;
      const a=$('#sheet-link'); a.href=data.url;a.hidden=false;a.focus();
    }
  }catch(err){$('#error').textContent=err.message;$('#code').focus();}
  finally{btn.disabled=false;}
};
search.oninput=renderCompanies;
route();reload();
setInterval(()=>{if(!document.hidden&&!polling&&!detail.open&&!auth.open)reload();},60000);
