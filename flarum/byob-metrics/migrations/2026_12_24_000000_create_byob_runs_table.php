<?php

use Flarum\Database\Migration;
use Illuminate\Database\Schema\Blueprint;

return Migration::createTable('byob_runs', function (Blueprint $table) {
    $table->unsignedInteger('post_id')->primary();
    $table->string('model');
    $table->text('prompt');
    $table->string('log_name');
    $table->unsignedBigInteger('input_tokens')->nullable();
    $table->unsignedBigInteger('output_tokens')->nullable();
    $table->unsignedBigInteger('total_tokens')->nullable();
    $table->foreign('post_id')->references('id')->on('posts')->onDelete('cascade');
});
