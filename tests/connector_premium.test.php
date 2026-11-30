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
define('HOUR_IN_SECONDS', 3600);
$GLOBALS['transients'] = []; $GLOBALS['remote'] = null; $GLOBALS['calls'] = 0;
function get_transient($n) { return $GLOBALS['transients'][$n] ?? false; }
function set_transient($n, $v, $e = 0) { $GLOBALS['transients'][$n] = $v; return true; }
function home_url() { return 'https://visitsegusino.example'; }
function sanitize_key($s) { return strtolower(preg_replace('/[^a-z0-9_\-]/i', '', $s)); }
function is_wp_error($x) { return $x instanceof WP_Error; }
class WP_Error { }
function wp_remote_post($url, $args) { $GLOBALS['calls']++; $GLOBALS['last'] = [$url, $args];
    return $GLOBALS['remote'] === null ? new WP_Error() : ['body' => json_encode($GLOBALS['remote'])]; }
function wp_remote_retrieve_body($r) { return $r['body']; }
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
// GeneratePress non risponde: si usa lo stato salvato
$GLOBALS['options'] = ['gen_premium_license_key' => 'abc', 'gen_premium_license_key_status' => 'expired'];
check(tdpanop_license_hint('gp-premium') === 'stato licenza GP Premium: expired', 'licenza scaduta (salvata)');
$GLOBALS['options']['gen_premium_license_key_status'] = 'valid';
check(tdpanop_license_hint('gp-premium') === '', 'licenza valida e server muto: niente da dire');
// 30/11/2026: sul sito "valid", per GeneratePress scaduta il 23/12/2022
$GLOBALS['transients'] = []; $GLOBALS['calls'] = 0;
$GLOBALS['remote'] = ['success' => true, 'license' => 'expired', 'expires' => '2022-12-23 23:59:59', 'site_count' => 8, 'license_limit' => 500];
check(tdpanop_license_hint('gp-premium') === 'licenza GP Premium scaduta il 23/12/2022', 'scadenza dal server: ' . tdpanop_license_hint('gp-premium'));
check($GLOBALS['last'][1]['body']['edd_action'] === 'check_license' && $GLOBALS['last'][1]['body']['url'] === 'https://visitsegusino.example', 'domanda giusta');
check($GLOBALS['calls'] === 1, 'risposta ricordata: una sola richiesta per due messaggi');
$GLOBALS['transients'] = []; $GLOBALS['remote'] = ['license' => 'site_inactive'];
check(tdpanop_license_hint('gp-premium') === 'licenza GP Premium non attiva per questo indirizzo', 'non attiva per il dominio');
$GLOBALS['transients'] = []; $GLOBALS['remote'] = ['license' => 'valid'];
check(tdpanop_license_hint('gp-premium') === '', 'valida per GeneratePress: niente da dire');
echo "Stato della licenza GP Premium chiesto a GeneratePress (scaduta il …), con ripiego su quello salvato.\n";
