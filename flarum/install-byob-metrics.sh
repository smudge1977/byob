#!/bin/sh
set -eu

cd /var/www/flarum
composer config repositories.byob '{"type":"path","url":"/opt/byob/run-metrics","options":{"symlink":false}}'
composer config repositories.markdown-tables '{"type":"path","url":"/opt/byob/markdown-tables","options":{"symlink":false,"versions":{"ekumanov/flarum-ext-markdown-tables":"1.0.0"}}}'
mkdir -p /tmp/byob-composer
printf '%s' '{"repositories":{"packagist.org":false}}' > /tmp/byob-composer/config.json
export COMPOSER_HOME=/tmp/byob-composer COMPOSER_DISABLE_NETWORK=1
composer require byob/run-metrics:@dev ekumanov/flarum-ext-markdown-tables:1.0.0 --no-interaction --no-progress --no-scripts --update-no-dev
composer reinstall byob/run-metrics ekumanov/flarum-ext-markdown-tables --no-interaction --no-progress --no-scripts

migrate=no
for extension in byob-run-metrics ekumanov-markdown-tables; do
    enabled=$(php -r '
        $site = require "site.php";
        $container = $site->bootApp()->getContainer();
        echo $container->make(Flarum\Extension\ExtensionManager::class)->isEnabled($argv[1]) ? "yes" : "no";
    ' "$extension")
    case "$enabled" in
        yes) migrate=yes ;;
        no) php flarum extension:enable "$extension" --no-interaction ;;
        *) echo "Could not determine whether $extension is enabled" >&2; exit 1 ;;
    esac
done
if [ "$migrate" = yes ]; then
    php flarum migrate --no-interaction
fi
php flarum cache:clear
