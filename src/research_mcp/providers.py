"""Public metadata parsers and cross-provider deduplication, with an explicit network adapter."""

import re
from urllib.parse import urlencode

from . import markup
from .session import current


def _get_with_retry(url, params=None, headers=None, timeout=16):
    # No ambient mail address, cookies, user headers, API credentials or paid fallback.
    if params:
        url += ('&' if '?' in url else '?') + urlencode(params)
    return current().network.get(url, provider=True)


_ARXIV_STOPS = {
    "and",
    "or",
    "not",
    "the",
    "of",
    "in",
    "for",
    "to",
    "with",
    "on",
    "by",
    "from",
    "at",
    "as",
    "is",
    "are",
    "was",
    "were",
    "be",
    "an",
    "a",
    "that",
    "this",
    "these",
    "those",
    "using",
    "based",
    "into",
    "between",
    "over",
    "under",
    "about",
    "after",
    "before",
    "during",
    "through",
    "via",
    "vs",
}


def html_to_text(html: str) -> str:
    return markup.html(html)


def _openalex_abstract(inverted: dict | None) -> str:
    if not inverted:
        return ""
    pos: dict = {}
    for word, idxs in inverted.items():
        for i in idxs:
            pos[i] = word
    return " ".join(pos[i] for i in sorted(pos))


def _checked_json(response, name, *path):
    if response.status_code != 200:
        raise ValueError(f"{name}: HTTP {response.status_code}")
    body = response.json()
    if not isinstance(body, dict) or body.get('error') or body.get('ERROR'):
        raise ValueError(f"{name}: provider error or malformed JSON")
    for field in path:
        if not isinstance(body, dict) or field not in body:
            raise ValueError(f"{name}: missing {field} in response")
        body = body[field]
    if not isinstance(body, list):
        raise ValueError(f"{name}: invalid list in response")
    return body


def _crossref_search(query: str, max_results: int, year_from, headers: dict) -> tuple[list, list]:
    """Search Crossref only when explicitly selected."""
    try:
        params: dict = {"query": query, "rows": max_results}
        if year_from:
            params["filter"] = f"from-pub-date:{int(year_from)}-01-01"
        r = _get_with_retry("https://api.crossref.org/works", params=params, headers=headers, timeout=12)
        if r.status_code != 200:
            return [], [f"crossref: HTTP {r.status_code}"]
        items = _checked_json(r, "crossref", "message", "items")
        out = []
        for it in items[:max_results]:
            title_l = it.get("title") or []
            title = str(title_l[0]).strip() if title_l else "Untitled"
            yr = None
            for dk in ("issued", "published-print", "published-online", "created"):
                parts = ((it.get(dk) or {}).get("date-parts") or [[]])[0]
                if parts and parts[0]:
                    yr = int(parts[0])
                    break
            authors = ", ".join(
                f"{a.get('given', '')} {a.get('family', '')}".strip()
                for a in (it.get("author") or [])[:5]
                if a.get("family") or a.get("given")
            )
            raw_abs = str(it.get("abstract") or "").strip()
            clean_abs = html_to_text(raw_abs) if "<" in raw_abs else raw_abs
            oa_u = None
            for lk in it.get("link") or []:
                u = str(lk.get("URL") or "").strip()
                if u and ("pdf" in str(lk.get("content-type") or "").lower() or u.lower().endswith(".pdf")):
                    oa_u = u
                    break
            out.append(
                {
                    "title": title,
                    "year": yr,
                    "authors": authors,
                    "doi": it.get("DOI"),
                    "citations": it.get("is-referenced-by-count", 0),
                    "oa_url": oa_u,
                    "abstract": clean_abs,
                }
            )
        return out, []
    except Exception as e:
        return [], [f"crossref: {type(e).__name__}"]


