# Research assistant handoff

The outside researcher is off unless `RESEARCH_ASSISTANT_ENABLED=true`. When it is on, new research jobs wait instead of running the built-in search. The workspace says the job is waiting for the research assistant.

A bot on the same machine can use the command-line script. It reads and writes JSON files and talks to the same database as EPIC.

```bash
PYTHONPATH=backend python3 scripts/research_assistant.py list --out waiting.json
PYTHONPATH=backend python3 scripts/research_assistant.py take --job 12 --assistant bot --out job-12.json
PYTHONPATH=backend python3 scripts/research_assistant.py submit --job 12 --results results-12.json --out receipt-12.json
PYTHONPATH=backend python3 scripts/research_assistant.py extract --url https://example.org/page --out page.json
```

Relative `--out` and `--results` paths are resolved from the directory where the command is run. The documented commands are meant to be run from the repository root.

`waiting.json` lists jobs. Each job includes the question or claim, scope, and what it is attached to:

```json
{
  "jobs": [
    {
      "job_id": 12,
      "question": "The agency published the quarterly figure in table 1.",
      "subject_type": "claim",
      "subject_id": 4,
      "debate_id": 2,
      "claim_id": 4,
      "library_entry_id": null,
      "dossier_id": null,
      "scope": {"geography": null, "timeframe": null, "population": null},
      "status": "waiting",
      "claimed_by": null,
      "related_findings": [],
      "gap": null
    }
  ]
}
```

Submit one of these result files.

Found sources:

```json
{
  "status": "found",
  "contrary_evidence_search": {
    "searched": true,
    "found": false,
    "note": "Searched for records that the figure was not published and found none."
  },
  "findings": [
    {
      "url": "https://example.org/agency-table",
      "identifier": null,
      "title": "Agency quarterly table",
      "publisher": "Example Agency",
      "source_type": "government_record",
      "quote": "The agency published the quarterly figure in table 1.",
      "direction": "supports",
      "answer_given": null,
      "query": "agency quarterly figure table",
      "reason": "The table states the published figure.",
      "point": "The agency published the quarterly figure in table 1.",
      "additional_findings": [
        {
          "quote": "A later note says the flu vaccine reduced influenza cases.",
          "point": "The flu vaccine reduced influenza cases.",
          "direction": "supports",
          "answer_given": null,
          "reason": "The same source also addresses the narrower flu-vaccine point."
        }
      ]
    }
  ]
}
```

Nothing relevant:

```json
{"status": "nothing_found", "findings": []}
```

Failed search:

```json
{"status": "failed", "error": "The assistant could not finish the search."}
```

`direction` must be one of `supports`, `contradicts`, `answers`, `contextualizes`, or `unknown`. Direction is judged against `point`, not against a later rewording of that point. For an open question, `answer_given` must appear in the quote. `point` is the specific point the quote addresses. It may be narrower than the original question. `additional_findings` can record other exact quotes from the same source, each with its own point. `source_type` is a suggestion such as `government_record` or `peer_reviewed`. EPIC stores it as unreviewed. EPIC verifies every quote against the text it retrieves.

`contrary_evidence_search` records whether the assistant looked for contrary evidence. Set `searched` to true and `found` to false when that search found none. Full reuse of a point requires independent answering sources and a recorded contrary-evidence search. It does not require that contrary evidence exists.

When a stored finding is reused for a differently worded question, EPIC shows the stored direction as judged against the original point. The gap job judges that finding again for the new wording.

When a job is filling a gap, `related_findings` lists the findings already linked to that point, and `gap` says what is still missing.

`extract` fetches a URL with the same private-address guard and returns the text EPIC uses to confirm quotes. Copy quotes from that text.

EPIC fetches each URL itself. The quote must appear in that retrieved text, allowing whitespace, hyphenated line breaks, and typographic differences. A quote that cannot be confirmed is rejected and recorded. The receipt lists each rejected quote and the reason. If every quote is rejected, the job says so rather than reporting that no records were found. A page that cannot be fetched is recorded as unconfirmed. Private and internal addresses are refused.

Confirmed findings use the same source checks and scoring gates as the built-in search. They are labeled as found by the research assistant. This path does not mark anything Verified. A finding is attached to a claim only when its direction was judged.

The same endpoints are available with header `X-EPIC-Assistant-Token` when `RESEARCH_ASSISTANT_TOKEN` is set:

- `GET /research/assistant/jobs`
- `POST /research/assistant/jobs/{job_id}/take` with `{"assistant_id": "bot"}`
- `POST /research/assistant/jobs/{job_id}/submit` with the result JSON
- `POST /research/assistant/extract` with `{"url": "https://example.org/page"}`

Optional webhook: set `RESEARCH_ASSISTANT_WEBHOOK_URL`, `RESEARCH_ASSISTANT_WEBHOOK_SECRET`, and `RESEARCH_ASSISTANT_WEBHOOK_HEADER`. Bursts are coalesced. The signature header is `t=<unix seconds>,v1=<hex HMAC-SHA256 of "<t>.<body>">`.

If the assistant does not respond within `RESEARCH_ASSISTANT_TIMEOUT_SECONDS`, EPIC runs the built-in search and says so. A paid model and web search can replace the bot later by using this same waiting, submit, and verification path.
