/* Photo-room hotspots: invisible click zones over the furniture in
   /desk/library-room.jpg. Zones are percentages of the room container.
   Left band slices -> first 12 panels, right band -> the rest,
   back-wall bands -> shelves (top to bottom), centre -> Jarvis,
   top-centre -> her office, right-ground -> reading by the fire. */
(function () {
  "use strict";
  const ZONES = {
    doorsL:   { left: 2.5,  top: 13, width: 22, height: 33, kind: "doors", fromEnd: false },
    doorsR:   { left: 75.5, top: 13, width: 22, height: 33, kind: "doors", fromEnd: true },
    office:   { left: 43.5, top: 5,  width: 13, height: 28, kind: "office" },
    shelves:  { left: 29,   top: 39, width: 42, height: 37, kind: "shelves" },
    desk:     { left: 37,   top: 67, width: 26, height: 23, kind: "desk" },
    reading:  { left: 78,   top: 55, width: 20, height: 29, kind: "reading" },
  };

  function mk(x, y, w, h, title, onclick, cls) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "hotspot " + (cls || "");
    b.title = title;
    b.setAttribute("aria-label", title);
    b.style.left = x + "%"; b.style.top = y + "%";
    b.style.width = w + "%"; b.style.height = h + "%";
    b.addEventListener("click", onclick);
    return b;
  }

  function build() {
    const host = document.getElementById("hotspots");
    if (!host || host.dataset.built) return;
    host.dataset.built = "1";

    const panels = state.panels || [];
    const shelves = state.shelves || [];
    const leftPanels = panels.slice(0, Math.ceil(panels.length / 2));
    const rightPanels = panels.slice(Math.ceil(panels.length / 2));

    const dl = ZONES.doorsL;
    leftPanels.forEach((p, i) => {
      const w = dl.width / leftPanels.length;
      host.appendChild(mk(dl.left + i * w, dl.top, w, dl.height,
        p.name || p.id, () => openPanelRoom(p.id), "hs-door"));
    });
    const dr = ZONES.doorsR;
    rightPanels.forEach((p, i) => {
      const w = dr.width / rightPanels.length;
      host.appendChild(mk(dr.left + i * w, dr.top, w, dr.height,
        p.name || p.id, () => openPanelRoom(p.id), "hs-door"));
    });

    const o = ZONES.office;
    host.appendChild(mk(o.left, o.top, o.width, o.height,
      "The Librarian's office", () => go("office"), "hs-office"));

    const s = ZONES.shelves;
    shelves.forEach((sh, i) => {
      const h = s.height / shelves.length;
      host.appendChild(mk(s.left, s.top + i * h, s.width, h,
        sh.name || sh.id, () => openShelf(sh), "hs-shelf"));
    });

    const d = ZONES.desk;
    host.appendChild(mk(d.left, d.top, d.width, d.height,
      "Jarvis — concierge desk", () => openChat("jarvis"), "hs-desk"));

    const r = ZONES.reading;
    host.appendChild(mk(r.left, r.top, r.width, r.height,
      "Reading area — by the fire",
      () => openShelf(state.shelves.find((x) => x.id === "conversations") || state.shelves[0]),
      "hs-reading"));
  }

  function whenReady() {
    if (state.panels && state.panels.length && state.shelves && state.shelves.length) build();
    else setTimeout(whenReady, 300);
  }
  whenReady();
})();
