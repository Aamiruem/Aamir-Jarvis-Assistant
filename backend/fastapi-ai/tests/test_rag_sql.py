"""Documents kept in the database (hosted service): same behaviour as the file store, shared by every copy."""
import json

import pytest

from app.db import sql
from app.rag import store as rag


@pytest.fixture
def make(tmp_path, monkeypatch):
    sql.init_db()
    monkeypatch.setattr(rag.settings, "data_dir", tmp_path)
    with sql.SessionLocal.begin() as s:
        s.query(rag.Passage).delete()
    yield rag.SqlVectorStore
    with sql.SessionLocal.begin() as s:
        s.query(rag.Passage).delete()


def test_two_copies_share_documents(make):
    a, b = make(), make()
    assert b.search("u1", "refund policy") == []
    doc = a.add_document("u1", "policy.txt", "Refunds are paid within seven days.\n\nShipping is free above 500 rupees.")
    assert b.search("u1", "refunds paid")[0]["source"] == "policy.txt"  # b sees what a saved
    assert b.search("u2", "refunds paid") == []  # another user never does
    assert [d["doc_id"] for d in b.list_documents("u1")] == [doc["doc_id"]] and b.document("u1", doc["doc_id"])["passages"]
    assert not b.delete_document("u2", doc["doc_id"]) and b.delete_document("u1", doc["doc_id"])
    assert a.search("u1", "refunds paid") == []


def test_moves_documents_from_the_file_once(make, tmp_path):
    (tmp_path / "rag_chunks.json").write_text(json.dumps([{"user_id": "u1", "doc_id": "d1", "source": "old.txt", "uri": None, "index": 0, "text": "Old notes about gradient descent", "added_at": 5}]), "utf-8")
    assert make().search("u1", "gradient descent")[0]["doc_id"] == "d1"
    assert len(make().list_documents("u1")) == 1
    assert make().delete_user("u1") == 1
