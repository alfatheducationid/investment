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
const ICC_VERSION = '2026-12-12.dual-valuation';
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
    const r=runs.find(v=>v.name===n && v.conclusion!=='skipped');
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
  const modes=[released?'ACTIVE':'CONDITIONAL',released?'ACTIVE':'GATED',released?'ACTIVE':'GATED',released?'ACTIVE':'GATED',x.screen_mode?'PROVISIONAL':'PENDING',x.research&&x.research.analyze?'PROVISIONAL':'PENDING','ACTIVE'];
  const notes=['Weekly universe refresh','Independent market collection','Independent financial collection','Independent news collection; RSS coverage only','Provisional ranking; no decision-ready signal','Fundamental and technical assessment; provisional','Offline tests only'];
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
  d.getRange('A3:C3').setValues([['Last Supabase sync (WIB)',stamp,'Supabase data snapshot | '+ICC_VERSION]]);
}

function writeMarketHealth(ss,h) {
  if(!h) return;
  const a=h.audit||{}, f=h.live||{}, hist=a.history||{}, rep=a.repair||{};
  const valid=h.calendar_valid===true, auditCurrent=h.audit_generation_current===true && a.calendar && a.calendar.expected_session===h.expected_session;
  const rows=[
    ['MARKET DATA HEALTH','VALUE','DEFINITION'],
    ['Expected latest session',valid?safeText(h.expected_session):'UNVERIFIED','Independent US equity calendar; completed regular session'],
    ['Latest stored session',safeText(f.latest||'NONE'),'Newest stored market date, not whole-universe freshness'],
    ['Fresh prices',valid?Number(f.fresh):'UNKNOWN','Valid price for expected session'],
    ['Stale prices',valid?Number(f.stale):'UNKNOWN','Stored date older than expected'],
    ['Missing prices',Number(f.missing||0),'No market_data row'],
    ['Invalid / unknown',Number(f.invalid||0)+Number(f.unknown||0),'Invalid latest bar or calendar/date unknown'],
    ['Latest coverage',valid&&f.eligible?Number(f.fresh)/Number(f.eligible):'UNKNOWN','Exact latest / all eligible'],
    ['Historical audit',a.audit_id?(auditCurrent?'CURRENT SESSION':'OLDER SNAPSHOT'):'PENDING',a.observed?formatWib(a.observed):'Archive audit not yet published'],
    ['Historical gap stocks',a.audit_id?Number(a.stocks_with_gaps):'NOT VERIFIED','Internal absent or invalid bars; audit snapshot'],
    ['Internal missing bars',a.audit_id?Number(a.internal_missing_bars):'NOT VERIFIED','Missing sessions inside observed or verified listing window'],
    ['Invalid historical bars',a.audit_id?Number(a.invalid_bars):'NOT VERIFIED','Includes missing adjusted close'],
    ['Leading history unverified',a.audit_id?Number(hist.LEADING_UNVERIFIED||0):'NOT VERIFIED','Earlier trading start not independently verified; some gap stocks may also have unknown start'],
    ['Repair queue pending',a.audit_id?Number(rep.pending||0):'NOT VERIFIED','Remaining candidates not yet attempted this session'],
    ['Historical coverage',a.audit_id&&a.expected_bars?Number(a.available_bars)/Number(a.expected_bars):'NOT VERIFIED','Known / observed listing windows only; not a claim of full 5-year coverage']
  ];
  const d=ss.getSheetByName('DASHBOARD');
  d.getRange('A23:C37').setValues(rows);
  d.getRange('B30').setNumberFormat('0.00%');
  d.getRange('B37').setNumberFormat('0.00%');
  const m=f.monitoring||{},known=valid&&m.eligible===f.eligible;
  const summary=[['PRICE TOLERANCE','COUNT / RATE','DEFINITION'],
    ['Acceptable coverage',known&&f.eligible?(m.latest+m.acceptable)/f.eligible:'UNKNOWN','0–2 completed trading sessions'],
    ['Latest',known?m.latest:'UNKNOWN','0 sessions behind'],
    ['Acceptable',known?m.acceptable:'UNKNOWN','1–2 sessions behind'],
    ['Stale',known?m.stale:'UNKNOWN','3–5 sessions behind'],
    ['Critical',known?m.critical:'UNKNOWN','More than 5 sessions behind'],
    ['Missing',known?m.missing:'UNKNOWN','No price'],
    ['Invalid / unknown',known?m.invalid+m.unknown:'UNKNOWN','Not verified; never counted as healthy']];
  d.getRange('J14:L21').setValues(summary);
  d.getRange('J14:L14').setBackground('#17365d').setFontColor('#ffffff').setFontWeight('bold');
  d.getRange('K15').setNumberFormat('0.00%');
  d.getRange('A23:C23').setBackground('#17365d').setFontColor('#ffffff').setFontWeight('bold');
}
function refreshMarketDetail(ss,p,endpoint,token,h,force) {
  if(!h)return;
  const a=h.audit||{}, version=String(a.audit_id||'pending')+':'+String(h.expected_session||'unknown')+':tolerance-v1';
  let tab=ss.getSheetByName('MARKET HEALTH');
  if(tab && p.getProperty('ICC_MARKET_DETAIL_VERSION')===version && !force)return;
  const r=UrlFetchApp.fetch(endpoint+'?detail=market',{method:'get',headers:{'x-dashboard-token':token},followRedirects:false,muteHttpExceptions:true});
  if(r.getResponseCode()!==200)throw Error('Market detail unavailable');
  const payload=JSON.parse(r.getContentText());
  if(!payload||!Array.isArray(payload.rows)||payload.rows.length!==Number(h.live.eligible))throw Error('Market detail coverage mismatch');
  const header=['Ticker','Exchange','Last price date','Close USD','Freshness','History status','First observed','Expected bars','Valid bars','Internal gaps','Trailing gaps','Invalid bars','Leading verified','Gap dates','Invalid dates'];
  const data=payload.rows.map(row=>row.map((v,i)=>v==null?'':Array.isArray(v)?safeText(v.join(', ')):typeof v==='number'?v:safeText(v)));
  if(!tab){tab=ss.insertSheet('MARKET HEALTH');tab.setFrozenRows(4);tab.setFrozenColumns(2);tab.setHiddenGridlines(true);}
  if(tab.getMaxRows()<data.length+4)tab.insertRowsAfter(tab.getMaxRows(),data.length+4-tab.getMaxRows());
  if(tab.getMaxColumns()<header.length)tab.insertColumnsAfter(tab.getMaxColumns(),header.length-tab.getMaxColumns());
  const previous=tab.getLastRow();
  tab.getRange('A1').setValue('MARKET DATA HEALTH — per ticker');
  tab.getRange('A2').setValue('Snapshot: '+formatWib(payload.observed)+' | Expected session: '+safeText(payload.expected_session||'UNVERIFIED')+' | Audit: '+safeText(payload.audit_id||'PENDING'));
  tab.getRange(4,1,1,header.length).setValues([header]).setBackground('#17365d').setFontColor('#ffffff').setFontWeight('bold');
  if(data.length)tab.getRange(5,1,data.length,header.length).setValues(data);
  if(previous>data.length+4)tab.getRange(data.length+5,1,previous-data.length-4,header.length).clearContent();
  if(data.length)tab.getRange(5,4,data.length,1).setNumberFormat('0.00');
  const filter=tab.getFilter();
  if(filter&&filter.getRange().getNumRows()!==data.length+1)filter.remove();
  if(!tab.getFilter()&&data.length)tab.getRange(4,1,data.length+1,header.length).createFilter();
  tab.setColumnWidths(1,13,115);tab.setColumnWidth(14,260);tab.setColumnWidth(15,260);
  p.setProperty('ICC_MARKET_DETAIL_VERSION',String(payload.audit_id||'pending')+':'+String(payload.expected_session||'unknown')+':tolerance-v1');
}


