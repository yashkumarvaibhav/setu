"""Native forms through signed mediator and real owning wrapper."""

import html
import json
import re

import pytest
from test_routes import chain as chain
from test_routes import enroll

from sources.generator.catalog import RESERVED_PATTERN, RESERVED_STATE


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


def field(page, name):
    match = re.search(rf'name="{name}"[^>]*?value="([^"]*)"', page)
    return None if match is None else html.unescape(match.group(1))


def ocr_form(chain, **params):
    query = {"source": "anpr", "relation": "plate_reads", "new": "true", **params}
    return chain.gui.get("/data", params=query)


def test_noisy_reserved_ocr_read_saves_through_review_without_image_evidence(chain):
    # A noisy read of a printed synthetic plate: O for 0, so it misses the full reserved
    # pattern, but it starts with the reserved state code and so may enter the store.
    noisy = "ZZOABA006O"
    assert not re.fullmatch(RESERVED_PATTERN, noisy) and noisy.startswith(RESERVED_STATE)
    enroll(chain)
    page = ocr_form(
        chain,
        ocr_text=noisy,
        ocr_confidence="87.5",
        ocr_variant="lines-otsu-7",
        ocr_sha256="ab" * 32,  # what an earlier link sent; now ignored
    )
    assert page.status_code == 200, page.text
    text = page.text
    assert field(text, "v__plate_text") == noisy
    assert field(text, "v__ocr_confidence") == "0.875"
    assert field(text, "v__read_id") == "2"  # next free read after fixture read 1
    assert field(text, "v__camera_id") == "SYNTHETIC_CAMERA"
    assert field(text, "synthetic_image_plate") == ""  # no invented image truth
    assert field(text, "reason") == f"New ANPR read from plate-ocr-v1 lines-otsu-7 reading {noisy}"
    assert "The photo is not stored, so this read has no image evidence" in text
    # The photo is never kept, so a hash in the audit would have nothing to check against.
    assert "SHA-256" not in text and "ab" * 32 not in text

    form = hidden(text)
    native = re.findall(r'<input id="v-[^"]+" name="(v__[^"]+)" value="([^"]*)"', text)
    form.update({name: html.unescape(value) for name, value in native})
    form.update(
        action="insert",
        reason=field(text, "reason"),
        synthetic_image_plate="",
        null__lane_no="yes",
        null__speed_kmph="yes",
    )
    review = chain.gui.post("/data/review", data=form)
    assert review.status_code == 200, review.text
    save = hidden(review.text)
    save["confirmed"] = "yes"
    result = chain.gui.post("/data/save", data=save)
    assert result.status_code == 200, result.text
    state = chain.rpc("GET", "/registry/anpr/state/plate_reads/2", None)
    assert state["record"]["values"]["plate_text"] == noisy
    assert state["record"]["values"]["ocr_confidence"] == 0.875
    image = chain.rpc("GET", "/registry/anpr/images/2", None)
    assert image["state"] == "unavailable"
    audit = json.dumps(chain.rpc("GET", "/registry/anpr/history/plate_reads/2", None))
    assert f"reading {noisy}" in audit and "SHA-256" not in audit


def test_ocr_prefill_refuses_a_reading_outside_the_reserved_block_without_echo(chain):
    """B§2.2, D-049, D-068: a real registration never reaches the store or its audit."""
    enroll(chain)
    for real in ("DL8CAB1234", "RJ14CV0002", "22BH1234AB", "ZZBH1234AB",
                 "ZZBH1234A", "ZZBH"):
        page = ocr_form(chain, ocr_text=real, ocr_confidence="91", ocr_variant="lines-otsu-7")
        assert page.status_code == 400, page.text
        assert "only an OCR reading that starts with the reserved test code ZZ" in page.text
        assert real not in page.text  # refused without echo
        assert 'name="v__plate_text"' not in page.text  # no Insert form to save from
    assert chain.state["writes"] == 0


def test_ocr_prefill_refuses_text_ocr_cannot_produce(chain):
    enroll(chain)
    for bad in ("<script>alert(1)</script>", "zz0aba0060", "ZZ"):
        page = ocr_form(chain, ocr_text=bad, ocr_confidence="50")
        assert page.status_code == 400, page.text
        assert "Invalid OCR reading" in page.text
        assert "<script>alert" not in page.text
    page = ocr_form(chain, ocr_text="ZZ0ABA0060", ocr_confidence="nan")
    assert "Invalid OCR confidence" in page.text
    # Clipped to the native 0-1 column; unknown provenance never echoes raw input.
    page = ocr_form(chain, ocr_text="ZZ0ABA0060", ocr_confidence="250", ocr_variant="<b>")
    assert field(page.text, "v__ocr_confidence") == "1.0"
    assert "unknown variant" in field(page.text, "reason")


@pytest.mark.parametrize("reading", ["ZZBH1234AB", "ZZBH1234A", "ZZBH"])
def test_bharat_lookalike_is_refused_before_loading_anpr_snapshot(reading):
    from gui.native_editor import ocr_prefill

    def snapshot():
        raise AssertionError("A refused reading must not load the registry snapshot")

    with pytest.raises(ValueError, match="reserved test code ZZ"):
        ocr_prefill(reading, "91", "lines-otsu-7", snapshot)
