import { useState, useRef, useEffect } from "react";

const IMG = ["png", "jpg", "jpeg", "bmp", "tif", "tiff"];
const OFFICE = ["doc", "docx", "odt", "rtf", "txt", "html", "htm", "xls", "xlsx", "ods", "csv", "ppt", "pptx", "odp"];
const ext = (n) => n.split(".").pop().toLowerCase();
const supported = (n) => ext(n) === "pdf" || OFFICE.includes(ext(n)) || IMG.includes(ext(n));
const suggest = (n) => (ext(n) === "pdf" ? "docx" : "pdf");
const sizeText = (b) => (b > 1048576 ? (b / 1048576).toFixed(1) + " MB" : Math.max(1, Math.round(b / 1024)) + " KB");

function convertFile(file, target, onProgress, onUploaded, dedupe) {
  return new Promise((resolve, reject) => {
    const fd = new FormData();
    fd.append("file", file);
    fd.append("target", target);
    fd.append("dedupe", dedupe ? "1" : "0");
    const x = new XMLHttpRequest();
    x.open("POST", "/api/convert");
    x.responseType = "blob";
    x.upload.onprogress = (e) => e.lengthComputable && onProgress(Math.round((e.loaded / e.total) * 100));
    x.upload.onload = onUploaded;
    x.onload = () => (x.status === 200 ? resolve(x.response) : reject(new Error("Conversion failed (" + x.status + ")")));
    x.onerror = () => reject(new Error("Cannot reach the server. Is the backend running?"));
    x.send(fd);
  });
}

function Report({ it, onToggle }) {
  const r = it.report;
  if (r.loading) return <div className="report muted">Checking this PDF for conversion issues...</div>;
  if (r.failed) return null;
  if (r.error) return <div className="report warn">{r.error}</div>;
  if (!r.warnings) return null;
  const tone = r.score >= 90 ? "good" : r.score >= 70 ? "mid" : "low";
  const busy = it.status === "uploading" || it.status === "converting";
  return (
    <div className="report">
      <div className="score-row">
        <span className={"score " + tone}>{r.score}%</span>
        <span className="score-label">Estimated fidelity &middot; {r.pages} page{r.pages === 1 ? "" : "s"}{r.checked < r.pages ? " (first " + r.checked + " checked)" : ""}</span>
      </div>
      {r.warnings.map((w, i) => <div key={i} className={"note " + w.level}>{w.text}</div>)}
      {r.duplicate_blocks > 0 && (
        <label className="switch">
          <input type="checkbox" checked={!!it.dedupe} disabled={busy} onChange={(e) => onToggle(e.target.checked)} />
          Remove duplicate overlay text when converting
        </label>
      )}
    </div>
  );
}

