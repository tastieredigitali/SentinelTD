# Connectors

Sentinel TD talks to each website through a small connector installed on the site.

| Platform | Source | Current version |
|---|---|---|
| WordPress | `wordpress/td-panopticon/` | 2.44.0 |
| Joomla 4/5/6 | `joomla/plg_system_tdpanopticon/` | 1.47.0 |

The internal identifiers (`td-panopticon` folder, `tdpanopticon` Joomla element, REST
namespace `tdpanopticon/v1`, token option name) are kept from the original project name
on purpose: changing them would turn every installed connector into a *different*
plugin and disconnect the existing sites. Only the visible names say "Sentinel TD".

The sources here are **neutral**: no panel address, no registration key. Nothing in this
repository points at a particular installation.

## Getting a package (normal way)

The packages ship inside Sentinel TD: **nothing to zip, nothing to upload**.

1. Open *Settings → Connectors* and set **Public address of this panel**.
2. Press **Download** next to WordPress or Joomla. The panel builds the package from these
   sources; the WordPress one is written with your address and registration key, so a site
   connects itself right after activation.

Uploading a zip is only needed to override the bundled version (for example to test a newer
connector); *Use the bundled one* removes the override.

## Configuring a site by hand

Works with a neutral package too: install it, then in the site's own admin page
(*Settings → Sentinel TD* on WordPress) fill in the panel address and the registration key,
or simply copy the site token into Sentinel TD when adding the site.

## Building outside the panel

```sh
SENTINEL_HUB_URL=https://sentinel.example.com SENTINEL_HUB_KEY=your-key \
    python scripts/build_connectors.py

python scripts/build_connectors.py      # neutral package
```

Output in `dist/` (ignored by Git):

- `sentinel-td-wp-<version>.zip` → WordPress: *Plugins → Add New → Upload Plugin*
- `sentinel-td-jm-<version>.zip` → Joomla: *System → Install → Extensions*

Address and key are written only into the generated zip, never into the sources.
**Do not commit `dist/`**: a personalized WordPress package contains your key.

## Updating the connectors on all sites

Nothing to do by hand: every night the panel installs the connector it ships on the sites
that run an older one (*Settings → Connectors*, where it can be switched off), and
*Update on the sites* does it right away. Only copies already on the site are updated, in
their own folder and without activating them, keeping each site's token and connection.

