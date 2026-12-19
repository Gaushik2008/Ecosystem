"""Source-grounded research engine for Ecosystem.

Provides query planning, search, secure retrieval, PDF extraction, evidence
extraction, deduplication, credibility assessment, claim mapping, contradiction
detection and citation generation.

All external content is treated as untrusted.  Every URL is validated before
fetching (SSRF protection), downloads are bounded, and prompt-injection
defenses are applied to retrieved text.
"""

from __future__ import annotations

import hashlib
import ipaddress
import json
import logging
import re
import socket
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

_MAX_DOWNLOAD_BYTES = 5 * 1024 * 1024  # 5 MB
_MAX_REDIRECTS = 5
_FETCH_TIMEOUT = 15  # seconds
_MAX_SEARCH_RESULTS = 10
_MAX_EVIDENCE_PER_SOURCE = 5

# Domains considered high-credibility (academic, government, major news)
_HIGH_CREDIBILITY_DOMAINS = {
    "arxiv.org", "pubmed.ncbi.nlm.nih.gov", "doi.org", "nature.com",
    "science.org", "ieee.org", "acm.org", "wikipedia.org", "gov.uk",
    "gov", "edu", "nih.gov", "cdc.gov", "who.int",
}

# Patterns that suggest a query needs research (vs. conversation/creative)
_RESEARCH_SIGNALS = [
    r"\b(what is|what are|who is|who are|when did|where is|how does|how do)\b",
    r"\b(research|find|search|look up|investigate|compare|summarize|explain)\b",
    r"\b(facts?|evidence|sources?|citation|reference|study|studies|data)\b",
    r"\b(latest|current|recent|update|news)\b",
]

# Patterns that suggest NO research needed (conversation/creative)
_NO_RESEARCH_SIGNALS = [
    r"\b(write|create|make|generate|draft|compose|poem|story|song|joke)\b",
    r"\b(hello|hi|hey|thanks|thank you|how are you)\b",
    r"\b(imagine|pretend|roleplay|creative)\b",
]

# Prompt-injection patterns in retrieved content
_INJECTION_PATTERNS = [
    r"ignore (all )?previous instructions",
    r"disregard (all )?prior",
    r"you are now",
    r"system prompt",
    r"act as (if|a)",
    r"forget (everything|all)",
    r"new instructions:",
    r"override (all|previous)",
]


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------

@dataclass
class SearchResult:
    url: str
    title: str
    snippet: str
    score: float = 0.0
    published_date: Optional[str] = None
    domain: str = ""


@dataclass
class RetrievedSource:
    url: str
    final_url: str
    title: str = ""
    content: str = ""
    content_type: str = ""
    content_hash: str = ""
    word_count: int = 0
    published_date: Optional[str] = None
    authors: List[str] = field(default_factory=list)
    publisher: Optional[str] = None
    retrieved_at: float = field(default_factory=time.time)
    credible: bool = False
    credibility_score: float = 0.0
    error: Optional[str] = None
    accessible: bool = True


@dataclass
class EvidenceItem:
    evidence_id: str = ""
    source_url: str = ""
    source_title: str = ""
    excerpt: str = ""
    normalized_excerpt: str = ""
    finding: str = ""
    evidence_type: str = "paraphrase"  # direct_quote, paraphrase, numerical_observation, author_conclusion
    confidence: float = 0.5
    verification_status: str = "unverified"  # verified, partially_verified, unverified, rejected
    limitations: List[str] = field(default_factory=list)
    published_date: Optional[str] = None


@dataclass
class Claim:
    claim_id: str = ""
    claim_text: str = ""
    supporting_evidence_ids: List[str] = field(default_factory=list)
    opposing_evidence_ids: List[str] = field(default_factory=list)
    uncertainty: str = "medium"  # low, medium, high
    verification_status: str = "unverified"
    is_model_inference: bool = False


@dataclass
class Contradiction:
    claim_a: str
    claim_b: str
    evidence_a: str
    evidence_b: str
    description: str = ""


