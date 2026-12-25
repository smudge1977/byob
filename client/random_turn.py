import argparse
import json
import random
import subprocess
import sys
import tomllib
from pathlib import Path

from mission_plans import load_plans


CLIENT_DIR = Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser(description="Run a random bot with a random opening prompt")
    parser.add_argument("--config", type=Path, default=CLIENT_DIR / "agents.toml")
    parser.add_argument("--prompts", type=Path, default=CLIENT_DIR / "prompts.txt")
    args = parser.parse_args()

    try:
        with args.config.open("rb") as file:
            config = tomllib.load(file)
        agents = config.get("agents")
        if not isinstance(agents, dict) or not agents:
            raise ValueError("The configuration must contain at least one agent")
        for name, agent in agents.items():
            if not isinstance(agent, dict) or not isinstance(agent.get("random_enabled", True), bool):
                raise ValueError(f"Agent {name!r} must have a boolean random_enabled setting")
        eligible_agents = [name for name, agent in agents.items() if agent.get("random_enabled", True)]
        if not eligible_agents:
            raise ValueError("The configuration must contain at least one agent enabled for random turns")
        compiled = args.prompts.suffix.lower() in {".yml", ".yaml"}
        prompts = load_plans(args.prompts) if compiled else [
            line.strip() for line in args.prompts.read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.lstrip().startswith("#")
        ]
        if not prompts:
            raise ValueError("The prompts file must contain at least one nonempty prompt")
        agent = random.choice(eligible_agents)
        selected = random.choice(prompts)
        prompt = selected["prompt"] if compiled else selected
        print(f"Selected agent: {agent}\nOpening prompt: {prompt}", file=sys.stderr, flush=True)
        command = [
            sys.executable, str(CLIENT_DIR / "byob.py"), "--config", str(args.config.resolve()),
            "--autonomous",
        ]
        if compiled:
            command.extend(["--mission-json", json.dumps(selected, ensure_ascii=False)])
        command.extend([agent, prompt])
        return subprocess.run(command, check=False).returncode
    except (OSError, ValueError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
