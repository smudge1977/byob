<?php

use Flarum\Extension\ExtensionManager;
use Flarum\Formatter\Formatter;
use Flarum\Post\CommentPost;
use Flarum\Post\Post;
use Illuminate\Database\ConnectionInterface;
use Illuminate\Database\Query\Expression;
use Illuminate\Database\QueryException;
use s9e\TextFormatter\Unparser;

$all = ($argv[1] ?? null) === '--all';
if (($argc !== 2 && $argc !== 4)
    || (! $all && ! preg_match('/^[1-9][0-9]*$/D', $argv[1] ?? ''))
    || ($argc === 4 && ($argv[2] !== '--apply' || ! preg_match('/^[a-f0-9]{64}$/D', $argv[3])))) {
    fwrite(STDERR, "Usage: php reparse-post.php POST_ID|--all [--apply PREVIEW_HASH]\n");
    exit(2);
}

$site = require 'site.php';
$container = $site->bootApp()->getContainer();
set_exception_handler(function (Throwable $error): void {
    if ($error instanceof QueryException) {
        $cause = $error->getPrevious();
        $message = $cause instanceof PDOException ? $cause->getMessage() : 'Database query failed';
    } else {
        $message = $error->getMessage();
    }
    fwrite(STDERR, $message."\n");
    exit(1);
});
if (! $container->make(ExtensionManager::class)->isEnabled('ekumanov-markdown-tables')) {
    throw new RuntimeException('Enable Markdown Tables before reparsing posts');
}
$formatter = $container->make(Formatter::class);
$db = $container->make(ConnectionInterface::class);

function semanticTags(string $xml): array
{
    $document = new DOMDocument();
    if (! $document->loadXML($xml, LIBXML_NONET)) {
        throw new RuntimeException('Could not inspect stored post formatting');
    }
    $tags = [];
    foreach ($document->getElementsByTagName('*') as $element) {
        if (! preg_match('/^[A-Z][A-Z0-9_]*$/D', $element->tagName)
            || in_array($element->tagName, ['TABLE', 'THEAD', 'TBODY', 'TR', 'TD', 'TH'], true)) {
            continue;
        }
        $attributes = [];
        foreach ($element->attributes as $attribute) {
            $attributes[$attribute->name] = $attribute->value;
        }
        ksort($attributes);
        $key = $element->tagName.json_encode($attributes, JSON_THROW_ON_ERROR);
        $tags[$key] = ($tags[$key] ?? 0) + 1;
    }
    return $tags;
}

function preserveMentions(string $oldXml, string $newXml, int $postId): string
{
    $old = new DOMDocument();
    $new = new DOMDocument();
    if (! $old->loadXML($oldXml, LIBXML_NONET) || ! $new->loadXML($newXml, LIBXML_NONET)) {
        throw new RuntimeException("Could not inspect mentions in post $postId");
    }
    // Flarum expands legacy mention syntax when unparsing for editing.
    foreach (['USERMENTION', 'POSTMENTION', 'TAGMENTION'] as $name) {
        $before = iterator_to_array($old->getElementsByTagName($name));
        $after = iterator_to_array($new->getElementsByTagName($name));
        if (count($before) !== count($after)) {
            throw new RuntimeException("Reparsing post $postId would change its $name mentions");
        }
        foreach ($before as $index => $mention) {
            if ($mention->getAttribute('id') !== $after[$index]->getAttribute('id')) {
                throw new RuntimeException("Reparsing post $postId would change its $name mentions");
            }
            $after[$index]->parentNode->replaceChild($new->importNode($mention, true), $after[$index]);
        }
    }
    return $new->saveXML($new->documentElement);
}

function boldMasks(DOMNode $node, bool $bold, bool $visible, string &$visibleMask, string &$boldMask): void
{
    if ($node instanceof DOMElement) {
        $bold = $bold || $node->tagName === 'B';
        $visible = $visible && ! in_array($node->tagName, ['s', 'e', 'i'], true);
    }
    if ($node instanceof DOMText) {
        $length = strlen($node->data);
        $visibleMask .= str_repeat($visible ? '1' : '0', $length);
        $boldMask .= str_repeat($visible && $bold ? '1' : '0', $length);
    }
    foreach ($node->childNodes as $child) {
        boldMasks($child, $bold, $visible, $visibleMask, $boldMask);
    }
}