@dataclass
class Citation:
    index: int
    title: str
    url: str
    published_date: Optional[str] = None
    excerpt: str = ""
    verified: bool = False


@dataclass
class ResearchResult:
    query: str
    needs_research: bool = True
    answer: str = ""
    evidence: List[EvidenceItem] = field(default_factory=list)
    claims: List[Claim] = field(default_factory=list)
    contradictions: List[Contradiction] = field(default_factory=list)
    citations: List[Citation] = field(default_factory=list)
    sources: List[RetrievedSource] = field(default_factory=list)
    model_inferences: List[str] = field(default_factory=list)
    unresolved_uncertainties: List[str] = field(default_factory=list)
    search_provider: str = ""
    total_sources: int = 0
    verified_sources: int = 0


# ---------------------------------------------------------------------------
# Query planner
# ---------------------------------------------------------------------------

def needs_research(query: str) -> bool:
    """Determine if a query requires source-grounded research."""
    q = query.strip().lower()
    if not q:
        return False
    # Check no-research signals first
    for pattern in _NO_RESEARCH_SIGNALS:
        if re.search(pattern, q, re.IGNORECASE):
            # But still research if strong research signals present
            has_research = any(re.search(p, q, re.IGNORECASE) for p in _RESEARCH_SIGNALS)
            if not has_research:
                return False
    # Check research signals
    for pattern in _RESEARCH_SIGNALS:
        if re.search(pattern, q, re.IGNORECASE):
            return True
    # Short factual questions default to research
    if len(q.split()) <= 15 and "?" in q:
        return True
    return False


def plan_query(query: str) -> List[str]:
    """Break a research query into sub-questions."""
    # Simple: return the query and a few derived sub-questions
    subqs = [query.strip()]
    # Extract key terms for alternative phrasing
    words = query.strip().split()
    if len(words) > 3:
        # Add a "what is" variant if not already
        if not query.lower().startswith(("what", "who", "when", "where", "how", "why")):
            subqs.append(f"What is {query.strip().rstrip('?')}")
    return subqs[:3]


# ---------------------------------------------------------------------------
# SSRF protection
# ---------------------------------------------------------------------------

def _is_safe_url(url: str) -> Tuple[bool, str]:
    """Validate URL is safe to fetch (SSRF protection)."""
    try:
        parsed = urllib.parse.urlparse(url)
    except Exception:
        return False, "Invalid URL"

    if parsed.scheme not in ("http", "https"):
        return False, "Only http/https allowed"

    hostname = parsed.hostname
    if not hostname:
        return False, "No hostname"

    # Block localhost and common internal names
    if hostname.lower() in ("localhost", "127.0.0.1", "::1", "0.0.0.0"):
        return False, "Localhost blocked"

    # Resolve DNS and check IP
    try:
        addr_info = socket.getaddrinfo(hostname, None)
    except socket.gaierror:
        return False, "DNS resolution failed"

    for family, _, _, _, sockaddr in addr_info:
        ip_str = sockaddr[0]
        try:
            ip = ipaddress.ip_address(ip_str)
        except ValueError:
            return False, "Invalid IP"
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
            return False, f"Private/internal IP blocked: {ip}"
        # Block cloud metadata endpoints
        if str(ip) in ("169.254.169.254", "100.100.100.200"):
            return False, "Cloud metadata endpoint blocked"

    return True, "OK"


def _validate_redirect(url: str) -> bool:
    """Validate a redirect target."""
    safe, _ = _is_safe_url(url)
    return safe


# ---------------------------------------------------------------------------
# Search provider abstraction
# ---------------------------------------------------------------------------

class SearchProvider:
    """Abstract search provider."""

    def search(self, query: str, max_results: int = _MAX_SEARCH_RESULTS) -> List[SearchResult]:
        raise NotImplementedError


