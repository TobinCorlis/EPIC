"""Automated evidence research. Every HTTP call is mocked."""
import itertools
import json

from fastapi.testclient import TestClient

from app.core.database import SessionLocal
from app.main import app
from app.models.auth import User, UserRole
from app.models.claim import Claim
from app.models.knowledge import ResearchJob, ResearchJobStatus
from app.models.research import ResearchFinding, ResearchSearch
from app.services.claim_confidence import assess_claim
from app.services.factcheck.http import HttpResponse, set_transport
from app.services.research_worker import process_job

client = TestClient(app)
_seq = itertools.count()


class ResearchTransport:
    def __init__(self, hits=None, fail=False, contradict=False):
        self.hits = hits or []
        self.fail = fail
        self.contradict = contradict
        self.calls = []

    def request(self, method, url, headers=None, data=None):
        self.calls.append(url)
        if self.fail:
            return HttpResponse(status=None, url=url, body=b"", content_type="", error="network down")
        if "esearch.fcgi" in url:
            ids = ["111"] if self.hits else []
            return _json(url, {"esearchresult": {"idlist": ids}})
        if "esummary.fcgi" in url:
            return _json(url, {"result": {"111": {"title": self.hits[0]["title"], "fulljournalname": "PubMed", "pubdate": "2001"}}})
        if "api.openalex.org" in url:
            return _json(url, {"results": [_openalex(hit) for hit in self.hits]})
        if "api.crossref.org/works?" in url:
            return _json(url, {"message": {"items": [_crossref(hit) for hit in self.hits]}})
        if "europepmc" in url:
            return _json(url, {"resultList": {"result": []}})
        if "federalregister.gov/api" in url:
            official = [hit for hit in self.hits if hit.get("kind") == "government_record"]
            return _json(url, {"results": [_federal(hit) for hit in official]})
        if "courtlistener.com" in url:
            return _json(url, {"results": []})
        if "catalog.data.gov" in url:
            data = [hit for hit in self.hits if hit.get("kind") == "official_data"]
            return _json(url, {"result": {"results": [_datagov(hit) for hit in data]}})
        if "worldbank.org" in url:
            return _json(url, {"documents": {}})
        if "loc.gov" in url:
            archive = [hit for hit in self.hits if hit.get("kind") == "archival"]
            return _json(url, {"results": [_loc(hit) for hit in archive]})
        if "archive.org/advancedsearch" in url:
            return _json(url, {"response": {"docs": []}})
        if "efts.sec.gov" in url:
            return _json(url, {"hits": {"hits": []}})
        for hit in self.hits:
            if hit["url"] in url:
                return HttpResponse(status=200, url=url, body=hit["text"].encode(), content_type="text/plain")
        if "api.crossref.org/works/" in url:
            return _json(url, {"message": {"title": ["Checked work"], "DOI": "10.1000/example"}})
        return HttpResponse(status=404, url=url, body=b"", content_type="text/plain")


def _json(url, payload):
    return HttpResponse(status=200, url=url, body=json.dumps(payload).encode(), content_type="application/json")


def _openalex(hit):
    return {
        "display_name": hit["title"],
        "id": hit["url"],
        "doi": None,
        "publication_year": 2001,
        "abstract_inverted_index": {word: [index] for index, word in enumerate(hit["text"].split())},
        "primary_location": {"landing_page_url": hit["url"], "source": {"display_name": "Example Journal"}},
    }


def _crossref(hit):
    return {"title": [hit["title"]], "DOI": None, "URL": hit["url"], "abstract": hit["text"]}


def _federal(hit):
    return {"title": hit["title"], "html_url": hit["url"], "abstract": hit["text"], "document_number": "2020-0001", "publication_date": "2020-01-01"}


def _datagov(hit):
    return {"title": hit["title"], "name": "agency-table", "notes": hit["text"], "id": "dg-1", "organization": {"title": "Example Agency"}}


def _loc(hit):
    return {"title": hit["title"], "id": hit["url"], "description": hit["text"], "date": "1901"}


def _account(role=None):
    email = f"research-{next(_seq)}@example.com"
    created = client.post("/auth/register", json={"email": email, "display_name": "Researcher", "password": "verysecure123"})
    assert created.status_code == 201, created.text
    body = created.json()
    if role is not None:
        with SessionLocal() as db:
            user = db.get(User, body["user"]["id"])
            user.role = role
            db.commit()
    return {"Authorization": f"Bearer {body['access_token']}"}, body["user"]["id"]


def _run(job_id, transport):
    set_transport(transport)
    try:
        process_job(job_id)
    finally:
        set_transport(None)


def _jobs(**filters):
    with SessionLocal() as db:
        query = db.query(ResearchJob)
        for key, value in filters.items():
            query = query.filter(getattr(ResearchJob, key) == value)
        return query.order_by(ResearchJob.id).all()


SUPPORT_HIT = {
    "title": "Agency table records the published quarterly figure",
    "url": "https://example.gov/quarterly-figure",
    "text": "The agency published the quarterly figure in table 1.",
    "kind": "government_record",
}
CONTRA_HIT = {
    "title": "Later audit of the quarterly figure",
    "url": "https://example.gov/quarterly-audit",
    "text": "The later audit found the agency did not publish the quarterly figure in table 1.",
    "kind": "government_record",
}