def _academic_openalex(query, max_results, year_from=None):
    args = {"search": query, "per-page": max_results}
    if year_from:
        args["filter"] = f"from_publication_date:{int(year_from)}-01-01"
    r = _get_with_retry("https://api.openalex.org/works", params=args)
    items = _checked_json(r, "openalex", "results")
    formatted = []
    for item in items[:max_results]:
        oa = item.get("open_access") or {}
        formatted.append(
            {
                "title": item.get("title") or "Untitled",
                "year": item.get("publication_year"),
                "authors": ", ".join(
                    (a.get("author") or {}).get("display_name", "") for a in (item.get("authorships") or [])[:5]
                ),
                "doi": ((item.get("doi") or "").replace("https://doi.org/", "") or None),
                "openalex_id": item.get("id"),
                "citations": item.get("cited_by_count", 0),
                "oa_url": oa.get("oa_url"),
                "abstract": _openalex_abstract(item.get("abstract_inverted_index")),
            }
        )

    return formatted, []


def _academic_arxiv(query: str, max_results: int, year_from: int | None = None) -> tuple:
    from defusedxml import ElementTree as ET

    try:
        # Pure alphanumeric tokens avoid hyphen/underscore/Lucene-operator HTTP 400s
        raw_tokens = re.findall(r"[A-Za-z0-9]+", query)
        tokens = []
        seen_t = set()
        for t in raw_tokens:
            tl = t.lower()
            if len(t) <= 1 or tl in _ARXIV_STOPS or tl in seen_t:
                continue
            seen_t.add(tl)
            tokens.append(t)
        core_tokens = tokens[:6]
        fetch = min(max_results * 3, 60) if year_from else max_results

        def _query_arxiv(arx_q: str):
            r = _get_with_retry(
                "https://export.arxiv.org/api/query",
                params={"search_query": arx_q, "start": 0, "max_results": fetch},
                headers={"User-Agent": "Research-MCP/7.9.1"},
                timeout=16,
            )
            if r.status_code != 200:
                return None, f"arxiv: HTTP {r.status_code}"
            root = ET.fromstring(r.text)
            if root.tag != "{http://www.w3.org/2005/Atom}feed":
                return None, "arxiv: invalid feed"
            ns = {"atom": "http://www.w3.org/2005/Atom"}
            rows = []
            for e in root.findall("atom:entry", ns):
                id_url = e.findtext("atom:id", "", ns) or ""
                rows.append(
                    {
                        "title": (e.findtext("atom:title", "", ns) or "").strip().replace("\n", " "),
                        "year": (e.findtext("atom:published", "", ns) or "")[:4] or None,
                        "authors": ", ".join(
                            (a.findtext("atom:name", "", ns) or "") for a in e.findall("atom:author", ns)[:5]
                        ),
                        "doi": None,
                        "arxiv_id": id_url,
                        "pdf_url": id_url.replace("/abs/", "/pdf/") if "/abs/" in id_url else id_url,
                        "oa_url": id_url,
                        "abstract": (e.findtext("atom:summary", "", ns) or "").strip().replace("\n", " "),
                    }
                )
            return rows, None

        arx_q = (
            " AND ".join(f"(ti:{t} OR abs:{t})" for t in core_tokens)
            if core_tokens
            else f"all:{re.sub(r'[^A-Za-z0-9 ]+', ' ', query).strip() or 'science'}"
        )
        out, err = _query_arxiv(arx_q)
        if err:
            return [], [err]
        # If strict multi-token AND returned 0 entries, relax once to top 3-4 tokens in all:
        if not out and len(core_tokens) >= 4:
            relaxed_q = " AND ".join(f"all:{t}" for t in core_tokens[:3])
            out2, err2 = _query_arxiv(relaxed_q)
            if not err2 and out2:
                out = out2
        if year_from:
            out = [it for it in (out or []) if (it.get("year") or "0000") >= str(int(year_from))]
            out = out[:max_results]
        return out or [], []
    except Exception as e:
        return [], [f"arxiv: {type(e).__name__}"]


