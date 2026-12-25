// Estensioni → "Porta all'ultima del parco": WordPress come prima, Joomla dalla 2.60.0.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const source = fs.readFileSync(path.join(__dirname, '../api/static/sentinel/app.js'), 'utf8');
function app() {
  const context = { localStorage: { getItem: () => null }, document: { hidden: false, addEventListener: () => {} },
    window: { addEventListener: () => {}, scrollTo: () => {} }, setInterval: () => {}, setTimeout, clearTimeout, console, confirm: () => true };
  vm.createContext(context); vm.runInContext(source, context);
  const a = context.sentinel(); a.token = 'qa';
  return a;
}
const row = (o) => ({ site_id: 1, site: 'Sito', cms: 'joomla', type: 'component', slug: 'com_tdseo', name: 'com_tdseo', current: '1.2.18',
  update: false, locked: false, nolicense: false, behind: true, top: '1.2.19', top_site_id: 9, top_site: 'Sito avanti', ...o });

test('Joomla: le estensioni rimaste indietro senza aggiornamento proposto sono candidate', () => {
  const a = app();
  a.fx.rows = [
    row({}), row({ site_id: 2, site: 'Altro' }),
    row({ type: 'package', slug: 'pkg_tdseo', name: 'TD SEO' }),
    row({ type: 'plugin', slug: 'tdconsentfab', name: 'TD Consent FAB', update: true, nolicense: true }),   // senza licenza: si'
    row({ type: 'plugin', slug: 'aggiornabile', name: 'Aggiornabile', update: true }),                      // lo aggiorna Joomla: no
    row({ type: 'module', slug: 'mod_bloccato', name: 'Bloccato', locked: true }),                           // bloccato: no
    row({ cms: 'wp', type: 'plugin', slug: 'elementor-pro', name: 'Elementor Pro' }),
    row({ cms: 'wp', type: 'language', slug: 'wp-translations', name: 'Traduzioni' }),                      // WordPress: solo plugin e temi
  ];
  a.fx.cms = 'joomla';
  assert.equal(a.fxAlignCandidates.map(c => c.slug).sort().join(' '), 'com_tdseo pkg_tdseo tdconsentfab');
  assert.equal(a.fxAlignCandidates.find(c => c.slug === 'com_tdseo').sites.length, 2);
  a.fx.cms = 'wp';
  assert.equal(a.fxAlignCandidates.map(c => c.slug).join(' '), 'elementor-pro');
});

test("Porta all'ultima del parco: lo lancia sul server e ne segue l'avanzamento (2.62.0)", async () => {
  const a = app();
  a.actLoop = () => {};
  a.fx.cms = 'joomla';
  a.fx.rows = [row({}), row({ type: 'package', slug: 'pkg_tdseo', name: 'TD SEO' }), row({ type: 'plugin', slug: 'solo', name: 'Solo' })];
  const calls = [];
  a.api = async (url, opt) => {
    calls.push(url);
    if (url === '/api/plugins/align') {
      const b = JSON.parse(opt.body);
      assert.equal(b.cms, 'joomla');
      assert.equal(b.items.map(i => i.type + ':' + i.slug + ':' + i.top_site_id).join(' '), 'component:com_tdseo:9 plugin:solo:9');   // solo gli spuntati
      return { ok: true, json: async () => ({ job: 'abc123abc123', total: 2 }) };
    }
    return { ok: true, status: 200, json: async () => ({ finished: true, results: [
      { type: 'component', slug: 'com_tdseo', state: 'done', ok: true, message: '1.2.19 preso da Sito avanti · avviato su 6 siti' },
      { type: 'plugin', slug: 'solo', state: 'done', ok: false, error: 'aggiorna il connettore alla 1.45.0' }] }) };
  };
  a.fxAlignOpen();
  a.fxAl.items.find(i => i.slug === 'pkg_tdseo').sel = false;
  await a.fxAlignRun();
  const by = Object.fromEntries(a.fxAl.items.map(i => [i.slug, i]));
  assert.equal(calls.join(' '), '/api/plugins/align /api/activities/abc123abc123');             // niente zip presi dal browser
  assert.equal(by.com_tdseo.state, 'ok'); assert.match(by.com_tdseo.msg, /avviato su 6 siti/);
  assert.equal(by.solo.state, 'err'); assert.match(by.solo.msg, /1\.45\.0/);
  assert.equal(a.fxAl.done, true); assert.equal(a.fxAl.running, false);
});

