<?php

use Flarum\Database\Migration;

return Migration::addColumns('byob_runs', [
    'total_run_time_seconds' => ['integer', 'unsigned' => true, 'nullable' => true],
]);
