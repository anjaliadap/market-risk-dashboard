"""Private upload lifecycle uses synthetic bytes and separate browser-session mappings."""

import hashlib

import pytest
from streamlit.testing.v1 import AppTest

from dashboard.workbook_upload import (
    STATE_KEY,
    clear_session_upload,
    import_uploaded_workbook,
    session_prefers_upload,
    session_snapshot,
    session_upload_status,
)


def snapshot(blob, title):
    return {
        "sha256": hashlib.sha256(blob).hexdigest(),
        "mapping_sha256": "synthetic-mapping",
        "path": "/synthetic/server/path.xlsx",
        "sections": {title: {"charts": [], "tables": [], "notes": []}},
        "metric_count": 1,
        "issues": [],
    }


def readers():
    return {
        "process": lambda blob: snapshot(blob, "NDR"),
        "review_market": lambda blob: snapshot(blob, "BTC"),
    }


def validate(*args):
    return None


def test_uploaded_values_and_preference_are_session_private_and_never_persisted(monkeypatch):
    from src import excel_sync
    from src.database import store

    def forbidden(*args, **kwargs):
        raise AssertionError("Uploads must not touch shared snapshots or providers")

    monkeypatch.setattr(excel_sync, "import_workbook", forbidden)
    monkeypatch.setattr(excel_sync, "latest_import", forbidden)
    monkeypatch.setattr(store, "save", forbidden)
    first, second = {}, {}
    outcome = import_uploaded_workbook(
        b"synthetic-first",
        "C:\\private\\model.xlsx",
        state=first,
        readers=readers(),
        validator=validate,
    )
    assert outcome["status"] == "success"
    assert session_prefers_upload(first)
    assert not session_prefers_upload(second)
    assert session_snapshot("process", second) is None
    saved = session_snapshot("process", first)
    assert saved["filename"] == saved["snapshot"]["path"] == "model.xlsx"
    assert saved["source_kind"] == "session_upload"
    assert "synthetic-first" not in repr(first)
    saved["snapshot"]["sections"].clear()
    assert session_snapshot("process", first)["snapshot"]["sections"]  # Read-only copy.


def test_partial_upload_selects_available_profile_without_global_fallback():
    state = {}

    def unavailable(blob):
        raise ValueError("Synthetic missing Process worksheets")

    outcome = import_uploaded_workbook(
        b"synthetic-partial",
        "partial.xlsx",
        state=state,
        readers={"process": unavailable, "review_market": readers()["review_market"]},
        validator=validate,
    )
    assert outcome["status"] == "partial"
    assert session_prefers_upload(state)
    assert session_snapshot("process", state) is None
    assert session_snapshot("review_market", state)
    assert "Process worksheets" in session_upload_status(state)["errors"]["process"]


def test_failed_new_upload_retains_previous_session_snapshot_and_clear_discards_it():
    state = {}
    import_uploaded_workbook(
        b"synthetic-valid",
        "valid.xlsx",
        state=state,
        readers=readers(),
        validator=validate,
    )
    before = session_snapshot("process", state)

    def broken(blob):
        raise ValueError("Synthetic invalid cache")

    outcome = import_uploaded_workbook(
        b"synthetic-broken",
        "broken.xlsx",
        state=state,
        readers={"process": broken, "review_market": broken},
        validator=validate,
    )
    assert outcome["status"] == "failed"
    assert session_prefers_upload(state)
    assert session_snapshot("process", state) == before
    clear_session_upload(state)
    assert not session_prefers_upload(state)
    assert session_snapshot("process", state) is None
    assert session_upload_status(state) is None
    assert state[STATE_KEY]["generation"] == 1


def test_continuity_failure_retains_only_failed_profile_and_updates_other_profile():
    state = {}
    import_uploaded_workbook(b"old", "old.xlsx", state=state, readers=readers(), validator=validate)

    def guarded(profile, previous, current, previous_time):
        assert previous and previous_time
        if profile == "process":
            raise ValueError("Synthetic lost saved value")

    outcome = import_uploaded_workbook(
        b"new",
        "new.xlsx",
        state=state,
        readers=readers(),
        validator=guarded,
    )
    assert outcome["status"] == "partial"
    assert session_snapshot("process", state)["filename"] == "old.xlsx"
    assert session_snapshot("review_market", state)["filename"] == "new.xlsx"


def test_unselected_upload_does_not_override_configured_source():
    state = {}
    import_uploaded_workbook(
        b"valid", "valid.xlsx", state=state, readers=readers(), validator=validate
    )
    state[STATE_KEY]["selected"] = False
    assert not session_prefers_upload(state)
    assert session_snapshot("process", state) is None
    assert state[STATE_KEY]["profiles"]  # Explicit source choice is reversible.


