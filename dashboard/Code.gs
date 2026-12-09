/**
 * Bound Google Sheets read-only monitor. No credentials in code/cells.
 * Install once using setupDashboard() in the owner's spreadsheet.
 * Only overwrites reserved monitoring ranges, never portfolio holdings,
 * opportunity research, strategy mapping, or investment source data.
 */
const ICC_REPO = 'alfatheducationid/investment';
const ICC_GITHUB = 'https://api.github.com/repos/' + ICC_REPO + '/actions/runs?per_page=100';
const ICC_TABS = ['DASHBOARD','AUTOMATION','COVERAGE','STRATEGY','PORTFOLIO','OPPORTUNITIES','LOG'];
const ICC_ZONE = 'Asia/Jakarta';
const ICC_GITHUB_INTERVAL = 15 * 60 * 1000;

function onOpen() {
  SpreadsheetApp.getUi().createMenu('Investment Monitor')
    .addItem('Install 5-minute sync', 'setupDashboard')
    .addItem('Refresh now', 'refreshNow')
    .addItem('Stop scheduled refresh', 'stopDashboardSync').addToUi();
}
function setupDashboard() {
  const ss = SpreadsheetApp.getActiveSpreadsheet(), ui = SpreadsheetApp.getUi();
  if (!ss || ICC_TABS.some(n => !ss.getSheetByName(n))) throw Error('Open the Investment Control Center spreadsheet.');
  const endpoint = String(ss.getSheetByName('LOG').getRange('B23').getValue()).trim();
  if (!/^https:\/\/[a-z0-9]+\.supabase\.co\/functions\/v1\/investment-dashboard$/.test(endpoint))
    throw Error('LOG!B23 must contain the official dashboard endpoint.');
  const answer = ui.prompt('Monitoring token', 'Paste the scoped investment_dashboard_read_token from Supabase Vault. Never paste a service-role key. Token is kept in your User Properties, not spreadsheet cells.', ui.ButtonSet.OK_CANCEL);
  if (answer.getSelectedButton() !== ui.Button.OK) return;
  const token = answer.getResponseText().trim();
  if (!/^[a-f0-9]{64}$/.test(token)) throw Error('Invalid monitoring token format.');
  const props = PropertiesService.getUserProperties();
  props.setProperties({ICC_SHEET_ID:ss.getId(),ICC_ENDPOINT:endpoint,ICC_TOKEN:token});
  if (!refreshDashboard(true)) { ui.alert('Initial sync failed. See DASHBOARD sync status. Trigger not installed.'); return; }
  ScriptApp.getProjectTriggers().filter(t=>t.getHandlerFunction()==='refreshDashboard').forEach(t=>ScriptApp.deleteTrigger(t));
  ScriptApp.newTrigger('refreshDashboard').timeBased().everyMinutes(5).create();
  ss.getSheetByName('AUTOMATION').getRange('B20:C20').setValues([['PASS','Owner installed 5-minute trigger; timing best effort']]);
  ui.alert('Monitoring installed. First source sync succeeded.');
}
function stopDashboardSync() {
  ScriptApp.getProjectTriggers().filter(t=>t.getHandlerFunction()==='refreshDashboard').forEach(t=>ScriptApp.deleteTrigger(t));
  const p = PropertiesService.getUserProperties(), id = p.getProperty('ICC_SHEET_ID');
  p.deleteProperty('ICC_TOKEN');
  if(id) {
    const ss=SpreadsheetApp.openById(id);
    ss.getSheetByName('DASHBOARD').getRange('B4:C4').setValues([['STOPPED','Scheduled refresh disabled']]);
    ss.getSheetByName('AUTOMATION').getRange('B20:C20').setValues([['STOPPED','Owner stopped refresh']]);
  }
}
function statusOf(run) {
  return run.status==='in_progress'?'RUNNING':String(run.status||'UNKNOWN').toUpperCase();
}
function formatWib(value) {
  return Utilities.formatDate(new Date(value),ICC_ZONE,'yyyy-MM-dd HH:mm:ss')+' WIB';
}
function safeText(v) {
  const s=String(v==null?'':v);
  // Treat provider-controlled text as text, not sheet formulas.
  return /^[=+@-]/.test(s)?"'"+s:s;
}
// The existing 5-minute trigger calls this function; only a deliberate menu
// action forces a GitHub refresh. An Apps Script trigger event is not "true".
function refreshNow() { return refreshDashboard(true); }