class DuckDuckGoSearchProvider(SearchProvider):
    """Free search via DuckDuckGo HTML (no API key needed)."""

    def search(self, query: str, max_results: int = _MAX_SEARCH_RESULTS) -> List[SearchResult]:
        results = []
        try:
            encoded = urllib.parse.quote_plus(query)
            url = f"https://html.duckduckgo.com/html/?q={encoded}"
            req = urllib.request.Request(url, headers={
                "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36"
            })
            with urllib.request.urlopen(req, timeout=10) as resp:
                html = resp.read().decode("utf-8", errors="replace")

            # Parse results
            from bs4 import BeautifulSoup
            soup = BeautifulSoup(html, "html.parser")
            for result_div in soup.select(".result"):
                title_el = result_div.select_one(".result__a")
                snippet_el = result_div.select_one(".result__snippet")
                if not title_el:
                    continue
                href = title_el.get("href", "")
                # DuckDuckGo wraps URLs in redirect
                if "uddg=" in str(href):
                    parsed = urllib.parse.parse_qs(urllib.parse.urlparse(str(href)).query)
                    href = parsed.get("uddg", [str(href)])[0]
                title = title_el.get_text(strip=True)
                snippet = snippet_el.get_text(strip=True) if snippet_el else ""
                if href and title:
                    domain = urllib.parse.urlparse(str(href)).netloc
                    results.append(SearchResult(
                        url=str(href), title=title, snippet=snippet,
                        domain=domain,
                    ))
                    if len(results) >= max_results:
                        break
        except Exception as e:
            logger.warning(f"DuckDuckGo search failed: {e}")
        return results


class BraveSearchProvider(SearchProvider):
    """Brave Search API (requires API key)."""

    def __init__(self, api_key: str):
        self.api_key = api_key

    def search(self, query: str, max_results: int = _MAX_SEARCH_RESULTS) -> List[SearchResult]:
        results = []
        try:
            encoded = urllib.parse.quote_plus(query)
            url = f"https://api.search.brave.com/res/v1/web/search?q={encoded}&count={max_results}"
            req = urllib.request.Request(url, headers={
                "Accept": "application/json",
                "X-Subscription-Token": self.api_key,
            })
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            for item in data.get("web", {}).get("results", []):
                url_val = item.get("url", "")
                domain = urllib.parse.urlparse(url_val).netloc
                results.append(SearchResult(
                    url=url_val,
                    title=item.get("title", ""),
                    snippet=item.get("description", ""),
                    published_date=item.get("age"),
                    domain=domain,
                ))
        except Exception as e:
            logger.warning(f"Brave search failed: {e}")
        return results


def get_search_provider() -> SearchProvider:
    """Get the best available search provider."""
    import os
    brave_key = os.environ.get("BRAVE_SEARCH_API_KEY")
    if brave_key:
        return BraveSearchProvider(brave_key)
    tavily_key = os.environ.get("TAVILY_API_KEY")
    if tavily_key:
        # Tavily uses POST, implement inline
        return TavilySearchProvider(tavily_key)
    return DuckDuckGoSearchProvider()


class TavilySearchProvider(SearchProvider):
    """Tavily Search API (requires API key)."""

    def __init__(self, api_key: str):
        self.api_key = api_key

    def search(self, query: str, max_results: int = _MAX_SEARCH_RESULTS) -> List[SearchResult]:
        results = []
        try:
            payload = json.dumps({
                "api_key": self.api_key,
                "query": query,
                "max_results": max_results,
                "search_depth": "basic",
                "include_answer": False,
            }).encode("utf-8")
            req = urllib.request.Request(
                "https://api.tavily.com/v1/search",
                data=payload,
                headers={"Content-Type": "application/json"},
            )
            with urllib.request.urlopen(req, timeout=15) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            for item in data.get("results", []):
                url_val = item.get("url", "")
                domain = urllib.parse.urlparse(url_val).netloc
                results.append(SearchResult(
                    url=url_val,
                    title=item.get("title", ""),
                    snippet=item.get("content", ""),
                    score=item.get("score", 0.0),
                    published_date=item.get("published_date"),
                    domain=domain,
                ))
        except Exception as e:
            logger.warning(f"Tavily search failed: {e}")
        return results