export default function App() {
  const [items, setItems] = useState([]);
  const [drag, setDrag] = useState(false);
  const [open, setOpen] = useState(null);
  const [theme, setTheme] = useState(window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
  const input = useRef();
  useEffect(() => { document.documentElement.dataset.theme = theme; }, [theme]);

  const patch = (id, p) => setItems((prev) => prev.map((i) => (i.id === id ? { ...i, ...p } : i)));
  const makePreview = async (id, blob, name) => {
    patch(id, { preview: "loading", previewUrl: null });
    try {
      const pdf = await convertFile(new File([blob], name), "pdf", () => {}, () => {}, false);
      patch(id, { preview: "ready", previewUrl: URL.createObjectURL(pdf) });
    } catch (e) { patch(id, { preview: "failed" }); }
  };

  const analyzeItem = async (id, file) => {
    patch(id, { report: { loading: true } });
    try {
      const fd = new FormData();
      fd.append("file", file);
      const r = await fetch("/api/analyze", { method: "POST", body: fd });
      if (!r.ok) throw new Error("status " + r.status);
      const rep = await r.json();
      patch(id, { report: rep, dedupe: (rep.duplicate_blocks || 0) > 0 });
    } catch (e) { patch(id, { report: { failed: true } }); }
  };

  const addFiles = (list) => {
    const added = Array.from(list).map((file) => ({
      id: Math.random().toString(36).slice(2), file, target: suggest(file.name),
      status: supported(file.name) ? "ready" : "error", progress: 0,
      error: supported(file.name) ? "" : "This file type is not supported yet",
      origUrl: URL.createObjectURL(file),
    }));
    setItems((prev) => [...prev, ...added]);
    added.forEach((it) => { if (ext(it.file.name) === "pdf") analyzeItem(it.id, it.file); });
  };

  const run = async (it) => {
    patch(it.id, { status: "uploading", progress: 0, error: "" });
    try {
      const blob = await convertFile(it.file, it.target, (p) => patch(it.id, { progress: p }), () => patch(it.id, { status: "converting" }), it.dedupe);
      const base = it.file.name.replace(/\.[^.]+$/, "");
      patch(it.id, { status: "done", resultUrl: URL.createObjectURL(blob), resultName: base + "." + it.target });
      setOpen(it.id);
      if (it.target === "docx") makePreview(it.id, blob, base + ".docx");
    } catch (e) { patch(it.id, { status: "error", error: e.message }); }
  };

  const convertAll = () => items.filter((i) => !(i.report && i.report.loading)).filter((i) => i.status === "ready" || i.status === "error" && supported(i.file.name)).forEach(run);
  const opts = (it) => (ext(it.file.name) === "pdf" ? [["docx", "Word (.docx)"]] : [["pdf", "PDF"]]);
  const label = { ready: "Ready", uploading: "Uploading", converting: "Converting", done: "Done", error: "Error" };
  const cls = { ready: "ready", uploading: "busy", converting: "busy", done: "done", error: "error" };
  const pending = items.filter((i) => i.status === "ready" && !(i.report && i.report.loading)).length;

  const original = (it) => {
    const e = ext(it.file.name);
    if (e === "pdf") return <iframe src={it.origUrl} title="original" />;
    if (IMG.includes(e)) return <img src={it.origUrl} alt="original" />;
    return <div className="none">No preview for .{e} files.<br />Your file is uploaded as is.</div>;
  };
  const result = (it) =>
    it.target === "pdf" ? <iframe src={it.resultUrl} title="result" /> :
    it.preview === "ready" && it.previewUrl ? <iframe src={it.previewUrl} title="result preview" /> :
    it.preview === "loading" ? <div className="none">Preparing a preview of your Word file...<br />This takes a few seconds.</div> :
    <div className="none">Word file is ready.<br />Download it to open in Word.</div>;

  return (
    <>
      <header>
        <h1>Doc<span>Converter</span></h1>
        <button className="theme" onClick={() => setTheme(theme === "dark" ? "light" : "dark")}>{theme === "dark" ? "Light mode" : "Dark mode"}</button>
      </header>
      <main>
        <div className={"zone" + (drag ? " drag" : "")}
          onClick={() => input.current.click()}
          onDragOver={(e) => { e.preventDefault(); setDrag(true); }}
          onDragLeave={() => setDrag(false)}
          onDrop={(e) => { e.preventDefault(); setDrag(false); addFiles(e.dataTransfer.files); }}>
          <div className="icon">&#128196;</div>
          <h2>Drop your files here</h2>
          <p>or click to browse. Word, Excel, PowerPoint, text, HTML, images and PDF.</p>
          <input ref={input} type="file" multiple hidden onChange={(e) => { addFiles(e.target.files); e.target.value = ""; }} />
        </div>

        {items.length > 0 && (
          <div className="bar">
            <button className="btn" disabled={!pending} onClick={convertAll}>Convert {pending || ""} file{pending === 1 ? "" : "s"}</button>
            <button className="btn ghost" onClick={() => { setItems([]); setOpen(null); }}>Clear all</button>
          </div>
        )}

        {items.map((it) => (
          <div className="card" key={it.id}>
            <div className="row">
              <div className="name">{it.file.name}</div>
              <div className="size">{sizeText(it.file.size)}</div>
              {supported(it.file.name) && (
                <select value={it.target} disabled={it.status !== "ready" && it.status !== "error" && it.status !== "done"} onChange={(e) => patch(it.id, { target: e.target.value })}>
                  {opts(it).map(([v, l]) => <option key={v} value={v}>Convert to {l}</option>)}
                </select>
              )}
              <span className={"badge " + cls[it.status]}>{label[it.status]}</span>
              {it.status === "ready" && <button className="btn" disabled={!!(it.report && it.report.loading)} onClick={() => run(it)}>{it.report && it.report.loading ? "Checking..." : "Convert"}</button>}
              {it.status === "done" && <>
                <a className="btn" href={it.resultUrl} download={it.resultName}>Download</a>
                <button className="btn ghost" onClick={() => setOpen(open === it.id ? null : it.id)}>{open === it.id ? "Hide preview" : "Preview"}</button>
                <button className="btn ghost" onClick={() => run(it)}>Convert again</button>
              </>}
            </div>
            {it.report && <Report it={it} onToggle={(v) => patch(it.id, { dedupe: v })} />}
            {(it.status === "uploading" || it.status === "converting") && (
              <div className={"progress" + (it.status === "converting" ? " busy" : "")}><div style={{ width: it.progress + "%" }} /></div>
            )}
            {it.error && <div className="err">{it.error}</div>}
            {it.status === "done" && open === it.id && (
              <div className="compare">
                <div className="pane"><h4>Original</h4>{original(it)}</div>
                <div className="pane"><h4>Result: {it.resultName}{it.target === "docx" ? " (preview)" : ""}</h4>{result(it)}</div>
              </div>
            )}
          </div>
        ))}
      </main>
    </>
  );
}