test('non all\'ultima del parco: stesso conto in Estensioni, Dashboard, cartelle ed elenco siti', () => {
  const a = app();
  a.fx.cms = 'joomla';
  a.fx.rows = [row({}), row({ site_id: 2 }), row({ slug: 'bloccato', locked: true }), row({ slug: 'senzalicenza', nolicense: true, update: true }),
    row({ slug: 'proposto', update: true }), row({ slug: 'a-posto', behind: false })];
  assert.equal(a.fxCount('behind'), 2);                       // fuori bloccati, senza licenza e quelli che aggiorna il giro
  a.fx.state = 'behind';
  assert.equal(a.fxRows.length, 2);
  a.sites = [{ id: 1, name: 'Uno', enabled: true, tags: 'Clienti', cms: 'joomla' }, { id: 2, name: 'Due', enabled: true, tags: 'Clienti', cms: 'joomla' },
    { id: 3, name: 'Tre', enabled: true, tags: 'Altri', cms: 'wp' }];
  a.behind = { total: 23, sites: { 1: 20, 2: 3 }, products: [{ cms: 'joomla', name: 'com_tdseo', sites: 6 }, { cms: 'joomla', name: 'TD Popup', sites: 2 }], more: 3 };
  assert.equal(a.totStats.behind, 2);                         // siti con qualcosa indietro
  assert.equal(a.behindOf(a.sites[0]), 20); assert.equal(a.behindOf(a.sites[2]), 0);
  const line = a.attentionAll.find(x => x.kind === 'vio');
  assert.equal(line.text, "23 prodotti non all'ultima del parco (com_tdseo su 6 siti, altri 4)");
  a.flt = 'behind';
  let hash = ''; a.go = (p) => { hash = p; };
  line.act();
  assert.equal(hash, 'extensions'); assert.equal(a.fx.state, 'behind'); assert.equal(a.fx.cms, 'joomla');
  a.behind = { total: 0, sites: {}, products: [], more: 0 };
  assert.equal(a.attentionAll.filter(x => x.kind === 'vio').length, 0);
});

test('Joomla: componente, plugin e pacchetto dello stesso pkg_ contano un prodotto solo', () => {
  const a = app();
  a.fx.cms = 'joomla';
  a.fx.rows = [row({ slug: 'com_tdforms', product: 'tdforms' }), row({ type: 'plugin', slug: 'tdforms', product: 'tdforms' }),
    row({ type: 'package', slug: 'pkg_tdforms', product: 'tdforms' }), row({ site_id: 2, slug: 'com_tdforms', product: 'tdforms' }),
    row({ slug: 'com_tdseo', product: 'tdseo' })];
  assert.equal(a.fxCount('behind'), 3);          // TD Forms su due siti + TD SEO, non cinque
  a.fx.state = 'behind';
  assert.equal(a.fxRows.length, 3);              // dalla 2.61.2 anche l'elenco: una riga per prodotto e sito
});

