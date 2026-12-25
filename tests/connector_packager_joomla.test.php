<?php
// Zip di un'estensione Joomla installata (connettore 1.45.0, Support/Packager.php), senza Joomla:
// un sito finto su disco, e lo zip deve avere i file dove il manifest li cerca.
// Uso: php tests/connector_packager_joomla.test.php
require __DIR__ . '/../connectors/joomla/plg_system_tdpanopticon/src/Support/Packager.php';
use TastiereDigitali\Plugin\System\Tdpanopticon\Support\Packager;

function check($cond, $msg) { if (!$cond) { fwrite(STDERR, "FALLITO: $msg\n"); exit(1); } }
function put($path, $data) { @mkdir(dirname($path), 0777, true); file_put_contents($path, $data); }
function names($zipFile) { $z = new ZipArchive(); $z->open($zipFile); $n = []; for ($i = 0; $i < $z->numFiles; $i++) { $n[] = $z->getNameIndex($i); } $z->close(); sort($n); return $n; }
function inner($zipFile, $name) { $z = new ZipArchive(); $z->open($zipFile); $d = $z->getFromName($name); $z->close(); return $d; }

$root = sys_get_temp_dir() . '/tdpk_site_' . bin2hex(random_bytes(4));
$tmp  = $root . '/tmp';
@mkdir($tmp, 0777, true);
$adm = "$root/administrator";