function restoreBoldNodes(
    DOMNode $node, bool $bold, bool $visible, int &$offset, string $oldVisible, string $oldBold
): void {
    if ($node instanceof DOMElement) {
        $bold = $bold || $node->tagName === 'B';
        $visible = $visible && ! in_array($node->tagName, ['s', 'e', 'i'], true);
    }
    if ($node instanceof DOMText) {
        $text = $node->data;
        $length = strlen($text);
        $startOffset = $offset;
        $offset += $length;
        if (! $visible || $bold || $length === 0) {
            return;
        }
        $document = $node->ownerDocument;
        $fragment = $document->createDocumentFragment();
        $changed = false;
        for ($start = 0; $start < $length; $start = $end) {
            $position = $startOffset + $start;
            $needsBold = $oldVisible[$position] === '1' && $oldBold[$position] === '1';
            $end = $start + 1;
            while ($end < $length) {
                $position = $startOffset + $end;
                if (($oldVisible[$position] === '1' && $oldBold[$position] === '1') !== $needsBold) {
                    break;
                }
                $end++;
            }
            $part = $document->createTextNode(substr($text, $start, $end - $start));
            if ($needsBold) {
                $wrapper = $document->createElement('B');
                $wrapper->appendChild($part);
                $fragment->appendChild($wrapper);
                $changed = true;
            } else {
                $fragment->appendChild($part);
            }
        }
        if ($changed) {
            $node->parentNode->replaceChild($fragment, $node);
        }
        return;
    }
    foreach (iterator_to_array($node->childNodes) as $child) {
        restoreBoldNodes($child, $bold, $visible, $offset, $oldVisible, $oldBold);
    }
}

function preserveBold(string $oldXml, string $newXml, int $postId): string
{
    // PipeTables can interrupt a legacy BBCode bold span at a table boundary.
    $old = new DOMDocument();
    $new = new DOMDocument();
    if (! $old->loadXML($oldXml, LIBXML_NONET) || ! $new->loadXML($newXml, LIBXML_NONET)) {
        throw new RuntimeException("Could not inspect bold formatting in post $postId");
    }
    $oldVisible = $oldBold = $newVisible = $newBold = '';
    boldMasks($old, false, true, $oldVisible, $oldBold);
    boldMasks($new, false, true, $newVisible, $newBold);
    if ($old->textContent !== $new->textContent || strlen($oldVisible) !== strlen($newVisible)) {
        throw new RuntimeException("Could not map bold formatting in post $postId");
    }
    $offset = 0;
    restoreBoldNodes($new, false, true, $offset, $oldVisible, $oldBold);
    $newVisible = $newBold = '';
    boldMasks($new, false, true, $newVisible, $newBold);
    for ($position = 0, $length = strlen($oldVisible); $position < $length; $position++) {
        if ($oldVisible[$position] === '1' && $newVisible[$position] === '1'
            && $oldBold[$position] !== $newBold[$position]) {
            throw new RuntimeException("Reparsing post $postId would change existing bold formatting");
        }
    }
    return $new->saveXML($new->documentElement);
}

