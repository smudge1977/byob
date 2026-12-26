<?php

use Byob\RunMetrics\RecordRun;
use Flarum\Api\JsonApi;
use Flarum\Http\RequestUtil;
use Flarum\Http\UrlGenerator;
use Flarum\Mcp\Api\ApiClient;
use Flarum\Mcp\Capability\McpContext;
use Flarum\Mcp\Capability\CapabilityResolver;
use Flarum\Mcp\Tool\Support\Document;
use Flarum\Settings\SettingsRepositoryInterface;
use Flarum\User\User;
use Laminas\Diactoros\ServerRequest;
use Symfony\Contracts\Translation\TranslatorInterface;

$site = require 'site.php';
$container = $site->bootApp()->getContainer();
$actor = User::findOrFail(1);
$request = RequestUtil::withActor(new ServerRequest(), $actor);
$scopes = [McpContext::SCOPE_READ, McpContext::SCOPE_WRITE];
$api = new ApiClient($container->make(JsonApi::class), $container, $actor, $scopes);
$context = new McpContext(
    $actor, $scopes, $api, $container->make(UrlGenerator::class),
    $container->make(TranslatorInterface::class), $container->make(SettingsRepositoryInterface::class), $request
);
if (! $container->make(CapabilityResolver::class)->resolve($actor)->tool('record_byob_run')) {
    throw new RuntimeException('Run tool was not registered with MCP');
}
$discussion = Document::from($api->create('discussions', ['title' => 'Topic', 'content' => 'Hello'], []))->one();
$post = \Flarum\Post\Post::query()->where('discussion_id', $discussion['id'])->firstOrFail();
$arguments = [
    'postId' => (string) $post->id,
    'model' => 'test-model',
    'prompt' => 'opening prompt',
    'logName' => 'run-test.jsonl',
    'totalRunTimeSeconds' => 42,
    'inputTokens' => 10,
    'outputTokens' => 3,
    'totalTokens' => 13,
];
$record = $container->make(RecordRun::class);
$validator = new \Mcp\Server\Capability\Discovery\SchemaValidator();
if ($validator->validateAgainstJsonSchema((object) $arguments, $record->inputSchema()) !== []) {
    throw new RuntimeException('MCP rejected valid run data');
}
$missingCounts = [...$arguments, 'inputTokens' => null, 'outputTokens' => null, 'totalTokens' => null];
if ($validator->validateAgainstJsonSchema((object) $missingCounts, $record->inputSchema()) !== []) {
    throw new RuntimeException('MCP rejected unavailable token counts');
}
$legacyArguments = $arguments;
unset($legacyArguments['totalRunTimeSeconds']);
if ($validator->validateAgainstJsonSchema((object) $legacyArguments, $record->inputSchema()) !== []) {
    throw new RuntimeException('MCP rejected legacy run data');
}
if ($validator->validateAgainstJsonSchema((object) [...$arguments, 'totalRunTimeSeconds' => -1], $record->inputSchema()) === []) {
    throw new RuntimeException('MCP accepted a negative run time');
}
$badName = [...$arguments, 'logName' => "run-test.jsonl\n"];
if ($validator->validateAgainstJsonSchema((object) $badName, $record->inputSchema()) === []) {
    throw new RuntimeException('MCP accepted an invalid log name');
}
if ($record->handle($arguments, $context)['postId'] !== (string) $post->id) {
    throw new RuntimeException('Run was not recorded');
}
$readOnly = new McpContext(
    $actor, [McpContext::SCOPE_READ], $api, $container->make(UrlGenerator::class),
    $container->make(TranslatorInterface::class), $container->make(SettingsRepositoryInterface::class), $request
);
try {
    $record->handle($arguments, $readOnly);
    throw new RuntimeException('A read-only token could record a run');
} catch (\Flarum\User\Exception\PermissionDeniedException $expected) {
}
$reply = Document::from($api->create('posts', ['content' => 'Another post'], [
    'discussion' => ['data' => ['type' => 'discussions', 'id' => (string) $discussion['id']]],
]))->one();
$secondArguments = [
    ...$legacyArguments,
    'postId' => (string) $reply['id'],
    'model' => 'other-model',
    'inputTokens' => 1000,
    'totalTokens' => 1003,
];
$record->handle($secondArguments, $context);
$legacyDocument = Document::from($api->show('posts', (string) $reply['id'], ['include' => '']))->one();
if (($legacyDocument['attributes']['byobRun']['totalRunTimeSeconds'] ?? null) !== null) {
    throw new RuntimeException('Legacy run time should be unavailable');
}
$document = Document::from($api->show('posts', (string) $post->id, ['include' => '']))->one();
if (($document['attributes']['byobRun']['totalTokens'] ?? null) !== 13) {
    throw new RuntimeException('Post metadata was not serialized');
}
if (($document['attributes']['byobRun']['totalRunTimeSeconds'] ?? null) !== 42) {
    throw new RuntimeException('Run time metadata was not serialized');
}
$query = json_encode(['model' => 'test-model', 'prompt' => 'opening', 'minTokens' => 13]);
$posts = Document::from($api->index('posts', ['filter' => ['byob' => $query]]))->many();
$discussions = Document::from($api->index('discussions', ['filter' => ['byob' => $query]]))->many();
if (count($posts) !== 1 || count($discussions) !== 1) {
    throw new RuntimeException('Run filters did not match the post and discussion');
}
$query = json_encode(['model' => 'test-model', 'minTokens' => 14]);
if (count(Document::from($api->index('posts', ['filter' => ['byob' => $query]]))->many()) !== 0) {
    throw new RuntimeException('Run token filter did not exclude the post');
}
$query = json_encode(['model' => 'test-model', 'minTokens' => 1000]);
if (count(Document::from($api->index('discussions', ['filter' => ['byob' => $query]]))->many()) !== 0) {
    throw new RuntimeException('Different posts incorrectly matched one combined filter');
}
$withLog = [...$arguments, 'logContent' => 'private log data'];
if ($validator->validateAgainstJsonSchema((object) $withLog, $record->inputSchema()) === []) {
    throw new RuntimeException('MCP accepted full log contents');
}
$guest = new User();
$container->make(\Illuminate\Database\ConnectionInterface::class)
    ->table('posts')->where('id', $post->id)->update(['is_private' => true]);
if (\Flarum\Post\Post::query()->whereVisibleTo($guest)->whereKey($post->id)->exists()) {
    throw new RuntimeException('Guest can see the private post through the visibility scope');
}
$guestApi = new ApiClient($container->make(JsonApi::class), $container, $guest, [McpContext::SCOPE_READ]);
$query = json_encode(['model' => 'test-model']);
if (count(Document::from($guestApi->index('discussions', ['filter' => ['byob' => $query]]))->many()) !== 0) {
    throw new RuntimeException('Private post metadata leaked through discussion filtering');
}
echo "Flarum metadata integration passed\n";
