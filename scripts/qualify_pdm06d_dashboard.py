"""Qualify recorded native evidence over local HTTP and actual Chromium."""
import argparse
import json
from pathlib import Path
import sys
import threading
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from html import escape

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from examples.industrial_dashboard.app import create_app,read_json,MODELS,FAMILIES
from werkzeug.serving import make_server
from playwright.sync_api import sync_playwright


def run(report_path,health_path,output):
    report=read_json(report_path)
    health=read_json(health_path)
    app=create_app(report,health)
    output.mkdir(parents=True,exist_ok=False)
    server=make_server("127.0.0.1",0,app)
    origin=f"http://127.0.0.1:{server.server_port}"
    thread=threading.Thread(target=server.serve_forever,daemon=True)
    thread.start()
    positions=available=unreported=0
    cases={(g["device_id"],g["formulation"]):{e["sample_index"]:e["report"] for e in g["events"]}
           for g in health["cases"]}
    errors=[]
    external=[]
    try:
        for case in report["cases"]:
            device,kind=case["device_id"],case["formulation"]
            _,score,flag=MODELS[kind]
            for i,pred in enumerate(case["predictions"]):
                url=origin+"/?"+urlencode({"device":device,"model":kind,"sample":i})
                with urlopen(url,timeout=5) as response:
                    assert response.status==200
                    assert "default-src 'none'" in response.headers["Content-Security-Policy"]
                    page=response.read().decode()
                assert f"ML result at sample {i}" in page
                assert f"{pred[score]:.4f}" in page
                assert "Flagged" in page if pred[flag] else "Not flagged" in page
                assert f"{device} · {MODELS[kind][0]}" in page
                assert "not a live connection" in page
                native=cases[(device,kind)].get(i)
                if native:
                    assert f"Native report at sample {i}" in page
                    for family in FAMILIES:
                        for row in native["diagnostics"][family]:
                            assert escape(row["status"].replace("_"," "),quote=False) in page
                    available+=1
                else:
                    assert "Not reported at this sample" in page
                    unreported+=1
                positions+=1
        for suffix,method,expected in (("/?device=unknown","GET",404),
                                      ("/?sample=999","GET",400),
                                      ("/?sample=invalid","GET",400),
                                      ("/","POST",405)):
            try:
                urlopen(Request(origin+suffix,method=method),timeout=5)
                raise AssertionError("invalid request accepted")
            except HTTPError as exc:
                assert exc.code==expected
        without=create_app(report).test_client().get("/")
        assert b"individual statuses unavailable" in without.data
        with sync_playwright() as playwright:
            browser=playwright.chromium.launch(headless=True,args=["--no-sandbox"])
            try:
                for name,width,height in (("desktop",1440,1050),("mobile",390,844)):
                    page=browser.new_page(viewport={"width":width,"height":height})
                    page.on("pageerror",lambda err:errors.append(str(err)))
                    page.on("request",lambda req:external.append(req.url) if not req.url.startswith(origin+"/") else None)
                    response=page.goto(origin+"/?device=motor-01&model=anomaly_detection&sample=8",wait_until="networkidle")
                    assert response.status==200
                    assert page.get_by_role("heading",name="Industrial monitoring evidence").is_visible()
                    assert page.locator("svg polyline").is_visible()
                    assert page.get_by_text("Native report at sample 8",exact=False).is_visible()
                    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
                    page.screenshot(path=str(output/f"dashboard-{name}.png"),full_page=True)
                    page.select_option("#device","conveyor-01")
                    page.select_option("#model","multilabel")
                    page.fill("#sample","0")
                    with page.expect_navigation():
                        page.get_by_role("button",name="Inspect").click()
                    assert page.get_by_text("Not reported at this sample",exact=False).is_visible()
                    with page.expect_navigation():
                        page.get_by_role("link",name="Next sample").click()
                    assert page.locator("#sample").input_value()=="1"
                    page.close()
            finally:
                browser.close()
        assert not errors and not external, (errors,external)
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()
    summary={"http_positions":positions,"native_health_positions":available,
             "unreported_positions":unreported,"negative_http_checks":4,
             "missing_sidecar_check":True,"browser_viewports":2,
             "browser_page_errors":len(errors),"external_requests":len(external)}
    assert summary=={"http_positions":128,"native_health_positions":96,"unreported_positions":32,
                     "negative_http_checks":4,"missing_sidecar_check":True,"browser_viewports":2,
                     "browser_page_errors":0,"external_requests":0}
    (output/"qualification.json").write_text(json.dumps({"source":health["provenance"],"summary":summary},indent=2))
    print(json.dumps(summary,indent=2),flush=True)


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--report",type=Path,required=True)
    p.add_argument("--health",type=Path,required=True)
    p.add_argument("--output",type=Path,required=True)
    a=p.parse_args()
    run(a.report,a.health,a.output)
