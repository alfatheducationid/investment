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

function onOpen() {
  SpreadsheetApp.getUi().createMenu('Investment Monitor')
    .addItem('Install 5-minute sync', 'setupDashboard')
    .addItem('Refresh now', 'refreshDashboard')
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
  if (!refreshDashboard()) { ui.alert('Initial sync failed. See DASHBOARD sync status. Trigger not installed.'); return; }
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
function refreshDashboard() {
  const p=PropertiesService.getUserProperties(),id=p.getProperty('ICC_SHEET_ID'),token=p.getProperty('ICC_TOKEN'),endpoint=p.getProperty('ICC_ENDPOINT');
  if(!id||!token||!endpoint)return false;
  const lock=LockService.getScriptLock();
  if(!lock.tryLock(1000))return false;
  let ss;
  try {
    ss=SpreadsheetApp.openById(id);
    const d=ss.getSheetByName('DASHBOARD'),a=ss.getSheetByName('AUTOMATION'),c=ss.getSheetByName('COVERAGE'),l=ss.getSheetByName('LOG'),pf=ss.getSheetByName('PORTFOLIO');
    // Fixed HTTPS hosts; do not forward monitoring token across redirects.
    const results=UrlFetchApp.fetchAll([
      {url:endpoint,method:'get',headers:{'x-dashboard-token':token},followRedirects:false,muteHttpExceptions:true},
      {url:ICC_GITHUB,method:'get',headers:{Accept:'application/vnd.github+json','X-GitHub-Api-Version':'2022-11-28'},followRedirects:false,muteHttpExceptions:true}
    ]);
    const sc=results[0].getResponseCode(),gc=results[1].getResponseCode();
    if(sc!==200||gc!==200) {
      d.getRange('B4:C4').setValues([['STALE','Supabase HTTP '+sc+' / GitHub HTTP '+gc+'; last snapshot retained']]);return false;
    }
    const x=JSON.parse(results[0].getContentText()),gh=JSON.parse(results[1].getContentText());
    // Never substitute zero for partially published universe or malformed payload.
    if(!x||x.universe_publish!=='complete'||!x.counts||!x.pilot||!Array.isArray(gh.workflow_runs)) {
      d.getRange('B4:C4').setValues([['STALE','Universe publishing or source response incomplete; last snapshot retained']]);return false;
    }
    const counts=x.counts,eligible=Number(counts.ELIGIBLE||0),excluded=Number(counts.EXCLUDED||0),unresolved=Number(counts.UNRESOLVED||0);
    const all=eligible+excluded+unresolved;
    if(!Number.isFinite(all)||eligible<=0)throw Error('invalid coverage');
    const gates=x.gates||{}, cls=gates['universe-classification']||{}, ver=gates['collection-verification']||{}, rel=gates['collection-release']||{};
    const clsPass=cls.status==='VERIFIED'&&typeof cls.version==='string'&&cls.version.length>0;
    const released=rel.status==='RELEASED';
    const pilotPass=x.pilot_complete===true&&x.pilot.attempted===100&&x.pilot.all_ok===100;
    const stamp=formatWib(x.observed);
    // Source success and persisted data presence are intentionally different.
    c.getRange('B5:B13').setValues([[all],[eligible],[excluded],[unresolved],[Number(x.pilot.attempted||0)],[Number(x.pilot.all_ok||0)],[pilotPass?'PASS':x.pilot_complete?'FAILED':'RUNNING'],[clsPass?safeText(cls.version):'PENDING'],[stamp]]);
    const j=x.collectors||{}, sources=['collect-market','collect-financial','collect-news'], presence=[x.market,x.financial,x.news];
    c.getRange('B16:G18').setValues(sources.map((n,i)=>{
      const z=j[n],r=z&&z.results||{};
      return [eligible,z?Number(z.attempted||0):'',z?Number(r.OK||0):'',Number(presence[i]),z?Number(r.FAILED||0):'',z?Number(z.pending||0):''];
    }));
    c.getRange('E19:E20').setValues([[Number(x.screening)],[Number(x.valuations)]]);
    pf.getRange('B5:B6').setValues([[Number(x.portfolio)],[Number(x.transactions)]]);
    const names=['UNIVERSE','COLLECT MARKET','COLLECT FINANCIAL','COLLECT NEWS','SCREEN','ANALYZE','TEST'];
    const runs=gh.workflow_runs.slice().sort((m,n)=>String(n.created_at).localeCompare(String(m.created_at)));
    const modes=[released?'ACTIVE':'CONDITIONAL',released?'ACTIVE':'GATED',released?'ACTIVE':'GATED',released?'ACTIVE':'GATED','DISABLED','DISABLED','ACTIVE'];
    // This is the approved workflow mode; latest GitHub run may be an old fixture.
    const notes=['Coordinator: '+(released?'released':'gated'),'Production checkpoint tracked in COVERAGE','Production checkpoint tracked in COVERAGE','RSS available history only','Phase 4 not released','Phase 4 not released','Latest execution in LOG'];
    a.getRange('B5:G11').setValues(names.map((n,i)=>{
      const run=runs.find(v=>v.name===n);
      return [modes[i],run?statusOf(run):'NO RECENT RUN',run?safeText(String(run.conclusion||'').toUpperCase()):'',run?safeText(run.updated_at):'',run?safeText(run.html_url):'https://github.com/'+ICC_REPO+'/actions',notes[i]];
    }));
    a.getRange('B15:C19').setValues([
      ['PASS','Current published generation'],
      [clsPass?'PASS':'PENDING',clsPass?safeText(cls.version):'Await verified universe refresh'],
      [pilotPass?'PASS':x.pilot_complete?'FAILED':'RUNNING',x.pilot.all_ok+'/100 all collector stages OK'],
      [ver.status==='PASS'?'PASS':ver.status==='BLOCKED'?'FAILED':'PENDING',ver.status?safeText(ver.status):'No verification checkpoint'],
      [released?'PASS':rel.status==='BLOCKED'?'FAILED':'GATED',released?'RELEASED checkpoint':safeText(rel.status||'No release checkpoint')]
    ]);
    const recent=runs.slice(0,10).map(v=>[String(v.id),safeText(v.name),statusOf(v),safeText(String(v.conclusion||'').toUpperCase()),safeText(v.updated_at),safeText(v.html_url)]);
    while(recent.length<10)recent.push(['','','','','','']);
    l.getRange('A5:F14').setValues(recent);
    d.getRange('B3:C4').setValues([[stamp,'GitHub Actions + Supabase'],['SYNCED','Refresh successful; 5-minute target (best effort)']]);
    SpreadsheetApp.flush();return true;
  } catch (_) {
    // Do not log headers, token, or raw response. Preserve last good timestamp.
    if(ss)ss.getSheetByName('DASHBOARD').getRange('B4:C4').setValues([['STALE','Refresh error; check Apps Script execution and source availability']]);
    return false;
  } finally { lock.releaseLock(); }
}
