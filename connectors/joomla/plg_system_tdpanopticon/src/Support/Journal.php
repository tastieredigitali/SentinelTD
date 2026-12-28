<?php
/**
 * Diario delle operazioni del connettore (1.47.0): stessa forma di quello WordPress, vedi li'.
 * Un passo scritto subito su file, cosi' se PHP muore a meta' resta dov'era arrivato.
 * PHP puro, senza Joomla: si prova da solo (tests/connector_journal.test.php).
 */
namespace TastiereDigitali\Plugin\System\Tdpanopticon\Support;

\defined('_JEXEC') or die;

final class Journal
{
    private const KEEP = 10;
    private const STEPS = 40;
    private const TAIL = 131072;
    private const HEAD = "<?php die; ?>\n";      // aperto da web non mostra niente

    private ?array $cur = null;
    private float $t0 = 0.0;

    public function __construct(private string $file, private string $root)
    {
        $this->root = rtrim($root, '/') . '/';
    }

    public function clean(string $s, int $max = 500): string
    {
        $s = str_replace([$this->root, rtrim($this->root, '/')], '', $s);
        $s = (string) preg_replace('/\b(Bearer|Basic)\s+[A-Za-z0-9._~+\/=-]+/i', '$1 ***', $s);
        $s = (string) preg_replace('/([\w-]*(?:token|secret|passw(?:or)?d|pwd|api_?key|licen[sc]e|auth|signature)[\w-]*["\']?\s*(?:=>|[=:])\s*["\']?)[^\s"\'&,;)]+/i', '$1***', $s);
        $s = (string) preg_replace('#(://)[^/\s:@]+:[^/\s@]+@#', '$1***@', $s);
        if (\strlen($s) > $max) {
            $s = (\function_exists('mb_strcut') ? mb_strcut($s, 0, $max, 'UTF-8') : substr($s, 0, $max)) . '…';
        }
        return $s;
    }

    public function entries(): array
    {
        $raw = is_file($this->file) ? (string) @file_get_contents($this->file) : '';
        $d = json_decode(substr($raw, \strlen(self::HEAD)), true);
        return \is_array($d) ? $d : [];
    }

    private function save(): void
    {
        $all = $this->entries();
        $all[$this->cur['id']] = $this->cur;
        $json = json_encode(\array_slice($all, -self::KEEP, null, true), JSON_UNESCAPED_UNICODE | JSON_INVALID_UTF8_SUBSTITUTE);
        if ($json !== false) {
            @file_put_contents($this->file, self::HEAD . $json, LOCK_EX);
        }
    }

    public function step(string $text): void
    {
        if ($this->cur === null || \count($this->cur['steps']) >= self::STEPS) {
            return;
        }
        $this->cur['steps'][] = [round(microtime(true) - $this->t0, 1), $this->clean($text, 200), (int) round(memory_get_usage(true) / 1048576)];
        $this->save();
    }

    public function run(string $op, string $type, string $slug, callable $fn): array
    {
        if ($this->cur !== null) {
            return $fn();
        }
        $load = \function_exists('sys_getloadavg') ? @sys_getloadavg() : false;
        $free = \function_exists('disk_free_space') ? @disk_free_space($this->root) : false;
        $this->t0 = microtime(true);
        $this->cur = [
            'id' => uniqid('', false), 'op' => $op, 'at' => time(), 'type' => $type, 'slug' => $slug,
            'env' => ['php' => PHP_VERSION, 'sapi' => PHP_SAPI, 'memory' => (string) \ini_get('memory_limit'),
                'time' => (int) \ini_get('max_execution_time'), 'load' => \is_array($load) ? round((float) $load[0], 2) : null,
                'free' => $free !== false ? (int) round($free / 1048576) : null, 'cron' => null],
            'steps' => [], 'end' => '', 'ok' => null, 'error' => '',
        ];
        register_shutdown_function([$this, 'shutdown']);
        $this->step('richiesta arrivata al connettore');
        try {
            $r = $fn();
        } catch (\Throwable $e) {
            $this->end('fatal', false, $e->getMessage() . ' (' . $e->getFile() . ':' . $e->getLine() . ')');
            throw $e;
        }
        $this->end('done', !empty($r['ok']), (string) ($r['error'] ?? ''));
        return $r;
    }

    private function end(string $how, bool $ok, string $error = ''): void
    {
        $this->cur['end'] = $how;
        $this->cur['ok'] = $ok;
        $this->cur['error'] = $this->clean($error);
        $this->cur['took'] = round(microtime(true) - $this->t0, 1);
        $this->cur['peak'] = (int) round(memory_get_peak_usage(true) / 1048576);
        $this->save();
        $this->cur = null;
    }

    public function shutdown(): void
    {
        if ($this->cur === null) {
            return;
        }
        $e = error_get_last();
        if ($e && \in_array($e['type'], [E_ERROR, E_PARSE, E_CORE_ERROR, E_COMPILE_ERROR, E_USER_ERROR, E_RECOVERABLE_ERROR], true)) {
            $this->end('fatal', false, strtok((string) $e['message'], "\n") . ' (' . $e['file'] . ':' . $e['line'] . ')');
        } else {
            $this->end('exit', false);
        }
    }

    /** Ultimi errori dal log di PHP: vedi tdpanop_php_log nel connettore WordPress. */
    public function phpLog(int $since, ?array $files = null): array
    {
        if ($files === null) {
            $ini = (string) \ini_get('error_log');
            $files = [];
            foreach ([($ini !== '' && $ini !== 'syslog' && $ini[0] === '/') ? $ini : '', $this->root . 'error_log',
                      $this->root . 'administrator/error_log', $this->root . 'php_errorlog'] as $f) {
                if ($f !== '' && !\in_array($f, $files, true) && @is_file($f) && @is_readable($f)) {
                    $files[] = $f;
                }
            }
        }
        $rows = [];
        foreach ($files as $f) {
            $h = @fopen($f, 'rb');
            if (!$h) {
                continue;
            }
            if ((int) @filesize($f) > self::TAIL) {
                fseek($h, -self::TAIL, SEEK_END);
                fgets($h);
            }
            $shared = strpos($f, $this->root) !== 0;     // log di tutto il server: solo le righe di questo sito
            while (($line = fgets($h)) !== false) {
                if (preg_match('/^\[([^\]]{8,40})\]\s*(.*)$/s', rtrim($line), $m) && ($ts = strtotime($m[1])) && $ts >= $since
                    && !preg_match('/PHP (Notice|Deprecated)|^(Notice|Deprecated)/i', $m[2]) && (!$shared || strpos($m[2], $this->root) !== false)) {
                    $text = $this->clean($m[2]);
                    $rows[$text] = ['at' => $ts, 'text' => $text, 'n' => ($rows[$text]['n'] ?? 0) + 1];
                }
            }
            fclose($h);
        }
        usort($rows, static fn ($a, $b) => $a['at'] <=> $b['at']);
        return ['files' => array_map(fn ($f) => strpos($f, $this->root) === 0 ? substr($f, \strlen($this->root)) : basename($f), $files),
                'lines' => \array_slice($rows, -30)];
    }
}