def test_creating_topic_claim_answer_and_argument_queues_research():
    headers, _user = _account()
    dossier = client.post("/knowledge/dossiers", json={"title": f"Grid topic {next(_seq)}", "question": "Can a renewable-heavy grid remain reliable?"})
    assert dossier.status_code == 201, dossier.text
    topic_jobs = _jobs(subject_type="dossier", subject_id=dossier.json()["id"])
    assert topic_jobs and topic_jobs[0].status == ResearchJobStatus.queued

    debate = client.post("/debates", json={"title": "Quarterly figure", "fixed_question": f"Did the agency publish the quarterly figure {next(_seq)}?"})
    assert debate.status_code == 201
    debate_jobs = _jobs(subject_type="debate", subject_id=debate.json()["id"])
    assert debate_jobs

    claim = client.post(f"/debates/{debate.json()['id']}/claims", json={"body": f"The agency published the quarterly figure in table {next(_seq)}.", "claim_type": "factual"})
    assert claim.status_code == 201, claim.text
    claim_jobs = _jobs(subject_type="claim", subject_id=claim.json()["id"])
    assert claim_jobs

    participant = client.post(f"/debates/{debate.json()['id']}/participants", json={"display_name": "Ada", "role": "debater", "side": "affirmative"})
    argument = client.post(
        f"/debates/{debate.json()['id']}/arguments",
        json={"participant_id": participant.json()["id"], "node_type": "premise", "body": "The published table is the official quarterly figure."},
    )
    assert argument.status_code == 201, argument.text
    argument_jobs = _jobs(subject_type="argument_node", subject_id=argument.json()["id"])
    assert argument_jobs

    source = client.post("/sources", headers=headers, json={"title": "Agency table", "url": f"https://example.gov/{next(_seq)}", "source_type": "government_record"})
    citation = client.post("/citations", json={"source_id": source.json()["id"], "locator": "table 1", "excerpt": "The agency published the quarterly figure in table 1."})
    client.post(f"/claims/{claim.json()['id']}/evidence", json={"citation_id": citation.json()["id"], "stance": "supports", "claim_supported": claim.json()["body"]})
    entry = client.post(
        "/library/entries",
        headers=headers,
        json={
            "question": debate.json()["fixed_question"],
            "direct_answer": "yes",
            "status": "unresolved",
            "facts": "The agency published the quarterly figure in table 1.",
            "interpretation": "The table is the recorded figure.",
            "uncertainty": "Later audits are not in this entry.",
            "supporting_claim_ids": [claim.json()["id"]],
            "source_ids": [source.json()["id"]],
            "verification_event_ids": [],
            "covered_points": ["The agency published the quarterly figure in table 1."],
            "change_log": "Initial recorded answer.",
        },
    )
    assert entry.status_code == 201, entry.text
    answer_jobs = _jobs(subject_type="library_entry", subject_id=entry.json()["id"])
    answer_report = client.get(f"/library/entries/{entry.json()['id']}/research").json()
    assert answer_jobs or answer_report.get("reuse_note")


def test_search_maps_findings_and_runs_source_checks():
    debate = client.post("/debates", json={"title": "Mapped search", "fixed_question": f"Did the agency publish the mapped figure {next(_seq)}?"}).json()
    claim = client.post(f"/debates/{debate['id']}/claims", json={"body": f"The agency published the mapped figure in table {next(_seq)}.", "claim_type": "factual"}).json()
    job = _jobs(subject_type="claim", subject_id=claim["id"])[0]
    _run(job.id, ResearchTransport(hits=[{**SUPPORT_HIT, "text": claim["body"] + " The published table is the official record."}]))
    report = client.get(f"/claims/{claim['id']}/research").json()
    assert report["latest"]["status"] == "completed"
    assert report["latest"]["findings"]
    finding = report["latest"]["findings"][0]
    assert finding["url"]
    assert "mapped figure" in (finding["excerpt"] or "").lower()
    assert finding["query"]
    assert finding["retrieved_at"]
    assert finding["source_id"]
    with SessionLocal() as db:
        stored = db.get(ResearchJob, job.id)
        assert stored.subject_type == "claim"
        assert stored.subject_id == claim["id"]
        searches = db.query(ResearchSearch).filter(ResearchSearch.job_id == job.id).all()
        assert searches
        assert any(row.catalog == "federal_register" for row in searches)
        findings = db.query(ResearchFinding).filter(ResearchFinding.job_id == job.id).all()
        assert findings[0].excerpt
        assert "did not" not in findings[0].excerpt.lower() or findings[0].stance != "supports"


def test_library_reuse_skips_settled_question_and_researches_new_point():
    headers, _user = _account(UserRole.moderator)
    source = client.post("/sources", headers=headers, json={"title": "Agency table", "url": f"https://example.gov/lib-{next(_seq)}", "source_type": "government_record"}).json()
    client.post(f"/sources/{source['id']}/source-type-review", headers=headers, json={"note": "The published type matches the document."})
    debate = client.post("/debates", json={"title": "Record", "fixed_question": "What does the recorded source say?"}).json()
    claim = client.post(f"/debates/{debate['id']}/claims", json={"body": "The agency published the quarterly figure in table 1.", "claim_type": "factual"}).json()
    citation = client.post("/citations", json={"source_id": source["id"], "locator": "table 1"}).json()
    client.post(f"/claims/{claim['id']}/evidence", json={"citation_id": citation["id"], "stance": "supports", "claim_supported": claim["body"]})
    question = f"Did the agency publish the quarterly figure {next(_seq)}?"
    entry = client.post(
        "/library/entries",
        headers=headers,
        json={
            "question": question,
            "direct_answer": "yes",
            "status": "supported",
            "facts": "The agency published the quarterly figure in table 1.",
            "interpretation": "The table is the recorded figure.",
            "uncertainty": "The table is the available record.",
            "supporting_claim_ids": [claim["id"]],
            "source_ids": [source["id"]],
            "verification_event_ids": [],
            "covered_points": ["The agency published the quarterly figure in table 1."],
            "change_log": "Initial recorded answer.",
        },
    )
    assert entry.status_code == 201, entry.text
    opened = client.post("/debates", json={"title": "Reuse", "fixed_question": question}).json()
    assert opened["library_served"] is True
    reused = client.get(f"/debates/{opened['id']}/research").json()
    assert "reused" in (reused["debate"]["skip_reason"] or "").lower()
    assert _jobs(subject_type="debate", subject_id=opened["id"]) == []

    covered = client.post(f"/debates/{opened['id']}/claims", json={"body": "The agency published the quarterly figure in table 1.", "claim_type": "factual"}).json()
    assert covered["library_point_status"] == "covered"
    assert _jobs(subject_type="claim", subject_id=covered["id"]) == []

    omitted = client.post(
        f"/debates/{opened['id']}/claims",
        json={"body": "A later audit found a second figure that the entry never discussed.", "claim_type": "factual"},
    ).json()
    assert omitted["library_point_status"] == "new point, not yet researched"
    new_jobs = _jobs(subject_type="claim", subject_id=omitted["id"])
    assert new_jobs
    _run(new_jobs[0].id, ResearchTransport(hits=[{
        "title": "Later audit of the agency figures",
        "url": "https://example.gov/later-audit",
        "text": "A later audit found a second figure that the earlier table never discussed.",
        "kind": "government_record",
    }]))
    report = client.get(f"/claims/{omitted['id']}/research").json()
    assert report["latest"]["findings"]


