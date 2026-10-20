"""Native forms through signed mediator and real owning wrapper."""

import html
import json
import re

from test_routes import chain as chain
from test_routes import enroll


def hidden(page):
    return {
        name: html.unescape(value)
        for name, value in re.findall(r'type="hidden" name="([^"]+)" value="([^"]*)"', page)
    }


def context_form(chain):
    enroll(chain)
    page = chain.gui.get("/data?source=anpr&relation=observed_vehicle&key=1")
    assert page.status_code == 200, page.text
    body = hidden(page.text)
    body.update(
        action="update",
        reason="synthetic context edit",
        v__read_id="1",
        v__body_type="SEDAN",
        v__colour_seen="BLU",
        v__make_seen="TST make",
        v__model_seen=" m0dEl / noisy ",
        null__axle_count="yes",
    )
    return body


def test_native_review_apply_csrf_and_raw_context(chain):
    body = context_form(chain)
    assert chain.gui.post("/data/review", data={}).status_code == 403
    assert chain.gui.post("/data/save", data={}).status_code == 403
    response = chain.gui.post("/data/review", data=body)
    assert response.status_code == 200, response.text
    assert "Before and affected child records" in response.text
    form = hidden(response.text)
    assert json.loads(form["draft"])["values"]["model_seen"] == " m0dEl / noisy "
    form["confirmed"] = "yes"
    response = chain.gui.post("/data/save", data=form)
    assert response.status_code == 200, response.text
    assert "current record or absence and audit reloaded" in response.text
    state = chain.rpc("GET", "/registry/anpr/state/observed_vehicle/1", None)
    assert state["record"]["values"]["model_seen"] == " m0dEl / noisy "
    assert chain.key not in response.text


def test_native_uncertain_write_keeps_draft_blocks_resend_until_row_and_audit_read(chain):
    body = context_form(chain)
    review = chain.gui.post("/data/review", data=body)
    form = hidden(review.text)
    form["confirmed"] = "yes"
    chain.state["drop_write_reply"] = True
    result = chain.gui.post("/data/save", data=form)
    assert result.status_code == 502 and "Write outcome unknown" in result.text
    assert "Retained draft" in result.text
    assert chain.state["writes"] == 1
    assert chain.gui.post("/data/save", data=form).status_code == 409
    assert chain.state["writes"] == 1
    chain.state["audit_down"] = True
    assert chain.gui.get("/data?source=anpr&relation=observed_vehicle&key=1").status_code == 502
    assert chain.gui.post("/data/save", data=form).status_code == 409
    chain.state["audit_down"] = False
    chain.state["drop_write_reply"] = False
    page = chain.gui.get("/data?source=anpr&relation=observed_vehicle&key=1")
    assert page.status_code == 200
    assert chain.gui.post("/data/save", data=form).status_code == 409  # stale content hash


def test_native_insert_absence_review_delete_and_no_response(chain):
    enroll(chain)
    assert chain.gui.get("/data").status_code == 200
    page = chain.gui.get("/data?source=anpr&relation=plate_reads&new=true")
    assert page.status_code == 200, page.text
    form = hidden(page.text)
    form.update(
        action="insert",
        reason="synthetic insert",
        v__read_id="900063",
        v__plate_text=" arbitrary format / 0063 ",
        v__ocr_confidence="0.5",
        v__camera_id="SYNTHETIC_CAMERA",
        v__captured_at="2026-10-19T00:00:00Z",
        null__lane_no="yes",
        null__speed_kmph="yes",
    )
    review = chain.gui.post("/data/review", data=form)
    assert review.status_code == 200, review.text
    save = hidden(review.text)
    save["confirmed"] = "yes"
    result = chain.gui.post("/data/save", data=save)
    assert result.status_code == 200, result.text
    deletion = hidden(result.text)
    deletion.update(action="delete", reason="synthetic removal")
    review = chain.gui.post("/data/review", data=deletion)
    assert review.status_code == 200, review.text
    save = hidden(review.text)
    save["confirmed"] = "yes"
    result = chain.gui.post("/data/save", data=save)
    assert result.status_code == 200 and "Record absent" in result.text


def test_record_deleted_directly_while_editor_open_is_a_stale_conflict(chain):
    from sources.anpr.store import connect

    body = context_form(chain)
    with connect(chain.source.database) as conn:
        conn.execute("DELETE FROM observed_vehicle WHERE read_id=1")
    result = chain.gui.post("/data/review", data=body)
    assert result.status_code == 409, result.text
    assert "Record changed; reload before saving" in result.text
    assert "Retained draft" in result.text


def test_review_diff_keeps_each_native_before_value(chain):
    """Review must compare the source row, not an empty state envelope."""
    body = context_form(chain)
    state = chain.rpc("GET", "/registry/anpr/state/observed_vehicle/1", None)
    response = chain.gui.post("/data/review", data=body)
    assert response.status_code == 200
    diff = response.text.split('aria-label="Before and after"', 1)[1].split('</table>', 1)[0]
    before = re.findall(r'<td data-label="Before">(.*?)</td>', diff, re.S)
    assert any(str(v) in value for value in before for v in state['record']['values'].values()
               if v is not None)
    assert 'BLU' in diff
    assert 'Expected absence' not in diff
