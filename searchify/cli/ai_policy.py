"""Render only allowlisted policy labels, never raw settings or credentials."""

from searchify.cli.output import line, literal, table


def render(snapshot):
    policy = snapshot.get("ai_policy")
    if policy is None:
        return
    line("Global AI policy: " + policy["global_policy"])
    line("Cloud AI access: " + policy["cloud_access"])
    table("AI roles", ["AI role", "Provider", "Mode", "Availability"], policy["roles"])
    for directory in snapshot.get("directories", []):
        mode = directory["rules"].get("ai", "inherit")
        line(f"Directory AI policy: {literal(directory['path'])} | {mode}")
    line("Local-only restrictions also apply to nested registered directories.")
