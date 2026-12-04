"""Questions about the documents themselves ("which did I upload last?").

Every question carries the asker's newest documents with upload times, filtered
like everything else: restricted collections stay hidden from non-members, and
a chat limited to some documents only lists those.
"""

from __future__ import annotations

from typing import Any

import pytest

from tests.integration.conftest import Api
from tests.integration.test_collection_access_api import OPEN, SECRET, w
from tests.integration.test_documents_api import upload
from tests.integration.test_processing_pipeline import run_job
from tests.integration.test_rag_api import SpyLLM

pytestmark = pytest.mark.integration

LATEST = b"# The ONE Thing\n\nFocus on the one thing that makes everything else easier.\n"


def library(spy: SpyLLM) -> list[str]:
    prompt = spy.calls[-1][-1].content
    start = prompt.index("<document_library")
    block = prompt[start : prompt.index("</document_library>", start)]
    return block.splitlines()


def test_newest_upload_first_and_only_what_the_asker_may_see(make_api: Any) -> None:
    spy = SpyLLM("Your most recent upload is the-one-thing.")
    api: Api = make_api({"llm_provider": spy})
    owner = api.signup("owner@example.com")
    org = str(api.create_org(owner, "Acme")["id"])
    staff = api.add_member(org, owner, "staff@example.com", "member")
    col = api.client.post(w(org, "/collections"), json={"name": "HR"}, headers=owner).json()["id"]
    upload(api, org, owner, SECRET, "salaries.md", collection_id=col)
    handbook = upload(api, org, owner, OPEN, "handbook.md").json()["id"]
    assert upload(api, org, staff, LATEST, "the-one-thing.md").status_code == 201
    for job in api.dispatcher.dispatched:
        run_job(api, job)
    restricted = api.client.put(
        w(org, f"/collections/{col}/access"), json={"restricted": True}, headers=owner
    )
    assert restricted.status_code == 200, restricted.text

    question = {"question": "Do you remember the document I uploaded most recently?"}
    answer = api.client.post(w(org, "/ask"), json=question, headers=staff)
    assert answer.status_code == 200, answer.text
    assert answer.json()["answer"] == "Your most recent upload is the-one-thing."
    lines = library(spy)
    assert lines[0] == '<document_library total="2" shown="2">'
    assert lines[1].startswith("1. the-one-thing | uploaded ")
    assert lines[1].endswith(" UTC by you | ready")
    assert lines[2].startswith("2. handbook | uploaded ")
    assert lines[2].endswith(" UTC by another member | ready")
    assert "salaries" not in spy.calls[-1][-1].content

    # Admins see the restricted document too; for them the newest is still the same.
    api.client.post(w(org, "/ask"), json=question, headers=owner)
    lines = library(spy)
    assert lines[0] == '<document_library total="3" shown="3">'
    assert [line.split(" | ")[0] for line in lines[1:]] == [
        "1. the-one-thing",
        "2. handbook",
        "3. salaries",
    ]
    assert lines[1].endswith("by another member | ready")
    assert lines[3].endswith("by you | ready")

    # A chat limited to some documents lists only those.
    api.client.post(w(org, "/ask"), json={**question, "document_ids": [handbook]}, headers=staff)
    lines = library(spy)
    assert lines[0] == '<document_library total="1" shown="1">'
    assert lines[1].startswith("1. handbook | ")
