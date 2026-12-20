import React, { useCallback, useEffect, useRef, useState } from "react";

export function docWords(t) {
  return (String(t || "").match(/[A-Za-z0-9][A-Za-z0-9'’.-]*/g) || []).length;
}

export function DocPane({ doc, setDoc, onClose, openOutput }) {
  const [mode, setMode] = useState("preview"); // preview | edit
  const [list, setList] = useState(null);
  const [saveState, setSaveState] = useState(""); // '' | saving | saved | failed
  const bodyRef = useRef(null);
  const stick = useRef(true);
  const timer = useRef(0);
  const pending = useRef(null);
  const writing = Boolean(doc && doc.status === "drafting");

  const flush = useCallback(async () => {
    clearTimeout(timer.current);
    const p = pending.current;
    pending.current = null;
    if (!p || !window.ApexOutputs) return;
    try {
      const r = await window.ApexOutputs.save(p.id, p.content);
      setDoc((d) => (d && d.id === p.id ? { ...d, status: r.status, words: r.words } : d));
      setSaveState("saved");
    } catch {
      setSaveState("failed");
    }
  }, [setDoc]);

  useEffect(() => {
    const el = bodyRef.current;
    if (el && writing && stick.current) el.scrollTop = el.scrollHeight;
  }, [doc && doc.content, writing]);

  useEffect(() => {
    setMode("preview");
    setSaveState("");
    stick.current = true;
    return () => {
      flush();
    };
  }, [doc && doc.id, flush]);

  useEffect(() => {
    if (doc || !window.ApexOutputs) return undefined;
    let live = true;
    window.ApexOutputs.list(40)
      .then((r) => {
        if (live) setList(r.items || []);
      })
      .catch(() => {
        if (live) setList([]);
      });
    return () => {
      live = false;
    };
  }, [doc]);

  const onScroll = (e) => {
    const el = e.currentTarget;
    stick.current = el.scrollHeight - el.scrollTop - el.clientHeight < 80;
  };
  const edit = (v) => {
    setDoc((d) => ({ ...d, content: v }));
    pending.current = { id: doc.id, content: v };
    setSaveState("saving");
    clearTimeout(timer.current);
    timer.current = setTimeout(flush, 1100);
  };
  const stop = () => {
    if (doc && window.ApexOutputs) window.ApexOutputs.stop(doc.id).catch(() => {});
  };
  const download = () => {
    if (doc && window.ApexOutputs) {
      window.ApexOutputs.download(
        doc.id,
        (doc.path || "").split("/").pop() || undefined
      ).catch(() => {});
    }
  };

  if (!doc) {
    return (
      <aside className="docpane" aria-label="Outputs">
        <div className="docpane-head">
          <div className="tt">
            <div className="k">Outputs</div>
            <div className="t">Documents Apex has drafted</div>
            <div className="s">
              <span>13_Command Centre/Outputs</span>
            </div>
          </div>
          <div className="docpane-acts">
            <button type="button" className="dp-btn" onClick={onClose} title="Close">
              Close
            </button>
          </div>
        </div>
        <div className="docpane-body">
          {list === null && <p className="docpane-empty">Loading…</p>}
          {list && list.length === 0 && (
            <p className="docpane-empty">
              Nothing yet. Ask Apex to draft something, for example &ldquo;Draft a content brief
              on this week&rsquo;s TEQSA signals&rdquo;. The document opens here and saves to
              the vault as it writes.
            </p>
          )}
          {list && list.length > 0 && (
            <div className="docpane-list">
              {list.map((it) => (
                <button key={it.id} type="button" onClick={() => openOutput(it.id)}>
                  <span>{it.title}</span>
                  <span className="m">
                    {(it.kind || "document") +
                      " · " +
                      it.status +
                      " · " +
                      (it.words || 0) +
                      " words · " +
                      String(it.updated || it.created || "")
                        .replace("T", " ")
                        .slice(0, 16)}
                  </span>
                </button>
              ))}
            </div>
          )}
        </div>
      </aside>
    );
  }

  const words = writing ? docWords(doc.content) : doc.words || docWords(doc.content);
  const status = writing ? (
    <span className="live">Writing… {words} words</span>
  ) : doc.status === "error" ? (
    <span className="bad">
      {doc.error || "The draft failed."}
      {doc.content ? " What was written is saved." : ""}
    </span>
  ) : doc.status === "partial" ? (
    <span className="bad">Stopped · {words} words saved</span>
  ) : saveState === "saving" ? (
    <span className="live">Saving…</span>
  ) : saveState === "failed" ? (
    <span className="bad">Could not save your edit. It will retry on the next change.</span>
  ) : (
    <span className="ok">Saved · {words} words</span>
  );

  return (
    <aside className="docpane" aria-label={doc.title}>
      <div className="docpane-head">
        <div className="tt">
          <div className="k">
            {doc.kind || "document"}
            {doc.source === "voice" ? " · asked by voice" : ""}
          </div>
          <div className="t" title={doc.title}>
            {doc.title}
          </div>
          <div className="s" aria-live="polite">
            {status}
          </div>
        </div>
        <div className="docpane-acts">
          {writing && (
            <button
              type="button"
              className="dp-btn warn"
              onClick={stop}
              title="Stop writing and keep what exists"
            >
              Stop
            </button>
          )}
          <button
            type="button"
            className={"dp-btn" + (mode === "preview" ? " on" : "")}
            onClick={() => setMode("preview")}
          >
            Preview
          </button>
          <button
            type="button"
            className={"dp-btn" + (mode === "edit" ? " on" : "")}
            onClick={() => setMode("edit")}
            disabled={writing}
            title={writing ? "Editing opens when the draft is finished" : "Edit the markdown"}
          >
            Edit
          </button>
          {doc.obsidian_uri && (
            <a className="dp-btn" href={doc.obsidian_uri} title="Open this note in Obsidian">
              Obsidian
            </a>
          )}
          <button
            type="button"
            className="dp-btn"
            onClick={download}
            disabled={!doc.id}
            title="Download the .md file"
          >
            .md
          </button>
          <button
            type="button"
            className="dp-btn"
            onClick={() => {
              flush();
              setDoc(null);
            }}
            title="All outputs"
          >
            All
          </button>
          <button
            type="button"
            className="dp-btn"
            onClick={() => {
              flush();
              onClose();
            }}
            title="Close"
          >
            Close
          </button>
        </div>
      </div>
      {doc.path && (
        <div className="docpane-path" title={doc.path}>
          {doc.path}
        </div>
      )}
      <div className="docpane-body" ref={bodyRef} onScroll={onScroll}>
        {mode === "edit" ? (
          <textarea
            value={doc.content}
            onChange={(e) => edit(e.target.value)}
            spellCheck={true}
            readOnly={writing}
            aria-label="Markdown"
          />
        ) : (
          <article className="doc-md">
            <div
              dangerouslySetInnerHTML={{
                __html: window.ApexOutputs ? window.ApexOutputs.md(doc.content) : "",
              }}
            />
            {writing && <span className="doc-caret" />}
            {!writing && !doc.content && <p className="docpane-empty">Nothing was written.</p>}
          </article>
        )}
      </div>
    </aside>
  );
}
