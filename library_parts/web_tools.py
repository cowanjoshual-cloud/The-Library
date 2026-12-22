from typing import Dict, Any


import ipaddress
import json
import socket
import urllib.request
import urllib.parse
import urllib.error
import datetime
import re


def _ssrf_blocked(url: str) -> bool:
    """True when the URL host resolves to a non-public address.

    Web/research panels fetch model-chosen URLs; loopback/private targets
    would let a fetched page (or a prompt-injected instruction) reach local
    services such as local_studio, Ollama, or the mesh room. Localhost access
    stays available to the systems/terminal panels, and callers may pass
    ``allow_local=true`` explicitly. DNS failure is not blocked here: the
    fetch itself will fail honestly.
    """
    try:
        host = urllib.parse.urlparse(url).hostname or ""
        if host.lower() in ("localhost",):
            return True
        try:
            ip = ipaddress.ip_address(host)
            return bool(ip.is_private or ip.is_loopback or ip.is_link_local
                        or ip.is_multicast or ip.is_reserved or ip.is_unspecified)
        except ValueError:
            pass
        for info in socket.getaddrinfo(host, None):
            ip = ipaddress.ip_address(info[4][0])
            if (ip.is_private or ip.is_loopback or ip.is_link_local
                    or ip.is_multicast or ip.is_reserved or ip.is_unspecified):
                return True
    except Exception:
        return False
    return False