test('Estensioni: una riga per prodotto e sito, col nome del pacchetto (2.61.2)', () => {
  const a = app();
  a.fx.cms = 'joomla'; a.fx.state = 'behind';
  a.fx.rows = [
    row({ slug: 'com_tdforms', name: 'com_tdforms', product: 'tdforms' }),
    row({ type: 'plugin', slug: 'tdforms', name: 'System - TD Forms', product: 'tdforms' }),
    row({ type: 'package', slug: 'pkg_tdforms', name: 'TD Forms', product: 'tdforms', update: true }),   // lo propone Joomla: fuori dal filtro
    row({ site_id: 2, site: 'Altro', slug: 'com_tdforms', name: 'com_tdforms', product: 'tdforms' }),
    row({ site_id: 2, site: 'Altro', type: 'plugin', slug: 'tdforms', name: 'System - TD Forms', product: 'tdforms' }),
    row({ slug: 'com_solo', name: 'com_solo', product: 'component:com_solo' }),
    row({ cms: 'wp', type: 'plugin', slug: 'astra', name: 'Astra', product: 'plugin:astra' }),
  ];
  const rows = a.fxRows;
  assert.equal(rows.map(r => r.site_id + ':' + r.slug).join(' '), '1:com_solo 2:com_tdforms 1:com_tdforms');   // per nome, poi per sito (Altro, Sito)
  assert.equal(rows[1].parts.length, 2);
  assert.equal(rows.map(r => r.name).join('|'), 'com_solo|com_tdforms|TD Forms');   // sito 1: nome del pacchetto anche se la sua riga e' fuori dal filtro
  assert.equal(rows.length, a.fxCount('behind'));           // elenco e numero in alto dicono lo stesso
  a.fx.state = '';
  assert.equal(a.fxFiltered.length, 3);                       // tutte: tdforms sito 1, tdforms sito 2, com_solo
  assert.equal(a.fxFiltered.find(r => r.site_id === 1 && r.product === 'tdforms').name, 'TD Forms');
  assert.equal(a.fxFiltered.find(r => r.site_id === 1 && r.product === 'tdforms').slug, 'pkg_tdforms');   // la riga da aggiornare
  assert.equal(a.fxCmsCount('joomla'), 3);
  a.fx.q = 'td forms';
  assert.equal(a.fxFiltered.length, 2);                       // TD Forms sui due siti, com_solo no
  assert.equal(a.fxFiltered.find(r => r.site_id === 1).parts.length, 3);   // anche com_tdforms, trovato dal nome del pacchetto
  a.fx.q = ''; a.fx.cms = 'wp';
  assert.equal(a.fxFiltered.length, 1); assert.equal(a.fxFiltered[0].parts, undefined);
});

test('Rimozione in blocco: la fa il server, il pannello ne segue l\'avanzamento (2.62.0)', async () => {
  const a = app();
  a.actLoop = () => {}; a.say = () => {}; a.load = async () => {};
  a.sites = [{ id: 1, name: 'Uno', cms: 'joomla', enabled: true }, { id: 2, name: 'Due', cms: 'joomla', enabled: true }];
  a.inst.cms = 'joomla'; a.inst.mode = 'remove'; a.inst.sel = [1, 2, 99];                      // 99 non ce l'ha: resta fuori
  a.inst.rmItems = [{ type: 'package', slug: 'pkg_x', name: 'X', site_ids: [1, 2] }];
  const calls = [];
  a.api = async (url, opt) => {
    calls.push(url + (opt && opt.body ? ' ' + opt.body : ''));
    if (url === '/api/install/remove') return { ok: true, json: async () => ({ job: 'abc123abc123', total: 2 }) };
    return { ok: true, status: 200, json: async () => ({ op: 'remove', done: 2, total: 2, ok: 1, failed: 1, finished: true, results: [
      { site_id: 1, site_name: 'Uno', state: 'done', ok: true, removed: true, message: 'rimosso' },
      { site_id: 2, site_name: 'Due', state: 'done', ok: false, error: 'Timeout' }] }) };
  };
  await a.runRemove();
  assert.equal(calls.length, 2);                                                               // una richiesta per avviare, poi si segue
  assert.deepEqual(JSON.parse(calls[0].slice('/api/install/remove '.length)).site_ids.join(','), '1,2');
  assert.equal(calls[1], '/api/install/jobs/abc123abc123');
  assert.equal(a.instOutCount('ok'), 1); assert.equal(a.instOutCount('err'), 1); assert.equal(a.inst.busy, false);
  assert.equal(a.instRowText(a.inst.out[0]), 'rimosso');
  assert.equal(a.instRowText({ state: 'running' }), 'rimozione in corso…');                    // non "installazione in corso"
});

