"""Read-only tabular intake, scientific summaries and vector graphics."""
import csv
import datetime as dt
import io
import math
import re
import sqlite3
import statistics as st
from collections import Counter, defaultdict
from functools import lru_cache

MISSING = {"", "NA", "N/A", "NAN", "NULL", "ND", "<LOD", "-999"}
DB = {".db", ".sqlite", ".sqlite3", ".db3"}
ERRORS = {"none": "none / 无", "sd": "sample SD (n-1) / 样本标准差",
          "sem": "SEM = sample SD / sqrt(n) / 均值标准误",
          "ci95": "two-sided Student-t 95% CI (df=n-1) / 双侧置信区间",
          "ci95_z": "normal 95% CI (1.96 × SEM) / 正态近似区间", "y_err": "supplied ± / 外部误差列"}

def require(test, message):
    if not test:
        raise ValueError(message)

def number(value):
    try:
        v = float(value)
        if math.isfinite(v) and not re.match(r"^[+-]?0\d", str(value)):
            return v
    except (ValueError, TypeError):
        pass

def missing_value(v, tokens=MISSING):
    n = number(v)
    return v.upper() in tokens or n in tokens or n==-999

def date(value):
    try:
        iso = re.sub(r"^(\d{4})[-/](\d{1,2})[-/](\d{1,2})",
                     lambda m: "%s-%02d-%02d" % (m[1], int(m[2]), int(m[3])), value)
        t = dt.datetime.fromisoformat(iso.replace("Z", "+00:00"))
        return (t.replace(tzinfo=t.tzinfo or dt.timezone.utc).timestamp() / 86400)
    except (ValueError, OverflowError, OSError):
        pass

