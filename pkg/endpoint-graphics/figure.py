import sys; sys.dont_write_bytecode = True
"""Endpoint Graphics command line."""
import argparse, contextlib, json, tempfile
from collections import Counter
from pathlib import Path

import _contract as c
import _plot_core as core
from _plot_core import require

ALIASES = {"source":"file data csv", "table":"relation", "kind":"mode type chart_type",
           "group":"hue split series", "x_label":"xlabel", "y_label":"ylabel", "title":"headline",
           "error":"whiskers err", "y_err":"yerr", "filter":"where", "xscale":"x_scale", "yscale":"y_scale"}

def keys(d):
    aliases = {a:k for k,v in ALIASES.items() for a in v.split()}
    return {aliases.get(k.lower(), k.lower()):v for k,v in d.items()
            if k.lower() not in ("notes","comment","description","subtitle")}

def normalize(s):
    for key, default in dict(kind="bar", error="none", orientation="vertical", gap_policy="break_missing",
                             xscale="linear", yscale="linear", fit="none").items():
        s[key] = str(s.get(key, default)).lower()
    s["source"] = s["source"].replace("\\","/").removeprefix("/input/")
    kind = s["kind"] = {"trend":"line"}.get(s["kind"], s["kind"])
    require(kind in "line scatter bar strip box violin ecdf hist stacked heatmap".split(), "Unsupported kind")
    if kind in ("hist", "ecdf"):
        s["y"] = s.get("y") or s.get("x")
        s.pop("x", None)
    elif kind=="bar" and not s.get("x") and s.get("group"):
        s["x"] = s.pop("group")
    else:
        require(s.get("x"), "Specify x")
    if not s.get("y_cols"):
        require(s.get("y"), "Specify a measurement column")
    measure = s.get("y") or " / ".join(s["y_cols"])
    for axis, fallback in (("x",s.get("x", measure)), ("y",{"hist":"Count","ecdf":"Cumulative probability"}.get(kind, measure))):
        key, unit = axis+"_label", s.get(axis+"_unit", s.get("unit") if axis=="y" else None)
        s[key] = str(s.get(key) or fallback)
        if unit and unit not in s[key]:
            s[key] += f" ({unit})"
    s["title"] = s.get("title") or f"{s['y_label']} by {s['x_label']}"
    mode = s["error"] = "y_err" if s.get("y_err") else {"se":"sem"}.get(s["error"], s["error"])
    require(mode in core.ERRORS and (mode!="y_err" or s.get("y_err")), "Invalid error mode")
    require(mode=="none" or kind in ("bar","line"), "Use errors on means (bar or line)")
    require(s["orientation"]=="vertical" or (kind=="bar" and s["orientation"]=="horizontal"), "Horizontal bars only")
    require(s["fit"]=="none" or (s["fit"]=="ols" and kind=="scatter"), "OLS requires scatter")
    require(s["gap_policy"] in ("break_missing","break_shared_x","connect"), "Invalid gap policy")
    require({s["xscale"],s["yscale"]} <= {"linear","log"}, "Invalid scale")
    require(s["yscale"]!="log" or kind not in ("bar","hist","stacked","ecdf","heatmap"), "Zero baseline required")
    return s

def recipes(plan):
    base = keys(plan)
    items = base.pop("figures", [{}])
    require(items, "Empty figures")
    for i, item in enumerate(items):
        f = {**base, **keys(item)}
        name = f.get("name") or f.get("id") or ("figure" if len(items)==1 else f"figure{i+1}")
        dpi = f.pop("dpi", 320)
        require(type(dpi) is int and 300<=dpi<=600, "Use 300 to 600 dpi")
        if "panels" in f:
            require(2<=len(f["panels"])<=4, "Use two to four panels")
        parts = f.pop("panels", [{}])
        yield str(name), dpi, [normalize({**f, **keys(p)}) for p in parts]

