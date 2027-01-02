"use strict";
const tela = document.getElementById("tela"), aviso = document.getElementById("aviso");
let cfg = null, timer = null, avisoTimer = null;

const esc = s => String(s ?? "").replace(/[&<>"']/g, c => `&#${c.charCodeAt(0)};`);
const $ = (q, el = tela) => el.querySelector(q);

function erro(msg) {
  aviso.textContent = msg; aviso.hidden = false;
  clearTimeout(avisoTimer); avisoTimer = setTimeout(() => aviso.hidden = true, 7000);
}

async function api(path, opts = {}) {
  opts.headers = {"X-TF": "1", ...(opts.json ? {"Content-Type": "application/json"} : {})};
  if (opts.json) opts.body = JSON.stringify(opts.json);
  let r;
  try { r = await fetch("/api/" + path, opts); }
  catch { throw new Error("Sem conexão com o servidor. Confira a internet e tente de novo."); }
  if (r.status === 401 && path !== "entrar") { telaLogin(); throw new Error("Faça login para continuar."); }
  const tipo = r.headers.get("content-type") || "";
  const data = tipo.includes("json") ? await r.json() : await r.blob();
  if (!r.ok) throw new Error(data.erro || "Algo deu errado. Tente de novo.");
  return data;
}

function enviar(pid, tipo, file, onProgress) {
  return new Promise((ok, fail) => {
    if (cfg && file.size > cfg.max_mb * 1048576) return fail(new Error(`"${file.name}" passa de ${cfg.max_mb} MB.`));
    const x = new XMLHttpRequest(), f = new FormData();
    f.append("tipo", tipo); f.append("arquivo", file);
    x.open("POST", `/api/projetos/${pid}/arquivo`);
    x.setRequestHeader("X-TF", "1");
    x.upload.onprogress = e => e.lengthComputable && onProgress(Math.round(100 * e.loaded / e.total));
    x.onload = () => {
      let d = {}; try { d = JSON.parse(x.responseText); } catch {}
      x.status < 300 ? ok(d) : fail(new Error(d.erro || "O envio falhou. Tente de novo."));
    };
    x.onerror = () => fail(new Error("O envio falhou. Mantenha a tela aberta até terminar de enviar."));
    x.send(f);
  });
}

async function enviarVarios(pid, tipo, files, status) {
  let n = 0;
  for (const f of files) {
    n++;
    await enviar(pid, tipo, f, p => status.textContent = `Enviando ${n} de ${files.length}: ${p}%`);
  }
  status.textContent = "";
}

const guard = fn => async (...a) => { try { await fn(...a); } catch (e) { erro(e.message); } };

function telaLogin() {
  clearTimeout(timer);
  document.getElementById("sair").hidden = true;
  tela.innerHTML = `<form class="card"><h2>Entrar</h2>
    <label>Usuário</label><input name="user" autocomplete="username" required>
    <label>Senha</label><input name="password" type="password" autocomplete="current-password" required>
    <button class="primary">Entrar</button></form>`;
  $("form").onsubmit = guard(async e => {
    e.preventDefault();
    await api("entrar", {method: "POST", json: Object.fromEntries(new FormData(e.target))});
    rota();
  });
}

const NOMES = {novo: "Rascunho", na_fila: "Na fila", processando: "Processando", precisa_mp4: "Falta o MP4 do modelo",
  precisa_video: "Aguardando vídeo novo", pronto: "Pronto", erro: "Erro", baixado: "Baixado (original)"};

async function telaInicial() {
  const lista = await api("projetos");
  const feito = p => ["pronto", "baixado"].includes(p.status);
  const prontos = lista.filter(feito), andamento = lista.filter(p => !feito(p));
  const data = p => new Date(p.created * 1000).toLocaleString("pt-BR", {day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit"});
  const item = p => `<div class="card item">
      <a class="item" href="#/p/${p.id}"><img loading="lazy" src="/api/projetos/${p.id}/arquivo/miniatura?v=${p.version}" alt="" onerror="this.removeAttribute('src')">
      <div><b>${esc(p.name)}</b><div class="muted">${data(p)} · ${NOMES[p.status] || p.status}${p.status === "processando" ? ` ${p.progress}%` : ""}</div></div></a>
      ${feito(p) ? `<a class="btn baixar" href="/api/projetos/${p.id}/arquivo/${p.status === "pronto" ? "resultado" : "modelo"}?baixar=1&v=${p.version}" download>Baixar</a>` : ""}</div>`;
  tela.innerHTML = `<div class="card">
      <label>Link do Reel</label><input id="url" type="url" inputmode="url" placeholder="https://www.instagram.com/reel/…">
      <label class="btn">Enviar vídeo novo<input id="files" type="file" accept="video/*,image/*" multiple></label>
      <p class="muted" id="escolhidos">Pode enviar agora ou depois.</p>
      <label>Seu @ do Instagram (opcional)</label><input id="arroba" autocapitalize="off" autocorrect="off" placeholder="@seuperfil" value="${esc(localStorage.getItem("tf_arroba") || "")}">
      <label><input type="checkbox" id="usarArroba" style="width:auto"> Mostrar meu @ neste vídeo</label>
      <button class="primary" id="criar">Criar vídeo</button>
      <button id="soBaixar">Só baixar o vídeo (sem trocar o fundo)</button></div>
    <details id="iaBox" class="card"><summary>Leitura com IA: ${cfg.ia ? "ligada ✅" : "desligada"}</summary>
      <p class="muted">A IA lê os textos em português e escolhe a fonte mais parecida. É paga por uso, na sua conta da Anthropic (platform.claude.com). Imagens do modelo são enviadas para ela.</p>
      <input id="chave" type="password" autocomplete="off" placeholder="Cole a chave (sk-ant-…)">
      <button id="salvarChave">Salvar chave</button>${cfg.ia ? `<button id="tirarChave" class="link">Desligar a IA</button>` : ""}</details>
    ${andamento.length ? `<h2>Em andamento</h2>${andamento.map(item).join("")}` : ""}
    <h2>Meus vídeos</h2>
    ${prontos.slice(0, 10).map(item).join("") || `<p class="muted">Nenhum vídeo pronto ainda.</p>`}
    ${prontos.length > 10 ? `<details><summary>Ver os mais antigos (${prontos.length - 10})</summary>${prontos.slice(10).map(item).join("")}</details>` : ""}`;
  $("#salvarChave").onclick = guard(async e => {
    const chave = $("#chave").value.trim();
    if (!chave) return erro("Cole a chave primeiro.");
    e.target.disabled = true;
    try { await api("ia", {method: "POST", json: {chave}}); rota(); } finally { e.target.disabled = false; }
  });
  if ($("#tirarChave")) $("#tirarChave").onclick = guard(async () => {
    if (!confirm("Desligar a leitura com IA e apagar a chave deste servidor?")) return;
    await api("ia", {method: "POST", json: {chave: ""}}); rota();
  });
  const files = $("#files");
  files.onchange = () => $("#escolhidos").textContent = files.files.length ? `${files.files.length} arquivo(s) escolhido(s).` : "Pode enviar agora ou depois.";
  $("#arroba").oninput = e => $("#usarArroba").checked = !!e.target.value.trim();
  $("#soBaixar").onclick = guard(async e => {
    const url = $("#url").value.trim();
    if (!url) return erro("Cole o link do Reel primeiro.");
    e.target.disabled = true;
    try {
      const p = await api("projetos", {method: "POST", json: {url, so_baixar: true}});
      await api(`projetos/${p.id}/criar`, {method: "POST"});
      location.hash = `#/p/${p.id}`;
    } finally { e.target.disabled = false; }
  });
  $("#criar").onclick = guard(async e => {
    const url = $("#url").value.trim();
    if (!url && !confirm("Sem o link, você terá que enviar o MP4 do modelo. Continuar?")) return;
    const botao = e.target; botao.disabled = true;
    let p;
    try {
      p = await api("projetos", {method: "POST", json: {url}});
      const arroba = $("#arroba").value.trim();
      localStorage.setItem("tf_arroba", arroba);
      if (arroba) await api("projetos/" + p.id, {method: "PUT", json: {handle: {text: arroba, show: $("#usarArroba").checked}}});
      await enviarVarios(p.id, "fundo", [...files.files], $("#escolhidos"));
      await api(`projetos/${p.id}/criar`, {method: "POST"});
    } finally {
      botao.disabled = false;
      if (p) location.hash = `#/p/${p.id}`;
    }
  });
  if (lista.some(p => ["na_fila", "processando"].includes(p.status)) )
    timer = setTimeout(() => { if (!$("#url").value && !files.files.length && !$("#iaBox").open) rota(); }, 5000);
}

function blocoFundos(p) {
  return `<div class="chips">${p.backgrounds.map(b => `<span>${b.kind === "foto" ? "Foto" : "Vídeo"}: ${esc(b.name.slice(0, 22))}
      <button data-del="${b.id}" aria-label="Remover">✕</button></span>`).join("")}</div>
    <label class="btn">Enviar vídeo novo<input data-up="fundo" type="file" accept="video/*,image/*" multiple></label>`;
}

function ligarComuns(p) {
  tela.querySelectorAll("[data-up]").forEach(inp => inp.onchange = guard(async () => {
    if (!inp.files.length) return;
    const st = $("#envio");
    const tipo = inp.dataset.up;
    try { await enviarVarios(p.id, tipo, [...inp.files], st); }
    finally { st.textContent = ""; }
    if (tipo === "fundo" && p.status === "precisa_video") await api(`projetos/${p.id}/criar`, {method: "POST"});
    rota();
  }));
  tela.querySelectorAll("[data-del]").forEach(b => b.onclick = guard(async () => {
    await api(`projetos/${p.id}/fundo/${b.dataset.del}`, {method: "DELETE"}); rota();
  }));
  tela.querySelectorAll("[data-criar]").forEach(b => b.onclick = guard(async () => {
    b.disabled = true; await api(`projetos/${p.id}/criar`, {method: "POST"}); location.hash = `#/p/${p.id}`; rota();
  }));
  tela.querySelectorAll("[data-duplicar]").forEach(b => b.onclick = guard(async () => {
    const n = await api(`projetos/${p.id}/duplicar`, {method: "POST"}); location.hash = `#/p/${n.id}`;
  }));
  tela.querySelectorAll("[data-excluir]").forEach(b => b.onclick = guard(async () => {
    if (!confirm("Excluir este projeto e todos os arquivos dele?")) return;
    await api(`projetos/${p.id}`, {method: "DELETE"}); location.hash = "#/";
  }));
}

async function copiar(texto) {
  try { await navigator.clipboard.writeText(texto); }
  catch {
    const t = document.createElement("textarea"); t.value = texto; document.body.append(t);
    t.select(); document.execCommand("copy"); t.remove();
  }
}

async function telaProjeto(id) {
  const p = await api("projetos/" + id);
  const ocupado = ["na_fila", "processando"].includes(p.status);
  const arq = k => `/api/projetos/${p.id}/arquivo/${k}?v=${p.version}`;
  let html = `<h2>${esc(p.name)}</h2>`;
  if (ocupado) {
    html += `<div class="card"><b>${esc(p.message)}</b><div class="bar"><i style="width:${p.progress}%"></i></div>
      <p class="muted">${p.progress}% · Pode fechar o celular, o trabalho continua no servidor.</p></div>`;
  } else if (!["pronto", "baixado"].includes(p.status)) {
    html += `<div class="card"><b>${esc(p.message || "Projeto salvo")}</b></div>`;
  }
  if (p.status === "precisa_mp4") {
    html += `<div class="card"><p class="muted">Copie o link, abra o SnapInsta, baixe o MP4 e envie aqui.</p>
      ${p.url ? `<button id="copiarLink">Copiar link do Reel</button>` : ""}
      <a class="btn" href="https://snapinsta.to/pt27" target="_blank" rel="noopener noreferrer">Abrir SnapInsta</a>
      <a class="btn" href="https://sssinstagram.com/pt" target="_blank" rel="noopener noreferrer">Abrir outro baixador (reserva)</a>
      <label class="btn primary">Enviar MP4 baixado<input data-up="modelo" type="file" accept="video/mp4,video/*"></label>
      ${p.url ? `<button data-criar>Tentar baixar de novo</button>` : ""}
      <p class="muted">Nesses sites, nunca coloque senha nem instale nada.</p></div>`;
  }
  if (!ocupado && p.analysis?.aviso) html += `<div class="card"><b>${esc(p.analysis.aviso)}</b>
      <p class="muted">Depois de resolver, toque em Ajustar e em "Ler o modelo de novo".</p></div>`;
  else if (p.status === "pronto" && p.analysis?.ia) html += `<p class="muted">Textos lidos com IA.</p>`;
  if (p.status === "baixado") html += `<div class="videos"><div><video src="${arq("modelo")}" controls playsinline preload="metadata"></video>
      <p class="muted">Vídeo original</p></div></div>
    <a class="btn primary" href="${arq("modelo")}&baixar=1" download>Baixar vídeo</a>
    <button id="copiarLegenda">Copiar legenda</button><button id="trocar">Quero trocar o fundo deste vídeo</button>`;
  if (p.status === "pronto" && p.has_result) {
    html += `<div class="videos">
        <div><video src="${arq("resultado")}" controls playsinline preload="metadata"></video><p class="muted">Seu vídeo</p></div>
        <div><video src="${arq("modelo")}" controls playsinline preload="metadata"></video><p class="muted">Modelo</p></div></div>
      <a class="btn primary" href="${arq("resultado")}&baixar=1" download>Baixar vídeo</a>
      <button id="copiarLegenda">Copiar legenda</button>`;
  }
  if (!ocupado) {
    if (p.status === "pronto") html += `<a class="btn" href="#/a/${p.id}">Ajustar</a>`;
    if (p.has_model) html += `<div class="card" style="margin-top:12px"><label>Legenda da publicação</label>
      <textarea id="legenda" rows="4" placeholder="Se a legenda não veio, cole aqui.">${esc(p.caption)}</textarea>
      <button id="salvarLegenda">Salvar legenda</button></div>`;
    if (p.has_model && p.status !== "baixado")
      html += `<a class="btn" href="${arq("modelo")}&baixar=1" download>Baixar o original (sem trocar o fundo)</a>`;
    if (!["pronto", "baixado"].includes(p.status) && !p.only_download) {
      html += `<div class="card">${blocoFundos(p)}<button class="primary" data-criar>${p.status === "erro" ? "Tentar de novo" : "Criar vídeo"}</button></div>`;
    }
    html += `<p class="muted" id="envio"></p><div class="row">
      ${p.has_model ? `<button data-duplicar>Duplicar (outro vídeo)</button>` : ""}<button class="danger" data-excluir>Excluir</button></div>`;
  }
  tela.innerHTML = html;
  ligarComuns(p);
  $("h2").insertAdjacentHTML("afterend", `<button class="link" id="renomear">Mudar o nome</button>`);
  $("#renomear").onclick = guard(async () => {
    const nome = prompt("Nome deste vídeo:", p.name);
    if (!nome || !nome.trim()) return;
    await api("projetos/" + p.id, {method: "PUT", json: {name: nome}});
    rota();
  });
  if (ocupado) $("#renomear").remove();
  if ($("#trocar")) $("#trocar").onclick = guard(async () => {
    await api("projetos/" + p.id, {method: "PUT", json: {only_download: false}});
    rota();
  });
  if ($("#copiarLink")) $("#copiarLink").onclick = async e => { await copiar(p.url); e.target.textContent = "Link copiado"; };
  if ($("#copiarLegenda")) $("#copiarLegenda").onclick = async e => {
    const t = $("#legenda").value;
    if (!t) return erro("Este projeto está sem legenda. Cole no campo abaixo.");
    await copiar(t); e.target.textContent = "Legenda copiada";
  };
  if ($("#salvarLegenda")) $("#salvarLegenda").onclick = guard(async e => {
    await api("projetos/" + p.id, {method: "PUT", json: {caption: $("#legenda").value}});
    p.caption = $("#legenda").value; e.target.textContent = "Salvo";
  });
  if (ocupado) timer = setTimeout(guard(rota), 2000);
}

async function telaAjustes(id) {
  const p = await api("projetos/" + id);
  if (!p.analysis || ["na_fila", "processando"].includes(p.status)) return void (location.hash = `#/p/${id}`);
  const texts = p.analysis.texts, s = p.settings, dur = p.analysis.frames / 30;
  const logo = s.logo, contact = s.contact || {text: "", y: 1680, size: 44};
  const handle = s.handle || {text: localStorage.getItem("tf_arroba") || "", show: false, y: 1560, size: 46};
  let sel = null, marcando = false, previaTimer = null, pedido = 0, urlPrevia = null;
  const campo = (rotulo, k, attrs, v) => `<div><label>${rotulo}</label><input data-k="${k}" ${attrs} value="${esc(v)}"></div>`;
  const opc = (lista, v) => Object.entries(lista).map(([k, n]) => `<option value="${k}" ${k === v ? "selected" : ""}>${n}</option>`).join("");
  const figura = (t, i) => `<details data-i="${i}"><summary>Emoji ${i + 1} (${t.start.toFixed(1)} s)</summary>
    <label><input type="checkbox" data-k="ignored" style="width:auto" ${t.ignored ? "" : "checked"}> Mostrar no vídeo</label>
    <p class="muted">Para mover, abra este item e toque na imagem acima.</p>
    <div class="row">${campo("Início (s)", "start", 'type="number" step="0.1" min="0"', t.start)}${campo("Fim (s)", "end", 'type="number" step="0.1" min="0"', t.end)}</div>
    <div class="row">${campo("Horizontal", "cx", 'type="number" step="10"', Math.round(t.cx))}${campo("Vertical", "cy", 'type="number" step="10"', Math.round(t.cy))}</div>
    ${campo("Tamanho", "size", 'type="range" min="24" max="300"', t.size)}
    <button class="danger" data-apagar="${i}">Apagar emoji</button></details>`;
  const cartao = (t, i) => t.type === "figura" ? figura(t, i) : `<details data-i="${i}"><summary>${t.ignored ? "(ignorado) " : ""}${esc(t.text.slice(0, 40) || "Texto novo")}</summary>
    ${t.reason ? `<p class="muted">Ignorado porque ${esc(t.reason)}.</p>` : ""}
    <label>Texto</label><textarea data-k="text" rows="2">${esc(t.text)}</textarea>
    <label><input type="checkbox" data-k="ignored" style="width:auto" ${t.ignored ? "" : "checked"}> Mostrar no vídeo</label>
    <p class="muted">Para mover, abra este texto e toque na imagem acima.</p>
    <div class="row">${campo("Início (s)", "start", 'type="number" step="0.1" min="0"', t.start)}${campo("Fim (s)", "end", 'type="number" step="0.1" min="0"', t.end)}</div>
    <div class="row">${campo("Horizontal", "cx", 'type="number" step="10"', Math.round(t.cx))}${campo("Vertical", "cy", 'type="number" step="10"', Math.round(t.cy))}</div>
    <label>Fonte</label><select data-k="font">${opc(cfg.fontes, t.font)}</select>
    ${campo("Tamanho", "size", 'type="range" min="16" max="220"', t.size)}
    <div class="row">${campo("Cor", "color", 'type="color"', t.color)}${campo("Contorno", "stroke_color", 'type="color"', t.stroke_color)}</div>
    ${campo("Espessura do contorno", "stroke_w", 'type="range" min="0" max="16"', t.stroke_w)}
    <div class="row">${campo("Cor da tarja", "box_color", 'type="color"', t.box_color)}${campo("Força da tarja", "box_alpha", 'type="range" min="0" max="1" step="0.05"', t.box_alpha)}</div>
    <label>Animação de entrada</label><select data-k="anim">${opc({nenhuma: "Nenhuma", fade: "Surgir", slide: "Deslizar", pop: "Saltar"}, t.anim)}</select>
    <button class="danger" data-apagar="${i}">Apagar texto</button></details>`;

  tela.innerHTML = `<a class="muted" href="#/p/${id}">← Voltar sem gerar</a>
    <div class="palco"><div class="quadro"><img id="previa" alt="Prévia"><div id="marcas"></div></div>
      <input id="tempo" type="range" min="0" max="${(dur - 0.04).toFixed(2)}" step="0.05" value="0.5">
      <div class="row"><span class="muted" id="tlabel"></span><button class="link" id="vermodelo">Ver modelo</button></div></div>
    <h2>Textos</h2><div id="textos"></div><button id="novo">Adicionar texto</button>
    <button id="reler">Ler o modelo de novo</button>
    <p class="muted">Para colocar um emoji à mão, use o teclado de emojis dentro de um texto.</p>
    <h2>Outros ajustes</h2>
    <details><summary>Manter faixa do modelo</summary>
      <p class="muted">Use quando um texto ou logo não ficou bom: marque a área e ela será copiada do modelo.</p>
      <button id="marcar">Marcar área (arraste na imagem)</button><button id="limpar">Remover áreas marcadas</button></details>
    <details><summary>Música</summary>
      <p class="muted">${s.music ? "Usando a música que você enviou." : "Usando o áudio original do modelo."} A duração continua a do original.</p>
      <label class="btn">Trocar música<input data-up="musica" type="file" accept="audio/*,video/*"></label>
      ${s.music ? `<button id="musicaOriginal">Voltar ao áudio original</button>` : ""}</details>
    <details><summary>Enquadrar o fundo</summary>${p.backgrounds.map((b, i) => `<div data-b="${i}"><b>${esc(b.name.slice(0, 30))}</b>
      ${campo("Zoom", "zoom", 'type="range" min="1" max="3" step="0.05"', b.zoom)}
      ${campo("Esquerda ↔ direita", "x", 'type="range" min="0" max="1" step="0.02"', b.x)}
      ${campo("Cima ↕ baixo", "y", 'type="range" min="0" max="1" step="0.02"', b.y)}</div>`).join("")}
      <div style="margin-top:10px">${blocoFundos(p)}</div></details>
    <details><summary>Meu @ do Instagram</summary><div id="arrobaBox">
      <label>Seu @</label><input data-k="text" autocapitalize="off" autocorrect="off" placeholder="@seuperfil" value="${esc(handle.text)}">
      <label><input type="checkbox" data-k="show" style="width:auto" ${handle.show ? "checked" : ""}> Mostrar no vídeo</label>
      ${campo("Altura na tela", "y", 'type="range" min="150" max="1780"', handle.y)}
      ${campo("Tamanho", "size", 'type="range" min="24" max="80"', handle.size)}</div></details>
    <details><summary>Logo e contato</summary>
      <label class="btn">${logo ? "Trocar logo" : "Enviar logo"}<input data-up="logo" type="file" accept="image/*"></label>
      ${logo ? `<div id="logo">${campo("Tamanho", "width", 'type="range" min="60" max="700"', logo.width)}
        ${campo("Posição horizontal", "x", 'type="range" min="0" max="1" step="0.02"', logo.x)}
        ${campo("Posição vertical", "y", 'type="range" min="0" max="1" step="0.02"', logo.y)}
        <button class="danger" id="semLogo">Remover logo</button></div>` : ""}
      <div id="contato"><label>Contato (ex.: WhatsApp)</label><input data-k="text" value="${esc(contact.text)}">
      ${campo("Altura na tela", "y", 'type="range" min="150" max="1780"', contact.y)}
      ${campo("Tamanho", "size", 'type="range" min="24" max="80"', contact.size)}</div></details>
    <p class="muted" id="envio"></p>
    <button class="primary" id="gerar">Gerar de novo</button>`;

  let semLogo = false, semMusica = false;
  const dados = () => ({texts, keep: s.keep, contact, handle, backgrounds: p.backgrounds,
    ...(semLogo ? {logo: null} : logo ? {logo} : {}), ...(semMusica ? {music: null} : {})});
  const salvar = () => api("projetos/" + id, {method: "PUT", json: dados()});
  const marcas = () => $("#marcas").innerHTML = s.keep.map(([x, y, w, h]) =>
    `<div style="left:${x / 10.8}%;top:${y / 19.2}%;width:${w / 10.8}%;height:${h / 19.2}%"></div>`).join("");
  let verModelo = false;
  function previa(espera = 350) {
    clearTimeout(previaTimer);
    previaTimer = setTimeout(guard(async () => {
      const t = +$("#tempo").value, n = ++pedido;
      $("#tlabel").textContent = `${t.toFixed(1)} s de ${dur.toFixed(1)} s${verModelo ? " · modelo" : ""}`;
      const blob = verModelo ? await api(`projetos/${id}/quadro-modelo?t=${t}`)
        : await api(`projetos/${id}/previa`, {method: "POST", json: {...dados(), t}});
      if (n !== pedido || !$("#previa")) return;
      URL.revokeObjectURL(urlPrevia); urlPrevia = URL.createObjectURL(blob); $("#previa").src = urlPrevia;
    }), espera);
  }
  const mostrar = t => { const v = +$("#tempo").value; if (v < t.start || v >= t.end) $("#tempo").value = Math.min(dur - 0.04, t.start + Math.min(1, (t.end - t.start) / 2)); };

  function lista() {
    $("#textos").innerHTML = texts.map(cartao).join("");
    tela.querySelectorAll("#textos details").forEach(d => {
      const t = texts[+d.dataset.i];
      d.ontoggle = () => {
        if (!d.open) { if (sel === t) sel = null; d.classList.remove("sel"); return; }
        tela.querySelectorAll("#textos details").forEach(o => { if (o !== d) o.open = false; });
        sel = t; d.classList.add("sel"); mostrar(t); previa(0);
      };
      d.oninput = e => {
        const k = e.target.dataset.k; if (!k) return;
        if (k === "ignored") t.ignored = !e.target.checked;
        else if (["text", "font", "color", "stroke_color", "box_color", "anim"].includes(k)) t[k] = e.target.value;
        else t[k] = +e.target.value;
        if (k === "box_alpha" && t.box_alpha && !t.box_pad_x) Object.assign(t, {box_pad_x: 24, box_pad_y: 18, box_radius: 18});
        if (k === "anim" && t.anim === "slide" && !t.dx && !t.dy) t.dx = -100;
        previa();
      };
      $("[data-apagar]", d).onclick = () => { texts.splice(+d.dataset.i, 1); sel = null; lista(); previa(0); };
    });
  }
  lista(); marcas();
  $("#novo").onclick = () => {
    const t = +$("#tempo").value;
    texts.push({id: "", text: "Novo texto", cx: 540, cy: 960, size: 64, font: "montserrat-bold", color: "#ffffff",
      stroke_color: "#000000", stroke_w: 5, box_color: "#000000", box_alpha: 0, box_pad_x: 24, box_pad_y: 18,
      box_radius: 18, start: +t.toFixed(1), end: Math.min(dur, +(t + 3).toFixed(1)), anim: "nenhuma", anim_dur: 0.3, dx: 0, dy: 0});
    lista(); $(`#textos details[data-i="${texts.length - 1}"]`).open = true;
  };
  $("#reler").onclick = guard(async () => {
    if (!confirm("Ler o modelo de novo? Os ajustes feitos nos textos serão perdidos.")) return;
    await api(`projetos/${id}/reler`, {method: "POST"}); location.hash = `#/p/${id}`;
  });
  $("#tempo").oninput = () => previa(150);
  $("#vermodelo").onclick = e => { verModelo = !verModelo; e.target.textContent = verModelo ? "Ver meu vídeo" : "Ver modelo"; previa(0); };

  const img = $("#previa");
  const ponto = e => { const r = img.getBoundingClientRect(); return [
    Math.round(Math.min(1, Math.max(0, (e.clientX - r.left) / r.width)) * 1080),
    Math.round(Math.min(1, Math.max(0, (e.clientY - r.top) / r.height)) * 1920)]; };
  let inicio = null;
  img.onpointerdown = e => {
    e.preventDefault();
    if (marcando) { inicio = ponto(e); img.setPointerCapture(e.pointerId); return; }
    if (!sel) return;
    [sel.cx, sel.cy] = ponto(e);
    const d = $(`#textos details[data-i="${texts.indexOf(sel)}"]`);
    $('[data-k="cx"]', d).value = sel.cx; $('[data-k="cy"]', d).value = sel.cy;
    previa(0);
  };
  const area = e => { const [x, y] = ponto(e); return [Math.min(x, inicio[0]), Math.min(y, inicio[1]), Math.abs(x - inicio[0]), Math.abs(y - inicio[1])]; };
  img.onpointermove = e => { if (!inicio) return; const salvo = s.keep; s.keep = [...salvo, area(e)]; marcas(); s.keep = salvo; };
  img.onpointerup = e => {
    if (!inicio) return;
    const r = area(e); inicio = null; marcando = false; $("#marcar").textContent = "Marcar área (arraste na imagem)";
    if (r[2] > 20 && r[3] > 20) s.keep.push(r);
    marcas(); previa(0);
  };
  $("#marcar").onclick = e => { marcando = true; e.target.textContent = "Arraste o dedo sobre a imagem…"; };
  $("#limpar").onclick = () => { s.keep = []; marcas(); previa(0); };

  tela.querySelectorAll("[data-b]").forEach(d => d.oninput = e => { p.backgrounds[+d.dataset.b][e.target.dataset.k] = +e.target.value; previa(); });
  if ($("#logo")) $("#logo").oninput = e => { logo[e.target.dataset.k] = +e.target.value; previa(); };
  $("#arrobaBox").oninput = e => {
    const k = e.target.dataset.k;
    handle[k] = k === "show" ? e.target.checked : k === "text" ? e.target.value : +e.target.value;
    if (k === "text") localStorage.setItem("tf_arroba", handle.text);
    previa();
  };
  $("#contato").oninput = e => { const k = e.target.dataset.k; contact[k] = k === "text" ? e.target.value : +e.target.value; previa(); };
  if ($("#semLogo")) $("#semLogo").onclick = guard(async () => { semLogo = true; await salvar(); rota(); });
  if ($("#musicaOriginal")) $("#musicaOriginal").onclick = guard(async () => { semMusica = true; await salvar(); rota(); });
  ligarComuns(p);
  // antes de enviar ou remover arquivos, salva o que já foi ajustado
  tela.querySelectorAll("[data-up],[data-del]").forEach(el => {
    const ev = el.matches("[data-up]") ? "onchange" : "onclick", original = el[ev];
    el[ev] = guard(async () => { await salvar(); await original(); });
  });
  $("#gerar").onclick = guard(async e => {
    e.target.disabled = true;
    try { await salvar(); await api(`projetos/${id}/criar`, {method: "POST"}); location.hash = `#/p/${id}`; }
    finally { e.target.disabled = false; }
  });
  previa(0);
}

async function rota() {
  clearTimeout(timer);
  try {
    cfg = await api("config");
    document.getElementById("sair").hidden = false;
    aviso.hidden = true;
    const [, tipo, id] = location.hash.split("/");
    if (tipo === "p") await telaProjeto(id);
    else if (tipo === "a") await telaAjustes(id);
    else await telaInicial();
  } catch (e) {
    if (!e.message.startsWith("Faça login")) erro(e.message);
  }
}
document.getElementById("sair").onclick = guard(async () => { await api("sair", {method: "POST"}); telaLogin(); });
addEventListener("hashchange", () => { scrollTo(0, 0); rota(); });
rota();