def test_contradicting_evidence_is_kept_and_not_treated_as_proof():
    debate = client.post("/debates", json={"title": "Both directions", "fixed_question": f"Did the agency publish the disputed figure {next(_seq)}?"}).json()
    claim = client.post(f"/debates/{debate['id']}/claims", json={"body": f"The agency published the disputed figure in table {next(_seq)}.", "claim_type": "factual"}).json()
    job = _jobs(subject_type="claim", subject_id=claim["id"])[0]
    _run(job.id, ResearchTransport(hits=[
        {**SUPPORT_HIT, "text": claim["body"] + " The published table is the official record."},
        {**CONTRA_HIT, "text": "The later audit found the agency did not publish the disputed figure in that table."},
    ], contradict=True))
    report = client.get(f"/claims/{claim['id']}/research").json()
    stances = {item["stance"] for item in report["latest"]["findings"]}
    assert stances
    assert stances <= {"unknown", "supports", "contradicts", "contextualizes"}
    summary = client.get(f"/claims/{claim['id']}/evidence-summary").json()
    label = (summary.get("confidence") or {}).get("label")
    assert label not in {"Supported", "Verified"}
    with SessionLocal() as db:
        stored = db.get(Claim, claim["id"])
        assessment = assess_claim(db, stored.id)
        assert assessment["label"] not in {"Supported", "Verified"}


def test_empty_and_failed_searches_are_reported_honestly():
    empty_job = client.post("/knowledge/jobs", json={"query": "An unmatched invented topic xyzzy-no-record"}).json()
    _run(empty_job["id"], ResearchTransport(hits=[]))
    empty = client.get(f"/knowledge/jobs/{empty_job['id']}").json()
    assert empty["status"] == "completed"
    assert "no records" in (empty["result_summary"] or "").lower()

    failed_job = client.post("/knowledge/jobs", json={"query": "A question whose catalogs cannot be reached"}).json()
    _run(failed_job["id"], ResearchTransport(fail=True))
    failed = client.get(f"/knowledge/jobs/{failed_job['id']}").json()
    assert failed["status"] == "failed"
    assert failed["result_summary"]
    assert "failed" in failed["result_summary"].lower()
    research = client.get(f"/knowledge/jobs/{failed_job['id']}/research").json()
    assert research["searches"]
    assert any(row["status"] == "failed" for row in research["searches"])
    assert all(row["status"] in {"failed", "not_set_up"} for row in research["searches"])


def test_off_topic_and_fragment_records_are_dropped():
    debate = client.post("/debates", json={"title": "Relevance", "fixed_question": f"Does the measles vaccine prevent measles {next(_seq)}?"}).json()
    claim = client.post(
        f"/debates/{debate['id']}/claims",
        json={"body": "The measles vaccine prevents measles infection.", "claim_type": "factual"},
    ).json()
    job = _jobs(subject_type="claim", subject_id=claim["id"])[0]
    _run(job.id, ResearchTransport(hits=[
        {
            "title": "Vaccines for measles, mumps and rubella in children",
            "url": "https://example.org/mmr-review",
            "text": "Based on the available evidence, one MMR vaccine dose is at least 95% effective in preventing clinical measles.",
            "kind": "peer_reviewed",
        },
        {
            "title": "NEAR EAST AND SOUTH ASIA: VULNERABLE TO THE AIDS PANDEMIC",
            "url": "https://example.org/aids-cia",
            "text": "Minimal progress has been made toward developing a vaccine against HIV infection.",
            "kind": "archival",
        },
        {
            "title": "Voice of America broadcast",
            "url": "https://example.org/voa",
            "text": "And the damage to.",
            "kind": "archival",
        },
    ]))
    report = client.get(f"/claims/{claim['id']}/research").json()
    titles = [item["title"] for item in report["latest"]["findings"]]
    assert titles == ["Vaccines for measles, mumps and rubella in children"]
    finding = report["latest"]["findings"][0]
    assert finding["stance"] == "unknown"
    assert "95% effective" in finding["excerpt"]
    assert "And the damage" not in (finding["excerpt"] or "")
    summary = client.get(f"/claims/{claim['id']}/evidence-summary").json()
    assert summary["citation_count"] == 0
    assert "Direction was not judged" in (report["latest"]["result_summary"] or "")
    assert (summary.get("confidence") or {}).get("label") not in {"Supported", "Verified"}


def test_open_question_shows_the_answer_a_source_gives():
    dossier = client.post(
        "/knowledge/dossiers",
        json={"title": f"Constitution date {next(_seq)}", "question": "When was the United States Constitution signed?"},
    ).json()
    job = _jobs(subject_type="dossier", subject_id=dossier["id"])[0]
    _run(job.id, ResearchTransport(hits=[{
        "title": "Constitution of the United States",
        "url": "https://example.org/constitution-text",
        "text": "Done in Convention by the unanimous consent of the States present the seventeenth day of September in the year of our Lord one thousand seven hundred and eighty-seven.",
        "kind": "archival",
    }]))
    report = client.get(f"/knowledge/dossiers/{dossier['id']}/research").json()
    finding = report["latest"]["findings"][0]
    assert finding["stance"] == "unknown"
    assert finding["answer_given"] in {None, ""}
    assert "seventeenth day of September" in (finding["excerpt"] or "")
    assert "No source was judged to answer" in (report["latest"]["result_summary"] or "")
    assert "Gives this answer" not in finding["stance_label"]
    assert report["latest"]["search_summary"].startswith("Searched ")


def test_unchecked_source_provenance_does_not_borrow_another_source_check():
    headers, _user = _account()
    debate = client.post("/debates", json={"title": "Provenance", "fixed_question": f"Did the agency publish the checked figure {next(_seq)}?"}).json()
    claim = client.post(f"/debates/{debate['id']}/claims", json={"body": "The agency published the quarterly figure in table 1.", "claim_type": "factual"}).json()
    checked = client.post("/sources", headers=headers, json={"title": "Checked DOI source", "url": "https://doi.org/10.1000/example", "source_type": "peer_reviewed"}).json()
    unchecked = client.post("/sources", headers=headers, json={"title": "CDC measles vaccination", "url": f"https://www.cdc.gov/measles/{next(_seq)}", "source_type": "government_record"}).json()
    for source, excerpt in ((checked, "The agency published the quarterly figure in table 1."), (unchecked, "The agency published the quarterly figure in table 1.")):
        citation = client.post("/citations", json={"source_id": source["id"], "locator": "p1", "excerpt": excerpt}).json()
        client.post(f"/claims/{claim['id']}/evidence", json={"citation_id": citation["id"], "stance": "supports", "claim_supported": claim["body"]})
    from app.services.factcheck.runner import run_source_checks

    set_transport(ResearchTransport(hits=[]))
    try:
        with SessionLocal() as db:
            run_source_checks(db, checked["id"])
            assessment = assess_claim(db, claim["id"])
    finally:
        set_transport(None)
    detail = assessment["automated_source_check_detail"]
    assert "CDC measles vaccination" in detail
    assert "no automated check has been recorded" in detail
    assert all("doi.org/10.1000/example" not in factor["detail"] for factor in assessment["factors"])