function preparePost(Post $post, Formatter $formatter): ?array
{
    if (! $post instanceof CommentPost || ! $post->parsed_content || ! $post->user) {
        throw new RuntimeException("Post {$post->id} must be a nonempty comment with an existing author");
    }
    $oldXml = $post->parsed_content;
    $source = $formatter->unparse($oldXml, $post);
    $newXml = $formatter->parse($source, $post, $post->user);
    preg_match_all('/<TABLE(?:\s|>)/', $oldXml, $oldTables);
    preg_match_all('/<TABLE(?:\s|>)/', $newXml, $newTables);
    if (count($newTables[0]) <= count($oldTables[0])) {
        return null;
    }
    $newXml = preserveMentions($oldXml, $newXml, $post->id);
    $oldTags = semanticTags($oldXml);
    $newTags = semanticTags($newXml);
    if (($oldTags['B[]'] ?? 0) > 0 || ($newTags['B[]'] ?? 0) > 0) {
        $newXml = preserveBold($oldXml, $newXml, $post->id);
    }
    if (Unparser::unparse($newXml) !== Unparser::unparse($oldXml)
        || $formatter->unparse($newXml, $post) !== $source) {
        throw new RuntimeException("Reparsing post {$post->id} changed its source");
    }
    $newTags = semanticTags($newXml);
    foreach ($oldTags as $tag => $count) {
        if (($newTags[$tag] ?? 0) < $count) {
            throw new RuntimeException("Reparsing post {$post->id} would lose existing formatting: $tag");
        }
    }
    return ['post' => $post, 'old' => $oldXml, 'new' => $newXml,
        'oldTables' => count($oldTables[0]), 'newTables' => count($newTables[0])];
}

$run = function () use ($all, $argc, $argv, $formatter, $db): void {
    $posts = $all
        ? Post::query()->where('type', 'comment')->where('content', 'like', '%|%')->orderBy('id')->cursor()
        : [Post::findOrFail($argv[1])];
    $candidates = [];
    $errors = [];
    foreach ($posts as $post) {
        try {
            $candidate = preparePost($post, $formatter);
        } catch (RuntimeException $error) {
            if (! $all) {
                throw $error;
            }
            $errors[] = $error->getMessage();
            continue;
        }
        if ($candidate !== null) {
            $candidates[] = $candidate;
        }
    }
    if ($errors) {
        throw new RuntimeException("No posts were updated:\n".implode("\n", $errors));
    }
    if (! $all && ! $candidates) {
        throw new RuntimeException('Reparsing did not find any additional tables');
    }

    if ($all) {
        $hash = hash_init('sha256');
        foreach ($candidates as $candidate) {
            $post = $candidate['post'];
            hash_update($hash, json_encode([$post->id, $post->user_id,
                hash('sha256', $candidate['old']), hash('sha256', $candidate['new'])], JSON_THROW_ON_ERROR));
        }
        $previewHash = hash_final($hash);
        echo 'Posts with additional tables: '.count($candidates)."\n";
        echo 'Post IDs: '.implode(', ', array_map(fn ($candidate) => $candidate['post']->id, $candidates))."\n";
    } else {
        $candidate = $candidates[0];
        $post = $candidate['post'];
        $previewHash = hash('sha256', $candidate['old']."\0".$candidate['new']);
        echo "Post {$post->id}: {$candidate['oldTables']} -> {$candidate['newTables']} tables\n";
        echo "Before HTML:\n".$formatter->render($candidate['old'], $post)."\n";
        echo "After HTML:\n".$formatter->render($candidate['new'], $post)."\n";
    }

    if ($argc === 2) {
        echo "Preview hash: $previewHash\n";
        echo "Preview only; use --apply PREVIEW_HASH after reviewing and backing up the forum.\n";
        return;
    }
    if (! hash_equals($previewHash, $argv[3])) {
        throw new RuntimeException('Posts or formatter changed since preview; no update was made');
    }
    foreach ($candidates as $candidate) {
        $post = $candidate['post'];
        $updated = $db->table('posts')->where('id', $post->id)->where('type', 'comment')
            ->where('user_id', $post->user_id)->where('content', $candidate['old'])
            ->update(['content' => $candidate['new']]);
        if ($updated !== 1) {
            throw new RuntimeException("Post {$post->id} changed during reparsing; no updates were made");
        }
    }
    echo $all ? "Posts reparsed: ".count($candidates)."\n" : "Post reparsed.\n";
};

if ($argc === 4) {
    $db->transaction(function () use ($db, $run): void {
        if ($db->getDriverName() === 'sqlite') {
            // Reserve the writer before reading, so SQLite can safely update the snapshot.
            $db->table('posts')->whereRaw('1 = 0')->update(['content' => new Expression('content')]);
        }
        $run();
    });
} else {
    $run();
}
