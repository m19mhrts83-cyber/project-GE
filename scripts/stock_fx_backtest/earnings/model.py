"""Private universe and strict provenance validation shared by all boundaries."""
from __future__ import annotations

import hashlib
import json
import math
import unicodedata
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path


def now():
    return datetime.now(timezone.utc).isoformat()


def stamp(value):
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        raise ValueError("Timezone required")
    return dt.astimezone(timezone.utc).isoformat()


def digest(value):
    raw = value if isinstance(value, bytes) else json.dumps(value, sort_keys=True, ensure_ascii=False).encode()
    return hashlib.sha256(raw).hexdigest()


def decimal(value):
    if isinstance(value, bool):
        raise ValueError("Boolean is not a number")
    try:
        number = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError("Invalid decimal") from exc
    if not number.is_finite():
        raise ValueError("Nonfinite number")
    return str(number)


def normalize(value):
    return "".join(c for c in unicodedata.normalize("NFKC", str(value)).casefold() if c.isalnum())


class Universe:
    """Unknown identities fail closed. Aliases/history/successors resolve to one ID.

    The manifest is private: it includes owner decisions, not just public symbols.
    Never infer merger successors; add their stable identifiers after verification.
    """

    def __init__(self, manifest):
        self.manifest = manifest
        self.version = manifest["version"]
        self.hash = digest(manifest)
        self.companies, self.aliases = {}, {}
        for c in manifest["companies"]:
            cid = c["company_id"]
            if cid in self.companies or c["role"] not in ("observe", "benchmark", "exclude"):
                raise ValueError("Duplicate ID or invalid role")
            if c["market"] not in ("JP", "US") or c["company_type"] not in ("一般", "金融", "受注型", "赤字成長"):
                raise ValueError("Invalid company type/market")
            if c["owner_clearance"] not in ("cleared", "pending"):
                raise ValueError("Missing clearance")
            self.companies[cid] = c
            identifiers = c.get("identifiers", [])
            values = [cid, c["symbol"], c["name"], *c.get("aliases", [])]
            values += [i["value"] for i in identifiers]
            for v in values:
                key = normalize(v)
                if not key or (key in self.aliases and self.aliases[key] != cid):
                    raise ValueError("Ambiguous identity")
                self.aliases[key] = cid

    @classmethod
    def load(cls, path):
        return cls(json.loads(Path(path).expanduser().read_text()))

    def resolve(self, identity, *, trading=False):
        cid = self.aliases.get(normalize(identity))
        if cid is None:
            raise ValueError("Unknown company identity")
        c = self.companies[cid]
        if c["role"] == "exclude":
            raise ValueError("Excluded company")
        if trading and (c["role"] != "observe" or c["owner_clearance"] != "cleared"):
            raise ValueError("Company is not eligible for research trades")
        return c


def private_path(path):
    """Runtime artifacts may never be written anywhere in this checkout."""
    path = Path(path).expanduser().resolve()
    repo = Path(__file__).resolve().parents[3]
    if path == repo or repo in path.parents:
        raise ValueError("Use a private path outside the checkout")
    return path


def write_private(path, value):
    path = private_path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    path.parent.chmod(0o700)
    with path.open("w", encoding="utf-8") as f:
        f.write(value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, indent=2))
    path.chmod(0o600)
    return path


def finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
