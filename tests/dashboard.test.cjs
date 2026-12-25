const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const source = fs.readFileSync(path.join(__dirname, '../api/static/sentinel/app.js'), 'utf8');
function app() {
  const timers = [], events = {};
  const context = { localStorage: {getItem: () => null}, document: {hidden:false,addEventListener:(name,fn)=>events[name]=fn},
    window: {addEventListener:()=>{},scrollTo:()=>{}}, setInterval:(fn,ms)=>timers.push({fn,ms}), setTimeout, clearTimeout, console };
  vm.createContext(context); vm.runInContext(source,context);
  const a=context.sentinel(); a.token='qa'; a.calls=[];
  a.sites=[{id:1,name:'Example',enabled:true}];
  a.payloads={'/api/sites':a.sites,'/api/dashboard/problems':[], '/api/security/summary':{critical:0,exploited:0},
    '/api/security/matches':{items:[]},'/api/history?days=7&limit=200':[], '/api/history/summary?days=7':{days:[]}};
  a.api=async url=>{a.calls.push(url);return {ok:url in a.payloads,json:async()=>a.payloads[url]}};
  return {a,timers,events,context};
}
test('entering dashboard fetches current problems and security without visiting security first',async()=>{
  const {a}=app();a.route.page='sites';a.problems=[{site_id:1,kind:'offline',text:'old'}];
  a.route.page='dashboard';a.payloads['/api/dashboard/problems']=[{site_id:1,kind:'dns',text:'temporary'}];
  a.payloads['/api/security/summary']={critical:1,exploited:0};
  await a._onRoute();
  assert(a.calls.includes('/api/dashboard/problems'));assert(a.calls.includes('/api/security/summary'));
  assert.equal(a.attention.length,2);assert.equal(a.attention[0].link,'security');
  assert.equal(a.attention[1].kind,'warn');assert.equal(a.dashError,false);
});
test('a completed check clears resolved warnings on silent dashboard refresh',async()=>{
  const {a}=app();a.problems=[{site_id:1,kind:'failed',text:'old failure'}];a.meta.version='2.28.13';
  await a.load(true);assert.equal(a.attention.length,0);assert(a.dashProblemsLoaded&&a.dashSecurityLoaded);
});
test('a failed first alert request is not treated as a successfully empty dashboard',async()=>{
  const {a}=app();delete a.payloads['/api/dashboard/problems'];await a.loadDashboard();
  assert.equal(a.dashError,true);assert.equal(a.dashProblemsLoaded,false);assert.equal(a.dashBusy,false);
  a.payloads['/api/dashboard/problems']=[];await a.loadDashboard();
  assert.equal(a.dashError,false);assert.equal(a.dashProblemsLoaded,true);
});
test('failed refresh preserves known alerts and a later successful read replaces them',async()=>{
  const {a}=app();a.payloads['/api/dashboard/problems']=[{site_id:1,kind:'domain',text:'expired'}];await a.loadDashboard();
  a.api=async()=>{throw Error('network')};await a.loadDashboard();assert.equal(a.dashError,true);assert.equal(a.attention.length,1);
});
test('critical security warnings stay visible with more than twelve site warnings',()=>{
  const {a}=app();a.sec.summary={critical:2,exploited:1};a.problems=Array.from({length:20},()=>({site_id:1,kind:'php',text:'old PHP'}));
  assert.equal(a.attention.length,12);assert.equal(a.attention[0].link,'security');assert.equal(a.attentionRemaining,9);
  assert.equal(a.attention[1].kind,'info');
});
test('disabled/deleted sites are excluded from dashboard warnings',()=>{
  const {a}=app();a.sites.push({id:2,name:'Disabled',enabled:false});
  a.problems=[1,2,3].map(site_id=>({site_id,kind:'dns',text:'DNS'}));assert.equal(a.attention.length,1);
});
test('a visible dashboard/security refreshes every minute and hidden tabs pause',async()=>{
  const {a,timers,events,context}=app();
  for(const name of ['initTips','initSidebarResize','loadBrand','_readHash','refreshImageToken','loadMeta','load']) a[name]=async()=>{};
  let refreshed=0;a.refreshActiveView=async()=>refreshed++;a.watchChanges=async()=>{};
  await a.init();const tick=timers.find(t=>t.ms===60000);assert(tick);
  tick.fn();await Promise.resolve();assert.equal(refreshed,1);
  context.document.hidden=true;tick.fn();assert.equal(refreshed,1);
  context.document.hidden=false;events.visibilitychange();await Promise.resolve();assert.equal(refreshed,2);
});
test('pending timeout is visible as a warning and is not counted offline',()=>{
  const {a}=app();a.sites[0].status='check_pending';a.sites[0].error='ConnectTimeout';
  a.problems=[{site_id:1,kind:'check',text:'ConnectTimeout'}];
  assert.equal(a.isOff(a.sites[0]),false);assert.equal(a.statusTone(a.sites[0]),'warn');
  assert.equal(a.totStats.off,0);assert.equal(a.totStats.checking,1);assert.equal(a.attention[0].kind,'warn');
});
test('repeated check-all click starts one batch, on the server (2.62.0)',async()=>{
  const {a}=app();a.actLoop=()=>{};
  let grant;const gate=new Promise(r=>grant=r);const calls=[];
  a.say=()=>{};a.load=async()=>{};a.api=async url=>{calls.push(url);if(calls.length===1)await gate;return {ok:true,json:async()=>({job:'abc123abc123',total:2})}};
  const first=a.checkAll();assert.equal(a.checkAllBusy,true);await a.checkAll();grant();await first;
  assert.deepEqual(calls,['/api/sites/bulk/check-all']);assert.equal(a.checkAllBusy,false);   // i siti li controlla il worker, non il browser
  a.acts.list=[{job:'abc123abc123',op:'check',finished:false,done:0,total:2}];await a.checkAll();
  assert.equal(calls.length,1);                                                            // gia' in corso: niente secondo giro
});
test('saving preferences retains update brakes and omits removed resource settings',async()=>{
 const {a}=app();a.prefsLoaded=true;a.prefs.server_limited=['203.0.113.1'];let sent;
 assert.equal(a.prefs.status_check_attempts,3);assert.equal(a.prefs.status_check_retry_seconds,15);
 a.prefs.status_check_attempts=2;a.prefs.status_check_retry_seconds=7;
 a.api=async(url,opts)=>{sent=JSON.parse(opts.body);return {ok:true,json:async()=>sent}};
 await a.savePrefs();assert.deepEqual(sent.server_limited,['203.0.113.1']);
 assert.equal(sent.status_check_attempts,2);assert.equal(sent.status_check_retry_seconds,7);
 for(const key of ['server_metrics_enabled','server_metrics_minutes'])assert(!(key in sent));
 assert('server_split' in sent); // 2.30.0: Gestione server divide le macchine dietro uno stesso IP
});
test('#/servers opens the lightweight Servers page (no server status, no sampling)',()=>{
 const {a,context}=app();context.location={hash:'#/servers'};a._readHash();assert.equal(a.route.page,'servers');
 // la vecchia pagina Stato server con CPU/RAM resta rimossa: niente funzioni di campionamento
 assert.equal(a.loadServerStatus,undefined);
 assert.equal(typeof a.loadServersPage,'function');
 // la pagina vive solo di dati gia' noti: l'elenco server e (2.42.0) gli accessi salvati, niente campionamenti
 assert.deepEqual(Object.keys(a.srvpg),['list','q','open','editing','busy','cred']);
});
test('offline log reads history without launching checks and preserves data on failure',async()=>{
 const {a}=app();a.route.page='stats';a.statsTab='offline';
 const data={items:[],total:0,sites:[],servers:[],limit:50};
 a.payloads['/api/availability?days=30&offset=0']=data;
 await a.refreshActiveView();assert.equal(a.outages.data,data);assert.equal(a.outages.error,false);
 assert.deepEqual(a.calls,['/api/availability?days=30&offset=0']);
 delete a.payloads['/api/availability?days=30&offset=0'];await a.loadOutages();
 assert.equal(a.outages.error,true);assert.equal(a.outages.data,data);
});
test('offline log ignores old responses when filters change during a refresh',async()=>{
 const {a}=app();let release;const gate=new Promise(r=>release=r);let calls=0;
 a.api=async()=>{if(++calls===1){await gate;return {ok:true,json:async()=>({items:[{id:1}]})}}return {ok:true,json:async()=>({items:[{id:2}]})}};
 const first=a.loadOutages();await a.outageFilter(2,'host:example.test');release();await first;
 assert.equal(a.outages.data.items[0].id,2);assert.equal(a.outages.site,'2');assert.equal(a.outages.offset,0);
});
test('offline times use Rome daylight saving even when browser timezone differs',()=>{
 const {a}=app();
 assert.match(a.outageDate('2026-07-01T22:30:00Z'),/02\/07\/2026.*00:30:00.*\+2/);
 assert.match(a.outageDate('2026-12-01T22:30:00Z'),/01\/12\/2026.*23:30:00.*\+1/);
 assert.equal(a.outageUtc('2026-07-01T22:30:00Z'),'2026-07-01 22:30:00 UTC');
 assert.equal(a.outageUtc('2026-07-01T22:30:00.123Z'),'2026-07-01 22:30:00 UTC');
 assert.equal(a.outageDuration({ended_at:'2026-01-01T01:00:00Z',duration_seconds:3661}),'1 h 1 min 1 s');
});
test('the Extensions tab counts only the table rows, not the core update',()=>{
  const {a}=app();
  const d={core_update:true,updates_count:1,extensions:[{slug:'td-forms',update_available:false},{slug:'yootheme',update_available:false}]};
  assert.equal(a.extUpdates(d),0);                       // core 7.1.3 -> 7.1.4: sta in Panoramica
  d.extensions.push({slug:'two-factor',update_available:true});
  assert.equal(a.extUpdates(d),1);assert.equal(a.extUpdates({}),0);
});
test('"← siti" goes back to the folder the site was opened from',()=>{
  const {a,context}=app();const at=h=>{context.location={hash:h};a._readHash();};
  at('#/folder/1.Clienti%20interni%20-%20WP');at('#/site/85');
  assert.equal(a.backTo,'folder/1.Clienti%20interni%20-%20WP');
  at('#/site/85/ext');at('#/site/85/history');                // cambiare scheda non lo cambia
  assert.equal(a.backTo,'folder/1.Clienti%20interni%20-%20WP');
  at('#/sites');at('#/site/85');assert.equal(a.backTo,'sites');  // dalla lista di tutti i siti
  at('#/folder/__none');at('#/site/3');assert.equal(a.backTo,'folder/__none');
  at('#/');at('#/site/85');assert.equal(a.backTo,'sites');       // dalla dashboard: tutti i siti
});
test('mass install: plugins activated by default, themes not, Joomla back to activate on',()=>{
  const {a}=app();
  assert.equal(a.inst.activate,true);
  a.instSetKind('theme');assert.equal(a.inst.activate,false);   // attivare un tema cambia il tema dei siti
  a.instSetKind('plugin');assert.equal(a.inst.activate,true);
  a.instSetKind('theme');a.instSetCms('joomla');
  assert.equal(a.inst.kind,'plugin');assert.equal(a.inst.activate,true);
});
test('fleet extensions: split by CMS, filters, behind the fleet, version prefix and reset',async()=>{
  const {a}=app();
  a.payloads['/api/plugins/fleet']={rows:[
    {site_id:1,site:'Uno',cms:'wp',type:'plugin',slug:'elementor-pro',name:'Elementor Pro',current:'4.4.1',new:'',update:false,locked:false,failed:false,top:'4.4.2',behind:true},
    {site_id:2,site:'Due',cms:'wp',type:'plugin',slug:'elementor-pro',name:'Elementor Pro',current:'4.4.2',new:'',update:false,locked:false,failed:false,top:'4.4.2',behind:false},
    {site_id:2,site:'Due',cms:'wp',type:'plugin',slug:'wordpress-seo',name:'Yoast SEO',current:'28.6',new:'28.7',update:true,locked:false,failed:true,top:'28.6',behind:false},
    {site_id:3,site:'Tre',cms:'joomla',type:'component',slug:'com_x',name:'X',current:'1.0',new:'1.1',update:true,locked:true,failed:false,top:'1.0',behind:false}]};
  a.route.page='extensions';await a._onRoute();
  assert.equal(a.fx.cms,'wp');assert.equal(a.fxRows.length,3);assert.equal(a.fxRows[0].name,'Elementor Pro');assert.equal(a.fxRows[0].site,'Due');
  assert.equal(a.fxCount('update'),1);assert.equal(a.fxCount('behind'),1);assert.equal(a.fxCount('failed'),1);
  assert.equal(a.fxCmsCount('wp'),3);assert.equal(a.fxCmsCount('joomla'),1);
  a.fx.state='behind';assert.equal(a.fxRows.map(r=>r.site).join(),'Uno');
  a.fx.state='current';assert.equal(a.fxRows.map(r=>r.site).join(),'Due');
  a.fx.state='';a.fx.ver='4.4';assert.equal(a.fxRows.length,2);
  a.fx.ver='';a.fxCms('joomla');assert.equal(a.fxRows.length,1);assert.equal(a.fxCount('update'),0);   // il bloccato non conta
  a.tSort('fx','site');assert(a.fxDirty);a.fxReset();assert(!a.fxDirty);assert.equal(a.fx.cms,'joomla');assert.equal(a.fxRows.length,1);
  a.fxCms('wp');assert.equal(a.fxRows.length,3);
});
test('site history filter and copied details without secrets',()=>{
  const {a}=app();a.meta.version='2.56.0';
  a.detail={id:1,name:'Example',url:'https://example.test',cms:'wp',core_current:'7.1.5',php_version:'8.3.1',connector_version:'2.42.0',token:'SEGRETO'};
  a.siteHistory=[{id:1,site_id:1,name:'Code Snippets',type:'plugin',slug:'code-snippets',from:'4.1.0',to:'',ok:false,retry:false,error:'HTTP 405',at:'2026-11-26T05:43:17Z'},
                 {id:2,site_id:1,name:'WordPress',type:'core',slug:'wordpress',from:'7.1.4',to:'7.1.5',ok:true,error:'',at:'2026-11-25T10:00:00Z'}];
  a.siteHistType='failed';assert.equal(a.siteHistoryRows.map(h=>h.id).join(),'1');
  a.siteHistType='core';assert.equal(a.siteHistoryRows.map(h=>h.id).join(),'2');
  assert.equal(a.histCount('plugin'),1);
  const t=a.histDetails(a.siteHistory[0]);
  assert.match(t,/Sito: Example \(https:\/\/example.test\)/);assert.match(t,/connettore 2\.42\.0/);
  assert.match(t,/Code Snippets \(plugin, code-snippets\) 4\.1\.0 → \?/);assert.match(t,/Messaggio: HTTP 405/);
  assert(!t.includes('SEGRETO'));
});
test('core files badge',()=>{
  const {a}=app();
  assert.equal(a.integBadge({cms:'wp',core_integrity:''}).text,'connettore da aggiornare (2.42)');
  assert.equal(a.integBadge({cms:'joomla',core_integrity:''}).text,'solo WordPress');
  assert.equal(a.integBadge({cms:'wp',core_integrity:'ok'}).cls,'ok');
  const m=a.integBadge({cms:'wp',core_integrity:'modified',core_integrity_info:JSON.stringify({modified:['a'],extra:['b','c'],n_modified:1,n_extra:2})});
  assert.equal(m.cls,'err');assert.equal(m.text,'1 modificato · 2 in più');
  assert.equal(a.problemSev('core_files'),'err');
});
test('fleet extensions open on the CMS that exists',async()=>{
  const {a}=app();a.payloads['/api/plugins/fleet']={rows:[{site_id:3,site:'Tre',cms:'joomla',type:'plugin',slug:'x',name:'X',current:'1',new:'',update:false,locked:false,failed:false,top:'1',behind:false}]};
  a.route.page='extensions';await a._onRoute();assert.equal(a.fx.cms,'joomla');assert.equal(a.fxRows.length,1);
});
test('bring up to the fleet highest: candidates and run',async()=>{
  const {a}=app();
  const row=(o)=>Object.assign({cms:'wp',type:'plugin',new:'',update:false,locked:false,failed:false,behind:true,top_site_id:9,top_site:'Visit'},o);
  a.fx.rows=[row({site_id:1,site:'Clinica',slug:'gp-premium',name:'GP Premium',current:'1.12.3',top:'2.1.2'}),
             row({site_id:2,site:'Fausti',slug:'gp-premium',name:'GP Premium',current:'2.0.3',top:'2.1.2'}),
             row({site_id:3,site:'Altro',slug:'gp-premium',name:'GP Premium',current:'2.0.0',top:'2.1.2',locked:true}),
             row({site_id:1,site:'Clinica',slug:'wordpress-seo',name:'Yoast SEO',current:'28.6',top:'28.7',update:true,new:'28.7'}),
             row({site_id:4,site:'J',cms:'joomla',slug:'x',name:'X',current:'1',top:'2'})];
  const c=a.fxAlignCandidates;assert.equal(c.length,1);assert.equal(c[0].slug,'gp-premium');assert.equal(c[0].sites.length,2);
  a.actLoop=()=>{};a.payloads['/api/plugins/align']={job:'abc123abc123',total:1};
  a.payloads['/api/activities/abc123abc123']={finished:true,results:[{type:'plugin',slug:'gp-premium',state:'done',ok:true,message:'2.1.2 preso da Visit · avviato su 2 siti'}]};
  a.fxAlignOpen();await a.fxAlignRun();
  assert(a.calls.includes('/api/plugins/align'));assert(!a.calls.includes('/api/packages/harvest'));   // lo zip lo prende il worker
  assert.equal(a.fxAl.items[0].state,'ok');assert.match(a.fxAl.items[0].msg,/2\.1\.2 preso da Visit · avviato su 2 siti/);
});
test('no-license mark applies to the product on every site and leaves the to-update count',async()=>{
  const {a}=app();
  const row=(o)=>Object.assign({cms:'wp',type:'plugin',slug:'gp-premium',name:'GP Premium',current:'2.1.2',new:'2.5.6',update:true,locked:false,failed:true,manual:true,nolicense:false,behind:false,top:'2.1.2'},o);
  a.fx.rows=[row({site_id:1,site:'Fausti'}),row({site_id:2,site:'Pubblicita'}),row({site_id:3,site:'Altro',slug:'yoast',name:'Yoast',manual:false,failed:false})];
  assert.equal(a.fxCount('update'),3);assert.equal(a.fxCount('manual'),2);
  a.payloads['/api/plugins/nolicense']=['wp:plugin:gp-premium'];
  await a.fxNoLic(a.fx.rows[0],true);
  assert(a.fx.rows[0].nolicense&&a.fx.rows[1].nolicense&&!a.fx.rows[2].nolicense);
  assert.equal(a.toast||'','');                                   // salvato: nessun messaggio d'errore
  assert.equal(a.fxCount('update'),1);assert.equal(a.fxCount('manual'),0);assert.equal(a.fxCount('nolicense'),2);
  a.fx.state='nolicense';assert.equal(a.fxRows.length,2);
  await a.fxNoLic(a.fx.rows[1],false);assert(!a.fx.rows[0].nolicense);
});
