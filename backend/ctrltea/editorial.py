from pathlib import Path

HERE = Path(__file__).parent
REFERENCES = HERE / "skills/ctrltea-lecture-authoring/references"


def prompt(name):
    return (HERE / "prompts" / f"{name}-v2.txt").read_text(encoding="utf-8").strip()


def lecture_guidance():
    """Shared by the system prompt and the external packet's editorial-v2.txt."""
    return "\n\n".join(prompt(name) for name in ("academic", "reference", "subject", "diagram"))


def author_rules():
    parts = [lecture_guidance()]
    for name in ("academic-writing", "math-authoring", "tables-code"):
        parts.append((REFERENCES / f"{name}.md").read_text(encoding="utf-8"))
    return "\n\n".join([*parts, prompt("contract")])
