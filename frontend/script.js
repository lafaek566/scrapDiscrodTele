async function loadSpaces() {
  const p = document.getElementById("platform").value;
  const res = await fetch("/api/spaces");
  const data = await res.json();
  const spaces = data[p] || [];
  const spaceEl = document.getElementById("space");
  spaceEl.innerHTML = "";
  for (const s of spaces) {
    const opt = document.createElement("option");
    opt.value = s.subgroups[0]?.id || "";
    opt.text = s.space_name;
    opt.dataset.raw = JSON.stringify(s);
    spaceEl.appendChild(opt);
  }
  populateSubgroups();
}

function pad(n) {
  return n < 10 ? "0" + n : "" + n;
}
function fmt(dt) {
  return (
    dt.getFullYear() +
    "-" +
    pad(dt.getMonth() + 1) +
    "-" +
    pad(dt.getDate()) +
    " " +
    pad(dt.getHours()) +
    ":" +
    pad(dt.getMinutes()) +
    ":" +
    pad(dt.getSeconds())
  );
}

function jakartaNow() {
  // Jakarta is UTC+7
  return new Date(Date.now() + 7 * 3600 * 1000);
}

function applyAutoRange(range) {
  const startEl = document.getElementById("start");
  const endEl = document.getElementById("end");
  if (!range || range === "") return;
  if (range === "all") {
    startEl.value = "";
    endEl.value = "";
    return;
  }
  if (range === "this_month") {
    const now = jakartaNow();
    const start = new Date(now.getFullYear(), now.getMonth(), 1, 0, 0, 0);
    endEl.value = fmt(now);
    startEl.value = fmt(start);
    return;
  }
  const now = jakartaNow();
  let delta = 0;
  if (range === "24h") delta = 24 * 3600 * 1000;
  if (range === "7d") delta = 7 * 24 * 3600 * 1000;
  if (range === "30d") delta = 30 * 24 * 3600 * 1000;
  const start = new Date(now.getTime() - delta);
  start.setHours(0, 0, 0, 0);
  endEl.value = fmt(now);
  startEl.value = fmt(start);
}

function populateSubgroups() {
  const spaceEl = document.getElementById("space");
  const sel = spaceEl.options[spaceEl.selectedIndex];
  const raw = sel ? JSON.parse(sel.dataset.raw) : null;
  const sg = document.getElementById("subgroup");
  sg.innerHTML = "";
  if (!raw) return;
  for (const s of raw.subgroups) {
    const o = document.createElement("option");
    o.value = s.id;
    o.text = s.name;
    sg.appendChild(o);
  }
}

document.getElementById("platform").addEventListener("change", loadSpaces);
document.getElementById("space").addEventListener("change", populateSubgroups);
document
  .getElementById("auto_range")
  .addEventListener("change", (e) => applyAutoRange(e.target.value));

document.getElementById("export").addEventListener("click", async () => {
  const platform = document.getElementById("platform").value;
  const subgroup_id = document.getElementById("subgroup").value;
  const start_date = document.getElementById("start").value;
  const end_date = document.getElementById("end").value;
  const formats = [];
  if (document.getElementById("fmt_csv").checked) formats.push("csv");
  if (document.getElementById("fmt_html").checked) formats.push("html");
  const force_mtproto = document.getElementById("force_mtproto").checked;
  const log = document.getElementById("log");
  log.textContent = `[${new Date().toISOString()}] Status: Sending export request...`;
  const res = await fetch("/api/export", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      platform,
      subgroup_id,
      start_date,
      end_date,
      formats,
      force_mtproto,
    }),
  });
  const j = await res.json();
  if (j.ok) {
    // show files and echoed export_meta (start/end, space/subgroup)
    const meta = j.export_meta || {};
    log.textContent +=
      `\n[${new Date().toISOString()}] Selesai: files created:\n` +
      j.files.join("\n");
    log.textContent += `\nServer-used start_date: ${
      meta.start_date || "<empty>"
    }`;
    log.textContent += `\nServer-used end_date: ${meta.end_date || "<empty>"}`;
    log.textContent += `\nSpace: ${meta.space_name || ""} | SubGroup: ${
      meta.sub_group_name || ""
    } | total_messages: ${meta.total_messages || 0}`;
    if (j.download_url) {
      // clickable link
      const linkId = "download_link";
      let existing = document.getElementById(linkId);
      if (!existing) {
        const a = document.createElement("a");
        a.id = linkId;
        a.textContent = "Download ZIP";
        a.href = j.download_url;
        a.style.display = "block";
        a.style.marginTop = "8px";
        a.target = "_blank";
        document.getElementById("log").appendChild(a);
      } else {
        existing.href = j.download_url;
      }
    }
  } else {
    log.textContent +=
      `\n[${new Date().toISOString()}] Error: ` + (j.error || "unknown");
  }
});

// initial load
loadSpaces();
// apply default auto-range (Last 7 days)
try {
  applyAutoRange(document.getElementById("auto_range").value);
} catch (e) {}
