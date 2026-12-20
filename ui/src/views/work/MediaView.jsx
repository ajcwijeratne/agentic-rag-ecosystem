import React, { useEffect, useState } from "react";
import { API } from "../../api.js";
import { MiniStat, ViewHead } from "../../components/Shared.jsx";

function MediaAssetRow({ asset, actionLabel, onAction, onInspect }) {
  const risky = ["unknown", "third_party", "client_confidential"].includes(asset.rights);
  return (
    <div className="kv" style={{ alignItems: "center" }}>
      <span style={{ minWidth: 0 }}>
        <span style={{ fontWeight: 600, color: "var(--ink)" }}>
          {asset.path?.split(/[\\/]/).pop() || asset.asset_id}
        </span>
        <span className="mini" style={{ marginLeft: 8 }}>
          {asset.type} · {asset.project || "no project"}
        </span>
        <div
          className="mini"
          style={{
            marginTop: 2,
            whiteSpace: "nowrap",
            overflow: "hidden",
            textOverflow: "ellipsis",
          }}
        >
          {asset.asset_id}
        </div>
      </span>
      <span style={{ display: "flex", gap: 8, alignItems: "center" }}>
        <span
          className={
            "stag " +
            (asset.status === "ready"
              ? "st-good"
              : asset.status === "failed"
                ? "st-fail"
                : "st-mute")
          }
        >
          {asset.status}
        </span>
        <span className={"stag " + (risky ? "st-warn" : "st-good")}>{asset.rights}</span>
        {onInspect && (
          <button
            type="button"
            onClick={onInspect}
            style={{
              background: "var(--surface-2)",
              border: "1px solid var(--line)",
              color: "var(--muted)",
              borderRadius: 8,
              padding: "6px 10px",
              fontSize: 12,
              fontWeight: 600,
              cursor: "pointer",
            }}
          >
            Inspect
          </button>
        )}
        <button
          type="button"
          onClick={onAction}
          style={{
            background: "var(--surface-2)",
            border: "1px solid var(--line)",
            color: "var(--pine)",
            borderRadius: 8,
            padding: "6px 10px",
            fontSize: 12,
            fontWeight: 600,
            cursor: "pointer",
          }}
        >
          {actionLabel}
        </button>
      </span>
    </div>
  );
}

