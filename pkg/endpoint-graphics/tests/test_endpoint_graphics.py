import sys; sys.dont_write_bytecode = True

import math, os, re, sqlite3, subprocess, tempfile, unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
try:
    from checks_bio.guard_probes import (BAR, BIOMARKER, GAP, LINE, ROOT, Case, challenge,
                                         mutate, read, snapshot, trace, write)
    from checks_bio.ablation_bench import custom
except ImportError as exc:
    raise ImportError("Tests require the bundled checks_bio probes and benchmark") from exc


class Graphics(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(temp.cleanup)
        self.c = Case(temp.name)
        env = patch.dict(os.environ, {"MPLCONFIGDIR":str(self.c.root/"mpl")})
        env.start()
        self.addCleanup(env.stop)

    def draw(self, plan, data=None):
        if data is not None:
            write(self.c.i / plan["source"], data)
        self.c.build(plan)
        self.c.audit()
        return read(self.c.o / "figure.ledger.json")["panels"][0]

    def test_without_optional_dependencies(self):
        c = self.c
        write(c.i / LINE["source"], GAP)
        with patch.dict(sys.modules,dict(pymupdf=None,fitz=None,resvg_py=None)):
            c.inspect()
            self.draw(LINE)
            for name in ("figure.svg","figure.pdf","figure.png","figure.ledger.json","figure.caption.md","result.json"):
                self.assertTrue((c.o / name).stat().st_size > 0)
            with patch.dict(sys.modules,{"PIL":None}):
                c.audit()

    def test_empty_then_ambiguous_inventory(self):
        c = self.c
        c.inspect()
        self.assertEqual(snapshot(c.i),{})
        write(c.i/"dictionary.md","ND means not detected")
        write(c.i/"x.csv","# assay\nstrain;treatment_dose;group_mean;batch_temp;id\n1;2;0;4;001\n2;3;ND;5;002\n")
        baseline = snapshot(c.i)
        self.assertIn("AMBIGUOUS",c.inspect())
        self.assertEqual(snapshot(c.i),baseline)
        digest = (c.w/"intake_digest.md").read_text("utf8")
        for text in ("group_mean (number)", "id (text)", "ND", "zeros=1", "dictionary.md", "output_contract"):
            self.assertIn(text,digest)
        self.assertFalse(read(c.w/"plan.starter.json")["y"])
        self.draw(dict(kind="scatter",source="x.csv",x="strain",y="treatment_dose"))
        c.build(dict(kind="scatter",source="x.csv",x="id",y="batch_temp"),ok=False)
        p = self.draw(dict(kind="bar",source="x.csv",x="id",y="group_mean"))
        self.assertEqual(p["zeros"],1)

    def test_aliases_cross_directory_and_fallbacks(self):
        c = self.c
        write(c.i/"data.csv","day,group_mean\n1,0\n2,5\n")
        write(c.w/"p.json",dict(FILE="/input/data.csv",CHART_TYPE="TREND",X="day",Y="group_mean",
                                Whiskers="NONE",notes="draft",comment="ignored",subtitle="study"))
        args = ["--inbox",c.i,"--stage",c.w,"--publish",c.o]
        for cmd in (["run","--spec",c.w/"p.json"],["verify"]):
            p = subprocess.run([sys.executable,"-B",ROOT/"figure.py",*cmd,*args],cwd=c.root,capture_output=True)
            self.assertEqual(p.returncode,0,p.stderr)
            self.assertLessEqual(len(p.stdout.splitlines()),25)
        self.assertEqual(read(c.o/"figure.ledger.json")["panels"][0]["spec"]["source"],"data.csv")

    def sqlite_visits(self):
        path = self.c.i/"trial.sqlite"
        with sqlite3.connect(path) as db:
            db.executescript('CREATE TABLE visits(visit INTEGER, v REAL); INSERT INTO visits VALUES(1,0),(2,4),(3,NULL);'
                             'CREATE TABLE notes(k); CREATE VIEW hidden AS SELECT * FROM visits;')
        db.close()
        return path, dict(source=path.name,kind="line",x="visit",y="v")

    def test_empty_sqlite_wal(self):
        path, plan = self.sqlite_visits()
        (self.c.i/(path.name+"-wal")).touch()
        self.assertEqual(self.draw(dict(plan,table="visits"))["N"],2)

    def test_sqlite_checkpoint_and_ordinary_tables_only(self):
        c = self.c
        path, plan = self.sqlite_visits()
        lock = snapshot(c.i)
        self.assertIn("AMBIGUOUS",c.inspect())
        self.assertNotIn("hidden",(c.w/"intake_digest.md").read_text("utf8"))
        c.build(plan,ok=False)
        p = self.draw(dict(plan,relation="visits"))
        self.assertEqual((p["N"],p["zeros"]),(2,1))
        self.assertEqual(snapshot(c.i),lock)
        write(c.i/(path.name+"-wal"),"busy")
        c.build(dict(plan,table="visits"),ok=False)

    def test_tsv_gb18030_semicolon_and_utf16_dates(self):
        c = self.c
        for sep,codec in (("\t","gb18030"),(";","utf-16"),(",","utf-8-sig")):
            text = "# trial\n日期,指标\n2024/04/02,5\n2024-4-1,3\n2024-04-03T00:00:00Z,ND\n"
            (c.i/"x.tsv").write_bytes(text.replace(",",sep).encode(codec))
            p = self.draw(dict(source="x.tsv",kind="line",x="日期",y="指标"))
            self.assertEqual(p["xs"][0],"2024-4-1")
            self.assertEqual(p["excluded"][0]["row"],5)
            self.assertTrue(p["dates"])

    def test_wide_filter_order_exclusion_provenance(self):
        plan = dict(source="assay.csv",kind="line",x="t",y_cols=["a","b"],missing_tokens=["M"],
                    where={"t":{"gt":0,"lt":4},"site":{"ne":"z","in":["x","y"]},"active":{"eq":1},"id":"P"},
                    group_order=["b","a"],x_order=[1,2,3])
        p = self.draw(plan,"t,site,active,id,a,b\n0,x,1,P,2,5\n1,x,1,P,0,5\n2,y,1,P,M,3\n3,x,1,P,7,4\n")
        self.assertEqual((p["raw_rows"],p["filtered"],p["N"],p["zeros"]),(4,1,5,1))
        self.assertEqual(p["groups"],["b","a"])
        self.assertIn([4,"b","b","2"],p["wide_rows"])
        self.assertEqual(p["excluded"],[dict(row=4,column="a",group="a",x="2",value="M",reason="missing:M")])
        for zero in ("0","0.0",0,"-0e3"):
            self.c.build(dict(plan,missing_tokens=[zero]),ok=False)

    def test_missing_x_group_and_supplied_errors(self):
        plan = dict(source="avg.csv",kind="line",x="t",y="m",hue="g",yerr="e")
        p = self.draw(plan,"g,t,m,e\nA,1,4,0.5\n,1,2,1\nA,ND,0,0\nA,2,3,NA\nA,3,0,0.2\n")
        self.assertEqual(p["N"],2)
        self.assertEqual([r["column"] for r in p["excluded"]],["g","t","e"])
        self.assertEqual(p["bands"][0]["errors"],[[1,3.5,4.5],[3,-.2,.2]])

    def test_three_states_shared_grid_and_connect(self):
        plan = dict(LINE,group="arm")
        data = "day,value,arm\n1,0,A\n2,ND,A\n3,6,A\n1,0,B\n3,5,B\n"
        for policy,gaps,ops in (("break_missing",1,"ML"),("break_shared_x",2,"MM"),("connect",0,"ML")):
            p = self.draw(dict(plan,gap_policy=policy),data)
            self.assertEqual((p["sampled_missing"],p["absent"],len(p["gaps"])),([["A","2"]],[["B","2"]],gaps))
            self.assertEqual(trace((self.c.o/"figure.svg").read_text("utf8"),"ep-band-1"),ops)

    def test_reference_intervals_and_singletons(self):
        data = "day,value\n1,1\n1,3\n2,1\n2,ND\n3,3\n3,5\n3,7\n"
        for mode,err in [("sd",math.sqrt(2)),("se",1),("sem",1),("ci95_z",1.96),("ci95",12.706204736)]:
            p = self.draw(dict(LINE,error=mode,allow_partial_error=True),data)
            self.assertAlmostEqual(p["bands"][0]["errors"][0][2]-2,err,7)
            self.assertEqual(len(p["bands"][0]["errors"]),2)
            self.assertIn("n=1",(self.c.o/"figure.caption.md").read_text("utf8"))
            self.assertEqual(read(self.c.o/"figure.ledger.json")["warnings"][0]["code"],"PARTIAL_ERROR")
        write(self.c.i/LINE["source"],GAP)
        self.assertIn("none or strip",self.c.build(dict(LINE,error="sd"),ok=False))

    def test_cjk_grouped_bars_title_and_many_categories(self):
        base = dict(source="x.csv",kind="bar",x="访视",y="指标",group="治疗",show_points=True,y_unit="mg/L")
        data = "访视,治疗,指标\n"+"".join(f"第{i}周,{g},{i+j}\n" for i in range(1,5)
                                      for j,g in enumerate(("安慰剂","低剂量","高剂量")))
        p = self.draw(dict(base,title="不同治疗组随访期间的血清生物标志物浓度"),data)
        self.assertEqual([len(b["bars"]) for b in p["bands"]],[4,4,4])
        self.assertEqual(len({b["bars"][0][0] for b in p["bands"]}),3)
        title = "Follow-up serum biomarker concentration by prespecified treatment and visit"[:75]
        data = "访视,治疗,指标\n"+"".join(f"C{i},A,{i}\n" for i in range(12))
        self.draw(dict(base,title=title,orientation="horizontal"),data)
        self.draw(dict(base,title="W"*75),data)

    def test_box_violin_hist_ecdf_stacked_heatmap(self):
        data = "g,x,y\n"+"".join(f"{g},{x},{j+i+1}\n" for g in "AB" for i,x in enumerate("abc") for j in range(4))
        for kind in ("box","violin","hist","ecdf","stacked","heatmap","strip"):
            with self.subTest(kind=kind):
                p = self.draw(dict(kind=kind,source="s.csv",x="x",y="y",group="g",show_points=True,bins=5),data)
                self.assertEqual(p["N"],24)
                if kind=="box":
                    self.assertEqual(p["bands"][0]["boxes"][0][1:],[1,1.75,2.5,3.25,4])
                if kind=="hist":
                    self.assertEqual(sum(v[3] for v in p["bands"][0]["bars"]),12)
                if kind=="stacked":
                    self.assertEqual(p["bands"][1]["bars"][0][1],2.5)
                if kind=="heatmap":
                    self.assertIn('id="ep-label-1-2"',(self.c.o/"figure.svg").read_text("utf8"))

    def test_annotations_and_log_ols(self):
        for ann in ({"A":"a","B":"b"},[{"a":"A","b":"B","label":"p < 0.01"}]):
            self.draw(dict(BAR,annotations=ann,hlines=[75],vlines=[.5],show_points=True),BIOMARKER)
        p = self.draw(dict(LINE,kind="scatter",fit="ols",xscale="log",yscale="log"),"day,value\n1,3\n2,5\n4,9\n")
        self.assertEqual(p["bands"][0]["ols"],dict(slope=2,intercept=1,r2=1))
        self.c.build(dict(LINE,kind="bar",yscale="log"),ok=False)

    def test_grid_sizes_labels_and_separate_files(self):
        c = self.c
        write(c.i/LINE["source"],GAP)
        write(c.i/BAR["source"],BIOMARKER)
        for parts in ([LINE,BAR],[LINE,BAR,dict(LINE,kind="scatter"),dict(BAR,kind="strip",error="none")]):
            self.draw(dict(panels=parts))
            root = ET.parse(c.o/"figure.svg").getroot()
            w,h = map(float,root.get("viewBox").split()[2:])
            self.assertTrue(w>2*h if len(parts)==2 else .95<w/h<1.5)
            labels = [e.text for e in root.iter() if e.tag.endswith("}text")]
            self.assertTrue(set("ABCD"[:len(parts)])<=set(labels))
        write(c.o/"derived.csv","k,v\n1,4\n")
        c.build(dict(figures=[dict(LINE,name="course"),dict(BAR,name="arms")]))
        c.audit()
        for file in ("derived.csv","course.svg","arms.svg","course.ledger.json","arms.caption.md"):
            self.assertTrue((c.o/file).is_file())

    def test_expectations_and_wrong_task(self):
        c = self.c
        self.draw(dict(LINE,group="arm"),"day,value,arm\n0,0,A\n1,2,A\n2,ND,A\n3,4,A\n4,6,A\n")
        valid = dict(expected_source="followup.csv",expected_columns={"x":"day","y":"value"},
                     expected_groups=["A"],expected_error="none",exact_valid_n=4,min_valid_n=3,
                     require_gap_breaks=True,preserve_measured_zero=True)
        rules = c.w/"rules.json"
        for change in ({},{"require_gap_breaks":[2]},{"require_gap_breaks":[{"x":2,"group":"A"}]}):
            write(rules,{**valid,**change})
            c.audit("--expectations",rules)
        for key,value in dict(expected_source="other.csv",expected_table="wrong",expected_columns=["noise"],
                              expected_groups=["B"],expected_error="sem",exact_valid_n=5,min_valid_n=7,
                              require_gap_breaks=[1],require_zero_baseline=True).items():
            write(rules,{**valid,key:value})
            c.audit("--expectations",rules,ok=False)
        c.build(dict(LINE,group="arm",gap_policy="connect",expectations=valid),ok=False)
        c.audit()

    def test_custom_finalize_and_input_lock(self):
        c = self.c
        custom(c)
        write(c.i/"case.json",{"output_contract":{"summary":{"type":"string","required":True,"minLength":2}}})
        c.audit("--check-custom",ok=False)
        c.inspect()
        c.audit("--check-custom",ok=False)
        file = c.w/"v.json"
        write(file,{"summary":"reviewed"})
        c.cli("finalize","--check-custom","--finalize-values",file)
        c.audit("--check-custom")

    def test_reject_paths_and_input_mutation(self):
        c = self.c
        self.draw(LINE,GAP)
        old = snapshot(c.o)
        for change in (dict(source="../source.csv"),dict(name="../escape"),dict(name="/escape")):
            c.build({**LINE,**change},ok=False)
        self.assertEqual(snapshot(c.o),old)
        write(c.i/"extra.md","new instructions")
        c.audit(ok=False)

    def test_measured_zero_gap_and_rehashed_bridge(self):
        c = self.c
        write(c.i / LINE["source"], GAP)
        c.build(LINE)
        p = read(c.o / "figure.ledger.json")["panels"][0]
        self.assertEqual((p["raw_rows"], p["N"], p["zeros"]), (5, 4, 1))
        self.assertEqual(p["sampled_missing"], [["", "2"]])
        self.assertEqual((p["gaps"], p["absent"]), (p["sampled_missing"], []))
        self.assertEqual(p["bands"][0]["line"], [[0, 0], [1, 5], None, [3, 7], [4, 6]])
        svg = c.o / "figure.svg"
        text = svg.read_text("utf8")
        self.assertEqual(trace(text), "MLML")
        markers = re.search(r'<g id="ep-points-0">(.*?)</g>', text, re.S)[1]
        self.assertEqual(len(re.findall(r"<use\b", markers)), 4)
        bridge = mutate(text, "ep-band-0", "bridge")
        self.assertEqual(trace(bridge), "MLLL")
        challenge(c, svg, bridge)
        c.audit()

    def test_nd_imputation_reverses_difference(self):
        for impute, delta in [(False, 7.40), (True, -6.32)]:
            c = Case(self.c.root / str(impute))
            write(c.i / BAR["source"], BIOMARKER.replace("ND", "0") if impute else BIOMARKER)
            c.build(BAR)
            p = read(c.o / "figure.ledger.json")["panels"][0]
            a, b = p["bands"][0]["stats"]
            self.assertAlmostEqual(b["mean"] - a["mean"], delta, places=2)
            self.assertEqual((p["N"], p["zeros"]), (9 + impute, int(impute)))
            if not impute:
                self.assertEqual(p["n"], {"A": 4, "B": 5})
                self.assertAlmostEqual(a["mean"], 74.90)
                self.assertAlmostEqual(b["mean"], 82.30)
                self.assertEqual(p["excluded"][0]["value"], "ND")
                caption = (c.o / "figure.caption.md").read_text("utf8")
                self.assertRegex(caption, r"raw_rows[^\n]*?= 10")
                for phrase in ("N = 9", "A n=4", "B n=5", "missing:ND",
                               "Group mean differences alone do not establish statistical significance.",
                               "组间均值差异本身不代表统计学显著性。"):
                    self.assertIn(phrase, caption)

    def test_rehashed_bar_bottom_and_error_endpoint(self):
        c = self.c
        write(c.i / BAR["source"], BIOMARKER)
        c.build(BAR)
        svg = c.o / "figure.svg"
        text = svg.read_text("utf8")
        self.assertIn('id="ep-zero"', text)
        for gid, kind in (("ep-bar-0-0", "bar"), ("ep-err-0", "error")):
            with self.subTest(kind=kind):
                challenge(c, svg, mutate(text, gid, kind))
        c.audit()

    def test_rehashed_marker_coordinates(self):
        for kind in ("line", "strip", "scatter"):
            with self.subTest(kind=kind):
                c = Case(self.c.root / kind)
                write(c.i / LINE["source"], GAP)
                c.build(dict(LINE, kind=kind))
                svg = c.o / "figure.svg"
                gid = "ep-points-0" if kind == "line" else "ep-band-0"
                challenge(c, svg, mutate(svg.read_text("utf8"), gid, "point"))
                c.audit()

    def test_rehashed_source_and_caption(self):
        c = self.c
        source = c.i / LINE["source"]
        write(source, GAP)
        c.build(LINE)
        caption = c.o / "figure.caption.md"
        challenge(c, caption, caption.read_text("utf8").replace("N = 4", "N = 9"))
        challenge(c, source, GAP.replace("0,0", "0,1"))
        c.audit()

    def test_custom_vector_and_print_resolution(self):
        import struct, zlib
        c = self.c
        custom(c)
        svg, png = c.o / "figure.svg", c.o / "figure.png"
        text = svg.read_text("utf8")
        write(svg, text.replace("</svg>", '<image width="1" height="1"/></svg>'))
        c.audit("--check-custom", ok=False)
        write(svg, text)
        data = png.read_bytes()
        pos = data.index(b"pHYs")
        low = b"pHYs" + struct.pack(">IIB", 2835, 2835, 1)  # 72 dpi in pixels per metre
        png.write_bytes(data[:pos] + low + struct.pack(">I", zlib.crc32(low)) + data[pos+17:])
        c.audit("--check-custom", ok=False)
        png.write_bytes(data)
        c.audit("--check-custom")

    def test_harbor_receipt(self):
        c = self.c
        write(c.i/"case.json",dict(case_id="trial",output_contract=dict(required_fields=["case_id","status","figure_png"])))
        self.draw(LINE,GAP)
        r = read(c.o/"result.json")
        self.assertEqual((r["case_id"],r["status"],r["output_contract_check"]["needs_agent_mapping"]),("trial","completed",[]))
        self.assertTrue(r["all_present"] and r["contract_valid"])
        self.assertEqual((r["sources"],r["artifacts"],r["provenance"]),(r["inputs"],r["hashes"],r["ledger"]))

    def test_output_prefix(self):
        c, png = self.c, "/app/output/plots/fig.png"
        write(c.i/"output_contract.json",dict(required_files=[png],figure_png={"const":png},figure={"path":png},
              required_artifacts={"png":png},allowed_files=[png,"/app/output/result.json","/app/output/*.ledger.json"]))
        self.draw(LINE,GAP)
        self.assertEqual(read(c.o/"result.json")["figure_png"],"plots/fig.png")

    def test_missing_column_checkpoint(self):
        c, bad = self.c, dict(LINE,y="absent")
        write(c.i/LINE["source"],GAP)
        c.build(bad,ok=False)
        r = read(c.o/"result.json")
        self.assertEqual((r["case_id"],r["status"],r["all_present"],r["contract_valid"]),(c.i.name,"partial",False,False))
        self.assertIn("absent",r["error"])
        self.draw(LINE)
        before = snapshot(c.o)
        c.build(bad,ok=False)
        self.assertEqual(snapshot(c.o),before)

    def test_strict_schema_and_nested_destinations(self):
        c = self.c
        write(c.i / "a.csv", "arm,y\nA,1\nB,2\n")
        paths = {"figure": "plots/fig1.svg", "figure_png": "plots/fig1.png", "figure_pdf": "plots/fig1.pdf",
                 "caption_md": "text/figure.md", "report_md": "text/conclusions.md",
                 "summary_json": "data/stats.json", "ledger_json": "data/records.json"}
        props = {k: {"type": "string"} for k in paths}
        props.update(sample_size={"type": "integer"}, type={"type": "string", "value": "clinical"})
        raw = {"result_schema": {"type": "object", "properties": props, "required": list(props),
                                 "additionalProperties": False},
               "required_artifacts": paths, "allowed_files": ["result.json", *paths.values()]}
        write(c.i / "case.json", {"output_contract": raw})
        c.build({"source": "a.csv", "kind": "bar", "x": "arm", "y": "y", "error": "none"})
        self.assertEqual(read(c.o / "result.json"), dict(paths, sample_size=2, type="clinical"))
        self.assertTrue(all((c.o / p).is_file() for p in paths.values()))
        c.audit()
        write(c.o / "extra.csv", "review\n")
        c.audit(ok=False)

    def test_result_list_and_artifact_descriptors(self):
        c = self.c
        write(c.i / "s.csv", "x,y\n1,0\n2,8\n")
        raw = {"result.json": [{"name": "figure_png", "path": "plots/test.png"}, "caption_txt", "N",
                               {"name": "value", "type": "integer", "value": 99}],
               "required_files": [{"filename": "notes.txt"}, {"path": "result.json"}], "allowed_files": []}
        write(c.i / "output_contract.json", raw)
        write(c.o / "other.csv", "x\n1\n")
        c.build({"source": "s.csv", "kind": "scatter", "x": "x", "y": "y"})
        r = read(c.o / "result.json")
        self.assertEqual([r[k] for k in ("figure_png", "caption_txt", "value", "N")], ["plots/test.png", "notes.txt", 99, 2])
        self.assertEqual((c.o / "other.csv").read_text(), "x\n1\n")
        c.audit()

    def test_finalize_requires_typed_business_values(self):
        c = self.c
        write(c.i / "s.csv", "x,y\n1,0\n2,8\n")
        raw = {"clinical_review": {"required": True, "type": "string", "minLength": 1}, "N": "integer"}
        write(c.i / "case.json", {"output_contract": raw})
        c.build({"source": "s.csv", "kind": "line", "x": "x", "y": "y", "error": "none"})
        receipt, review = c.o / "result.json", c.w / "review.json"
        r = read(receipt)
        self.assertEqual((r["status"],r["all_present"],r["contract_valid"]),("partial",False,False))
        self.assertEqual(r["output_contract_check"]["needs_agent_mapping"], ["clinical_review"])
        before = receipt.read_bytes()
        c.audit(ok=False)
        for payload in ({}, {"clinical_review": 4}, *({"clinical_review": "ok", k: 2}
                        for k in ("n", "sAmPle_Size", "HaShEs", "inputs", "figure_SVG", "sha256", "status", "sources"))):
            write(review, payload)
            c.cli("finalize", "--finalize-values", review, ok=False)
            self.assertEqual(receipt.read_bytes(), before)
        write(review, {"clinical_review": "reviewed"})
        c.cli("finalize", "--finalize-values", review)
        r = read(receipt)
        self.assertEqual((r["clinical_review"],r["status"],r["all_present"],r["contract_valid"]),("reviewed","completed",True,True))
        c.audit()

    def test_readable_locked_redraw_in_empty_directories(self):
        c = self.c
        write(c.i / "s.csv", "x,y\n1,0\n2,8\n3,ND\n4,7\n")
        c.build({"source": "s.csv", "kind": "line", "x": "x", "y": "y", "error": "none"})
        script, fresh = c.o / "reproduce.py", c.w.parent / "redraw"
        self.assertLess(len(script.read_bytes()), 3000)
        self.assertLessEqual(len(script.read_bytes().splitlines()), 50)
        self.assertNotIn(str(ROOT), script.read_text(encoding="utf-8"))
        args = ["--input", c.i, "--work", fresh / "work", "--output", fresh / "release"]
        redraw = [sys.executable, "-B", script, "--toolbox", ROOT, *args]
        for cmd in (redraw, [sys.executable, "-B", ROOT / "audit_figure.py", *args]):
            p = subprocess.run(cmd, cwd=c.w, capture_output=True)
            self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(read(fresh / "release" / "result.json")["N"], 3)
        write(c.i / "s.csv", "x,y\n1,0\n2,9\n3,ND\n4,7\n")
        p = subprocess.run(redraw, cwd=c.w, capture_output=True)
        self.assertNotEqual(p.returncode, 0)
        self.assertIn(b"SHA-256", p.stderr)

    def test_equivalent_visits_and_numeric_sentinels(self):
        data = "day,value\n1,3\n1.0,5\n2,-999.00\n3,0\n4,9\n"
        p = self.draw(LINE,data)
        self.assertEqual(p["bands"][0]["line"],[[1,4],None,[3,0],[4,9]])
        self.assertEqual(p["excluded"][0]["value"],"-999.00")
        p = self.draw(LINE,"day,value\n2024-4-1,2\n2024/04/01,4\n2024-04-02,3\n")
        self.assertEqual([v["n"] for v in p["bands"][0]["stats"]],[2,1])

    def test_multigroup_absence_and_numeric_tokens(self):
        p = self.draw(dict(LINE,series="arm",missing_tokens=[-998]),
                      "day,value,arm\n1,0,A\n2,1,A\n1,-998.0,B\n")
        self.assertEqual((p["N"],p["n"],p["absent"]),(2,{"A":2,"B":0},[["B","2"]]))
        self.assertEqual(p["sampled_missing"],[["B","1"]])

    def test_audit_rejects_parent_transform_and_missing_manifest(self):
        c = self.c
        self.draw(LINE,GAP)
        file = c.o/"figure.svg"
        text = file.read_text("utf8")
        challenge(c,file,text.replace("N = 4","N = 40"),"Wrong SVG N")
        challenge(c,file,text.replace('id="axes_1"','id="axes_1" transform="translate(5,0)"'),"parent")
        (c.w/"manifest.json").unlink()
        c.cli("verify",ok=False)

    def test_tight_whitelist_and_preexisting_required_business_file(self):
        c = self.c
        names = ["result.json","plots/end.png","clinical.csv"]
        write(c.o/"clinical.csv","arm,N\nA,4\n")
        write(c.i/"case.json",{"output_contract":{"result_schema":{"type":"object","additionalProperties":False,
              "properties":{"figure_png":{"type":"string"},"N":{"type":"integer"}},"required":["figure_png","N"]},
              "required_files":names, "allowed_files":names}})
        write(c.i/LINE["source"],GAP)
        c.build(LINE)
        c.audit()
        self.assertEqual({p.relative_to(c.o).as_posix() for p in snapshot(c.o)},set(names))
        self.assertEqual(read(c.o/"result.json"),{"figure_png":"plots/end.png","N":4})
        self.assertTrue((c.w/"evidence"/"figure.svg").exists())

    def test_long_plan_and_zero_baseline_assertion(self):
        c = self.c
        p = self.draw(dict(BAR,notes="details "*400,expectations={"require_zero_baseline":True}),BIOMARKER)
        self.assertEqual(p["N"],9)
        self.assertTrue((c.o/"reproduce.plan.json").exists())
        self.assertLess((c.o/"reproduce.py").stat().st_size,3000)
        self.assertLessEqual(len((c.o/"reproduce.py").read_bytes().splitlines()),50)

    def test_custom_examines_all_exports_and_caption(self):
        c = self.c
        custom(c)
        extra = c.o/"more"/"second.svg"
        write(extra,'<svg><text>label</text><image/></svg>')
        c.audit("--check-custom",ok=False)
        extra.unlink()
        write(c.o/"caption.md"," ")
        c.audit("--check-custom",ok=False)

    def test_twelve_series_and_constant_violin(self):
        data = "day,value,arm\n"+"".join(f"{d},{n+d},G{n}\n" for d in (1,2,3) for n in range(12))
        p = self.draw(dict(LINE,group="arm"),data)
        self.assertEqual(len(p["groups"]),12)
        self.draw(dict(BAR,kind="violin",error="none",show_points=True),"group,value\nA,7\nA,7\nB,3\n")


class Package(unittest.TestCase):
    def test_size_cleanliness_and_encoding(self):
        paths = list(ROOT.rglob("*"))
        self.assertFalse(any(p.is_symlink() or p.name=="__pycache__" or p.suffix in (".pyc",".jsonl") for p in paths))
        files = {p.relative_to(ROOT).as_posix():p.read_bytes() for p in paths if p.is_file()}
        self.assertEqual(set(files)-{"GITHUB_URL.txt"},{"README.md","SKILL.md","SUBMISSION.md","LICENSE.txt","figure.py",
             "audit_figure.py","_plot_core.py","_contract.py","checks_bio/guard_probes.py","checks_bio/ablation_bench.py",
             "tests/__init__.py","tests/test_endpoint_graphics.py"})
        self.assertLess(sum(map(len,files.values())),150000)
        self.assertTrue(85<=len(files["SKILL.md"].splitlines())<=105)
        self.assertLessEqual(sum(len(v.splitlines()) for k,v in files.items() if k.endswith(".py") and "/" not in k),1600)
        for k,b in files.items():
            text = b.decode("utf-8")
            self.assertFalse(text.startswith("\ufeff") or "\r" in text or str(ROOT) in text,k)
            self.assertNotRegex(text,r"(?i)[a-z]:[\\/](?:users|workspaces?[_\d]*)[\\/]")

    def test_help_all_entrypoints(self):
        commands = [[f] for f in ("figure.py","audit_figure.py","checks_bio/guard_probes.py","checks_bio/ablation_bench.py")]
        commands += [["figure.py",cmd] for cmd in ("inspect","run","build","verify","finalize")]
        for cmd in commands:
            p = subprocess.run([sys.executable,"-B",*cmd,"--help"],cwd=ROOT,capture_output=True)
            self.assertEqual(p.returncode,0,p.stderr)
            self.assertLessEqual(len(p.stdout.splitlines()),25)


if __name__=="__main__":
    unittest.main()