test('Barra delle attività: titoli, totali e cosa si ricarica quando una finisce (2.62.0)', async () => {
  const a = app();
  let loads = 0; const said = [];
  a.token = 'qa'; a.load = async () => { loads++; }; a.say = t => said.push(t);
  let list = [
    { job: 'a', op: 'remove', name: 'TD Forms', total: 20, done: 7, ok: 6, failed: 1, running: 1, waiting: 12, current: 'Lucia Cucina', finished: false },
    { job: 'b', op: 'connector', cms: 'joomla', target: '1.46.0', name: 'connettore joomla 1.46.0', total: 34, done: 31, finished: false },
    { job: 'c', op: 'check', name: '', total: 90, done: 10, finished: false },
    { job: 'd', op: 'update', name: '', total: 5, done: 5, finished: true }];
  a.api = async () => ({ ok: true, json: async () => ({ items: list }) });
  await a.loadActs();
  assert.equal(a.acts.list.map(x => (a.actLabel(x) + ' ' + a.actName(x)).trim()).join(' | '),
    'Rimozione di TD Forms | Connettore Joomla 1.46.0 | Check di tutti i siti | Aggiornamento dei siti');
  assert.equal(a.actLive.length, 3); assert.equal(a.actSum.done + '/' + a.actSum.total, '48/144');
  assert.equal(a.actRunning('check'), true); assert.equal(a.actRunning('align'), false);
  assert.equal(loads, 0);                                                                      // gia' finita al primo sguardo: niente ricarica
  list = list.map(x => x.job === 'c' ? { ...x, done: 90, finished: true } : x);
  await a.loadActs();
  assert.equal(loads, 1); assert.equal(said.join(), 'Check completato'); assert.equal(a.actRunning('check'), false);
  await a.loadActs();
  assert.equal(loads, 1);                                                                      // una volta sola
  assert.equal(a.actRowText({ state: 'done', ok: true, message: '3 da aggiornare' }, 'check'), '3 da aggiornare');
  assert.equal(a.actRowText({ state: 'running' }, 'remove'), 'rimozione in corso…');
});

test("Porta all'ultima del parco: una voce per prodotto, non una per estensione (2.62.0)", () => {
  const a = app();
  a.fx.cms = 'joomla';
  const f = o => row({ top: '1.1.4', top_site: 'Kofrim', product: 'tdforms', current: '1.1.1', ...o });
  a.fx.rows = [
    f({ site_id: 1, site: 'Clelia e Peppe', slug: 'com_tdforms', name: 'com_tdforms' }),
    f({ site_id: 1, site: 'Clelia e Peppe', type: 'plugin', slug: 'tdforms', name: 'System - TD Forms' }),
    f({ site_id: 2, site: 'Romevideogamelab', slug: 'com_tdforms', name: 'com_tdforms', current: '1.1.3' }),
    f({ site_id: 2, site: 'Romevideogamelab', type: 'plugin', slug: 'tdforms', name: 'System - TD Forms', current: '1.1.3' }),
    f({ site_id: 2, site: 'Romevideogamelab', type: 'package', slug: 'pkg_tdforms', name: 'TD Forms', current: '1.1.3' }),
    row({ site_id: 1, site: 'Clelia e Peppe', slug: 'com_tdseo', name: 'com_tdseo', product: 'tdseo', top: '1.2.20' }),
    row({ site_id: 1, site: 'Clelia e Peppe', type: 'plugin', slug: 'tdseo', name: 'tdseo', product: 'tdseo', top: '1.2.20' }),
  ];
  const c = a.fxAlignCandidates;
  assert.equal(c.map(i => i.name + '=' + i.type + ':' + i.slug).join(' | '), 'com_tdseo=component:com_tdseo | TD Forms=package:pkg_tdforms');
  assert.equal(c[1].sites.join(' · '), 'Romevideogamelab (1.1.3) · Clelia e Peppe (1.1.1)');     // ogni sito una volta
  assert.equal(c[1].parts.join(','), 'pkg_tdforms,com_tdforms,tdforms');
});
