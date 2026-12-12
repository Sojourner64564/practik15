"""Единая точка входа:  python -m pipeline.run_all   (в Docker: docker compose up)

Шаги: корпус -> golden -> роутер -> два кандидата (извлечение + контракт + карантин) -> метрики -> выбор -> отчёт.
"""
from __future__ import annotations
import argparse, csv, hashlib, json, logging, pickle, shutil, sys, time
from collections import Counter
from pathlib import Path

import fitz
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from . import config as C
from .extract_digital import extract_pdfplumber, extract_pymupdf
from .extract_ocr import ocr_grid, ocr_text_cluster, render_gray
from .metrics import cer, table_text, teds
from .router import decide
from .tables import Cell, Table, dense, layout
from .validate import validate

log = logging.getLogger("pipeline")
DEV = dict(cache=None, deadline=None)   # только для разработки: --cache DIR, --budget SEC (по умолчанию выключено)

CANDIDATES = {
    "A_pdfplumber+tess_text": dict(digital=extract_pdfplumber, ocr=ocr_text_cluster,
                                   desc="pdfplumber (lines) + Tesseract по всей странице, ячейки по кластеризации слов"),
    "B_pymupdf+opencv_grid": dict(digital=extract_pymupdf, ocr=ocr_grid,
                                  desc="PyMuPDF find_tables + OpenCV (deskew, линии, объединения) + Tesseract по ячейкам"),
}

PARQUET_SCHEMA = pa.schema([
    ("doc_id", pa.string()), ("source_file", pa.string()), ("page", pa.int32()), ("table_idx", pa.int32()),
    ("row_idx", pa.int32()), ("item_no", pa.int32()), ("name", pa.string()), ("qty", pa.float64()),
    ("price", pa.float64()), ("amount", pa.float64()), ("table_total", pa.float64()),
    ("route", pa.string()), ("extractor", pa.string()), ("confidence", pa.float64())])


def setup_logging():
    C.OUT.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(message)s", "%H:%M:%S")
    for h in (logging.StreamHandler(sys.stdout), logging.FileHandler(C.OUT / "run.log", mode="w", encoding="utf-8")):
        h.setFormatter(fmt); log.addHandler(h)
    log.setLevel(logging.INFO)


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def ensure_corpus():
    man = C.DATA / "manifest.csv"
    if not man.exists() or not any(C.CORPUS.glob("*.pdf")) or not any(C.GOLDEN.glob("*.json")):
        log.info("корпус не найден — генерирую детерминированно (seed=%s)", C.SEED)
        from . import corpus
        corpus.generate()
    m = pd.read_csv(man, keep_default_na=False)
    bad = [f for f, s in m.drop_duplicates("file")[["file", "sha256"]].values if sha(C.CORPUS / f) != s]
    log.info("корпус: %d файлов, контрольные суммы %s", m.file.nunique(), "OK" if not bad else f"РАСХОДЯТСЯ: {bad}")
    return m


def list_pages(manifest: pd.DataFrame):
    pages = []
    for _, r in manifest.iterrows():
        pages.append(dict(doc_id=r.doc_id, path=C.CORPUS / r.file, page=int(r.page), doc_type=r.doc_type, true_route=r.true_route,
                          defect=r.defect, in_golden=int(r.in_golden), synthetic=True))
    for p in sorted(C.REAL.glob("*.pdf")):
        with fitz.open(p) as d:
            for i in range(len(d)):
                pages.append(dict(doc_id=p.stem, path=p, page=i + 1, doc_type="real", true_route="", defect="", in_golden=0, synthetic=False))
    return pages


