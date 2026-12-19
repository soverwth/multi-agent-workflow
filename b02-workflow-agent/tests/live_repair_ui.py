"""Inspect real B05 DOM via headless Chrome with its sandbox enabled."""
import sys
import threading
import subprocess
import tempfile
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from backend.app import RequestHandler, B02HTTPServer, ApplicationService
from backend.repair_job import ROOT, RepairState

browser=next(p for p in (
    Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
    Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
) if p.is_file())
jobs=RepairState(ROOT).recent()
job=next(j for j in jobs if j.get("binding") and j["status"]=="PASSED")
RequestHandler.service=ApplicationService(ROOT.parent/"repair-integration",execution_mode="runner",
                                          frontend_root=ROOT.parents[1]/"frontend"/"dist")
with B02HTTPServer(("127.0.0.1",0),RequestHandler) as server, tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:
    threading.Thread(target=server.serve_forever,daemon=True).start()
    try:
        url=f"http://127.0.0.1:{server.server_port}/?repairs"
        result=subprocess.run([str(browser),"--headless=new","--no-first-run","--disable-background-networking",
            "--user-data-dir="+temp,"--dump-dom","--virtual-time-budget=6000",url],
            timeout=50,capture_output=True)
        html=result.stdout.decode("utf8",errors="replace")
        assert result.returncode==0 and job["id"] in html, (result.returncode,html[:500],result.stderr[-500:])
        assert all(s in html for s in ("修复差异","独立验收结论","退出码","@@"))
        assert "open=" in html.split("<dialog",1)[1].split(">",1)[0] or " open" in html.split("<dialog",1)[1].split(">",1)[0]
        print("B05 DOM PASS",job["id"])
    finally:
        server.shutdown()