function headerValue(response, name) {
  const headers = response.getAllHeaders();
  const key = Object.keys(headers).find(k => k.toLowerCase() === name.toLowerCase());
  const v = key ? headers[key] : '';
  return Array.isArray(v) ? String(v[0] || '') : String(v || '');
}
function ghResult(props, force) {
  const now = Date.now(), last = Number(props.getProperty('ICC_GH_LAST_OK') || 0);
  const next = Number(props.getProperty('ICC_GH_NEXT') || 0);
  const retryAt = Number(props.getProperty('ICC_GH_BACKOFF') || 0);
  const previous = props.getProperty('ICC_GH_STATUS') || '';
  const detail = props.getProperty('ICC_GH_DETAIL') || 'No successful GitHub refresh';
  if (now < retryAt || (!force && now < next)) {
    return {ok: previous === 'OK' && last > 0 && now - last <= ICC_GITHUB_INTERVAL + 5*60*1000,
      detail: detail, last: last, cached: true};
  }
  const token = String(PropertiesService.getScriptProperties().getProperty('GITHUB_TOKEN') || '').trim();
  props.setProperty('ICC_GH_NEXT', String(now + ICC_GITHUB_INTERVAL));
  let message = '';
  try {
    if (!token) throw Error('TOKEN_MISSING');
    const response = UrlFetchApp.fetch(ICC_GITHUB, {
      method:'get', headers:{Authorization:'Bearer '+token, Accept:'application/vnd.github+json',
        'X-GitHub-Api-Version':'2022-11-28'}, followRedirects:false,muteHttpExceptions:true
    });
    const status = response.getResponseCode();
    if (status !== 200) {
      const remaining = headerValue(response,'x-ratelimit-remaining');
      const reset = Number(headerValue(response,'x-ratelimit-reset'))*1000;
      const retry = Number(headerValue(response,'retry-after'))*1000;
      message='GitHub HTTP '+status;
      if ((status===403||status===429) && (remaining==='0'||retry>0||status===429)) {
        const until=Math.max(now+ICC_GITHUB_INTERVAL,remaining==='0'&&Number.isFinite(reset)?reset+60000:0,
          Number.isFinite(retry)&&retry>0?now+retry:0);
        props.setProperty('ICC_GH_BACKOFF',String(until));
        message+='; rate limit / retry cooldown until '+formatWib(until);
      } else if(status===401||status===403) {
        message+='; check token access or API restrictions';
      }
      throw Error('HTTP_FAILURE');
    }
    const gh=JSON.parse(response.getContentText());
    if(!gh||!Array.isArray(gh.workflow_runs))throw Error('INVALID_RESPONSE');
    return {ok:true,last:now,runs:gh.workflow_runs};
  } catch(e) {
    if(!message)message=e.message==='TOKEN_MISSING'?'GitHub token missing in Script Properties':'GitHub refresh failed';
    props.setProperties({ICC_GH_STATUS:'FAILED',ICC_GH_DETAIL:message});
    return {ok:false,detail:message,last:last};
  }
}
function writeGithub(ss, runs) {
  const a=ss.getSheetByName('AUTOMATION'),l=ss.getSheetByName('LOG');
  const names=['UNIVERSE','COLLECT MARKET','COLLECT FINANCIAL','COLLECT NEWS','SCREEN','ANALYZE','TEST'];
  runs=runs.slice().sort((m,n)=>String(n.created_at).localeCompare(String(m.created_at)));
  a.getRange('C5:F11').setValues(names.map(n=>{
    const r=runs.find(v=>v.name===n);
    return [r?statusOf(r):'NO RECENT RUN',r?safeText(String(r.conclusion||'').toUpperCase()):'',
      r?safeText(r.updated_at):'',r?safeText(r.html_url):'https://github.com/'+ICC_REPO+'/actions'];
  }));
  const recent=runs.slice(0,10).map(v=>[String(v.id),safeText(v.name),statusOf(v),safeText(String(v.conclusion||'').toUpperCase()),safeText(v.updated_at),safeText(v.html_url)]);
  while(recent.length<10)recent.push(['','','','','','']);
  l.getRange('A5:F14').setValues(recent);
}
function writeSupabase(ss,x) {
  if(!x||x.universe_publish!=='complete'||!x.counts||!x.pilot||!x.observed)
    throw Error('Universe publication or response incomplete');
  const d=ss.getSheetByName('DASHBOARD'),a=ss.getSheetByName('AUTOMATION'),
    c=ss.getSheetByName('COVERAGE'),pf=ss.getSheetByName('PORTFOLIO');
  const counts=x.counts,eligible=Number(counts.ELIGIBLE||0),excluded=Number(counts.EXCLUDED||0),unresolved=Number(counts.UNRESOLVED||0);
  const all=eligible+excluded+unresolved;
  if(!Number.isFinite(all)||eligible<=0||!['market','financial','news','screening','valuations','portfolio','transactions'].every(k=>x[k]!=null&&Number.isFinite(Number(x[k]))))
    throw Error('Invalid coverage response');
  const gates=x.gates||{},cls=gates['universe-classification']||{},ver=gates['collection-verification']||{},rel=gates['collection-release']||{};
  const clsPass=cls.status==='VERIFIED'&&typeof cls.version==='string'&&cls.version.length>0;
  const released=rel.status==='RELEASED';
  const pilotPass=x.pilot_complete===true&&x.pilot.attempted===100&&x.pilot.all_ok===100;
  const stamp=formatWib(x.observed);
  c.getRange('B5:B13').setValues([[all],[eligible],[excluded],[unresolved],[Number(x.pilot.attempted||0)],[Number(x.pilot.all_ok||0)],[pilotPass?'PASS':x.pilot_complete?'FAILED':'RUNNING'],[clsPass?safeText(cls.version):'PENDING'],[stamp]]);
  const j=x.collectors||{},sources=['collect-market','collect-financial','collect-news'],presence=[x.market,x.financial,x.news];
  c.getRange('B16:G18').setValues(sources.map((n,i)=>{
    const z=j[n],r=z&&z.results||{};
    return [eligible,z?Number(z.attempted||0):'',z?Number(r.OK||0):'',Number(presence[i]),z?Number(r.FAILED||0):'',z?Number(z.pending||0):''];
  }));
  c.getRange('E19:E20').setValues([[Number(x.screening)],[Number(x.valuations)]]);
  pf.getRange('B5:B6').setValues([[Number(x.portfolio)],[Number(x.transactions)]]);
  const modes=[released?'ACTIVE':'CONDITIONAL',released?'ACTIVE':'GATED',released?'ACTIVE':'GATED',released?'ACTIVE':'GATED','DISABLED','DISABLED','ACTIVE'];
  const notes=['Weekly universe refresh','Independent market collection','Independent financial collection','Independent news collection; RSS coverage only','Production not released','Production not released','Offline tests only'];
  a.getRange('B5:B11').setValues(modes.map(v=>[v]));
  a.getRange('G5:G11').setValues(notes.map(v=>[v]));
  a.getRange('B15:C19').setValues([
    ['PASS','Current published generation'],
    [clsPass?'PASS':'PENDING',clsPass?safeText(cls.version):'Await verified universe refresh'],
    [pilotPass?'PASS':x.pilot_complete?'FAILED':'RUNNING',x.pilot.all_ok+'/100 all collector stages OK'],
    [ver.status==='PASS'?'PASS':ver.status==='BLOCKED'?'FAILED':'PENDING',ver.status?safeText(ver.status):'No verification checkpoint'],
    [released?'PASS':rel.status==='BLOCKED'?'FAILED':'GATED',released?'RELEASED checkpoint':safeText(rel.status||'No release checkpoint')]
  ]);
  a.getRange('A16').setValue('Universe classification');
  c.getRange('C12').setValue('Verified classification version');
  d.getRange('A3:C3').setValues([['Last Supabase sync (WIB)',stamp,'Supabase data snapshot']]);
}
function refreshDashboard(force) {
  const p=PropertiesService.getUserProperties(),id=p.getProperty('ICC_SHEET_ID'),token=p.getProperty('ICC_TOKEN'),endpoint=p.getProperty('ICC_ENDPOINT');
  if(!id||!token||!endpoint)return false;
  const lock=LockService.getScriptLock();
  if(!lock.tryLock(1000))return false;
  try {
    const ss=SpreadsheetApp.openById(id),d=ss.getSheetByName('DASHBOARD');
    let sbOk=false,sbDetail='Supabase refresh failed; prior data retained';
    try {
      if(!/^https:\/\/[a-z0-9]+\.supabase\.co\/functions\/v1\/investment-dashboard$/.test(endpoint))
        throw Error('Invalid monitoring endpoint');
      const r=UrlFetchApp.fetch(endpoint,{method:'get',headers:{'x-dashboard-token':token},followRedirects:false,muteHttpExceptions:true});
      if(r.getResponseCode()!==200){sbDetail='Supabase HTTP '+r.getResponseCode()+'; prior data retained';throw Error('HTTP_FAILURE');}
      writeSupabase(ss,JSON.parse(r.getContentText()));
      sbOk=true;sbDetail='Supabase OK';
    }catch(_){ /* no credentials or provider body in logs */ }
    let gh=ghResult(p,force===true);
    if(gh.runs) {
      try {
        writeGithub(ss,gh.runs);
        p.setProperties({ICC_GH_LAST_OK:String(gh.last),ICC_GH_STATUS:'OK',ICC_GH_DETAIL:'GitHub OK'});
        p.deleteProperty('ICC_GH_BACKOFF');
      }catch(_){
        p.setProperties({ICC_GH_STATUS:'FAILED',ICC_GH_DETAIL:'GitHub sheet write failed'});
        gh={ok:false,last:Number(p.getProperty('ICC_GH_LAST_OK')||0),detail:'GitHub sheet write failed'};
      }
    }
    const ghStamp=gh.last?formatWib(gh.last):'Never';
    const ghDetail=gh.ok?'GitHub OK'+(gh.cached?' (cached)':''):gh.detail||'GitHub refresh failed';
    d.getRange('B4:C4').setValues([[sbOk&&gh.ok?'SYNCED':sbOk||gh.ok?'PARTIAL':'STALE',
      sbDetail+' / '+ghDetail+'; GitHub last OK: '+ghStamp]]);
    SpreadsheetApp.flush();
    return sbOk;
  } finally {lock.releaseLock();}
}
