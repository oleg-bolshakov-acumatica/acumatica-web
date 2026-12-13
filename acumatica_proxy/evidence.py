"""A bounded log of calls and observations, so an agent can cite what it saw."""
from collections import deque
from datetime import datetime, timezone

# Argument names that identify a target. Values entered into fields are not logged.
TARGETS = ("screen_id", "command", "scope", "tab_name", "mode", "refresh", "topic", "label", "role")


class Evidence:
    def __init__(self, limit=200):
        self.entries = deque(maxlen=limit)
        self.sequence = 0

    @staticmethod
    def name(reference):
        return reference.get("name") or reference.get("label") if isinstance(reference, dict) else None

    def record(self, tool, args, outcome):
        """Log one finished call. outcome is a result or error mapping."""
        self.sequence += 1
        entry = {"seq": self.sequence, "at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "tool": tool,
                 "tab_id": args.get("tab_id"), "state": outcome.get("state") or outcome.get("code") or "ok",
                 "outcome": outcome.get("outcome")}
        target = {name: args[name] for name in TARGETS if args.get(name) is not None}
        for ref in ("field_ref", "grid_ref"):
            if self.name(args.get(ref)):
                target[ref.removesuffix("_ref")] = self.name(args[ref])
        if outcome.get("screen_id") or (outcome.get("screen") or {}).get("screen_id"):
            entry["screen_id"] = outcome.get("screen_id") or outcome["screen"]["screen_id"]
        changed = [item["name"] or item["label"] for item in outcome.get("changed_fields", [])[:8]]
        if changed:
            target["changed"] = changed
        if outcome.get("validation") or outcome.get("errors"):
            target["errors"] = [item.get("message", "")[:120] for item in
                                (outcome.get("validation") or outcome.get("errors"))[:3]]
        if target:
            entry["target"] = target
        self.entries.append({key: value for key, value in entry.items() if value is not None})

    def read(self, tab_id=None, limit=30):
        entries = [entry for entry in self.entries if tab_id is None or entry.get("tab_id") == tab_id]
        return {"state": "evidence", "entries": entries[-limit:], "total": len(entries),
                "coverage": "calls_since_backend_start"}