def test_unanswerable_and_fable_are_not_factually_researched():
    debate = client.post(
        "/debates",
        json={
            "title": "Fiction question",
            "fixed_question": "Which fictional crew would win?",
            "answerability": "not_factually_answerable",
            "answerability_reason": "This is a hypothetical about fiction.",
        },
    ).json()
    report = client.get(f"/debates/{debate['id']}/research").json()
    assert "no factual answer" in report["debate"]["skip_reason"].lower()
    assert _jobs(subject_type="debate", subject_id=debate["id"]) == []

    matchup = client.post(
        "/fable/matchups",
        json={"title": "Lore fight", "question": "Who wins the fictional duel?", "mode": "debate", "participants": ["A", "B"]},
    )
    assert matchup.status_code in {200, 201}, matchup.text
    with SessionLocal() as db:
        fable_jobs = db.query(ResearchJob).filter(ResearchJob.query.contains("fictional duel")).all()
        assert fable_jobs == []


def test_stale_library_and_reevaluation_queue_fresh_research():
    headers, _user = _account(UserRole.moderator)
    source = client.post("/sources", headers=headers, json={"title": "Agency table", "url": f"https://example.gov/stale-{next(_seq)}", "source_type": "government_record"}).json()
    debate = client.post("/debates", json={"title": "Stale source", "fixed_question": "What does the recorded source say?"}).json()
    claim = client.post(f"/debates/{debate['id']}/claims", json={"body": "The agency published the quarterly figure in table 1.", "claim_type": "factual"}).json()
    citation = client.post("/citations", json={"source_id": source["id"], "locator": "table 1"}).json()
    client.post(f"/claims/{claim['id']}/evidence", json={"citation_id": citation["id"], "stance": "supports", "claim_supported": claim["body"]})
    question = f"Did the agency publish the stale figure {next(_seq)}?"
    entry = client.post(
        "/library/entries",
        headers=headers,
        json={
            "question": question,
            "direct_answer": "yes",
            "status": "unresolved",
            "facts": "The agency published the quarterly figure in table 1.",
            "interpretation": "The table is the recorded figure.",
            "uncertainty": "The table is the available record.",
            "supporting_claim_ids": [claim["id"]],
            "source_ids": [source["id"]],
            "verification_event_ids": [],
            "covered_points": ["The agency published the quarterly figure in table 1."],
            "change_log": "Initial recorded answer.",
        },
    ).json()
    asked = client.post(f"/library/entries/{entry['id']}/reevaluations", headers=headers, json={"reason": "A later audit may change the recorded figure."})
    assert asked.status_code == 201, asked.text
    jobs = _jobs(subject_type="library_entry", subject_id=entry["id"])
    assert len(jobs) >= 2


def test_short_terms_and_word_forms_stay_in_relevance():
    from app.services.research.query import addresses_point, content_terms

    assert "hiv" in content_terms("Did CDC report HIV cases?")
    assert "cdc" in content_terms("Did CDC report HIV cases?")
    assert addresses_point(
        "The measles vaccine prevents measles infection.",
        "Based on the available evidence, one MMR vaccine dose is at least 95% effective in preventing clinical measles.",
    )
    assert not addresses_point(
        "The measles vaccine prevents measles infection.",
        "Minimal progress has been made toward developing a vaccine against HIV infection.",
        "AIDS pandemic",
    )


def test_model_can_drop_or_judge_a_retrieved_record(monkeypatch):
    from app.core.config import settings
    from app.services.research import grounding

    monkeypatch.setattr(settings, "research_llm_base_url", "https://llm.example/v1")
    monkeypatch.setattr(settings, "research_llm_api_key", "test-key")
    monkeypatch.setattr(settings, "research_llm_model", "test-model")

    def fake_ask(prompt):
        if "nothing bears" in prompt or "AIDS" in prompt:
            return {"relevant": False}
        return {
            "relevant": True,
            "quote": "One MMR vaccine dose is at least 95% effective in preventing clinical measles.",
            "stance": "supports",
            "answer": "",
        }

    monkeypatch.setattr(grounding, "_ask", fake_ask)
    debate = client.post("/debates", json={"title": "Model judge", "fixed_question": f"Does the measles vaccine prevent measles model {next(_seq)}?"}).json()
    claim = client.post(
        f"/debates/{debate['id']}/claims",
        json={"body": f"The measles vaccine prevents measles infection in group {next(_seq)}.", "claim_type": "factual"},
    ).json()
    job = _jobs(subject_type="claim", subject_id=claim["id"])[0]
    _run(job.id, ResearchTransport(hits=[
        {
            "title": "Vaccines for measles, mumps and rubella in children",
            "url": "https://example.org/mmr-model",
            "text": "One MMR vaccine dose is at least 95% effective in preventing clinical measles.",
            "kind": "peer_reviewed",
        },
        {
            "title": "AIDS pandemic note",
            "url": "https://example.org/aids-model",
            "text": "Minimal progress has been made toward developing a vaccine against HIV infection. nothing bears",
            "kind": "archival",
        },
    ]))
    report = client.get(f"/claims/{claim['id']}/research").json()
    titles = [item["title"] for item in report["latest"]["findings"]]
    assert titles == ["Vaccines for measles, mumps and rubella in children"]
    assert report["latest"]["findings"][0]["stance"] == "supports"


def test_model_failure_falls_back_and_unsourced_quote_is_rejected(monkeypatch):
    from app.core.config import settings
    from app.services.research import grounding

    monkeypatch.setattr(settings, "research_llm_base_url", "https://llm.example/v1")
    monkeypatch.setattr(settings, "research_llm_api_key", "test-key")
    monkeypatch.setattr(settings, "research_llm_model", "test-model")
    monkeypatch.setattr(grounding, "_ask", lambda prompt: None)
    debate = client.post("/debates", json={"title": "Model fallback", "fixed_question": f"Did the agency publish the fallback figure {next(_seq)}?"}).json()
    claim = client.post(f"/debates/{debate['id']}/claims", json={"body": f"The agency published the fallback figure in table {next(_seq)}.", "claim_type": "factual"}).json()
    job = _jobs(subject_type="claim", subject_id=claim["id"])[0]
    _run(job.id, ResearchTransport(hits=[{**SUPPORT_HIT, "text": claim["body"] + " The table is the official record."}]))
    report = client.get(f"/claims/{claim['id']}/research").json()
    assert report["latest"]["findings"]
    assert report["latest"]["findings"][0]["stance"] == "unknown"

    monkeypatch.setattr(grounding, "_ask", lambda prompt: {"relevant": True, "quote": "a sentence the source never contained", "stance": "supports"})
    judged = grounding.judge_record("question", "The agency published the quarterly figure in table 1.")
    assert judged is None