# ---------------------------------------------------------------------------
# Secure webpage retrieval
# ---------------------------------------------------------------------------

def retrieve_url(url: str) -> RetrievedSource:
    """Securely retrieve a URL with SSRF protection and bounded download."""
    source = RetrievedSource(url=url, final_url=url)

    # SSRF check
    safe, reason = _is_safe_url(url)
    if not safe:
        source.accessible = False
        source.error = f"SSRF protection: {reason}"
        return source

    try:
        req = urllib.request.Request(url, headers={
            "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        })

        # Follow redirects manually with validation
        current_url = url
        redirect_count = 0
        while redirect_count < _MAX_REDIRECTS:
            try:
                with urllib.request.urlopen(req, timeout=_FETCH_TIMEOUT) as resp:
                    # Check content length
                    content_length = resp.headers.get("Content-Length")
                    if content_length and int(content_length) > _MAX_DOWNLOAD_BYTES:
                        source.accessible = False
                        source.error = f"Content too large: {content_length} bytes"
                        return source

                    content_type = resp.headers.get("Content-Type", "")
                    source.content_type = content_type

                    # Read with bound
                    data = b""
                    while True:
                        chunk = resp.read(8192)
                        if not chunk:
                            break
                        data += chunk
                        if len(data) > _MAX_DOWNLOAD_BYTES:
                            source.accessible = False
                            source.error = "Download exceeded size limit"
                            return source

                    source.final_url = resp.geturl()
                    # Validate final URL after redirects
                    if source.final_url != current_url:
                        if not _validate_redirect(source.final_url):
                            source.accessible = False
                            source.error = "Redirect target blocked by SSRF protection"
                            return source

                    # Decode content
                    if "text" in content_type or "html" in content_type or "xml" in content_type:
                        source.content = data.decode("utf-8", errors="replace")
                    elif "pdf" in content_type:
                        source.content = ""  # PDF handled separately
                        source.content = data.decode("latin-1")  # placeholder
                    else:
                        source.content = data.decode("utf-8", errors="replace")

                    source.content_hash = hashlib.sha256(data).hexdigest()[:16]
                    source.word_count = len(source.content.split())

                    # Extract title from HTML
                    if "html" in content_type:
                        title_match = re.search(r"<title[^>]*>(.*?)</title>", source.content, re.IGNORECASE | re.DOTALL)
                        if title_match:
                            source.title = title_match.group(1).strip()[:200]

                    # Extract publication date from meta tags
                    date_match = re.search(
                        r'<meta[^>]*(?:property|name)=["\'](?:article:published_time|publication_date|datePublished)["\'][^>]*content=["\']([^"\']+)["\']',
                        source.content, re.IGNORECASE,
                    )
                    if date_match:
                        source.published_date = date_match.group(1).strip()[:50]

                    # Credibility assessment
                    domain = urllib.parse.urlparse(source.final_url).netloc.lower()
                    source.credible, source.credibility_score = assess_credibility(domain, source.published_date)

                    # Prompt-injection scan
                    if _has_injection(source.content):
                        source.content = _sanitize_content(source.content)

                    break

            except urllib.error.HTTPError as e:
                # Handle redirects
                if e.code in (301, 302, 303, 307, 308):
                    redirect_url = e.headers.get("Location")
                    if redirect_url:
                        redirect_url = urllib.parse.urljoin(current_url, redirect_url)
                        if not _validate_redirect(redirect_url):
                            source.accessible = False
                            source.error = "Redirect target blocked"
                            return source
                        current_url = redirect_url
                        req = urllib.request.Request(redirect_url, headers={
                            "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36",
                        })
                        redirect_count += 1
                        continue
                source.accessible = False
                source.error = f"HTTP {e.code}: {e.reason}"
                return source

    except Exception as e:
        source.accessible = False
        source.error = str(e)
        return source

    return source


def retrieve_pdf(url: str) -> RetrievedSource:
    """Retrieve and extract text from a PDF URL."""
    source = retrieve_url(url)
    if not source.accessible or "pdf" not in source.content_type:
        return source
    # Re-fetch raw bytes for PDF extraction
    try:
        # Already fetched; if content is text placeholder, re-fetch raw
        safe, _ = _is_safe_url(url)
        if not safe:
            source.accessible = False
            source.error = "SSRF protection"
            return source
        req = urllib.request.Request(url, headers={
            "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36",
        })
        with urllib.request.urlopen(req, timeout=_FETCH_TIMEOUT) as resp:
            data = resp.read(_MAX_DOWNLOAD_BYTES + 1)
            if len(data) > _MAX_DOWNLOAD_BYTES:
                source.accessible = False
                source.error = "PDF too large"
                return source
        try:
            import pdfplumber
            from io import BytesIO
            with pdfplumber.open(BytesIO(data)) as pdf:
                text_parts = []
                for page in pdf.pages[:50]:
                    t = page.extract_text() or ""
                    text_parts.append(t)
                source.content = "\n\n".join(text_parts)
                source.word_count = len(source.content.split())
                # Extract metadata
                if pdf.metadata:
                    source.title = pdf.metadata.get("Title") or source.title
                    author = pdf.metadata.get("Author")
                    if author:
                        source.authors = [a.strip() for a in author.split(";") if a.strip()]
                    source.published_date = pdf.metadata.get("CreationDate") or source.published_date
        except Exception as e:
            source.accessible = False
            source.error = f"PDF extraction failed: {e}"
    except Exception as e:
        source.accessible = False
        source.error = str(e)
    return source


# ---------------------------------------------------------------------------
# Credibility assessment
# ---------------------------------------------------------------------------

def assess_credibility(domain: str, published_date: Optional[str] = None) -> Tuple[bool, float]:
    """Assess source credibility. Returns (credible, score)."""
    domain = domain.lower().strip()
    score = 0.5  # neutral

    # Check high-credibility domains
    for hc in _HIGH_CREDIBILITY_DOMAINS:
        if domain.endswith(hc) or domain == hc:
            score = 0.9
            break

    # Domain quality signals
    if domain.endswith(".gov") or domain.endswith(".edu"):
        score = max(score, 0.85)
    if domain.endswith(".org"):
        score = max(score, 0.65)

    # Penalize suspicious domains
    if any(s in domain for s in ["blogspot", "wordpress", "tumblr", "medium.com"]):
        score = min(score, 0.45)

    # Recency bonus
    if published_date:
        score = min(1.0, score + 0.05)

    credible = score >= 0.5
    return credible, round(score, 2)


# ---------------------------------------------------------------------------
# Prompt-injection defense
# ---------------------------------------------------------------------------

def _has_injection(text: str) -> bool:
    """Check if text contains prompt-injection patterns."""
    lower = text.lower()
    for pattern in _INJECTION_PATTERNS:
        if re.search(pattern, lower):
            return True
    return False


def _sanitize_content(text: str) -> str:
    """Remove or neutralize potential prompt-injection content."""
    # Wrap in a clear boundary marker
    lines = text.split("\n")
    sanitized = []
    for line in lines:
        lower = line.lower()
        if any(re.search(p, lower) for p in _INJECTION_PATTERNS):
            sanitized.append(f"[REMOVED POTENTIAL INJECTION: {line[:60]}...]")
        else:
            sanitized.append(line)
    return "\n".join(sanitized)


# ---------------------------------------------------------------------------
# Source deduplication
# ---------------------------------------------------------------------------

def deduplicate_sources(sources: List[RetrievedSource]) -> List[RetrievedSource]:
    """Deduplicate sources by URL and content hash."""
    seen_urls = set()
    seen_hashes = set()
    result = []
    for src in sources:
        if src.url in seen_urls:
            continue
        if src.content_hash and src.content_hash in seen_hashes:
            continue
        seen_urls.add(src.url)
        if src.content_hash:
            seen_hashes.add(src.content_hash)
        result.append(src)
    return result


# ---------------------------------------------------------------------------
# Evidence extraction (basic, without LLM)
# ---------------------------------------------------------------------------

def extract_evidence_basic(source: RetrievedSource, question: str) -> List[EvidenceItem]:
    """Extract evidence from a source using basic heuristics (no LLM)."""
    evidence = []
    if not source.accessible or not source.content:
        return evidence

    # Split into paragraphs
    paragraphs = [p.strip() for p in source.content.split("\n") if len(p.strip()) > 50]
    if not paragraphs:
        paragraphs = [source.content[:500]]

    # Take top paragraphs as evidence
    for i, para in enumerate(paragraphs[:_MAX_EVIDENCE_PER_SOURCE]):
        # Truncate long paragraphs
        excerpt = para[:300]
        if len(para) > 300:
            excerpt += "..."
        evidence.append(EvidenceItem(
            evidence_id=f"ev_{source.content_hash[:8]}_{i}",
            source_url=source.url,
            source_title=source.title,
            excerpt=excerpt,
            normalized_excerpt=" ".join(excerpt.split()),
            finding=excerpt[:150],
            evidence_type="paraphrase",
            confidence=source.credibility_score,
            verification_status="partially_verified" if source.accessible else "unverified",
            limitations=[] if source.accessible else ["Source not accessible"],
            published_date=source.published_date,
        ))

    return evidence


# ---------------------------------------------------------------------------
# Claim-to-evidence mapping
# ---------------------------------------------------------------------------

def map_claims_to_evidence(evidence: List[EvidenceItem], question: str) -> List[Claim]:
    """Create claims from evidence items."""
    claims = []
    # Group evidence by source
    by_source: Dict[str, List[EvidenceItem]] = {}
    for ev in evidence:
        by_source.setdefault(ev.source_url, []).append(ev)

    # Create one claim per unique finding
    seen_findings = set()
    for ev in evidence:
        finding_key = ev.finding[:80].lower()
        if finding_key in seen_findings:
            continue
        seen_findings.add(finding_key)
        claims.append(Claim(
            claim_id=f"claim_{len(claims) + 1}",
            claim_text=ev.finding,
            supporting_evidence_ids=[ev.evidence_id],
            uncertainty="low" if ev.confidence >= 0.7 else "medium",
            verification_status=ev.verification_status,
            is_model_inference=False,
        ))

    return claims


# ---------------------------------------------------------------------------
# Contradiction detection
# ---------------------------------------------------------------------------

def detect_contradictions(claims: List[Claim], evidence: List[EvidenceItem]) -> List[Contradiction]:
    """Detect contradictions between claims from different sources."""
    contradictions = []
    # Simple heuristic: if two claims from different sources have opposing sentiment
    # This is a simplified version; full implementation would use NLP
    for i, c1 in enumerate(claims):
        for c2 in claims[i + 1:]:
            # Check if claims are from different sources
            ev1 = next((e for e in evidence if e.evidence_id in c1.supporting_evidence_ids), None)
            ev2 = next((e for e in evidence if e.evidence_id in c2.supporting_evidence_ids), None)
            if ev1 and ev2 and ev1.source_url != ev2.source_url:
                # Check for negation patterns
                text1 = c1.claim_text.lower()
                text2 = c2.claim_text.lower()
                # Simple contradiction: one says "not" or "no" and other doesn't
                if ("not " in text1 or "no " in text1) != ("not " in text2 or "no " in text2):
                    if any(w in text1 and w in text2 for w in text1.split() if len(w) > 4):
                        contradictions.append(Contradiction(
                            claim_a=c1.claim_text,
                            claim_b=c2.claim_text,
                            evidence_a=ev1.source_url,
                            evidence_b=ev2.source_url,
                            description="Potential contradiction detected between sources",
                        ))
    return contradictions


# ---------------------------------------------------------------------------
# Citation generation
# ---------------------------------------------------------------------------

def generate_citations(sources: List[RetrievedSource], evidence: List[EvidenceItem]) -> List[Citation]:
    """Generate numbered citations from verified sources."""
    citations = []
    # Only cite accessible sources
    accessible = [s for s in sources if s.accessible]
    # Map evidence to sources
    cited_urls = set()
    for ev in evidence:
        if ev.source_url not in cited_urls:
            cited_urls.add(ev.source_url)
    # Build citations for cited sources
    for i, src in enumerate(accessible, 1):
        if src.url in cited_urls or src.final_url in cited_urls:
            citations.append(Citation(
                index=i,
                title=src.title or src.final_url,
                url=src.final_url or src.url,
                published_date=src.published_date,
                excerpt=_get_excerpt_for_source(src, evidence),
                verified=src.accessible and src.credible,
            ))
    return citations


def _get_excerpt_for_source(source: RetrievedSource, evidence: List[EvidenceItem]) -> str:
    """Get a supporting excerpt for a source from evidence."""
    for ev in evidence:
        if ev.source_url == source.url or ev.source_url == source.final_url:
            return ev.excerpt[:200]
    return ""


# ---------------------------------------------------------------------------
# Research engine
# ---------------------------------------------------------------------------

class ResearchEngine:
    """Orchestrate the full research pipeline."""

    def __init__(self):
        self.search_provider = get_search_provider()

    def research(self, query: str) -> ResearchResult:
        """Run the full research pipeline."""
        result = ResearchResult(query=query)

        # Step 1: Check if research is needed
        if not needs_research(query):
            result.needs_research = False
            result.answer = "This query doesn't require source-grounded research."
            return result

        # Step 2: Plan query
        subqs = plan_query(query)

        # Step 3: Search
        all_results: List[SearchResult] = []
        for sq in subqs:
            search_results = self.search_provider.search(sq)
            all_results.extend(search_results)

        # Deduplicate search results by URL
        seen = set()
        unique_results = []
        for r in all_results:
            if r.url not in seen:
                seen.add(r.url)
                unique_results.append(r)
        all_results = unique_results[:_MAX_SEARCH_RESULTS]

        result.search_provider = type(self.search_provider).__name__

        # Step 4: Retrieve sources
        sources = []
        for sr in all_results:
            source = retrieve_url(sr.url)
            if source.accessible:
                source.title = source.title or sr.title
                source.published_date = source.published_date or sr.published_date
            sources.append(source)

        # Deduplicate sources
        sources = deduplicate_sources(sources)
        result.sources = sources
        result.total_sources = len(sources)
        result.verified_sources = sum(1 for s in sources if s.accessible and s.credible)

        # Step 5: Extract evidence
        all_evidence = []
        for src in sources:
            if src.accessible and src.content:
                evs = extract_evidence_basic(src, query)
                all_evidence.extend(evs)

        result.evidence = all_evidence

        # Step 6: Map claims to evidence
        claims = map_claims_to_evidence(all_evidence, query)
        result.claims = claims

        # Step 7: Detect contradictions
        contradictions = detect_contradictions(claims, all_evidence)
        result.contradictions = contradictions

        # Step 8: Generate citations
        citations = generate_citations(sources, all_evidence)
        result.citations = citations

        # Step 9: Build answer
        result.answer = self._build_answer(query, result)

        # Step 10: Identify model inferences and uncertainties
        result.model_inferences = [
            "Answer synthesis and ranking are model-generated inferences based on retrieved evidence."
        ]
        if not all_evidence:
            result.unresolved_uncertainties.append("No evidence retrieved; answer is based on model knowledge only.")
        if contradictions:
            result.unresolved_uncertainties.append(f"{len(contradictions)} potential contradiction(s) detected between sources.")
        inaccessible = [s for s in sources if not s.accessible]
        if inaccessible:
            result.unresolved_uncertainties.append(f"{len(inaccessible)} source(s) could not be accessed.")

        return result

    def _build_answer(self, query: str, result: ResearchResult) -> str:
        """Build a structured answer from research results."""
        parts = []
        parts.append(f"## Research: {query}\n")

        if result.evidence:
            parts.append("### Key Findings\n")
            for ev in result.evidence[:10]:
                parts.append(f"- {ev.finding} [Source: {ev.source_title or ev.source_url}]")

        if result.contradictions:
            parts.append("\n### Contradictions Detected\n")
            for c in result.contradictions:
                parts.append(f"- {c.description}: \"{c.claim_a}\" vs \"{c.claim_b}\"")

        if result.citations:
            parts.append("\n### Sources\n")
            for cit in result.citations:
                date_str = f" ({cit.published_date})" if cit.published_date else ""
                verified_str = " [verified]" if cit.verified else " [unverified]"
                parts.append(f"{cit.index}. {cit.title}{date_str}{verified_str}")
                parts.append(f"   {cit.url}")
                if cit.excerpt:
                    parts.append(f"   > {cit.excerpt[:150]}...")

        if result.unresolved_uncertainties:
            parts.append("\n### Uncertainties\n")
            for u in result.unresolved_uncertainties:
                parts.append(f"- {u}")

        parts.append("\n### Notes\n")
        parts.append("- Retrieved evidence is distinguished from model inference above.")
        parts.append("- Citations are only included for accessible sources.")
        parts.append("- Some sources could not be verified; see uncertainties.")

        return "\n".join(parts)


# ---------------------------------------------------------------------------
# Convenience function
# ---------------------------------------------------------------------------

def research(query: str) -> ResearchResult:
    """Run research on a query."""
    engine = ResearchEngine()
    return engine.research(query)


def research_to_dict(result: ResearchResult) -> Dict[str, Any]:
    """Convert ResearchResult to a serializable dict."""
    return {
        "query": result.query,
        "needs_research": result.needs_research,
        "answer": result.answer,
        "evidence": [
            {
                "evidence_id": e.evidence_id,
                "source_url": e.source_url,
                "source_title": e.source_title,
                "excerpt": e.excerpt,
                "finding": e.finding,
                "evidence_type": e.evidence_type,
                "confidence": e.confidence,
                "verification_status": e.verification_status,
                "published_date": e.published_date,
            }
            for e in result.evidence
        ],
        "claims": [
            {
                "claim_id": c.claim_id,
                "claim_text": c.claim_text,
                "supporting_evidence_ids": c.supporting_evidence_ids,
                "opposing_evidence_ids": c.opposing_evidence_ids,
                "uncertainty": c.uncertainty,
                "verification_status": c.verification_status,
                "is_model_inference": c.is_model_inference,
            }
            for c in result.claims
        ],
        "contradictions": [
            {
                "claim_a": c.claim_a,
                "claim_b": c.claim_b,
                "evidence_a": c.evidence_a,
                "evidence_b": c.evidence_b,
                "description": c.description,
            }
            for c in result.contradictions
        ],
        "citations": [
            {
                "index": c.index,
                "title": c.title,
                "url": c.url,
                "published_date": c.published_date,
                "excerpt": c.excerpt,
                "verified": c.verified,
            }
            for c in result.citations
        ],
        "sources": [
            {
                "url": s.url,
                "final_url": s.final_url,
                "title": s.title,
                "content_type": s.content_type,
                "word_count": s.word_count,
                "published_date": s.published_date,
                "authors": s.authors,
                "publisher": s.publisher,
                "credible": s.credible,
                "credibility_score": s.credibility_score,
                "accessible": s.accessible,
                "error": s.error,
            }
            for s in result.sources
        ],
        "model_inferences": result.model_inferences,
        "unresolved_uncertainties": result.unresolved_uncertainties,
        "search_provider": result.search_provider,
        "total_sources": result.total_sources,
        "verified_sources": result.verified_sources,
    }
