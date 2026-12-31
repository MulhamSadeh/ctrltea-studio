"""Study workflow in a temporary local workspace. No external API required."""
from pathlib import Path
import sys
from playwright.sync_api import expect
from e2e_local import run


def study(page, api, base, out):
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    button = lambda name: page.get_by_role("button", name=name, exact=True)
    label = lambda name: page.get_by_label(name, exact=True)
    course = api.post("/api/courses", json={"name":"الإشارات والنظم"}).raise_for_status().json()
    for i,title in enumerate(["الزمن الدوري","تحليل الإشارات"], 1):
        row = api.post("/api/courses/"+course["id"]+"/lectures", json={"title":title}).raise_for_status().json()
        url = "/api/lectures/"+row["id"]
        doc = api.get(url).json()["document"]
        doc.update(number=str(i), sections=[
            {"id":"start","title":"تمهيد","blocks":[{"id":"intro","kind":"note","text":title}]},
            {"id":"core","title":"التردّد والزمن الدوري","complete":True,"blocks":[
                {"id":"a","kind":"definition","text":"التردّد عدد الدورات في وحدة الزمن."},
                {"id":"b","kind":"equation","latex":r"T=\frac{1}{f}","text":"بشرط أن يكون التردد موجبًا."},
                {"id":"c","kind":"exercise","problem":"احسب الزمن الدوري.","givens":"f = 2 Hz","result":"0.5 s"},
                {"id":"d","kind":"explanation","text":"Periodic signal" if i==2 else "إشارة دورية."}]}])
        api.put(url,json={"document":doc,"revision":0}).raise_for_status()
    initial = api.get(url).json()["document"]
    page.goto(base)
    page.set_default_timeout(5000)
    button("المكتبة").click()
    label("بحث في المكتبة").fill("periodic")
    expect(page.locator(".book-row")).to_have_count(1)
    label("بحث في المكتبة").fill("")
    expect(page.locator(".book-row")).to_have_count(2)
    page.set_viewport_size({"width":320,"height":740})
    expect(page.locator(".sample").first).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.set_viewport_size({"width":1280,"height":900})
    label("تحديد تحليل الإشارات").check()
    label("تحديد الزمن الدوري").check()
    button("إنشاء ملخص").click()
    expect(page.locator(".study-note")).to_have_count(8)
    button("المحاضرات").click()
    button("مسح التحديد").click()
    button("معاينة تحليل الإشارات").click()
    label("نطاق المحاضرة").select_option("core")
    label("الغرض").select_option("exam")
    label("مستوى التلخيص").select_option("brief")
    page.screenshot(path=out/"library.png")
    button("إنشاء ملخص").click()
    expect(page.locator(".study-note")).to_have_count(4)
    expect(page.locator(".katex").first).to_be_visible()
    answer = page.get_by_text("0.5 s",exact=True)
    expect(answer).to_be_hidden()
    page.get_by_text("إظهار الحل",exact=True).click()
    expect(answer).to_be_visible()
    page.screenshot(path=out/"review.png",full_page=True)
    button("تحرير الملخص").click()
    label("عنوان الملخص").fill("مراجعتي")
    label("ملاحظة 1").fill("ملاحظة خاصة")
    page.reload()
    button("الملخصات").click()
    page.locator(".saved-row").first.click()
    expect(label("ملاحظة 1")).to_have_value("ملاحظة خاصة")
    button("اعتماد الملخص").click()
    expect(button("فتح مراجعتي")).to_be_visible()
    page.reload()
    button("الملخصات").click()
    button("فتح مراجعتي").click()
    expect(page.get_by_text("ملاحظة خاصة",exact=True)).to_be_visible()
    button("إعادة التوليد").click()
    expect(page.locator(".saved-row")).to_have_count(3)
    page.once("dialog",lambda dialog:dialog.accept())
    button("حذف الملخص").click()
    expect(page.locator(".saved-row")).to_have_count(2)
    button("فتح مراجعتي").click()
    assert api.get(url).json()["document"]==initial
    page.set_viewport_size({"width":320,"height":740})
    page.screenshot(path=out/"mobile.png",full_page=True)
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.set_viewport_size({"width":1280,"height":900})
    page.locator(".study-note button").first.click()
    expect(page.locator("#block-a")).to_be_focused()
    page.locator("#block-a .block-tools summary").click()
    label("نوع العنصر").first.select_option("note")
    button("تراجع").click()
    expect(label("نوع العنصر").first).to_have_value("definition")
    page.keyboard.press("Control+y")
    expect(label("نوع العنصر").first).to_have_value("note")
    # Both handles must be in the viewport before Playwright starts a native drag.
    page.locator("#block-a").evaluate("el=>el.scrollIntoView({block:'start'})")
    page.locator("#block-a .grip").drag_to(page.locator("#block-b .grip"))
    expect(page.locator(".block").first).to_have_id("block-b")
    page.keyboard.press("Control+s")
    expect(page.get_by_text("كل التعديلات محفوظة", exact=True)).to_be_visible()
    assert api.get(url).json()["document"]["sections"][1]["blocks"][1]["kind"]=="note"
    # Stub only the external proposal path, never send a live request.
    proposals=[]
    def proposal(route):
        proposals.append(route.request.post_data_json)
        route.fulfill(json={"text":"التردّد هو عدد الدورات في وحدة الزمن."})
    page.route("**/api/study/revise",proposal)
    page.once("dialog",lambda dialog:dialog.accept())
    page.locator("#block-a").get_by_text("اقتراح تصحيح",exact=True).click()
    expect(button("تطبيق الاقتراح")).to_be_visible()
    assert proposals[0]["block_id"]=="a" and proposals[0]["consent"]
    field=page.locator("#block-a textarea").first
    expect(field).to_have_value("التردّد عدد الدورات في وحدة الزمن.")
    button("تطبيق الاقتراح").click()
    expect(field).to_have_value("التردّد هو عدد الدورات في وحدة الزمن.")
    button("تراجع").click()
    expect(field).to_have_value("التردّد عدد الدورات في وحدة الزمن.")
    button("إعدادات المحاضرة").click()
    expect(page.get_by_role("dialog")).to_be_visible()
    page.keyboard.press("Escape")
    expect(button("إعدادات المحاضرة")).to_be_focused()
    button("قراءة سريعة").click()
    expect(page.locator(".block-reader.exercise strong")).to_have_css("direction","ltr",timeout=1000)
    before=page.locator(".block-reader").first.evaluate("n=>parseFloat(getComputedStyle(n).fontSize)")
    label("تكبير القراءة").select_option("125")
    after=page.locator(".block-reader").first.evaluate("n=>parseFloat(getComputedStyle(n).fontSize)")
    assert abs(after/before-1.25)<.01
    button("القسم السابق").click()
    expect(page.locator(".editor-canvas h2")).to_have_text("تمهيد")
    button("القسم التالي").click()
    expect(page.locator(".editor-canvas h2")).to_have_text("التردّد والزمن الدوري")
    page.set_viewport_size({"width":320,"height":740})
    page.screenshot(path=out/"reading-mobile.png",full_page=True)
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.set_viewport_size({"width":1280,"height":900})
    button("تلخيص القسم").click()
    expect(label("نطاق المحاضرة")).to_have_value("core")
    label("تحديد العنصر 1").check()
    button("إنشاء ملخص").click()
    expect(page.locator(".study-note")).to_have_count(1)
    page.keyboard.press("Control+k")
    expect(label("بحث في المكتبة")).to_be_focused()
    assert not errors, errors


if __name__=="__main__":
    run(Path(sys.argv[1]) if len(sys.argv)>1 else Path("output/study"),study)
