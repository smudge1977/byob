import json

import yaml


SCHEMA_VERSION = 1
LIMITS = {"max_discussions_read": 3, "max_searches": 2, "max_model_rounds": 6}
TOOLS = {"search_discussions", "read_discussion", "reply_to_discussion", "start_discussion"}


def validate_plan(plan):
    if not isinstance(plan, dict) or set(plan) != {
        "version", "prompt", "mission", "steps", "expected_tools", "limits", "success"
    }:
        raise ValueError("Invalid mission plan fields")
    if type(plan["version"]) is not int or plan["version"] != 1:
        raise ValueError("Unsupported mission plan version")
    for key in ("prompt", "mission"):
        if not isinstance(plan[key], str) or not plan[key].strip():
            raise ValueError(f"Mission {key} must be a nonempty string")
    for key in ("steps", "expected_tools"):
        if not isinstance(plan[key], list) or not plan[key] or any(
            not isinstance(item, str) or not item.strip() for item in plan[key]
        ):
            raise ValueError(f"Mission {key} must be a nonempty list of strings")
    if not set(plan["expected_tools"]) <= TOOLS:
        raise ValueError("Mission contains unsupported expected tools")
    if len(plan["expected_tools"]) != len(set(plan["expected_tools"])):
        raise ValueError("Mission expected tools must be unique")
    if not {"search_discussions", "read_discussion"} <= set(plan["expected_tools"]):
        raise ValueError("Mission must include search and read tools")
    if not set(plan["expected_tools"]) & {"reply_to_discussion", "start_discussion"}:
        raise ValueError("Mission must include a posting tool")
    limits = plan["limits"]
    if not isinstance(limits, dict) or set(limits) != set(LIMITS) or any(
        type(limits[key]) is not int or not 1 <= limits[key] <= maximum
        for key, maximum in LIMITS.items()
    ):
        raise ValueError(f"Invalid mission limits; maximums are {LIMITS}")
    if plan["success"] != {"confirmed_post_id": True} or type(plan["success"]["confirmed_post_id"]) is not bool:
        raise ValueError("Mission must require a confirmed post ID")
    return plan


def load_plans(path):
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as error:
        raise ValueError(f"Invalid mission YAML: {error}") from error
    if (
        not isinstance(data, dict) or set(data) != {"schema_version", "missions"}
        or type(data["schema_version"]) is not int or data["schema_version"] != SCHEMA_VERSION
        or not isinstance(data["missions"], list) or not data["missions"]
    ):
        raise ValueError("Invalid or unsupported missions file")
    return [validate_plan(plan) for plan in data["missions"]]


def plan_prompt(plan):
    return (
        f'{plan["prompt"]}\n\nMission plan (adapt to current forum state):\n'
        + json.dumps({key: value for key, value in plan.items() if key != "prompt"}, ensure_ascii=False)
    )