// componente: file del sito, dell'amministrazione, media, lingue nelle cartelle di Joomla, script
put("$adm/components/com_demo/demo.xml", '<?xml version="1.0"?><extension type="component"><name>com_demo</name><version>1.2.19</version>
<scriptfile>script.php</scriptfile>
<files folder="site"><folder>src</folder><filename>a.txt</filename></files>
<languages folder="site/language"><language tag="en-GB">en-GB/com_demo.ini</language><language tag="de-DE">de-DE/com_demo.ini</language></languages>
<media destination="com_demo" folder="media"><folder>js</folder></media>
<administration><files folder="admin"><folder>sql</folder><filename>access.xml</filename></files>
<languages folder="admin/language"><language tag="en-GB">en-GB/com_demo.sys.ini</language></languages></administration></extension>');
put("$adm/components/com_demo/script.php", 'script');
put("$adm/components/com_demo/sql/install.sql", 'sql');
put("$adm/components/com_demo/access.xml", '<access/>');
put("$adm/components/com_demo/cache/non-elencato.txt", 'no');       // non sta nel manifest: resta fuori
put("$root/components/com_demo/src/V.php", 'v');
put("$root/components/com_demo/a.txt", 'a');
put("$root/media/com_demo/js/x.js", 'js');
put("$root/language/en-GB/com_demo.ini", 'ini');                    // de-DE non installata su questo sito
put("$adm/language/en-GB/com_demo.sys.ini", 'sys');
// plugin del pacchetto, e uno che il pacchetto elenca ma su questo sito non c'e' piu'
put("$root/plugins/system/demo/demo.xml", '<?xml version="1.0"?><extension type="plugin" group="system"><name>plg_system_demo</name><version>1.2.19</version><files><filename plugin="demo">demo.php</filename></files></extension>');
put("$root/plugins/system/demo/demo.php", 'plg');
put("$adm/manifests/packages/pkg_demo.xml", '<?xml version="1.0"?><extension type="package"><name>pkg_demo</name><packagename>demo</packagename><version>1.2.19</version>
<scriptfile>pkgscript.php</scriptfile>
<files folder="packages"><file type="component" id="com_demo">com_demo.zip</file><file type="plugin" id="demo" group="system">plg_demo.zip</file><file type="plugin" id="tolto" group="content">plg_tolto.zip</file></files></extension>');
put("$adm/manifests/packages/demo/pkgscript.php", 'pkgscript');

$rows = [
    ['type' => 'component', 'element' => 'com_demo', 'folder' => '', 'client_id' => 1],
    ['type' => 'plugin', 'element' => 'demo', 'folder' => 'system', 'client_id' => 0],
    ['type' => 'package', 'element' => 'pkg_demo', 'folder' => '', 'client_id' => 0],
];
$find = function ($type, $element, $folder = '', $client = null) use ($rows) {
    foreach ($rows as $r) {
        if ($r['type'] === $type && $r['element'] === $element && ($folder === '' || $r['folder'] === $folder)) { return $r; }
    }
    return null;
};

// 1) componente da solo
$p = new Packager($root, $find, $tmp);
$info = $p->build($rows[0], "$tmp/com.zip");
check($info['version'] === '1.2.19', 'versione letta dal manifest');
check(names("$tmp/com.zip") === ['admin/access.xml', 'admin/language/en-GB/com_demo.sys.ini', 'admin/sql/install.sql', 'demo.xml',
    'media/js/x.js', 'script.php', 'site/a.txt', 'site/language/en-GB/com_demo.ini', 'site/src/V.php'], 'file del componente dove il manifest li cerca: ' . implode(' ', names("$tmp/com.zip")));
$m = inner("$tmp/com.zip", 'demo.xml');
check(strpos($m, 'de-DE') === false && strpos($m, 'en-GB/com_demo.ini') !== false, 'la lingua che qui non c\'e\' esce dal manifest, le altre restano');
check(count($p->notes) === 1 && strpos($p->notes[0], 'de-DE') !== false, 'la lingua lasciata fuori viene detta');

// 2) pacchetto: dentro lo zip di ogni estensione, quella tolta dal sito esce dal manifest
$p = new Packager($root, $find, $tmp);
$p->build($rows[2], "$tmp/pkg.zip");
check(names("$tmp/pkg.zip") === ['packages/com_demo.zip', 'packages/plg_demo.zip', 'pkg_demo.xml', 'pkgscript.php'], 'pacchetto ricostruito: ' . implode(' ', names("$tmp/pkg.zip")));
check(strpos(inner("$tmp/pkg.zip", 'pkg_demo.xml'), 'plg_tolto') === false, 'estensione non installata: fuori dal manifest del pacchetto');
file_put_contents("$tmp/in.zip", inner("$tmp/pkg.zip", 'packages/plg_demo.zip'));
check(names("$tmp/in.zip") === ['demo.php', 'demo.xml'], 'zip del plugin dentro il pacchetto');
check(inner("$tmp/in.zip", 'demo.xml') === file_get_contents("$root/plugins/system/demo/demo.xml"), 'manifest non toccato: identico a quello installato');
check(glob("$tmp/tdpk_*.zip") === [], 'nessun file temporaneo lasciato');

// 3) un file elencato che sul sito manca: niente zip a meta', errore chiaro
unlink("$root/components/com_demo/a.txt");
try { (new Packager($root, $find, $tmp))->build($rows[0], "$tmp/x.zip"); check(false, 'doveva fallire'); }
catch (RuntimeException $e) { check(strpos($e->getMessage(), 'a.txt') !== false, 'dice quale file manca'); }
// 4) percorsi che escono dalla cartella: rifiutati
put("$root/plugins/system/evil/evil.xml", '<?xml version="1.0"?><extension type="plugin" group="system"><version>1</version><files><filename plugin="evil">../../../configuration.php</filename></files></extension>');
try { (new Packager($root, $find, $tmp))->build(['type' => 'plugin', 'element' => 'evil', 'folder' => 'system', 'client_id' => 0], "$tmp/x.zip"); check(false, 'doveva rifiutare'); }
catch (RuntimeException $e) { check(strpos($e->getMessage(), 'non valido') !== false, 'percorso con .. rifiutato'); }
try { (new Packager($root, $find, $tmp))->build(['type' => 'plugin', 'element' => '../x', 'folder' => 'system', 'client_id' => 0], "$tmp/x.zip"); check(false, 'doveva rifiutare'); }
catch (RuntimeException $e) { check(true, ''); }

exec('rm -rf ' . escapeshellarg($root));
echo "Zip di un'estensione Joomla installata: file al posto giusto, pacchetti ricostruiti, lingue e parti assenti lasciate fuori.\n";
