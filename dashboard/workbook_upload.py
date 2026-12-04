"""Private, in-memory workbook imports for one Streamlit browser session.

Uploaded bytes are parsed directly. They are never written to disk, the shared
database, a process-wide cache or a configured workbook watcher.
"""

import copy
import hashlib
from datetime import UTC, datetime

import streamlit as st

STATE_KEY = "_private_workbook_state"
MAX_UPLOAD_BYTES = 50 * 1024 * 1024
PROFILE_LABELS = {
    "process": "Gold to Oil, NDR, Intra-Sector Spread and Trend Following",
    "review_market": "Margin Debt, Bull vs Bear and BTC",
}


def _state(state=None):
    return st.session_state if state is None else state


def session_prefers_upload(state=None):
    """A session's explicit source choice never changes global application settings."""
    return bool(_state(state).get(STATE_KEY, {}).get("selected"))


def session_snapshot(profile, state=None):
    """Return only this session's selected snapshot, never a database fallback."""
    memory = _state(state).get(STATE_KEY, {})
    if not memory.get("selected"):
        return None
    return copy.deepcopy(memory.get("profiles", {}).get(profile))


def session_upload_status(state=None):
    return copy.deepcopy(_state(state).get(STATE_KEY, {}).get("latest"))


def clear_session_upload(state=None):
    memory = _state(state)
    generation = memory.get(STATE_KEY, {}).get("generation", 0) + 1
    # A fresh widget key also releases the previous file-uploader value on rerun.
    memory[STATE_KEY] = {"generation": generation, "selected": False, "profiles": {}}


def _readers(filename):
    from src.providers.process_workbook import ProcessWorkbookProvider
    from src.providers.review_market_workbook import ReviewMarketWorkbookProvider

    return {
        "process": lambda blob: ProcessWorkbookProvider(filename).read_bytes(blob),
        "review_market": lambda blob: ReviewMarketWorkbookProvider(filename).read_bytes(blob),
    }


def _validate(profile, previous, snapshot, previous_time):
    if profile == "process":
        from src.providers.process_workbook import validate_process_continuity

        validate_process_continuity(previous, snapshot)
    else:
        from src.excel_sync import merge_with_previous

        fresh = merge_with_previous(previous, snapshot, previous_time)
        if not fresh:
            reasons = snapshot.get("rejected_sections", {})
            raise ValueError(
                "; ".join(f"{name}: {reason}" for name, reason in reasons.items())
                or "No valid saved values are available for these worksheets"
            )


def import_uploaded_workbook(blob, filename, *, state=None, readers=None, validator=None):
    """Publish each validated profile to this session; retain its prior good import on failure.

    ``state`` and the parsing callbacks are injectable so isolation can be verified
    without real workbooks, database writes or Streamlit's global state.
    """
    memory = _state(state)
    current = memory.get(STATE_KEY, {})
    profiles = copy.deepcopy(current.get("profiles", {}))
    filename = (
        str(filename or "workbook.xlsx").replace("\\", "/").rsplit("/", 1)[-1] or "workbook.xlsx"
    )
    now = datetime.now(UTC).isoformat()
    errors, imported = {}, []
    digest = hashlib.sha256(blob).hexdigest()
    if not blob or len(blob) > MAX_UPLOAD_BYTES:
        reason = "Choose a nonempty Excel workbook smaller than 50 MB"
        errors = dict.fromkeys(PROFILE_LABELS, reason)
    else:
        selected_readers = readers if readers is not None else _readers(filename)
        validate = validator if validator is not None else _validate
        for profile, reader in selected_readers.items():
            try:
                snapshot = copy.deepcopy(reader(blob))
                if not snapshot.get("sections"):
                    raise ValueError("No validated worksheets were found for this page group")
                if snapshot.get("sha256") != digest:
                    raise ValueError("Workbook content changed during validation")
                previous = profiles.get(profile)
                validate(
                    profile,
                    previous["snapshot"] if previous else None,
                    snapshot,
                    previous["time"] if previous else None,
                )
                snapshot["path"] = filename
                snapshot["source_kind"] = "session_upload"
                if previous:
                    for name, retained in snapshot.get("retained_sections", {}).items():
                        prior_retained = (
                            previous["snapshot"].get("retained_sections", {}).get(name, {})
                        )
                        retained["filename"] = prior_retained.get("filename", previous["filename"])
                        retained["sha256"] = prior_retained.get("sha256", previous["sha256"])
                rejected = snapshot.get("rejected_sections", {})
                reason = "; ".join(f"{name}: {issue}" for name, issue in rejected.items())
                if rejected:
                    errors[profile] = reason
                profiles[profile] = {
                    "id": f"session-{profile}-{digest[:16]}",
                    "profile": profile,
                    "time": now,
                    "filename": filename,
                    "path": filename,
                    "sha256": digest,
                    "status": "partial" if rejected else "success",
                    "source_kind": "session_upload",
                    "error": reason or None,
                    "snapshot": snapshot,
                }
                imported.append(profile)
            except Exception as exc:  # noqa: BLE001 - unreadable workbook must leave the session usable
                errors[profile] = str(exc)[:2000]
    outcome = {
        "filename": filename,
        "sha256": digest,
        "time": now,
        "status": "partial" if imported and errors else "success" if imported else "failed",
        "imported": imported,
        "errors": errors,
    }
    memory[STATE_KEY] = {
        "generation": current.get("generation", 0),
        "selected": True if imported else current.get("selected", False),
        "profiles": profiles,
        "latest": outcome,
    }
    return copy.deepcopy(outcome)


