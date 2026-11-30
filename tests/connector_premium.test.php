<?php
// Prodotti a licenza (connettore WordPress 2.42.1), dal caso GP Premium del 30/11/2026:
// - l'aggiornatore di GP Premium, montato da GeneratePress solo in admin_init, viene svegliato
//   anche nelle richieste di Sentinel (senza questo il ricalcolo perdeva la sua voce)
// - il pacchetto vuoto (licenza assente) si riconosce dai messaggi dello skin: e' "no_package",
//   cosi' parte lo zip caricato in Sentinel
// - lo stato della licenza GP Premium spiega il perche'
// Uso: php tests/connector_premium.test.php
define('ABSPATH', sys_get_temp_dir() . '/sentinel-qa-prem/');
$GLOBALS['options'] = []; $GLOBALS['woken'] = 0; $GLOBALS['admin_init'] = 0;
function add_action(...$u) {} function add_filter(...$u) {} function register_activation_hook(...$u) {} function register_rest_route(...$u) {}
function get_option($n, $d = false) { return $GLOBALS['options'][$n] ?? $d; }
function did_action($h) { return $h === 'admin_init' ? $GLOBALS['admin_init'] : 0; }
function wp_strip_all_tags($s) { return strip_tags($s); }
function sanitize_text_field($s) { return trim(strip_tags($s)); }
function generate_premium_updater() { $GLOBALS['woken']++; }
require __DIR__ . '/../connectors/wordpress/td-panopticon/td-panopticon.php';
function check($c, $m) { if (!$c) { fwrite(STDERR, "FALLITO: $m\n"); exit(1); } }

tdpanop_wake_premium_updaters();
check($GLOBALS['woken'] === 1, 'aggiornatore GP Premium svegliato');
tdpanop_wake_premium_updaters();
check($GLOBALS['woken'] === 1, 'una volta sola per richiesta');
echo "GP Premium: aggiornatore montato anche fuori dal backend.\n";

$up = new stdClass(); $up->strings = ['no_package' => 'Pacchetto di aggiornamento non disponibile.'];
$skin = new class { public $m = []; function get_upgrade_messages() { return $this->m; } };
$skin->m = ['Attivazione modalità di manutenzione in corso…', '<strong>Pacchetto di aggiornamento non disponibile.</strong>'];
check(tdpanop_skin_said($skin, $up, 'no_package'), 'pacchetto vuoto riconosciuto dai messaggi');
$skin->m = ['Download non riuscito.'];
check(!tdpanop_skin_said($skin, $up, 'no_package'), 'altro errore: non e\' pacchetto vuoto');
check(!tdpanop_skin_said(new stdClass(), $up, 'no_package'), 'skin senza messaggi');
echo "Pacchetto vuoto riconosciuto dai messaggi di WordPress, nella lingua del sito.\n";

check(tdpanop_license_hint('gp-premium') === 'nessuna licenza GP Premium inserita su questo sito', 'licenza assente');
$GLOBALS['options'] = ['gen_premium_license_key' => 'abc', 'gen_premium_license_key_status' => 'expired'];
check(tdpanop_license_hint('gp-premium') === 'stato licenza GP Premium: expired', 'licenza scaduta');
$GLOBALS['options']['gen_premium_license_key_status'] = 'valid';
check(tdpanop_license_hint('gp-premium') === '', 'licenza valida: niente da dire');
echo "Stato della licenza GP Premium nel messaggio.\n";
