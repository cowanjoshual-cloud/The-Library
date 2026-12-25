from typing import Any, Dict, List

import re


from library_runtime.memory import LibraryEntry

# Trailing conversational filler that is not part of a shell command.
_CMD_FILLER = [
    r'\s+in\s+the\s+terminal', r'\s+in\s+a\s+terminal', r'\s+in\s+terminal',
    r'\s+in\s+the\s+shell', r'\s+in\s+shell', r'\s+in\s+the\s+workspace',
    r'\s+in\s+the\s+project', r'\s+in\s+my\s+home', r'\s+in\s+home',
    r'\s+and\s+then\s+tell\s+me[^.]*', r'\s+and\s+tell\s+me[^.]*',
    r'\s+then\s+tell\s+me[^.]*', r'\s+and\s+give\s+me\s+the\s+result',
    r'\s+let\s+me\s+know', r'\s+for\s+me', r'\s+please',
]


def _extract_terminal_cmd(prompt):
    """Pull the actual shell command out of a request like
    'run ls in the terminal' -> 'ls', dropping trailing filler."""
    import re
    p = prompt.strip()
    m = re.search(r'\b(?:run|execute|exec|bash)\s+(.+)$', p, re.I)
    cmd = m.group(1) if m else p
    # Iteratively strip trailing filler phrases (they may stack).
    changed = True
    while changed:
        changed = False
        for pat in _CMD_FILLER:
            new = re.sub(pat, '', cmd, flags=re.I)
            if new != cmd:
                cmd, changed = new, True
    cmd = cmd.strip().strip('"\'').strip()
    return cmd if cmd else p