def _pubmed_fetch_abstracts(pmids: list[str], warnings=None) -> dict[str, str]:
    """Batch-fetch full structured abstracts from NCBI PubMed efetch XML."""
    from defusedxml import ElementTree as ET

    out: dict[str, str] = {}
    clean = [str(p).strip() for p in pmids if str(p).strip().isdigit()]
    if not clean:
        return out
    try:
        r = _get_with_retry(
            "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi",
            params={"db": "pubmed", "id": ",".join(clean), "rettype": "abstract", "retmode": "xml"},
            timeout=20,
        )
        if r.status_code != 200 or not r.text:
            if warnings is not None:
                warnings.append(f"pubmed abstracts: HTTP {r.status_code} or missing response")
            return out
        root = ET.fromstring(r.text)
        if root.tag != 'PubmedArticleSet' or root.find('.//ERROR') is not None:
            if warnings is not None:
                warnings.append("pubmed abstracts: invalid XML response")
            return out
        for art in root.findall(".//PubmedArticle") + root.findall(".//PubmedBookArticle"):
            pmid_el = art.find(".//MedlineCitation/PMID")
            if pmid_el is None:
                pmid_el = art.find(".//BookDocument/PMID")
            if pmid_el is None or not (pmid_el.text or "").strip():
                continue
            pid = pmid_el.text.strip()
            parts = []
            for at in art.findall(".//Abstract/AbstractText"):
                text = markup.xml(at)
                if not text:
                    continue
                label = (at.attrib.get("Label") or "").strip()
                parts.append(f"{label}: {text}" if label else text)
            if parts:
                out[pid] = "\n".join(parts)
    except Exception as exc:
        if warnings is not None:
            warnings.append(f"pubmed abstracts: {type(exc).__name__}")
    return out


def _academic_pubmed(query: str, max_results: int, year_from: int | None = None) -> tuple:
    try:
        term = query
        if year_from:
            term = f'{query} AND ("{int(year_from)}"[dp] : "3000"[dp])'
        es = _get_with_retry(
            "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi",
            params={"db": "pubmed", "term": term, "retmode": "json", "retmax": max_results},
            timeout=18,
        )
        ids = _checked_json(es, 'pubmed', 'esearchresult', 'idlist')
        if not ids:
            return [], []
        su = _get_with_retry(
            "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi",
            params={"db": "pubmed", "id": ",".join(ids), "retmode": "json"},
            timeout=18,
        )
        warnings = []
        res = (su.json().get("result") or {}) if su.status_code == 200 else {}
        if not res:
            warnings.append(f"pubmed summary: HTTP {su.status_code} or missing response")
        abstracts = _pubmed_fetch_abstracts(ids, warnings)
        out = []
        for pmid in ids:
            doc = res.get(pmid) or {}
            if not doc or doc.get("error"):
                if not warnings:
                    warnings.append("pubmed: individual summaries missing")
            aids = {a.get("idtype"): a.get("value") for a in (doc.get("articleids") or [])}
            out.append(
                {
                    "title": doc.get("title") or "Untitled",
                    "year": (doc.get("pubdate") or "")[:4] or None,
                    "authors": ", ".join(a.get("name", "") for a in (doc.get("authors") or [])[:5]),
                    "journal": doc.get("fulljournalname") or doc.get("source"),
                    "doi": aids.get("doi"),
                    "pmid": f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
                    "oa_url": (
                        f"https://pmc.ncbi.nlm.nih.gov/articles/{aids.get('pmc')}/" if aids.get("pmc") else None
                    ),
                    "abstract": abstracts.get(pmid, ""),
                }
            )
        return out, warnings
    except Exception as e:
        return [], [f"pubmed: {type(e).__name__}"]


