"""Reusable circuit blocks (`modules:`) expanded into ordinary parts and nets.

    modules:
      pwr:
        use: usb-c-3v3-esd                  # built-in module or relative path (./blocks/psu.yaml)
        edge: left                          # optional: overrides the module's edge connector(s)
        nets: {3V3: 3V3, GND: GND, USB_DP: USB_DP, USB_DN: USB_DN}
      led:
        use: status-led
        params: {color: green, resistor: 1k}
        nets: {IN: 3V3, GND: GND}

Each instance allocates fresh, KiCad-valid designators (R1.., C1.., U1..), rewrites internal `near:`
hints and net pins, scopes unmapped internal nets so multiple instances never collide, and tags
parts with `block:` for clean schematic grouping.
"""

from __future__ import annotations

import copy
import difflib
import json
import re
from importlib import resources
from pathlib import Path
from typing import Any

import yaml

__all__ = ["expand_modules", "curated_modules", "get_module", "module_info", "KNOWN_MODULE_INSTANCE"]

KNOWN_MODULE_INSTANCE = {"use", "nets", "params", "edge", "side", "block", "near"}
KNOWN_MODULE_DEF = {"name", "description", "ports", "optional_ports", "params", "parts", "nets",
                    "modules", "currents", "voltages", "diff_pairs", "length_groups", "power_nets"}
_REF_SPLIT = re.compile(r"^([A-Za-z]+)([0-9]+)$")
_PLACEHOLDER_FULL = re.compile(r"^\{([A-Za-z0-9_]+)\}$")
_PLACEHOLDER_ANY = re.compile(r"\{([A-Za-z0-9_]+)\}")
_MAX_DEPTH = 8


def curated_modules() -> dict[str, dict]:
    """Load the bundled curated modules library (`data/modules.yaml`)."""
    raw = resources.files("pcbsmith.data").joinpath("modules.yaml").read_text(encoding="utf-8")
    doc = yaml.safe_load(raw) or {}
    mods = doc.get("modules", doc)
    return {str(k): v for k, v in mods.items() if isinstance(v, dict)}


def _load_file_module(path: Path) -> dict:
    text = path.read_text(encoding="utf-8")
    data = json.loads(text) if path.suffix.lower() == ".json" else yaml.safe_load(text)
    if not isinstance(data, dict):
        raise ValueError(f"{path}: module file must be a YAML/JSON mapping with parts and nets")
    return data


def get_module(ref: str, base_dir: Path | None = None) -> tuple[dict, Path | None, str]:
    """Resolve a module by built-in name or relative/absolute file path.
    Returns (definition_dict, module_dir, canonical_id)."""
    builtin = curated_modules()
    if ref in builtin:
        return copy.deepcopy(builtin[ref]), None, f"builtin:{ref}"
    p = Path(ref)
    if not p.is_absolute() and base_dir is not None:
        p = base_dir / p
    if p.is_file():
        resolved = p.resolve()
        return _load_file_module(resolved), resolved.parent, f"file:{resolved}"
    hint = difflib.get_close_matches(ref, list(builtin), n=3, cutoff=0.5)
    extra = f"; did you mean: {', '.join(hint)}" if hint else ""
    if any(ch in ref for ch in ("/", "\\")) or ref.endswith((".yaml", ".yml", ".json")):
        raise FileNotFoundError(f"module file {ref!r} not found (looked at {p}){extra}")
    raise KeyError(f"unknown module {ref!r}{extra} -- run `pcbsmith modules list` to see built-in modules")


def module_info(ref: str, base_dir: Path | None = None) -> dict:
    """Structured summary + copy-paste usage snippet for CLI and MCP."""
    defn, mod_dir, _ = get_module(ref, base_dir=base_dir)
    ports = [str(x) for x in (defn.get("ports") or [])]
    opt_ports = [str(x) for x in (defn.get("optional_ports") or [])]
    params = dict(defn.get("params") or {})
    parts = defn.get("parts") or {}
    nets_snippet = ", ".join(f"{p}: {p}" for p in ports)
    lines = ["modules:", f"  {re.sub(r'[^A-Za-z0-9_]+', '_', Path(ref).stem).strip('_') or 'mod'}:",
             f"    use: {ref}"]
    if params:
        pstr = ", ".join(f"{k}: {v}" for k, v in params.items())
        lines.append(f"    params: {{{pstr}}}")
    lines.append(f"    nets: {{{nets_snippet}}}")
    return {
        "module": ref,
        "source": "file" if mod_dir is not None else "curated",
        "description": str(defn.get("description") or ""),
        "ports": ports,
        "optional_ports": opt_ports,
        "params": params,
        "parts": {str(k): v for k, v in parts.items()} if isinstance(parts, dict) else {},
        "usage": "\n".join(lines),
    }