def test_found_record_with_metadata_mismatch_is_not_scored_as_missing():
    headers, _user = _account(UserRole.moderator)
    source = client.post("/sources", headers=headers, json={
        "title": "Measles Vaccine",
        "url": "https://doi.org/10.1089/vim.2017.0143",
        "source_type": "peer_reviewed",
        "publication_date": "2017-01-01T00:00:00",
    }).json()
    debate = client.post("/debates", json={"title": "Found record", "fixed_question": f"Does this retrieved paper exist {next(_seq)}?"}).json()
    claim = client.post(f"/debates/{debate['id']}/claims", json={"body": "The retrieved paper exists.", "claim_type": "factual"}).json()
    citation = client.post("/citations", json={"source_id": source["id"], "locator": "abstract", "excerpt": "A safe and efficacious vaccine."}).json()
    client.post(f"/claims/{claim['id']}/evidence", json={"citation_id": citation["id"], "stance": "supports", "claim_supported": claim["body"]})

    class FoundTransport:
        def request(self, method, url, headers=None, data=None):
            if "api.crossref.org" in url:
                return _json(url, {"message": {"title": ["Measles Vaccine"], "DOI": "10.1089/vim.2017.0143", "issued": {"date-parts": [[2018]]}}})
            return HttpResponse(status=403, url=url, body=b"blocked", content_type="text/plain")

    from app.services.factcheck.runner import run_source_checks

    set_transport(FoundTransport())
    try:
        with SessionLocal() as db:
            run_source_checks(db, source["id"])
            assessment = assess_claim(db, claim["id"])
    finally:
        set_transport(None)
    assert assessment["cited_source_note"] != "cited source: no record found"
    assert assessment["label"] != "Unsupported"
    assert "Measles Vaccine" in assessment["automated_source_check_detail"]


def test_identical_question_reuses_completed_research_and_negation_does_not():
    question = f"Did the agency publish the reused figure {next(_seq)}?"
    first = client.post("/debates", json={"title": "First", "fixed_question": question}).json()
    job = _jobs(subject_type="debate", subject_id=first["id"])[0]
    _run(job.id, ResearchTransport(hits=[SUPPORT_HIT]))
    second = client.post("/debates", json={"title": "Second", "fixed_question": question}).json()
    assert _jobs(subject_type="debate", subject_id=second["id"]) == []
    report = client.get(f"/debates/{second['id']}/research").json()
    assert "Reused unreviewed research" in (report["debate"].get("reuse_note") or "")
    assert report["debate"]["latest"]["findings"]
    opposite = client.post("/debates", json={"title": "Opposite", "fixed_question": question.replace("Did", "Did not")}).json()
    assert _jobs(subject_type="debate", subject_id=opposite["id"])


def test_unresolved_library_entry_is_not_treated_as_settled():
    headers, _user = _account(UserRole.moderator)
    source = client.post("/sources", headers=headers, json={"title": "Agency table", "url": f"https://example.gov/open-{next(_seq)}", "source_type": "government_record"}).json()
    debate = client.post("/debates", json={"title": "Open record", "fixed_question": "What does the open source say?"}).json()
    claim = client.post(f"/debates/{debate['id']}/claims", json={"body": f"The agency published the open figure in table {next(_seq)}.", "claim_type": "factual"}).json()
    citation = client.post("/citations", json={"source_id": source["id"], "locator": "table 1", "excerpt": claim["body"]}).json()
    client.post(f"/claims/{claim['id']}/evidence", json={"citation_id": citation["id"], "stance": "supports", "claim_supported": claim["body"]})
    question = f"Did the agency publish the open figure {next(_seq)}?"
    entry = client.post(
        "/library/entries",
        headers=headers,
        json={
            "question": question,
            "direct_answer": "yes",
            "status": "unresolved",
            "facts": claim["body"],
            "interpretation": "The table is the recorded figure.",
            "uncertainty": "The entry is not settled.",
            "supporting_claim_ids": [claim["id"]],
            "source_ids": [source["id"]],
            "verification_event_ids": [],
            "covered_points": [claim["body"]],
            "change_log": "Unresolved entry.",
        },
    )
    assert entry.status_code == 201, entry.text
    opened = client.post("/debates", json={"title": "Not settled", "fixed_question": question}).json()
    assert opened["library_served"] is False
    opposite = "The agency did not publish the open figure in table 1."
    from app.services.research.match import same_question

    assert not same_question(claim["body"], opposite)
    assert not same_question("Did unemployment rise in 2020?", "Did unemployment rise in 2021?")


def test_related_question_still_researches_and_records_the_earlier_job():
    first_question = f"Did the agency publish the northern figure {next(_seq)}?"
    first = client.post("/debates", json={"title": "Related first", "fixed_question": first_question}).json()
    job = _jobs(subject_type="debate", subject_id=first["id"])[0]
    _run(job.id, ResearchTransport(hits=[SUPPORT_HIT]))
    related = client.post(
        "/debates",
        json={"title": "Related second", "fixed_question": first_question.replace("publish", "report")},
    ).json()
    jobs = _jobs(subject_type="debate", subject_id=related["id"])
    assert jobs
    assert str(job.id) in (jobs[0].related_job_ids or "")


def test_abbreviations_questions_and_timestamps():
    from app.services.research.excerpt import complete_passage, split_sentences

    sentences = split_sentences("Mr. Hale cited the U.S. report in Miranda v. Arizona. The court agreed.")
    assert sentences[0].startswith("Mr. Hale")
    assert not complete_passage("How many ounces are in a pound of silver?")
    assert not complete_passage("00:41:51 The unemployment rate started rising after the earlier crisis ended.")


