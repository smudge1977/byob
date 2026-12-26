<?php

use Flarum\Api\JsonApi;
use Flarum\Formatter\Formatter;
use Flarum\Mcp\Api\ApiClient;
use Flarum\Mcp\Capability\McpContext;
use Flarum\Mcp\Tool\Support\Document;
use Flarum\Post\Post;
use Flarum\User\User;
use Illuminate\Database\ConnectionInterface;
use s9e\TextFormatter\Configurator;
use s9e\TextFormatter\Unparser;

if (($argc !== 2 && $argc !== 3) || ! is_file($argv[1]) || ($argc === 3 && $argv[2] !== '--stdin')) {
    throw new RuntimeException('Provide the path to reparse-post.php and optionally --stdin for stored post XML');
}
$script = $argv[1];
$site = require 'site.php';
$container = $site->bootApp()->getContainer();
$actor = User::findOrFail(1);
$api = new ApiClient($container->make(JsonApi::class), $container, $actor, [McpContext::SCOPE_READ, McpContext::SCOPE_WRITE]);
$discussion = Document::from($api->create('discussions', ['title' => 'Reparser test', 'content' => 'Fixture'], []))->one();
$post = Post::query()->where('discussion_id', $discussion['id'])->firstOrFail();
if ($argc === 3) {
    $oldXml = stream_get_contents(STDIN);
} else {
    $oldConfig = new Configurator();
    $oldConfig->Litedown;
    $oldXml = $oldConfig->finalize()['parser']->parse("Before **bold**\n\n| Name | Value |\n| --- | ---: |\n| Alpha | 42 |\n\nAfter");
}
$formatter = $container->make(Formatter::class);
$source = $formatter->unparse($oldXml, $post);
$oldHtml = $formatter->render($oldXml, $post);
$db = $container->make(ConnectionInterface::class);
$db->table('posts')->where('id', $post->id)->update(['content' => $oldXml]);
$original = (array) $db->table('posts')->where('id', $post->id)->first();

function runReparser(string $script, array $args): array
{
    $process = proc_open([PHP_BINARY, $script, ...$args], [
        0 => ['pipe', 'r'], 1 => ['pipe', 'w'], 2 => ['pipe', 'w'],
    ], $pipes);
    if (! is_resource($process)) {
        throw new RuntimeException('Could not start reparser');
    }
    fclose($pipes[0]);
    $stdout = stream_get_contents($pipes[1]);
    $stderr = stream_get_contents($pipes[2]);
    fclose($pipes[1]);
    fclose($pipes[2]);
    return [proc_close($process), $stdout, $stderr];
}

[$status, $preview, $error] = runReparser($script, [(string) $post->id]);
if ($status !== 0 || ! str_contains($preview, '0 -> 1 tables')
    || ! preg_match('/Preview hash: ([a-f0-9]{64})/', $preview, $match)) {
    throw new RuntimeException("Preview failed: $error");
}
if ((array) $db->table('posts')->where('id', $post->id)->first() !== $original) {
    throw new RuntimeException('Preview modified the post');
}

[$status] = runReparser($script, [(string) $post->id, '--apply', str_repeat('0', 64)]);
if ($status === 0 || (array) $db->table('posts')->where('id', $post->id)->first() !== $original) {
    throw new RuntimeException('An incorrect preview hash modified the post');
}

$changedXml = preg_replace('/<p>/', '<p>Changed ', $oldXml, 1, $changes);
if ($changes !== 1) {
    throw new RuntimeException('Test fixture has no paragraph to change');
}
$db->table('posts')->where('id', $post->id)->update(['content' => $changedXml]);
[$status] = runReparser($script, [(string) $post->id, '--apply', $match[1]]);
if ($status === 0 || $db->table('posts')->where('id', $post->id)->value('content') !== $changedXml) {
    throw new RuntimeException('A stale preview overwrote a newer edit');
}
$db->table('posts')->where('id', $post->id)->update(['content' => $oldXml]);

[$status, $output, $error] = runReparser($script, [(string) $post->id, '--apply', $match[1]]);
if ($status !== 0 || ! str_contains($output, 'Post reparsed.')) {
    throw new RuntimeException("Reparse failed: $error");
}
$updated = (array) $db->table('posts')->where('id', $post->id)->first();
$newXml = $updated['content'];
$updated['content'] = $original['content'];
if ($updated !== $original) {
    throw new RuntimeException('Reparsing changed post metadata');
}
$post = Post::findOrFail($post->id);
if ($post->content !== $source || ! str_contains($newXml, '<TABLE>')) {
    throw new RuntimeException('Reparsing did not preserve source and other formatting');
}
foreach (['<strong>', '<em>', '<ul>'] as $tag) {
    if (str_contains($oldHtml, $tag) && ! str_contains($post->formatContent(), $tag)) {
        throw new RuntimeException("Reparsing lost existing formatting: $tag");
    }
}
[$status] = runReparser($script, [(string) $post->id, '--apply', $match[1]]);
if ($status === 0 || $db->table('posts')->where('id', $post->id)->value('content') !== $newXml) {
    throw new RuntimeException('Repeating a reparse changed the post');
}
[$status] = runReparser($script, ['not-an-id']);
if ($status === 0) {
    throw new RuntimeException('Reparser accepted an invalid post ID');
}