def _substitute(obj: Any, params: dict[str, Any], where: str, errors: list[str]) -> Any:
    if isinstance(obj, dict):
        return {k: _substitute(v, params, f"{where}.{k}", errors) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_substitute(v, params, where, errors) for v in obj]
    if isinstance(obj, str):
        m = _PLACEHOLDER_FULL.match(obj)
        if m:
            key = m.group(1)
            if key not in params:
                errors.append(f"{where}: missing module param {key!r}")
                return obj
            return params[key]
        if "{" in obj:
            def _rep(match: re.Match[str]) -> str:
                key = match.group(1)
                if key not in params:
                    errors.append(f"{where}: missing module param {key!r}")
                    return match.group(0)
                return str(params[key])
            return _PLACEHOLDER_ANY.sub(_rep, obj)
    return obj


def _alloc_ref(orig: str, used: set[str]) -> str:
    m = _REF_SPLIT.match(orig)
    if not m:
        return orig
    prefix, num_s = m.group(1), m.group(2)
    if orig not in used:
        used.add(orig)
        return orig
    n = int(num_s)
    while f"{prefix}{n}" in used:
        n += 1
    ref = f"{prefix}{n}"
    used.add(ref)
    return ref


def _rewrite_pin_token(tok: str, ref_map: dict[str, str]) -> str:
    s = str(tok).strip()
    if "." not in s:
        return s
    ref, pin = s.split(".", 1)
    ref = ref.strip()
    return f"{ref_map.get(ref, ref)}.{pin.strip()}"


def _rewrite_near(near: Any, ref_map: dict[str, str]) -> Any:
    if not isinstance(near, str):
        return near
    s = near.strip()
    if "." in s:
        ref, pin = s.split(".", 1)
        return f"{ref_map.get(ref.strip(), ref.strip())}.{pin.strip()}"
    return ref_map.get(s, s)


def _normalize_nets(raw_nets: Any) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    if not isinstance(raw_nets, dict):
        return out
    for k, v in raw_nets.items():
        if isinstance(v, str):
            out[str(k)] = [m for m in re.split(r"[\s,]+", v) if m]
        elif isinstance(v, (list, tuple)):
            out[str(k)] = [str(x) for x in v]
    return out


def _scope_net(net: str, inst_tag: str, existing: set[str]) -> str:
    # Keep power-net prefixes like VBUS_pwr / VIN_pwr so POWER_NET_RE still recognises them.
    cand = f"{net}_{inst_tag}"
    i = 2
    while cand in existing:
        cand = f"{net}_{inst_tag}{i}"
        i += 1
    return cand