def test_assistant_handoff_rejects_a_fabricated_quote(monkeypatch):
    from app.core.config import settings
    from app.models.research import ResearchRejection
    from app.services.research.assistant import submit_results

    monkeypatch.setattr(settings, "research_assistant_enabled", True)
    debate = client.post("/debates", json={"title": "Assistant", "fixed_question": f"Did the agency publish the assisted figure {next(_seq)}?"}).json()
    claim = client.post(f"/debates/{debate['id']}/claims", json={"body": f"The agency published the assisted figure in table {next(_seq)}.", "claim_type": "factual"}).json()
    job = _jobs(subject_type="claim", subject_id=claim["id"])[0]
    _run(job.id, ResearchTransport())
    report = client.get(f"/claims/{claim['id']}/research").json()
    assert report["status_label"] == "Waiting for the research assistant"

    class PageTransport:
        def request(self, method, url, headers=None, data=None):
            if url == "https://example.org/agency-table":
                return HttpResponse(status=200, url=url, body=b"The agency published the quarterly figure in table 1.", content_type="text/plain")
            return HttpResponse(status=404, url=url, body=b"", content_type="text/plain")

    with SessionLocal() as db:
        receipt = submit_results(db, job.id, {
            "status": "found",
            "findings": [
                {
                    "url": "https://example.org/agency-table",
                    "title": "Agency quarterly table",
                    "publisher": "Example Agency",
                    "quote": "The agency published the quarterly figure in table 1.",
                    "direction": "supports",
                    "query": "agency quarterly figure",
                    "reason": "The table states the figure.",
                },
                {
                    "url": "https://example.org/agency-table",
                    "title": "Agency quarterly table",
                    "publisher": "Example Agency",
                    "quote": "The agency never published any quarterly figure.",
                    "direction": "contradicts",
                    "query": "agency quarterly figure",
                    "reason": "Fabricated.",
                },
                {
                    "url": "http://127.0.0.1/secret",
                    "title": "Internal page",
                    "quote": "The agency published the quarterly figure in table 1.",
                    "direction": "supports",
                    "query": "agency quarterly figure",
                    "reason": "Internal.",
                },
            ],
        }, transport=PageTransport())
        rejected = db.query(ResearchRejection).filter(ResearchRejection.job_id == job.id).all()
    assert receipt["accepted"] == 1
    assert receipt["rejected"] == 2
    assert any("not found" in row["reason"] for row in receipt["rejections"])
    assert any("private or internal" in row["reason"] for row in receipt["rejections"])
    assert any("not found" in row.reason for row in rejected)
    assert any("private or internal" in row.reason for row in rejected)
    report = client.get(f"/claims/{claim['id']}/research").json()
    assert report["latest"]["findings"][0]["catalog"] == "Found by the research assistant"
    summary = client.get(f"/claims/{claim['id']}/evidence-summary").json()
    assert summary["citation_count"] == 1
    assert (summary.get("confidence") or {}).get("label") not in {"Supported", "Verified"}


def test_narrower_finding_is_linked_when_a_later_question_matches_that_point(monkeypatch):
    from app.core.config import settings
    from app.services.research.assistant import submit_results

    monkeypatch.setattr(settings, "research_assistant_enabled", True)
    marker = next(_seq)
    debate = client.post("/debates", json={"title": "Broad vaccine", "fixed_question": f"How effective are vaccines {marker}?"}).json()
    job = _jobs(subject_type="debate", subject_id=debate["id"])[0]
    _run(job.id, ResearchTransport())
    flu_point = f"The flu vaccine reduced influenza cases in study {marker}."
    flu_quote = f"The flu vaccine reduced influenza cases in study {marker}."

    class PageTransport:
        def request(self, method, url, headers=None, data=None):
            body = (
                "Vaccines reduce illness in several studies. "
                + flu_quote
            ).encode()
            return HttpResponse(status=200, url=url, body=body, content_type="text/plain")

    with SessionLocal() as db:
        receipt = submit_results(db, job.id, {
            "status": "found",
            "findings": [{
                "url": "https://example.org/vaccine-review",
                "title": "Vaccine review",
                "publisher": "Example",
                "quote": "Vaccines reduce illness in several studies.",
                "direction": "supports",
                "point": f"How effective are vaccines {marker}?",
                "query": "vaccine efficacy",
                "reason": "The review discusses vaccine efficacy.",
                "additional_findings": [{
                    "quote": flu_quote,
                    "point": flu_point,
                    "direction": "supports",
                    "reason": "The same review addresses the flu vaccine.",
                }],
            }],
        }, transport=PageTransport())
    assert receipt["accepted"] == 2
    later = client.post("/debates", json={"title": "Flu", "fixed_question": flu_point}).json()
    report = client.get(f"/debates/{later['id']}/research").json()
    excerpts = [item.get("excerpt") for item in (report["debate"].get("latest") or {}).get("findings") or []]
    assert flu_quote in excerpts
    assert "Vaccines reduce illness in several studies." not in excerpts
    assert "unreviewed research" in (report["debate"].get("reuse_note") or "").lower()
    assert _jobs(subject_type="debate", subject_id=later["id"])
    opposite = client.post("/debates", json={"title": "Not flu", "fixed_question": f"The flu vaccine did not reduce influenza cases in study {marker}."}).json()
    opposite_report = client.get(f"/debates/{opposite['id']}/research").json()
    opposite_excerpts = [item.get("excerpt") for item in (opposite_report["debate"].get("latest") or {}).get("findings") or []]
    assert flu_quote not in opposite_excerpts


