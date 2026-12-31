#!/usr/bin/env python3
"""Manga Starz auto-update checker.

Probes the known Manga Starz domains, follows redirects to find the
canonical host, and verifies a sample manga page still exposes the
Madara chapter-list markup the extension relies on.

Exit codes:
  0  healthy, or (with --apply) a clear domain move was patched
  2  ambiguous failure (markup gone / site unreachable / unexpected
     redirect target) -- never auto-patch, a human should look
  3  domain moved and --apply was not given (patch available)

With --apply, a patch is made ONLY on clear evidence: the current
baseUrl host redirects to (or is dead while) another starzmanga host
that serves the sample page with intact chapter markup. The patch
updates baseUrl, extends the IPv4-preference host list in
MangaStarz.kt, and bumps versionCode by 1. Nothing changes when the
site is already where the extension points, so there are no
version-bump loops. The source name/lang are never touched, so the
source ID (library linkage) cannot change.
"""

import argparse
import json
import re
import ssl
import sys
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urljoin, urlparse

ROOT = Path(__file__).resolve().parents[2]
BUILD_GRADLE = ROOT / "src/ar/mangastarz/build.gradle.kts"
SOURCE_KT = ROOT / (
    "src/ar/mangastarz/src/eu/kanade/tachiyomi/extension/ar/mangastarz/MangaStarz.kt"
)

KNOWN_HOSTS = ["starzmanga.org", "starzmanga.net", "starzmanga.com"]
# Hosts we are willing to auto-follow to. A redirect anywhere else is
# treated as ambiguous (possible hijack / parked domain) -> issue, no patch.
ALLOWED_HOST_RE = re.compile(r"^(www\.)?(starzmanga|manga-starz)\.[a-z]{2,}$")
SAMPLE_PATH = "/manga/black-clover/"
USER_AGENT = (
    "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36"
)
HEADERS = {"User-Agent": USER_AGENT, "Accept-Language": "ar,en;q=0.9"}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def fetch(url, follow=True, timeout=25):
    """Return (status, final_url, body_text). Redirects followed manually
    so the chain is visible; body only read on the final response."""
    opener = urllib.request.build_opener(
        NoRedirect, urllib.request.HTTPSHandler(context=ssl.create_default_context())
    )
    chain = []
    current = url
    for _ in range(8):
        req = urllib.request.Request(current, headers=HEADERS)
        try:
            with opener.open(req, timeout=timeout) as resp:
                body = resp.read(2_000_000).decode("utf-8", "replace")
                return resp.status, current, body, chain
        except urllib.error.HTTPError as e:
            location = e.headers.get("Location")
            if follow and e.code in (301, 302, 303, 307, 308) and location:
                nxt = urljoin(current, location)
                chain.append({"from": current, "status": e.code, "to": nxt})
                current = nxt
                continue
            body = e.read(500_000).decode("utf-8", "replace") if e.fp else ""
            return e.code, current, body, chain
        except Exception as e:  # DNS, TLS, timeout, reset...
            return 0, current, f"{type(e).__name__}: {e}", chain
    return 0, current, "too many redirects", chain


def chapter_link_count(html):
    """Madara chapter list: links like /manga/<slug>/<number>/ inside
    wp-manga-chapter items. Count distinct chapter URLs."""
    urls = set(re.findall(r'href="[^"]*/manga/black-clover/\d+/?"', html))
    return len(urls)


def current_base_url():
    text = BUILD_GRADLE.read_text()
    m = re.search(r'baseUrl\s*=\s*"([^"]+)"', text)
    if not m:
        raise SystemExit("baseUrl not found in build.gradle.kts")
    return m.group(1)