class RoutingRules:
    @staticmethod
    def _has_kw(p_lower: str, keywords: List[str]) -> bool:
        """Whole-word/phrase keyword matcher to avoid substring false positives (e.g. 'compute' in 'computer')."""
        for w in keywords:
            kw = (w or "").strip().lower()
            if not kw:
                continue
            if re.search(rf'(?<!\w){re.escape(kw)}(?!\w)', p_lower):
                return True
        return False

    def _deterministic_reflection(self, entry: LibraryEntry) -> Dict[str, Any]:
        """Provides reliable state machine reflection if local LLM is temporarily saturated."""
        p_lower = entry.user_prompt.lower()
        has_opt = any(s.panel_id == "prompt_optimizer" for s in entry.steps)
        has_search = any(s.panel_id == "search_panel" for s in entry.steps)
        has_code = any(s.panel_id == "code_runner" for s in entry.steps)
        has_file = any(s.panel_id == "file_manager" for s in entry.steps)
        has_reader = any(s.panel_id == "web_reader" for s in entry.steps)
        has_selfmod = any(s.panel_id == "self_modifier" for s in entry.steps)

        # -2. Explicit panel targeting (e.g. "Use the <panel_id> panel: ..." or dynamic/hotloaded panels)
        for p_dict in self.registry.list_panels():
            pid = p_dict["id"]
            if pid in ("prompt_optimizer", "AutonomousRouter"):
                continue
            pid_pat = re.escape(pid).replace(r"\_", r"[\s_-]?")
            if re.search(rf'\b(?:use|with|via|ask|run|call)\s+(?:the\s+)?{pid_pat}(?:\s+panel)?\b', p_lower):
                has_target = any(s.panel_id == pid for s in entry.steps)
                if not has_target:
                    cleaned_inp = re.sub(
                        rf'^.*?\b{pid_pat}(?:\s+panel)?\s*[:,-]?\s*', '', entry.user_prompt, count=1, flags=re.I
                    ).strip() or entry.user_prompt
                    return {
                        "reflection": f"User explicitly targeted '{pid}' panel. Routing directly to `{pid}`.",
                        "is_complete": False,
                        "next_panel": pid,
                        "action": "execute",
                        "input_payload": {"input": cleaned_inp, "query": cleaned_inp, "prompt": cleaned_inp}
                    }
                else:
                    t_step = next((s for s in reversed(entry.steps) if s.panel_id == pid), None)
                    return {
                        "reflection": f"Targeted panel `{pid}` completed execution. Formulating response.",
                        "is_complete": True,
                        "synthesis": self._format_step_output(t_step)
                    }

        # Conversational / meta questions about the system itself
        if any(w in p_lower for w in ["what are you running", "what model", "what stack", "who are you", "what is your name", "are you there"]):
            if not has_opt:
                return {"reflection": "System identity question. Answering directly.", "is_complete": True, "synthesis": "I am The Library, running through Ollama with a panel-based routing system. How can I help you?"}
        # Conversational greetings / small talk: whole-word match so 'hi' never triggers inside 'which'/'this'
        greet_words = self.routing_rules.get("conversational", ["hello","hi","hey","how are you","thanks","thank you"])
        # 4+ letter greetings also match suffixes ('Greetings' counts), short
        # ones like 'hi' stay whole-word exact so 'high' never matches.
        def _greet_hit(word: str) -> bool:
            w = re.escape(word)
            pat = rf'\b{w}\b' if len(word) <= 3 else rf'\b{w}\w*\b'
            return re.search(pat, p_lower) is not None
        if any(_greet_hit(w) for w in greet_words) and ("? " not in entry.user_prompt) and len(entry.user_prompt.split()) <= 6:
            if not has_opt:
                return {
                    "reflection": "Simple conversational input. Answering directly without panel routing.",
                    "is_complete": True,
                    # Operator, 2026-12-24: polite offer of assistance, never
                    # "what do you need" — a greeting deserves courtesy first.
                    "synthesis": "Hello! I'm the Librarian of The Library. How may I assist you?"
                }

        # -1. Self-modification intent: rewriting/improving the Library itself.
        # First bounce goes deterministically to list_source (cheap orientation);
        # subsequent bounces defer to the router LLM, which sees the step summary
        # and can drive patch -> reload_module -> git_snapshot sequences.
        if self.registry.has_panel("self_modifier") and self._has_kw(
            p_lower, self.routing_rules.get("self_modification", ["yourself", "your own code", "self-modify"])
        ):
            if not has_selfmod:
                return {
                    "reflection": "Self-modification intent detected. Routing to Self-Modification Panel for source orientation (list_source).",
                    "is_complete": False,
                    "next_panel": "self_modifier",
                    "action": "list_source",
                    "input_payload": {"action": "list_source"}
                }
            return {
                "reflection": "Self-Modification Panel step complete. Deferring to router LLM to drive the next edit/reload/snapshot step.",
                "is_complete": False,
                "confident": False
            }

        # 0. Arithmetic expression detection (e.g. "what is 2+2", "2 * 3")
        expr_match = re.search(r'\d+\s*[+\-*/]\s*\d+', entry.user_prompt)
        if expr_match and not has_code:
            expr = expr_match.group(0)
            return {
                "reflection": "Detected arithmetic expression. Routing to Code Runner Panel.",
                "is_complete": False,
                "next_panel": "code_runner",
                "action": "code_execute",
                "input_payload": {"code": f"print({expr})"}
            }
        if has_code and expr_match:
            code_step = next((s for s in entry.steps if s.panel_id == "code_runner"), None)
            res_out = code_step.output_data.get("result", "") if code_step else ""
            return {
                "reflection": "Code Runner completed arithmetic. Formulating response.",
                "is_complete": True,
                "synthesis": f"Result: {res_out}"
            }

        # 0b. Computer Use / System Diagnostics intent
        if self.registry.has_panel("computer_use") and self._has_kw(
            p_lower, self.routing_rules.get("computer_use", ["cpu", "ram", "memory usage", "disk space", "system info", "running processes", "display resolution", "screen info"])
        ):
            has_cu = any(s.panel_id == "computer_use" for s in entry.steps)
            if not has_cu:
                cu_action = "process_list" if "process" in p_lower else ("screen_info" if ("screen" in p_lower or "display" in p_lower) else "system_info")
                return {
                    "reflection": f"Detected computer-use/system diagnostics request. Routing to Computer Use Panel ({cu_action}).",
                    "is_complete": False,
                    "next_panel": "computer_use",
                    "action": cu_action,
                    "input_payload": {"action": cu_action}
                }
            else:
                cu_step = next((s for s in entry.steps if s.panel_id == "computer_use"), None)
                return {
                    "reflection": "Computer Use Panel completed system inspection. Formulating response.",
                    "is_complete": True,
                    "synthesis": self._format_step_output(cu_step)
                }

        # 1. Code execution / math / computation intent
        if self._has_kw(p_lower, self.routing_rules.get("code", ["calculate","compute","run code","python code","fibonacci","math","eval","execute code"])):
            if not has_code:
                # Extract code or generate simple calculation
                code = entry.user_prompt
                if "fibonacci" in p_lower:
                    code = "def fib(n):\n    a, b = 0, 1\n    for _ in range(n):\n        yield a\n        a, b = b, a + b\nprint(list(fib(10)))"
                elif "compound interest" in p_lower:
                    code = "p, r, t = 10000, 0.07, 10\nfinal = p * ((1 + r) ** t)\nprint(f'Total: ${final:,.2f}')"
                return {
                    "reflection": "User inquiry requires computational execution or algorithm evaluation. Routing to Code Runner Panel.",
                    "is_complete": False,
                    "next_panel": "code_runner",
                    "action": "code_execute",
                    "input_payload": {"code": code}
                }
            else:
                code_step = next((s for s in entry.steps if s.panel_id == "code_runner"), None)
                res_out = code_step.output_data.get("result", "") if code_step else ""
                return {
                    "reflection": "Code Runner successfully completed execution. Formulating final response.",
                    "is_complete": True,
                    "synthesis": f"Result: {res_out}"
                }

        # 2. Workspace File System intent
        if self._has_kw(p_lower, self.routing_rules.get("file", ["list files","directory","read file","read todo","list sessions"])):
            if not has_file:
                target_path = "sessions" if "sessions" in p_lower else ("todo.json" if "todo" in p_lower else "")
                action = "read" if target_path.endswith(".json") else "list"
                return {
                    "reflection": f"User inquiry requires inspecting workspace files. Routing to File System Panel with action '{action}'.",
                    "is_complete": False,
                    "next_panel": "file_manager",
                    "action": action,
                    "input_payload": {"action": action, "path": target_path}
                }
            else:
                file_step = next((s for s in entry.steps if s.panel_id == "file_manager"), None)
                data = self._format_step_output(file_step)
                return {
                    "reflection": "File System Panel completed workspace query. Formulating response.",
                    "is_complete": True,
                    "synthesis": f"Workspace Filesystem Result:\n{data}"
                }

        # 3. Web Reader intent (URL provided)
        if "http://" in p_lower or "https://" in p_lower:
            url_match = re.search(r'https?://[^\s]+', entry.user_prompt)
            if url_match and not has_reader:
                url = url_match.group(0)
                return {
                    "reflection": f"Detected web URL '{url}' in prompt. Routing to Web Deep Reader Panel.",
                    "is_complete": False,
                    "next_panel": "web_reader",
                    "action": "web_fetch_page",
                    "input_payload": {"url": url}
                }
            elif has_reader:
                read_step = next((s for s in entry.steps if s.panel_id == "web_reader"), None)
                content = read_step.output_data.get("result", "") if read_step and isinstance(read_step.output_data, dict) else ""
                return {
                    "reflection": "Web Deep Reader retrieved page content. Formulating response.",
                    "is_complete": True,
                    "synthesis": f"Article Summary:\n{content[:1200]}"
                }

        # 4. Real-time Search intent
        needs_search = self._has_kw(p_lower, self.routing_rules.get("search", ["price","bitcoin","btc","weather","search","today","current","cost"]))
        if needs_search:
            if not has_opt:
                return {
                    "reflection": "User prompt contains conversational preamble. Routing first to Prompt Optimizer to isolate search intent.",
                    "is_complete": False,
                    "next_panel": "prompt_optimizer",
                    "action": "prompt_optimization",
                    "input_payload": {"prompt": entry.user_prompt, "target_panel": "search_panel"}
                }
            elif not has_search:
                opt_step = next((s for s in entry.steps if s.panel_id == "prompt_optimizer"), None)
                opt_q = entry.user_prompt
                if opt_step and isinstance(opt_step.output_data, dict):
                    opt_q = opt_step.output_data.get("optimized_query") or opt_q
                return {
                    "reflection": f"Prompt Optimizer produced distilled query '{opt_q}'. Routing to Search Panel.",
                    "is_complete": False,
                    "next_panel": "search_panel",
                    "action": "web_search",
                    "input_payload": {"query": opt_q}
                }
            else:
                search_step = next((s for s in entry.steps if s.panel_id == "search_panel"), None)
                ans = search_step.output_data.get("result", "") if search_step and isinstance(search_step.output_data, dict) else ""
                return {
                    "reflection": "Search panel completed data retrieval. Entry is complete.",
                    "is_complete": True,
                    "synthesis": ans
                }

        # 5. Terminal intent (explicit terminal/shell keywords or `run <cmd>` syntax)
        term_cmd_pat = r'\brun\s+(?:ls|pwd|cat|echo|grep|find|git|python|pip|df|du|free|top|uptime|whoami|uname|ps|curl|ollama|which|env|\./|/)'
        if re.search(term_cmd_pat, p_lower) or self._has_kw(p_lower, self.routing_rules.get("terminal", ["terminal","ollama","shell","command","ps"])):
            if not any(s.panel_id == "terminal" for s in entry.steps):
                return {
                    "reflection": "Detected terminal command request. Routing to Terminal Panel.",
                    "is_complete": False,
                    "next_panel": "terminal",
                    "action": "terminal_execute",
                    "input_payload": {"command": _extract_terminal_cmd(entry.user_prompt)}
                }
            else:
                t_step = next((s for s in entry.steps if s.panel_id == "terminal"), None)
                out = self._format_step_output(t_step)
                return {
                    "reflection": "Terminal panel completed. Formulating response.",
                    "is_complete": True,
                    "synthesis": f"Terminal output:\n{out}"
                }

        # 6. Check if a non-router worker panel (e.g. from LLM routing) already executed.
        # Soul is bookkeeping, not a worker: its state snapshot must never become
        # the final answer.
        worker_steps = [s for s in entry.steps if s.panel_id not in ("AutonomousRouter", "prompt_optimizer", "soul")]
        if worker_steps:
            last_worker = worker_steps[-1]
            return {
                "reflection": f"Panel '{last_worker.panel_id}' completed execution. Synthesizing final answer.",
                "is_complete": True,
                "synthesis": self._format_step_output(last_worker)
            }

        if not any(s.panel_id == "prompt_optimizer" for s in entry.steps):
            return {
                "reflection": "Routing through Prompt Optimizer as the first step of the pipeline.",
                "is_complete": False,
                "confident": False,
                "next_panel": "prompt_optimizer",
                "action": "prompt_optimization",
                "input_payload": {"prompt": entry.user_prompt, "target_panel": "search_panel"}
            }
        opt_step = next((s for s in entry.steps if s.panel_id == "prompt_optimizer"), None)
        opt_q = opt_step.output_data.get("optimized_query", entry.user_prompt) if opt_step and isinstance(opt_step.output_data, dict) else entry.user_prompt
        target = opt_step.output_data.get("target_panel", "search_panel") if opt_step and isinstance(opt_step.output_data, dict) else "search_panel"
        has_search = any(s.panel_id == "search_panel" for s in entry.steps)
        if target == "search_panel" and not has_search:
            return {
                "reflection": f"Prompt Optimizer produced distilled query '{opt_q}'. Routing to Search Panel.",
                "is_complete": False,
                "next_panel": "search_panel",
                "action": "web_search",
                "input_payload": {"query": opt_q}
            }
        # After search (or non-search target), synthesize from panel outputs & recalled memory
        if has_search:
            search_step = next((s for s in entry.steps if s.panel_id == "search_panel"), None)
            ans = self._format_step_output(search_step)
            if ans:
                return {"reflection": "Search completed. Formulating answer.", "is_complete": True, "synthesis": ans}
        fallback_ans = self._fallback_synthesis_from_memory(entry, opt_q)
        return {
            "reflection": "Prompt Optimizer completed. Synthesizing answer from recalled memory and context.",
            "is_complete": True,
            "synthesis": fallback_ans
        }
