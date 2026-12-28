<?php
// Diario delle operazioni (WordPress 2.44.0, Joomla 1.47.0): i passi restano scritti anche quando PHP
// muore a meta', il log di PHP si legge pulito, e nessuno dei due fa fallire l'operazione.
define('ABSPATH', sys_get_temp_dir() . '/sentinel-journal-' . getmypid() . '/');
define('WP_CONTENT_DIR', ABSPATH . 'wp-content');
define('_JEXEC', 1);
@mkdir(WP_CONTENT_DIR, 0777, true);
$store = $argv[2] ?? ABSPATH . 'opt.json';
function add_action(...$a) {}
$filters = [];
function add_filter($h, $f, ...$a) { global $filters; $filters[$h][] = $f; }
function register_activation_hook(...$a) {}
function get_transient($k) { return 0; }
function sanitize_key($s) { return strtolower($s); }
function sanitize_text_field($s) { return trim($s); }
function wp_parse_url($u, $c = -1) { return parse_url($u, $c); }
function is_wp_error($x) { return false; }
function get_option($k, $d = false) { global $store; $a = is_file($store) ? json_decode(file_get_contents($store), true) : []; return $a[$k] ?? $d; }
function update_option($k, $v, $a = null) { global $store; $d = is_file($store) ? json_decode(file_get_contents($store), true) : []; $d[$k] = $v; file_put_contents($store, json_encode($d)); return true; }
class WP_REST_Request { private $p = []; function __construct(...$a) {} function get_param($k) { return $this->p[$k] ?? null; } function set_param($k, $v) { $this->p[$k] = $v; } }
class WP_REST_Response { private $d; function __construct($d = null, $s = 200) { $this->d = $d; } function get_data() { return $this->d; } }
require __DIR__ . '/../connectors/wordpress/td-panopticon/td-panopticon.php';
require __DIR__ . '/../connectors/joomla/plg_system_tdpanopticon/src/Support/Journal.php';
use TastiereDigitali\Plugin\System\Tdpanopticon\Support\Journal;

$req = new WP_REST_Request();
$req->set_param('type', 'plugin');
$req->set_param('slug', 'joinchat');
$die = ['fatal' => function () { ini_set('memory_limit', memory_get_usage(true) + 4194304); str_repeat('x', 1 << 28); },
        'exit' => function () { exit(0); },
        'kill' => function () { posix_kill(getmypid(), SIGKILL); sleep(5); }];
if (isset($argv[1])) {            // processo figlio: muore a meta' dell'operazione
    ini_set('display_errors', '0');
    [$cms, $how] = explode(':', $argv[1]);
    if ($cms === 'wp') {
        tdpanop_log_run('update', $req, function () use ($die, $how) { tdpanop_log_step('sostituisco i file'); $die[$how](); });
    } else {
        $j = new Journal($argv[2], ABSPATH);
        $j->run('update', 'plugin', 'joinchat', function () use ($die, $how, $j) { $j->step('sostituisco i file'); $die[$how](); return []; });
    }
    exit;
}
function ok($c, $m) { if (!$c) { throw new RuntimeException($m); } }

foreach (['wp', 'joomla'] as $cms) {
    foreach (['fatal' => 'fatal', 'exit' => 'exit', 'kill' => ''] as $how => $end) {
        if ($how === 'kill' && !function_exists('posix_kill')) { continue; }
        $f = ABSPATH . "$cms-$how.php";
        shell_exec(escapeshellarg(PHP_BINARY) . ' ' . escapeshellarg(__FILE__) . " $cms:$how " . escapeshellarg($f) . ' 2>/dev/null');
        $all = $cms === 'wp' ? json_decode(file_get_contents($f), true)['tdpanop_journal'] : (new Journal($f, ABSPATH))->entries();
        $e = end($all);
        ok($e['end'] === $end && end($e['steps'])[1] === 'sostituisco i file', "$cms $how: " . json_encode($e));
        ok($how !== 'fatal' || strpos($e['error'], 'Allowed memory size') === 0, "$cms: manca l'errore fatale");
        ok($e['slug'] === 'joinchat' && isset($e['env']['memory']), "$cms: dati mancanti");
    }
}
// tutte le classi del connettore Joomla stanno nello spazio dei nomi del manifest, o non si caricano
$jo = __DIR__ . '/../connectors/joomla/plg_system_tdpanopticon/';
$ns = (string) simplexml_load_file($jo . 'tdpanopticon.xml')->namespace;
foreach (glob($jo . 'src/*/*.php') as $f) {
    ok(basename($f) === 'LinuxMetrics.php' || strpos(file_get_contents($f), 'namespace ' . $ns . '\\' . basename(dirname($f)) . ';') !== false, 'spazio dei nomi sbagliato: ' . basename($f));
}

