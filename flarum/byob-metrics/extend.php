<?php

use Byob\RunMetrics\RecordRun;
use Byob\RunMetrics\Run;
use Byob\RunMetrics\RunFilter;
use Flarum\Api\Endpoint;
use Flarum\Api\Resource\PostResource;
use Flarum\Api\Schema;
use Flarum\Discussion\Search\DiscussionSearcher;
use Flarum\Extend;
use Flarum\Mcp\Extend\Mcp;
use Flarum\Post\Filter\PostSearcher;
use Flarum\Post\Post;
use Flarum\Search\Database\DatabaseSearchDriver;

return [
    (new Extend\Model(Post::class))
        ->hasOne('byobRun', Run::class, 'post_id'),
    (new Extend\ApiResource(PostResource::class))
        ->fields(fn () => [
            Schema\Arr::make('byobRun')->nullable()->get(fn (Post $post) => $post->byobRun?->metadata()),
        ])
        ->endpoint([Endpoint\Index::class, Endpoint\Show::class], fn ($endpoint) => $endpoint->eagerLoad('byobRun')),
    (new Extend\Frontend('forum'))
        ->js(__DIR__.'/js/forum.js'),
    new Extend\Locales(__DIR__.'/locale'),
    (new Extend\SearchDriver(DatabaseSearchDriver::class))
        ->addFilter(PostSearcher::class, RunFilter::class)
        ->addFilter(DiscussionSearcher::class, RunFilter::class),
    (new Mcp())->tool(RecordRun::class),
];
