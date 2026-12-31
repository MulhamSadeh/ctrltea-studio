"""Run on the source checkout without the private lecture fixtures."""
import io
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import zipfile

import httpx
from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]


def exercise(page, api, base, out):
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    button = lambda name: page.get_by_role("button", name=name, exact=True)
    page.goto(base)
    button("مقرر جديد").click()
    page.get_by_label("اسم المقرر", exact=True).fill("نظم التحكم")
    button("حفظ المقرر").click()
    button("محاضرة جديدة").click()
    page.get_by_label("عنوان المحاضرة").fill("مراجعة الإشارات")
    button("إنشاء المحاضرة").click()
    expect(page.locator(".source-layout")).to_be_visible()
    cid = api.get("/api/courses").json()[0]["id"]
    row = api.get(f"/api/courses/{cid}/lectures").json()[0]
    path = "/api/lectures/" + row["id"]
    source = api.post(path + "/sources", files={"file": ("sample.txt", "إشارة دخل".encode())})
    sid = source.raise_for_status().json()["source"]["id"]
    doc = api.get(path).json()["document"]
    doc["sections"] = [{"id": "s", "title": "المدخل والخرج", "blocks": [
        {"id": "a", "kind": "explanation", "text": "إشارة دخل", "issue": "راجع التسمية",
         "correction": "راجع المصدر", "refs": [{"source_id": sid, "page": 1, "quote": "إشارة دخل"}]},
        {"id": "b", "kind": "note", "text": "Output signal", "issue": "تدقيق"},
        {"id": "q", "kind": "equation", "latex": r"y(t)=\frac{x(t)}{2}"},
        {"id": "t", "kind": "table", "headers": ["المتغير", "Symbol"], "rows": [["الدخل", "x"]]},
    ]}]
    api.put(path, json={"document": doc, "revision": 0}).raise_for_status()
    page.reload()
    expect(page.locator(".source-layout")).to_be_visible()
    field = page.get_by_label("النص المصحح")
    expect(field).to_have_value("إشارة دخل", timeout=20000)
    field.fill("إشارة دخل مصحّحة")
    page.locator("nav button").nth(3).click()
    expect(page.locator(".block")).to_have_count(4)
    assert api.get("/api/sources/" + sid + "/pages").json()[0]["corrected"] == "إشارة دخل مصحّحة"
    page.screenshot(path=out / "editor.png")
    page.get_by_text("قراءة سريعة", exact=True).click()
    page.screenshot(path=out / "reading.png")
    expect(page.locator(".katex").first).to_be_visible()
    assert page.locator(".math").first.evaluate("n => getComputedStyle(n).direction") == "ltr"
    print("directions", page.locator(".block-reader p").evaluate_all("ns=>ns.map(n=>getComputedStyle(n).direction)"))
    page.set_viewport_size({"width": 390, "height": 844})
    page.screenshot(path=out / "phone.png", full_page=True)
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    expect(button("المحرر")).to_be_visible()
    assert page.locator(".block-reader p").evaluate_all("ns=>ns.map(n=>getComputedStyle(n).direction)") == ["rtl", "ltr"]
    expect(page.get_by_role("cell", name="x")).to_be_visible()
    page.set_viewport_size({"width": 1280, "height": 900})
    button("تحرير المحتوى").click()
    button("تخطّي").first.click()
    button("تصحيح").first.click()
    expect(page.get_by_label("المحتوى العلمي").nth(1)).to_be_focused()
    button("قبول المراجعة").first.click()
    button("تراجع").click()
    expect(button("قبول المراجعة")).to_have_count(1)
    button("إعادة التعديل").click()
    button("حفظ الآن").click()
    expect(page.get_by_text("كل التعديلات محفوظة", exact=True)).to_be_visible()
    saved = api.get(path).json()["document"]["sections"][0]["blocks"]
    assert not saved[0]["issue_resolved"] and saved[1]["issue_resolved"]
    assert saved[1]["text"] == "Output signal"
    with page.expect_download() as downloaded:
        button("إعادة التأليف").first.click()
    with zipfile.ZipFile(downloaded.value.path()) as packet:
        assert json.loads(packet.read("block-target.json"))["block_id"] == "a"
        scope = json.loads(packet.read("current.json"))
        result = {"run_id": json.loads(packet.read("manifest.json"))["run_id"], "sections": scope["sections"]}
    result["sections"][0]["blocks"][0]["text"] = "إشارة دخل مصحّحة"
    button("التأليف").click()
    upload = page.locator('input[accept=".json"]')
    upload.set_input_files({"name":"result.json", "mimeType":"application/json", "buffer": b"{"})
    expect(page.locator(".validation-errors")).to_be_visible()
    upload.set_input_files({"name":"result.json", "mimeType":"application/json",
                            "buffer":json.dumps(result).encode()})
    expect(page.locator(".changes").get_by_text("إشارة دخل مصحّحة", exact=True)).to_be_visible()
    button("اعتماد الاستيراد في المحرر").click()
    expect(page.locator(".block")).to_have_count(4)
    changed = api.get(path).json()["document"]["sections"][0]["blocks"]
    assert changed[0]["text"] == "إشارة دخل مصحّحة" and changed[1:] == saved[1:]
    button("المعاينة والتصدير").click()
    button("تجهيز Word وPDF").click()
    expect(page.get_by_alt_text("معاينة الصفحة 1")).to_be_visible(timeout=90000)
    for name in ("Word", "PDF"):
        with page.expect_download() as result:
            page.get_by_role("link", name=name, exact=True).first.click()
        data = result.value.path().read_bytes()
        if name == "Word":
            assert "word/document.xml" in zipfile.ZipFile(io.BytesIO(data)).namelist()
        else:
            assert data.startswith(b"%PDF")
    page.screenshot(path=out / "export.png")
    assert not errors, errors


def run(out, scenario=exercise):
    out.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory() as temp, socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        sock.close()
        base = f"http://127.0.0.1:{port}"
        env = dict(os.environ, CTRLTEA_DATA_DIR=temp, CTRLTEA_AUTH_MODE="local", CTRLTEA_DB_BACKEND="sqlite")
        with (out / "server.log").open("w") as log, httpx.Client(base_url=base, trust_env=False) as api:
            server = subprocess.Popen(
                [sys.executable, "-m", "uvicorn", "ctrltea.api:app", "--host", "127.0.0.1", "--port", str(port)],
                cwd=ROOT, env=dict(env, PYTHONPATH=str(ROOT / "backend")), stdout=log, stderr=log,
            )
            try:
                for _ in range(120):
                    try:
                        if api.get("/api/health").is_success:
                            break
                    except httpx.ConnectError:
                        pass
                    time.sleep(.15)
                else:
                    raise RuntimeError("Server startup failed. See server.log")
                with sync_playwright() as pw:
                    browser = pw.chromium.launch(executable_path=os.getenv("CHROMIUM_EXECUTABLE_PATH") or shutil.which("chromium"))
                    scenario(browser.new_page(viewport={"width": 1280, "height": 900}), api, base, out)
                    browser.close()
            finally:
                server.terminate()
                try:
                    server.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    server.kill()
                    server.wait()
    assert "Traceback" not in (out / "server.log").read_text(encoding="utf-8")
    print("Local browser workflow passed")


if __name__ == "__main__":
    run(Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "output/local")