def inspect(root, work, inputs, raw):
    lines, candidates = ["# Endpoint Graphics intake", "## Files and dictionaries"], []
    lines.extend(f"- {name}  {h}" for name,h in inputs.items())
    for name in inputs:
        path = c.safe(root, name)
        if path.suffix.lower() not in core.DB | {".csv",".tsv"}:
            continue
        try:
            for table, cols, rows in core.tables(path):
                lines.append(f"\n## {name} {table or ''} ({len(rows)} rows)")
                measures = []
                for col in cols:
                    data = [r[col] for _,r in rows]
                    bad = Counter(v for v in data if core.missing_value(v))
                    vals = [v for v in data if v not in bad]
                    numeric = vals and all(core.number(v) is not None for v in vals)
                    kind = "number" if numeric else "date" if vals and all(core.date(v) is not None for v in vals) else "text"
                    if numeric:
                        measures.append(col)
                    values = list(map(float,vals)) if numeric else vals
                    lines.append(f"- {col} ({kind}) valid={len(vals)}, missing={sum(bad.values())} {dict(bad)}, "
                                 f"zeros={values.count(0)}, distinct={len(set(values))}, "
                                 f"range={min(values,default='')}..{max(values,default='')}, examples={vals[:3]}")
                candidates.append((name,table,measures))
        except Exception as e:
            lines.append(f"Unreadable: {e}")
    ambiguous = len(candidates)>1 or any(len(t[2])>1 for t in candidates)
    status = "AMBIGUOUS — choose source, table and measurement" if ambiguous else "Review columns before plotting"
    starter = dict(source="", kind="bar", x="", y="", error="none")
    if len(candidates)==1 and not ambiguous:
        name,table,cols = candidates[0]
        starter.update(source=name, table=table, y=cols[0] if cols else "")
    lines += ["\n## output_contract", json.dumps(raw, ensure_ascii=False, indent=2)]
    c.write(work/"inputs.json", inputs)
    c.write(work/"intake_digest.md", "\n".join([lines[0], status, *lines[1:]])+"\n")
    c.write(work/"plan.starter.json", starter)
    print(f"{status}. {len(inputs)} files, {len(candidates)} tables.")

def build(root, work, output, inputs, raw, plan):
    import audit_figure as audit
    specs = list(recipes(plan))
    paths = c.layout(raw, [r[0] for r in specs])
    existing = c.inventory(output)
    require(all(c.publishable(raw, f) for f in ["result.json", *existing]), "File outside allowed_files")
    with tempfile.TemporaryDirectory(dir=work) as folder:
        stage = Path(folder)
        pub = stage/"public"
        pub.mkdir()
        total, warnings, visible, hashes = 0, [], [], {}
        for (_,dpi,parts), slot in zip(specs,paths):
            shown = {k:v for k,v in slot.items() if c.publishable(raw, v)}
            visible.append(shown)
            files = {k:c.safe(pub if k in shown else stage/"evidence", v) for k,v in slot.items()}
            for path in files.values():
                path.parent.mkdir(parents=True,exist_ok=True)
            ps = [core.measure(c.safe(root,s["source"]), s) for s in parts]
            issues = [{"code":"PARTIAL_ERROR","panel":j} for j,p in enumerate(ps) if p["partial"]]
            core.render(ps,files,dpi,issues)
            total += sum(p["N"] for p in ps)
            warnings.extend(issues)
            ledger = dict(panels=ps, dpi=dpi, warnings=issues, inputs=inputs)
            for k in ("caption","report","ledger","summary"):
                if k in files:
                    c.write(files[k], ledger if k in ("ledger","summary") else core.caption(ps))
            if "reproduce" in files:
                c.write(files["reproduce"], c.reproducer(plan,inputs,files["reproduce"]))
            hashes.update({slot[k]:c.sha(p) for k,p in files.items()})
        generated = c.inventory(pub)
        hashes.update(generated)
        result = c.receipt(raw,visible,total,generated,inputs,case_id=c.case(root)["case_id"],existing=existing)
        pending = c.needs(raw,result)
        c.write(pub/"result.json", result)
        c.write(stage/"manifest.json", dict(inputs=inputs, plan=plan, hashes=hashes, warnings=warnings,
                output_contract_check=dict(needs_agent_mapping=pending)))
        audit.standard(root,stage,pub,partial=True,prior=output)
        for rel in c.inventory(stage):
            dest = c.safe(output,rel[7:]) if rel.startswith("public/") else c.safe(work,rel)
            c.write(dest, (stage/rel).read_bytes())
        c.write(work/"inputs.json", inputs)
    print(f"Audited {len(specs)} figure(s), valid N = {total}. warnings={json.dumps(warnings,ensure_ascii=False)}")
    if pending:
        print(f"Pending output_contract_check.needs_agent_mapping = {pending}. Use finalize.")