function writeFinancialHealth(ss,h) {
  if(!h)return;
  const n=Number(h.eligible||0), d=ss.getSheetByName('DASHBOARD');
  const rows=[
    ['FINANCIAL DATA HEALTH','STOCKS','DEFINITION'],
    ['Latest periodic filing',Number(h.latest_periodic||0),'SEC accession & period matched, checked within 24h'],
    ['Not latest (confirmed)',Number(h.stale||0),'Stored report period older than latest SEC periodic report'],
    ['Missing financial data',Number(h.missing||0),'No financial snapshot'],
    ['Freshness unverified',Number(h.unverified||0),'Not checked recently or filing evidence incomplete'],
    ['Latest annual scoring basis',Number(h.annual_latest||0),'Annual metric basis matches SEC annual report'],
    ['Stale annual scoring basis',Number(h.annual_stale||0),'Annual metrics use older report'],
    ['Annual basis unverified',Number(h.annual_unverified||0),'Annual report comparison unavailable'],
    ['Required metrics complete',Number(h.metrics_complete||0),'All current profile factors populated; not full financial statement coverage'],
    ['Required metrics missing',Number(h.metrics_incomplete||0),'At least one profile factor missing'],
    ['Metric coverage unverified',Number(h.metrics_unverified||0),'No current metric audit'],
    ['Latest + complete annual',Number(h.annual_latest_and_complete||0),'Current periodic & annual report, complete profile metrics; foreign interim excluded'],
    ['Foreign interim unverified',Number(h.foreign_interim_unverified||0),'20-F/40-F issuer; 6-K contents not independently audited'],
    ['Expanded facts collected',Number(h.expanded||0),'Current collector schema; not freshness proof'],
    ['Pending financial queue',Number(h.pending||0),'Remaining collection candidates']
  ];
  d.getRange('E23:G37').setValues(rows);
  d.getRange('F24:F37').setNumberFormat('#,##0');
  d.getRange('E23:G23').setBackground('#17365d').setFontColor('#ffffff').setFontWeight('bold');
  const c=h.collection_progress||{}, ready=c.engine==='financial-two-phase-v1';
  const count=k=>ready&&typeof c[k]==='number'?c[k]:'NOT AVAILABLE';
  const progress=[
    ['FINANCIAL COLLECTION PROGRESS','VALUE','DEFINITION'],
    ['Current phase',ready?safeText(c.phase||'UNKNOWN'):'NOT AVAILABLE','Cycle: '+safeText(c.cycle||'unknown')+' | Snapshot: '+formatWib(h.observed)],
    ['Filing check completed',count('checked'),'Successful filing checks this cycle'],
    ['Filing check pending',count('check_pending'),'Remaining filing-check queue'],
    ['Filing check failed',count('check_failed'),'Failed checks; retryable failures may also be pending'],
    ['Selective refresh completed',count('refreshed'),'Successful companyfacts refreshes this cycle'],
    ['Selective refresh pending',count('refresh_pending'),'Needs source refresh; queue may grow during phase 1'],
    ['Selective refresh failed',count('refresh_failed'),'Failed refreshes; retryable failures may also be pending'],
    ['Total unique pending',Number(h.pending||0),'Unique securities pending either phase']
  ];
  d.getRange('E39:G47').setValues(progress);
  d.getRange('F41:F47').setNumberFormat('#,##0');
  d.getRange('E39:G39').setBackground('#17365d').setFontColor('#ffffff').setFontWeight('bold');
  d.getRange('E40:G47').setWrap(true);
}
function refreshFinancialDetail(ss,p,endpoint,token,h,force) {
  if(!h)return;
  const last=Number(p.getProperty('ICC_FINANCIAL_DETAIL_SYNC')||0);
  if(!force && Date.now()-last<15*60*1000 && ss.getSheetByName('FINANCIAL HEALTH'))return;
  const r=UrlFetchApp.fetch(endpoint+'?detail=financial',{method:'get',headers:{'x-dashboard-token':token},followRedirects:false,muteHttpExceptions:true});
  if(r.getResponseCode()!==200)throw Error('Financial detail unavailable');
  const payload=JSON.parse(r.getContentText());
  if(!payload||!Array.isArray(payload.rows)||payload.rows.length!==Number(h.eligible))throw Error('Financial detail coverage mismatch');
  let tab=ss.getSheetByName('FINANCIAL HEALTH');
  if(!tab){tab=ss.insertSheet('FINANCIAL HEALTH');tab.setFrozenRows(4);tab.setFrozenColumns(2);tab.setHiddenGridlines(true);}
  const header=['Ticker','Exchange','Stored period','Latest SEC period','Form','Filing date','SEC check timestamp','Filing freshness','Annual scoring basis','Latest annual period','Annual freshness','Metric coverage','Missing profile factors','Foreign interim unverified','Expanded facts'];
  const data=payload.rows.map(row=>row.map(v=>v==null?'':Array.isArray(v)?safeText(v.join(', ')):typeof v==='boolean'||typeof v==='number'?v:safeText(v)));
  if(tab.getMaxRows()<data.length+4)tab.insertRowsAfter(tab.getMaxRows(),data.length+4-tab.getMaxRows());
  if(tab.getMaxColumns()<header.length)tab.insertColumnsAfter(tab.getMaxColumns(),header.length-tab.getMaxColumns());
  const previous=tab.getLastRow();
  tab.getRange('A1').setValue('FINANCIAL DATA HEALTH — per ticker');
  tab.getRange('A2').setValue('Snapshot: '+formatWib(payload.observed)+' | SEC check valid for 24 hours');
  tab.getRange(4,1,1,header.length).setValues([header]).setBackground('#17365d').setFontColor('#ffffff').setFontWeight('bold');
  if(data.length)tab.getRange(5,1,data.length,header.length).setValues(data);
  if(previous>data.length+4)tab.getRange(data.length+5,1,previous-data.length-4,header.length).clearContent();
  const filter=tab.getFilter();
  if(filter&&filter.getRange().getNumRows()!==data.length+1)filter.remove();
  if(!tab.getFilter()&&data.length)tab.getRange(4,1,data.length+1,header.length).createFilter();
  tab.setColumnWidths(1,15,135);tab.setColumnWidth(13,300);
  p.setProperty('ICC_FINANCIAL_DETAIL_SYNC',String(Date.now()));
}