def tables(path, relation=None):
    """Yield (table, columns, (physical line or row ordinal, row dict) pairs)."""
    def pack(name, cols, rows):
        cols = [c.strip() for c in cols]
        require(cols and all(cols) and len(set(cols)) == len(cols), "Missing or duplicate column")
        out = []
        for idx, row in rows:
            require(len(row) == len(cols), f"Wrong field count at row {idx}")
            out.append((idx, dict(zip(cols, ("" if v is None else str(v).strip() for v in row)))))
        return name, cols, out
    if path.suffix.lower() in DB:
        logs = (path.with_name(path.name+s) for s in ("-wal", "-journal"))
        require(not any(p.exists() and p.stat().st_size > 0 for p in logs), "Checkpoint SQLite first")
        db = sqlite3.connect(path.resolve().as_uri()+"?mode=ro&immutable=1", uri=True)
        try:
            db.execute("PRAGMA query_only=ON")
            db.execute("PRAGMA trusted_schema=OFF")
            if sqlite3.sqlite_version_info >= (3,37,0):
                names = sorted(r[1] for r in db.execute("PRAGMA main.table_list")
                               if r[2]=="table" and not r[1].startswith("sqlite_"))
            else:
                names = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' "
                         "AND name NOT GLOB 'sqlite_*' AND upper(sql) NOT LIKE '%VIRTUAL TABLE%' ORDER BY name")]
            for name in names:
                if relation is None or name == relation:
                    cur = db.execute('SELECT * FROM "' + name.replace('"', '""') + '"')
                    yield pack(name, [d[0] for d in cur.description], enumerate(cur, 1))
        finally:
            db.close()
    else:
        require(path.suffix.lower() in (".csv", ".tsv") and not relation, "Expected CSV/TSV or SQLite table")
        b = path.read_bytes()
        try:
            text = b.decode("utf-16" if b.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig")
        except UnicodeDecodeError:
            text = b.decode("gb18030")
        stream = io.StringIO(text, newline="")
        for skip, line in enumerate(stream):
            if line.strip() and not line.lstrip().startswith("#"):
                break
        else:
            raise ValueError("Empty table")
        delim = max(",\t;", key=lambda d: len(next(csv.reader([line], delimiter=d))))
        reader = csv.reader(io.StringIO(line+stream.read(), newline=""), delimiter=delim)
        yield pack(None, next(reader), ((skip+reader.line_num, row) for row in reader if row))

def matches(row, filters):
    for key, rule in filters.items():
        v = row[key]
        for op, ref in (rule if isinstance(rule, dict) else {"eq": rule}).items():
            if op in ("gt", "lt", "ge", "le"):
                n = number(v)
                if n is None or not getattr(n, "__"+op+"__")(float(ref)):
                    return False
            elif op == "in" and v not in map(str, ref):
                return False
            elif op in ("eq", "ne") and (v == str(ref)) != (op == "eq"):
                return False
            else:
                require(op in ("eq", "ne", "in"), "Unknown filter operator "+op)
    return True

def source_rows(path, s):
    ts = list(tables(path, s.get("table")))
    require(len(ts) == 1, "Select exactly one source table")
    table, cols, data = ts[0]
    s["table"] = table
    ys = s.get("y_cols") or [s["y"]]
    require(isinstance(ys, list) and len(ys) == len(set(ys)), "Provide distinct y_cols")
    keys = ys + [s.get(k) for k in ("x", "group", "y_err")] + list(s.get("filter", {}))
    require(all(not k or k in cols for k in keys), f"Expected columns {keys} in {cols}")
    extra = {str(v).strip().upper() for v in s.get("missing_tokens", [])}
    missing = MISSING | extra | {number(v) for v in extra if number(v) is not None}
    require(0 not in missing and not any(re.fullmatch(r"[+-]?0+\.?0*(?:E[+-]?\d+)?", v) for v in extra), "Cannot exclude zero")
    selected = [(idx, row) for idx, row in data if matches(row, s.get("filter", {}))]
    def expand():
        ticks = {}
        for idx, row in selected:
            for y in ys:
                g = row.get(s.get("group"), "")
                if s.get("y_cols") and (not s.get("group") or not missing_value(g,missing)):
                    g = f"{g} / {y}" if g else y
                x = row.get(s.get("x"), "all")
                tick = x
                if s["kind"] in ("line","scatter") and not s.get("x_order") and not missing_value(x,missing):
                    tick = ticks.setdefault((number(x),date(x)), x)
                yield idx, g, x, tick, y, row[y], row.get(s.get("y_err"), "0")
    return len(data), len(data)-len(selected), missing, expand()

@lru_cache(None)
def critical(n):
    # For df=n-1 integrate cos(theta)^(df-1) by reduction, t=sqrt(df)*tan(theta).
    df = n-1
    def area(t):
        c, u = math.cos(t), math.sin(t)
        acc = t if df % 2 else u
        for k in range(2 if df % 2 else 3, df, 2):
            acc = (u * c**(k-1) + (k-1)*acc) / k
        return acc
    lo, hi = 0., math.pi/2
    target = .95*area(hi)
    for _ in range(48):
        mid = (lo+hi)/2
        if area(mid) < target:
            lo = mid
        else:
            hi = mid
    return math.sqrt(df)*math.tan(hi)

def quantile(v, f):
    i = (len(v)-1)*f
    return v[int(i)] + (i % 1)*(v[math.ceil(i)]-v[int(i)])

def interval(values, mode, external):
    if mode in ("none", "y_err"):
        return external if mode == "y_err" else None
    n = len(values)
    if n > 1:
        sd = st.stdev(values)
        if mode == "sd":
            return sd
        return sd/math.sqrt(n)*({"sem":1, "ci95_z":1.96}.get(mode) or critical(n))

def axis(xs, s):
    ordered = list(map(str, s.get("x_order", [])))
    cat = s["kind"] not in ("line", "scatter") or bool(ordered)
    dates = not cat and all(date(x) is not None for x in xs)
    convert = date if dates else number
    if not cat:
        require(all(convert(x) is not None for x in xs), "Numeric/date x or explicit x_order required")
        xs = sorted(xs, key=convert)
    elif ordered:
        require(set(xs) <= set(ordered) and len(ordered) == len(set(ordered)), "x_order omits or repeats levels")
        xs = ordered
    return xs, list(range(len(xs))) if cat else list(map(convert, xs)), cat, dates

def measure(path, s):
    raw, filtered, missing, rows = source_rows(path, s)
    cells, excluded, groups, xs, external = defaultdict(list), [], {}, {}, {}
    kind, mode = s["kind"], s["error"]
    provenance = []
    for idx, g, original, x, y, val, err in rows:
        def reject(key, v):
            excluded.append(dict(row=idx, column=key, group=g, x=original, value=v, reason="missing:"+v.upper()))
        if missing_value(x,missing):
            reject(s["x"], x)
        elif s.get("group") and missing_value(g,missing):
            reject(s["group"], g)
        else:
            groups[g] = xs[x] = None
            data = cells[g,x]
            if missing_value(val,missing):
                reject(y, val)
            elif missing_value(err,missing):
                reject(s["y_err"], err)
            else:
                require(number(val) is not None, f"Non-numeric measurement at row {idx}, {y}: {val}")
                require(number(err) is not None and float(err) >= 0, f"Invalid error at row {idx}")
                require(not (data and s.get("y_err")), "y_err requires one summary per group and x")
                data.append(float(val))
                if s.get("y_cols"):
                    provenance.append([idx,y,g,original])
                external[g,x] = float(err)
    vals = [v for a in cells.values() for v in a]
    require(vals, "No valid measurements")
    groups, xs = list(groups), list(xs)
    if s.get("group_order"):
        ordered = list(map(str, s["group_order"]))
        require(Counter(groups) == Counter(ordered), "group_order must match groups")
        groups = ordered
    xs, coords, cat, dates = axis(xs, s)
    width = .8/len(groups)
    bands, sampled, absent, gaps, partial = [], [], [], [], False
    n = {g:sum(len(cells.get((g,x), [])) for x in xs) for g in groups}
    if groups == [""] and cat and kind not in ("hist", "ecdf"):
        n = {x:len(cells.get(("",x), [])) for x in xs}
    bins = int(s.get("bins", 10)) if kind == "hist" else 1
    require(1 <= bins <= 1000, "Use 1 to 1000 bins")
    start = min(vals)
    span = (max(vals)-start or 1)/bins
    totals = defaultdict(float)
    for i,g in enumerate(groups):
        b = dict(group=g, points=[], line=[], bars=[], errors=[], fit=[], ols={}, samples=[], boxes=[], stats=[])
        bands.append(b)
        valid = [v for x in xs for v in cells.get((g,x), [])]
        if mode not in ("none", "y_err"):
            require(any(len(cells.get((g,x), [])) > 1 for x in xs), "Need n >= 2 per group. Use none or strip")
        if kind == "hist":
            counts = Counter(min(bins-1, int((v-start)/span)) for v in valid)
            b["bars"] = [[start+(j+i/len(groups))*span, 0, span/len(groups), counts[j]] for j in range(bins)]
        if kind == "ecdf":
            b["line"] = [[v, p/len(valid)] for j,v in enumerate(sorted(valid)) for p in (j,j+1)]
        for x,t in zip(xs, coords):
            data = cells.get((g,x))
            if not data:
                (absent if data is None else sampled).append([g,x])
                if kind == "line" and (s["gap_policy"] == "break_shared_x" or
                                       (data is not None and s["gap_policy"] == "break_missing")):
                    gaps.append([g,x])
                    b["line"].append(None)
                continue
            m = st.mean(data)
            pos = t + width*(i-(len(groups)-1)/2) if kind in ("bar","box","violin","strip") else t
            e = interval(data, mode, external[g,x])
            b["stats"].append(dict(x=x, n=len(data), mean=m, error=e))
            if mode != "none" and e is None:
                require(kind=="line" or s.get("allow_partial_error"), "Need n >= 2. Use none or strip")
                partial = True
            if e is not None:
                b["errors"].append([pos, m-e, m+e])
            if kind == "line":
                b["line"].append([pos,m])
                b["points"].append([pos,m])
            if kind in ("bar", "stacked"):
                require(kind != "stacked" or m >= 0, "Use grouped bars for negative components")
                w = .8 if kind=="stacked" else width
                b["bars"].append([pos-w/2, totals[t] if kind=="stacked" else 0, w, m])
                totals[t] += m
            if kind in ("box","violin"):
                v = sorted(data)
                q1, med, q3 = [quantile(v,f) for f in (.25,.5,.75)]
                inside = [a for a in v if q1-1.5*(q3-q1) <= a <= q3+1.5*(q3-q1)]
                b["boxes"].append([pos,min(inside),q1,med,q3,max(inside)])
                b["samples"].append([pos,v])
            if kind=="heatmap":
                b["points"].append([pos,m])
            if kind=="scatter":
                b["points"].extend([[pos,v] for v in data])
            if kind=="strip" or (s.get("show_points") and kind in ("bar","box","violin")):
                counts, seen = Counter(data), Counter()
                for v in data:
                    b["points"].append([pos+width*.62*((seen[v]+.5)/counts[v]-.5), v])
                    seen[v] += 1
        if s.get("fit") == "ols":
            xx, yy = zip(*b["points"])
            require(len(set(xx))>1, "OLS requires distinct x")
            mx, my = st.mean(xx), st.mean(yy)
            slope = sum((x-mx)*(y-my) for x,y in b["points"])/sum((x-mx)**2 for x in xx)
            intercept = my-slope*mx
            ss = sum((y-my)**2 for y in yy)
            r2 = 1-sum((y-slope*x-intercept)**2 for x,y in b["points"])/ss if ss else 1
            b["ols"] = dict(slope=slope, intercept=intercept, r2=r2)
            lo,hi = min(xx),max(xx)
            steps = 64 if "log" in (s["xscale"],s["yscale"]) else 1
            for j in range(steps+1):
                x = lo*(hi/lo)**(j/steps) if s["xscale"]=="log" else lo+(hi-lo)*j/steps
                b["fit"].append([x,slope*x+intercept])
            require(s["yscale"]!="log" or min(v for _,v in b["fit"])>0,"OLS crosses zero on log y")
    if s["yscale"] == "log":
        require(min(vals)>0 and all(a[1]>0 for b in bands for a in b["errors"]), "Log y needs positive values and intervals")
    if s["xscale"] == "log":
        require(not cat and min(coords)>0, "Log x needs positive numeric x")
    return dict(spec=s, raw_rows=raw, filtered=filtered, N=len(vals), n=n, zeros=vals.count(0), excluded=excluded,
                sampled_missing=sampled, absent=absent, gaps=gaps, groups=groups, xs=xs, coords=coords,
                bands=bands, width=width, categorical=cat, dates=dates, partial=partial, wide_rows=provenance)

def caption(panels):
    lines = []
    for p in panels:
        s = p["spec"]
        counts = ", ".join(f"{g or 'all'} n={v}" for g,v in p["n"].items())
        reasons = ", ".join(f"{k} × {v}" for k,v in Counter(r["reason"] for r in p["excluded"]).items())
        lines += [f"{s['title']} — {s['x_label']} × {s['y_label']}",
                  f"raw_rows / 原始行数 = {p['raw_rows']}, filtered / 筛除 = {p['filtered']}, valid / 有效 N = {p['N']}. {counts}.",
                  f"Measured zeros retained / 保留实测零 = {p['zeros']}. Exclusions / 排除 = {len(p['excluded'])} {reasons}.",
                  f"Sampled missing / 有行缺测 = {len(p['sampled_missing'])}, absent / 未采样 = {len(p['absent'])}, "
                  f"gaps / 断线位置 = {len(p['gaps'])}. Error / 误差 = {ERRORS[s['error']]} {s.get('y_err','')}."]
        if p["partial"]:
            lines.append("Error omitted at n=1 / 单次观测保留均值，省略误差棒。")
        if not s.get("annotations"):
            lines.append("Group mean differences alone do not establish statistical significance. 组间均值差异本身不代表统计学显著性。")
    return "\n".join(lines)+"\n"

def _span(value):
    return sum(2 if ord(c) > 255 else 1 for c in str(value))


def _wrap(value, limit):
    lines, line = [], ""
    for token in re.findall(r"[A-Za-z0-9_./+-]+|.", str(value).replace("\n", " ")):
        if line and _span(line + token) > limit:
            lines.append(line.strip())
            line = ""
        while _span(token) > limit:
            lines.append(token[:limit])
            token = token[limit:]
        line += token
    return "\n".join(lines + [line.strip()])


def _layout(p):
    s, count = p["spec"], len(p["xs"])
    labels = max(map(_span, p["xs"]), default=0)
    width, height = 5.5, 4.6
    if (p["categorical"] or p["dates"]) and s["kind"] not in ("hist", "ecdf"):
        if s["orientation"] == "horizontal":
            height = max(height, 1.65 + .38 * count)
            width += min(labels, 35) * .06
        else:
            width = max(width, 1.4 + min(count, 9 if p["dates"] else 36) * min(.9, .36 + .048 * labels))
            height += .048 * min(labels, 30) if labels > 8 else 0
    if s["kind"] == "heatmap":
        height = max(height, 1.8 + len(p["groups"]) * .39)
        width += 1
    elif any(p["groups"]):
        width += .65 + .077 * min(42, max(map(_span, p["groups"])))
        height = max(height, 1.7 + len(p["groups"]) * .29)
    if s.get("fit") == "ols":
        width += 1.65
        height = max(height, 1.45 + len(p["groups"]) * .98)
    title = _wrap(s["title"], 36)
    width += max(0, max(sum(1.6 if c in "MW" or ord(c) > 255 else 1.24 if c.isupper() else 1
                           for c in line) for line in title.split("\n")) - 36) * .135
    return width, height + title.count("\n") * .26, title


def _decorate(ax, p, swap):
    s = p["spec"]
    loc = dict(zip(p["xs"], p["coords"]))
    for key, fn in (("hlines", ax.axhline), ("vlines", ax.axvline)):
        refs = s.get(key, [])
        for ref in refs if isinstance(refs, list) else [refs]:
            v = ref if isinstance(ref, dict) else {"value": ref}
            pos = v.get("value", v.get("y" if key == "hlines" else "x"))
            if (key == "hlines") == swap:
                pos = loc.get(str(pos), pos)
            fn(float(pos), linestyle="--", lw=1, color="#555555", label=v.get("label"))
    if s["kind"] in ("bar", "hist", "stacked"):
        lo, hi = ax.dataLim.intervalx if swap else ax.dataLim.intervaly
        (ax.axvline if swap else ax.axhline)(0, lw=1, color="#22313A", gid=ax.ep + "ep-zero")
        limits = ax.set_xlim if swap else ax.set_ylim
        if lo >= 0:
            limits(0, None)
        elif hi <= 0:
            limits(None, 0)
    ann = s.get("annotations")
    if not ann:
        return
    for b in p["bands"]:
        if b["bars"]:
            l, _, w, _ = b["bars"][0]
            loc.setdefault(b["group"], l + w / 2)
        elif b["samples"]:
            loc.setdefault(b["group"], b["samples"][0][0])
    letters = isinstance(ann, dict)
    items = ann.items() if letters else ((pair["a"], pair["label"]) for pair in ann)
    n = 1 if letters else len(ann)
    axis = ax.xaxis if swap else ax.yaxis
    tr = axis.get_transform()
    lo, hi = tr.transform(axis.get_view_interval())
    reserve = min(.6, .06 + n * .095)
    (ax.set_xlim if swap else ax.set_ylim)(*tr.inverted().transform([lo, lo + (hi - lo) / (1 - reserve)]))
    transform = ax.get_yaxis_transform() if swap else ax.get_xaxis_transform()
    for i, (key, label) in enumerate(items):
        mid = a = loc[str(key)]
        level = .95 if letters else 1 - reserve + (i + .48) * reserve / n
        if not letters:
            b = loc[str(ann[i]["b"])]
            mid = (a + b) * .5
            xy = ([a, a, b, b], [level - .017, level, level, level - .017])
            ax.plot(*xy[::(-1 if swap else 1)], color="#252525", lw=.8, transform=transform)
        xy = (level, mid) if swap else (mid, level)
        ax.text(*xy, label, transform=transform, ha="center", va="bottom", rotation=90 if swap else 0)


def _panel(ax, p, title, letter):
    try:
        from matplotlib import cm, colors
        from matplotlib.collections import LineCollection
        from matplotlib.lines import Line2D
        from matplotlib.patches import Rectangle, Patch
    except ImportError as exc:
        raise ImportError("Rendering panels requires Matplotlib") from exc
    palette = ["#0072B2", "#D55E00", "#009E73", "#CC79A7", "#E69F00", "#56B4E9", "#232323", "#F0E442"]
    markers, styles = "os^DvpX<>Ph*", ["-", "--", "-.", ":"]
    s, handles = p["spec"], []
    kind, swap = s["kind"], s["orientation"] == "horizontal"
    grid = "x" if swap else "y"
    ax.set_axisbelow(True)
    ax.grid(axis=grid, color="#DEE5E9", lw=.62)
    ax.spines["right"].set_visible(False)
    ax.spines["top"].set_visible(False)
    for axis, name in zip((ax.xaxis, ax.yaxis), ("yx" if swap else "xy")):
        axis.set_label_text(s[name + "_label"])
    (ax.set_yscale if swap else ax.set_xscale)(s["xscale"])
    (ax.set_xscale if swap else ax.set_yscale)(s["yscale"])
    ax.set_title(title, loc="center" if letter else "left", pad=13, weight="bold")
    if letter:
        ax.set_title(letter, loc="left", fontsize=15, weight="bold")
    ax.set_title(f'N = {p["N"]}', loc="right", fontsize=9, color="#394953")
    if kind == "heatmap":
        vals = [z for b in p["bands"] for _, z in b["points"]]
        mapper = cm.ScalarMappable(colors.Normalize(min(vals), max(vals)), "cividis")
        cb = ax.figure.colorbar(mapper, ax=ax, pad=.045, fraction=.064, aspect=24)
        cb.solids.set_rasterized(False)
        cb.set_label(s["y_label"])
        ax.set_ylabel(s.get("group") or "Series")
        ax.set_yticks(range(len(p["groups"])))
        ax.set_yticklabels(p["groups"])
        ax.set(xlim=(-.5, len(p["xs"]) - .5), ylim=(-.5, len(p["groups"]) - .5))
        ax.grid(False)
    for i, band in enumerate(p["bands"]):
        color, marker = palette[i % len(palette)], markers[i % len(markers)]
        style = styles[i] if i < 4 else (0, (i + 1, 2, 1, 2))
        hatch = ["", "///", "...", "\\\\", "xx", "++", "oo", "--", "**", "||", "OO", "///.."][i % 12]
        fill = dict(facecolor=color, edgecolor="#22313A", linewidth=.72, hatch=hatch)
        group = _wrap(band["group"], 40)
        gid = lambda name: f"{ax.ep}ep-{name}-{i}"
        if kind == "heatmap":
            for x, z in band["points"]:
                value = mapper.to_rgba(z)
                ax.add_patch(Rectangle((x - .5, i - .5), 1, 1, facecolor=value, ec="white",
                                       gid=f'{gid("cell")}-{int(x)}'))
                fg = "white" if sum(w * v for w, v in zip((.21, .72, .07), value)) < .5 else "#101010"
                ax.text(x, i, f"{z:.4g}", ha="center", va="center", color=fg, gid=f'{gid("label")}-{int(x)}')
            continue
        if group:
            if kind in ("line", "scatter", "strip", "ecdf"):
                handles.append(Line2D([], [], color=color, marker=marker if kind != "ecdf" else None,
                                      ls=style if kind in ("line", "ecdf") else "", label=group))
            else:
                handles.append(Patch(**fill, label=group))
        for j, (x, y, w, h) in enumerate(band["bars"]):
            rect = Rectangle((y, x), h, w) if swap else Rectangle((x, y), w, h)
            rect.set(**fill, gid=f'{gid("bar")}-{j}')
            ax.add_patch(rect)
        if any(band["line"]):
            seq = [pair or (float("nan"), float("nan")) for pair in band["line"]]
            ax.plot(*zip(*seq), color=color, ls=style, lw=1.65, gid=gid("band"))
        if kind == "box":
            for j, (x, low, q1, med, q3, high) in enumerate(band["boxes"]):
                fliers = [v for v in dict(band["samples"])[x] if v < low or v > high]
                stats = dict(whislo=low, q1=q1, med=med, q3=q3, whishi=high, fliers=fliers)
                artists = ax.bxp([stats], positions=[x], widths=p["width"], manage_ticks=False,
                                 patch_artist=True, showfliers=not band["points"], boxprops=fill,
                                 medianprops={"color": "#111111", "lw": 1.8})
                artists["boxes"][0].set_gid(f'{gid("box")}-{j}')
                artists["medians"][0].set_gid(f'{gid("med")}-{j}')
        if kind == "violin":
            for j, (x, vals) in enumerate(band["samples"]):
                if min(vals) == max(vals):
                    ax.plot(x, vals[0], "_", color=color, ms=14, mew=2, gid=f'{gid("violin")}-{j}')
                else:
                    parts = ax.violinplot([vals], [x], widths=p["width"], showmedians=True, showextrema=False)
                    parts["bodies"][0].set(**fill, alpha=.76, gid=f'{gid("violin")}-{j}')
                    parts["cmedians"].set_color("#222222")
        if band["points"]:
            key = "band" if kind in ("strip", "scatter") else "points"
            xy = tuple(zip(*band["points"]))
            ax.plot(*xy[::(-1 if swap else 1)], ls="none", marker=marker, ms=4.9, zorder=4,
                    color="white" if kind in ("bar", "box", "violin") else color,
                    mec="#192732", mew=.68, gid=gid(key))
        if band["errors"]:
            seg = [[(a, x), (b, x)] if swap else [(x, a), (x, b)] for x, a, b in band["errors"]]
            ax.add_collection(LineCollection(seg, colors="#182834", lw=1.1, zorder=5, gid=gid("err")))
            ax.plot(*zip(*(pt for pair in seg for pt in pair)), marker="|" if swap else "_",
                    ms=7, lw=0, ls="none", color="#182834", zorder=5)
        if band["fit"]:
            label = "OLS\nslope = {slope:.4g}\nintercept = {intercept:.4g}\nR² = {r2:.4g}".format(**band["ols"])
            label = f"{group} {label}" if group else label
            ax.plot(*zip(*band["fit"]), color=color, ls=style, lw=1.5, gid=gid("fit"), label=label)
    ax.autoscale_view()
    if kind not in ("hist", "ecdf") and (p["categorical"] or p["dates"] or kind == "heatmap"):
        step = max(1, (len(p["xs"]) + 7) // 8) if p["dates"] else 1
        tick = ax.yaxis if swap else ax.xaxis
        labs = p["xs"][::step]
        tick.set_ticks(p["coords"][::step])
        tilt = not swap and (max(map(_span, labs), default=0) > 8 or len(labs) > 10)
        tick.set_ticklabels(labs, rotation=36 if tilt else 0, ha="right" if swap or tilt else "center")
    _decorate(ax, p, swap)
    handles += ax.get_legend_handles_labels()[0]
    if handles:
        ax.legend(handles=handles, frameon=False, loc="center left", bbox_to_anchor=(1.01, .5), fontsize=9)
    bounds = (*ax.get_xlim(), *ax.get_ylim())
    ax.patch.set_gid(ax.ep + "ep-frame__" + "__".join(format(v, ".17g") for v in bounds))


def render(panels, paths, dpi, warnings):
    import warnings as alerts
    try:
        import matplotlib as mpl
        mpl.use("Agg")
        from matplotlib import font_manager, pyplot as plt
    except ImportError as exc:
        raise ImportError("Rendering figures requires Matplotlib with the Agg backend") from exc

    names = ("Noto Sans CJK SC", "Noto Sans CJK JP", "Noto Sans CJK TC", "Source Han Sans SC",
             "Source Han Sans CN", "WenQuanYi Micro Hei", "WenQuanYi Zen Hei", "Droid Sans Fallback",
             "AR PL UMing CN", "Microsoft YaHei", "SimHei", "PingFang SC", "Hiragino Sans GB")
    installed = {font.name for font in font_manager.fontManager.ttflist}
    cjk = next((name for name in names if name in installed), None)
    needs = bool(re.search(r"[\u3040-\u30ff\u3400-\u9fff]", str(panels)))
    if needs and not cjk:
        warnings.append({"code": "CJK_FONT_UNAVAILABLE", "message": "Inspect missing glyphs before delivery."})
    style = {"svg.fonttype": "none", "svg.hashsalt": "endpoint-graphics", "pdf.fonttype": 42,
             "path.simplify": False, "font.family": [cjk, "DejaVu Sans"] if needs and cjk else ["DejaVu Sans"],
             "font.size": 10, "axes.titlesize": 11, "axes.labelsize": 10.5, "axes.edgecolor": "#334351",
             "xtick.labelsize": 9, "ytick.labelsize": 9, "figure.facecolor": "white"}
    sizes = [_layout(p) for p in panels]
    rows, cols = (2, 2) if len(panels) == 4 else (1, len(panels))
    size = (cols * max(w for w, _, _ in sizes), rows * max(h for _, h, _ in sizes))
    with mpl.rc_context(style), alerts.catch_warnings():
        alerts.filterwarnings("ignore", message="Glyph .* missing from font")
        fig, axs = plt.subplots(rows, cols, figsize=size, squeeze=False, constrained_layout=True)
        try:
            pads = fig.get_layout_engine().set if hasattr(fig, "get_layout_engine") else fig.set_constrained_layout_pads
            pads(w_pad=.16, h_pad=.16, wspace=.055, hspace=.065)
            for i, (ax, p) in enumerate(zip(axs.flat, panels)):
                ax.ep = f"p{i}-" if i else ""
                _panel(ax, p, sizes[i][2], "ABCD"[i] if len(panels) > 1 else "")
            for fmt, metadata in (("svg", {"Date": None}), ("pdf", {"CreationDate": None, "ModDate": None}),
                                  ("png", {})):
                fig.savefig(paths[fmt], format=fmt, dpi=dpi, metadata=metadata)
        finally:
            plt.close(fig)