def _academic_europepmc(query: str, max_results: int, year_from: int | None = None) -> tuple:
    """Free, zero-key life-sciences & clinical literature search via EMBL-EBI Europe PMC
    (supersets PubMed with preprints, full-text search, citation counts, and single-call core JSON)."""
    try:
        ep_q = query
        if year_from:
            ep_q = f"({query}) AND PUB_YEAR:[{int(year_from)} TO 3000]"
        r = _get_with_retry(
            "https://www.ebi.ac.uk/europepmc/webservices/rest/search",
            params={"query": ep_q, "resultType": "core", "format": "json", "pageSize": max_results},
            headers={"User-Agent": "Research-MCP/7.9.1"},
            timeout=(5, 25),
        )
        if r.status_code != 200:
            return [], [f"europepmc: HTTP {r.status_code}"]
        body = r.json()
        if not isinstance(body.get('resultList'), dict) or body.get('errCode') or body.get('error'):
            return [], ["europepmc: invalid response, not an empty result"]
        items = body['resultList'].get('result') or []
        out = []
        for it in items[:max_results]:
            pmcid = it.get("pmcid")
            pmid = it.get("pmid")
            oa_u = f"https://pmc.ncbi.nlm.nih.gov/articles/{pmcid}/" if pmcid else None
            if not oa_u:
                for fu in (it.get("fullTextUrlList") or {}).get("fullTextUrl") or []:
                    if (fu.get("availabilityCode") or "").upper() in ("OA", "F") and fu.get("url"):
                        oa_u = fu["url"]
                        break
            j_info = (it.get("journalInfo") or {}).get("journal") or {}
            raw_abs = str(it.get("abstractText") or "").strip()
            clean_abs = html_to_text(raw_abs) if "<" in raw_abs else raw_abs
            out.append(
                {
                    "title": (it.get("title") or "Untitled").rstrip("."),
                    "year": it.get("pubYear"),
                    "authors": it.get("authorString") or "",
                    "journal": it.get("journalTitle") or j_info.get("title"),
                    "doi": it.get("doi"),
                    "pmid": f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/" if pmid else None,
                    "pmcid": pmcid,
                    "citations": it.get("citedByCount", 0),
                    "oa_url": oa_u,
                    "abstract": clean_abs,
                }
            )
        return out, []
    except Exception as e:
        return [], [f"europepmc: {type(e).__name__}"]


def _assemble_academic(q, raw_by_src, reports, abs_cap):
    """Provider completion and number of returned records are different properties."""
    missing = [s for s, r in reports.items() if r["status"] not in ("ok", "empty")]
    out = {
        "ok": True,
        "layer": "L1",
        "query": q,
        "results": {},
        "source_status": reports,
        "coverage_complete": not missing,
        "incomplete_sources": missing,
    }
    if all(r["cached"] for r in reports.values()):
        out["cached"] = True
    errs = [msg for r in reports.values() for msg in r["warnings"]]
    # Deduplicate cross-source abstracts cleanly
    seen_doi: dict[str, str] = {}
    seen_title: dict[str, str] = {}
    dedup_order = [
        s for s in ("openalex", "europepmc", "pubmed", "arxiv", "crossref", "local") if s in raw_by_src
    ]
    for sname in dedup_order:
        cleaned = []
        for idx_i, it in enumerate(raw_by_src[sname]):
            it = dict(it)
            it.pop("duplicate_of", None)  # Recompute across merged routes.
            d_norm = str(it.get("doi") or "").strip().lower()
            t_norm = re.sub(r"[\W_]+", "", str(it.get("title") or "").lower())
            min_tlen = 8 if re.search(r"[\u4e00-\u9fff]", t_norm) else 20
            dup_ref = None
            if d_norm and d_norm in seen_doi:
                dup_ref = seen_doi[d_norm]
            elif len(t_norm) >= min_tlen and t_norm in seen_title:
                dup_ref = seen_title[t_norm]
            if dup_ref:
                it["duplicate_of"] = dup_ref
                if it.get("abstract"):
                    it["abstract"] = ""
            else:
                ref_id = f"{sname}[{idx_i}]"
                if d_norm:
                    seen_doi[d_norm] = ref_id
                if len(t_norm) >= min_tlen:
                    seen_title[t_norm] = ref_id
                ab = str(it.get("abstract") or "").strip()
                if abs_cap > 0 and len(ab) > abs_cap:
                    cut = ab[:abs_cap].rsplit(" ", 1)[0] if " " in ab[:abs_cap] else ab[:abs_cap]
                    it["abstract"] = cut.rstrip(" ,;:") + "…"
                    it["abstract_truncated"] = True
            cleaned.append(it)
        out["results"][sname] = cleaned

    total = sum(len(v) for v in out["results"].values())
    out["result_count"] = total
    out["mode"] = current().mode
    out["warnings"] = errs + ([] if total or missing else ["no results from any selected source"])
    out["candidate_count"] = sum("duplicate_of" not in row for rows in out["results"].values() for row in rows)
    return out