A WordPress connector installed as a **mu-plugin** is never touched by the panel: download it
again from the site page (*mu-plugin connector*, with the site's token already inside) and
replace the file in `wp-content/mu-plugins/`.


## Firewall mode (WordPress 2.41.0, Joomla 1.43.0)

When a firewall or anti-bot in front of a site (Cloudflare, SiteGround, Sucuri, a banned IP…)
blocks the panel, the connector calls the panel instead: firewalls filter what comes *in*, not
what the site sends *out*.

- The connector learns the panel address from the `X-Sentinel-Hub` header of authenticated panel
  requests (or uses the one built into the package / set on the settings page).
- If the panel has not called it for 30 minutes, it sends a light ping to `POST /api/agent/relay`
  (site token in `X-Sentinel-Token`); the answer says which mode to use.
- In firewall mode (decided by the panel when it meets a firewall) it asks for queued jobs every
  few minutes with a light request, and sends the full site status less often (both set in the
  panel, *Settings → Firewall mode*), after every job and after an update search. It runs the jobs
  (update, rollback, install, uninstall, vendor update, update search) with the same functions as
  the REST/com_ajax handlers and sends the results in the same session.
- Joomla 1.43.3: at every call from Sentinel TD (and at every firewall-mode round) the connector
  suspends Joomla's scheduled task of type `update.notification`, the one that emails "Joomla!
  Update available" to the administrators. Other scheduled tasks are not touched. It is the plugin
  option "Block Joomla update emails", on by default: set it to No to keep the task running.
- Joomla 1.43.2: an install with `activate=1` enables the installed extension whatever its type,
  also when it was already installed but disabled, and for a package (`pkg_`) every extension the
  package contains. It used to enable only a plugin or module installed on its own, and for a
  package it returned empty name, type and version: the installed ids now come from
  `onExtensionAfterInstall`. The plugin and module caches are cleaned after enabling. A template
  is only enabled in the extensions table: the site's default style is not changed.
- WordPress 2.44.0 / Joomla 1.47.0: update, install, removal and restore write each step while they
  run (option `tdpanop_journal`, on Joomla a file in the log folder), so a PHP process killed
  half-way still leaves where it stopped. `/journal` (Joomla `task=journal`) returns the last 10
  operations and the recent lines of the PHP error log, without server paths, keys or passwords.
- WordPress 2.43.1: the folder of the copies made before an update has a random part in its name
  (`wp-content/uploads/sentinel-backups-<32 hex>/`, saved in the option `tdpanop_backup_dirname`).
  With the fixed name the zips could be downloaded by guessing their name on servers that ignore
  `.htaccess` (Nginx). The old `sentinel-backups/` folder is renamed at the first update or restore.
- Joomla 1.46.0: each extension in the status carries `pkg`, the element of the `pkg_` package it
  belongs to (empty if none). The panel uses it to count a package once instead of once per
  extension.
- Joomla 1.45.0: new task `package` (`extype`, `slug`): answers with the installable zip of an
  installed extension, rebuilt from its manifest (files go back where the manifest looks for
  them; language files of languages not installed on that site are left out and removed from the
  manifest). If the extension belongs to a `pkg_` package, the whole package is rebuilt with the
  zip of each of its extensions. The header `X-Sentinel-Notes` lists what was left out. Not
  available in firewall mode. Used by "Bring up to the fleet's highest" (panel 2.60.0).
- WordPress 2.43.0 / Joomla 1.44.0: `uninstall` accepts `keep=1`: the extension is only deactivated
  (Joomla: disabled; for a package, the extensions it contains), files and data stay. Used by
  *Bulk operations → Replace*. Older connectors ignore the parameter and delete, so Sentinel TD does
  not send it to them. WordPress also ignores `php_errorlog` (the host's PHP log) among the extra
  files in `wp-admin`/`wp-includes`.
- WordPress 2.42.2: when a GP Premium update gets no package, the license state is asked to
  GeneratePress (`check_license`, one request, remembered for an hour, nothing written on the
  site): the stored status says "valid" from the activation day even years after expiry.
- WordPress 2.42.1: GP Premium's updater (mounted by GeneratePress only on `admin_init`) is
  woken in Sentinel's requests too, so the recalculation no longer drops its entry. An empty
  package (license missing or expired) is recognised from the upgrader skin messages and answered
  as `reason: no_package`, which lets Sentinel install the zip from *Packages*; the GP Premium
  license state is added to the message.
- WordPress 2.42.0: the status carries `core_integrity`, the WordPress core files compared with
  the official wordpress.org checksums for the site's version and language (like
  `wp core verify-checksums`), `wp-content` excluded. `state` is `never`, `ok`, `modified` (changed
  files, or extra files inside `wp-admin`/`wp-includes`) or `failed` (checksums not downloaded);
  missing files are listed but keep `ok`. It runs only in the status with `refresh=1`: every 20
  hours, 15 minutes after `modified`, one hour after `failed`, at once when the version changes.
  The plain status answers with the saved result. Checksums request: 10 seconds.
- WordPress 2.41.10: only the last copy of each plugin or theme is kept in
  `wp-content/uploads/sentinel-backups/` (it was two). The older one goes at the next update of
  that item, or after 14 days. The copies of a plugin whose slug
  starts the same (`elementor` / `elementor-pro`) are no longer counted as its own.
- WordPress 2.41.9: an install with `activate=1` no longer activates a plugin that is already
  active (also network-active on a multisite) a second time.
- WordPress 2.41.8: the "Traduzioni (N)" entry in the status carries `announced`, when wordpress.org
  announced the oldest pending translation (UTC timestamp). An update of type `language` accepts
  `tr_wait` (minutes, from the panel's Settings) and installs only the translations announced at
  least that long ago; if none is old enough it answers `noop` with the time they will be installed.
  wordpress.org announces a new language pack before every download server has it, so installing
  it right away sometimes got the old pack and the translation went yellow.
- WordPress 2.41.7: package downloads during an update (`download_url`, files only) get at most
  150 seconds instead of WordPress's 300, and stop after 30 seconds below 1 KB/s. A stalled
  download used to hang until php-fpm's own 300-second limit killed PHP mid-update, leaving the
  core locked by WordPress for 15 minutes (and, had the download ended at the last moment, the
  copy of the core files cut in half). Now WordPress gets the error, frees the lock and the panel
  sees the real reason (`cURL error 28`). The update runs to the end even if the panel stops
  waiting (`ignore_user_abort`), and `[locked]` says since when WordPress holds the lock and when
  it frees it.
- WordPress 2.41.6: when the panel sends `backup=0` (copy turned off in Settings or for the site),
  the connector deletes the copies already made in `wp-content/uploads/sentinel-backups/` and the
  leftovers of an interrupted restore older than an hour. Before, they were only pruned when a new
  copy was made, so with the copy off they stayed on the hosting for good.
- WordPress 2.41.5: WordPress's own translation (four files: site, admin, network, city names)
  counts as installed and up to date from its newest file, and the dates in "translations not
  applied" use the site's time zone instead of UTC.
- WordPress 2.41.4: the "Chiama Sentinel TD ora" button no longer postpones the next round that
  picks up jobs (before, queued updates waited 5 more minutes after every press).
- WordPress 2.41.3: the update search runs in the site's admin context too (`admin-ajax.php`
  action `tdpanop_status`, token required), so licensed products report their new versions.
- WordPress runs the round from WP-Cron, and after a page view (once the response has been sent)
  if the cron is late. Joomla has no cron of its own: the round runs after a page view, and jobs
  only where PHP can close the response first (PHP-FPM, LiteSpeed).
- Every 3 hours the panel retries the direct route; when it works, firewall mode ends by itself.
- WordPress 2.41.1: plugin and theme updates run in the site's **admin context**, like without a
  firewall: the connector calls its own `admin-ajax.php` pinned to the machine it runs on
  (127.0.0.1, then the server address), so the request never leaves the server or meets the
  firewall. Licensed products that load their updater only in the admin (Elementor Pro, ACF Pro,
  Gravity Forms, WP Rocket, YOOtheme…) get their package. If the server does not answer that way,
  the update runs inside the round as before.

WordPress 2.31.0 and Joomla 1.39.0 no longer collect CPU, RAM or server disk metrics. The Linux collectors and their command fallbacks have been removed.

WordPress 2.32.0 and Joomla 1.40.0 also remove site diagnostics, large-log discovery, core-file checks, size scans and synthetic space probes. No extra probe is run before or after updates or backups.
