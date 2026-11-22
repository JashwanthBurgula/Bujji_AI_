import os, pathlib, sys, tempfile
from pathlib import Path
import pytest

_BACKEND = pathlib.Path(__file__).resolve().parent.parent
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))
import env_setup  # noqa: F401

from contacts.models import Contact
from contacts.contact_resolver import ContactResolver


@pytest.fixture
def resolver():
    with tempfile.NamedTemporaryFile(suffix=".json", delete=False) as f:
        tmp_path = Path(f.name)
    r = ContactResolver(storage_path=tmp_path)
    # Add a custom contact
    r.add_contact(Contact(
        canonical_name="Ravi",
        phone="+919876543210",
        aliases=["Annaya", "Anna", "Brother", "My brother"],
        relationship="brother",
    ))
    yield r
    try:
        tmp_path.unlink()
    except OSError:
        pass


def test_resolve_canonical_name(resolver):
    res = resolver.resolve("Ravi")
    assert res.resolved is True
    assert res.contact.canonical_name == "Ravi"
    assert res.status == "ok"


def test_resolve_alias_annaya(resolver):
    res = resolver.resolve("Annaya")
    assert res.resolved is True
    assert res.contact.canonical_name == "Ravi"


def test_resolve_relationship_my_brother(resolver):
    res = resolver.resolve("my brother")
    assert res.resolved is True
    assert res.contact.canonical_name == "Ravi"


def test_resolve_ambiguous(resolver):
    resolver.add_contact(Contact(canonical_name="Rahul Sharma", phone="+911111111111"))
    resolver.add_contact(Contact(canonical_name="Rahul Verma", phone="+912222222222"))
    
    res = resolver.resolve("Rahul")
    assert res.resolved is False
    assert res.status == "ambiguous"
    assert "multiple contacts" in res.clarification_question.lower()
    assert len(res.candidates) == 2


def test_resolve_not_found(resolver):
    res = resolver.resolve("Unknown Person")
    assert res.resolved is False
    assert res.status == "not_found"


if __name__ == "__main__":
    import pytest
    import sys
    sys.exit(pytest.main([__file__, "-v"]))

