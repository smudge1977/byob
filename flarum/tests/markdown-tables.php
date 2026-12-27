<?php

use Flarum\Formatter\Formatter;
use Flarum\Post\CommentPost;
use Flarum\User\User;
use s9e\TextFormatter\Configurator;
use s9e\TextFormatter\Unparser;

$site = require 'site.php';
$container = $site->bootApp()->getContainer();
$formatter = $container->make(Formatter::class);

$table = "| Name | Value |\n| --- | ---: |\n| **Alpha** | 42 |";
$source = "Before\n\n$table\n\nAfter";
$xml = $formatter->parse($source);
$html = $formatter->render($xml);
if (! str_contains($html, '<table>') || ! str_contains($html, '<th>')
    || ! str_contains($html, '<strong>Alpha</strong>') || ! str_contains($html, 'text-align:right')) {
    throw new RuntimeException('Markdown table did not render with formatting and alignment');
}
if (Unparser::unparse($xml) !== $source) {
    throw new RuntimeException('Markdown table did not round-trip');
}

$oldConfig = new Configurator();
$oldConfig->Litedown;
$oldXml = $oldConfig->finalize()['parser']->parse($source);
if (str_contains($oldXml, '<TABLE>')) {
    throw new RuntimeException('Old formatter unexpectedly parsed the table');
}
$reparsed = $formatter->parse(Unparser::unparse($oldXml));
if (! str_contains($formatter->render($reparsed), '<table>')) {
    throw new RuntimeException('Existing post did not render as a table after reparsing');
}
$post = new CommentPost();
$post->setParsedContentAttribute($oldXml);
$actor = User::findOrFail(1);
$post->revise($source, $actor);
if ($post->parsed_content !== $oldXml) {
    throw new RuntimeException('Unchanged post was unexpectedly reparsed');
}
$post->revise($source.'!', $actor);
if (! str_contains($post->formatContent(), '<table>') || $post->content !== $source.'!') {
    throw new RuntimeException('Edited post was not reparsed with its content preserved');
}

$code = "```\n$table\n```";
if (str_contains($formatter->render($formatter->parse($code)), '<table>')) {
    throw new RuntimeException('A table inside a code block was rendered');
}

echo "Markdown table integration passed\n";