function writeResearchHealth(ss,x) {
  const d=ss.getSheetByName('DASHBOARD'),c=ss.getSheetByName('COVERAGE');
  const r=x.research||{},s=r.screen||{},a=r.analyze||{},sp=r.screen_pointer||{},vp=r.valuation_pointer||{};
  const eligible=Number(x.counts.ELIGIBLE||0);
  const sv=!!sp.cycle&&sp.cycle===s.cycle&&Number(sp.count)===Number(s.attempted);
  const av=!!vp.cycle&&vp.cycle===a.cycle&&Number(vp.count)===Number(a.attempted);
  const split=av&&a.scope_version==='independent-valuation-v1';
  const expected=x.market_health&&x.market_health.expected_session;
  const val=(ok,n)=>ok&&typeof n==='number'?n:'NOT AVAILABLE';
  const delta=(ok,total,success)=>ok&&Number.isFinite(total)&&Number.isFinite(success)?Math.max(0,total-success):'NOT AVAILABLE';
  const pct=(ok,n,total)=>ok&&typeof n==='number'&&total>0?n/total:'NOT AVAILABLE';
  const screening=[
    ['SCREENING — LATEST PUBLISHED','VALUE','DEFINITION'],
    ['Published cycle',safeText(sp.cycle||'NONE'),sv?'Checkpoint matches published count':'Checkpoint not confirmed'],
    ['Expected market session',safeText(expected||'UNKNOWN'),'Latest completed session'],
    ['Screen market session',safeText(s.market_session||'UNKNOWN'),s.market_session===expected&&expected?'CURRENT':'OLDER / UNKNOWN'],
    ['Target eligible stocks',eligible,'Current universe'],
    ['Assessed',val(sv,s.attempted),'Latest snapshot only'],
    ['Valid fundamental score',val(sv,s.valid_fundamental),'Independent scoring availability'],
    ['Valid technical score',val(sv,s.valid_technical),'Independent scoring availability'],
    ['Composite ranked',val(sv,s.ranked),'Not a valuation eligibility gate'],
    ['Unranked',delta(sv,s.attempted,s.ranked),'Assessed but no composite rank'],
    ['Decision ready',s.decision_ready===true?'YES':'NO','Provisional scores are not approved trades']
  ];
  const valuation=[
    ['VALUATION — LATEST PUBLISHED','VALUE','DEFINITION'],
    ['Published cycle',safeText(vp.cycle||'NONE'),av?'Checkpoint matches published count':'Checkpoint not confirmed'],
    ['Assessment scope',split?'INDEPENDENT':'LEGACY / NOT PUBLISHED',split?'Both lanes, full eligible scope':'Prior ranked-only snapshot or no result'],
    ['Expected market session',safeText(expected||'UNKNOWN'),'Latest completed session'],
    ['Valuation market session',safeText(a.expected_session||'UNKNOWN'),a.expected_session===expected&&expected?'CURRENT':'OLDER / UNKNOWN'],
    ['Current eligible universe',eligible,'Target each lane, plus any extra holdings/watchlist'],
    ['Fundamental assessed',val(av,split?a.fundamental_attempted:a.attempted),'Latest published snapshot; legacy count if applicable'],
    ['Fundamental valued',val(av,a.valued),'Positive provisional intrinsic value'],
    ['Fundamental unresolved',delta(av,split?a.fundamental_attempted:a.attempted,a.valued),'Within assessed cohort'],
    ['Fundamental success rate',pct(av,a.valued,split?a.fundamental_attempted:a.attempted),'Valued / assessed; not % universe'],
    ['Technical assessed',val(split,a.technical_attempted),'Independent lane; no legacy estimate'],
    ['Technical levels produced',val(split,a.technical_valued),'Provisional support/resistance and R/R'],
    ['Technical unresolved',delta(split,a.technical_attempted,a.technical_valued),'Within assessed cohort'],
    ['Technical success rate',pct(split,a.technical_valued,a.technical_attempted),'Levels produced / assessed'],
    ['Technical stale price',split?Number((a.technical_statuses||{}).STALE_PRICE||0):'NOT AVAILABLE','At time of published run'],
    ['Expected return available',val(av,a.expected_return_available),'Evidence-based scenario return only'],
    ['Decision ready',a.decision_ready===true?'YES':'NO','Not approved investment decisions']
  ];
  d.getRange('A49:C59').setValues(screening);
  d.getRange('E49:G65').setValues(valuation);
  for(const range of ['A49:C49','E49:G49'])d.getRange(range).setBackground('#17365d').setFontColor('#ffffff').setFontWeight('bold');
  d.getRange('A50:C59').setWrap(true);d.getRange('E50:G65').setWrap(true);
  d.getRange('F58').setNumberFormat('0.00%');d.getRange('F62').setNumberFormat('0.00%');
  d.getRange('E10:G11').setValues([
    ['SCREEN',sv?'PROVISIONAL':'PENDING',sv?s.ranked+' ranked | '+s.cycle:'No confirmed snapshot'],
    ['ANALYZE',av?'PROVISIONAL':'PENDING',av?a.valued+' fundamental | '+(split?a.technical_valued+' technical':'technical pending'):'No confirmed snapshot']
  ]);
  c.getRange('B19:G20').setValues([
    [eligible,val(sv,s.attempted),val(sv,s.ranked),sv?Number(sp.count):'',delta(sv,s.attempted,s.ranked),''],
    [eligible,val(av,a.attempted),val(av,a.valued),av?Number(vp.count):'',delta(av,a.attempted,a.valued),'']
  ]);
  c.getRange('A19:A20').setValues([['Screening (latest cycle)'],['Fundamental valuation (latest cycle)']]);
}
function dashboardGet(url,token) {
  let r;
  for(let i=0;i<3;i++){
    r=UrlFetchApp.fetch(url,{method:'get',headers:{'x-dashboard-token':token},followRedirects:false,muteHttpExceptions:true});
    if(![408,502,503,504].includes(r.getResponseCode())||i===2)return r;
    Utilities.sleep(i===0?1000:3000);
  }
  return r;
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
      const r=dashboardGet(endpoint,token);
      if(r.getResponseCode()!==200){sbDetail='Supabase HTTP '+r.getResponseCode()+'; prior data retained';throw Error('HTTP_FAILURE');}
      const x=JSON.parse(r.getContentText());
      writeSupabase(ss,x);
      writeMarketHealth(ss,x.market_health);
      writeFinancialHealth(ss,x.financial_health);
      writeResearchHealth(ss,x);
      sbOk=true;sbDetail='Supabase OK';
      try{refreshMarketDetail(ss,p,endpoint,token,x.market_health,force===true);}catch(_){sbDetail+='; market detail update failed (prior snapshot retained)';}
      try{refreshFinancialDetail(ss,p,endpoint,token,x.financial_health,force===true);}catch(_){sbDetail+='; financial detail update failed (prior snapshot retained)';}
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
