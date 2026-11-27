"""Mənbə etibarlılığı: Admiralty Code (NATO) sistemi əsasında.

Mənbə etibarlılığı (hərf):
  A - tam etibarlı      (rəsmi dövlət, beynəlxalq təşkilat, akademik)
  B - adətən etibarlı   (əsas xəbər agentlikləri, ensiklopediyalar, rəsmi şirkət saytı)
  C - kifayət qədər     (adi xəbər saytları, ixtisaslaşmış bloqlar)
  D - adətən etibarsız  (forumlar, sosial şəbəkələr, anonim platformalar)
  E - etibarsız
  F - qiymətləndirilə bilməz (mənbə yoxdur / naməlum)

Məlumatın etibarlılığı (rəqəm):
  1 - təsdiqlənmiş (≥2 müstəqil mənbə + yoxlama keçib)
  2 - ehtimal ki doğru (yoxlama keçib, tək mənbə)
  3 - mümkün doğru (yoxlanmayıb, amma sitat mənbədə tapılıb)
  4 - şübhəli
  5 - ehtimal ki yanlış (mənbə ziddiyyət göstərir)
  6 - qiymətləndirilə bilməz
"""
from __future__ import annotations

from ..textutil import domain_of

TIER_A_SUFFIXES = (".gov", ".mil", ".edu", ".gov.az", ".edu.az", ".gov.uk", ".gov.tr", ".europa.eu", ".int", ".un.org")
TIER_A_DOMAINS = {
    "who.int", "un.org", "worldbank.org", "imf.org", "oecd.org", "nato.int", "europa.eu",
    "rdap.org", "crt.sh", "archive.org", "web.archive.org", "cloudflare-dns.com", "e-qanun.az", "president.az",
}
TIER_B_DOMAINS = {
    "wikipedia.org", "reuters.com", "apnews.com", "bbc.com", "bbc.co.uk", "afp.com", "bloomberg.com",
    "ft.com", "nytimes.com", "washingtonpost.com", "theguardian.com", "economist.com", "wsj.com",
    "nature.com", "sciencedirect.com", "arxiv.org", "github.com", "api.github.com", "apa.az", "azertac.az",
    "trend.az", "report.az", "interfax.ru", "aa.com.tr", "dw.com", "aljazeera.com", "cnn.com",
    "gdeltproject.org", "sec.gov", "opencorporates.com", "ncbi.nlm.nih.gov", "pubmed.ncbi.nlm.nih.gov",
}
TIER_D_DOMAINS = {
    "reddit.com", "twitter.com", "x.com", "facebook.com", "instagram.com", "tiktok.com", "t.me",
    "telegram.me", "quora.com", "4chan.org", "medium.com", "pastebin.com", "vk.com", "youtube.com",
    "blogspot.com", "wordpress.com", "tumblr.com", "linkedin.com",
}


def source_grade(url: str) -> str:
    d = domain_of(url or "")
    if not d:
        return "F"

    def matches(domains: set[str]) -> bool:
        return any(d == x or d.endswith("." + x) for x in domains)

    if matches(TIER_A_DOMAINS) or d.endswith(TIER_A_SUFFIXES):
        return "A"
    if matches(TIER_B_DOMAINS):
        return "B"
    if matches(TIER_D_DOMAINS):
        return "D"
    return "C"


def credibility(independent_domains: int, verdict: str | None, quote_verified: bool) -> int:
    if verdict == "contradicted":
        return 5
    if verdict == "supported" and independent_domains >= 2:
        return 1
    if verdict == "supported":
        return 2
    if independent_domains >= 2 and quote_verified:
        return 2
    if quote_verified or independent_domains >= 2:
        return 3
    if verdict == "not_found":
        return 4
    return 6


def best_grade(grades: list[str]) -> str:
    order = "ABCDEF"
    return min(grades, key=order.index) if grades else "F"