def _choose_source(choice_key):
    state = st.session_state
    memory = dict(state.get(STATE_KEY, {}))
    memory["selected"] = state[choice_key] == "Uploaded workbook (this session)"
    state[STATE_KEY] = memory


def render_upload_controls(key_prefix="workbook_upload", *, expanded=False):
    """Shared upload affordance for administration and the seven workbook pages."""
    memory = st.session_state.get(STATE_KEY, {})
    generation = memory.get("generation", 0)
    with st.expander("Load a saved Excel workbook", expanded=expanded):
        st.caption(
            "Load the workbook for these seven pages in this browser session. "
            "It is kept in session memory, outside the shared database and GitHub. "
            "Refresh Bloomberg in Excel and save before loading an updated file."
        )
        if memory.get("profiles"):
            choices = ["Uploaded workbook (this session)", "Configured workbook"]
            choice_key = f"{key_prefix}_source_{generation}"
            # The canonical preference survives page navigation and widget cleanup.
            st.session_state[choice_key] = choices[0 if session_prefers_upload() else 1]
            st.radio(
                "Workbook source",
                choices,
                key=choice_key,
                horizontal=True,
                on_change=_choose_source,
                args=(choice_key,),
            )
        uploaded = st.file_uploader(
            "Saved Excel workbook (.xlsx)",
            type=["xlsx"],
            key=f"{key_prefix}_file_{generation}",
        )
        if st.button(
            "Use this workbook",
            disabled=uploaded is None,
            key=f"{key_prefix}_import_{generation}",
        ):
            with st.spinner("Checking saved workbook values…"):
                import_uploaded_workbook(uploaded.getvalue(), uploaded.name)
            st.rerun()
        latest = session_upload_status()
        if latest:
            if latest["status"] == "success":
                st.success(f"Loaded {latest['filename']} for this session.")
            elif latest["status"] == "partial":
                st.warning(
                    f"Loaded available worksheets from {latest['filename']}. "
                    "Some page groups need attention."
                )
            else:
                st.error(
                    "The new file could not be loaded. Any earlier valid upload remains available."
                )
            for profile, reason in latest.get("errors", {}).items():
                st.caption(PROFILE_LABELS.get(profile, profile) + ": " + reason)
        if memory.get("profiles"):
            st.button(
                "Remove uploaded workbook",
                key=f"{key_prefix}_clear_{generation}",
                on_click=clear_session_upload,
            )
        st.caption(
            "An upload takes precedence only when selected above. "
            "The configured workbook and its automatic save detection remain separate. "
            "A new browser session requires loading the file again."
        )
    return session_prefers_upload()
