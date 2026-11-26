/* Filas de Creality Cloud y Anycubic Cloud en la página de inicio de OrcaSlicer, debajo de
   la de Bambu Cloud. Las sesiones las maneja el plugin "Nube Creality y Anycubic" a través de
   su servidor local (127.0.0.1:18768). Lo instala inicio/instalar.ps1. */
(function () {
  "use strict";

  var BASE = "http://127.0.0.1:18768";
  var PROVEEDORES = [
    { id: "creality", titulo: "Creality Cloud" },
    { id: "anycubic", titulo: "Anycubic Cloud" }
  ];
  var CLAVE_PLEGADO = "NubeCuentas_Expandida_";
  var ultimoEstado = null;

  function $id(id) { return document.getElementById(id); }

  function pedir(ruta, cuerpo) {
    var opciones = { method: cuerpo ? "POST" : "GET", cache: "no-store" };
    if (cuerpo) {
      opciones.body = JSON.stringify(cuerpo);
      opciones.headers = { "Content-Type": "text/plain" };   // sin preflight
    }
    return fetch(BASE + ruta, opciones).then(function (r) { return r.json(); });
  }

  function estilos() {
    var css = [
      ".NubeSeccion{margin-top:8px;padding-top:6px;border-top:1px solid var(--border-color);}",
      ".NubeCabecera{display:flex;align-items:center;gap:8px;height:28px;padding:0 12px 0 8px;border-radius:6px;",
      "font-size:12px;color:var(--fg-color-label);cursor:pointer;user-select:none;}",
      ".NubeCabecera:hover{color:var(--fg-color-text);}",
      ".NubeCabecera.Expanded .SectionChevron{transform:rotate(90deg);}",
      ".NubePunto{flex:0 0 auto;width:7px;height:7px;border-radius:50%;background-color:var(--icon-color);}",
      ".NubePunto.Online{background-color:var(--main-color-fixed);}",
      ".NubeCuerpo{max-height:0;overflow:hidden;transition:max-height .25s ease;}",
      ".NubeCuerpo.Expanded{max-height:420px;padding-bottom:2px;}",
      ".NubePanel{display:none;padding:4px 10px 8px 10px;font-size:12px;color:var(--fg-color-label);}",
      ".NubePanel.Abierto{display:block;}",
      ".NubePanel ol{margin:4px 0;padding-left:16px;}",
      ".NubePanel li{margin:2px 0;}",
      ".NubePanel input{width:100%;box-sizing:border-box;margin:4px 0;padding:4px 6px;font-size:12px;",
      "border:1px solid var(--border-color);border-radius:4px;background:transparent;color:var(--fg-color-text);}",
      ".NubeBoton{display:inline-block;margin:4px 6px 0 0;padding:3px 10px;border-radius:4px;cursor:pointer;",
      "background:var(--main-color);color:#fff;font-size:12px;}",
      ".NubeBoton.Sec{background:transparent;border:1px solid var(--border-color);color:var(--fg-color-text);}",
      ".NubeBoton.Ocupado{opacity:.5;pointer-events:none;}",
      ".NubeAviso{margin-top:6px;white-space:pre-wrap;color:var(--fg-color-label);}",
      ".NubeAviso:empty{display:none;}",
      ".NubeSinPlugin .AccountSignIn{display:none;}"
    ].join("");
    var nodo = document.createElement("style");
    nodo.id = "NubeCuentasEstilos";
    nodo.textContent = css;
    document.head.appendChild(nodo);
  }

  var CHEVRON_SECCION = '<svg class="SectionChevron" viewBox="0 0 12 12" fill="none" aria-hidden="true">' +
    '<path d="M4.5 2.5L8 6L4.5 9.5" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/></svg>';
  var CHEVRON_FILA = '<svg class="AccountChevron" viewBox="0 0 12 12" fill="none" aria-hidden="true">' +
    '<path d="M3 4.75L6 7.75L9 4.75" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"/></svg>';

  function panelHtml(id) {
    if (id === "creality") {
      return '<div class="NubeSolo SinSesion">Se abre tu navegador para iniciar sesión en Creality.</div>' +
        '<span class="NubeBoton SinSesion" data-accion="creality_entrar">Iniciar sesión</span>' +
        '<span class="NubeBoton Sec ConSesion" data-accion="creality_salir">Cerrar sesión</span>' +
        '<div class="NubeAviso"></div>';
    }
    return '<ol class="SinSesion">' +
      '<li><span class="NubeBoton Sec" data-accion="anycubic_abrir">Abrir Anycubic Cloud</span> e iniciá sesión.</li>' +
      '<li>En esa página apretá <b>F12</b> → <b>Application</b> → <b>Local storage</b> y copiá el valor de <b>XX-Token</b>.</li>' +
      '</ol>' +
      '<input class="SinSesion" type="password" placeholder="Pegá el token de Anycubic Cloud" autocomplete="off">' +
      '<span class="NubeBoton SinSesion" data-accion="anycubic_token">Guardar sesión</span>' +
      '<span class="NubeBoton Sec ConSesion" data-accion="anycubic_salir">Cerrar sesión</span>' +
      '<div class="NubeAviso"></div>';
  }

  function crearSeccion(p) {
    var s = document.createElement("div");
    s.className = "NubeSeccion";
    s.id = "Nube_" + p.id;
    s.innerHTML =
      '<div class="NubeCabecera" tabindex="0" role="button" aria-expanded="false">' + CHEVRON_SECCION +
      '<span class="SectionLabel">' + p.titulo + '</span><span class="NubePunto"></span></div>' +
      '<div class="NubeCuerpo">' +
      '<div class="AccountRow AccountRowCompact" tabindex="0" role="button">' +
      '<span class="AccountAvatar"><img class="AccountAvatarImg" alt="" /></span>' +
      '<span class="AccountText"><span class="AccountName"></span>' +
      '<span class="AccountSecondary">Sin sesión</span></span>' +
      '<span class="AccountSignIn">Iniciar sesión</span>' + CHEVRON_FILA + '</div>' +
      '<div class="NubePanel">' + panelHtml(p.id) + '</div>' +
      '</div>';

    var cabecera = s.querySelector(".NubeCabecera");
    var cuerpo = s.querySelector(".NubeCuerpo");
    var panel = s.querySelector(".NubePanel");
    var expandida = false;
    try { expandida = localStorage.getItem(CLAVE_PLEGADO + p.id) === "1"; } catch (e) {}
    function plegar(abrir, guardar) {
      cuerpo.classList.toggle("Expanded", abrir);
      cabecera.classList.toggle("Expanded", abrir);
      cabecera.setAttribute("aria-expanded", abrir ? "true" : "false");
      if (guardar) { try { localStorage.setItem(CLAVE_PLEGADO + p.id, abrir ? "1" : "0"); } catch (e) {} }
    }
    plegar(expandida, false);
    cabecera.addEventListener("click", function () { plegar(!cuerpo.classList.contains("Expanded"), true); });

    s.querySelector(".AccountRow").addEventListener("click", function () {
      if (s.classList.contains("NubeSinPlugin")) return;
      panel.classList.toggle("Abierto");
    });

    panel.addEventListener("click", function (e) {
      var boton = e.target.closest ? e.target.closest("[data-accion]") : null;
      if (!boton) return;
      var accion = boton.getAttribute("data-accion");
      var ruta = "/" + accion.replace("_", "/");
      var cuerpoPedido = null;
      if (accion === "anycubic_token") {
        var campo = panel.querySelector("input");
        cuerpoPedido = { token: campo.value };
        campo.value = "";
      }
      pedir(ruta, cuerpoPedido).then(pintar).catch(function () { pintar(null); });
    });
    return s;
  }

  function pintar(estado) {
    ultimoEstado = estado;
    PROVEEDORES.forEach(function (p) {
      var s = $id("Nube_" + p.id);
      if (!s) return;
      var fila = s.querySelector(".AccountRow");
      var nombre = estado ? (estado[p.id] || "") : "";
      var conectado = !!nombre;
      s.classList.toggle("NubeSinPlugin", !estado);
      if (!estado) s.querySelector(".NubePanel").classList.remove("Abierto");
      fila.classList.toggle("SignedIn", conectado);
      s.querySelector(".AccountName").textContent = nombre;
      s.querySelector(".AccountName").title = nombre;
      s.querySelector(".AccountSecondary").textContent =
        estado ? "Sin sesión" : "Activá el plugin Nube Creality y Anycubic";
      s.querySelector(".NubePunto").classList.toggle("Online", conectado);
      var aviso = estado && estado.aviso ? (estado.aviso[p.id] || "") : "";
      s.querySelector(".NubeAviso").textContent = aviso;
      Array.prototype.forEach.call(s.querySelectorAll(".SinSesion"), function (n) { n.style.display = conectado ? "none" : ""; });
      Array.prototype.forEach.call(s.querySelectorAll(".ConSesion"), function (n) { n.style.display = conectado ? "" : "none"; });
      Array.prototype.forEach.call(s.querySelectorAll(".NubeBoton"), function (n) {
        n.classList.toggle("Ocupado", !!(estado && estado.ocupado));
      });
    });
  }

  function consultar() {
    pedir("/estado").then(pintar).catch(function () { pintar(null); });
  }

  function iniciar() {
    if ($id("Nube_creality")) return;
    var ancla = $id("BambuCloudSection") || $id("OrcaAccount");
    if (!ancla || !ancla.parentNode) return;
    estilos();
    var siguiente = ancla.nextSibling;
    PROVEEDORES.forEach(function (p) { ancla.parentNode.insertBefore(crearSeccion(p), siguiente); });
    pintar(null);
    consultar();
    setInterval(consultar, 3000);
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", iniciar);
  else iniciar();
})();
