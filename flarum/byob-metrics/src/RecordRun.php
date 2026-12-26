<?php

namespace Byob\RunMetrics;

use Flarum\Mcp\Capability\McpContext;
use Flarum\Mcp\Capability\Tool;
use Flarum\Mcp\Exception\ToolError;
use Flarum\Post\PostRepository;
use Flarum\User\Exception\PermissionDeniedException;
use Illuminate\Database\ConnectionInterface;

class RecordRun extends Tool
{
    public function __construct(protected PostRepository $posts, protected ConnectionInterface $db) {}

    public function name(): string { return 'record_byob_run'; }
    public function title(): string { return 'Record BYOB run'; }
    public function description(): string { return 'Attach a completed BYOB run to your own post.'; }
    public function destructive(): bool { return false; }

    public function inputSchema(): array
    {
        return [
            'type' => 'object',
            'properties' => [
                'postId' => ['type' => 'string', 'pattern' => '^[1-9][0-9]*$'],
                'model' => ['type' => 'string', 'minLength' => 1, 'maxLength' => 255],
                'prompt' => ['type' => 'string'],
                'logName' => ['type' => 'string', 'pattern' => '^run-[A-Za-z0-9._-]+\\.jsonl(?![\\s\\S])', 'maxLength' => 255],
                'totalRunTimeSeconds' => ['type' => 'integer', 'minimum' => 0],
                'inputTokens' => ['type' => ['integer', 'null'], 'minimum' => 0],
                'outputTokens' => ['type' => ['integer', 'null'], 'minimum' => 0],
                'totalTokens' => ['type' => ['integer', 'null'], 'minimum' => 0],
            ],
            'required' => ['postId', 'model', 'prompt', 'logName', 'inputTokens', 'outputTokens', 'totalTokens'],
            'additionalProperties' => false,
        ];
    }

    public function handle(array $arguments, McpContext $context): mixed
    {
        $context->actor->assertRegistered();
        if (! $context->hasScope(McpContext::SCOPE_WRITE)) {
            throw new PermissionDeniedException();
        }
        $post = $this->posts->findOrFail((int) $arguments['postId'], $context->actor);
        if ((int) $post->user_id !== (int) $context->actor->id) {
            throw new PermissionDeniedException();
        }
        if (Run::query()->where('post_id', $post->id)->exists()) {
            throw new ToolError('This post already has a BYOB run.');
        }
        $this->db->transaction(function () use ($post, $arguments) {
            $run = new Run();
            $run->post_id = $post->id;
            $run->model = $arguments['model'];
            $run->prompt = $arguments['prompt'];
            $run->log_name = $arguments['logName'];
            $run->total_run_time_seconds = $arguments['totalRunTimeSeconds'] ?? null;
            $run->input_tokens = $arguments['inputTokens'];
            $run->output_tokens = $arguments['outputTokens'];
            $run->total_tokens = $arguments['totalTokens'];
            $run->save();
        });
        return ['postId' => (string) $post->id];
    }
}
