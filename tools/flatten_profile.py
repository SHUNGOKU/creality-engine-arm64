#!/usr/bin/env python3
"""Resolve a Creality/Orca profile's "inherits" chain into one flat JSON.

Usage: flatten_profile.py <vendor_dir> <kind: machine|process|filament> <profile name> <out.json>
"""
import json, sys, pathlib

def index(vendor_dir: pathlib.Path):
    idx = {}
    for kind in ("machine", "process", "filament"):
        for p in (vendor_dir / kind).rglob("*.json"):
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                continue
            name = data.get("name") or p.stem
            idx[(kind, name)] = data
    return idx

def resolve(idx, kind, name, seen=None):
    seen = seen or set()
    if (kind, name) in seen:
        raise SystemExit(f"inheritance loop at {name}")
    seen.add((kind, name))
    data = idx.get((kind, name))
    if data is None:
        raise SystemExit(f"profile not found: {kind}/{name}")
    parent = data.get("inherits", "")
    merged = resolve(idx, kind, parent, seen) if parent else {}
    merged.update(data)
    return merged

def main():
    vendor_dir, kind, name, out = sys.argv[1:5]
    idx = index(pathlib.Path(vendor_dir))
    flat = resolve(idx, kind, name)
    flat["inherits"] = ""
    flat["from"] = "User"
    flat["name"] = name
    flat.pop("instantiation", None)
    pathlib.Path(out).write_text(json.dumps(flat, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"{kind}: {name} -> {out} ({len(flat)} keys)")

if __name__ == "__main__":
    main()
