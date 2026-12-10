<?php
// File del core confrontati con le impronte ufficiali di wordpress.org (connettore 2.42.0).
// - file cambiati e file in piu' in wp-admin/wp-includes -> "modified"; mancanti riportati ma
//   l'esito resta "ok"; wp-content e i file che mette l'hosting (.htaccess, error_log) non contano
// - lingua del sito senza impronte -> si prova l'inglese; nessuna impronta -> "failed"
// - gira solo nel controllo col ricalcolo: ogni 20 ore se ok, 15 minuti dopo "modified", un'ora
//   dopo "failed", subito se cambia versione; il controllo normale risponde col salvato
// - alla richiesta delle impronte 10 secondi, non 3 e non 30
// Uso: php tests/connector_core_integrity.test.php
$root = sys_get_temp_dir() . '/sentinel-qa-integ-' . bin2hex(random_bytes(4));
define('ABSPATH', $root . '/');
define('WPMU_PLUGIN_DIR', $root . '/mu');
define('WPINC', 'wp-includes');
foreach (['wp-admin/includes', 'wp-includes/css', 'wp-content/plugins', 'mu'] as $d) { @mkdir($root . '/' . $d, 0777, true); }
foreach (['file', 'misc', 'plugin', 'update'] as $f) { file_put_contents($root . "/wp-admin/includes/$f.php", "<?php\n"); }
$files = ['index.php' => "<?php // index\n", 'wp-login.php' => "<?php // login\n", 'readme.html' => "<html></html>\n",
          'wp-includes/load.php' => "<?php // load\n", 'wp-admin/index.php' => "<?php // admin\n",
          'wp-content/plugins/hello.php' => "<?php // hello\n"];
foreach ($files as $f => $c) { file_put_contents("$root/$f", $c); }
// wp-admin/includes/*.php sono file del test: entrano nelle impronte come se fossero ufficiali
foreach (glob("$root/wp-admin/includes/*.php") as $f) { $files[substr($f, strlen($root) + 1)] = file_get_contents($f); }

$GLOBALS['options'] = []; $GLOBALS['transients'] = []; $GLOBALS['filters'] = []; $GLOBALS['sums_calls'] = [];
$GLOBALS['sums'] = ['it_IT' => array_map('md5', $files)];
function add_action(...$u) {} function register_activation_hook(...$u) {} function register_rest_route(...$u) {}
function add_filter($h, $cb = null, $p = 10, $n = 1) { $GLOBALS['filters'][$h] = $cb; return true; }
function remove_filter($h, ...$u) { unset($GLOBALS['filters'][$h]); return true; }
function apply_filters($t, $v, ...$a) { return $v; }
function get_option($n, $d = false) { return $GLOBALS['options'][$n] ?? $d; }
function update_option($n, $v, $a = null) { $GLOBALS['options'][$n] = $v; return true; }
function delete_option($n) { unset($GLOBALS['options'][$n]); return true; }
function get_transient($n) { return $GLOBALS['transients'][$n] ?? false; }
function set_transient($n, $v, $e = 0) { $GLOBALS['transients'][$n] = $v; return true; }
function delete_transient($n) { unset($GLOBALS['transients'][$n]); return true; }
function get_bloginfo($k) { return $GLOBALS['ver'] ?? '7.1.5'; }
function get_core_checksums($ver, $loc) {
    $GLOBALS['sums_calls'][] = $loc;
    // la richiesta parte coi tempi decisi dal connettore
    $GLOBALS['timeout'] = ($GLOBALS['filters']['http_request_args'])(['timeout' => 3], "https://api.wordpress.org/core/checksums/1.0/?version=$ver&locale=$loc")['timeout'];
    return $GLOBALS['sums'][$loc] ?? false;
}
$connector = realpath(__DIR__ . '/../connectors/wordpress/td-panopticon/td-panopticon.php');
define('WP_PLUGIN_DIR', dirname(dirname($connector)));
require $connector;
function check($cond, $msg) { if (!$cond) { fwrite(STDERR, "FALLITO: $msg\n"); exit(1); } }
function age($sec) { $o = get_option('tdpanop_core_integrity'); $o['checked'] -= $sec; update_option('tdpanop_core_integrity', $o); }
$GLOBALS['wp_local_package'] = 'it_IT';

