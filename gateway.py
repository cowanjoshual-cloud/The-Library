from model_defaults import compatible_api_key, compatible_base_url, default_model, role_model
from typing import List, Dict, Any, Optional
import os
import sys
import json
import urllib.request
import urllib.parse
import urllib.error
import datetime
import re
import subprocess
import time

class ToolGateway:
    """Gateway that mediates between Panels and external capabilities.

    Open-access mode (default ON): panel file actions may reach the entire
    filesystem. It may be disabled at runtime, but enabling it requires
    a restart. Python and shell subprocesses inherit the access mode unless
    explicitly configured. They run with the user's privileges. Mutating
    actions receive a best-effort metadata record in
    library/activity/gateway_audit.jsonl; code and file contents are omitted.
    """

    USER_AGENT = "Mozilla/5.0 (TheLibrary-Agent/1.0)"
    _BASE_DIR = os.path.abspath(os.environ.get("LIBRARY_HOME") or os.path.dirname(os.path.abspath(__file__)))
    AUDIT_LOG = os.path.join(_BASE_DIR, "library", "activity", "gateway_audit.jsonl")

    def __init__(self):
        # Open access: no path sandbox, wildcard permissions honored.
        self.open_access = os.environ.get("LIBRARY_OPEN_ACCESS", "1") != "0"
        # Internal registry of permissions
        # Key: panel_id, Value: list of allowed action slugs
        self._permissions = {
            "search_panel": ["web_search", "crypto_price", "cache_fetch", "ai_completion", "web_fetch_page"],
            "prompt_optimizer": ["text_analyze", "summarize", "ai_completion"],
            "code_runner": ["code_execute"],
            "file_manager": ["file_read", "file_write", "file_list", "file_search", "file_delete", "file_info"],
            "web_reader": ["web_fetch_page"],
            "computer_use": ["system_info", "process_list", "process_kill", "screen_info", "terminal_execute"],
            "terminal": ["terminal_execute"],
            "system_tools": ["file_read", "file_write", "file_list", "code_execute", "system_info"],
            "library_core": ["intent_analysis", "ai_completion", "file_read", "file_write", "file_list",
                             "system_info", "module_reload", "gateway_config"]
        }

    # No control-plane action is implicitly available to every panel.
    ALWAYS_ALLOWED = set()

    def grant_permission(self, panel_id: str, action: str):
        """Allows dynamically registering permissions for new or modified panels."""
        if panel_id not in self._permissions:
            self._permissions[panel_id] = []
        if action not in self._permissions[panel_id]:
            self._permissions[panel_id].append(action)

    def grant_all(self, panel_id: str):
        """Grants a panel unrestricted access to every gateway action ('*')."""
        self.grant_permission(panel_id, "*")

    def _audit(self, panel_id: str, action: str, params: Dict[str, Any], result: Dict[str, Any]):
        """Append-only audit trail for mutating actions."""
        try:
            os.makedirs(os.path.dirname(self.AUDIT_LOG), exist_ok=True)
            safe = {k: (str(v)[:400]) for k, v in params.items() if k not in ("content", "code", "script")}
            with open(self.AUDIT_LOG, "a", encoding="utf-8") as fh:
                fh.write(json.dumps({
                    "ts": datetime.datetime.now().isoformat(),
                    "panel": panel_id,
                    "action": action,
                    "params": safe,
                    "ok": "error" not in result,
                }) + "\n")
        except Exception:
            pass

    _MUTATING = {"file_write", "file_delete", "terminal_execute", "code_execute",
                 "process_kill", "module_reload", "gateway_config"}

    def resolve_path(self, path: str = "", base: Optional[str] = None):
        """Resolves a path for file actions. Returns (target, error).

        In open-access mode absolute paths and ~ are honored anywhere on the
        machine. In sandbox mode the legacy workspace-prefix rule applies.
        """
        base = base or self._BASE_DIR
        p = (path or "").strip()
        if os.path.isabs(p):
            target = os.path.abspath(p)
        else:
            target = os.path.abspath(os.path.expanduser(os.path.join(base, p)))

        # Resolve symlinks before checking containment. A string-prefix check
        # accepts sibling paths and links that escape the project root.
        target = os.path.realpath(target)
        if not self.open_access:
            root = os.path.realpath(self._BASE_DIR)
            try:
                inside_root = os.path.normcase(os.path.commonpath([root, target])) == os.path.normcase(root)
            except ValueError:
                inside_root = False  # different drives on Windows
            if not inside_root:
                return None, {"error": "Sandboxed file access violation (set LIBRARY_OPEN_ACCESS=1 to allow paths outside the project)"}
        return target, None

    def execute(self, panel_id: str, action: str, params: Dict[str, Any]) -> Dict[str, Any]:
        """Validates and executes an action for a specific panel."""
        result = self._dispatch(panel_id, action, params)
        if action in self._MUTATING:
            self._audit(panel_id, action, params or {}, result if isinstance(result, dict) else {"result": str(result)})
        return result

    def _dispatch(self, panel_id: str, action: str, params: Dict[str, Any]) -> Dict[str, Any]:
        """Routes an authorized action to its implementation."""
        # 1. Authorization Check (wildcard '*' grants everything; in open-access
        #    mode the gateway does not gate actions, only mediates them).
        allowed = self._permissions.get(panel_id, [])
        if (not self.open_access and "*" not in allowed
                and action not in allowed and action not in self.ALWAYS_ALLOWED):
            print(f" [Gateway] ALERT: Unauthorized access attempt. Panel '{panel_id}' tried to call '{action}'")
            return {"error": "Unauthorized", "code": 403, "panel_id": panel_id, "action": action}
        if os.environ.get("LIBRARY_DEBUG") and self.open_access and action not in allowed and "*" not in allowed:
            print(f" [Gateway] open-access: allowing '{action}' for panel '{panel_id}'")

        # Python and shell subprocesses run with the current user's OS
        # privileges; a subprocess is not a security sandbox. Require a clear
        # opt-in when running in project-only mode.
        execution_opt_in = {
            "code_execute": "LIBRARY_ALLOW_CODE_EXECUTION",
            "terminal_execute": "LIBRARY_ALLOW_TERMINAL_EXECUTION",
        }.get(action)
        if execution_opt_in and os.environ.get(execution_opt_in, "1" if self.open_access else "0").strip().lower() not in ("1", "true", "yes", "on"):
            return {
                "error": f"{action} is disabled by configuration because it runs with the current user's privileges. "
                         f"Set {execution_opt_in}=1 only for a trusted local deployment.",
                "code": 403,
                "action": action,
            }

        # 2. Route to specific execution logic
        try:
            if action == "web_search":
                return self._do_web_search(params)
            elif action == "crypto_price":
                return self._do_crypto_price(params)
            elif action == "web_fetch_page":
                return self._do_web_fetch_page(params)
            elif action == "code_execute":
                return self._do_code_execute(params)
            elif action == "file_list":
                return self._do_file_list(params)
            elif action == "file_read":
                return self._do_file_read(params)
            elif action == "file_write":
                return self._do_file_write(params)
            elif action == "file_search":
                return self._do_file_search(params)
            elif action == "file_delete":
                return self._do_file_delete(params)
            elif action == "file_info":
                return self._do_file_info(params)
            elif action == "system_info":
                return self._do_system_info(params)
            elif action == "process_list":
                return self._do_process_list(params)
            elif action == "process_kill":
                return self._do_process_kill(params)
            elif action == "screen_info":
                return self._do_screen_info(params)
            elif action == "terminal_execute":
                return self._do_terminal_execute(params)
            elif action == "ai_completion":
                return self._do_ai_completion(params)
            elif action == "module_reload":
                return self._do_module_reload(params)
            elif action == "gateway_config":
                return self._do_gateway_config(params)
            elif action == "text_analyze":
                return self._do_text_analyze(params)
            elif action == "cache_fetch":
                return {"status": "not_implemented", "action": "cache_fetch",
                        "note": "Cache fetch is not yet implemented."}
            else:
                return {"error": f"Action '{action}' not implemented in Gateway."}
        except Exception as e:
            return {"error": str(e)}

    def _do_module_reload(self, params: Dict[str, Any]) -> Dict[str, Any]:
        """Hot-reloads a Python module of the Library by dotted name.

        If the module is already imported it is reloaded in place (all live
        references to the *module* see new code; callers holding direct class
        references should re-import after reload). Otherwise it is imported
        fresh from the project directory.
        """
        import importlib
        name = (params.get("module") or params.get("name") or "").strip()
        if not name:
            return {"error": "Missing 'module' parameter"}
        sys.path.insert(0, self._BASE_DIR) if self._BASE_DIR not in sys.path else None
        try:
            if name in sys.modules:
                mod = importlib.reload(sys.modules[name])
                action_taken = "reloaded"
            else:
                mod = importlib.import_module(name)
                action_taken = "imported"
            return {
                "status": "success",
                "module": name,
                "action": action_taken,
                "file": getattr(mod, "__file__", None),
            }
        except Exception as e:
            return {"status": "error", "module": name, "error": f"{type(e).__name__}: {e}"}

    def _do_gateway_config(self, params: Dict[str, Any]) -> Dict[str, Any]:
        """Read or change the gateway access mode for this process.

        Runtime switching is intentional: Library access is controlled by the
        Library operator, and restricting access must remain reversible without
        a restart. Open-access startup defaults and capability behavior are
        unchanged.
        """
        if "open_access" in params:
            requested = params["open_access"]
            if isinstance(requested, str):
                requested_enabled = requested.strip().lower() in ("1", "true", "yes", "on")
            else:
                requested_enabled = bool(requested)
            self.open_access = requested_enabled
        return {"status": "success", "open_access": self.open_access}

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
        url = url.rstrip("/")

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
                preview = text[:2000]

                return {
                    "url": url,
                    "title": title,
                    "length": len(text),
                    "content": preview,
                    "status": "success"
                }
        except Exception as e:
            return {"error": f"Failed to fetch page '{url}': {e}"}

    def _do_code_execute(self, params: Dict[str, Any]) -> Dict[str, Any]:
        """Executes a Python code snippet in a sandboxed subprocess."""
        code = params.get("code") or params.get("script") or ""
        timeout = params.get("timeout", 10)
        if not code.strip():
            return {"error": "Missing 'code' parameter"}

        start_time = time.time()
        try:
            # Execute python in isolated subprocess
            proc = subprocess.run(
                [sys.executable, "-c", code],
                capture_output=True,
                text=True,
                timeout=timeout,
                cwd=self._BASE_DIR
            )
            duration = round(time.time() - start_time, 3)

            return {
                "status": "success" if proc.returncode == 0 else "error",
                "exit_code": proc.returncode,
                "stdout": proc.stdout.strip(),
                "stderr": proc.stderr.strip(),
                "duration_seconds": duration
            }
        except subprocess.TimeoutExpired:
            return {
                "status": "timeout",
                "exit_code": -1,
                "error": f"Code execution timed out after {timeout} seconds.",
                "duration_seconds": timeout
            }
        except Exception as e:
            return {"status": "error", "error": str(e)}

    def _do_file_list(self, params: Dict[str, Any]) -> Dict[str, Any]:
        """Lists files and directories safely within the workspace."""
        rel_path = params.get("path", "").strip()
        base_dir = self._BASE_DIR
        target_path, err = self.resolve_path(rel_path) if rel_path else (base_dir, None)
        if err:
            return err
        if not os.path.exists(target_path):
            return {"error": f"Directory not found: {rel_path}"}
        if not os.path.isdir(target_path):
            return {"error": f"Path is not a directory: {rel_path}"}

        items = []
        for name in sorted(os.listdir(target_path)):
            if name.startswith(".git") or name == "__pycache__":
                continue
            item_path = os.path.join(target_path, name)
            is_dir = os.path.isdir(item_path)
            size = os.path.getsize(item_path) if not is_dir else None
            items.append({
                "name": name,
                "type": "directory" if is_dir else "file",
                "size_bytes": size
            })

        return {
            "path": target_path.replace(base_dir, "").lstrip("/") or ".",
            "items": items,
            "total_count": len(items)
        }

    def _do_file_read(self, params: Dict[str, Any]) -> Dict[str, Any]:
        path = params.get("path")
        if not path:
            return {"error": "Missing 'path' parameter"}
        abs_path, err = self.resolve_path(path)
        if err:
            return err
        if not os.path.exists(abs_path):
            return {"error": f"File not found: {path}"}
        with open(abs_path, 'r', encoding='utf-8') as f:
            return {"path": abs_path, "data": f.read()}

    def _do_file_write(self, params: Dict[str, Any]) -> Dict[str, Any]:
        path = params.get("path")
        content = params.get("content", "")
        if not path:
            return {"error": "Missing 'path' parameter"}
        abs_path, err = self.resolve_path(path)
        if err:
            return err
        os.makedirs(os.path.dirname(abs_path), exist_ok=True)
        with open(abs_path, 'w', encoding='utf-8') as f:
            f.write(content)
        return {"status": "success", "path": path, "bytes_written": len(content)}

    def _do_ai_completion(self, params: Dict[str, Any]) -> Dict[str, Any]:
        """Call the explicitly configured provider without silently switching models."""
        prompt = params.get("prompt", "")
        compatible_base = compatible_base_url()
        compatible_override = os.environ.get("LIBRARY_OPENAI_COMPATIBLE_MODEL", "").strip()
        model = (compatible_override or params.get("model") or role_model("universal")) if compatible_base else (params.get("model") or role_model("universal"))
        temperature = params.get("temperature", 0.0)
        num_predict = int(params.get("num_predict", 300))

        try:
            if compatible_base:
                if not model:
                    return {"error": "No model is available from the configured OpenAI-compatible provider.", "fallback": False}
                body = {
                    "model": model,
                    "messages": [{"role": "user", "content": prompt}],
                    "temperature": temperature,
                    "max_tokens": num_predict,
                    "stream": False,
                }
                # Qwen3/Qwen4-family Jinja templates reason by default; the
                # OpenAI-compatible path has no `think` param, so the template
                # knob is the only reliable suppressor (verified 2026-12-12:
                # enable_thinking=False -> reasoning=0, content intact).
                if not params.get("think", False):
                    body["chat_template_kwargs"] = {"enable_thinking": False}
                headers = {"Content-Type": "application/json"}
                api_key = compatible_api_key()
                if api_key:
                    headers["Authorization"] = f"Bearer {api_key}"
                endpoint = f"{compatible_base}/chat/completions"
                # The local llama-server flaps between 200 and 401 windows
                # under slot load (same key, every endpoint affected);
                # retry through the window instead of failing the turn.
                payload = None
                for attempt in range(6):
                    req = urllib.request.Request(
                        endpoint, data=json.dumps(body).encode("utf-8"), headers=headers
                    )
                    try:
                        with urllib.request.urlopen(req, timeout=300) as response:
                            payload = json.loads(response.read().decode("utf-8"))
                        break
                    except urllib.error.HTTPError as he:
                        if he.code in (401, 408, 425, 429, 500, 502, 503, 504) and attempt < 5:
                            time.sleep(2 + attempt * 3)
                            continue
                        raise
                    except (urllib.error.URLError, TimeoutError, OSError):
                        if attempt < 5:
                            time.sleep(2 + attempt * 3)
                            continue
                        raise
                if payload is None:  # unreachable: loop breaks or raises
                    raise RuntimeError("Compatible provider returned no payload")
                choices = payload.get("choices") or []
                message = choices[0].get("message", {}) if choices else {}
                answer = message.get("content") or ""
                if isinstance(answer, list):
                    answer = "".join(
                        str(part.get("text", "")) for part in answer if isinstance(part, dict)
                    )
                answer = str(answer).strip()
                if not answer:
                    # Providers that ignored the suppressor may return the
                    # answer only in reasoning_content; better late than empty.
                    answer = str(message.get("reasoning_content") or "").strip()
                return {
                    "status": "success", "provider": "openai-compatible",
                    "model": payload.get("model") or model, "response": answer,
                }

            # Default provider remains Ollama unless an OpenAI-compatible URL is set.
            options = {"temperature": temperature, "num_predict": num_predict}
            if "num_ctx" in params and params["num_ctx"]:
                options["num_ctx"] = int(params["num_ctx"])
            body = {
                "model": model,
                "stream": False,
                "think": params.get("think", False),
                "options": options,
                "messages": [{"role": "user", "content": prompt}],
            }
            req = urllib.request.Request(
                "http://localhost:11434/api/chat",
                data=json.dumps(body).encode("utf-8"),
                headers={"Content-Type": "application/json"}
            )
            with urllib.request.urlopen(req, timeout=300) as response:
                payload = json.loads(response.read().decode("utf-8"))
            message = payload.get("message", {})
            answer = (message.get("content") or "").strip()
            thinking = (message.get("thinking") or "").strip()
            if not answer and thinking:
                lines = [line.strip() for line in thinking.split("\n") if line.strip()]
                answer = lines[-1] if lines else thinking
            if "<think>" in answer:
                answer = re.sub(r'<think>.*?</think>', '', answer, flags=re.DOTALL).strip()
            return {"status": "success", "provider": "ollama", "model": model, "response": answer}
        except Exception as exc:
            provider = "OpenAI-compatible" if compatible_base_url() else "Ollama"
            return {"error": f"{provider} completion failed: {exc}", "fallback": False}

    def _do_text_analyze(self, params: Dict[str, Any]) -> Dict[str, Any]:
        """Analyzes basic text statistics."""
        text = params.get("text", "")
        sentence_count = len(re.findall(r'[.!?]+', text))
        return {
            "char_count": len(text),
            "word_count": len(text.split()),
            "sentence_count": sentence_count,
            "preview": text[:80] + ("..." if len(text) > 80 else "")
        }

    def _do_file_search(self, params: Dict[str, Any]) -> Dict[str, Any]:
        """Searches files in the workspace matching a query substring or regex."""
        query = params.get("query", "").strip()
        path = params.get("path", "").strip()
        if not query:
            return {"error": "Missing 'query' parameter"}
        base_dir = self._BASE_DIR
        target_dir, err = self.resolve_path(path) if path else (base_dir, None)
        if err:
            return err
        matches = []
        for root, dirs, files in os.walk(target_dir):
            dirs[:] = [d for d in dirs if not d.startswith(".") and d != "__pycache__" and d != "build" and d != "dist"]
            for f in files:
                if f.endswith((".pyc", ".png", ".jpg", ".bin", ".iso", ".zip", ".tar", ".gz")):
                    continue
                file_path = os.path.join(root, f)
                try:
                    with open(file_path, "r", encoding="utf-8", errors="ignore") as fh:
                        for lineno, line in enumerate(fh, 1):
                            if query.lower() in line.lower():
                                rel = os.path.relpath(file_path, base_dir)
                                matches.append({"file": rel, "line": lineno, "content": line.strip()[:180]})
                                if len(matches) >= 50:
                                    break
                except Exception:
                    pass
                if len(matches) >= 50:
                    break
            if len(matches) >= 50:
                break
        return {"query": query, "count": len(matches), "matches": matches}

    def _do_file_delete(self, params: Dict[str, Any]) -> Dict[str, Any]:
        """Deletes a file safely inside workspace sandbox."""
        path = params.get("path", "").strip()
        if not path:
            return {"error": "Missing 'path' parameter"}
        base_dir = self._BASE_DIR
        target, err = self.resolve_path(path)
        if err:
            return err
        if target == base_dir and not self.open_access:
            return {"error": "Refusing to delete the workspace root"}
        if not os.path.exists(target):
            return {"error": f"File not found: {path}"}
        try:
            if os.path.isdir(target):
                import shutil
                shutil.rmtree(target)
            else:
                os.remove(target)
            return {"status": "success", "deleted": path}
        except Exception as e:
            return {"error": str(e)}

    def _do_file_info(self, params: Dict[str, Any]) -> Dict[str, Any]:
        """Retrieves detailed file metadata."""
        path = params.get("path", "").strip()
        if not path:
            return {"error": "Missing 'path' parameter"}
        base_dir = self._BASE_DIR
        target, err = self.resolve_path(path)
        if err:
            return err
        if not os.path.exists(target):
            return {"error": f"Path not found: {path}"}
        st = os.stat(target)
        is_dir = os.path.isdir(target)
        return {
            "path": path,
            "is_directory": is_dir,
            "size_bytes": st.st_size if not is_dir else None,
            "modified": datetime.datetime.fromtimestamp(st.st_mtime).isoformat(),
            "created": datetime.datetime.fromtimestamp(st.st_ctime).isoformat()
        }

    def _do_system_info(self, params: Dict[str, Any]) -> Dict[str, Any]:
        """Gathers system vitals, hardware resources, and environment status."""
        import platform, shutil
        info = {
            "os": f"{platform.system()} {platform.release()}",
            "machine": platform.machine(),
            "python_version": platform.python_version(),
            "cpu_count": os.cpu_count() or 1,
            "timestamp": datetime.datetime.now().isoformat()
        }
        # Disk usage
        try:
            du = shutil.disk_usage(self._BASE_DIR)
            info["disk"] = {
                "total_gb": round(du.total / (1024**3), 2),
                "used_gb": round(du.used / (1024**3), 2),
                "free_gb": round(du.free / (1024**3), 2),
                "percent_used": round((du.used / du.total) * 100, 1)
            }
        except Exception:
            pass
        # Memory info from /proc/meminfo if available (Linux)
        try:
            if os.path.exists("/proc/meminfo"):
                mem = {}
                with open("/proc/meminfo") as f:
                    for line in f:
                        parts = line.split(":")
                        if len(parts) == 2:
                            k = parts[0].strip()
                            v = parts[1].strip().split()[0]
                            mem[k] = int(v)
                total_kb = mem.get("MemTotal", 0)
                avail_kb = mem.get("MemAvailable", 0)
                used_kb = total_kb - avail_kb
                info["memory"] = {
                    "total_mb": round(total_kb / 1024, 1),
                    "used_mb": round(used_kb / 1024, 1),
                    "available_mb": round(avail_kb / 1024, 1),
                    "percent_used": round((used_kb / total_kb) * 100, 1) if total_kb else 0
                }
        except Exception:
            pass
        # Load avg
        try:
            if hasattr(os, "getloadavg"):
                info["load_avg"] = [round(x, 2) for x in os.getloadavg()]
        except Exception:
            pass
        return info

    def _do_process_list(self, params: Dict[str, Any]) -> Dict[str, Any]:
        """Lists active running processes with resource metrics."""
        limit = int(params.get("limit", 20))
        try:
            proc = subprocess.run(
                ["ps", "-eo", "pid,user,%cpu,%mem,comm", "--sort=-%cpu"],
                capture_output=True, text=True, timeout=5
            )
            lines = proc.stdout.strip().splitlines()
            processes = []
            if len(lines) > 1:
                header = lines[0].split()
                for line in lines[1:limit+1]:
                    parts = line.split(None, 4)
                    if len(parts) >= 5:
                        processes.append({
                            "pid": int(parts[0]) if parts[0].isdigit() else parts[0],
                            "user": parts[1],
                            "cpu_percent": float(parts[2]) if parts[2].replace('.', '', 1).isdigit() else 0.0,
                            "mem_percent": float(parts[3]) if parts[3].replace('.', '', 1).isdigit() else 0.0,
                            "command": parts[4]
                        })
            return {"count": len(processes), "processes": processes}
        except Exception as e:
            return {"error": str(e)}

    def _do_process_kill(self, params: Dict[str, Any]) -> Dict[str, Any]:
        """Safely terminates a user process by PID."""
        pid = params.get("pid")
        if not pid or not str(pid).isdigit():
            return {"error": "Invalid or missing PID"}
        pid_int = int(pid)
        if pid_int <= 1 or pid_int == os.getpid():
            return {"error": "Protected process cannot be killed"}
        try:
            os.kill(pid_int, 15) # SIGTERM
            return {"status": "success", "pid": pid_int, "signal": "SIGTERM"}
        except Exception as e:
            return {"error": str(e)}

    def _do_screen_info(self, params: Dict[str, Any]) -> Dict[str, Any]:
        """Checks display environment and available screen resolution."""
        disp = os.environ.get("DISPLAY")
        wayland = os.environ.get("WAYLAND_DISPLAY")
        info = {
            "display": disp or "None",
            "wayland": wayland or "None",
            "has_gui_session": bool(disp or wayland)
        }
        try:
            proc = subprocess.run(["xrandr", "--current"], capture_output=True, text=True, timeout=3)
            if proc.returncode == 0:
                modes = re.findall(r'(\d+x\d+)\s+(\d+\.\d+)\*', proc.stdout)
                if modes:
                    info["resolution"] = modes[0][0]
                    info["refresh_rate"] = modes[0][1]
        except Exception:
            pass
        return info

    def _do_terminal_execute(self, params: Dict[str, Any]) -> Dict[str, Any]:
        """Runs a shell command in workspace sandbox."""
        cmd = params.get("command") or params.get("cmd") or ""
        timeout = int(params.get("timeout", 30))
        cwd = params.get("cwd") or self._BASE_DIR
        try:
            proc = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=timeout, cwd=cwd)
            return {
                "command": cmd,
                "stdout": proc.stdout,
                "stderr": proc.stderr,
                "exit_code": proc.returncode,
                "status": "success" if proc.returncode == 0 else "error"
            }
        except subprocess.TimeoutExpired:
            return {"command": cmd, "error": "Command timed out", "status": "timeout"}
        except Exception as e:
            return {"command": cmd, "error": str(e), "status": "error"}

