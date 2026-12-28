<?php
// Sostituzione di un plugin (connettore 2.43.0): la rimozione con keep=1 disattiva soltanto.
// - keep=1 su un plugin attivo  -> disattivato, cartella e dati restano
// - keep=1 con DISALLOW_FILE_MODS -> si disattiva lo stesso (non e' una modifica ai file)
// - senza keep                  -> come prima: disattivato e cancellato
// - keep=1 su un tema non attivo -> resta installato, esito ok
// Uso: php tests/connector_replace_keep.test.php
$root = sys_get_temp_dir() . '/sentinel-qa-keep-' . bin2hex(random_bytes(4));
define('ABSPATH', $root . '/');
define('WPMU_PLUGIN_DIR', $root . '/mu');
define('DISALLOW_FILE_MODS', true);
foreach (['wp-admin/includes', 'mu', 'plugins/old-plugin'] as $d) { @mkdir($root . '/' . $d, 0777, true); }
foreach (['file', 'misc', 'plugin', 'theme', 'class-wp-upgrader'] as $f) { file_put_contents($root . "/wp-admin/includes/$f.php", "<?php\n"); }
$GLOBALS['active'] = ['old-plugin/old-plugin.php' => true];
$GLOBALS['deleted'] = [];
function add_action(...$u) {} function add_filter(...$u) { return true; } function register_activation_hook(...$u) {}
function register_rest_route(...$u) {} function apply_filters($t, $v, ...$a) { return $v; }
function get_plugins() { return ['old-plugin/old-plugin.php' => ['Name' => 'Old Plugin']]; }
function get_plugin_data($f, ...$u) { return ['Name' => 'Old Plugin']; }
function is_plugin_active($f) { return !empty($GLOBALS['active'][$f]); }
function is_multisite() { return false; }
function deactivate_plugins($files, $silent = false) { foreach ($files as $f) { unset($GLOBALS['active'][$f]); } }
function delete_plugins($files) { $GLOBALS['deleted'] = array_merge($GLOBALS['deleted'], $files); return true; }
function wp_clean_plugins_cache($c = true) {} function is_wp_error($x) { return false; }
function get_stylesheet() { return 'yootheme'; } function get_template() { return 'yootheme'; }
function wp_get_theme($slug) { return new class { function exists() { return true; } function get($k) { return 'Old Theme'; } }; }
function delete_theme($slug) { $GLOBALS['deleted'][] = 'theme:' . $slug; return true; }
class WP_REST_Request { private $p; function __construct(array $p = []) { $this->p = $p; } function get_param($k) { return $this->p[$k] ?? null; } }
class WP_REST_Response { public $data; function __construct($d, $s = 200) { $this->data = $d; } function get_data() { return $this->data; } }
$connector = realpath(__DIR__ . '/../connectors/wordpress/td-panopticon/td-panopticon.php');
define('WP_PLUGIN_DIR', $root . '/plugins');
require $connector;
function check($cond, $msg) { if (!$cond) { fwrite(STDERR, "FALLITO: $msg\n"); exit(1); } }

$r = tdpanop_uninstall(new WP_REST_Request(['type' => 'plugin', 'slug' => 'old-plugin', 'keep' => '1']))->data;
check($r['ok'] && $r['deactivated'] === true && $r['removed'] === false, 'keep: ' . json_encode($r));
check(!is_plugin_active('old-plugin/old-plugin.php') && !$GLOBALS['deleted'], 'keep: disattivato e non cancellato');
echo "keep=1: plugin disattivato, niente cancellato, anche con DISALLOW_FILE_MODS.\n";

$r = tdpanop_uninstall(new WP_REST_Request(['type' => 'theme', 'slug' => 'old-theme', 'keep' => '1']))->data;
check($r['ok'] && $r['removed'] === false && !$GLOBALS['deleted'], 'keep su un tema: ' . json_encode($r));
echo "keep=1 su un tema non attivo: resta installato.\n";

$r = tdpanop_uninstall(new WP_REST_Request(['type' => 'plugin', 'slug' => 'old-plugin']))->data;
check(!$r['ok'] && strpos($r['error'], 'DISALLOW_FILE_MODS') !== false && !$GLOBALS['deleted'], 'senza keep DISALLOW_FILE_MODS blocca ancora: ' . json_encode($r));
echo "Senza keep: la cancellazione resta bloccata da DISALLOW_FILE_MODS.\nOK\n";