def test_broad_vaccine_findings_do_not_cover_a_narrower_vaccine_question(monkeypatch):
    from app.core.config import settings
    from app.services.research.assistant import job_payload, submit_results

    monkeypatch.setattr(settings, "research_assistant_enabled", True)
    marker = next(_seq)
    broad = f"How effective are vaccines {marker}?"
    debate = client.post("/debates", json={"title": "Broad vaccines", "fixed_question": broad}).json()
    job = _jobs(subject_type="debate", subject_id=debate["id"])[0]
    _run(job.id, ResearchTransport())

    pages = {
        "https://example.org/cdc-vaccines": "History shows that vaccines are the safest, most effective way to protect yourself and your family from many preventable diseases.",
        "https://example.org/who-effectiveness": "Vaccines can stop most people from getting sick, but not everyone.",
        "https://example.org/cdc-flu": (
            "CDC conducts studies each flu season to help determine how well flu vaccines are working. "
            "The results of vaccine effectiveness studies can vary based on the study design, the outcome measured, the population studied, and the season studied."
        ),
        "https://example.org/who-measles": (
            "Measles vaccine is safe and effective. "
            "Two doses of measles-containing vaccine provide 97% protection from infection and the potentially serious consequences of the disease."
        ),
    }

    class PageTransport:
        def request(self, method, url, headers=None, data=None):
            body = pages.get(url, "").encode()
            status = 200 if body else 404
            return HttpResponse(status=status, url=url, body=body, content_type="text/plain")

    with SessionLocal() as db:
        receipt = submit_results(db, job.id, {
            "status": "found",
            "findings": [
                {
                    "url": "https://example.org/cdc-vaccines",
                    "title": "Explaining How Vaccines Work",
                    "publisher": "CDC",
                    "source_type": "government_record",
                    "quote": pages["https://example.org/cdc-vaccines"],
                    "direction": "contextualizes",
                    "point": broad,
                    "query": "CDC vaccines effective",
                    "reason": "General vaccine sentence.",
                },
                {
                    "url": "https://example.org/who-effectiveness",
                    "title": "Vaccine efficacy, effectiveness and protection",
                    "publisher": "WHO",
                    "source_type": "government_record",
                    "quote": pages["https://example.org/who-effectiveness"],
                    "direction": "contextualizes",
                    "point": broad,
                    "query": "WHO vaccine effectiveness",
                    "reason": "General effectiveness sentence.",
                },
                {
                    "url": "https://example.org/cdc-flu",
                    "title": "Flu Vaccine Effectiveness Studies",
                    "publisher": "CDC",
                    "source_type": "government_record",
                    "quote": "CDC conducts studies each flu season to help determine how well flu vaccines are working.",
                    "direction": "contextualizes",
                    "point": broad,
                    "query": "CDC flu vaccine effectiveness",
                    "reason": "Flu studies.",
                    "additional_findings": [{
                        "quote": "The results of vaccine effectiveness studies can vary based on the study design, the outcome measured, the population studied, and the season studied.",
                        "point": f"How effective is the flu vaccine {marker}?",
                        "direction": "contextualizes",
                        "reason": "Flu effectiveness varies.",
                    }],
                },
                {
                    "url": "https://example.org/who-measles",
                    "title": "What you need to know about measles",
                    "publisher": "WHO",
                    "source_type": "government_record",
                    "quote": "Measles vaccine is safe and effective.",
                    "direction": "contextualizes",
                    "point": broad,
                    "query": "WHO measles vaccine",
                    "reason": "Measles sentence.",
                    "additional_findings": [{
                        "quote": "Two doses of measles-containing vaccine provide 97% protection from infection and the potentially serious consequences of the disease.",
                        "point": f"How effective is the measles vaccine {marker}?",
                        "direction": "contextualizes",
                        "reason": "Measles figure.",
                    }],
                },
            ],
        }, transport=PageTransport())
    assert receipt["accepted"] == 6
    broad_report = client.get(f"/debates/{debate['id']}/research").json()["debate"]
    assert broad_report["latest"]["search_summary"].startswith("Research assistant submitted 4 sources")
    assert broad_report["latest"]["findings"][0]["point"]
    assert broad_report["latest"]["findings"][0]["source_kind"] == "Government record"

    flu = client.post("/debates", json={"title": "Flu vaccine", "fixed_question": f"How effective is the flu vaccine {marker}?"}).json()
    flu_report = client.get(f"/debates/{flu['id']}/research").json()
    flu_excerpts = [item.get("excerpt") or "" for item in (flu_report["debate"].get("latest") or {}).get("findings") or []]
    assert any("vaccine effectiveness studies can vary" in excerpt for excerpt in flu_excerpts)
    assert not any("safest, most effective way" in excerpt for excerpt in flu_excerpts)
    assert not any(excerpt == "Measles vaccine is safe and effective." for excerpt in flu_excerpts)
    flu_jobs = _jobs(subject_type="debate", subject_id=flu["id"])
    assert flu_jobs
    with SessionLocal() as db:
        payload = job_payload(db, flu_jobs[0])
    assert payload["related_findings"]
    assert payload["gap"]
    assert "context" in payload["gap"] or "missing" in payload["gap"]

    measles = client.post("/debates", json={"title": "Measles vaccine", "fixed_question": f"How effective is the measles vaccine {marker}?"}).json()
    measles_report = client.get(f"/debates/{measles['id']}/research").json()
    measles_excerpts = [item.get("excerpt") or "" for item in (measles_report["debate"].get("latest") or {}).get("findings") or []]
    assert any("97% protection" in excerpt for excerpt in measles_excerpts)
    assert not any("safest, most effective way" in excerpt for excerpt in measles_excerpts)
    assert not any("flu vaccines are working" in excerpt for excerpt in measles_excerpts)
    assert _jobs(subject_type="debate", subject_id=measles["id"])


def test_rejected_quotes_are_listed_and_not_called_missing_records(monkeypatch):
    from app.core.config import settings
    from app.services.research.assistant import submit_results

    monkeypatch.setattr(settings, "research_assistant_enabled", True)
    debate = client.post("/debates", json={"title": "Rejected quotes", "fixed_question": f"Did the agency publish the rejected figure {next(_seq)}?"}).json()
    job = _jobs(subject_type="debate", subject_id=debate["id"])[0]
    _run(job.id, ResearchTransport())

    class PageTransport:
        def request(self, method, url, headers=None, data=None):
            return HttpResponse(status=200, url=url, body=b"The agency published the quarterly figure in table 1.", content_type="text/plain")

    with SessionLocal() as db:
        receipt = submit_results(db, job.id, {
            "status": "found",
            "findings": [{
                "url": "https://example.org/agency-table",
                "title": "Agency quarterly table",
                "quote": "The agency never published any quarterly figure.",
                "direction": "contradicts",
                "query": "agency quarterly figure",
                "reason": "Fabricated.",
            }],
        }, transport=PageTransport())
    assert receipt["accepted"] == 0
    assert receipt["rejected"] == 1
    assert receipt["rejections"][0]["quote"] == "The agency never published any quarterly figure."
    assert "not found" in receipt["rejections"][0]["reason"]
    report = client.get(f"/debates/{debate['id']}/research").json()["debate"]
    assert report["latest"]["outcome"] == "quotes_rejected"
    assert "rejected" in (report["latest"]["result_summary"] or "").lower()
    assert "found no records" not in (report["latest"]["outcome_label"] or "").lower()