def run_router(pages):
    rows, cache = [], {}
    for pg in pages:
        d = cache.setdefault(pg["path"], fitz.open(pg["path"]))
        dec = decide(d[pg["page"] - 1])
        rows.append(dict(doc_id=pg["doc_id"], page=pg["page"], doc_type=pg["doc_type"], route=dec.route, reason=dec.reason,
                         n_chars=dec.n_chars, n_images=dec.n_images, img_cover=dec.img_cover, bad_ratio=dec.bad_ratio,
                         true_route=pg["true_route"]))
        log.info("ROUTER %s p%d -> %s (%s; chars=%d, img_cover=%.2f)", pg["doc_id"], pg["page"], dec.route, dec.reason, dec.n_chars, dec.img_cover)
    for d in cache.values():
        d.close()
    df = pd.DataFrame(rows)
    df.to_csv(C.OUT / "router_log.csv", index=False)
    return df


def load_truth(doc_id, page):
    f = C.TRUTH / f"{doc_id}_p{page}.json"
    if not f.exists():
        return None
    return [[Cell(c["text"], c["cs"], c["rs"]) for c in r] for r in json.loads(f.read_text(encoding="utf-8"))["rows"]]


def run_candidate(name, cand, pages, router):
    out = C.OUT / "candidates" / name
    (out / "quarantine").mkdir(parents=True, exist_ok=True)
    rmap = {(r.doc_id, r.page): r for r in router.itertuples()}
    plog, rec_rows, q_rows, tables = [], [], [], {}
    raw_rows = []
    for pg in pages:
        r = rmap[(pg["doc_id"], pg["page"])]
        t0, status, err, tbls = time.time(), "ok", "", []
        cf = DEV["cache"] and Path(DEV["cache"]) / f"{name}__{pg['doc_id']}_p{pg['page']}_{r.route}.pkl"
        if cf and cf.exists():
            tbls, status, err, spent = pickle.loads(cf.read_bytes())
        else:
            if DEV["deadline"] and time.time() > DEV["deadline"]:
                log.info("бюджет времени исчерпан — перезапустите с тем же --cache"); sys.exit(75)
            try:
                tbls = cand["digital"](pg["path"], pg["page"]) if r.route == "parser" else cand["ocr"](render_gray(pg["path"], pg["page"]))
                if not tbls:
                    status = "no_table"
            except Exception as e:  # noqa
                status, err = "error", repr(e)[:200]
            spent = time.time() - t0
            if cf:
                cf.parent.mkdir(parents=True, exist_ok=True); cf.write_bytes(pickle.dumps((tbls, status, err, spent)))
        t0 = time.time() - spent
        tables[(pg["doc_id"], pg["page"])] = tbls
        acc = 0
        for ti, t in enumerate(tbls):
            res = validate(t)
            for r_i, c_i, cell in layout(t.rows)[0]:
                raw_rows.append(dict(doc_id=pg["doc_id"], source_file=Path(pg["path"]).name, page=pg["page"],
                                     table_idx=ti, route=r.route, extractor=t.method, row=r_i, col=c_i,
                                     rowspan=cell.rs, colspan=cell.cs, text=cell.text,
                                     confidence=round(cell.conf, 4), contract_ok=res.ok))
            base = f"{pg['doc_id']}_p{pg['page']}_t{ti}"
            if res.ok:
                acc += 1
                for rec in res.records:
                    rec_rows.append(dict(doc_id=pg["doc_id"], source_file=Path(pg["path"]).name, page=pg["page"], table_idx=ti,
                                         row_idx=rec["row_idx"], item_no=rec["item_no"], name=rec["name"], qty=rec["qty"],
                                         price=rec["price"], amount=rec["amount"], table_total=res.total, route=r.route,
                                         extractor=t.method, confidence=round(rec["confidence"], 4)))
            else:
                g = dense(t.rows)
                with open(out / "quarantine" / f"{base}.csv", "w", newline="", encoding="utf-8-sig") as f:
                    csv.writer(f, delimiter=";").writerows([[x if x is not None else "" for x in row] for row in g])
                (out / "quarantine" / f"{base}.reason.json").write_text(json.dumps(
                    dict(doc_id=pg["doc_id"], page=pg["page"], table_idx=ti, route=r.route, extractor=t.method,
                         confidence=round(t.conf, 4), reasons=[dict(code=c, detail=d) for c, d in res.reasons]),
                    ensure_ascii=False, indent=1), encoding="utf-8")
                for c, d in res.reasons:
                    q_rows.append(dict(doc_id=pg["doc_id"], page=pg["page"], table_idx=ti, route=r.route, reason=c, detail=d))


        plog.append(dict(doc_id=pg["doc_id"], page=pg["page"], route=r.route, status=status, n_tables=len(tbls), n_accepted=acc,
                         seconds=round(time.time() - t0, 2), error=err))
        log.info("[%s] %s p%d route=%s status=%s tables=%d accepted=%d (%.1fs)", name[:1], pg["doc_id"], pg["page"], r.route,
                 status, len(tbls), acc, time.time() - t0)
    df = pd.DataFrame(rec_rows, columns=[f.name for f in PARQUET_SCHEMA])
    pq.write_table(pa.Table.from_pandas(df, schema=PARQUET_SCHEMA, preserve_index=False).replace_schema_metadata(
        {"columns": ",".join(C.SCHEMA_COLUMNS), "candidate": name, "contract": "5 columns; numeric qty/price/amount; sum(amount)==total"}),
        out / "tables.parquet")
    pd.DataFrame(raw_rows, columns=["doc_id", "source_file", "page", "table_idx", "route", "extractor", "row", "col",
                                    "rowspan", "colspan", "text", "confidence", "contract_ok"]).to_parquet(out / "tables_raw.parquet", index=False)
    pd.DataFrame(plog).to_csv(out / "page_log.csv", index=False)
    pd.DataFrame(q_rows, columns=["doc_id", "page", "table_idx", "route", "reason", "detail"]).to_csv(out / "quarantine" / "reasons.csv", index=False)
    return dict(plog=pd.DataFrame(plog), q=pd.DataFrame(q_rows), df=df, tables=tables, seconds=float(sum(p["seconds"] for p in plog)), dir=out)


