import sys; sys.dont_write_bytecode = True
"""Independent source and SVG checks, with a format-only route for custom artwork."""
import argparse, math, re, statistics, struct
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from functools import lru_cache
from pathlib import Path

import _contract as c
from _plot_core import source_rows, axis, caption, require, missing_value
from figure import recipes, roots, directories

def same(a,b,label="source statistics"):
    if isinstance(b,(float,int)) and type(b)!=bool:
        require(type(a) in (float,int) and math.isclose(a,b,rel_tol=1e-9,abs_tol=1e-8), f"{label}: {a} != {b}")
    elif isinstance(b,(list,tuple,dict)):
        require(len(a)==len(b) and isinstance(a,type(b)), label)
        for k in b if isinstance(b,dict) else range(len(b)):
            same(a[k],b[k],label)
    else:
        require(a==b,label)

@lru_cache(None)
def student(t, df):
    # Simpson quadrature of the actual t density, independent of the production quantile.
    h = t/2048
    norm = math.exp(math.lgamma((df+1)/2)-math.lgamma(df/2))/math.sqrt(df*math.pi)
    integral = math.fsum((1 if j in (0,2048) else 2+2*(j%2)) *
                         math.exp(-.5*(df+1)*math.log1p((j*h)**2/df)) for j in range(2049))
    require(abs(norm*integral*h/3-.475)<1e-7, "Student-t coverage")

