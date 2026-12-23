<?php

$site = require 'site.php';
$app = $site->bootApp();
$container = $app->getContainer();
$settings = $container->make(Flarum\Settings\SettingsRepositoryInterface::class);

$container->make(Illuminate\Database\ConnectionInterface::class)->transaction(function () use ($settings) {
    foreach ([
        'mail_driver' => 'smtp',
        'mail_host' => 'mailpit',
        'mail_port' => '1025',
        'mail_encryption' => '',
        'mail_username' => '',
        'mail_password' => '',
        'mail_from' => 'forum@byob.test',
    ] as $key => $value) {
        $settings->set($key, $value);
    }
});

echo "Forum email is configured to use Mailpit.\n";