$discussion = Document::from($api->create('discussions', ['title' => 'Bulk reparser test', 'content' => 'Fixture'], []))->one();
$first = Post::query()->where('discussion_id', $discussion['id'])->firstOrFail();
$reply = Document::from($api->create('posts', ['content' => 'Fixture reply'], [
    'discussion' => ['data' => ['type' => 'discussions', 'id' => (string) $discussion['id']]],
]))->one();
$second = Post::findOrFail($reply['id']);
$db->table('posts')->whereIn('id', [$first->id, $second->id])->update(['content' => $oldXml]);
$code = "```\n| Name | Value |\n| --- | --- |\n| Alpha | 42 |\n```";
$codePost = Document::from($api->create('posts', ['content' => $code], [
    'discussion' => ['data' => ['type' => 'discussions', 'id' => (string) $discussion['id']]],
]))->one();
$codeId = (int) $codePost['id'];
$codeXml = $db->table('posts')->where('id', $codeId)->value('content');
$originalFirst = (array) $db->table('posts')->where('id', $first->id)->first();
$originalSecond = (array) $db->table('posts')->where('id', $second->id)->first();
[$status, $preview, $error] = runReparser($script, ['--all']);
if ($status !== 0 || ! str_contains($preview, 'Posts with additional tables: 2')
    || ! preg_match('/Preview hash: ([a-f0-9]{64})/', $preview, $bulkMatch)) {
    throw new RuntimeException("Bulk preview failed: $error");
}
$db->table('posts')->where('id', $first->id)->update(['content' => $changedXml]);
[$status] = runReparser($script, ['--all', '--apply', $bulkMatch[1]]);
if ($status === 0 || $db->table('posts')->where('id', $second->id)->value('content') !== $oldXml) {
    throw new RuntimeException('A stale bulk preview modified another post');
}
$db->table('posts')->where('id', $first->id)->update(['content' => $oldXml]);
$writer = new PDO('sqlite:'.$db->getDatabaseName(), null, null, [PDO::ATTR_ERRMODE => PDO::ERRMODE_EXCEPTION]);
$writer->beginTransaction();
$change = $writer->prepare('UPDATE posts SET content = ? WHERE id = ?');
$change->execute([$changedXml, $first->id]);
$process = proc_open([PHP_BINARY, $script, '--all', '--apply', $bulkMatch[1]], [
    0 => ['pipe', 'r'], 1 => ['pipe', 'w'], 2 => ['pipe', 'w'],
], $pipes);
if (! is_resource($process)) {
    $writer->rollBack();
    throw new RuntimeException('Could not start concurrent reparser');
}
fclose($pipes[0]);
usleep(1000000);
$running = proc_get_status($process)['running'];
$writer->commit();
$stdout = stream_get_contents($pipes[1]);
$stderr = stream_get_contents($pipes[2]);
fclose($pipes[1]);
fclose($pipes[2]);
$status = proc_close($process);
if (! $running || $status === 0 || ! str_contains($stderr, 'changed since preview')
    || $db->table('posts')->where('id', $second->id)->value('content') !== $oldXml) {
    throw new RuntimeException("Concurrent writer was not handled safely: $stderr");
}
$db->table('posts')->where('id', $first->id)->update(['content' => $oldXml]);

$db->unprepared("CREATE TRIGGER reject_reparse BEFORE UPDATE OF content ON posts WHEN OLD.id = {$first->id} BEGIN SELECT RAISE(ABORT, 'fixture rejected'); END");
[$status, $output, $error] = runReparser($script, ['--all', '--apply', $bulkMatch[1]]);
$db->unprepared('DROP TRIGGER reject_reparse');
if ($status === 0 || ! str_contains($error, 'fixture rejected') || str_contains($error, $source)
    || $db->table('posts')->where('id', $second->id)->value('content') !== $oldXml) {
    throw new RuntimeException('Database failure was not safely reported and rolled back');
}