def expand_modules(data: dict, base_dir: Path | None = None,
                   _stack: tuple[str, ...] = ()) -> tuple[dict, list[str], list[str]]:
    """Expand top-level `modules:` into ordinary `parts:`, `nets:`, `currents:`, `voltages:`,
    `diff_pairs:` and `length_groups:`."""
    raw = data.get("modules")
    if raw is None:
        return data, [], []
    errors: list[str] = []
    warnings: list[str] = []
    if not isinstance(raw, dict):
        return data, ["modules: a mapping of instance name -> {use: <module>, nets: {PORT: NET}}"], []
    if len(_stack) >= _MAX_DEPTH:
        return data, [f"modules: nested more than {_MAX_DEPTH} levels deep"], []

    parts: dict[str, Any] = copy.deepcopy(data.get("parts") or {})
    nets: dict[str, list[str]] = _normalize_nets(data.get("nets") or {})
    used_refs = set(parts.keys())
    currents: dict[str, Any] = dict(data.get("currents") or {}) if isinstance(data.get("currents"), dict) else {}
    voltages: dict[str, Any] = dict(data.get("voltages") or {}) if isinstance(data.get("voltages"), dict) else {}
    power_nets: list[str] = list(data.get("power_nets") or []) if isinstance(data.get("power_nets"), list) else []
    diff_pairs = copy.deepcopy(data.get("diff_pairs"))
    length_groups: dict[str, Any] = (copy.deepcopy(data.get("length_groups"))
                                     if isinstance(data.get("length_groups"), dict) else {})

    for inst_name, inst in raw.items():
        inst_name = str(inst_name)
        where = f"modules.{inst_name}"
        if not isinstance(inst, dict) or not inst.get("use"):
            errors.append(f"{where}: expected a mapping like {{use: usb-c-3v3, nets: {{3V3: 3V3, GND: GND}}}}")
            continue
        for k in inst:
            if k not in KNOWN_MODULE_INSTANCE:
                warnings.append(f"{where}.{k}: unknown key ignored")
        use = str(inst["use"])
        try:
            defn, mod_dir, mod_id = get_module(use, base_dir=base_dir)
        except (KeyError, FileNotFoundError, ValueError) as e:
            errors.append(f"{where}: {e}")
            continue
        if mod_id in _stack:
            errors.append(f"{where}: cyclic module include ({use!r} already on the include stack)")
            continue
        for k in defn:
            if k not in KNOWN_MODULE_DEF:
                warnings.append(f"{where} ({use}): unknown module key {k!r} ignored")

        # Substitute parameters before expanding nested modules or parts.
        default_params = defn.get("params") if isinstance(defn.get("params"), dict) else {}
        inst_params = inst.get("params") or {}
        if not isinstance(inst_params, dict):
            errors.append(f"{where}.params: expected a mapping of param -> value")
            inst_params = {}
        merged_params = {**default_params, **inst_params}
        defn = _substitute(defn, merged_params, where, errors)

        # Recursively expand any nested modules inside this module definition.
        if defn.get("modules") is not None:
            defn, ne, nw = expand_modules(defn, base_dir=mod_dir or base_dir, _stack=_stack + (mod_id,))
            errors.extend(f"{where} -> {e}" for e in ne)
            warnings.extend(f"{where} -> {w}" for w in nw)

        mod_parts = defn.get("parts") or {}
        if not isinstance(mod_parts, dict) or not mod_parts:
            errors.append(f"{where} ({use}): module defines no parts")
            continue
        mod_nets = _normalize_nets(defn.get("nets") or {})

        req_ports = [str(p) for p in (defn.get("ports") or [])]
        opt_ports = [str(p) for p in (defn.get("optional_ports") or [])]
        all_ports = set(req_ports) | set(opt_ports)

        inst_nets = inst.get("nets") or {}
        if not isinstance(inst_nets, dict):
            errors.append(f"{where}.nets: expected a mapping of module port -> board net, e.g. {{3V3: 3V3, GND: GND}}")
            inst_nets = {}
        net_map: dict[str, str] = {}
        for port, target in inst_nets.items():
            port = str(port)
            if all_ports and port not in all_ports:
                avail = ", ".join(req_ports) + (f"; optional: {', '.join(opt_ports)}" if opt_ports else "")
                errors.append(f"{where}.nets: unknown port {port!r} for module {use!r} (ports: {avail})")
                continue
            if target is not None and str(target).strip():
                net_map[port] = str(target).strip()
        for port in req_ports:
            if port not in net_map:
                opt_txt = f"; optional: {', '.join(opt_ports)}" if opt_ports else ""
                errors.append(f"{where}.nets: missing required port {port!r} for module {use!r} "
                              f"(ports: {', '.join(req_ports)}{opt_txt})")

        # Allocate non-colliding, REF_RE-valid designators.
        ref_map: dict[str, str] = {}
        for orig_ref in mod_parts:
            orig_ref = str(orig_ref)
            ref_map[orig_ref] = _alloc_ref(orig_ref, used_refs)

        inst_edge = inst.get("edge")
        inst_side = inst.get("side")
        inst_block = str(inst.get("block") or inst_name)
        inst_near = inst.get("near")

        edge_targets = [str(r) for r, e in mod_parts.items() if isinstance(e, dict) and e.get("edge")]
        if inst_edge and not edge_targets and len(mod_parts) == 1:
            edge_targets = [str(next(iter(mod_parts)))]

        for orig_ref, entry in mod_parts.items():
            orig_ref = str(orig_ref)
            if not isinstance(entry, dict):
                errors.append(f"{where} ({use}): parts.{orig_ref} must be a mapping")
                continue
            new_ref = ref_map[orig_ref]
            new_entry = copy.deepcopy(entry)
            if "near" in new_entry:
                new_entry["near"] = _rewrite_near(new_entry["near"], ref_map)
            elif inst_near and not new_entry.get("edge") and not new_entry.get("at"):
                new_entry["near"] = inst_near
            if inst_edge and orig_ref in edge_targets:
                new_entry["edge"] = inst_edge
            if inst_side and "side" not in new_entry:
                new_entry["side"] = inst_side
            new_entry.setdefault("block", inst_block)
            parts[new_ref] = new_entry

        inst_tag = re.sub(r"[^A-Za-z0-9]+", "_", inst_name).strip("_") or "mod"
        full_net_map: dict[str, str] = {}
        existing_nets = set(nets.keys()) | set(net_map.values())
        for mnet, pins in mod_nets.items():
            rewritten = [_rewrite_pin_token(tok, ref_map) for tok in pins]
            if mnet in net_map:
                target = net_map[mnet]
                full_net_map[mnet] = target
                dest = nets.setdefault(target, [])
                for tok in rewritten:
                    if tok not in dest:
                        dest.append(tok)
            else:
                # Unmapped optional port with only a single pin (e.g. unused USB_DP on a power-only USB-C):
                # skip creating a dangling 1-pin net so ERC stays clean.
                if mnet in opt_ports and len(rewritten) < 2:
                    continue
                scoped = _scope_net(mnet, inst_tag, existing_nets)
                existing_nets.add(scoped)
                full_net_map[mnet] = scoped
                nets[scoped] = rewritten

        # Propagate currents, voltages, power_nets, diff_pairs, length_groups from the module.
        if isinstance(defn.get("currents"), dict):
            for k, v in defn["currents"].items():
                mapped = full_net_map.get(str(k))
                if mapped and mapped not in currents:
                    currents[mapped] = v
        if isinstance(defn.get("voltages"), dict):
            for k, v in defn["voltages"].items():
                mapped = full_net_map.get(str(k))
                if mapped and mapped not in voltages:
                    voltages[mapped] = v
        if isinstance(defn.get("power_nets"), list):
            for k in defn["power_nets"]:
                mapped = full_net_map.get(str(k))
                if mapped and mapped not in power_nets:
                    power_nets.append(mapped)
        if isinstance(defn.get("diff_pairs"), dict):
            if diff_pairs is None:
                diff_pairs = {}
            if isinstance(diff_pairs, dict):
                for dp_name, dp_cfg in defn["diff_pairs"].items():
                    if isinstance(dp_cfg, dict) and isinstance(dp_cfg.get("nets"), list):
                        mapped_nets = [full_net_map.get(str(n), str(n)) for n in dp_cfg["nets"]]
                        key = str(dp_name) if str(dp_name) not in diff_pairs else f"{dp_name}_{inst_tag}"
                        diff_pairs[key] = {**dp_cfg, "nets": mapped_nets}
        if isinstance(defn.get("length_groups"), dict):
            for lg_name, lg_cfg in defn["length_groups"].items():
                if isinstance(lg_cfg, dict) and isinstance(lg_cfg.get("nets"), list):
                    mapped_nets = [full_net_map.get(str(n), str(n)) for n in lg_cfg["nets"]]
                    key = str(lg_name) if str(lg_name) not in length_groups else f"{lg_name}_{inst_tag}"
                    length_groups[key] = {**lg_cfg, "nets": mapped_nets}

    out = {k: v for k, v in data.items() if k != "modules"}
    out["parts"] = parts
    out["nets"] = nets
    if currents:
        out["currents"] = currents
    if voltages:
        out["voltages"] = voltages
    if power_nets:
        out["power_nets"] = power_nets
    if diff_pairs is not None:
        out["diff_pairs"] = diff_pairs
    if length_groups:
        out["length_groups"] = length_groups
    return out, errors, warnings
