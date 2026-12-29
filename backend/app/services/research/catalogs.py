"""Public catalogs searched without a paid key.

Each adapter returns hits that the catalog actually listed. A network
failure is reported as failed, not as an empty successful search.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from urllib.parse import quote, urlencode

from app.core.config import settings
from app.services.factcheck.http import HttpResponse

PRIMARY_KINDS = {"primary_law", "government_record", "official_data"}


@dataclass
class CatalogHit:
    catalog: str
    catalog_label: str
    title: str
    url: str | None
    identifier: str | None
    snippet: str | None
    publisher: str | None = None
    author: str | None = None
    year: int | None = None
    source_kind: str = "unknown"
    retrieved_from: str | None = None


@dataclass
class CatalogResult:
    catalog: str
    catalog_label: str
    query: str
    direction: str
    status: str
    request_url: str
    http_status: int | None = None
    hits: list[CatalogHit] = field(default_factory=list)
    error_message: str | None = None


def _loads(response: HttpResponse):
    if response.error or response.status is None:
        return None
    try:
        return json.loads(response.body.decode("utf-8", errors="replace") or "null")
    except json.JSONDecodeError:
        return None


def _failed(catalog: str, label: str, query: str, direction: str, url: str, response: HttpResponse, detail: str) -> CatalogResult:
    return CatalogResult(
        catalog=catalog,
        catalog_label=label,
        query=query,
        direction=direction,
        status="failed",
        request_url=url,
        http_status=response.status,
        error_message=detail,
    )


def _ok(catalog: str, label: str, query: str, direction: str, url: str, response: HttpResponse, hits: list[CatalogHit]) -> CatalogResult:
    return CatalogResult(
        catalog=catalog,
        catalog_label=label,
        query=query,
        direction=direction,
        status="empty" if not hits else "ok",
        request_url=url,
        http_status=response.status,
        hits=hits,
    )


def _get(transport, url: str) -> HttpResponse:
    return transport.request("GET", url)


def _limit() -> int:
    return max(1, min(settings.research_hit_limit, 8))


def _year(value) -> int | None:
    if value is None:
        return None
    text = str(value)
    digits = "".join(ch for ch in text[:4] if ch.isdigit())
    if len(digits) == 4:
        year = int(digits)
        if 1000 <= year <= 2100:
            return year
    return None


def _openalex_abstract(inverted) -> str | None:
    if not isinstance(inverted, dict) or not inverted:
        return None
    positions: list[tuple[int, str]] = []
    for word, indexes in inverted.items():
        if not isinstance(indexes, list):
            continue
        for index in indexes:
            if isinstance(index, int):
                positions.append((index, str(word)))
    if not positions:
        return None
    return " ".join(word for _index, word in sorted(positions))


def search_openalex(transport, query: str, direction: str) -> CatalogResult:
    label = "OpenAlex scholarly catalog"
    url = "https://api.openalex.org/works?" + urlencode({"search": query, "per_page": _limit()})
    response = _get(transport, url)
    payload = _loads(response)
    if response.error or response.status is None or response.status >= 400 or not isinstance(payload, dict):
        return _failed("openalex", label, query, direction, url, response, response.error or f"OpenAlex returned HTTP {response.status}")
    hits = []
    for item in payload.get("results") or []:
        if not isinstance(item, dict):
            continue
        title = (item.get("display_name") or item.get("title") or "").strip()
        if not title:
            continue
        doi = (item.get("doi") or "") or None
        landing = item.get("id")
        primary = item.get("primary_location") or {}
        page = None
        if isinstance(primary, dict):
            page = primary.get("landing_page_url") or primary.get("pdf_url")
        hits.append(CatalogHit(
            catalog="openalex",
            catalog_label=label,
            title=title[:500],
            url=page or doi or landing,
            identifier=doi or landing,
            snippet=_openalex_abstract(item.get("abstract_inverted_index")),
            publisher=((item.get("primary_location") or {}).get("source") or {}).get("display_name")
            if isinstance(item.get("primary_location"), dict) else None,
            year=_year(item.get("publication_year")),
            source_kind="peer_reviewed",
            retrieved_from=url,
        ))
    return _ok("openalex", label, query, direction, url, response, hits)


def search_crossref(transport, query: str, direction: str) -> CatalogResult:
    label = "Crossref scholarly catalog"
    url = "https://api.crossref.org/works?" + urlencode({"query": query, "rows": _limit()})
    response = _get(transport, url)
    payload = _loads(response)
    if response.error or response.status is None or response.status >= 400 or not isinstance(payload, dict):
        return _failed("crossref", label, query, direction, url, response, response.error or f"Crossref returned HTTP {response.status}")
    hits = []
    message = payload.get("message") if isinstance(payload.get("message"), dict) else {}
    for item in message.get("items") or []:
        if not isinstance(item, dict):
            continue
        titles = item.get("title") or []
        title = titles[0].strip() if titles else ""
        if not title:
            continue
        doi = item.get("DOI")
        authors = []
        for author in item.get("author") or []:
            if isinstance(author, dict):
                name = " ".join(part for part in (author.get("given"), author.get("family")) if part)
                if name:
                    authors.append(name)
        year = None
        issued = (item.get("issued") or {}).get("date-parts") or []
        if issued and issued[0]:
            year = _year(issued[0][0])
        hits.append(CatalogHit(
            catalog="crossref",
            catalog_label=label,
            title=title[:500],
            url=f"https://doi.org/{doi}" if doi else item.get("URL"),
            identifier=doi,
            snippet=item.get("abstract"),
            publisher=(item.get("container-title") or [None])[0],
            author=", ".join(authors) or None,
            year=year,
            source_kind="peer_reviewed",
            retrieved_from=url,
        ))
    return _ok("crossref", label, query, direction, url, response, hits)


def search_pubmed(transport, query: str, direction: str) -> CatalogResult:
    label = "PubMed biomedical catalog"
    search_url = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi?" + urlencode({
        "db": "pubmed",
        "retmode": "json",
        "retmax": _limit(),
        "term": query,
    })
    response = _get(transport, search_url)
    payload = _loads(response)
    if response.error or response.status is None or response.status >= 400 or not isinstance(payload, dict):
        return _failed("pubmed", label, query, direction, search_url, response, response.error or f"PubMed returned HTTP {response.status}")
    ids = ((payload.get("esearchresult") or {}).get("idlist")) or []
    if not ids:
        return _ok("pubmed", label, query, direction, search_url, response, [])
    summary_url = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi?" + urlencode({
        "db": "pubmed",
        "retmode": "json",
        "id": ",".join(ids),
    })
    summary = _get(transport, summary_url)
    summary_payload = _loads(summary)
    if summary.error or summary.status is None or summary.status >= 400 or not isinstance(summary_payload, dict):
        return _failed("pubmed", label, query, direction, summary_url, summary, summary.error or f"PubMed summary returned HTTP {summary.status}")
    result = summary_payload.get("result") or {}
    hits = []
    for pmid in ids:
        item = result.get(str(pmid)) or {}
        title = (item.get("title") or "").strip()
        if not title:
            continue
        hits.append(CatalogHit(
            catalog="pubmed",
            catalog_label=label,
            title=title[:500],
            url=f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
            identifier=f"PMID:{pmid}",
            snippet=None,
            publisher=item.get("fulljournalname") or item.get("source"),
            author=", ".join(author.get("name") for author in (item.get("authors") or []) if isinstance(author, dict) and author.get("name")) or None,
            year=_year(item.get("pubdate")),
            source_kind="peer_reviewed",
            retrieved_from=summary_url,
        ))
    return _ok("pubmed", label, query, direction, search_url, response, hits)


def search_europe_pmc(transport, query: str, direction: str) -> CatalogResult:
    label = "Europe PMC scholarly catalog"
    url = "https://www.ebi.ac.uk/europepmc/webservices/rest/search?" + urlencode({
        "query": query,
        "format": "json",
        "pageSize": _limit(),
    })
    response = _get(transport, url)
    payload = _loads(response)
    if response.error or response.status is None or response.status >= 400 or not isinstance(payload, dict):
        return _failed("europe_pmc", label, query, direction, url, response, response.error or f"Europe PMC returned HTTP {response.status}")
    hits = []
    for item in ((payload.get("resultList") or {}).get("result")) or []:
        if not isinstance(item, dict):
            continue
        title = (item.get("title") or "").strip()
        if not title:
            continue
        pmid = item.get("pmid")
        doi = item.get("doi")
        page = f"https://europepmc.org/article/{item.get('source', 'MED')}/{item.get('id')}" if item.get("id") else None
        hits.append(CatalogHit(
            catalog="europe_pmc",
            catalog_label=label,
            title=title[:500],
            url=page or (f"https://doi.org/{doi}" if doi else None),
            identifier=doi or (f"PMID:{pmid}" if pmid else item.get("id")),
            snippet=item.get("abstractText"),
            publisher=item.get("journalTitle"),
            author=item.get("authorString"),
            year=_year(item.get("pubYear")),
            source_kind="peer_reviewed",
            retrieved_from=url,
        ))
    return _ok("europe_pmc", label, query, direction, url, response, hits)


def search_federal_register(transport, query: str, direction: str) -> CatalogResult:
    label = "Federal Register official records"
    url = "https://www.federalregister.gov/api/v1/documents.json?" + urlencode({
        "conditions[term]": query,
        "per_page": _limit(),
        "order": "relevance",
    })
    response = _get(transport, url)
    payload = _loads(response)
    if response.error or response.status is None or response.status >= 400 or not isinstance(payload, dict):
        return _failed("federal_register", label, query, direction, url, response, response.error or f"Federal Register returned HTTP {response.status}")
    hits = []
    for item in payload.get("results") or []:
        if not isinstance(item, dict):
            continue
        title = (item.get("title") or "").strip()
        if not title:
            continue
        hits.append(CatalogHit(
            catalog="federal_register",
            catalog_label=label,
            title=title[:500],
            url=item.get("html_url") or item.get("pdf_url"),
            identifier=item.get("document_number"),
            snippet=item.get("abstract"),
            publisher="Federal Register",
            year=_year(item.get("publication_date")),
            source_kind="government_record",
            retrieved_from=url,
        ))
    return _ok("federal_register", label, query, direction, url, response, hits)


def _not_set_up(catalog: str, label: str, query: str, direction: str, detail: str) -> CatalogResult:
    return CatalogResult(
        catalog=catalog,
        catalog_label=label,
        query=query,
        direction=direction,
        status="not_set_up",
        request_url="",
        error_message=detail,
    )


def search_courtlistener(transport, query: str, direction: str) -> CatalogResult:
    label = "CourtListener legal records"
    if not settings.courtlistener_api_token.strip():
        return _not_set_up("courtlistener", label, query, direction, "CourtListener is not set up. No token is configured.")
    url = "https://www.courtlistener.com/api/rest/v4/search/?" + urlencode({"q": query, "type": "o"})
    headers = {"Authorization": f"Token {settings.courtlistener_api_token.strip()}"}
    response = transport.request("GET", url, headers=headers or None)
    payload = _loads(response)
    if response.status in {401, 403}:
        return _failed("courtlistener", label, query, direction, url, response, "CourtListener refused the request. That is a failed search, not a missing record.")
    if response.error or response.status is None or response.status >= 400 or not isinstance(payload, dict):
        return _failed("courtlistener", label, query, direction, url, response, response.error or f"CourtListener returned HTTP {response.status}")
    hits = []
    for item in (payload.get("results") or [])[:_limit()]:
        if not isinstance(item, dict):
            continue
        title = (item.get("caseName") or item.get("case_name") or item.get("title") or "").strip()
        if not title:
            continue
        absolute = item.get("absolute_url") or ""
        page = absolute if str(absolute).startswith("http") else (f"https://www.courtlistener.com{absolute}" if absolute else None)
        hits.append(CatalogHit(
            catalog="courtlistener",
            catalog_label=label,
            title=title[:500],
            url=page,
            identifier=str(item.get("id") or item.get("cluster_id") or ""),
            snippet=item.get("snippet") or item.get("syllabus"),
            publisher=item.get("court") or "CourtListener",
            year=_year(item.get("dateFiled") or item.get("date_filed")),
            source_kind="primary_law",
            retrieved_from=url,
        ))
    return _ok("courtlistener", label, query, direction, url, response, hits)


def search_datagov(transport, query: str, direction: str) -> CatalogResult:
    label = "Data.gov official datasets"
    url = "https://catalog.data.gov/search?" + urlencode({"q": query, "per_page": _limit()})
    response = transport.request("GET", url, headers={"Accept": "application/json"})
    payload = _loads(response)
    if response.error or response.status is None or response.status >= 400 or not isinstance(payload, dict):
        return _failed("data_gov", label, query, direction, url, response, response.error or f"Data.gov returned HTTP {response.status}")
    hits = []
    for item in payload.get("results") or []:
        if not isinstance(item, dict):
            continue
        title = (item.get("title") or "").strip()
        if not title:
            continue
        dcat = item.get("dcat") if isinstance(item.get("dcat"), dict) else {}
        landing = dcat.get("landingPage")
        if isinstance(landing, dict):
            landing = landing.get("accessURL") or landing.get("url")
        identifier = item.get("identifier") or item.get("slug")
        publisher = item.get("publisher")
        if isinstance(publisher, dict):
            publisher = publisher.get("name")
        hits.append(CatalogHit(
            catalog="data_gov",
            catalog_label=label,
            title=title[:500],
            url=(landing if isinstance(landing, str) else None) or (identifier if isinstance(identifier, str) and identifier.startswith("http") else None) or (f"https://catalog.data.gov/dataset/{item.get('slug')}" if item.get("slug") else None),
            identifier=identifier,
            snippet=item.get("description") or dcat.get("description"),
            publisher=publisher or "Data.gov",
            source_kind="official_data",
            retrieved_from=url,
        ))
    return _ok("data_gov", label, query, direction, url, response, hits)


def search_world_bank(transport, query: str, direction: str) -> CatalogResult:
    label = "World Bank official documents"
    url = "https://search.worldbank.org/api/v2/wds?" + urlencode({"format": "json", "qterm": query, "rows": _limit()})
    response = _get(transport, url)
    payload = _loads(response)
    if response.error or response.status is None or response.status >= 400 or not isinstance(payload, dict):
        return _failed("world_bank", label, query, direction, url, response, response.error or f"World Bank returned HTTP {response.status}")
    documents = payload.get("documents") if isinstance(payload.get("documents"), dict) else {}
    hits = []
    for key, item in documents.items():
        if key == "facets" or not isinstance(item, dict):
            continue
        title = item.get("display_title") or item.get("title")
        if isinstance(title, dict):
            title = title.get("cdata") or title.get("#text")
        title = (title or "").strip()
        if not title:
            continue
        url_value = item.get("url") or item.get("pdfurl")
        hits.append(CatalogHit(
            catalog="world_bank",
            catalog_label=label,
            title=str(title)[:500],
            url=url_value,
            identifier=item.get("id") or key,
            snippet=item.get("abstracts") if isinstance(item.get("abstracts"), str) else None,
            publisher="World Bank",
            year=_year(item.get("docdt")),
            source_kind="official_data",
            retrieved_from=url,
        ))
        if len(hits) >= _limit():
            break
    return _ok("world_bank", label, query, direction, url, response, hits)


def search_loc(transport, query: str, direction: str) -> CatalogResult:
    label = "Library of Congress catalog"
    url = "https://www.loc.gov/books/?" + urlencode({"q": query, "fo": "json", "c": _limit()})
    response = _get(transport, url)
    payload = _loads(response)
    if response.error or response.status is None or response.status >= 400 or not isinstance(payload, dict):
        return _failed("loc", label, query, direction, url, response, response.error or f"Library of Congress returned HTTP {response.status}")
    hits = []
    for item in payload.get("results") or []:
        if not isinstance(item, dict):
            continue
        title = item.get("title")
        if isinstance(title, list):
            title = title[0] if title else ""
        title = (title or "").strip()
        if not title:
            continue
        description = item.get("description")
        if isinstance(description, list):
            description = " ".join(str(part) for part in description if part)
        hits.append(CatalogHit(
            catalog="loc",
            catalog_label=label,
            title=title[:500],
            url=item.get("id") or item.get("url"),
            identifier=item.get("id"),
            snippet=description if isinstance(description, str) else None,
            publisher="Library of Congress",
            year=_year(item.get("date")),
            source_kind="archival",
            retrieved_from=url,
        ))
    return _ok("loc", label, query, direction, url, response, hits)


def search_internet_archive(transport, query: str, direction: str) -> CatalogResult:
    label = "Internet Archive records"
    url = "https://archive.org/advancedsearch.php?" + urlencode({
        "q": query,
        "fl[]": "identifier,title,description,year",
        "rows": _limit(),
        "output": "json",
    })
    response = _get(transport, url)
    payload = _loads(response)
    if response.error or response.status is None or response.status >= 400 or not isinstance(payload, dict):
        return _failed("internet_archive", label, query, direction, url, response, response.error or f"Internet Archive returned HTTP {response.status}")
    hits = []
    for item in ((payload.get("response") or {}).get("docs")) or []:
        if not isinstance(item, dict):
            continue
        title = item.get("title")
        if isinstance(title, list):
            title = title[0] if title else ""
        title = (title or "").strip()
        identifier = item.get("identifier")
        if not title or not identifier:
            continue
        description = item.get("description")
        if isinstance(description, list):
            description = " ".join(str(part) for part in description if part)
        hits.append(CatalogHit(
            catalog="internet_archive",
            catalog_label=label,
            title=title[:500],
            url=f"https://archive.org/details/{identifier}",
            identifier=identifier,
            snippet=description if isinstance(description, str) else None,
            publisher="Internet Archive",
            year=_year(item.get("year")),
            source_kind="archival",
            retrieved_from=url,
        ))
    return _ok("internet_archive", label, query, direction, url, response, hits)


def search_govinfo(transport, query: str, direction: str) -> CatalogResult | None:
    key = settings.govinfo_api_key.strip()
    if not key:
        return _not_set_up("govinfo", "govinfo official publications", query, direction, "govinfo is not set up. No API key is configured.")
    label = "govinfo official publications"
    url = "https://api.govinfo.gov/search?" + urlencode({"api_key": key})
    response = transport.request(
        "POST",
        url,
        headers={"Content-Type": "application/json"},
        data=json.dumps({"query": query, "pageSize": _limit(), "offsetMark": "*"}).encode(),
    )
    payload = _loads(response)
    if response.error or response.status is None or response.status >= 400 or not isinstance(payload, dict):
        return _failed("govinfo", label, query, direction, url, response, response.error or f"govinfo returned HTTP {response.status}")
    hits = []
    for item in payload.get("results") or []:
        if not isinstance(item, dict):
            continue
        title = (item.get("title") or "").strip()
        if not title:
            continue
        package = item.get("packageId")
        hits.append(CatalogHit(
            catalog="govinfo",
            catalog_label=label,
            title=title[:500],
            url=item.get("resultLink") or (f"https://www.govinfo.gov/app/details/{package}" if package else None),
            identifier=package,
            snippet=item.get("teaser") or item.get("summary"),
            publisher="govinfo",
            year=_year(item.get("dateIssued")),
            source_kind="government_record",
            retrieved_from=url,
        ))
    return _ok("govinfo", label, query, direction, url, response, hits)


def search_sec_edgar(transport, query: str, direction: str) -> CatalogResult | None:
    from app.services.research.query import finance_topic

    if not finance_topic(query):
        return None
    label = "SEC EDGAR company filings"
    url = "https://efts.sec.gov/LATEST/search-index?" + urlencode({"q": query, "forms": "10-K,10-Q,8-K"})
    response = transport.request("GET", url, headers={"User-Agent": "EPIC-research/1.0 (mailto:factcheck@epic.local)"})
    payload = _loads(response)
    if response.error or response.status is None or response.status >= 400 or not isinstance(payload, dict):
        return _failed("sec_edgar", label, query, direction, url, response, response.error or f"SEC EDGAR returned HTTP {response.status}")
    hits = []
    for item in ((payload.get("hits") or {}).get("hits") or [])[:_limit()]:
        source = item.get("_source") if isinstance(item, dict) else None
        if not isinstance(source, dict):
            continue
        names = source.get("display_names") or []
        title = names[0] if names else source.get("file_description")
        adsh = str(source.get("adsh") or "")
        cik = str((source.get("ciks") or [""])[0]).lstrip("0")
        file_id = str(item.get("_id") or "")
        filename = file_id.split(":", 1)[1] if ":" in file_id else ""
        if not title or not adsh or not cik or not filename:
            continue
        filing = f"https://www.sec.gov/Archives/edgar/data/{cik}/{adsh.replace('-', '')}/{filename}"
        hits.append(CatalogHit(
            catalog="sec_edgar",
            catalog_label=label,
            title=str(title)[:500],
            url=filing,
            identifier=adsh,
            snippet=source.get("file_description"),
            publisher="U.S. Securities and Exchange Commission",
            year=_year(source.get("file_date")),
            source_kind="company_filing",
            retrieved_from=url,
        ))
    return _ok("sec_edgar", label, query, direction, url, response, hits)


def fetch_loc_text(transport, item_url: str) -> tuple[str | None, str | None]:
    if not item_url or "loc.gov/item/" not in item_url:
        return None, None
    json_url = item_url.split("?")[0].rstrip("/") + "/?fo=json"
    response = transport.request("GET", json_url)
    payload = _loads(response)
    if not isinstance(payload, dict):
        return None, json_url
    resources = payload.get("resources") or []
    text_url = None
    if isinstance(resources, list):
        for resource in resources:
            if isinstance(resource, dict) and resource.get("fulltext_derivative"):
                text_url = resource["fulltext_derivative"]
                break
    if not text_url:
        return None, json_url
    text_response = transport.request("GET", text_url)
    pages = _loads(text_response)
    if not isinstance(pages, dict):
        return None, text_url
    chunks = []
    for page in pages.values():
        if isinstance(page, dict) and page.get("fulltext"):
            chunks.append(str(page["fulltext"]))
    joined = "\n".join(chunks).strip()
    return (joined or None), text_url


def search_web(transport, query: str, direction: str) -> CatalogResult | None:
    base = settings.research_web_search_url.strip()
    if not base:
        return None
    label = "Configured general web search"
    separator = "&" if "?" in base else "?"
    url = f"{base}{separator}{urlencode({'q': query})}"
    headers = {}
    if settings.research_web_search_api_key.strip():
        headers["Authorization"] = f"Bearer {settings.research_web_search_api_key.strip()}"
    response = transport.request("GET", url, headers=headers or None)
    payload = _loads(response)
    if response.error or response.status is None or response.status >= 400:
        return _failed("web_search", label, query, direction, url, response, response.error or f"Web search returned HTTP {response.status}")
    rows = []
    if isinstance(payload, dict):
        rows = payload.get("results") or payload.get("items") or payload.get("organic") or []
    elif isinstance(payload, list):
        rows = payload
    hits = []
    for item in rows[:_limit()]:
        if not isinstance(item, dict):
            continue
        title = (item.get("title") or item.get("name") or "").strip()
        link = item.get("url") or item.get("link")
        if not title or not link:
            continue
        hits.append(CatalogHit(
            catalog="web_search",
            catalog_label=label,
            title=title[:500],
            url=link,
            identifier=link,
            snippet=item.get("snippet") or item.get("description"),
            source_kind="unknown",
            retrieved_from=url,
        ))
    return _ok("web_search", label, query, direction, url, response, hits if isinstance(payload, (dict, list)) else [])


CATALOG_SEARCHERS = (
    search_sec_edgar,
    search_federal_register,
    search_courtlistener,
    search_datagov,
    search_world_bank,
    search_loc,
    search_internet_archive,
    search_govinfo,
    search_openalex,
    search_crossref,
    search_pubmed,
    search_europe_pmc,
    search_web,
)


def search_catalogs(transport, query: str, direction: str) -> list[CatalogResult]:
    results = []
    for searcher in CATALOG_SEARCHERS:
        result = searcher(transport, query, direction)
        if result is not None:
            results.append(result)
    return results


def contradict_query(query: str) -> str:
    from app.services.research.query import subject_query

    return subject_query(query)