def source(path, s, p):
    raw, filtered, missing, rows = source_rows(path,s)
    data, rejected, errors, gs, xx = defaultdict(list), [], {}, {}, {}
    provenance = []
    for idx,g,original,x,y,val,err in rows:
        if not missing_value(x,missing) and (not s.get("group") or not missing_value(g,missing)):
            gs[g] = xx[x] = True
            data[g,x]  # an observed coordinate, even when all its measurements are missing
        for key,v in ((s.get("x"),x),(s.get("group"),g),(y,val),(s.get("y_err"),err)):
            if key and missing_value(v,missing):
                rejected.append(dict(row=idx,column=key,group=g,x=original,value=v,reason="missing:"+v.upper()))
                break
        else:
            data[g,x].append(float(val))
            if s.get("y_cols"):
                provenance.append([idx,y,g,original])
            errors[g,x] = float(err)
    groups = list(map(str,s.get("group_order") or gs))
    xs, coords, cat, dates = axis(list(xx),s)
    kind, mode = s["kind"], s["error"]
    vals = [v for vs in data.values() for v in vs]
    counts = {g:sum(len(data.get((g,x),())) for x in xs) for g in groups}
    if cat and groups==[""] and kind not in ("hist","ecdf"):
        counts = {x:len(data.get(("",x),())) for x in xs}
    w = .8/len(gs)
    meta = dict(spec=s,raw_rows=raw,filtered=filtered,N=len(vals),n=counts,zeros=vals.count(0),
                excluded=rejected,groups=groups,xs=xs,coords=coords,categorical=cat,dates=dates,width=w,
                sampled_missing=[],absent=[],gaps=[],partial=False,bands=[],wide_rows=provenance)
    stack = Counter()
    for i,g in enumerate(groups):
        b = p["bands"][i]
        expected = dict(group=g,points=[],line=[],bars=[],errors=[],fit=[],ols={},samples=[],boxes=[],stats=[])
        meta["bands"].append(expected)
        all_y = sorted(v for x in xs for v in data.get((g,x),()))
        if kind=="hist":
            bins = int(s.get("bins",10))
            lo,step = min(vals),(max(vals)-min(vals) or 1)/bins
            indexes = Counter(min(bins-1,math.floor((v-lo)/step)) for v in all_y)
            expected["bars"] = [[lo+(j+i/len(gs))*step,0,step/len(gs),indexes[j]] for j in range(bins)]
        if kind=="ecdf":
            for j,v in enumerate(all_y):
                expected["line"] += [[v,j/len(all_y)],[v,(j+1)/len(all_y)]]
        for x,t in zip(xs,coords):
            vs = data.get((g,x))
            if not vs:
                meta["absent" if vs is None else "sampled_missing"].append([g,x])
                if kind=="line" and s["gap_policy"]!="connect" and (vs==[] or s["gap_policy"]=="break_shared_x"):
                    meta["gaps"].append([g,x])
                    expected["line"].append(None)
                continue
            n = len(vs)
            m = math.fsum(vs)/n
            u = t-.4+(i+.5)*w if kind in ("bar","strip","box","violin") else t
            e = None
            if mode=="y_err":
                e = errors[g,x]
            elif mode!="none":
                if n==1:
                    meta["partial"] = True
                else:
                    sd = math.sqrt(math.fsum((v-m)**2 for v in vs)/(n-1))
                    sem = sd/math.sqrt(n)
                    e = {"sd":sd, "sem":sem, "ci95_z":1.96*sem}.get(mode)
                    if mode=="ci95":
                        e = b["stats"][len(expected["stats"])]["error"] if sem else 0
                        if sem:
                            student(e/sem,n-1)
            expected["stats"].append(dict(x=x,n=n,mean=m,error=e))
            if e is not None:
                expected["errors"].append([u,m-e,m+e])
            if kind=="line":
                expected["line"].append([u,m])
                expected["points"].append([u,m])
            if kind in ("bar","stacked"):
                size = .8 if kind=="stacked" else w
                expected["bars"].append([u-size/2,stack[t] if kind=="stacked" else 0,size,m])
                stack[t] += m
            if kind in ("box","violin"):
                q1,med,q3 = statistics.quantiles(vs,n=4,method="inclusive") if n>1 else vs*3
                inside = [v for v in vs if q1-1.5*(q3-q1)<=v<=q3+1.5*(q3-q1)]
                expected["boxes"].append([u,min(inside),q1,med,q3,max(inside)])
                expected["samples"].append([u,sorted(vs)])
            if kind=="heatmap":
                expected["points"].append([u,m])
            if kind=="scatter":
                expected["points"].extend([[u,v] for v in vs])
            if kind=="strip" or (kind in ("bar","box","violin") and s.get("show_points")):
                mult, seq = Counter(vs), Counter()
                for v in vs:
                    offset = (2*seq[v]+1-mult[v])*.31*w/mult[v]
                    expected["points"].append([u+offset,v])
                    seq[v] += 1
        if s["fit"]=="ols":
            pts = expected["points"]
            xv,yv = zip(*pts)
            x0,y0 = map(statistics.mean,(xv,yv))
            cov = math.fsum((x-x0)*(y-y0) for x,y in pts)
            vx,vy = [sum((v-avg)**2 for v in seq) for seq,avg in ((xv,x0),(yv,y0))]
            slope = cov/vx
            expected["ols"] = dict(slope=slope,intercept=y0-slope*x0,r2=cov**2/vx/vy if vy else 1)
            a,z = min(xv),max(xv)
            intervals = 1 if s["xscale"]==s["yscale"]=="linear" else 64
            for j in range(intervals+1):
                f = j/intervals
                x = math.exp((1-f)*math.log(a)+f*math.log(z)) if s["xscale"]=="log" else (1-f)*a+f*z
                expected["fit"].append([x,y0+(x-x0)*slope])
    same(p,meta)

def svg(path):
    root = ET.parse(path).getroot()
    for node in root.iter():
        node.tag = node.tag.rsplit("}",1)[-1]
        require(node.tag not in ("image","foreignObject","script"), "Raster or embedded object in SVG")
    require(root.tag=="svg" and any("".join(t.itertext()).strip() for t in root.iter("text")), "Need editable SVG text")
    return root

