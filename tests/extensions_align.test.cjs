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

test('Joomla: preso il pacchetto, le altre sue estensioni in elenco non si riprendono', async () => {
  const a = app();
  a.fx.cms = 'joomla';
  a.fx.rows = [row({}), row({ type: 'package', slug: 'pkg_tdseo', name: 'TD SEO' }), row({ type: 'plugin', slug: 'solo', name: 'Solo' })];
  const calls = [];
  a.api = async (url, opt) => {
    calls.push(url + (opt && opt.body ? ' ' + opt.body : ''));
    if (url === '/api/packages/harvest') {
      const b = JSON.parse(opt.body);
      if (b.slug === 'solo') return { ok: false, json: async () => ({ detail: 'il connettore di questo sito non sa ancora preparare i pacchetti: aggiornalo alla 1.45.0' }) };
      return { ok: true, json: async () => ({ id: 5, name: 'TD SEO', version: '1.2.19', notes: '',
        covers: [{ kind: 'package', slug: 'pkg_tdseo' }, { kind: 'component', slug: 'com_tdseo' }] }) };
    }
    return { ok: true, json: async () => ({ queued: 6 }) };
  };
  a.fxAlignOpen();
  await a.fxAlignRun();
  const by = Object.fromEntries(a.fxAl.items.map(i => [i.slug, i]));
  assert.equal(calls.filter(c => c.startsWith('/api/packages/harvest')).length, 2);          // com_tdseo e solo: pkg_tdseo no
  assert.equal(calls.filter(c => c === '/api/packages/5/apply').length, 1);
  assert.match(by.com_tdseo.msg, /1\.2\.19 preso da Sito avanti · avviato su 6 siti/);
  assert.equal(by.pkg_tdseo.state, 'ok'); assert.match(by.pkg_tdseo.msg, /compreso nello zip di TD SEO 1\.2\.19/);
  assert.equal(by.solo.state, 'err'); assert.match(by.solo.msg, /1\.45\.0/);
  assert.equal(a.fxAl.done, true);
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

test('Rimozione in blocco: un sito alla volta, con avanzamento (2.61.3)', async () => {
  const a = app();
  a.sites = [{ id: 1, name: 'Uno', cms: 'joomla', enabled: true }, { id: 2, name: 'Due', cms: 'joomla', enabled: true }, { id: 3, name: 'Tre', cms: 'joomla', enabled: true }];
  a.inst.cms = 'joomla'; a.inst.mode = 'remove'; a.inst.sel = [];
  a.inst.rmItems = [{ type: 'package', slug: 'pkg_x', name: 'X', site_ids: [1, 2, 3] }];
  const calls = [], seen = [];
  a.say = () => {}; a.load = async () => {};
  a.api = async (url, opt) => {
    const b = JSON.parse(opt.body); calls.push(b.site_ids.join(','));
    // quello che si vede mentre il sito lavora
    seen.push(a.inst.rm.done + '/' + a.inst.rm.total + ' ' + a.inst.out.map(o => o.state || (o.ok ? 'ok' : 'err')).join(','));
    if (b.site_ids[0] === 2) throw new Error('giù');
    return { ok: true, status: 200, json: async () => ({ results: [{ site_id: b.site_ids[0], site_name: 'S', ok: true, removed: true }] }) };
  };
  await a.runRemove();
  assert.equal(calls.join(' '), '1 2 3');                      // una richiesta per sito, in ordine
  assert.equal(seen.join(' | '), '0/3 running,queued,queued | 1/3 ok,running,queued | 2/3 ok,err,running');
  assert.equal(a.inst.rm.done, 3); assert.equal(a.inst.busy, false);
  assert.equal(a.instOutCount('ok'), 2); assert.equal(a.instOutCount('err'), 1);   // il sito giù non ferma gli altri
});