def eval_golden(res):
    rows = []
    for f in sorted(C.GOLDEN.glob("*.json")):
        g = json.loads(f.read_text(encoding="utf-8"))
        gt = [[Cell(c["text"], c["cs"], c["rs"]) for c in r] for r in g["rows"]]
        tbls = res["tables"].get((g["doc_id"], g["page"]), [])
        pred = max(tbls, key=lambda t: t.n_cells).rows if tbls else []
        rows.append(dict(doc_id=g["doc_id"], page=g["page"], route=g["route"], doc_type=g["doc_type"], merged=int(g["merged"]),
                         CER=cer(table_text(gt), table_text(pred)), TEDS=teds(pred, gt), TEDS_S=teds(pred, gt, True)))
    return pd.DataFrame(rows)


def contract_vs_truth(res, pages):
    """Все синтетические страницы с таблицами: что принял контракт и не прошёл ли брак «молча»."""
    c = Counter()
    for pg in pages:
        gt = load_truth(pg["doc_id"], pg["page"])
        if gt is None:
            continue
        tr = validate(Table(gt))
        tbls = res["tables"].get((pg["doc_id"], pg["page"]), [])
        outs = [validate(t) for t in tbls]
        accepted = [o for o in outs if o.ok]
        key = lambda recs: [(r["item_no"], r["name"], r["qty"], r["price"], r["amount"]) for r in recs]
        if not tr.ok:
            c["truth_defective_pages"] += 1
            c["defective_quarantined" if not accepted else "defective_FALSE_ACCEPT"] += 1
        else:
            c["truth_clean_pages"] += 1
            if not accepted:
                c["clean_quarantined_or_missed"] += 1
            elif key(accepted[0].records) == key(tr.records):
                c["clean_accepted_correct"] += 1
            else:
                c["clean_accepted_SILENT_ERROR"] += 1
    return dict(c)