def probe():
    base_url = current_base_url()
    base_host = urlparse(base_url).hostname
    hosts = list(dict.fromkeys([base_host] + KNOWN_HOSTS))
    results = {}
    canonical = None
    for host in hosts:
        status, final_url, body, chain = fetch(f"https://{host}/")
        final_host = urlparse(final_url).hostname or ""
        results[host] = {
            "status": status,
            "final_url": final_url,
            "redirects": chain,
        }
        if status == 200 and ALLOWED_HOST_RE.match(final_host):
            # Prefer the host the current baseUrl resolves to; otherwise
            # the first healthy allowed host wins.
            if host == base_host or canonical is None:
                canonical = final_host
    report = {
        "base_url": base_url,
        "base_host": base_host,
        "canonical_host": canonical,
        "probes": results,
    }
    if canonical is None:
        report["verdict"] = "ambiguous"
        report["reason"] = "no known host served a healthy homepage"
        return report

    status, final_url, body, _ = fetch(f"https://{canonical}{SAMPLE_PATH}")
    chapters = chapter_link_count(body) if status == 200 else 0
    report["sample"] = {
        "url": final_url,
        "status": status,
        "chapter_links": chapters,
        "cloudflare_challenge": "just a moment" in body.lower()[:2000],
    }
    if status != 200 or chapters < 5:
        report["verdict"] = "ambiguous"
        report["reason"] = (
            f"sample page on {canonical} returned {status} with "
            f"{chapters} chapter links (markup may have changed, or "
            "Cloudflare is challenging this client)"
        )
        return report

    if canonical == base_host:
        report["verdict"] = "healthy"
        report["reason"] = "canonical host matches extension baseUrl, markup intact"
    else:
        # Only auto-patch when the old host clearly points at the new
        # one (redirect chain) or is dead; a live-but-different old
        # host could be a split/parked site -> human decision.
        old = results.get(base_host, {})
        old_final = urlparse(old.get("final_url", "")).hostname
        if old_final == canonical or old.get("status") == 0:
            report["verdict"] = "moved"
            report["reason"] = f"site moved {base_host} -> {canonical}, markup intact there"
        else:
            report["verdict"] = "ambiguous"
            report["reason"] = (
                f"{base_host} still answers (final {old.get('final_url')}) "
                f"but {canonical} also looks canonical; not auto-patching"
            )
    return report


def apply_patch(report):
    canonical = report["canonical_host"]
    gradle = BUILD_GRADLE.read_text()
    gradle = re.sub(
        r'(baseUrl\s*=\s*")[^"]+(")', rf"\g<1>https://{canonical}\g<2>", gradle
    )
    m = re.search(r"versionCode\s*=\s*(\d+)", gradle)
    if not m:
        raise SystemExit("versionCode not found in build.gradle.kts")
    old_code = int(m.group(1))
    gradle = gradle[: m.start(1)] + str(old_code + 1) + gradle[m.end(1):]
    BUILD_GRADLE.write_text(gradle)

    kt = SOURCE_KT.read_text()
    hosts = list(dict.fromkeys(KNOWN_HOSTS + [canonical]))
    condition = " &&\n                    ".join(
        f'!hostname.equals("{h}", ignoreCase = true)' for h in hosts
    )
    new_kt, n = re.subn(
        r"if \(!hostname\.equals\(.*?\) \{\n",
        f"if ({condition}\n                ) {{\n",
        kt,
        count=1,
        flags=re.S,
    )
    if n == 0:
        raise SystemExit("IPv4 host condition not found in MangaStarz.kt")
    SOURCE_KT.write_text(new_kt)
    return old_code, old_code + 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true",
                    help="patch baseUrl/hosts/versionCode on a clear domain move")
    args = ap.parse_args()

    report = probe()
    if report["verdict"] == "moved" and args.apply:
        old, new = apply_patch(report)
        report["patched"] = {"versionCode": [old, new],
                             "base_url": f"https://{report['canonical_host']}"}
    print(json.dumps(report, indent=2, ensure_ascii=False))
    if report["verdict"] == "healthy":
        return 0
    if report["verdict"] == "moved":
        return 0 if args.apply else 3
    return 2


if __name__ == "__main__":
    sys.exit(main())
