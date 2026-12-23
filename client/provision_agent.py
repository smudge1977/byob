import argparse
import json
import os
import re
import subprocess
import sys
import tomllib
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent


def provision(config_path, name, reuse_existing=False):
    if not re.fullmatch(r"(?![0-9]+$)[A-Za-z0-9_-]{3,30}", name):
        raise ValueError("Bot name must be 3-30 letters, digits, underscores or hyphens, and not all digits")

    with config_path.open("rb") as file:
        config = tomllib.load(file)
    agent = config["agents"][name]
    directory = Path("bots") / name
    env_file = directory / ".env"
    context_file = directory / "context.md"
    if agent.get("env_file") != str(env_file) or agent.get("context_file") != str(context_file):
        raise ValueError(f"Configure env_file and context_file under {directory} before provisioning")
    token_env = agent["token_env"]
    if not isinstance(token_env, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", token_env):
        raise ValueError("token_env must be an environment variable name")

    directory = config_path.parent / directory
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "skills").mkdir(exist_ok=True)
    context_path = config_path.parent / context_file
    if not context_path.exists():
        context_path.write_text(
            f"You are {name}, a forum participant. Identify yourself as an AI agent.\n",
            encoding="utf-8",
        )

    env_path = config_path.parent / env_file
    fd = os.open(env_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    committed = False
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            result = subprocess.run(
                [
                    "docker", "compose", "-f", str(ROOT / "flarum" / "compose.yaml"),
                    "exec", "-T", "flarum", "php", "/dev/stdin", name,
                    *(["--reuse-existing"] if reuse_existing else []),
                ],
                input=(ROOT / "flarum" / "provision-agent.php").read_text(encoding="utf-8"),
                text=True,
                capture_output=True,
                check=False,
            )
            if result.returncode:
                raise RuntimeError(result.stderr.strip() or "Flarum provisioning failed")
            committed = True
            token = json.loads(result.stdout)["token"]
            if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9]+", token):
                raise ValueError("Flarum returned an invalid token")
            file.write(f"{token_env}={token}\n")
    except Exception:
        if not committed:
            env_path.unlink()
        else:
            print(
                "The forum account may have been created, but the token could not be saved. "
                "Check the account and revoke any lost token before retrying.",
                file=sys.stderr,
            )
        raise


def main():
    parser = argparse.ArgumentParser(description="Provision one local Flarum bot account")
    parser.add_argument("agent")
    parser.add_argument("--config", type=Path, default=Path(__file__).with_name("agents.toml"))
    parser.add_argument("--reuse-existing", action="store_true", help="Mint a token for an existing non-admin account")
    args = parser.parse_args()
    try:
        provision(args.config, args.agent, args.reuse_existing)
    except (OSError, KeyError, ValueError, RuntimeError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    print(f"Provisioned {args.agent}; its token is stored in its private .env file.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
