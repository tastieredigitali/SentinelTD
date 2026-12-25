<?php
namespace TastiereDigitali\Plugin\System\Tdpanopticon\Support;

/**
 * Ricostruisce lo zip installabile di un'estensione gia' installata (1.45.0).
 *
 * Serve a "Porta all'ultima del parco" di Sentinel TD: il pannello prende lo zip dal sito che
 * ha la versione piu' alta e lo installa sui siti rimasti indietro, per i prodotti che Joomla
 * non propone di aggiornare (licenza scaduta, canale privato).
 *
 * Un'estensione installata conserva il suo manifest: i file che elenca si rimettono nello zip
 * dove il manifest li cerca, e l'installazione di Joomla sul sito di arrivo li ritrova tutti.
 * Un pacchetto (pkg_) si ricostruisce con dentro lo zip di ogni sua estensione.
 *
 * Logica pura, senza Joomla: il plugin passa la cartella del sito e la ricerca nel registro
 * delle estensioni.
 */
final class Packager
{
    /** @var string */
    private $root;
    /** @var callable */
    private $find;
    /** @var string */
    private $tmp;
    /** @var string[] file temporanei da cancellare */
    private $trash = [];
    /** @var string[] cose lasciate fuori dallo zip, da dire al pannello */
    public $notes = [];

    /**
     * @param string   $root cartella del sito (JPATH_ROOT)
     * @param callable $find function(string $type, string $element, string $folder, ?int $client): ?array
     *                       riga del registro: type, element, folder, client_id
     * @param string   $tmp  cartella temporanea scrivibile
     */
    public function __construct(string $root, callable $find, string $tmp)
    {
        $this->root = rtrim($root, '/');
        $this->find = $find;
        $this->tmp  = rtrim($tmp, '/');
    }

    /** Scrive lo zip dell'estensione in $zipPath. Ritorna ['version' => ..., 'name' => ...]. */
    public function build(array $row, string $zipPath): array
    {
        try {
            [$map, $info] = $this->collect($row);
            $this->writeZip($map, $zipPath);
            return $info;
        } finally {
            foreach ($this->trash as $f) {
                @unlink($f);
            }
            $this->trash = [];
        }
    }

    private function fail(string $msg): void
    {
        throw new \RuntimeException($msg);
    }

    /** Percorso dentro lo zip, pulito. Mai fuori dallo zip. */
    private function rel(string ...$parts): string
    {
        $out = [];
        foreach (explode('/', str_replace('\\', '/', implode('/', $parts))) as $p) {
            if ($p === '' || $p === '.') {
                continue;
            }
            if ($p === '..') {
                $this->fail('percorso non valido nel manifest: ' . implode('/', $parts));
            }
            $out[] = $p;
        }
        return implode('/', $out);
    }

    private function writeZip(array $map, string $zipPath): void
    {
        if (!class_exists('ZipArchive')) {
            $this->fail('modulo zip di PHP assente su questo sito: impossibile creare il pacchetto');
        }
        $zip = new \ZipArchive();
        if ($zip->open($zipPath, \ZipArchive::CREATE | \ZipArchive::OVERWRITE) !== true) {
            $this->fail('impossibile creare lo zip nella cartella temporanea');
        }
        foreach ($map as $name => $src) {
            $ok = is_array($src) ? $zip->addFromString($name, $src[0]) : $zip->addFile($src, $name);
            if (!$ok) {
                $zip->close();
                $this->fail('impossibile aggiungere allo zip: ' . $name);
            }
        }
        if (!$zip->close()) {
            $this->fail('impossibile chiudere lo zip (spazio o permessi nella cartella temporanea)');
        }
    }

    private function removeNode(\SimpleXMLElement $node): void
    {
        $dom = dom_import_simplexml($node);
        $dom->parentNode->removeChild($dom);
    }

    /** File e cartelle elencati in un <files> (o <media>): dal sito allo zip, dove il manifest li cerca. */
    private function addEntries(array &$map, ?\SimpleXMLElement $node, string $installed, string $what): void
    {
        if ($node === null || !count($node->children())) {
            return;
        }
        $folder = (string) $node['folder'];
        foreach ($node->children() as $child) {
            $name = trim((string) $child);
            if ($name === '') {
                continue;
            }
            $src = $installed . '/' . $this->rel($name);
            if ($child->getName() === 'folder') {
                if (!is_dir($src)) {
                    $this->fail("su questo sito manca la cartella $name di $what");
                }
                $this->addTree($map, $this->rel($folder, $name), $src);
            } else {
                if (!is_file($src)) {
                    $this->fail("su questo sito manca il file $name di $what");
                }
                $map[$this->rel($folder, $name)] = $src;
            }
        }
    }