$r = tdpanop_core_integrity(false);
check($r['state'] === 'never' && !$GLOBALS['sums_calls'], 'controllo normale: niente richieste, "mai controllati"');
$r = tdpanop_core_integrity(true);
check($r['state'] === 'ok' && $r['files'] === count($files) - 1, 'pulito: ' . json_encode($r));
check($GLOBALS['timeout'] === 10 && !isset($GLOBALS['filters']['http_request_args']), '10 secondi per le impronte, filtro tolto dopo');
check(!get_transient('tdpanop_integrity_running'), 'blocco tolto alla fine');
echo "Core pulito: ok, impronte chieste con 10 secondi, wp-content escluso.\n";

file_put_contents("$root/wp-includes/load.php", "<?php // load\n// aggiunta\n");
file_put_contents("$root/wp-includes/css/x-cache.php", "<?php eval(\$_POST[1]);");
file_put_contents("$root/wp-includes/.htaccess", "Deny from all\n");
file_put_contents("$root/wp-admin/error_log", "log\n");
file_put_contents("$root/wp-admin/php_errorlog", "log\n");   // il log PHP di alcuni hosting (2.43.0)
unlink("$root/readme.html");
$n = count($GLOBALS['sums_calls']);
tdpanop_core_integrity(true);
check(count($GLOBALS['sums_calls']) === $n, 'esito ok di meno di 20 ore: non si rifa\'');
age(21 * 3600);
$r = tdpanop_core_integrity(true);
check($r['state'] === 'modified' && $r['modified'] === ['wp-includes/load.php'] && $r['extra'] === ['wp-includes/css/x-cache.php']
      && $r['missing'] === ['readme.html'], 'manomesso: ' . json_encode($r));
echo "Dopo 20 ore: file cambiato e file in piu' -> modified; .htaccess, error_log e php_errorlog non contano; readme.html mancante.\n";

file_put_contents("$root/wp-includes/load.php", "<?php // load\n");
unlink("$root/wp-includes/css/x-cache.php");
$n = count($GLOBALS['sums_calls']);
age(10 * 60); tdpanop_core_integrity(true);
check(count($GLOBALS['sums_calls']) === $n, 'dopo "modified" non prima di 15 minuti');
age(6 * 60); $r = tdpanop_core_integrity(true);
check($r['state'] === 'ok' && $r['missing'] === ['readme.html'], 'sistemato, solo un mancante: ok');
echo "Sistemato: dopo 15 minuti torna ok; i mancanti non cambiano l'esito.\n";

$GLOBALS['sums'] = ['en_US' => $GLOBALS['sums']['it_IT']];
$GLOBALS['ver'] = '7.1.6';
check(tdpanop_core_integrity(false)['state'] === 'never', 'versione cambiata: il salvato non vale piu\'');
$GLOBALS['sums_calls'] = [];
$r = tdpanop_core_integrity(true);
check($GLOBALS['sums_calls'] === ['it_IT', 'en_US'] && $r['sums_locale'] === 'en_US' && $r['locale'] === 'it_IT', 'lingua senza impronte: inglese');
echo "Versione nuova: si rifa' subito; senza impronte in italiano si usano quelle inglesi.\n";

$GLOBALS['sums'] = []; $GLOBALS['ver'] = '7.1.7';
$r = tdpanop_core_integrity(true);
check($r['state'] === 'failed' && $r['error'] !== '', 'impronte non scaricate: failed');
$n = count($GLOBALS['sums_calls']);
age(30 * 60); tdpanop_core_integrity(true);
check(count($GLOBALS['sums_calls']) === $n, 'dopo "failed" non prima di un\'ora');
age(31 * 60); tdpanop_core_integrity(true);
check(count($GLOBALS['sums_calls']) > $n, 'dopo un\'ora si riprova');
echo "wordpress.org non risponde: failed, si riprova dopo un'ora.\n";

$GLOBALS['transients']['tdpanop_integrity_running'] = 1; delete_option('tdpanop_core_integrity');
$n = count($GLOBALS['sums_calls']);
check(tdpanop_core_integrity(true)['state'] === 'never' && count($GLOBALS['sums_calls']) === $n, 'un altro controllo in corso: non si parte due volte');
echo "Due controlli insieme: lavora uno solo.\n";
exec('rm -rf ' . escapeshellarg($root));