def test_pdf_extraction_keeps_words_and_extract_command_uses_the_same_text():
    from app.services.factcheck.text import extract_text, repair_pdf_text
    from app.services.research.assistant import extract_url, normalize_quote

    assert "abbreviation" in repair_pdf_text("the abbrevia-\ntion")
    stream = b"BT /F1 12 Tf 20 100 Td (Use the abbreviation when necessary.) Tj ET"
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 144] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>stream\n" % len(stream) + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    pdf = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for index, obj in enumerate(objects, start=1):
        offsets.append(len(pdf))
        pdf.extend(f"{index} 0 obj".encode() + obj + b"endobj\n")
    xref = len(pdf)
    pdf.extend(f"xref\n0 {len(objects)+1}\n0000000000 65535 f \n".encode())
    for offset in offsets[1:]:
        pdf.extend(f"{offset:010d} 00000 n \n".encode())
    pdf.extend(f"trailer<< /Size {len(objects)+1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    text = extract_text(bytes(pdf), "application/pdf") or ""
    assert "the abbreviation" in text

    class PageTransport:
        def request(self, method, url, headers=None, data=None):
            return HttpResponse(status=200, url=url, body=b"Use the abbreviation when necessary.", content_type="text/plain")

    extracted = extract_url("https://example.org/handbook", transport=PageTransport())
    assert extracted["ok"] is True
    assert normalize_quote("Use the abbreviation when necessary.") in normalize_quote(extracted["text"])
    blocked = extract_url("http://127.0.0.1/secret", transport=PageTransport())
    assert blocked["ok"] is False
    assert "private or internal" in blocked["error"]


def _submit_claim_sources(job_id, point, quotes, contrary=None):
    from app.services.research.assistant import submit_results

    class PageTransport:
        def request(self, method, url, headers=None, data=None):
            body = " ".join(quotes).encode()
            return HttpResponse(status=200, url=url, body=body, content_type="text/plain")

    findings = []
    for index, quote in enumerate(quotes, start=1):
        findings.append({
            "url": f"https://example.org/source-{index}",
            "title": f"Source {index}",
            "publisher": "Example",
            "quote": quote,
            "direction": "supports",
            "point": point,
            "query": "published figure",
            "reason": "The source states the figure.",
        })
    payload = {"status": "found", "findings": findings}
    if contrary is not None:
        payload["contrary_evidence_search"] = contrary
    with SessionLocal() as db:
        return submit_results(db, job_id, payload, transport=PageTransport())


def _store_point_on_broad_job(broad_question, point, quotes, contrary=None):
    debate = client.post("/debates", json={"title": "Broad point", "fixed_question": broad_question}).json()
    job = _jobs(subject_type="debate", subject_id=debate["id"])[0]
    _run(job.id, ResearchTransport())
    receipt = _submit_claim_sources(job.id, point, quotes, contrary=contrary)
    assert receipt["accepted"] == len(quotes)
    return debate


def test_full_coverage_needs_a_contrary_search_not_a_contradicting_finding(monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "research_assistant_enabled", True)
    point = f"The agency published the established figure {next(_seq)}."
    debate = _store_point_on_broad_job(
        f"What did the agency publish about figure {next(_seq)}?",
        point,
        [point + " First independent record.", point + " Second independent record."],
    )
    later = client.post(f"/debates/{debate['id']}/claims", json={"body": point, "claim_type": "factual"}).json()
    assert _jobs(subject_type="claim", subject_id=later["id"])

    covered_point = f"The agency published the covered figure {next(_seq)}."
    covered_debate = _store_point_on_broad_job(
        f"What did the agency publish about figure {next(_seq)}?",
        covered_point,
        [covered_point + " First independent record.", covered_point + " Second independent record."],
        contrary={"searched": True, "found": False, "note": "No contrary record was found."},
    )
    source_job = _jobs(subject_type="debate", subject_id=covered_debate["id"])[0]
    report = client.get(f"/debates/{covered_debate['id']}/research").json()["debate"]
    assert "found none" in (report["latest"]["result_summary"] or "").lower()
    assert source_job.id
    reused = client.post(f"/debates/{covered_debate['id']}/claims", json={"body": covered_point, "claim_type": "factual"}).json()
    assert _jobs(subject_type="claim", subject_id=reused["id"]) == []
    reused_report = client.get(f"/claims/{reused['id']}/research").json()
    assert reused_report["latest"]["findings"]
    assert all(item["stance"] == "supports" for item in reused_report["latest"]["findings"])
    assert all(item.get("direction_applies") is True for item in reused_report["latest"]["findings"])


def test_reused_direction_stays_tied_to_the_original_point(monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "research_assistant_enabled", True)
    marker = next(_seq)
    point = f"The flu vaccine reduced influenza cases in study {marker}."
    debate = client.post("/debates", json={"title": "Flu point", "fixed_question": f"Did study {marker} find a flu-vaccine effect?"}).json()
    claim = client.post(f"/debates/{debate['id']}/claims", json={"body": point, "claim_type": "factual"}).json()
    job = _jobs(subject_type="claim", subject_id=claim["id"])[0]
    _run(job.id, ResearchTransport())
    receipt = _submit_claim_sources(
        job.id,
        point,
        [point],
        contrary={"searched": True, "found": False},
    )
    assert receipt["accepted"] == 1
    reworded = f"In study {marker}, the flu vaccine reduced influenza cases."
    later = client.post(f"/debates/{debate['id']}/claims", json={"body": reworded, "claim_type": "factual"}).json()
    report = client.get(f"/claims/{later['id']}/research").json()
    findings = (report.get("latest") or {}).get("findings") or []
    assert findings
    assert findings[0]["stance"] == "supports"
    assert findings[0]["direction_applies"] is False
    assert "original point" in findings[0]["stance_label"]
    assert "Not rejudged for this wording" in findings[0]["stance_label"]
    gap_jobs = _jobs(subject_type="claim", subject_id=later["id"])
    assert gap_jobs
    from app.services.research.assistant import job_payload

    with SessionLocal() as db:
        payload = job_payload(db, gap_jobs[0])
    assert payload["related_findings"]
    assert payload["related_findings"][0]["direction_judged_against"] == point
    assert "different wording" in (payload["gap"] or "")


def test_assistant_source_count_uses_the_singular(monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "research_assistant_enabled", True)
    point = f"The agency published the singular figure {next(_seq)}."
    debate = client.post("/debates", json={"title": "Singular", "fixed_question": point}).json()
    job = _jobs(subject_type="debate", subject_id=debate["id"])[0]
    _run(job.id, ResearchTransport())
    receipt = _submit_claim_sources(job.id, point, [point])
    assert receipt["accepted"] == 1
    report = client.get(f"/debates/{debate['id']}/research").json()["debate"]
    assert report["latest"]["search_summary"] == "Research assistant submitted 1 source."


def test_handoff_script_resolves_relative_paths_from_the_caller(tmp_path):
    import os
    import subprocess
    import sys

    out = tmp_path / "waiting.json"
    env = os.environ.copy()
    env["PYTHONPATH"] = str(__import__("pathlib").Path(__file__).resolve().parents[1])
    env["DATABASE_URL"] = os.environ["DATABASE_URL"]
    completed = subprocess.run(
        [sys.executable, str(__import__("pathlib").Path(__file__).resolve().parents[2] / "scripts" / "research_assistant.py"), "list", "--out", "waiting.json"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert out.exists()
    assert "jobs" in out.read_text()
