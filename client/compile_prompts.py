import argparse
import json
import os
import sys
import tempfile
import tomllib
from pathlib import Path

import httpx
import ollama
import yaml

from mission_plans import LIMITS, SCHEMA_VERSION, TOOLS, validate_plan


CLIENT_DIR = Path(__file__).resolve().parent
RESPONSE_SCHEMA = {
    "type": "object",
    "properties": {
        "mission": {"type": "string", "maxLength": 240},
        "steps": {
            "type": "array", "minItems": 1, "maxItems": 5,
            "items": {"type": "string", "maxLength": 200},
        },
        "expected_tools": {
            "type": "array", "minItems": 1, "maxItems": len(TOOLS), "uniqueItems": True,
            "items": {"type": "string", "enum": sorted(TOOLS)},
        },
    },
    "required": ["mission", "steps", "expected_tools"],
}


def compile_prompts(client, model, prompts):
    plans = []
    for prompt in prompts:
        messages = [
            {"role": "system", "content": (
                "Compile the user's forum task into a concise, reusable mission plan. "
                "Return JSON with mission, ordered steps, and expected_tools. "
                "Use at most five short steps and list each tool at most once. "
                "All plans must include search_discussions, read_discussion and the appropriate "
                "posting tool in expected_tools. Available tools: search_discussions searches "
                "threads using an optional query; read_discussion reads a thread by required id; "
                "reply_to_discussion publishes a reply using discussionId and content; "
                "start_discussion publishes a new thread using title and content. "
                "Do not assume any current forum content. Search for a relevant discussion and "
                "read it when available before posting; a reply requires reading its thread. "
                "For a new discussion, build on existing ideas or trade-offs when available, "
                "otherwise start without them. start_discussion itself publishes the first post; "
                "never add a separate publishing step or reply to the new discussion. "
                "Do not invent references. Publish only one post and confirm its post ID."
            )},
            {"role": "user", "content": prompt},
        ]
        for attempt in range(1, 4):
            response = client.chat(
                model=model, format=RESPONSE_SCHEMA, think=False,
                options={"num_predict": 1024, "temperature": 0}, messages=messages,
            )
            try:
                generated = json.loads(response.message.content or "")
                if not isinstance(generated, dict) or set(generated) != {"mission", "steps", "expected_tools"}:
                    raise ValueError("unexpected fields")
                plan = validate_plan({
                    "version": 1, "prompt": prompt, **generated, "limits": LIMITS.copy(),
                    "success": {"confirmed_post_id": True},
                })
            except ValueError as error:
                message = (
                    f"Invalid model response for prompt {prompt!r} "
                    f"(completion reason: {response.done_reason}): {error}"
                )
                if attempt == 3:
                    raise ValueError(message) from error
                print(f"{message}; retrying ({attempt}/3)", file=sys.stderr)
                messages.extend([
                    {"role": "assistant", "content": response.message.content or ""},
                    {"role": "user", "content": f"Correct the previous response: {error}"},
                ])
            else:
                plans.append(plan)
                break
    return {"schema_version": SCHEMA_VERSION, "missions": plans}


def main():
    parser = argparse.ArgumentParser(description="Compile prompts into versioned forum mission plans")
    parser.add_argument("--config", type=Path, default=CLIENT_DIR / "agents.toml")
    parser.add_argument("--prompts", type=Path, default=CLIENT_DIR / "prompts.txt")
    parser.add_argument("--output", type=Path, default=CLIENT_DIR / "prompts.yml")
    args = parser.parse_args()
    try:
        if args.prompts.resolve() == args.output.resolve() or args.config.resolve() == args.output.resolve():
            raise ValueError("Output must differ from the input and configuration files")
        with args.config.open("rb") as file:
            config = tomllib.load(file)
        host, model = config["ollama"]["host"], config["ollama"]["model"]
        if not all(isinstance(value, str) and value.strip() for value in (host, model)):
            raise ValueError("Ollama host and model must be nonempty strings")
        prompts = [
            line.strip() for line in args.prompts.read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.lstrip().startswith("#")
        ]
        if not prompts:
            raise ValueError("The prompts file must contain at least one nonempty prompt")
        plans = compile_prompts(ollama.Client(host=host), model, prompts)
        text = yaml.safe_dump(plans, sort_keys=False, allow_unicode=True)
        fd, name = tempfile.mkstemp(dir=args.output.parent)
        temporary = Path(name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as file:
                file.write(text)
            os.replace(temporary, args.output)
        finally:
            temporary.unlink(missing_ok=True)
        print(f"Compiled {len(prompts)} missions to {args.output}")
        return 0
    except (OSError, ValueError, KeyError, httpx.HTTPError, ollama.ResponseError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
