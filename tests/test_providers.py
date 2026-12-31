"""Contract checks use local functions only, with no network or credentials."""
import json
from pathlib import Path

import pytest

from ctrltea.author_validation import AuthoringValidationError
from ctrltea.models import Block, Figure, Reference

REVIEW = Path(__file__).parents[1] / "tools/academic_quality/vendor/ctrltea-lecture-reviewer"


def test_media_pipeline_and_unconfigured_asr():
    from ctrltea.providers import Providers, Transcriber
    with pytest.raises(ValueError):
        Providers().transcribe("asr", b"sample")
    asr = Transcriber(lambda audio: audio.decode(), preprocess=lambda data: data[2:],
                      postprocess=str.strip)
    assert Providers(asr=asr).transcribe("asr", b"xx text ") == "text"


def test_agent_scopes_schema_prompt_and_source_evidence():
    from ctrltea.providers import Providers
    manifest = {"run_id": "job", "tasks": [{"section_id": "s"}],
                "sources": [{"source_id": "src", "pages": [{"page": 1}]}]}
    data = {"pages": {"src": {"1": "نص ديناميكي"}}}
    block = {"id": "b", "kind": "note", "text": "نص", "refs": [
        {"source_id": "src", "page": 1, "quote": "نص"}]}
    result = {"run_id": "job", "sections": [{"id": "s", "title": "عنوان", "blocks": [block]}]}

    def author(request):
        assert "نص ديناميكي" not in request.system
        assert request.context["pages"] == data["pages"]
        assert request.schema["properties"]["run_id"]["const"] == "job"
        return json.dumps(result)

    pipeline = Providers(author=author)
    assert pipeline.propose(manifest, data) == result
    block["refs"][0]["quote"] = "غير موجود"
    with pytest.raises(ValueError):
        pipeline.propose(manifest, data)
    block["issue_resolved"] = True
    with pytest.raises(AuthoringValidationError):
        pipeline.propose(manifest, data)


def test_final_check_rejects_human_decisions_and_wrong_snapshot():
    from ctrltea.providers import Providers
    report = json.loads((REVIEW / "examples/insufficient.json").read_text())
    sha = report["assessment"]["document"]["sha256"]
    pipeline = Providers(final_check=lambda request: json.dumps(report))
    assert pipeline.review({}, sha) == report
    with pytest.raises(ValueError):
        pipeline.review({}, "0" * 64)
    report["human_events"] = [{}]
    with pytest.raises(ValueError):
        pipeline.review({}, sha)


def test_figure_pipeline_uses_local_renderer(client):
    from ctrltea.providers import Providers
    block = Block(kind="figure", figure=Figure(kind="step"), refs=[Reference(source_id="src")])
    svg, png = Providers().svg(block, "olive")
    assert b"<svg" in svg.read_bytes() and png.read_bytes().startswith(b"\x89PNG")