class WebTools:
    def _do_crypto_price(self, params: Dict[str, Any]) -> Dict[str, Any]:
        """Fetches live cryptocurrency spot price and formats it with the current date."""
        asset = params.get("asset", "BTC").upper()
        if asset in ["BITCOIN", "BTC"]:
            pair = "BTC-USD"
            display_name = "bitcoin"
        elif asset in ["ETHEREUM", "ETH"]:
            pair = "ETH-USD"
            display_name = "ethereum"
        else:
            pair = f"{asset}-USD"
            display_name = asset.lower()

        # Try Coinbase API first
        try:
            url = f"https://api.coinbase.com/v2/prices/{pair}/spot"
            req = urllib.request.Request(url, headers={"User-Agent": self.USER_AGENT})
            with urllib.request.urlopen(req, timeout=5) as response:
                data = json.loads(response.read().decode("utf-8"))
                price_val = float(data["data"]["amount"])
                formatted_price = f"${price_val:,.2f}"

                # Format current date (e.g., November 2, 2026)
                now = datetime.datetime.now()
                day = now.day
                formatted_date = f"{now.strftime('%B')} {day}, {now.year}"

                answer = f"Todays price of {display_name} **{formatted_date}** is {formatted_price}"

                return {
                    "source": "Coinbase API (Live)",
                    "asset": display_name,
                    "date": formatted_date,
                    "price_numeric": price_val,
                    "formatted_price": formatted_price,
                    "answer": answer
                }
        except Exception as e:
            print(f" [Gateway] Coinbase API error: {e}. Trying CoinGecko fallback...")

        # CoinGecko fallback
        try:
            cg_id = "bitcoin" if asset in ["BITCOIN", "BTC"] else "ethereum"
            url = f"https://api.coingecko.com/api/v3/simple/price?ids={cg_id}&vs_currencies=usd"
            req = urllib.request.Request(url, headers={"User-Agent": self.USER_AGENT})
            with urllib.request.urlopen(req, timeout=5) as response:
                data = json.loads(response.read().decode("utf-8"))
                price_val = float(data[cg_id]["usd"])
                formatted_price = f"${price_val:,.2f}"
                now = datetime.datetime.now()
                day = now.day
                formatted_date = f"{now.strftime('%B')} {day}, {now.year}"
                answer = f"Todays price of {display_name} **{formatted_date}** is {formatted_price}"
                return {
                    "source": "CoinGecko API (Live)",
                    "asset": display_name,
                    "date": formatted_date,
                    "price_numeric": price_val,
                    "formatted_price": formatted_price,
                    "answer": answer
                }
        except Exception as e2:
            return {"error": f"Failed to retrieve crypto price: {e2}"}

    def _do_web_search(self, params: Dict[str, Any]) -> Dict[str, Any]:
        """Real web search and asset lookup router using open JSON APIs + web fallbacks."""
        query = params.get("query", "").strip()
        if not query:
            return {"source": "search_gateway", "query": "", "results": [], "summary": "Empty search query."}
        q_lower = query.lower()

        # If the search query is about bitcoin or crypto price, dispatch to real price fetcher
        if any(w in q_lower for w in ["bitcoin", "btc"]) and any(w in q_lower for w in ["price", "cost", "value", "worth", "quote", "rate"]):
            return self._do_crypto_price({"asset": "BTC"})
        elif any(w in q_lower for w in ["ethereum", "eth"]) and any(w in q_lower for w in ["price", "cost", "value"]):
            return self._do_crypto_price({"asset": "ETH"})

        snippets = []
        sources_used = []
        encoded_query = urllib.parse.quote_plus(query)

        # 1. Live weather lookup via Open-Meteo when asking about weather/forecast/temperature
        if any(w in q_lower for w in ["weather", "forecast", "temperature"]):
            try:
                city_m = re.search(r'(?:in|for|at)\s+([a-zA-Z\s,.-]{2,40}?)(?:\s+today|\s+now|\?|$)', query, re.I)
                city = (city_m.group(1) if city_m else re.sub(r'\b(weather|forecast|temperature|today|current|what|is|the)\b', '', q_lower)).strip(' ?.,')
                if city:
                    geo_url = f"https://geocoding-api.open-meteo.com/v1/search?name={urllib.parse.quote_plus(city)}&count=1&format=json"
                    with urllib.request.urlopen(urllib.request.Request(geo_url, headers={"User-Agent": self.USER_AGENT}), timeout=6) as r:
                        geo = json.loads(r.read().decode("utf-8"))
                    loc = (geo.get("results") or [None])[0]
                    if loc:
                        wx_url = (
                            f"https://api.open-meteo.com/v1/forecast?latitude={loc['latitude']}&longitude={loc['longitude']}"
                            "&current=temperature_2m,relative_humidity_2m,apparent_temperature,wind_speed_10m,weather_code"
                            "&temperature_unit=fahrenheit&wind_speed_unit=mph"
                        )
                        with urllib.request.urlopen(urllib.request.Request(wx_url, headers={"User-Agent": self.USER_AGENT}), timeout=6) as r:
                            wx = json.loads(r.read().decode("utf-8"))
                        cur = wx.get("current", {})
                        place = ", ".join(p for p in [loc.get("name"), loc.get("admin1"), loc.get("country")] if p)
                        snippets.append(
                            f"Live weather for {place}: {cur.get('temperature_2m')}°F "
                            f"(feels like {cur.get('apparent_temperature')}°F), "
                            f"humidity {cur.get('relative_humidity_2m')}%, wind {cur.get('wind_speed_10m')} mph."
                        )
                        sources_used.append("Open-Meteo")
            except Exception:
                pass

        # 2. DuckDuckGo Instant Answer JSON API
        try:
            ia_url = f"https://api.duckduckgo.com/?q={encoded_query}&format=json&no_html=1&skip_disambig=1"
            req = urllib.request.Request(ia_url, headers={"User-Agent": self.USER_AGENT})
            with urllib.request.urlopen(req, timeout=8) as response:
                ia = json.loads(response.read().decode("utf-8"))
            if ia.get("Answer"):
                snippets.append(str(ia["Answer"]).strip())
                sources_used.append("DuckDuckGo Instant Answer")
            if ia.get("AbstractText"):
                src_label = f" ({ia.get('AbstractSource')})" if ia.get("AbstractSource") else ""
                snippets.append(f"{ia['AbstractText'].strip()}{src_label}")
                if "DuckDuckGo Instant Answer" not in sources_used:
                    sources_used.append("DuckDuckGo Instant Answer")
            if ia.get("Definition"):
                snippets.append(str(ia["Definition"]).strip())
            for topic in ia.get("RelatedTopics", [])[:3]:
                if isinstance(topic, dict) and topic.get("Text"):
                    snippets.append(topic["Text"].strip())
                    if len(snippets) >= 4:
                        break
        except Exception:
            pass

        # 3. Wikipedia Search API for broader factual/encyclopedic coverage
        if len(snippets) < 3:
            try:
                wiki_url = (
                    f"https://en.wikipedia.org/w/api.php?action=query&list=search"
                    f"&srsearch={encoded_query}&format=json&srlimit=3"
                )
                req = urllib.request.Request(wiki_url, headers={"User-Agent": self.USER_AGENT})
                with urllib.request.urlopen(req, timeout=8) as response:
                    wdata = json.loads(response.read().decode("utf-8"))
                for item in wdata.get("query", {}).get("search", []):
                    title = item.get("title", "")
                    snip = re.sub(r'<[^>]+>', '', item.get("snippet", ""))
                    snip = re.sub(r'\s+', ' ', snip).strip()
                    if snip:
                        snippets.append(f"{title}: {snip}...")
                        if "Wikipedia" not in sources_used:
                            sources_used.append("Wikipedia API")
            except Exception:
                pass

        # 4. DuckDuckGo HTML fallback (only when HTTP 200 returns real snippets)
        if not snippets:
            try:
                url = f"https://html.duckduckgo.com/html/?q={encoded_query}"
                req = urllib.request.Request(url, headers={"User-Agent": self.USER_AGENT})
                with urllib.request.urlopen(req, timeout=8) as response:
                    if getattr(response, "status", 200) == 200:
                        raw_html = response.read().decode("utf-8", errors="ignore")
                        found = re.findall(r'<a class="result__snippet[^>]*>(.*?)</a>', raw_html, re.DOTALL)
                        if not found:
                            found = re.findall(r'class="(?:snippet|result__snippet|result-line)[^"]*"[^>]*>(.*?)</(?:a|td|div)>', raw_html, re.DOTALL)
                        clean_snippets = [re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', '', s)).strip() for s in found]
                        clean_snippets = [s for s in clean_snippets if len(s) > 15][:3]
                        if clean_snippets:
                            snippets.extend(clean_snippets)
                            sources_used.append("DuckDuckGo Web")
            except Exception as e:
                print(f" [Gateway] Web search fetch failed: {e}")

        # Deduplicate while preserving order
        seen = set()
        unique_snippets = []
        for s in snippets:
            if s and s not in seen:
                seen.add(s)
                unique_snippets.append(s)
        unique_snippets = unique_snippets[:5]

        if unique_snippets:
            return {
                "source": " + ".join(sources_used) if sources_used else "Web Research Gateway",
                "query": query,
                "results": unique_snippets,
                "summary": " ".join(unique_snippets)
            }

        return {
            "source": "search_gateway",
            "query": query,
            "results": [],
            "summary": f"No web results could be retrieved for '{query}' (search backend returned nothing or is unreachable)."
        }

    def _do_web_fetch_page(self, params: Dict[str, Any]) -> Dict[str, Any]:
        """Fetches and extracts clean readable text/markdown from a web URL."""
        url = params.get("url", "").strip()
        if not url:
            return {"error": "Missing 'url' parameter"}
        if not url.startswith("http://") and not url.startswith("https://"):
            url = "https://" + url
        if _ssrf_blocked(url) and not params.get("allow_local"):
            return {"error": "Blocked: URL resolves to a local/private address. "
                             "Use the systems panel for localhost access."}
        # Preserve directory URLs and signed query strings.

        try:
            req = urllib.request.Request(url, headers={"User-Agent": self.USER_AGENT})
            with urllib.request.urlopen(req, timeout=8) as response:
                raw_html = response.read().decode("utf-8", errors="ignore")

                # Extract title
                title_match = re.search(r'<title>(.*?)</title>', raw_html, re.IGNORECASE | re.DOTALL)
                title = title_match.group(1).strip() if title_match else url

                # Strip script, style, comments
                clean_html = re.sub(r'<script.*?</script>', '', raw_html, flags=re.DOTALL | re.IGNORECASE)
                clean_html = re.sub(r'<style.*?</style>', '', clean_html, flags=re.DOTALL | re.IGNORECASE)
                clean_html = re.sub(r'<!--.*?-->', '', clean_html, flags=re.DOTALL)

                # Strip all tags and reduce whitespace
                text = re.sub(r'<[^>]+>', ' ', clean_html)
                text = re.sub(r'\s+', ' ', text).strip()

                # Truncate content for context safety
                offset = max(0, int(params.get("offset", 0)))
                preview = text[offset:offset + int(params.get("length", 8000))]

                return {
                    "url": url,
                    "title": title,
                    "length": len(text),
                    "content": preview,
                    "status": "success"
                }
        except Exception as e:
            return {"error": f"Failed to fetch page '{url}': {e}"}
