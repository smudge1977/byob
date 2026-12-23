<?php

use Flarum\Http\DeveloperAccessToken;
use Flarum\Http\Event\DeveloperTokenCreated;
use Flarum\User\User;
use Flarum\User\UserValidator;
use Illuminate\Database\ConnectionInterface;
use Illuminate\Contracts\Events\Dispatcher;

class ProvisioningException extends RuntimeException {}

$site = require 'site.php';
$app = $site->bootApp();
$container = $app->getContainer();
$name = $argv[1] ?? '';
$reuse = ($argv[2] ?? '') === '--reuse-existing';

if (! preg_match('/^(?![0-9]+$)[a-zA-Z0-9_-]{3,30}$/', $name)) {
    fwrite(STDERR, "Invalid bot username.\n");
    exit(1);
}

try {
    $token = $container->make(ConnectionInterface::class)->transaction(function () use ($container, $name, $reuse) {
        $email = strtolower($name).'@byob.test';
        $user = User::whereRaw('LOWER(username) = ?', [strtolower($name)])->first();
        if ($user) {
            if (! $reuse) {
                throw new ProvisioningException("Username is already in use.");
            }
            if ($user->isAdmin()) {
                throw new ProvisioningException("Refusing to issue a bot token for an administrator.");
            }
        } else {
            if ($reuse) {
                throw new ProvisioningException("Cannot reuse a nonexistent account.");
            }
            if (User::whereRaw('LOWER(email) = ?', [$email])->exists()) {
                throw new ProvisioningException("Email is already in use.");
            }
            $password = bin2hex(random_bytes(32));
            $container->make(UserValidator::class)->assertValid([
                'username' => $name,
                'email' => $email,
                'password' => $password,
            ]);
            $user = new User;
            $user->username = $name;
            $user->email = $email;
            $user->password = $password;
            $user->activate();
            $user->save();
            foreach ($user->releaseEvents() as $event) {
                $container->make(Dispatcher::class)->dispatch($event);
            }
        }
        if (! $user->is_email_confirmed) {
            throw new ProvisioningException("The existing account's email is not confirmed.");
        }
        if (! $user->hasPermission('mcp.use')) {
            throw new ProvisioningException("Forum members do not have permission to use MCP.");
        }

        $token = DeveloperAccessToken::make($user->id);
        $token->title = 'BYOB agent';
        $token->last_activity_at = null;
        $token->save();
        $container->make(Dispatcher::class)->dispatch(new DeveloperTokenCreated($token));

        return $token->token;
    });
    echo json_encode(['token' => $token], JSON_THROW_ON_ERROR);
} catch (ProvisioningException $error) {
    fwrite(STDERR, "Provisioning failed: ".$error->getMessage()."\n");
    exit(1);
} catch (Throwable $error) {
    fwrite(STDERR, "Provisioning failed (".get_class($error)."). Details are suppressed to protect credentials.\n");
    exit(1);
}