def summarize(name, res, golden, router, pages):
    pl, g = res["plog"], golden
    by_route = {rt: dict(CER=float(x.CER.mean()), TEDS=float(x.TEDS.mean()), TEDS_S=float(x.TEDS_S.mean()), n=int(len(x)))
                for rt, x in g.groupby("route")}
    merged = g[g.merged == 1]
    n_tbl = int(pl.n_tables.sum())
    n_acc = int(pl.n_accepted.sum())
    return dict(
        golden=dict(CER=float(g.CER.mean()), TEDS=float(g.TEDS.mean()), TEDS_S=float(g.TEDS_S.mean()), n=int(len(g)),
                    by_route=by_route, merged=dict(TEDS=float(merged.TEDS.mean()), TEDS_S=float(merged.TEDS_S.mean()), n=int(len(merged)))),
        pages=dict(total=int(len(pl)), by_route=pl.route.value_counts().to_dict(),
                   by_route_status=pl.groupby(["route", "status"]).size().rename("n").reset_index().to_dict("records")),
        tables=dict(extracted=n_tbl, accepted=n_acc, quarantined=n_tbl - n_acc, rows_in_parquet=int(len(res["df"]))),
        quarantine_reasons=res["q"].reason.value_counts().to_dict() if len(res["q"]) else {},
        contract_vs_truth=contract_vs_truth(res, pages),
        seconds=round(res["seconds"], 1), mean_conf=float(res["df"].confidence.mean()) if len(res["df"]) else None)


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--cache"); ap.add_argument("--budget", type=float)
    a = ap.parse_args()
    DEV["cache"], DEV["deadline"] = a.cache, (time.time() + a.budget if a.budget else None)
    setup_logging()
    for p in C.OUT.iterdir():
        if p.name != "run.log":
            shutil.rmtree(p) if p.is_dir() else p.unlink()
    manifest = ensure_corpus()
    pages = list_pages(manifest)
    router = run_router(pages)
    syn = router[router.true_route != ""]
    router_acc = float((syn.route == syn.true_route).mean())
    log.info("точность роутера на синтетическом корпусе: %.3f", router_acc)
    results, summaries = {}, {}
    for name, cand in CANDIDATES.items():
        log.info("===== кандидат %s: %s", name, cand["desc"])
        results[name] = run_candidate(name, cand, pages, router)
        gold = eval_golden(results[name])
        gold.to_csv(results[name]["dir"] / "golden_eval.csv", index=False)
        summaries[name] = summarize(name, results[name], gold, router, pages)
        log.info("%s golden: CER=%.4f TEDS=%.4f TEDS-S=%.4f", name, summaries[name]["golden"]["CER"], summaries[name]["golden"]["TEDS"],
                 summaries[name]["golden"]["TEDS_S"])
    winner = sorted(summaries, key=lambda n: (-summaries[n]["golden"]["TEDS"], summaries[n]["golden"]["CER"], summaries[n]["seconds"]))[0]
    log.info("ВЫБРАН: %s", winner)
    shutil.copy(results[winner]["dir"] / "tables.parquet", C.OUT / "tables.parquet")
    shutil.copy(results[winner]["dir"] / "tables_raw.parquet", C.OUT / "tables_raw.parquet")

    shutil.copytree(results[winner]["dir"] / "quarantine", C.OUT / "quarantine")
    shutil.copy(results[winner]["dir"] / "page_log.csv", C.OUT / "page_log.csv")
    (C.OUT / "schema.json").write_text(json.dumps({f.name: str(f.type) for f in PARQUET_SCHEMA}, indent=1), encoding="utf-8")
    router_summary = dict(total=int(len(router)), by_route=router.route.value_counts().to_dict(),
                          by_reason=router.reason.value_counts().to_dict(), accuracy_vs_truth=router_acc)
    metrics = dict(winner=winner, router=router_summary, candidates=summaries, corpus=dict(
        docs=int(manifest.doc_id.nunique()), pages=int(len(manifest)), by_type=manifest.drop_duplicates("doc_id").doc_type.value_counts().to_dict()))
    (C.OUT / "metrics.json").write_text(json.dumps(metrics, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    from .report import write_report
    write_report(metrics, C.OUT / "report.md")
    log.info("готово: output/report.md, output/tables.parquet, output/quarantine/")


if __name__ == "__main__":
    main()
