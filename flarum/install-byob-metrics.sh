#!/bin/sh
set -eu

cd /var/www/flarum
composer config repositories.byob '{"type":"path","url":"/opt/byob/run-metrics","options":{"symlink":false}}'
mkdir -p /tmp/byob-composer
printf '%s' '{"repositories":{"packagist.org":false}}' > /tmp/byob-composer/config.json
export COMPOSER_HOME=/tmp/byob-composer COMPOSER_DISABLE_NETWORK=1
composer require byob/run-metrics:@dev --no-interaction --no-progress --no-scripts --update-no-dev
composer reinstall byob/run-metrics --no-interaction --no-progress --no-scripts

enabled=$(php -r '
    $site = require "site.php";
    $container = $site->bootApp()->getContainer();
    echo $container->make(Flarum\Extension\ExtensionManager::class)->isEnabled("byob-run-metrics") ? "yes" : "no";
')
case "$enabled" in
    yes) php flarum migrate --no-interaction ;;
    no) php flarum extension:enable byob-run-metrics --no-interaction ;;
    *) echo "Could not determine whether BYOB Run Metrics is enabled" >&2; exit 1 ;;
esac
php flarum cache:clear