export function MediaView() {
  const [assets, setAssets] = useState([]);
  const [collections, setCollections] = useState([]);
  const [selected, setSelected] = useState(null);
  const [q, setQ] = useState("");
  const [type, setType] = useState("");
  const [status, setStatus] = useState("");
  const [rights, setRights] = useState("");
  const [newName, setNewName] = useState("");
  const [newProject, setNewProject] = useState("");
  const [toast, setToast] = useState("");
  const [momentAsset, setMomentAsset] = useState(null);
  const [moments, setMoments] = useState([]);

  const loadAssets = () => {
    const p = new URLSearchParams();
    if (q) p.set("q", q);
    if (type) p.set("type", type);
    if (status) p.set("status", status);
    if (rights) p.set("rights", rights);
    window
      .fetch(`${API}/assets?${p}`)
      .then((r) => (r.ok ? r.json() : Promise.reject()))
      .then((d) => setAssets(d.items || []))
      .catch(() => setAssets([]));
  };
  const loadCollections = () =>
    window
      .fetch(`${API}/asset-collections`)
      .then((r) => (r.ok ? r.json() : Promise.reject()))
      .then((d) => setCollections(d.items || []))
      .catch(() => setCollections([]));
  const openCollection = (id) =>
    window
      .fetch(`${API}/asset-collections/${id}`)
      .then((r) => (r.ok ? r.json() : Promise.reject()))
      .then(setSelected)
      .catch(() => setSelected(null));

  useEffect(() => {
    loadAssets();
    loadCollections();
  }, []);

  const createCollection = async () => {
    if (!newName.trim()) {
      setToast("Name the pack first.");
      return;
    }
    try {
      const r = await window.fetch(`${API}/asset-collections`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          name: newName.trim(),
          project: newProject.trim() || null,
          purpose: "media pack",
        }),
      });
      const d = await r.json();
      setSelected(d);
      setNewName("");
      setNewProject("");
      setToast("Pack created");
      loadCollections();
    } catch {
      setToast("Could not create pack");
    }
  };
  const addAsset = async (asset, role = "reference") => {
    if (!selected) {
      setToast("Select a pack first.");
      return;
    }
    try {
      const r = await window.fetch(
        `${API}/asset-collections/${selected.collection_id}/assets`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ asset_id: asset.asset_id, role }),
        }
      );
      setSelected(await r.json());
      setToast("Asset added to pack");
      loadCollections();
    } catch {
      setToast("Could not add asset");
    }
  };
  const removeAsset = async (assetId) => {
    if (!selected) return;
    try {
      const r = await window.fetch(
        `${API}/asset-collections/${selected.collection_id}/assets/${assetId}`,
        { method: "DELETE" }
      );
      setSelected(await r.json());
      setToast("Asset removed");
    } catch {
      setToast("Could not remove asset");
    }
  };
  const archiveSelected = async () => {
    if (!selected) return;
    try {
      const r = await window.fetch(`${API}/asset-collections/${selected.collection_id}`, {
        method: "DELETE",
      });
      setSelected(await r.json());
      setToast("Pack archived");
      loadCollections();
    } catch {
      setToast("Could not archive pack");
    }
  };
  const inspectAsset = async (asset) => {
    setMomentAsset(asset);
    try {
      const r = await window.fetch(`${API}/assets/${asset.asset_id}/moments`);
      const d = await r.json();
      setMoments(d.items || []);
    } catch {
      setMoments([]);
    }
  };
  const ready = selected?.readiness || {};

  return (
    <div className="view-wrap">
      <div className="view-inner" style={{ maxWidth: 1180 }}>
        <ViewHead
          eyebrow="Media assets"
          title="Media library."
          lede="Search multimodal assets, curate them into project packs, and check readiness before production uses them."
        />
        {toast && (
          <div
            className="card"
            role="status"
            aria-live="polite"
            style={{ marginTop: 18, background: "var(--pine-tint)", color: "var(--pine)", fontSize: 13 }}
          >
            {toast}
          </div>
        )}
        <div className="grid-3" style={{ marginTop: 24 }}>
          <div className="card stat">
            <div className="k">Assets</div>
            <div className="v">{assets.length}</div>
            <div className="s">Current filter</div>
          </div>
          <div className="card stat">
            <div className="k">Packs</div>
            <div className="v">{collections.length}</div>
            <div className="s">Media collections</div>
          </div>
          <div className="card stat">
            <div className="k">Selected pack</div>
            <div className="v" style={{ fontSize: 24 }}>
              {selected ? selected.name : "None"}
            </div>
            <div className="s">
              {selected
                ? `${ready.ready || 0}/${ready.total || 0} ready`
                : "Create or select one"}
            </div>
          </div>
        </div>

        <div className="grid-2" style={{ marginTop: 16, alignItems: "start" }}>
          <div className="card">
            <div className="sec-h">
              <span className="t">Collections</span>
              <span className="x">{collections.length}</span>
            </div>
            <div
              style={{
                display: "grid",
                gridTemplateColumns: "1fr 120px auto",
                gap: 8,
                marginBottom: 12,
              }}
            >
              <input
                value={newName}
                onChange={(e) => setNewName(e.target.value)}
                placeholder="New pack name"
                style={{
                  background: "var(--surface-2)",
                  border: "1px solid var(--line)",
                  borderRadius: 8,
                  padding: "8px 9px",
                  fontSize: 12,
                  color: "var(--ink)",
                }}
              />
              <input
                value={newProject}
                onChange={(e) => setNewProject(e.target.value)}
                placeholder="Project"
                style={{
                  background: "var(--surface-2)",
                  border: "1px solid var(--line)",
                  borderRadius: 8,
                  padding: "8px 9px",
                  fontSize: 12,
                  color: "var(--ink)",
                }}
              />
              <button
                type="button"
                onClick={createCollection}
                style={{
                  background: "var(--pine)",
                  border: "none",
                  color: "#fff",
                  borderRadius: 8,
                  padding: "8px 11px",
                  fontSize: 12,
                  fontWeight: 600,
                  cursor: "pointer",
                }}
              >
                Create
              </button>
            </div>
            {(collections || []).map((c) => (
              <div
                key={c.collection_id}
                role="button"
                tabIndex={0}
                onClick={() => openCollection(c.collection_id)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" || e.key === " ") {
                    e.preventDefault();
                    openCollection(c.collection_id);
                  }
                }}
                className="kv"
                style={{ cursor: "pointer", alignItems: "center" }}
              >
                <span>
                  <span style={{ fontWeight: 600 }}>{c.name}</span>
                  <span className="mini" style={{ marginLeft: 8 }}>
                    {c.project || "no project"}
                  </span>
                </span>
                <span
                  className={
                    "stag " +
                    (c.status === "ready"
                      ? "st-good"
                      : c.status === "archived"
                        ? "st-mute"
                        : "st-warn")
                  }
                >
                  {c.status}
                </span>
              </div>
            ))}
          </div>

          <div className="card">
            <div className="sec-h">
              <span className="t">Pack readiness</span>
              <span className="x">{selected?.status || "none"}</span>
            </div>
            {!selected && <div className="mini">Select a collection to inspect readiness.</div>}
            {selected && (
              <>
                <div
                  style={{
                    display: "flex",
                    justifyContent: "space-between",
                    gap: 12,
                    alignItems: "center",
                  }}
                >
                  <div>
                    <div style={{ fontSize: 16, fontWeight: 700, color: "var(--ink)" }}>
                      {selected.name}
                    </div>
                    <div className="mini">
                      {selected.project || "No project"} · {selected.purpose || "No purpose"}
                    </div>
                  </div>
                  <span className={"stag " + (ready.is_ready ? "st-good" : "st-warn")}>
                    {ready.is_ready ? "ready" : "not ready"}
                  </span>
                </div>
                <div className="grid-3" style={{ marginTop: 14 }}>
                  <MiniStat label="Assets" value={ready.total || 0} />
                  <MiniStat
                    label="Rights OK"
                    value={`${ready.rights_ok || 0}/${ready.total || 0}`}
                  />
                  <MiniStat
                    label="Indexed"
                    value={`${ready.indexed || 0}/${ready.total || 0}`}
                  />
                </div>
                {(ready.risky_assets || []).length > 0 && (
                  <div className="sticky" style={{ marginTop: 12 }}>
                    Rights review needed for {(ready.risky_assets || []).length} asset(s).
                  </div>
                )}
                <div style={{ marginTop: 12, display: "flex", gap: 8 }}>
                  <button
                    type="button"
                    onClick={() =>
                      window
                        .fetch(`${API}/asset-collections/${selected.collection_id}`, {
                          method: "PATCH",
                          headers: { "Content-Type": "application/json" },
                          body: JSON.stringify({ status: ready.is_ready ? "ready" : "draft" }),
                        })
                        .then((r) => r.json())
                        .then((d) => {
                          setSelected(d);
                          loadCollections();
                        })
                    }
                    style={{
                      background: "var(--pine)",
                      border: "none",
                      color: "#fff",
                      borderRadius: 8,
                      padding: "7px 11px",
                      fontSize: 12,
                      fontWeight: 600,
                      cursor: "pointer",
                    }}
                  >
                    Sync status
                  </button>
                  <button
                    type="button"
                    onClick={archiveSelected}
                    style={{
                      background: "var(--surface-2)",
                      border: "1px solid var(--line)",
                      color: "var(--muted)",
                      borderRadius: 8,
                      padding: "7px 11px",
                      fontSize: 12,
                      cursor: "pointer",
                    }}
                  >
                    Archive
                  </button>
                </div>
              </>
            )}
          </div>
        </div>

        {selected && (
          <div className="card" style={{ marginTop: 16, padding: "4px 20px" }}>
            <div className="sec-h" style={{ margin: "12px 0" }}>
              <span className="t">Assets in pack</span>
              <span className="x">{(selected.assets || []).length}</span>
            </div>
            {(selected.assets || []).length === 0 && (
              <div className="mini" style={{ paddingBottom: 14 }}>
                No assets in this pack yet.
              </div>
            )}
            {(selected.assets || []).map((a) => (
              <MediaAssetRow
                key={a.asset_id}
                asset={a}
                actionLabel="Remove"
                onAction={() => removeAsset(a.asset_id)}
                onInspect={() => inspectAsset(a)}
              />
            ))}
          </div>
        )}

        {momentAsset && (
          <div className="card" style={{ marginTop: 16 }}>
            <div className="sec-h">
              <span className="t">Asset moments</span>
              <span className="x">{moments.length}</span>
            </div>
            <div style={{ fontSize: 15, fontWeight: 700, color: "var(--ink)" }}>
              {momentAsset.path?.split(/[\\/]/).pop() || momentAsset.asset_id}
            </div>
            <div className="mini" style={{ marginTop: 3 }}>
              {momentAsset.type} · {momentAsset.asset_id}
            </div>
            <div
              style={{
                marginTop: 12,
                display: "flex",
                flexDirection: "column",
                gap: 8,
                maxHeight: 360,
                overflow: "auto",
              }}
            >
              {moments.length === 0 && (
                <div className="mini">No moments recorded for this asset yet.</div>
              )}
              {moments.map((m) => (
                <div key={m.moment_id} className="kv" style={{ alignItems: "start" }}>
                  <span style={{ minWidth: 0 }}>
                    <span className="stag st-mute">{m.kind}</span>
                    <span style={{ marginLeft: 8, fontWeight: 600, color: "var(--ink)" }}>
                      {m.label || "Moment"}
                    </span>
                    {m.t_start !== null && m.t_start !== undefined && (
                      <span className="mini" style={{ marginLeft: 8 }}>
                        {Number(m.t_start).toFixed(1)}s
                        {m.t_end ? `-${Number(m.t_end).toFixed(1)}s` : ""}
                      </span>
                    )}
                    {m.text && (
                      <div className="mini" style={{ marginTop: 4, lineHeight: 1.45, whiteSpace: "normal" }}>
                        {m.text.slice(0, 260)}
                        {m.text.length > 260 ? "..." : ""}
                      </div>
                    )}
                    {m.thumbnail_path && (
                      <div className="mini" style={{ marginTop: 4 }}>
                        {m.thumbnail_path}
                      </div>
                    )}
                  </span>
                </div>
              ))}
            </div>
          </div>
        )}

        <div className="card" style={{ marginTop: 16 }}>
          <div className="sec-h">
            <span className="t">Asset browser</span>
            <span className="x">{assets.length}</span>
          </div>
          <div
            style={{
              display: "grid",
              gridTemplateColumns: "1fr 130px 130px 150px auto",
              gap: 8,
              marginBottom: 12,
            }}
          >
            <input
              value={q}
              onChange={(e) => setQ(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") loadAssets();
              }}
              placeholder="Search tags or transcript text"
              style={{
                background: "var(--surface-2)",
                border: "1px solid var(--line)",
                borderRadius: 8,
                padding: "8px 9px",
                fontSize: 12,
                color: "var(--ink)",
              }}
            />
            <select
              value={type}
              onChange={(e) => setType(e.target.value)}
              style={{
                background: "var(--surface-2)",
                border: "1px solid var(--line)",
                borderRadius: 8,
                padding: "8px 9px",
                fontSize: 12,
                color: "var(--ink)",
              }}
            >
              <option value="">Any type</option>
              {["audio", "video", "image", "slide_deck", "web_page", "document"].map((x) => (
                <option key={x} value={x}>
                  {x}
                </option>
              ))}
            </select>
            <select
              value={status}
              onChange={(e) => setStatus(e.target.value)}
              style={{
                background: "var(--surface-2)",
                border: "1px solid var(--line)",
                borderRadius: 8,
                padding: "8px 9px",
                fontSize: 12,
                color: "var(--ink)",
              }}
            >
              <option value="">Any status</option>
              {["ingesting", "ready", "quarantined", "failed", "archived"].map((x) => (
                <option key={x} value={x}>
                  {x}
                </option>
              ))}
            </select>
            <select
              value={rights}
              onChange={(e) => setRights(e.target.value)}
              style={{
                background: "var(--surface-2)",
                border: "1px solid var(--line)",
                borderRadius: 8,
                padding: "8px 9px",
                fontSize: 12,
                color: "var(--ink)",
              }}
            >
              <option value="">Any rights</option>
              {["owned", "licensed", "client_confidential", "third_party", "unknown"].map((x) => (
                <option key={x} value={x}>
                  {x}
                </option>
              ))}
            </select>
            <button
              type="button"
              onClick={loadAssets}
              style={{
                background: "var(--pine)",
                border: "none",
                color: "#fff",
                borderRadius: 8,
                padding: "8px 12px",
                fontSize: 12,
                fontWeight: 600,
                cursor: "pointer",
              }}
            >
              Search
            </button>
          </div>
          {(assets || []).map((a) => (
            <MediaAssetRow
              key={a.asset_id}
              asset={a}
              actionLabel={selected ? "Add" : "Select pack"}
              onAction={() => addAsset(a)}
              onInspect={() => inspectAsset(a)}
            />
          ))}
          {assets.length === 0 && <div className="mini">No assets match this filter.</div>}
        </div>
      </div>
    </div>
  );
}
