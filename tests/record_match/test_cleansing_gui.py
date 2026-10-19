"""Reviewed cleansing forms over the real owning wrapper chain."""

from fastapi.testclient import TestClient
from test_cleansing_workflow import ROOT, SECRET, workflow  # noqa: F401


def test_gui_review_apply_audit_and_undo_require_csrf_and_show_evidence(workflow):  # noqa: F811
    import re

    from gui.app import create_app as gui_app
    from gui.auth import COOKIE_NAME, OperatorAuth, hash_password
    from gui.part_b import RegistryError

    api, _, _, _ = workflow
    gate = OperatorAuth("qa", hash_password("synthetic0070password"), SECRET, True)

    def rpc(method, path, body):
        r = api.request(method, path, json=body)
        if r.status_code != 200:
            raise RegistryError(r.json().get("detail", "Failed"), r.status_code)
        return r.json()

    gui = TestClient(gui_app(operator_auth=gate, app_root=ROOT, part_b_exchange=rpc))
    gui.cookies.set(COOKIE_NAME, gate.issue("qa"))
    page = gui.get("/cleanse")
    csrf = re.search(r'name="csrf" value="([^"]+)"', page.text)[1]
    assert gui.post("/cleanse/apply", data={}).status_code == 403
    page = gui.post(
        "/cleanse", data={"csrf": csrf, "scope": "read", "read_id": "900070", "full_scan": "yes"}
    )
    assert page.status_code == 200, page.text
    assert "3 anomalies / missing values" in page.text
    from html import unescape

    scan = unescape(re.search(r'name="scan" value="([^"]+)"', page.text)[1])
    review = gui.post("/cleanse/review", data={"csrf": csrf, "scan": scan})
    assert review.status_code == 200, review.text
    assert "SWIFT" in review.text and "Swfit" in review.text and "plate-R2" in review.text
    items = unescape(re.search(r'name="items" value="([^"]+)"', review.text)[1])
    result = gui.post(
        "/cleanse/apply",
        data={"csrf": csrf, "items": items, "reason": "GUI rehearsal", "confirmed": "yes"},
    )
    assert result.status_code == 200, result.text
    assert "Source outcomes" in result.text
    links = re.findall(r'href="(/audit\?source=anpr&amp;ref=[0-9]+)"', result.text)
    assert links
    audit = gui.get(unescape(links[-1]))
    assert audit.status_code == 200, audit.text
    assert "Undo change" in audit.text and "GUI rehearsal" in audit.text
    undo_path = re.search(r'action="(/audit/anpr/[0-9]+/undo)"', audit.text)[1]
    restored = gui.post(undo_path, data={"csrf": csrf, "confirmed": "yes", "reason": "GUI inverse"})
    assert restored.status_code == 200, restored.text
    assert "Inverse of" in restored.text
