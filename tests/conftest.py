import os

import pytest

# On a core-only install (CI job "core-only") these need an add-on the app would download on first use.
NEEDS_ADDONS = {"test_exports", "test_export_pptx_docx_pdf", "test_slide_watcher_saves_changes_only_and_pauses_when_hidden",
                "test_extract_and_terms", "test_project_flow", "test_text_import_and_trash", "test_phone_mic_end_to_end",
                "test_word_export_includes_slides", "test_optional_addons_are_offered_not_crashed"}


def pytest_collection_modifyitems(config, items):
    if os.environ.get("LT_CORE_ONLY") == "1":
        skip = pytest.mark.skip(reason="needs an optional add-on")
        for it in items:
            if it.name in NEEDS_ADDONS:
                it.add_marker(skip)
