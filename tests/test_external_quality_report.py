"""The packet guides a manual coverage review, independent of validation and import."""
import io
import json
import subprocess
import sys
import zipfile

import pytest

from ctrltea import authoring, sources, store
from ctrltea.providers import Providers


FIRST = r"لنظام تحكم ذي تغذية راجعة سالبة ووحدوية، تابع المسار الأمامي \(G(s)=\frac{4}{s+2}\). (أ) أوجد تابع التحويل للحلقة المغلقة."
SECOND = "(ب) حدّد قطب الحلقة المغلقة."
QUESTION = FIRST + " " + SECOND


@pytest.fixture
def control_packet(lecture, tmp_path):
    lid = lecture[1]["id"]
    text = QUESTION + "\fصفحة مستبعدة من الجرد."
    sid = sources.register(lid, "control.txt", text.encode(), role="primary")["id"]
    sources.extract(sid)
    sources.update_page(sid, 2, None, True)
    _, raw = authoring.packet(lid)
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        archive.extractall(tmp_path)
    manifest = json.loads((tmp_path / "manifest.json").read_text(encoding="utf-8"))
    pages = manifest["sources"][0]["pages"]
    assert [p["page"] for p in pages] == [1]
    page = (tmp_path / pages[0]["file"]).read_text(encoding="utf-8")
    assert page == QUESTION

    def candidate(problem):
        block = {
            "id": "q1", "kind": "exercise", "problem": problem, "verbatim": True,
            "refs": [{"source_id": sid, "page": 1, "quote": problem}],
        }
        result = {
            "run_id": manifest["run_id"],
            "sections": [{"id": "s1", "title": "التحكم", "blocks": [block], "complete": False}],
        }
        provider = Providers(author=lambda request: json.dumps(result))
        return provider.propose(manifest, {"pages": {sid: {"1": page}}})

    return candidate


def test_packet_links_one_blank_report_template(control_packet, tmp_path):
    template = "references/quality-report-template.md"
    assert (tmp_path / template).read_bytes() == (authoring.SKILL_DIR / template).read_bytes()
    for name in ("START-HERE.txt", "instructions.txt"):
        instructions = (tmp_path / name).read_text(encoding="utf-8")
        assert template in instructions and "quality-report.md" in instructions
    assert not (tmp_path / "quality-report.md").exists()
    body = (tmp_path / template).read_text(encoding="utf-8")
    for term in ("run_id", "إصدار التعليمات", "جرد المطالب", "من المصدر إلى النتيجة",
                 "من النتيجة إلى المصدر", "المطابقة يدوية", "مفقود", "تجربة الاستيراد",
                 "رمز الخروج", "valid=true", "ctrltea.models", "jsonschema", "pydantic", "Pandoc"):
        assert term in body


def test_page_reference_and_valid_structure_do_not_prove_branch_coverage(
    control_packet, tmp_path, lecture, client
):
    full = control_packet(QUESTION)
    # Keep the same page and a literal excerpt, but drop the second request.
    partial = control_packet(QUESTION.removesuffix(" " + SECOND))
    original = full["sections"][0]["blocks"][0]
    shortened = partial["sections"][0]["blocks"][0]
    assert SECOND in original["problem"] and SECOND not in shortened["problem"]
    assert shortened["refs"] == [dict(original["refs"][0], quote=FIRST)]
    lid = lecture[1]["id"]
    preview = authoring.proposal(lid, partial)
    checks = preview["checks"]
    assert checks["covered_pages"] == checks["source_pages"] == 1
    for result in (full, partial):
        (tmp_path / "result.json").write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
        check = subprocess.run(
            [sys.executable, "validate_result.py", "result.json",
             "--schema", "schema.json", "--manifest", "manifest.json"],
            cwd=tmp_path, text=True, capture_output=True,
        )
        assert check.returncode == 0, check.stdout + check.stderr
        assert json.loads(check.stdout)["valid"] is True

    # Reproduce the separate import check recorded in the filled sample report.
    saved = client.post(
        f"/api/lectures/{lid}/authoring/import",
        json={"result": partial, "revision": preview["revision"]},
    )
    assert saved.status_code == 200, saved.text
    persisted = store.lecture(lid)
    assert persisted["revision"] == preview["revision"] + 1
    section = persisted["document"]["sections"][0]
    assert section["complete"] is False
    assert section["blocks"][0]["problem"] == FIRST


def test_import_rejects_embedded_report_and_accepts_result_alone(client, lecture, control_packet):
    lid = lecture[1]["id"]
    url = f"/api/lectures/{lid}/authoring/import"
    result = control_packet(QUESTION)
    before = store.lecture(lid)
    bad = dict(result, quality_report="تقرير داخل النتيجة")
    rejected = client.post(url, json={"result": bad, "revision": before["revision"]})
    assert rejected.status_code == 422
    assert "run_id" in rejected.json()["message"] and "sections" in rejected.json()["message"]
    assert store.lecture(lid) == before
    saved = client.post(url, json={"result": result, "revision": before["revision"]})
    assert saved.status_code == 200
    assert store.lecture(lid)["document"]["sections"][0]["blocks"][0]["problem"] == QUESTION
