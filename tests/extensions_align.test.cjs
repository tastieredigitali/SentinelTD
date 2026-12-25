// Estensioni → "Porta all'ultima del parco": WordPress come prima, Joomla dalla 2.60.0.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const source = fs.readFileSync(path.join(__dirname, '../api/static/sentinel/app.js'), 'utf8');
function app() {
  const context = { localStorage: { getItem: () => null }, document: { hidden: false, addEventListener: () => {} },
    window: { addEventListener: () => {}, scrollTo: () => {} }, setInterval: () => {}, setTimeout, clearTimeout, console };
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