def path_data(node):
    d = node.attrib["d"].strip()
    require(not re.search(r"[^MLz0-9.eE+\s-]",d), "Unexpected SVG operation")
    return re.findall("[MLz]",d), list(map(float,re.findall(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?",d)))

def geometry(doc, p, index, multi):
    s, kind = p["spec"],p["spec"]["kind"]
    prefix = (f"p{index}-" if index else "")+"ep-"
    ids = {e.get("id")[len(prefix):]:e for e in doc.iter() if e.get("id","").startswith(prefix)}
    require(len(ids)==sum(e.get("id","").startswith(prefix) for e in doc.iter()), "Duplicate SVG id")
    frame = next(k for k in ids if k.startswith("frame__"))
    bounds = list(map(float,frame.split("__")[1:]))
    xl,xh,yl,yh = bounds
    cmds, box = path_data(ids[frame].find("path"))
    l,b,r,_,_,t,_,_ = box
    require(cmds==list("MLLLz") and box==[l,b,r,b,r,t,l,t] and r>l and b>t and xl<xh and yl<yh, "SVG frame")
    axes = next(a for a in doc.iter("g") if ids[frame] in list(a))
    require(all(node in list(axes) for node in ids.values()),"SVG layer moved outside axes")
    parents = {child:node for node in doc.iter() for child in node}
    node = axes
    while node is not None:
        require(not node.get("transform") and not node.get("style"), "Unexpected SVG parent styling")
        node = parents.get(node)
    compact = lambda text: "".join(text.split())
    strings = [compact("".join(e.itertext())) for e in axes.iter("text")]
    text = "".join(strings)
    require(f"N={p['N']}" in strings,"Wrong SVG N")
    labels = [s["title"],s["x_label"],*p["groups"]]
    if kind=="heatmap":
        require(compact(s["y_label"]) in compact("".join(doc.itertext())), "Heatmap scale label")
        try:
            from matplotlib import cm, colors
        except ImportError as exc:
            raise ImportError("Heatmap auditing requires Matplotlib") from exc
        values = [v for band in p["bands"] for _,v in band["points"]]
        scale = cm.ScalarMappable(colors.Normalize(min(values),max(values)),"cividis")
    else:
        labels.append(s["y_label"])
    if multi:
        require("ABCD"[index] in strings,"Missing panel letter")
    for label in labels:
        require(compact(label) in text, "Missing SVG label: "+label)
    swap = s["orientation"]=="horizontal"
    def frac(v,a,z,scale):
        return math.log(v/a)/math.log(z/a) if scale=="log" else (v-a)/(z-a)
    def point(x,y):
        if swap:
            x,y = y,x
        return [l+(r-l)*frac(x,xl,xh,s["yscale" if swap else "xscale"]),
                b+(t-b)*frac(y,yl,yh,s["xscale" if swap else "yscale"])]
    def close(a,want,key):
        require(len(a)==len(want) and all(abs(x-y)<.002 for x,y in zip(a,want)), "SVG geometry: "+key)
    def paths(key, records):
        nodes = ids[key].findall("path")
        require(len(nodes)==len(records), "Unexpected path count "+key)
        for node,(ops,xy) in zip(nodes, records):
            cmd,values = path_data(node)
            require(cmd==list(ops), "SVG path commands: "+key)
            close(values,xy,key)
    def rect(key,x,y,w,h,repeat=False):
        vertices = [(x,y),(x+w,y),(x+w,y+h),(x,y+h)]
        if swap:
            vertices = [vertices[j] for j in (0,3,2,1)]
        if repeat:
            vertices.append(vertices[0])
        paths(key,[("MLLLLz" if repeat else "MLLLz",sum([point(*v) for v in vertices],[]))])
    if kind in ("bar","hist","stacked"):
        a,z = (yl,yh) if swap else (xl,xh)
        require((xl<=0<=xh if swap else yl<=0<=yh), "Clipped zero")
        paths("zero",[("ML",point(a,0)+point(z,0))])
    for key,node in ids.items():
        if not key.startswith(("label","violin")):
            for e in node.iter():
                require(not e.get("transform") and not re.search(r"display:\s*none|opacity:\s*0(?:;|$)",e.get("style","")),
                        "Transformed or hidden layer "+key)
    palette = "0072b2 d55e00 009e73 cc79a7 e69f00 56b4e9 232323 f0e442".split()
    shapes, hatches = set(), set()
    patterns = {node.get("id"):node for node in doc.iter("pattern")}
    for i,band in enumerate(p["bands"]):
        color = "#"+palette[i%8]
        if any(band["line"]):
            seq, xy, op = "", [], "M"
            for pair in band["line"]:
                if pair is None:
                    op = "M"
                else:
                    seq += op
                    xy.extend(point(*pair))
                    op = "L"
            paths(f"band-{i}",[(seq,xy)])
            style = ids[f"band-{i}"].find("path").get("style","")
            require(color in style and (not i%4 or "dasharray" in style), "Line encoding")
        if kind=="heatmap":
            for x,v in band["points"]:
                rect(f"cell-{i}-{x}",x-.5,i-.5,1,1)
                if scale.norm.vmin!=scale.norm.vmax:
                    style = ids[f"cell-{i}-{x}"].find("path").get("style","")
                    require(colors.to_hex(scale.to_rgba(v)) in style,"Heatmap scale mismatch")
                require("".join(ids[f"label-{i}-{x}"].itertext()).strip()==f"{v:.4g}", "Heatmap cell")
        elif band["points"]:
            key = ("band-" if kind in ("strip","scatter") else "points-")+str(i)
            uses = list(ids[key].iter("use"))
            require(len(uses)==len(band["points"]), "Marker count")
            for node,pair in zip(uses,band["points"]):
                close([float(node.get(k)) for k in "xy"],point(*pair),key)
                ink = "#ffffff" if kind in ("bar","box","violin") else color
                require(ink in node.get("style",""),"Marker color")
            ref = uses[0].get("{http://www.w3.org/1999/xlink}href")
            require(ref and (i>=12 or ref not in shapes),"Grayscale marker distinction")
            shapes.add(ref)
        for j,bar in enumerate(band["bars"]):
            key = f"bar-{i}-{j}"
            rect(key,*bar)
            style = ids[key].find("path").get("style","")
            if i%12:
                pattern = patterns[re.search(r"url\(#([^)]+)\)",style)[1]]
                shape = pattern.find("path").get("d")
                require(color in str(pattern.find("rect").attrib) and shape,"Bar color or hatch")
                if not j:
                    require(i>=12 or shape not in hatches,"Repeated grayscale hatch")
                    hatches.add(shape)
            else:
                require(color in style,"Bar color")
        if band["errors"]:
            paths(f"err-{i}",[("ML",point(x,a)+point(x,z)) for x,a,z in band["errors"]])
        if band["fit"]:
            paths(f"fit-{i}",[("M"+"L"*(len(band["fit"])-1),sum([point(*v) for v in band["fit"]],[]))])
        if kind=="box":
            for j,(x,_,a,m,z,_) in enumerate(band["boxes"]):
                w = p["width"]
                rect(f"box-{i}-{j}",x-w/2,a,w,z-a,True)
                paths(f"med-{i}-{j}",[("ML",point(x-w/2,m)+point(x+w/2,m))])
        if kind=="violin":
            require(all(f"violin-{i}-{j}" in ids for j in range(len(band["samples"]))),"Missing violin")
    require(sum(k.startswith("bar-") for k in ids)==sum(len(d["bars"]) for d in p["bands"]), "Bar count")

def png(path, size=None, dpi=None):
    buf = path.read_bytes()
    require(buf.startswith(b"\x89PNG\r\n\x1a\n") and b"acTL" not in buf and b"IEND" in buf, "Need static PNG")
    w,h = struct.unpack_from(">II",buf,16)
    start = buf.index(b"pHYs")+4
    x,y,unit = struct.unpack_from(">IIB",buf,start)
    require(min(x,y)*.0254>=299.98 and unit==1 and min(w,h)>100,"PNG resolution below 300 dpi or invalid size")
    if size:
        require(max(abs(px-pt*dpi/72) for px,pt in zip((w,h),size))<2 and
                max(abs(n*.0254-dpi) for n in (x,y))<.02, "PNG dimensions or density")
    try:
        from PIL import Image, ImageOps
    except (ImportError,OSError):
        return
    with Image.open(path) as im:
        gray = ImageOps.grayscale(im)
        if "A" in im.getbands():
            gray.paste(255, mask=ImageOps.invert(im.getchannel("A")))
        low,high = gray.getextrema()
        require(high-low>=50 and sum(gray.histogram()[:high-32])>50,"Blank PNG")
        for crop in ((0,0,w,2),(0,h-2,w,h),(0,0,2,h),(w-2,0,w,h)):
            require(gray.crop(crop).getextrema()[0]>=high-25, "PNG edge clipping")

def pdf(path):
    buf = path.read_bytes()
    require(buf.startswith(b"%PDF-") and b"%%EOF" in buf[-1024:] and b"startxref" in buf and
            re.search(rb"/Type\s*/Page\b",buf) and not re.search(rb"/Subtype\s*/Image\b",buf),"Need vector PDF")
    try:
        import pymupdf as fitz
    except (ImportError,OSError):
        return
    with fitz.open(str(path)) as doc:
        for page in doc:
            require(not page.get_images(),"PDF raster image")
            lines = []
            for block in page.get_text("dict")["blocks"]:
                for line in block.get("lines",[]):
                    if line["dir"]!=(1.,0.) or not any(s["text"].strip() for s in line["spans"]):
                        continue
                    box = fitz.Rect(line["bbox"])
                    require(page.rect.contains(box), "Text outside PDF page")
                    for other in lines:
                        area = (other & box).get_area()
                        require(area < .48*min(other.get_area(),box.get_area()) or not area, "Overlapping PDF labels")
                    lines.append(box)

def assertions(e,p):
    s = p["spec"]
    for field in ("source","table","error"):
        if "expected_"+field in e:
            v = e["expected_"+field]
            if field=="source":
                v = v.removeprefix("/input/")
            require(s[field]==("sem" if field=="error" and v=="se" else v), "Wrong "+field)
    cols = e.get("expected_columns",[])
    if isinstance(cols,dict):
        require(all(s.get(k)==v for k,v in cols.items()),"Wrong columns")
    else:
        actual = {s.get(k) for k in ("x","y","group","y_err")} | set(s.get("y_cols",[]))
        require(set(cols)<=actual, "Wrong columns")
    if "expected_groups" in e:
        require(set(map(str,e["expected_groups"]))==set(p["n"]), "Wrong groups")
    require(e.get("exact_valid_n",p["N"])==p["N"]>=e.get("min_valid_n",0),"Wrong N")
    if e.get("preserve_measured_zero"):
        require(p["zeros"]>0, "No measured zero retained")
    if e.get("require_zero_baseline"):
        require(s["kind"] in ("bar","hist","stacked"),"No zero baseline")
    gaps = e.get("require_gap_breaks",[])
    if gaps is True:
        require(p["gaps"] and all(k in p["gaps"] for k in p["sampled_missing"]),"Missing breaks")
    elif gaps:
        for item in gaps:
            d = item if isinstance(item,dict) else dict(x=item)
            require(any(str(d["x"])==x and str(d.get("group",g))==g for g,x in p["gaps"]), "Wrong gap")

def standard(root,work,output,partial=False,expect=None,prior=None):
    m = c.read(work/"manifest.json")
    inputs, raw = c.inventory(root),c.contract(root)
    require(inputs==m["inputs"],"Input hash mismatch")
    plan = m["plan"]
    specs = list(recipes(plan))
    slots = c.layout(raw,[name for name,_,_ in specs])
    shown, public, total = [], {}, 0
    case = c.case(root)
    for slot,(_,dpi,parts) in zip(slots,specs):
        visible = {k:v for k,v in slot.items() if c.publishable(raw,v)}
        shown.append(visible)
        files = {k:c.safe(output if k in visible else work/"evidence",v) for k,v in slot.items()}
        for k,path in files.items():
            digest = c.sha(path)
            require(m["hashes"][slot[k]]==digest,"Artifact hash mismatch: "+slot[k])
            if k in visible:
                public[slot[k]] = digest
        if "reproduce" in visible:
            side = files["reproduce"].with_suffix(".plan.json")
            if side.exists():
                rel = side.relative_to(output).as_posix()
                if rel in m["hashes"]:
                    public[rel] = c.sha(side)
                    require(public[rel]==m["hashes"][rel],"Redraw plan hash mismatch")
        ledger = c.read(files["ledger"])
        ps = ledger["panels"]
        require(ledger["inputs"]==inputs and len(ps)==len(parts) and ledger["dpi"]==dpi,"Ledger metadata")
        doc = svg(files["svg"])
        for j,(p,s) in enumerate(zip(ps,parts)):
            source(c.safe(root,s["source"]),s,p)
            geometry(doc,p,j,len(parts)>1)
            for rule in (case.get("expectations"),plan.get("expectations"),s.get("expectations"),expect):
                if rule:
                    assertions(rule,p)
            total += p["N"]
        require(files["caption"].read_bytes()==caption(ps).encode(),"Caption mismatch")
        if "report" in files:
            require(files["report"].read_bytes()==files["caption"].read_bytes(),"Report mismatch")
        if "summary" in files:
            require(c.read(files["summary"])==ledger,"Summary mismatch")
        if "reproduce" in files:
            require(files["reproduce"].read_bytes()==c.reproducer(plan,inputs).encode(),"Redraw script mismatch")
        png(files["png"],list(map(float,doc.get("viewBox").split()[2:])),dpi)
        pdf(files["pdf"])
    expected = c.receipt(raw,shown,total,public,inputs,case_id=case["case_id"])
    c.check(raw,output,expected,partial,prior=prior)
    return expected

def custom(root,work,output,partial=False,expect=None):
    raw, inputs, files = c.contract(root), c.inventory(root), c.inventory(output)
    result = c.read(output/"result.json") if "result.json" in files else {}
    lock = c.read(work/"inputs.json") if (work/"inputs.json").exists() else result.get("inputs")
    require(inputs==lock,"Inspect before custom drawing to lock inputs")
    require(not expect,"Use standard mode for statistical expectations")
    captions,types = [],set()
    for name in files:
        f = c.safe(output,name)
        ext = f.suffix.lower()
        if ext in (".svg",".pdf",".png"):
            {".svg":svg,".pdf":pdf,".png":png}[ext](f)
            types.add(ext)
        if ext in (".txt",".md") and ("caption" in name.lower() or "图注" in name or name in result.values()):
            captions.append(f.read_text(encoding="utf-8").strip())
    require(types and captions and all(captions),"Missing figure or caption")
    if not partial or result:
        c.check(raw,output,partial=partial)

def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    roots(cli)
    cli.add_argument("--check-custom",action="store_true")
    cli.add_argument("--expectations",type=Path)
    a = cli.parse_args(argv)
    try:
        (custom if a.check_custom else standard)(*directories(a),expect=c.read(a.expectations) if a.expectations else {})
        print("PASS: custom format and contract audit" if a.check_custom else "PASS: sources, geometry, exports and contract")
        return 0
    except Exception as exc:
        print(f"Audit failed: {exc}",file=sys.stderr)
        return 2

if __name__=="__main__":
    sys.exit(main())