// aperto da web il file di Joomla non mostra niente
ok(strpos(file_get_contents(ABSPATH . 'joomla-exit.php'), '<?php die;') === 0, 'diario Joomla leggibile da web');

// operazione normale: risposta intatta, passi di WordPress, al massimo 10 conservate
for ($i = 0; $i < 12; $i++) {
    $r = tdpanop_log_run('update', $req, function () use ($i) {
        global $filters;
        $f = end($filters['upgrader_pre_download']);
        ok($f('reply', 'https://downloads.wordpress.org/x.zip?token=abc') === 'reply', 'il filtro ha cambiato la risposta');
        return new WP_REST_Response(['ok' => $i % 2 === 0, 'error' => $i % 2 ? 'no in ' . ABSPATH . 'wp-content' : '', 'new' => '2']);
    });
}
ok($r->get_data()['new'] === '2', 'risposta cambiata');
$j = tdpanop_journal(new WP_REST_Request())->get_data();
ok(count($j['entries']) === 10, 'operazioni conservate: ' . count($j['entries']));
ok($j['entries'][0]['ok'] === false && $j['entries'][0]['error'] === 'no in wp-content', 'errore: ' . $j['entries'][0]['error']);
ok($j['entries'][1]['ok'] === true && $j['entries'][0]['end'] === 'done', 'esito');
ok($j['entries'][0]['steps'][1][1] === 'scarico il pacchetto da downloads.wordpress.org', 'passo dello scarico');

// log di PHP: solo recente, niente notice, righe uguali contate, percorsi e segreti tolti
$d = function ($s) { return gmdate('d-M-Y H:i:s', time() - $s) . ' UTC'; };
$own = ABSPATH . 'error_log';
file_put_contents($own, '[' . $d(9000) . "] PHP Fatal error:  vecchio\n[" . $d(60) . '] PHP Fatal error:  Uncaught X in ' . ABSPATH . "wp-content/a.php:3\nStack trace:\n#0 ignorata\n["
    . $d(50) . "] PHP Notice:  niente\n[" . $d(40) . "] PHP Warning:  ripetuto\n[" . $d(30) . "] PHP Warning:  ripetuto\n[" . $d(20) . "] api_key=ABC123 'password' => 'segreta' Bearer zzz.yyy https://u:p@host/\n");
$shared = sys_get_temp_dir() . '/sentinel-shared-' . getmypid() . '.log';
file_put_contents($shared, '[' . $d(10) . "] PHP Fatal error:  altro cliente in /home/altro/x.php\n[" . $d(5) . '] PHP Fatal error:  nostro in ' . ABSPATH . "index.php\n");
foreach ([tdpanop_php_log(time() - 3600, [$own, $shared]), (new Journal(ABSPATH . 'x.php', ABSPATH))->phpLog(time() - 3600, [$own, $shared])] as $log) {
    $t = array_column($log['lines'], 'text');
    ok($t === ['PHP Fatal error:  Uncaught X in wp-content/a.php:3', 'PHP Warning:  ripetuto', "api_key=*** 'password' => '***' Bearer *** https://***@host/", 'PHP Fatal error:  nostro in index.php'], json_encode($t));
    ok($log['lines'][1]['n'] === 2 && $log['files'][0] === 'error_log', 'conteggio o nome del file');
}
unlink($shared);
array_map('unlink', array_filter(glob(ABSPATH . '*'), 'is_file')); rmdir(WP_CONTENT_DIR); rmdir(ABSPATH);
echo "Diario: passi salvati con errore fatale, uscita e processo ucciso; log di PHP pulito.\n";