def roots(parser):
    for k,alias,d in (("input","inbox","/input"),("work","stage","/app/work"),("output","publish","/app/output")):
        parser.add_argument("--"+k,"--"+alias, type=Path, default=Path(d))

def directories(a):
    i,w,o = (p.resolve() for p in (a.input,a.work,a.output))
    require(i.is_dir() and not any(p.is_relative_to(q) or q.is_relative_to(p) for p,q in ((i,w),(i,o),(w,o))),
            "Provide separate input, work and output directories")
    return i,w,o

def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest="cmd",required=True)
    for cmd in ("inspect","build","verify","finalize"):
        p = sub.add_parser(cmd,aliases=["run"] if cmd=="build" else [])
        roots(p)
        if cmd=="build":
            p.add_argument("--plan","--spec",type=Path)
        if cmd=="finalize":
            p.add_argument("--finalize-values",type=Path,required=True)
        if cmd in ("verify","finalize"):
            p.add_argument("--check-custom",action="store_true")
            p.add_argument("--expectations",type=Path)
    a = cli.parse_args(argv)
    raw = None
    try:
        i,w,o = directories(a)
        raw = c.contract(i)
        inputs = c.inventory(i)
        w.mkdir(parents=True,exist_ok=True)
        if a.cmd=="inspect":
            inspect(i,w,inputs,raw)
        elif a.cmd in ("build","run"):
            build(i,w,o,inputs,raw,c.read(a.plan or w/"figure_plan.json"))
        else:
            import audit_figure as audit
            custom = a.check_custom or (a.cmd=="finalize" and not (w/"manifest.json").exists())
            fn = audit.custom if custom else audit.standard
            expect = c.read(a.expectations) if a.expectations else {}
            if a.cmd=="finalize":
                expected = fn(i,w,o,partial=True,expect=expect)
                c.finalize(raw,o,c.read(a.finalize_values),expected)
                if not custom:
                    manifest = c.read(w/"manifest.json")
                    manifest["output_contract_check"] = dict(needs_agent_mapping=[])
                    c.write(w/"manifest.json",manifest)
            fn(i,w,o,expect=expect)
            print("Audit passed.")
        return 0
    except Exception as e:
        if a.cmd in ("build","run") and raw is not None:
            try:
                path = c.safe(o,"result.json")
                done = False
                with contextlib.suppress(FileNotFoundError, ValueError, AttributeError):
                    fallback = "completed" if (w/"manifest.json").is_file() else None
                    done = c.read(path).get("status",fallback)=="completed"
                if not done and c.publishable(raw,"result.json"):
                    c.write(path,dict(case_id=c.case(i)["case_id"],status="partial",all_present=False,
                                      contract_valid=False,error=str(e)))
            except (OSError, ValueError, TypeError, AttributeError) as err:
                print(f"Checkpoint skipped: {err}",file=sys.stderr)
        print(f"Endpoint Graphics: {e}",file=sys.stderr)
        return 2

if __name__=="__main__":
    sys.exit(main())
