from typing import Any, Dict, Optional
import os

import re

from gateway import ToolGateway


from .panel_base import BasePanel

class RecordsPanel(BasePanel):
    """
    Records Panel:
    The house of all portfolios, folios, and documents.
    Tracks every pass, reflection, decision, and step that happens in The Library.
    Allows inspecting the full execution flow and viewing the raw human-readable markdown folios.
    """
    def __init__(self, memory, gateway: ToolGateway):
        super().__init__(
            panel_id="records",
            name="Records & Decision Flow Panel",
            description="Houses all documents and folios; provides 100% auditable inspection of every pass, decision, and output in the library.",
            capabilities=["records_index", "portfolio_list", "raw_log_read", "flow_inspect", "timeline_view"]
        )
        self.memory = memory
        self.gateway = gateway

    def execute(self, input_data: Dict[str, Any], context: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        BASE = os.path.dirname(os.path.abspath(self.memory.storage_dir))
        ENTRIES = os.path.join(self.memory.storage_dir, "entries")
        action = input_data.get("action", "list")

        if action == "list":
            try:
                files = sorted((f for f in os.listdir(ENTRIES) if f.endswith(".md")), reverse=True)
                folios = [f.replace(".md", "") for f in files]
                records_meta = []
                for fname in files[:50]:
                    fpath = os.path.join(ENTRIES, fname)
                    fid = fname.replace(".md", "")
                    title = fid
                    steps_count = 0
                    ts = ""
                    try:
                        with open(fpath, "r", encoding="utf-8", errors="ignore") as fh:
                            body = fh.read()
                            tm = re.search(r'^#\s+(?:Library\s+)?Folio:\s*(.+)$', body, re.M)
                            if tm:
                                title = tm.group(1).strip()
                            sm = re.findall(r'^#{2,3}\s+Step\s+\d+:', body, re.M)
                            steps_count = len(sm)
                            tsm = re.search(r'\|\s*\*\*Created At\*\*\s*\|\s*([^|\n]+)\|', body)
                            if tsm:
                                ts = tsm.group(1).strip()
                            else:
                                tsm2 = re.search(r'\*\*Timestamp:\*\*\s*`?([^`\n]+)`?', body)
                                if tsm2:
                                    ts = tsm2.group(1).strip()
                    except Exception:
                        pass
                    records_meta.append({
                        "id": fid,
                        "title": title,
                        "timestamp": ts,
                        "steps_count": steps_count
                    })
            except Exception as e:
                folios = []
                records_meta = []
                err = str(e)
            else:
                err = None
            functioning = f"Records Panel indexed {len(folios)} episodic folios across the library."
            return {
                "origin": "records",
                "status": "success",
                "data": {
                    "folios": folios,
                    "records": records_meta,
                    "count": len(folios),
                    "result": f"Indexed {len(folios)} folios in library/entries/.",
                    "error": err
                },
                "functioning": functioning
            }

        if action == "read":
            fid = input_data.get("folio_id") or input_data.get("id") or ""
            try:
                fname = fid if fid.endswith(".md") else fid + ".md"
                path = os.path.join(ENTRIES, fname)
                with open(path, "r", encoding="utf-8") as f:
                    content = f.read()

                # Parse steps for flow visualizer (supports both `### Step N: `panel` Action: `act`` and `## Step N:`)
                steps = []
                step_blocks = re.split(r'(?=^#{2,3}\s+Step\s+\d+:)', content, flags=re.M)
                for blk in step_blocks[1:]:
                    lines = blk.strip().splitlines()
                    header = lines[0] if lines else ""
                    step_m = re.search(
                        r'#{2,3}\s+Step\s+(\d+):\s*`([^`]+)`(?:\s*(?:Action:|->)\s*`?([^`\n]+)`?)?',
                        header
                    )
                    s_idx = int(step_m.group(1)) if step_m else len(steps) + 1
                    s_panel = step_m.group(2) if step_m else "unknown"
                    s_action = (step_m.group(3) or "").strip() if step_m else ""

                    ts_m = re.search(r'\*\*Timestamp:\*\*\s*`?([^`\n]+)`?', blk)
                    s_ts = ts_m.group(1).strip() if ts_m else ""

                    fn_match = re.search(r'\*\*How It Functioned:\*\*\s*\n?(.*?)(?=\n-\s+\*\*|\n\n|\Z)', blk, re.S)
                    fn_raw = fn_match.group(1).strip() if fn_match else ""
                    fn_text = "\n".join(re.sub(r'^>\s?', '', ln) for ln in fn_raw.splitlines()).strip()

                    in_m = re.search(r'\*\*Input Provided to Panel:\*\*\s*```json\s*(.*?)\s*```', blk, re.S)
                    out_m = re.search(r'\*\*Output Returned by Panel:\*\*\s*```json\s*(.*?)\s*```', blk, re.S)
                    in_data = in_m.group(1).strip() if in_m else ""
                    out_data = out_m.group(1).strip() if out_m else ""

                    steps.append({
                        "index": s_idx,
                        "panel": s_panel,
                        "action": s_action,
                        "timestamp": s_ts,
                        "functioning": fn_text,
                        "input": in_data,
                        "output": out_data
                    })

                err = None
            except Exception as e:
                content = None
                steps = []
                err = str(e)

            return {
                "origin": "records",
                "status": "success" if content is not None else "error",
                "data": {
                    "folio_id": fid,
                    "content": content,
                    "steps": steps,
                    "steps_count": len(steps),
                    "result": content[:1500] if content else (err or "Not found"),
                    "error": err
                },
                "functioning": f"Records Panel parsed complete decision and step flow ({len(steps)} passes) for folio '{fid}'."
            }

        if action in ["flow", "timeline"]:
            import activity
            recent_ev = []
            for p_id in activity.panel_ids():
                recent_ev.extend(activity.recent(p_id, limit=10))
            recent_ev.sort(key=lambda x: x.get("ts", ""), reverse=True)
            return {
                "origin": "records",
                "status": "success",
                "data": {
                    "timeline": recent_ev[:50],
                    "state": activity.get_state()
                },
                "functioning": f"Records Panel compiled live timeline across {len(recent_ev)} recent events."
            }

        return {"origin": "records", "status": "error", "data": {"error": "unknown action"}, "functioning": "Records Panel unknown action."}