[$status, $output, $error] = runReparser($script, ['--all', '--apply', $bulkMatch[1]]);
if ($status !== 0 || ! str_contains($output, 'Posts reparsed: 2')) {
    throw new RuntimeException("Bulk reparse failed: $error");
}
foreach ([$first->id => $originalFirst, $second->id => $originalSecond] as $id => $originalRow) {
    $current = (array) $db->table('posts')->where('id', $id)->first();
    $content = $current['content'];
    $current['content'] = $originalRow['content'];
    if ($current !== $originalRow || ! str_contains($content, '<TABLE>')
        || Post::findOrFail($id)->content !== $source) {
        throw new RuntimeException("Bulk reparsing changed metadata or source for post $id");
    }
}
if ($db->table('posts')->where('id', $codeId)->value('content') !== $codeXml) {
    throw new RuntimeException('Bulk reparsing modified a code block');
}
[$status, $preview] = runReparser($script, ['--all']);
if ($status !== 0 || ! str_contains($preview, 'Posts with additional tables: 0')) {
    throw new RuntimeException('Bulk reparsing was not idempotent');
}

$legacySource = "Example [B]token\n\n## Heading\n\nBefore\n\n| One | Two |\n| --- | --- |\n| x | y |\n\n## After\n\nMore text";
$legacyConfig = new Configurator();
$legacyConfig->BBCodes->addFromRepository('B');
$legacyConfig->Litedown;
$legacyXml = $legacyConfig->finalize()['parser']->parse($legacySource);
if (substr_count($legacyXml, '<B>') <= substr_count($formatter->parse($legacySource), '<B>')) {
    throw new RuntimeException('Legacy bold fixture did not reproduce the formatting loss');
}
$legacyDiscussion = Document::from($api->create('discussions', ['title' => 'Legacy bold test', 'content' => 'Fixture'], []))->one();
$legacy = Post::query()->where('discussion_id', $legacyDiscussion['id'])->firstOrFail();
$db->table('posts')->where('id', $legacy->id)->update(['content' => $legacyXml]);
[$status, $preview, $error] = runReparser($script, [(string) $legacy->id]);
if ($status !== 0 || ! preg_match('/Preview hash: ([a-f0-9]{64})/', $preview, $legacyMatch)) {
    throw new RuntimeException("Legacy bold preview failed: $error");
}
[$status, $output, $error] = runReparser($script, [(string) $legacy->id, '--apply', $legacyMatch[1]]);
if ($status !== 0) {
    throw new RuntimeException("Legacy bold reparse failed: $error");
}
$legacy = Post::findOrFail($legacy->id);
$legacyHtml = $legacy->formatContent();
if ($legacy->content !== $legacySource || ! str_contains($legacyHtml, '<table>')
    || ! str_contains($legacyHtml, '<b>After</b>') || ! str_contains($legacyHtml, '<b>More text</b>')) {
    throw new RuntimeException('Legacy bold formatting was not preserved across the table');
}

$mentionDiscussion = Document::from($api->create('discussions', ['title' => 'Legacy mention test', 'content' => 'Fixture'], []))->one();
$mentionPost = Post::query()->where('discussion_id', $mentionDiscussion['id'])->firstOrFail();
$rawXml = $formatter->parse('Hello @"admin"#1', $mentionPost, $actor);
$doc = new DOMDocument();
$doc->loadXML($rawXml);
$mention = $doc->getElementsByTagName('USERMENTION')->item(0);
if (! $mention) {
    throw new RuntimeException('Legacy mention fixture did not create a mention');
}
$mention->nodeValue = '@admin';
$mentionXml = $doc->saveXML($mention);
$mentionConfig = new Configurator();
$mentionConfig->Litedown;
$rawXml = $mentionConfig->finalize()['parser']->parse("Hello MENTIONPLACEHOLDER\n\n| One | Two |\n| --- | --- |\n| x | y |");
$rawXml = str_replace('MENTIONPLACEHOLDER', $mentionXml, $rawXml);
$db->table('posts')->where('id', $mentionPost->id)->update(['content' => $rawXml]);
[$status, $preview, $error] = runReparser($script, [(string) $mentionPost->id]);
if ($status !== 0 || ! preg_match('/Preview hash: ([a-f0-9]{64})/', $preview, $mentionMatch)) {
    throw new RuntimeException("Legacy mention preview failed: $error");
}
[$status, $output, $error] = runReparser($script, [(string) $mentionPost->id, '--apply', $mentionMatch[1]]);
if ($status !== 0) {
    throw new RuntimeException("Legacy mention reparse failed: $error");
}
$reparsedXml = $db->table('posts')->where('id', $mentionPost->id)->value('content');
if (Unparser::unparse($reparsedXml) !== Unparser::unparse($rawXml)
    || ! str_contains($reparsedXml, '<USERMENTION') || ! str_contains($reparsedXml, '<TABLE>')) {
    throw new RuntimeException('Legacy mention source or identity was not preserved');
}

echo "Post reparser integration passed\n";