    private function addTree(array &$map, string $prefix, string $dir): void
    {
        $base = rtrim($dir, '/');
        $it   = new \RecursiveIteratorIterator(
            new \RecursiveDirectoryIterator($base, \FilesystemIterator::SKIP_DOTS),
            \RecursiveIteratorIterator::LEAVES_ONLY
        );
        foreach ($it as $f) {
            if ($f->isFile() && !$f->isLink()) {
                $map[$this->rel($prefix, substr(str_replace('\\', '/', $f->getPathname()), strlen($base) + 1))] = $f->getPathname();
            }
        }
    }

    /**
     * File di lingua di un <languages>: Joomla li copia in language/<tag>/ del sito o
     * dell'amministrazione. Quelli di una lingua non installata su questo sito qui non ci sono:
     * la riga esce dal manifest, altrimenti l'installazione sul sito di arrivo si fermerebbe.
     */
    private function addLanguages(array &$map, ?\SimpleXMLElement $node, bool $admin, string $what): void
    {
        if ($node === null) {
            return;
        }
        $folder = (string) $node['folder'];
        $gone   = [];
        foreach ($node->children() as $child) {
            $file = trim((string) $child);
            if ($file === '') {
                continue;
            }
            $tag = (string) $child['tag'];
            $cl  = (string) $child['client'];
            $isAdmin = $cl !== '' ? ($cl === 'administrator') : $admin;
            $relPath = $tag !== '' ? $tag . '/' . basename($file) : $this->rel($file);
            $src     = '';
            foreach ([$isAdmin, !$isAdmin] as $a) {
                $try = $this->root . ($a ? '/administrator' : '') . '/language/' . $relPath;
                if (is_file($try)) {
                    $src = $try;
                    break;
                }
            }
            if ($src === '') {
                $gone[] = $child;
                $this->notes[] = "lingua non presente su questo sito, lasciata fuori: $file ($what)";
                continue;
            }
            $map[$this->rel($folder, $file)] = $src;
        }
        foreach ($gone as $g) {
            $this->removeNode($g);
        }
    }

    private function addMedia(array &$map, \SimpleXMLElement $xml, string $what): void
    {
        foreach ($xml->media as $media) {
            $dest = $this->rel((string) $media['destination']);
            $this->addEntries($map, $media, $this->root . '/media' . ($dest !== '' ? '/' . $dest : ''), $what);
        }
    }

    private function loadManifest(string $path, string $type): ?\SimpleXMLElement
    {
        if (!is_file($path)) {
            return null;
        }
        $prev = libxml_use_internal_errors(true);
        $xml  = simplexml_load_file($path);
        libxml_clear_errors();
        libxml_use_internal_errors($prev);
        if (!$xml || !in_array($xml->getName(), ['extension', 'install'], true) || (string) $xml['type'] !== $type) {
            return null;
        }
        return $xml;
    }

