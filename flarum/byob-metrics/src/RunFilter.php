<?php

namespace Byob\RunMetrics;

use Flarum\Discussion\Discussion;
use Flarum\Post\Post;
use Flarum\Search\Filter\FilterInterface;
use Flarum\Search\SearchState;
use Tobyz\JsonApiServer\Exception\BadRequestException;

class RunFilter implements FilterInterface
{
    public function getFilterKey(): string
    {
        return 'byob';
    }

    public function filter(SearchState $state, string|array $value, bool $negate): void
    {
        if (! is_string($value)) {
            throw new BadRequestException('The BYOB filter must be a JSON object.');
        }
        try {
            $criteria = json_decode($value, false, 16, JSON_THROW_ON_ERROR);
        } catch (\JsonException $error) {
            throw new BadRequestException('The BYOB filter must be a JSON object.');
        }
        if (! is_object($criteria)) {
            throw new BadRequestException('Invalid BYOB filter.');
        }
        $criteria = (array) $criteria;
        if (array_diff(array_keys($criteria), ['model', 'prompt', 'minTokens', 'maxTokens'])) {
            throw new BadRequestException('Invalid BYOB filter.');
        }
        foreach (['model', 'prompt'] as $key) {
            if (isset($criteria[$key]) && ! is_string($criteria[$key])) {
                throw new BadRequestException('Invalid BYOB text filter.');
            }
        }
        foreach (['minTokens', 'maxTokens'] as $key) {
            if (isset($criteria[$key]) && (! is_int($criteria[$key]) || $criteria[$key] < 0)) {
                throw new BadRequestException('Invalid BYOB token filter.');
            }
        }
        if (isset($criteria['minTokens'], $criteria['maxTokens']) && $criteria['minTokens'] > $criteria['maxTokens']) {
            throw new BadRequestException('Minimum tokens cannot exceed maximum tokens.');
        }

        $posts = Post::query()->whereVisibleTo($state->getActor())
            ->join('byob_runs', 'byob_runs.post_id', '=', 'posts.id');
        if (isset($criteria['model']) && $criteria['model'] !== '') {
            $posts->where('byob_runs.model', $criteria['model']);
        }
        if (isset($criteria['prompt']) && $criteria['prompt'] !== '') {
            $text = str_replace(['!', '%', '_'], ['!!', '!%', '!_'], $criteria['prompt']);
            $posts->whereRaw("byob_runs.prompt LIKE ? ESCAPE '!'", ['%'.$text.'%']);
        }
        if (isset($criteria['minTokens'])) {
            $posts->where('byob_runs.total_tokens', '>=', $criteria['minTokens']);
        }
        if (isset($criteria['maxTokens'])) {
            $posts->where('byob_runs.total_tokens', '<=', $criteria['maxTokens']);
        }
        $discussion = $state->getQuery()->getModel() instanceof Discussion;
        $state->getQuery()->whereIn(
            $discussion ? 'discussions.id' : 'posts.id',
            $posts->select($discussion ? 'posts.discussion_id' : 'posts.id'),
            'and',
            $negate
        );
    }
}
