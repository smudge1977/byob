<?php

namespace Byob\RunMetrics;

use Flarum\Database\AbstractModel;

class Run extends AbstractModel
{
    protected $table = 'byob_runs';
    protected $primaryKey = 'post_id';
    public $timestamps = false;
    protected $casts = [
        'input_tokens' => 'integer',
        'output_tokens' => 'integer',
        'total_tokens' => 'integer',
        'total_run_time_seconds' => 'integer',
    ];

    public function metadata(): array
    {
        return [
            'model' => $this->model,
            'prompt' => $this->prompt,
            'logName' => $this->log_name,
            'inputTokens' => $this->input_tokens,
            'outputTokens' => $this->output_tokens,
            'totalTokens' => $this->total_tokens,
            'totalRunTimeSeconds' => $this->total_run_time_seconds,
        ];
    }
}
