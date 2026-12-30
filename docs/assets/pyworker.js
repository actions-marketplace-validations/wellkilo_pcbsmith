/* pcbsmith playground: Python (Pyodide + pcbsmith) runs in this worker, not in the page.

   The page is where a visitor may type an API key; Pyodide comes from a CDN. Running it here keeps
   that third-party code away from the key -- a worker has no access to the page's inputs, memory or
   localStorage -- and keeps the page responsive while a board is placed or routed. */
"use strict";

let run = null;

async function init({ pyodide, wheelUrl, libUrl }) {
  const base = `https://cdn.jsdelivr.net/pyodide/v${pyodide}/full/`;
  importScripts(base + "pyodide.js");
  const py = await loadPyodide({ indexURL: base });
  await py.loadPackage(["pyyaml", "micropip"]);
  const [lib, whl] = await Promise.all([
    fetch(libUrl).then(r => { if (!r.ok) throw new Error(`kicadlib.json: HTTP ${r.status}`); return r.json(); }),
    fetch(wheelUrl).then(r => { if (!r.ok) throw new Error(`wheel: HTTP ${r.status}`); return r.arrayBuffer(); }),
  ]);
  const FS = py.FS;
  const mk = p => { try { FS.mkdirTree(p); } catch (e) { /* exists */ } };
  mk("/kicad/footprints"); mk("/kicad/symbols");
  for (const [id, text] of Object.entries(lib.footprints)) {
    const [l, n] = id.split(":");
    mk(`/kicad/footprints/${l}.pretty`);
    FS.writeFile(`/kicad/footprints/${l}.pretty/${n}.kicad_mod`, text);
  }
  for (const [l, text] of Object.entries(lib.symbols)) FS.writeFile(`/kicad/symbols/${l}.kicad_sym`, text);
  const wheel = wheelUrl.split("/").pop().split("?")[0];
  FS.writeFile("/tmp/" + wheel, new Uint8Array(whl));
  await py.runPythonAsync(`
import os, micropip
os.environ["PCBSMITH_KICAD_SHARE"] = "/kicad"
await micropip.install("emfs:/tmp/${wheel}", deps=False)
from pcbsmith.playground import run
`);
  run = py.globals.get("run");
  return {
    catalog: py.runPython("from pcbsmith.playground import catalog; catalog()"),
    reference: py.runPython("from pcbsmith.playground import reference; reference()"),
  };
}

self.onmessage = async (e) => {
  const { id, cmd, args } = e.data;
  try {
    let result;
    if (cmd === "init") result = await init(args);
    else if (cmd === "run") result = run(args.spec, !!args.route);
    else throw new Error("unknown command " + cmd);
    self.postMessage({ id, ok: true, result });
  } catch (err) {
    self.postMessage({ id, ok: false, error: String((err && err.message) || err) });
  }
};
