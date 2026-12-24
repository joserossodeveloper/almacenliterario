(() => {
  const raiz = document.documentElement;
  document.getElementById("tema")?.addEventListener("click", () => {
    const oscuro = raiz.dataset.tema ? raiz.dataset.tema === "oscuro" : matchMedia("(prefers-color-scheme: dark)").matches;
    raiz.dataset.tema = oscuro ? "claro" : "oscuro";
    try { localStorage.setItem("tema", raiz.dataset.tema); } catch {}
  });

  // Los menús desplegables se cierran al tocar fuera o con Escape.
  const cerrar = (salvo) => document.querySelectorAll("details.menu[open]").forEach((d) => { if (d !== salvo) d.open = false; });
  document.addEventListener("click", (e) => cerrar(e.target.closest("details.menu")));
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") cerrar(); });

  document.querySelectorAll("[data-enviar]").forEach((s) => s.addEventListener("change", () => s.form.submit()));
  document.querySelectorAll("[data-confirmar]").forEach((f) => f.addEventListener("submit", (e) => { if (!confirm(f.dataset.confirmar)) e.preventDefault(); }));

  // Filtros: géneros de tres estados (nada, incluir, excluir).
  const filtros = document.getElementById("filtros");
  if (filtros) {
    const pintar = (b) => b.setAttribute("aria-label", b.textContent + { si: ", incluido", no: ", excluido", "": "" }[b.dataset.estado]);
    filtros.querySelectorAll(".triples button").forEach((b) => {
      pintar(b);
      b.addEventListener("click", () => { b.dataset.estado = { "": "si", si: "no", no: "" }[b.dataset.estado]; pintar(b); });
    });
    filtros.addEventListener("submit", () => {
      filtros.querySelectorAll(".triples button").forEach((b) => {
        if (!b.dataset.estado) return;
        const i = document.createElement("input");
        i.type = "hidden"; i.name = b.dataset.estado === "si" ? "g" : "gx"; i.value = b.dataset.slug;
        filtros.append(i);
      });
      filtros.querySelectorAll("input, select").forEach((c) => { if (!c.value) c.disabled = true; });
    });
    addEventListener("pageshow", (e) => { if (e.persisted) location.reload(); });
    filtros.querySelector("[data-filtros]").open = matchMedia("(min-width: 900px)").matches;
  }

  // Sugerencias del buscador.
  const caja = document.querySelector("[data-sugerencias]");
  if (caja) {
    const lista = document.createElement("div");
    lista.className = "sugerencias"; lista.hidden = true;
    caja.after(lista);
    let espera, turno = 0;
    const ocultar = () => { turno++; lista.hidden = true; };
    caja.addEventListener("input", () => {
      clearTimeout(espera);
      const q = caja.value.trim();
      if (q.length < 2) return ocultar();
      espera = setTimeout(async () => {
        const mio = ++turno;
        try {
          const r = await fetch(`${caja.dataset.sugerencias}?q=${encodeURIComponent(q)}`);
          const { novelas } = await r.json();
          if (mio !== turno) return;
          lista.replaceChildren(...novelas.map((n) => {
            const a = document.createElement("a"), s = document.createElement("small");
            a.href = n.url; a.textContent = n.titulo; s.textContent = n.origen; a.append(s);
            return a;
          }));
          lista.hidden = !novelas.length;
        } catch { ocultar(); }
      }, 180);
    });
    caja.form.addEventListener("keydown", (e) => {
      if (e.key === "Escape") { ocultar(); caja.focus(); }
      if (e.key !== "ArrowDown" && e.key !== "ArrowUp" || lista.hidden) return;
      e.preventDefault();
      const todo = [caja, ...lista.children], i = todo.indexOf(document.activeElement);
      todo[(i + (e.key === "ArrowDown" ? 1 : -1) + todo.length) % todo.length].focus();
    });
    caja.form.addEventListener("focusout", (e) => { if (!caja.form.contains(e.relatedTarget)) ocultar(); });
  }
})();

// En el móvil el menú se desliza: que se vea la sección actual.
{
  document.querySelectorAll(".pasillos, .pestanas").forEach((nav) => {
    const a = nav.querySelector("[aria-current]");
    if (a) nav.scrollLeft += a.getBoundingClientRect().left - nav.getBoundingClientRect().left - (nav.clientWidth - a.offsetWidth) / 2;
  });
}

// Marcar todas las novelas de la página del estante.
{
  const todas = document.querySelector("[data-marcar-todas]");
  if (todas) {
    todas.closest("label").hidden = false;
    todas.addEventListener("change", () => document.querySelectorAll('input[form="lote"]').forEach((c) => { c.checked = todas.checked; }));
    document.getElementById("lote").addEventListener("submit", (e) => {
      if (e.target.accion.value === "quitar" && !confirm("¿Quitar las marcadas de tu estante? Se pierden su nota y sus apuntes.")) e.preventDefault();
    });
  }
}

// Copiar un código con un toque.
document.querySelectorAll("[data-copiar]").forEach((b) => {
  const caja = b.previousElementSibling;
  b.hidden = false;
  b.addEventListener("click", async () => {
    caja.select();
    try { await navigator.clipboard.writeText(caja.value); } catch { document.execCommand("copy"); }
    b.textContent = "Copiado";
    setTimeout(() => { b.textContent = "Copiar"; }, 2000);
  });
});