    /**
     * @return array [mappa nome nello zip => file del sito, oppure [contenuto]; ['version' => ..., 'name' => ...]]
     */
    private function collect(array $row): array
    {
        $type   = (string) $row['type'];
        $el     = (string) $row['element'];
        $folder = (string) ($row['folder'] ?? '');
        $admin  = (int) ($row['client_id'] ?? 0) === 1;
        $adm    = $this->root . '/administrator';
        $what   = $el;
        if (!preg_match('~^[A-Za-z0-9_.\-]+(/[A-Za-z0-9_.\-]+)?$~', $el) || strpos($el, '..') !== false
            || ($folder !== '' && !preg_match('~^[A-Za-z0-9_\-]+$~', $folder))) {
            $this->fail('nome di estensione non valido: ' . $el);
        }

        $manifestPath = '';
        $home         = '';     // cartella dell'estensione: li' stanno i suoi file e lo script
        $scriptDir    = '';
        if ($type === 'component') {
            $home = $adm . '/components/' . $el;
            foreach ((array) glob($home . '/*.xml') as $candidate) {
                if ($this->loadManifest($candidate, 'component')) {
                    $manifestPath = $candidate;
                    break;
                }
            }
        } elseif ($type === 'plugin') {
            $home         = $this->root . '/plugins/' . $folder . '/' . $el;
            $manifestPath = $home . '/' . $el . '.xml';
        } elseif ($type === 'module') {
            $home         = ($admin ? $adm : $this->root) . '/modules/' . $el;
            $manifestPath = $home . '/' . $el . '.xml';
        } elseif ($type === 'template') {
            $home         = ($admin ? $adm : $this->root) . '/templates/' . $el;
            $manifestPath = $home . '/templateDetails.xml';
        } elseif ($type === 'library') {
            $manifestPath = $adm . '/manifests/libraries/' . $el . '.xml';
        } elseif ($type === 'file') {
            $manifestPath = $adm . '/manifests/files/' . $el . '.xml';
            $scriptDir    = $adm . '/manifests/files/' . $el;
        } elseif ($type === 'package') {
            $manifestPath = $adm . '/manifests/packages/' . $el . '.xml';
        } else {
            $this->fail('tipo di estensione che non si può ricostruire: ' . $type);
        }
        $xml = $manifestPath !== '' ? $this->loadManifest($manifestPath, $type) : null;
        if (!$xml) {
            $this->fail("manifest di $el non trovato su questo sito");
        }
        $asInstalled = $xml->asXML();

        $map = [];
        if ($type === 'component') {
            $this->addEntries($map, $xml->files[0], $this->root . '/components/' . $el, $what);
            $this->addLanguages($map, $xml->languages[0], false, $what);
            if ($xml->administration[0]) {
                $this->addEntries($map, $xml->administration->files[0], $home, $what);
                $this->addLanguages($map, $xml->administration->languages[0], true, $what);
            }
            if ($xml->api[0]) {
                $this->addEntries($map, $xml->api->files[0], $this->root . '/api/components/' . $el, $what);
            }
            $scriptDir = $home;
        } elseif ($type === 'plugin' || $type === 'module' || $type === 'template') {
            $this->addEntries($map, $xml->files[0], $home, $what);
            $this->addLanguages($map, $xml->languages[0], $type === 'plugin' ? true : $admin, $what);
            $scriptDir = $home;
        } elseif ($type === 'library') {
            $home = $this->root . '/libraries/' . $this->rel((string) $xml->libraryname);
            $this->addEntries($map, $xml->files[0], $home, $what);
            $this->addLanguages($map, $xml->languages[0], false, $what);
            $scriptDir = $home;
        } elseif ($type === 'file') {
            if ($xml->fileset[0]) {
                foreach ($xml->fileset->files as $files) {
                    $target = $this->rel((string) $files['target']);
                    $this->addEntries($map, $files, $this->root . ($target !== '' ? '/' . $target : ''), $what);
                }
            }
            $this->addLanguages($map, $xml->languages[0], false, $what);
        } else { // package
            $scriptDir = $adm . '/manifests/packages/' . $this->rel((string) $xml->packagename);
            $this->addChildren($map, $xml, $what);
            $this->addLanguages($map, $xml->languages[0], false, $what);
        }
        $this->addMedia($map, $xml, $what);

        $script = trim((string) $xml->scriptfile);
        if ($script !== '') {
            $src = $scriptDir . '/' . basename($script);
            if (is_file($src)) {
                $map[$this->rel($script)] = $src;
            } else {
                // Joomla non l'ha tenuto (script senza la classe che si aspetta): non l'aveva nemmeno eseguito
                $this->removeNode($xml->scriptfile[0]);
                $this->notes[] = "script di installazione di $what non presente su questo sito, lasciato fuori";
            }
        }
        if (!$map) {
            $this->fail("nessun file da mettere nello zip di $what");
        }
        // il manifest cosi' com'e'; riscritto solo se ne sono uscite righe (lingue, estensioni assenti)
        $map[basename($manifestPath)] = $xml->asXML() === $asInstalled ? $manifestPath : [$xml->asXML()];
        return [$map, ['version' => trim((string) $xml->version), 'name' => trim((string) $xml->name)]];
    }

    /** Le estensioni di un pacchetto: lo zip (o la cartella) di ognuna, ricostruito a sua volta. */
    private function addChildren(array &$map, \SimpleXMLElement $xml, string $what): void
    {
        $node = $xml->files[0];
        if ($node === null) {
            $this->fail("il pacchetto $what non elenca estensioni");
        }
        $folder = (string) $node['folder'];
        $gone   = [];
        $n      = 0;
        foreach ($node->children() as $child) {
            $name = trim((string) $child);
            $type = (string) $child['type'];
            $id   = (string) $child['id'];
            if ($name === '') {
                continue;
            }
            if (in_array($type, ['language', 'package'], true) || $type === '' || $id === '') {
                $this->fail("il pacchetto $what contiene un'estensione che non si può ricostruire ($type $id)");
            }
            $client = (string) $child['client'];
            $row    = ($this->find)($type, $id, (string) $child['group'], $client === '' ? null : (int) ($client === 'administrator'));
            if (!$row) {
                // tolta a mano da questo sito: sul sito di arrivo resta com'e'
                $gone[] = $child;
                $this->notes[] = "$type $id non installato su questo sito, lasciato fuori dal pacchetto";
                continue;
            }
            [$sub] = $this->collect($row);
            if ($child->getName() === 'folder') {
                foreach ($sub as $k => $v) {
                    $map[$this->rel($folder, $name, $k)] = $v;
                }
            } else {
                $tmp = $this->tmp . '/tdpk_' . bin2hex(random_bytes(8)) . '.zip';
                $this->trash[] = $tmp;
                $this->writeZip($sub, $tmp);
                $map[$this->rel($folder, $name)] = $tmp;
            }
            $n++;
        }
        foreach ($gone as $g) {
            $this->removeNode($g);
        }
        if (!$n) {
            $this->fail("nessuna estensione del pacchetto $what è installata su questo sito");
        }
    }
}