def test_hash_mismatch_and_empty_upload_do_not_publish():
    state = {}
    outcome = import_uploaded_workbook(
        b"actual",
        "file.xlsx",
        state=state,
        readers={"process": lambda blob: snapshot(b"different", "NDR")},
        validator=validate,
    )
    assert outcome["status"] == "failed"
    assert session_snapshot("process", state) is None
    outcome = import_uploaded_workbook(b"", "file.xlsx", state=state, readers=readers())
    assert outcome["status"] == "failed"
    assert "nonempty" in outcome["errors"]["process"]


def test_upload_component_is_available_without_configured_path():
    app = AppTest.from_string(
        "from dashboard.workbook_upload import render_upload_controls\n"
        "render_upload_controls(expanded=True)"
    ).run()
    assert not app.exception
    assert len(app.get("file_uploader")) == 1
    assert app.button[0].label == "Use this workbook"
    assert app.button[0].disabled


def test_selected_upload_skips_global_process_database_and_poller_and_source_choice_persists():
    script = """from unittest.mock import patch
import streamlit as st
from dashboard.process_sections import render_process_section
from dashboard.workbook_upload import STATE_KEY, session_prefers_upload
if STATE_KEY not in st.session_state:
    st.session_state[STATE_KEY] = {
        'selected': True,
        'profiles': {'process': {
            'id': 'private-test', 'filename': 'private.xlsx', 'time': '2026-01-01T00:00:00',
            'source_kind': 'session_upload', 'sha256': 'synthetic',
            'snapshot': {'sha256': 'synthetic', 'issues': [], 'sections': {
                'NDR': {'as_of': None, 'groups': [], 'warnings': []}
            }}
        }}
    }
def poll(force=False):
    assert not session_prefers_upload(), 'Private upload must not start a global watcher'
    st.session_state['global_poll_count'] = st.session_state.get('global_poll_count', 0) + 1
    return 'Configured source checked'
def latest(*args, **kwargs):
    assert not session_prefers_upload(), 'Private upload must not read global snapshots'
    return None
with patch('dashboard.process_sections.poll_workbook', side_effect=poll), \\
     patch('dashboard.process_sections.latest_import', side_effect=latest):
    render_process_section('NDR')
"""
    app = AppTest.from_string(script).run()
    assert not app.exception
    assert "global_poll_count" not in app.session_state
    assert any("private.xlsx" in item.value for item in app.caption)
    app.radio[0].set_value("Configured workbook").run()
    assert not app.exception
    assert app.session_state["global_poll_count"] == 1
    assert not app.session_state[STATE_KEY]["selected"]
    app.radio[0].set_value("Uploaded workbook (this session)").run()
    assert not app.exception
    assert app.session_state["global_poll_count"] == 1
    assert app.session_state[STATE_KEY]["selected"]


def test_selected_upload_with_missing_profile_never_falls_back_to_global_process_values():
    script = """from unittest.mock import patch
import streamlit as st
from dashboard.process_sections import render_process_section
from dashboard.workbook_upload import STATE_KEY
st.session_state[STATE_KEY] = {
    'selected': True,
    'profiles': {'review_market': {'filename': 'market-only.xlsx'}},
    'latest': {'filename': 'market-only.xlsx', 'status': 'partial',
               'errors': {'process': 'Missing Process worksheets'}}
}
with patch('dashboard.process_sections.poll_workbook', side_effect=AssertionError('No watcher')), \\
     patch('dashboard.process_sections.latest_import', side_effect=AssertionError('No shared data')):
    render_process_section('NDR')
"""
    app = AppTest.from_string(script).run()
    assert not app.exception
    assert any("selected upload" in item.value for item in app.info)
    assert any("latest upload could not update" in item.value for item in app.warning)
    assert not app.metric


@pytest.mark.parametrize("profile", ["process", "review_market"])
def test_separate_session_imports_never_reuse_each_others_content(profile):
    first, second = {}, {}
    import_uploaded_workbook(
        b"first", "first.xlsx", state=first, readers=readers(), validator=validate
    )
    import_uploaded_workbook(
        b"second", "second.xlsx", state=second, readers=readers(), validator=validate
    )
    assert session_snapshot(profile, first)["sha256"] != session_snapshot(profile, second)["sha256"]
    clear_session_upload(first)
    assert session_snapshot(profile, second)["filename"] == "second.xlsx"
