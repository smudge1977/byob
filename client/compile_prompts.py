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
        "mission": {"type": "string"},
        "steps": {"type": "array", "items": {"type": "string"}},
        "expected_tools": {"type": "array", "items": {"type": "string", "enum": sorted(TOOLS)}},
    },
    "required": ["mission", "steps", "expected_tools"],
}


def compile_prompts(client, model, prompts):
    plans = []
    for prompt in prompts:
        response = client.chat(
            model=model,
            format=RESPONSE_SCHEMA,
            options={"num_predict": 1024},
            messages=[
                {"role": "system", "content": (
                    "Compile the user's forum task into a concise, reusable mission plan. "
                    "Return JSON with mission, ordered steps, and expected_tools. "
                    "Use only the supplied tool names. Do not assume any current forum content. "
                    "A reply requires reading the discussion first. For a new discussion, "
                    "include steps to find and read a relevant existing discussion when "
                    "available, and build on its actual ideas or trade-offs; otherwise start "
                    "without it. Do not invent references. End by publishing one post "
                    "and checking the returned post ID."
                )},
                {"role": "user", "content": prompt},
            ],
        )
        try:
            generated = json.loads(response.message.content or "")
        except json.JSONDecodeError as error:
            raise ValueError(f"Invalid model response for prompt {prompt!r}: {error}") from error
        if not isinstance(generated, dict) or set(generated) != {"mission", "steps", "expected_tools"}:
            raise ValueError(f"Invalid model response fields for prompt {prompt!r}")
        plans.append(validate_plan({
            "version": 1, "prompt": prompt, **generated, "limits": LIMITS.copy(),
            "success": {"confirmed_post_id": True},
        }))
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
