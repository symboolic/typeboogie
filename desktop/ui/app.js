// Typeboogie · pannello. Riceve eventi dal motore (note, battiti, battute, stato) e gli invia comandi.
// In Tauri il canale è l'evento "engine" + il comando "engine_send"; nel browser (sviluppo) un ponte SSE locale.
"use strict";

// ------------------------------------------------------------------ canale col motore
const TAURI = window.__TAURI__;
const bridge = {
  send(obj) {
    const line = JSON.stringify(obj);
    if (TAURI) TAURI.core.invoke("engine_send", { line });
    else fetch("/cmd", { method: "POST", body: line });
  },
  listen(fn) {
    if (TAURI) TAURI.event.listen("engine", (e) => fn(e.payload));
    else { const es = new EventSource("/events"); es.onmessage = (e) => fn(e.data); }
  },
};
const send = (cmd, extra = {}) => bridge.send({ cmd, ...extra });
const openUrl = (url) => (TAURI ? TAURI.core.invoke("open_url", { url }) : window.open(url, "_blank"));
if (TAURI) TAURI.event.listen("open-about", () => setMenu("about", true));
const set = (key, value) => send("set", { key, value });

// ------------------------------------------------------------------ stato locale
let S = null;                    // ultimo stato dal motore
let openMenu = null;
let lastNoteAt = 0;
let celebrateUntil = 0, barCount = 0, otherSolo = false;
let barPhase = performance.now(); // istante dell'ultimo battere (per il ballo a tempo)
let beatMs = 600;
let lastStateLine = "";
// tempo del pentagramma: scorre solo mentre la musica suona. Con «Solo mentre scrivo» e base in pausa si ferma
// (rallentando dolcemente) e riparte al primo tasto; con la base spenta scorre finché arrivano note.
let staffT = 0, staffSpeed = 1, staffLast = performance.now(), staffRate = 1, staffPaused = false;
function staffScrolling(now) {
  if (staffPaused) return false;
  return !S || S.playing || (lastNoteAt > 0 && now - lastNoteAt < 2500);
}
function staffNow(now = performance.now()) { return staffT + (now - staffLast) * staffSpeed; }
function tickStaff(now) {
  staffT = staffNow(now); staffLast = now;
  if (lastNoteAt > 0 && now - lastNoteAt < 300) staffRate = 1;   // un tasto annulla il rallentando
  const target = staffScrolling(now) ? staffRate : 0;
  // mentre la base suona la velocità segue esattamente il tempo reale (battute sempre della stessa larghezza);
  // le transizioni morbide servono solo con la base spenta
  if (S && S.playing && target > 0) staffSpeed = target;
  else staffSpeed += (target - staffSpeed) * (target > staffSpeed ? 0.35 : 0.06);
  if (staffPaused) staffSpeed = 0;   // ripartenza rapida, rallentamento morbido
  if (Math.abs(target - staffSpeed) < 0.002) staffSpeed = target;
}
const events = [];               // {kind:'note'|'bar', t, ...}
const lit = new Map();           // pitch -> {who, until}
const COLORS = ["#181519", "#f95c4b", "#2f8f83", "#7a5af8", "#b38f00", "#655f67"];
const whoColor = new Map([["you", COLORS[0]]]);
const OTHERS = COLORS.slice(1);
const colorOfPeer = (who) => { if (!whoColor.has(who)) whoColor.set(who, OTHERS[(whoColor.size - 1) % OTHERS.length]); return whoColor.get(who); };
const colorOf = (who) => (who === "you" ? (CV.you || COLORS[0]) : colorOfPeer(who));
const $ = (id) => document.getElementById(id);
// ---- tema: automatico (segue il sistema), chiaro, scuro — preferenza solo della UI
let theme = localStorage.getItem("kp-theme") || "auto", CV = {};
const mq = window.matchMedia("(prefers-color-scheme: dark)");
function applyTheme() {
  const dark = theme === "dark" || (theme === "auto" && mq.matches);
  document.documentElement.dataset.theme = dark ? "dark" : "light";
  const cs = getComputedStyle(document.documentElement), v = (n) => cs.getPropertyValue(n).trim();
  CV = { staff: v("--staff"), label: v("--staff-label"), labelNow: v("--staff-label-now"), you: v("--text"), text: v("--text"), bg: v("--surface"), coral: "#f95c4b" };
  whoColor.set("you", CV.you);
  if (typeof mascotPoseKey !== "undefined") { mascotPoseKey = ""; document.querySelectorAll("canvas").forEach((c) => (c._k = "")); if (MASCOT.anims) for (const n of Object.keys(MASCOT.anims)) loadMascotSheet(n, "base"); }
}
mq.addEventListener("change", applyTheme);
// testo e attributi HTML: ogni valore che arriva dal motore o dalla rete (nomi di dispositivi, di giocatori…) passa da qui
const esc = (s) => String(s ?? "").replace(/[&<>"'`]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;", "`": "&#96;" }[c]));

// ------------------------------------------------------------------ eventi dal motore
bridge.listen((line) => {
  let ev; try { ev = JSON.parse(line); } catch { return; }
  const now = performance.now();
  if (ev.ev === "state") {
    // lo stato arriva ogni mezzo secondo: si ridisegna solo se è cambiato (beat e bar arrivano a parte)
    const prev = S; S = ev;
    if (prev && ev.playing) { S.beat = prev.beat; S.bar = prev.bar; }   // mentre suona battito e battuta li aggiornano gli eventi "beat"
    if (!ev.playing) staffRate = 1;
    const key = JSON.stringify({ ...ev, beat: 0, bar: 0 });
    if (key === lastStateLine) return;
    lastStateLine = key; render();
  }
  else if (ev.ev === "notes") {
    const hollow = ev.role === "harmony";
    for (const [p, v, dur, delay] of ev.notes) {
      const t = staffNow(now) + delay * 1000;
      events.push({ kind: "note", t, p, who: ev.who, hollow });
      setTimeout(() => lit.set(p, { who: ev.who, soft: hollow, until: performance.now() + Math.max(180, dur * 1000) }), delay * 1000);
    }
    if (ev.who !== "you" && S && S.ensemble) { noteTimes.push(now); while (noteTimes.length && now - noteTimes[0] > 8 * beatMs) noteTimes.shift(); }
    if (ev.who === "you") {
      lastNoteAt = now; noteTimes.push(now); while (noteTimes.length && now - noteTimes[0] > 8 * beatMs) noteTimes.shift();
      if (staffPaused || staffSpeed < 0.05) { staffT = staffNow(now); staffLast = now; staffSpeed = 1; staffRate = 1; }   // riparte a tempo, senza rincorsa
      staffPaused = false;
    }
    trim(staffNow(now));
  } else if (ev.ev === "beat") {
    lastBeatAt = now;
    // il pentagramma segue il tempo reale (rallentando compreso); la scala px/ms resta quella del tempo nominale
    beatMs = S && S.bpm ? 60000 / S.bpm : 60000 / ev.bpm;
    staffRate = S && S.bpm ? Math.min(1, ev.bpm / S.bpm) : 1;
    staffPaused = false;
    if (ev.beat === 0) {
      barCount++;
      if (barCount % 2 === 1) barPhase = now; // retain phase across two bars for Ambient
      if (barCount % 8 === 0 && lastNoteAt > 0 && now - lastNoteAt < 2500) celebrateUntil = now + 2000;
    }
    if (S) { S.beat = ev.beat; S.bar = ev.bar + 1; renderBeat(); }
  } else if (ev.ev === "bar") {
    otherSolo = Boolean(ev.solo && S && ev.solo !== S.settings.player_name);
    events.push({ kind: "bar", t: staffNow(now), label: ev.label, solo: ev.solo });
    trim(staffNow(now));
  } else if (ev.ev === "pause") {
    // la base si è fermata a fine battuta: il pentagramma si ferma esattamente su quella stanghetta,
    // così alla ripresa la battuta successiva parte da lì e lo spazio fra le battute resta regolare
    staffT = staffNow(now); staffLast = now; staffSpeed = 0; staffPaused = true;
    bowUntil = now + 2000;   // la mascotte s'inchina a fine brano
  } else if (ev.ev === "toast") toast(ev.key ? t(ev.key, ev.vars) : ev.text);
});
function trim(now) { while (events.length && now - events[0].t > 40000) events.shift(); }

// ------------------------------------------------------------------ mascotte (sprite Blender, vedi mascot/mascot.json)
const sheets = {};
const mascotPlayer = new MascotPlayer();
mascotPlayer.setAccessories([]);   // la nuova mascotte non ha accessori per genere
const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)');
let MASCOT = { frame:256, cols:12, fps:24, accessories:[], anims:{} };
let noticeUntil = 0, bowUntil = 0; const noteTimes = []; let lastBeatAt = 0;   // istanti delle tue note (ultime 2 battute) per il passo della mascotte
 const appStart = performance.now();
// tema scuro: se il manifest ha la variante «dark» (mascotte color panna), si usano quei fogli, allineati al pixel
// risoluzione delle celle: la più piccola, fra quelle incluse nell'app (mascot/sizes.json), che copre la mascotte grande
// (176 px logici) ai pixel reali dello schermo; la radice del manifest è la 256, le altre stanno in «<px>/»
let mascotSizes = [256], mascotBase = 256, mascotSize = 256;
const MASCOT_CSS_PX = 176;
function pickMascotSize() {
  const need = MASCOT_CSS_PX * (window.devicePixelRatio || 1), sorted = [...mascotSizes].sort((a, b) => a - b);
  return sorted.find((px) => px >= need) || sorted[sorted.length - 1];
}
function applyMascotSize() {
  const px = pickMascotSize();
  if (px === mascotSize && MASCOT.frame === px) return;
  mascotSize = px; MASCOT.frame = px; mascotPoseKey = '';
  for (const key of Object.keys(sheets)) delete sheets[key];
  for (const name of Object.keys(MASCOT.anims || {})) loadMascotSheet(name, 'base');   // precarica tutte le azioni alla nuova risoluzione
}
const sizeEntry = () => (mascotSize !== mascotBase && MASCOT.sizes ? MASCOT.sizes[String(mascotSize)] : null);
const mascotDir = () => {
  const dark = document.documentElement.dataset.theme === 'dark', sz = sizeEntry();
  const variants = sz ? sz.variants : MASCOT.variants;
  if (dark && variants && variants.dark) return variants.dark.path;
  return sz ? sz.path : '';
};
function loadMascotSheet(name, layer) {
  const dir = mascotDir(), key = `${dir}${name}-${layer}`;
  if (sheets[key]) return sheets[key];
  const img = new Image(); img.decoding = 'async'; img.src = `mascot/${dir}${(MASCOT.anims[name] || {}).sheet || name + '.webp'}`;
  img.ready = false; img.decode().then(() => { img.ready = true; }, () => {});
  sheets[key] = img; return img;
}
let mascotParts = ['base'];
// un'azione si mostra solo quando tutti i suoi fogli (corpo + accessori) sono decodificati: niente fotogrammi vuoti
function mascotReady(name) { return mascotParts.every(part => loadMascotSheet(name, part).ready); }
fetch('mascot/sizes.json').then(r => (r.ok ? r.json() : [256])).catch(() => [256]).then((list) => { mascotSizes = list; })
.then(() => fetch('mascot/manifest.json')).then(r => { if(!r.ok) throw new Error('Mascot manifest'); return r.json(); }).then(m => {
  // transizioni (hub): i clip diventano pseudo-azioni «~out:<azione>:<k>» e «~in:<azione>», fogli in transitions/
  const T = m.transitions;
  if (T && T.mode === 'hub') {
    for (const [name, list] of Object.entries(T.out || {})) for (const e of list) if (e.frames > 0 && e.sheet) m.anims[`~out:${name}:${e.from}`] = { sheet: `transitions/${e.sheet}`, frames: e.frames };
    for (const [name, e] of Object.entries(T.in || {})) if (e.frames > 0 && e.sheet) m.anims[`~in:${name}`] = { sheet: `transitions/${e.sheet}`, frames: e.frames };
  }
  mascotBase = m.frame || 256; mascotSizes = mascotSizes.filter((px) => px === mascotBase || (m.sizes && m.sizes[String(px)]));
  if (!mascotSizes.length) mascotSizes = [mascotBase];
  MASCOT=m; mascotSize = 0; mascotDpr = window.devicePixelRatio; applyMascotSize();
}).catch(err => console.warn('Mascot assets unavailable',err));
// buffer di composizione alla risoluzione nativa dei fogli (MASCOT.frame): nessun ridimensionamento finché non si disegna sulla tela
const mascotBuf = [0, 1, 2, 3].map(() => document.createElement('canvas'));
function composeMascot(buf, name, frame, parts) {
  const fs=MASCOT.frame; if(buf.width!==fs) buf.width=buf.height=fs;
  const a=MASCOT.anims[name], g=buf.getContext('2d'); g.clearRect(0,0,fs,fs); if(!a) return;
  const f=((frame%a.frames)+a.frames)%a.frames;
  for(const part of parts) {
    const img=loadMascotSheet(name,part);
    if(img.ready) g.drawImage(img,(f%MASCOT.cols)*fs,Math.floor(f/MASCOT.cols)*fs,fs,fs,0,0,fs,fs);
  }
}
let mascotPoseKey = '';
let mascotDpr = 0;
function drawMascot(canvas, pose) {
  if (window.devicePixelRatio !== mascotDpr) { mascotDpr = window.devicePixelRatio; if (MASCOT.anims && Object.keys(MASCOT.anims).length) applyMascotSize(); }   // finestra spostata su uno schermo con scala diversa
  const parts=['base',...pose.accessories], dark=document.documentElement.dataset.theme==='dark';
  const key=`${pose.name}|${pose.frame}|${pose.previous}|${pose.previousFrame}|${pose.mix.toFixed(3)}|${parts}`;
  if(key!==mascotPoseKey) {   // composizione una volta per fotogramma, poi copiata su tutte le tele
    mascotPoseKey=key;
    const fs=MASCOT.frame; if(mascotBuf[2].width!==fs) mascotBuf[2].width=mascotBuf[2].height=fs;
    const out=mascotBuf[2].getContext('2d'); out.clearRect(0,0,fs,fs);
    composeMascot(mascotBuf[0],pose.name,pose.frame,parts);
    if(pose.previous) {
      // dissolvenza vera: somma pesata dei due fotogrammi (premoltiplicati), mai semitrasparente dove entrambi sono pieni
      composeMascot(mascotBuf[1],pose.previous,pose.previousFrame,parts);
      out.globalAlpha=1-pose.mix; out.drawImage(mascotBuf[1],0,0);
      out.globalCompositeOperation='lighter'; out.globalAlpha=pose.mix; out.drawImage(mascotBuf[0],0,0);
      out.globalCompositeOperation='source-over'; out.globalAlpha=1;
    } else out.drawImage(mascotBuf[0],0,0);
  }
  // la tela ha i pixel reali dello schermo (misura logica × fattore di scala): un solo ricampionamento, di qualità alta
  const px=Math.round((canvas.clientWidth||canvas.width)*(window.devicePixelRatio||1));
  if(px>0 && canvas.width!==px) { canvas.width=canvas.height=px; canvas._k=null; }
  const ck=key+dark+px;
  if(canvas._k===ck) return;   // stessa posa già disegnata: niente lavoro a 60 fps
  canvas._k=ck;
  const ctx=canvas.getContext('2d'), W=canvas.width, H=canvas.height; ctx.clearRect(0,0,W,H);
  ctx.imageSmoothingEnabled=true; ctx.imageSmoothingQuality='high';
  ctx.drawImage(mascotBuf[2],0,0,W,H);
}

// ------------------------------------------------------------------ pentagramma (canvas, scorre nel tempo)
const FL = ["C","D♭","D","E♭","E","F","G♭","G","A♭","A","B♭","B"], SH = ["C","C♯","D","D♯","E","F","F♯","G","G♯","A","A♯","B"];
const FL_L = [0,1,1,2,2,3,4,4,5,5,6,6], SH_L = [0,0,1,1,2,3,3,4,4,5,5,6];
let X0 = 78;
let anyNote = false;                     // dove le note iniziano a comparire (dopo chiavi e armatura)
// armatura (tonalità maggiori): numero di diesis (+) o bemolle (−) per tonica; Fa♯ maggiore = 6 diesis, come il nome mostrato
const KEY_SIG = [0, -5, 2, -3, 4, -1, 6, 1, -4, 3, -2, 5];
function keySig() { return S ? KEY_SIG[S.key.pc] : -1; }
function flats() { return keySig() < 0; }
const SHARP_ORDER = [3, 0, 4, 1, 5, 2, 6], FLAT_ORDER = [6, 2, 5, 1, 4, 0, 3];   // lettere: C=0 … B=6
const SHARP_D = [38, 35, 39, 36, 33, 37, 34], FLAT_D = [34, 37, 33, 36, 32, 35, 31];  // posizioni in chiave di violino (basso = −14)
const NAT_PC = [0, 2, 4, 5, 7, 9, 11];
// Bravura (SMuFL): 1 em = 4 spazi del pentagramma, la linea di base del glifo cade sulla riga o sullo spazio di riferimento
const SMUFL = "48px Bravura";
const G_CLEF = "\uE050", F_CLEF = "\uE062", SHARP = "\uE262", FLAT = "\uE260", NATURAL = "\uE261";
document.fonts.load(SMUFL, G_CLEF);   // la tela non fa caricare i caratteri da sola
// Geometria come nel design: righe a 9 px, 40 px fra i due pentagrammi (il Do centrale sta col basso, il Re sopra col violino).
const SP = 9, GAP = 40 - 2 * SP;
function staffY(top) {
  const T = (d) => top + (38 - d) * SP / 2;                   // d = indice diatonico (C4 = 28); top = Fa5, prima riga del violino
  return (d) => T(d) + (d <= 28 ? GAP : 0);
}
function drawStaff(now) {
  const cv = $("staff"), dpr = window.devicePixelRatio || 1, W = cv.clientWidth, H = cv.clientHeight;
  if (!W || !H) return;
  if (cv.width !== W * dpr || cv.height !== H * dpr) { cv.width = W * dpr; cv.height = H * dpr; }
  const ctx = cv.getContext("2d"); ctx.setTransform(dpr, 0, 0, dpr, 0, 0); ctx.clearRect(0, 0, W, H);
  const span = 8 * SP + GAP + 2 * SP;                           // dalla prima riga del violino all'ultima del basso
  const top = Math.max(46, Math.round((H - span) / 2) + 4);
  const Y = staffY(top);
  const lineY = [38, 36, 34, 32, 30, 26, 24, 22, 20, 18].map(Y);
  const LAST = lineY.length - 1, yTop = lineY[0], yBot = lineY[LAST];
  // chiavi e armatura
  ctx.fillStyle = CV.staff; ctx.textBaseline = "alphabetic";
  ctx.font = `${4 * SP}px Bravura`; ctx.fillText(G_CLEF, 4, lineY[3]);          // violino sulla riga del Sol
  ctx.font = `${3.4 * SP}px Bravura`; ctx.fillText(F_CLEF, 5, lineY[6]);        // basso: i due punti attorno al Fa
  const ks = keySig(), nAcc = Math.abs(ks), accD = ks > 0 ? SHARP_D : FLAT_D;
  ctx.font = `${3 * SP}px Bravura`;
  for (let i = 0; i < nAcc; i++) for (const off of [0, -14]) ctx.fillText(ks > 0 ? SHARP : FLAT, 38 + i * 7.5, Y(accD[i] + off));
  X0 = 46 + (nAcc ? nAcc * 7.5 + 6 : 0);
  // le ultime 3 battute fra le chiavi e il cursore
  const cursorX = W - 50, pxMs = (cursorX - X0) / (12 * beatMs);
  const bars = events.filter((e) => e.kind === "bar");
  bars.forEach((b, i) => {        // bande del solista (Ensemble)
    if (!b.solo) return;
    const x = Math.max(X0, cursorX - (now - b.t) * pxMs), nx = i + 1 < bars.length ? cursorX - (now - bars[i + 1].t) * pxMs : cursorX;
    if (nx <= X0) return;
    const c = b.solo === (S && S.settings.player_name) ? CV.coral : colorOf(b.solo);
    ctx.fillStyle = c + "14"; ctx.fillRect(x, yTop - 6, nx - x, yBot - yTop + 12);
  });
  ctx.fillStyle = CV.staff;
  for (const y of lineY) ctx.fillRect(0, Math.round(y), W, 1);
  // stanghette ed etichette d'accordo (la battuta in corso più scura)
  ctx.font = "700 12px Manrope";
  bars.forEach((b, i) => {
    const x = Math.round(cursorX - (now - b.t) * pxMs); if (x < X0 - 2 || x > W) return;
    ctx.globalAlpha = Math.max(0, Math.min(1, (x - X0) / 30));
    ctx.fillStyle = CV.staff; ctx.fillRect(x, Math.round(yTop), 1, Math.round(yBot - yTop) + 1);
    ctx.fillStyle = i === bars.length - 1 ? CV.labelNow : CV.label; ctx.fillText(chordName(b.label), x + 10, yTop - 18);
    if (b.solo) { ctx.fillStyle = b.solo === S.settings.player_name ? CV.coral : colorOf(b.solo); ctx.font = "700 10px Manrope"; ctx.fillText("★ " + b.solo, x + 10, yTop - 34); ctx.font = "700 12px Manrope"; }
    ctx.globalAlpha = 1;
  });
  // note
  const fl = flats(), Lm = fl ? FL_L : SH_L;
  const keyAlt = [0, 0, 0, 0, 0, 0, 0];   // le note in tonalità non portano accidenti, le altre sì (♮ compreso)
  for (let i = 0; i < nAcc; i++) keyAlt[(ks > 0 ? SHARP_ORDER : FLAT_ORDER)[i]] = ks > 0 ? 1 : -1;
  for (const e of events) {
    if (e.kind !== "note") continue;
    const x = cursorX - (now - e.t) * pxMs; if (x < X0 - 6 || x > cursorX + 4) continue;
    const pc = e.p % 12, oct = Math.floor(e.p / 12) - 1;
    // sotto il Do2 (più di due tagli sotto il basso) la nota si scrive all'ottava superiore con «8vb», come in partitura
    let d = oct * 7 + Lm[pc], ottava = false;
    if (d < 14) { d += 7 * Math.ceil((14 - d) / 7); ottava = true; }
    const y = Y(d);
    if (y < 4 || y > H - 4) continue;
    const col = colorOf(e.who); ctx.globalAlpha = Math.min(1, (x - X0 + 6) / 30) * (e.hollow ? .85 : 1);
    ctx.fillStyle = CV.staff;
    const led = []; if (d === 28) led.push(28); for (let k = 40; k <= d; k += 2) led.push(k); for (let k = 16; k >= d; k -= 2) led.push(k);
    for (const k of led) ctx.fillRect(x - 9, Math.round(Y(k)), 18, 1);
    ctx.save(); ctx.translate(x, y); ctx.rotate(-0.35); ctx.beginPath(); ctx.ellipse(0, 0, 5.6, 3.9, 0, 0, Math.PI * 2);
    ctx.lineWidth = 1.4; ctx.strokeStyle = col; ctx.fillStyle = e.hollow ? CV.bg : col; ctx.fill(); ctx.stroke(); ctx.restore();
    const up = y >= (d >= 29 ? Y(34) : Y(22)); ctx.fillStyle = col;
    if (ottava) { ctx.font = "italic 700 9px Manrope"; ctx.fillText("8vb", x - 7, Math.min(H - 2, y + 15)); }
    ctx.fillRect(up ? x + 4.6 : x - 5.6, up ? y - 24 : y, 1, 24);
    const letter = Lm[pc], alt = ((pc - NAT_PC[letter] + 18) % 12) - 6;
    if (alt !== keyAlt[letter]) { ctx.font = `${3 * SP}px Bravura`; ctx.fillText(alt > 0 ? SHARP : alt < 0 ? FLAT : NATURAL, x - 15, y); }
    ctx.globalAlpha = 1;
  }
  // adesso: linea corallo con pallino
  ctx.fillStyle = CV.coral; ctx.fillRect(cursorX, yTop - 14, 2, yBot - yTop + 26);
  ctx.beginPath(); ctx.arc(cursorX + 1, yTop - 16, 5, 0, Math.PI * 2); ctx.fill();
  if (!anyNote && events.some((e) => e.kind === "note")) { anyNote = true; $("staff-hint").classList.add("gone"); }   // al primo tasto di chiunque, l'invito sparisce
}

// ------------------------------------------------------------------ tastiera (C2–C7)
const WH = [0, 2, 4, 5, 7, 9, 11];
const keyEls = new Map();
(function buildKeyboard() {
  const kb = $("keyboard"), whites = [];
  for (let p = 36; p <= 96; p++) if (WH.includes(p % 12)) whites.push(p);
  for (const p of whites) {
    const d = document.createElement("div"); d.className = "wk";
    if (p % 12 === 0) d.innerHTML = `<span class="lbl">C${Math.floor(p / 12) - 1}</span>`;
    kb.appendChild(d); keyEls.set(p, d);
  }
  const n = whites.length, bw = 100 / n * 0.56;
  for (let p = 36; p <= 96; p++) if (!WH.includes(p % 12)) {
    const wi = whites.indexOf(p - 1), d = document.createElement("div"); d.className = "bk";
    d.style.left = `calc(${(wi + 1) / n * 100}% - ${bw / 2}% - 1px)`; d.style.width = `${bw}%`;
    kb.appendChild(d); keyEls.set(p, d);
  }
})();
// premuto = corallo con ombra interna; appena suonato = rosa tenue per un attimo; gli altri musicisti col loro colore
function drawKeys(now) {
  for (const [p, el] of keyEls) {
    const l = lit.get(p);
    const st = !l ? "" : l.until > now ? "hit" : l.until + 700 > now ? "recent" : "";
    const peer = st === "hit" && l.who !== "you";
    const k = st + (peer ? " peer" : "");
    if (el._k === k) continue;   // niente scritture di stile se non cambia
    el._k = k; el.classList.toggle("hit", st === "hit"); el.classList.toggle("recent", st === "recent"); el.classList.toggle("peer", peer);
    if (peer) el.style.setProperty("--peer", colorOf(l.who));
  }
}

// ------------------------------------------------------------------ ciclo di disegno
function frame() {
  const now = performance.now();
  if (MASCOT.anims.idle) drawAllMascots(now);
  tickStaff(now); drawStaff(staffNow(now)); drawKeys(now);
  requestAnimationFrame(frame);
}
function drawAllMascots(now) {
  const pose = mascotPlayer.sample(now, S, MASCOT, {lastNoteAt, celebrateUntil, barPhase, beatMs, otherSolo, barCount, noticeUntil, bowUntil, since: appStart, musicOn: !!(S && S.enabled && now - lastBeatAt < 3 * beatMs), noteRate: noteTimes.filter((x) => now - x < 8 * beatMs).length / (8 * beatMs / 1000), ready: mascotReady}, reducedMotion.matches);
  mascotParts = ['base', ...pose.accessories];
  drawMascot($("mascot"), pose); drawMascot($("mascot-small"), pose);
  const am = $("about-mascot"); if (am) drawMascot(am, pose);
}
applyTheme();
applyStaticI18n();
requestAnimationFrame(frame);

// ------------------------------------------------------------------ icone (stesso set di symboolic.com: lucide)
const ICON = {
  dice: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="3" width="18" height="18" rx="4"/><circle cx="8.5" cy="8.5" r=".6" fill="currentColor"/><circle cx="15.5" cy="15.5" r=".6" fill="currentColor"/><circle cx="12" cy="12" r=".6" fill="currentColor"/><circle cx="15.5" cy="8.5" r=".6" fill="currentColor"/><circle cx="8.5" cy="15.5" r=".6" fill="currentColor"/></svg>',
  chevron: '<svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m6 9 6 6 6-6"/></svg>',
  close: '<svg viewBox="0 0 24 24"><path fill="currentColor" d="m7.75993 14.8297-2.83 2.83 1.41 1.41 2.83-2.83 2.11997-2.12.71-.71.71.71 1.41 1.42 3.54 3.53 1.41-1.41-3.53-3.54-1.42-1.41-.71-.71 5.66-5.66001-1.41-1.41-5.66 5.66001-5.65997-5.66001-1.41 1.41 5.65997 5.66001-.70997.71z"/></svg>',
  check: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><path d="M20 6 9 17l-5-5"/></svg>',
  checkCircle: '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="11" fill="#2f8f83"/><path d="m7.5 12.2 3 3 6-6.4" fill="none" stroke="#fff" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/></svg>',
  alert: '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="11" fill="#f95c4b"/><path d="M12 7v6M12 16.5v.5" fill="none" stroke="#fff" stroke-width="2.2" stroke-linecap="round"/></svg>',
};

// ------------------------------------------------------------------ rendering stato
const IDLE = [["4 s", 4], ["10 s", 10], ["20 s", 20], ["30 s", 30], ["1 min", 60]];
function idleLabel(v) { return v >= 60 ? t("1 minuto") : t("{n} secondi", { n: Math.round(v) }); }
const IMPROV = [["Contenuta", .15], ["Media", .5], ["Libera", .8], ["Folle", 1]];
const OCT = [["1", 1], ["1½", 1.5], ["2", 2], ["3", 3], ["4", 4], ["5", 5], ["6", 6]];
const TEMPI = [["Lento", .85], ["Normale", 1], ["Veloce", 1.15]];
const near = (opts, v) => opts.reduce((a, b) => (Math.abs(b[1] - v) < Math.abs(a[1] - v) ? b : a))[1];
const nearLabel = (opts, v) => opts.find((x) => x[1] === near(opts, v))[0];
const KEY_IT_ = ["Do","Re♭","Re","Mi♭","Mi","Fa","Fa♯","Sol","La♭","La","Si♭","Si"], KEY_EN_ = ["C","D♭","D","E♭","E","F","F♯","G","A♭","A","B♭","B"];
// notazione delle note: una sola in tutta l'app. Automatica = Do Re Mi in italiano, C D E in inglese; si sceglie in Sistema
let notationPref = localStorage.getItem("kp-notation") || "auto";
const latinNames = () => (notationPref === "auto" ? lang() === "it" : notationPref === "latin");
const keyName = (pc) => (latinNames() ? KEY_IT_ : KEY_EN_)[((pc % 12) + 12) % 12];
const SOLFEGE = { C: "Do", D: "Re", E: "Mi", F: "Fa", G: "Sol", A: "La", B: "Si" };
// nome di un accordo del motore (sempre in lettere: «B♭maj7», «D/F♯») nella notazione scelta
// con Do Re Mi le convenzioni italiane: maggiore settima col triangolo (FaΔ7), minore col trattino (Re-7, Do-)
// sospesi: «sus» da solo vuol dire sus4. Internazionale Fsus4 / F7sus4; italiano Fa4 / Fa7sus4 (mai «Fasus»)
const susQuality = (q, latin) => q.replace(/(7?)sus(?![24])/, "$1sus4").replace(/^sus([24])/, latin ? "$1" : "sus$1");
const italianQuality = (q) => susQuality(q, true).replace(/^maj/, "Δ").replace(/^m(?!aj)/, "-");
const chordName = (label) => {
  const s = String(label || "");
  if (!latinNames()) return s.replace(/^([A-G][♯♭]?)([^/]*)/, (m, r, q) => r + susQuality(q, false));
  return s.replace(/^([A-G])([♯♭]?)([^/]*)/, (m, l, acc, q) => SOLFEGE[l] + acc + italianQuality(q)).replace(/\/([A-G])/, (m, l) => "/" + SOLFEGE[l]);
};
const FIFTHS = [0, 7, 2, 9, 4, 11, 6, 1, 8, 3, 10, 5];
const STYLE_INFO = { jazz: "Swing · {bpm} bpm", lofi: "Groove lento · {bpm} bpm", classico: "Arpeggi · {bpm} bpm", ambient: "Pad lunghi · {bpm} bpm" };
function roleName() { const r = S.settings.ens_role; return t(r === "stage" ? "Multiplayer · Host" : r === "player" ? "Multiplayer · Client" : "Singolo"); }

// funzione armonica dell'accordo nella tonalità: Imaj7, ii7, V7, e le dominanti secondarie («V7 di Sol»)
const LETTER_PC = { C: 0, D: 2, E: 4, F: 5, G: 7, A: 9, B: 11 };
const NUMERAL = ["I", "♭II", "II", "♭III", "III", "IV", "♯IV", "V", "♭VI", "VI", "♭VII", "VII"];
function chordFunction(label, keyPc) {
  const m = /^([A-G])([♯♭#b]?)([^/]*)/.exec(label || ""); if (!m) return "";
  const root = (LETTER_PC[m[1]] + (m[2] === "♯" || m[2] === "#" ? 1 : m[2] ? -1 : 0) + 12) % 12, q = m[3];
  const minor = /^m(?!aj)/.test(q), dom = /^7/.test(q) || /^9|^13/.test(q);
  const deg = (root - keyPc + 12) % 12;
  if (dom && deg !== 7) return t("V7 di {n}", { n: keyName(root + 5) });
  let num = NUMERAL[deg]; if (minor) num = num.toLowerCase();
  const ext = /sus/.test(q) ? susQuality(q.slice(q.search(/7?sus/)), latinNames()) : /maj7/.test(q) ? (latinNames() ? "Δ7" : "maj7") : /7/.test(q) ? "7" : "";
  return num + ext;
}

// giro in corso: linea del tempo con gli accordi (passati, corrente, futuri)
// rullo del giro (sotto il pentagramma): l'accordo corrente al centro, due passati sfumati a sinistra,
// i prossimi a destra. Va solo avanti: a fine giro non torna indietro, continua con il giro successivo.
const ROLL_MIN_SLOT = 64.25, ROLL_SPAN = 3, ROLL_GAP = 12;
let roll = { k: 0, idx: -1, sig: "" };
let rollMeasure;
function rollerSlot(prog, el) {
  rollMeasure ||= document.createElement("canvas").getContext("2d");
  const family = getComputedStyle(el).getPropertyValue("--head");
  const widths = prog.map((chord) => [11, 20].map((px) => {
    rollMeasure.font = `700 ${px}px ${family}`;
    return rollMeasure.measureText(chordName(chord)).width;
  }));
  // Reserve room for either neighbor becoming current, including during the font animation.
  return Math.max(ROLL_MIN_SLOT, ...widths.map(([small, large], i) => {
    const [nextSmall, nextLarge] = widths[(i + 1) % widths.length];
    return Math.ceil(Math.max(large + nextSmall, small + nextLarge) / 2 + ROLL_GAP);
  }));
}
document.fonts.ready?.then(() => { roll.sig = ""; if (S) renderRoller($("prog")); });
const rollCls = (d) => (d <= -2 ? "p2" : d === -1 ? "p1" : d === 0 ? "cur" : d === 1 ? "n1" : "n2");
function renderRoller(el) {
  const prog = S.progression || [], n = prog.length, idx = S.prog_index || 0;
  if (!n) { el.textContent = ""; roll.sig = ""; return; }
  const sig = prog.join("|") + "|" + latinNames();
  if (sig !== roll.sig) { roll = { k: idx, idx, sig, slot: rollerSlot(prog, el) }; el.textContent = ""; }       // giro nuovo (modulazione, stile): si riparte senza animazione
  else if (idx !== roll.idx) { roll.k += (idx - roll.idx + n) % n; roll.idx = idx; }  // sempre in avanti
  const have = new Map([...el.children].map((c) => [Number(c.dataset.j), c]));
  for (const [j, c] of have) if (Math.abs(j - roll.k) > ROLL_SPAN) c.remove();
  for (let d = -ROLL_SPAN; d <= ROLL_SPAN; d++) {
    const j = roll.k + d;
    let c = have.get(j);
    if (!c) { c = document.createElement("span"); c.dataset.j = j; c.textContent = chordName(prog[((j % n) + n) % n]); c.className = rollCls(d + 1); c.style.left = `calc(50% + ${(d + 1) * roll.slot}px)`; el.appendChild(c); void c.offsetWidth; }
    c.className = rollCls(d) + (Math.abs(d) === ROLL_SPAN ? " out" : "");
    c.style.left = `calc(50% + ${d * roll.slot}px)`;
  }
}
// giro in corso in Armonia: rullo fermo con tutti gli accordi del giro, il corrente evidenziato
function giroFixed() {
  const prog = S.progression || [], cur = S.prog_index || 0;
  return `<div class="roll-fixed">${prog.map((c, i) => `<span class="${i < cur ? "p1" : i === cur ? "cur" : i === cur + 1 ? "n1" : "n2"}">${esc(chordName(c))}</span>`).join("")}</div>`;
}
function renderBeat() {
  const beats = [...$("beats").children], playing = S.playing;
  beats.forEach((d, i) => { d.className = !playing ? "" : i < S.beat ? "b-past" : i === S.beat ? "b-now" : ""; });
  $("bar-label").textContent = t("Battuta {n}", { n: S.bar });
  const p = $("pulse"); p.classList.toggle("idle", !playing);
  if (playing) { p.classList.remove("beat"); void p.offsetWidth; p.classList.add("beat"); }
}
function setHTML(el, html) { if (el._html !== html) { el._html = html; el.innerHTML = html; } }
let everPlayed = false, toastText = "", toastUntil = 0;
function renderMascotChip() {   // la card della mascotte non ha più l'etichetta: gli avvisi compaiono sotto i battiti
  if (S) render();
}
// senza «Monitoraggio input» l'app non sente i tasti: avviso modale (chiudibile, per questa sessione) + bollino su Sistema.
// Finché l'avviso è aperto il motore non parte con l'accompagnamento.
let permDismissed = false, permHold = null;
function renderPermission() {
  const missing = S.permission === false && S.platform !== "win32", show = missing && !permDismissed;   // l'avviso riguarda solo macOS
  $("perm-modal").hidden = !show; $("perm-dot").hidden = !missing;
  const upd = S.update || {}, newer = S.update_mode === "manual" && upd.status === "available" && upd.version;
  $("upd-dot").hidden = !newer;
  if (newer && localStorage.getItem("kp-upd-notified") !== upd.version) {   // una volta sola per versione
    localStorage.setItem("kp-upd-notified", upd.version);
    toast(t("Typeboogie {v} è disponibile. Scaricala da Sistema → Aggiornamenti.", { v: upd.version }));
  }
  if (show !== permHold) { permHold = show; send("hold", { value: show }); }
}
$("perm-close").addEventListener("click", () => { permDismissed = true; renderPermission(); });
function render() {
  const s = S.settings;
  renderPermission();
  const cn = chordName(S.chord), chord = $("chord"); chord.textContent = cn;
  chord.classList.toggle("long", cn.length > 4 && cn.length <= 6); chord.classList.toggle("xlong", cn.length > 6);
  $("chord-fn").textContent = `${t("{k} maggiore", { k: keyName(S.key.pc) })} · ${chordFunction(S.chord, S.key.pc)}`;
  renderBeat();
  if (S.playing) everPlayed = true;
  $("base-status").textContent = toastText && performance.now() < toastUntil ? toastText : t(!S.enabled ? "Spento" : s.ens_role === "player" ? "La base suona sull’host"
    : !s.base_enabled ? "Base spenta" : S.playing ? "Base in ascolto" : s.auto_base ? "Base in pausa" : "");
  $("bpm").textContent = S.bpm;
  $("tempo-label").textContent = t("{t} · segue lo stile", { t: t(nearLabel(TEMPI, s.tempo_scale)) });
  $("toggle-knob").classList.toggle("on", S.enabled);
  renderRoller($("prog"));
  // barra di stato: ogni chip apre il suo menù
  const ens = S.ensemble, n = ens ? ens.peers.length + 1 : 0;
  const dev = S.devices.find((d) => d.id === s.audio_device) || S.devices[0];
  const chips = [
    [`<i class="dot"></i>${esc(styleName(s.style, S.styles.find((x) => x.key === s.style).name))}`, "pop-style"],
    [esc(t(nearLabel(IMPROV, s.improv))), "melodia"],
    [esc(t("{k} maggiore", { k: keyName(S.key.pc) })), "armonia"],
    [esc(roleName() + (n > 1 ? ` · ${n}` : "")), "ensemble"],
    [esc(`${dev.id === "default" ? (dev.sub || t("Uscita di sistema")) : dev.name}${dev.lat == null ? "" : ` · ${dev.lat} ms`}`), "suono"]];
  setHTML($("schips"), chips.map(([h, m]) => `<button class="schip" data-open="${m}">${h}${ICON.chevron}</button>`).join(""));
  $("version").textContent = S.version;
  document.querySelectorAll(".nav-item").forEach((b) => b.classList.toggle("on", b.dataset.menu === openMenu));
  if (openMenu && !document.activeElement?.matches?.(".input, input[type=range]")) renderPanel();
}

// ------------------------------------------------------------------ componenti dei menù
const hint = (h) => (h ? `<span class="hint">${esc(t(h))}</span>` : "");
const head = (title, h) => `<div class="sec-head"><h3>${esc(t(title))}</h3>${hint(h)}</div>`;
const section = (title, h, body) => `<div class="sec">${head(title, h)}${body}</div>`;
const segBtn = (label, key, val, on, attr = "data-set") => `<button class="${on ? "on" : ""}" ${attr}="${key}" data-val='${esc(JSON.stringify(val))}'>${esc(label)}</button>`;
const seg = (list, key, cur) => `<div class="seg">${list.map(([l, v]) => segBtn(t(l), key, v, String(v) === String(cur))).join("")}</div>`;
const chips = (list, key, cur) => `<div class="chips">${list.map(([l, v]) => `<button class="chip ${String(v) === String(cur) ? "on" : ""}" data-set="${key}" data-val='${esc(JSON.stringify(v))}'>${esc(l)}</button>`).join("")}</div>`;
const toggleRow = (title, h, on, attrs) => `<div class="trow">${head(title, h)}<button class="toggle ${on ? "on" : ""}" ${attrs} aria-pressed="${on}"></button></div>`;
const slider = (key, v, max = 127) => { const pct = Math.round(v / max * 100); return `<div class="slider"><input type="range" min="0" max="${max}" value="${v}" data-slide="${key}" style="--v:${pct}%"><span class="mono">${pct}%</span></div>`; };

function panelSuono() {
  const s = S.settings, base = !s.base_enabled ? "off" : s.auto_base ? "auto" : "always";
  const cur = S.devices.find((d) => d.id === s.audio_device) || S.devices[0];
  const devs = S.devices.map((d) => `<button class="dev ${d.id === cur.id ? "on" : ""}" data-set="audio_device" data-val='${esc(JSON.stringify(d.id))}'>
      <span class="radio"></span><span class="name">${esc(d.id === "default" ? (d.sub || t("Uscita di sistema")) : d.name)}</span>
      <span class="tr">${esc(t(d.transport))}${d.id === "default" ? " · " + esc(t("predef.")) : ""}</span><span class="mono">${d.lat == null ? "—" : `~${d.lat} ms`}</span></button>`).join("");
  const warn = cur.wireless ? `<div class="box"><p>${esc(cur.lat == null
    ? t("{t}: il ritardo dipende dal dispositivo. Meglio cavo o USB, oppure quantizza.", { t: t(cur.transport) })
    : t("{t}: ~{ms} ms di ritardo. Meglio cavo o USB, oppure quantizza.", { t: t(cur.transport), ms: cur.lat }))}</p>
      ${s.quantize ? "" : `<button class="btn" data-set="quantize" data-val="true">${t("Attiva Quantizza a tempo")}</button>`}</div>` : "";
  // Windows: dimensione del buffer DirectSound (su macOS il motore non la manda)
  const buffer = S.audio_buffer_ms == null ? "" : `<p class="hint">${esc(t("Buffer audio: ~{ms} ms. Il ritardo totale include anche driver e dispositivo e può essere maggiore.", { ms: Math.round(S.audio_buffer_ms) }))}</p>`;
  return section("Base", base === "auto" ? t("«Solo mentre scrivo» sfuma dopo {n} senza tasti.", { n: idleLabel(s.idle_timeout) }) : null, seg([["Solo mentre scrivo", "auto"], ["Sempre", "always"], ["Spenta", "off"]], "base", base))
    + (base === "auto" ? section("Pausa dopo", "Secondi senza tasti prima che la base sfumi.", seg(IDLE, "idle_timeout", near(IDLE, s.idle_timeout))) : "")
    + section("Tempo", "Rispetto al tempo dello stile.", seg(TEMPI, "tempo_scale", near(TEMPI, s.tempo_scale)))
    + section("Volume base", "Accompagnamento, basso e batteria.", slider("base_volume", s.base_volume))
    + section("Volume melodia", "Le note generate dai tuoi tasti.", slider("melody_volume", s.melody_volume))
    + section("Uscita audio", "L’elenco si aggiorna da solo quando colleghi o scolleghi un dispositivo.", `<div class="devs">${devs}</div>${buffer}${warn}`);
}
let showAdvanced = localStorage.getItem("kp-advanced") === "open";   // impostazioni avanzate della melodia, chiuse di default
function panelMelodia() {
  const s = S.settings;
  return section("Stile", null, chips(S.styles.map((x) => [styleName(x.key, x.name), x.key]), "style", s.style))
    + section("Improvvisazione", "Quanta libertà si prende la melodia: salti, note di passaggio, abbellimenti.", seg(IMPROV, "improv", near(IMPROV, s.improv)))
    + `<button class="adv ${showAdvanced ? "open" : ""}" data-advanced>${esc(t("Avanzate"))}${ICON.chevron}</button>`
    + (!showAdvanced ? "" : `<div class="adv-box">` + section(t("Estensione melodia · {n} ottave", { n: String(s.octaves).replace(".5", "½") }), "Quante ottave coprono i tuoi tasti, centrate sul registro dello stile.", seg(OCT, "octaves", near(OCT, s.octaves)))
    + toggleRow("Quantizza a tempo", "Allinea le note al ritmo della base, ritardandole leggermente.", s.quantize, `data-set="quantize" data-val='${!s.quantize}'`)
    + section("Accordi da tasti ravvicinati", "Tasti premuti entro la finestra suonano insieme, fino a 4 note.", seg([["Spenti", 0], ["25 ms", .025], ["45 ms", .045], ["70 ms", .07]], "chord_window", s.chord_window))
    + section("Posizione del tasto", "Peso in più alla posizione orizzontale: tasti a sinistra più gravi, a destra più acuti.", seg([["Spento", 0], ["Leggero", .2], ["Forte", .5]], "key_pull", near([["", 0], ["", .2], ["", .5]], s.key_pull || 0)) + `</div>`));
}
function panelArmonia() {
  const s = S.settings, home = S.key.home, ks = KEY_SIG[S.key.pc];
  const keys = FIFTHS.map((pc, i) => {
    const a = -Math.PI / 2 + i * Math.PI / 6, x = 120 + 98 * Math.cos(a) - 17, y = 120 + 98 * Math.sin(a) - 17;
    const tr = ((pc - home + 5) % 12 + 12) % 12 - 5, on = pc === S.key.pc, pend = S.key.pending != null && ((home + S.key.pending) % 12 + 12) % 12 === pc;
    return `<button class="k ${on ? "on" : ""} ${pend ? "pend" : ""}" style="left:${x}px;top:${y}px" data-set="transpose" data-val="${tr}">${esc(keyName(pc))}</button>`;
  }).join("");
  const sig = ks === 0 ? t("nessuna alterazione") : t(Math.abs(ks) === 1 ? (ks > 0 ? "1 diesis" : "1 bemolle") : (ks > 0 ? "{n} diesis" : "{n} bemolle"), { n: Math.abs(ks) });
  return section("Tonalità", "Scegli la tonalità sul circolo delle quinte.", `<div class="circle"><div class="ring"></div>${keys}<div class="center"><b>${esc(keyName(S.key.pc))}</b></div></div>`)
    + `<div class="giro"><div class="gh"><b>${esc(t("Giro in corso"))}</b><span>${esc(t("battuta {n} di {m}", { n: S.prog_bar || 1, m: S.prog_bars || S.progression.length }))}</span></div>
        ${giroFixed()}<span class="hint">${esc(t("Con la base accesa il cambio di tonalità passa per una battuta di dominante."))}</span></div>`
    + section("Modulazioni automatiche", "Solo a fine giro, verso tonalità vicine (quarta o quinta, più di rado un tono).", seg([["Spente", 0], ["Rare · ~4 min", 240], ["Occasionali · ~1½ min", 90]], "modulation", s.modulation));
}
function panelEnsemble() {
  const s = S.settings, ens = S.ensemble, multi = s.ens_role !== "solo";
  const desc = { solo: "Come sempre: un Mac, la sua base, le tue note. Nessuna rete.",
    stage: "Questo Mac suona tutto: la base, le tue note e quelle di tutti. Va collegato alle casse e decide l’armonia.",
    player: "Generi le tue note e le invii all’host, senza suonare qui (a meno di «Ascolta anche qui»)." }[s.ens_role];
  let html = section("Modalità", null, `<div class="seg">${segBtn(t("Singolo"), "ens_role", "solo", !multi)}${segBtn("Multiplayer", "ens_role", "stage", multi)}</div>`);
  if (multi) html += section("Ruolo in partita", null, seg([["Host · suona tutto qui", "stage"], ["Client · invia all’host", "player"]], "ens_role", s.ens_role));
  html += `<div class="note">${esc(t(desc))}${multi ? `<br><span class="hint">${esc(t("Solo su reti fidate: i partecipanti non sono autenticati e i messaggi non sono cifrati."))}</span>` : ""}</div>`;
  if (!multi) return html;
  if (s.ens_role === "player") html += section("Connessione", null, ens && ens.stage
    ? `<div class="conn"><i class="dot"></i><div><b>${esc(t("Host {name} · via Bonjour", { name: ens.stage }))}</b><span class="mono">${esc(t("{n} partecipanti", { n: ens.peers.length + 1 }))}</span></div></div>`
    : `<div class="conn"><i class="dot off"></i><div><b>${esc(t("In attesa di un host sulla rete…"))}</b></div></div>`);
  const myInstr = s.instrument === "auto" ? t("Automatico") : instrName(s.instrument, (S.instruments.find((x) => x.key === s.instrument) || {}).label || s.instrument);
  const rows = [{ n: t("Tu"), i: myInstr, r: ens && ens.me_solo ? "solista" : "accompagna", solo: ens && ens.me_solo },
    ...(ens ? ens.peers : []).map((p) => ({ n: p.name, i: p.instr, r: p.role === "stage" ? "host" : ens.baton === p.name ? "solista" : "accompagna", solo: ens.baton === p.name }))];
  html += section("Partecipanti", null, `<div class="people">${rows.map((r) => `<div class="prow"><span class="avatar">${esc((r.n || "?").trim().charAt(0).toUpperCase())}</span>
      <span class="who"><b>${esc(r.n)}</b><span>${esc(r.i)} · ${esc(t(r.r))}</span></span>${r.solo ? `<span class="solo-badge">★ ${esc(t("solista"))}</span>` : ""}<span class="mono">–</span></div>`).join("")}</div>`
    + (s.ens_role === "stage" && ens && ens.stats.rx ? `<span class="hint">${t("note ricevute {rx} · scartate {late} · ritardo max {ms} ms", { rx: ens.stats.rx, late: ens.stats.late, ms: Math.round(ens.stats.max_late_ms) })}</span>` : ""));
  html += section("Il tuo nome", "Come ti vedono gli altri.", `<div class="namebox"><input class="input" id="name-input" value="${esc(s.player_name)}" maxlength="40">
      <button class="name-dice" data-set="player_name" data-val='""' title="${esc(t("Nuovo nome a caso"))}" aria-label="${esc(t("Nuovo nome a caso"))}">${ICON.dice}</button></div>`);
  html += section("Turno da solista", s.ens_role === "player" ? "Lo decide l’host. La tua scelta parte come richiesta." : "Battute prima che il testimone passi a chi sta scrivendo.", seg([["2 battute", 2], ["4", 4], ["8", 8], ["16", 16]], "turn_bars", s.turn_bars));
  html += section("Il mio strumento", "Sull’host ognuno ha il suo canale e il suo timbro.", chips([[t("Automatico"), "auto"], ...S.instruments.map((x) => [instrName(x.key, x.label), x.key])], "instrument", s.instrument));
  if (s.ens_role === "stage") html += section("Volume degli altri", null, slider("others_volume", s.others_volume));
  if (s.ens_role === "player") html += toggleRow("Ascolta anche qui", "Suona le tue note anche su questo Mac, oltre che sull’host.", s.local_monitor, `data-set="local_monitor" data-val='${!s.local_monitor}'`);
  return html;
}
function panelSistema() {
  const u = S.update, windows = S.platform === "win32", automatic = S.automatic_updates ?? !windows;
  const manual = S.update_mode === "manual";   // Windows: installer non firmato, si scarica a mano dalla pagina della release
  const upd = { idle: ["Release pubbliche su GitHub: nessuna credenziale necessaria.", "Controlla ora"], checking: ["Controllo in corso…", null], latest: ["Hai l’ultima versione.", "Controlla ora"],
    available: manual
      ? [t("È disponibile la versione {v}. Scarica l’installer dalla pagina della release, chiudi Typeboogie e avvialo: le impostazioni restano.", { v: u.version }), t("Scarica la {v}", { v: u.version })]
      : [t("Disponibile la {v}. Si scarica, si verifica e si sostituisce da sola.", { v: u.version }), t("Installa la {v}", { v: u.version })],
    downloading: [t("Scaricamento… {p}%", { p: Math.round((u.progress || 0) * 100) }), null], restarting: ["Riavvio…", null], error: ["Impossibile controllare gli aggiornamenti: riprova più tardi.", "Riprova"] }[u.status] || ["", "Controlla ora"];
  const updBtn = !automatic || !upd[1] ? ""
    : manual && u.status === "available" && u.url ? `<button class="btn sm" data-url="${esc(u.url)}">${esc(upd[1])}</button>`
    : `<button class="btn sm" data-cmd="${u.status === "available" ? "install_update" : "check_update"}"${u.status === "error" && u.error ? ` title="${esc(u.error)}"` : ""}>${esc(t(upd[1]))}</button>`;
  const notes = manual && u.status === "available" && u.notes ? `<details class="upd-notes"><summary>${esc(t("Novità della {v}", { v: u.version }))}</summary><p class="hint">${esc(u.notes)}</p></details>` : "";
  return section("Lingua", "Automatica segue la lingua di sistema.", `<div class="seg">${[["Automatica", "auto"], ["Italiano", "it"], ["English", "en"]].map(([l, v]) => segBtn(t(l), v, v, langPref === v, "data-lang-pick")).join("")}</div>`)
    + section("Notazione", "Come si scrivono note e accordi in tutta l’app. Automatica segue la lingua.", `<div class="seg">${[["Automatica", "auto"], ["Do Re Mi", "latin"], ["C D E", "letters"]].map(([l, v]) => segBtn(t(l), v, v, notationPref === v, "data-notation-pick")).join("")}</div>`)
    + section("Aspetto", "Automatico segue le impostazioni di sistema.", `<div class="seg">${[["Automatico", "auto"], ["Chiaro", "light"], ["Scuro", "dark"]].map(([l, v]) => segBtn(t(l), v, v, theme === v, "data-theme-pick")).join("")}</div>`)
    + (windows   // Windows: nessun permesso da concedere, si mostra solo se l'ascolto dei tasti è attivo
      ? section("Tastiera", null, `<div class="box"><span class="perm">${S.permission ? ICON.checkCircle : ICON.alert}${esc(t(S.permission ? "Ascolto tastiera attivo" : "Ascolto tastiera non attivo"))}</span><span class="hint">${esc(t(S.permission ? "Scrivi nelle altre app per suonare. Puoi mettere in pausa dall’icona nella barra delle applicazioni." : "Riavvia Typeboogie per riprovare ad ascoltare la tastiera."))}</span></div>`)
      : section("Permessi", null, `<div class="box"><span class="perm">${S.permission ? ICON.checkCircle : ICON.alert}${esc(t(S.permission ? "Monitoraggio input concesso" : "Serve il permesso «Monitoraggio input»"))}</span>
        <span class="hint">${esc(t("Privacy e sicurezza → Monitoraggio input."))}</span><button class="btn alt" data-cmd="permissions">${esc(t("Apri Impostazioni di Sistema"))}</button></div>`))
    + section("Aggiornamenti", automatic ? "Controlla le release di symboolic/typeboogie all’avvio e ogni 6 ore." : null, `<div class="vrow"><span class="badge">${esc(t("Versione {v}", { v: S.version }))}</span>
        ${updBtn}</div><span class="hint">${esc(t(automatic ? upd[0] : "Versione di sviluppo: si aggiorna dal codice sorgente."))}</span>${notes}`);
}
const SYMB_LOGO = `<svg class="symb-logo" aria-label="Symboolic" role="img" xmlns="http://www.w3.org/2000/svg" fill="none" viewBox="0 0 357 47"><g><path fill="currentColor" d="M35.8441 23.1121c-1.9457-1.0419-4.2906-1.812-7.0402-2.3103l-11.863-2.0612c-1.652-.2888-3.0212-.6852-4.1244-1.1835-1.0976-.538-1.9236-1.1835-2.4724-1.9367-.54877-.7927-.82594-1.7271-.82594-2.8086 0-1.2911.44347-2.4123 1.33044-3.36931.8869-.95698 2.1564-1.68179 3.8084-2.18577 1.6907-.53795 3.703-.80977 6.0257-.80977 2.4502 0 4.4847.2888 6.0923.87205s2.8549 1.37036 3.7419 2.37265c.9313.99665 1.5244 2.16315 1.7739 3.49385h8.0546c-.1275-1.7441-.6319-3.39192-1.5244-4.9265-.8482-1.54024-2.0733-2.88795-3.6809-4.05446s-3.5922-2.0612-5.9648-2.68409c-2.367-.6682-5.1166-.99663-8.2487-.99663-3.132 0-5.7707.31144-8.1821.93433-2.4115.58326-4.46254 1.43266-6.1533 2.55953S3.58663 6.49225 2.65533 8.07213C1.76837 9.61237 1.3249 11.3395 1.3249 13.2478c0 2.1235.38249 3.9072 1.14195 5.3682.8038 1.4157 1.87924 2.5765 3.23739 3.4938 1.35261.9174 2.89924 1.6422 4.62876 2.1858 1.7352.538 3.5312.9797 5.3938 1.3081l11.2311 1.9366c1.6076.2888 2.8993.7079 3.8694 1.2458 1.0144.538 1.7573 1.2288 2.2229 2.0612.4657.7928.6985 1.6818.6985 2.6841 0 1.6195-.51 2.9503-1.5245 3.9922-.9701 1.0419-2.3892 1.829-4.2518 2.3726-1.8183.5436-3.9747.8098-6.4692.8098-2.029 0-3.825-.1869-5.3938-.5606-1.5633-.4134-2.9159-.9797-4.0579-1.6818-1.0976-.7079-1.9901-1.5403-2.66639-2.4972-.67631-.9967-1.11978-2.1009-1.33043-3.307H0c.08315 1.9536.59315 3.7826 1.52446 5.4927.97011 1.6649 2.34489 3.1428 4.12435 4.4282 1.77391 1.2911 3.97467 2.3104 6.59669 3.0579 2.6665.7078 5.732 1.0589 9.1967 1.0589 3.2152 0 6.0701-.2888 8.5646-.8721 2.539-.5832 4.6954-1.4553 6.4693-2.6218 1.8183-1.1665 3.1709-2.5991 4.0578-4.3036.9313-1.7045 1.397-3.6581 1.397-5.8665 0-2.3273-.5267-4.3036-1.5855-5.9288-1.0144-1.6648-2.5167-2.9955-4.5013-3.9922"></path><path fill="currentColor" d="M64.9529 22.7554 51.0998.52382h-9.1967L60.5514 29.1032v17.6901h7.9327V29.1032L87.1324.52382h-8.4372z"></path><path fill="currentColor" d="M117.461 37.2404 103.901.52382H92.5484V46.7933h7.1677v-36.207l13.8309 36.207h6.979l13.953-36.139v36.139h7.866V.52382h-11.098z"></path><path fill="currentColor" d="M184.415 24.1144c-1.475-.7531-3.171-1.2458-5.089-1.4779 1.519-.3794 2.86-.923 4.008-1.6309 1.652-.9909 2.899-2.2707 3.742-3.8222.887-1.5969 1.33-3.4373 1.33-5.5098 0-3.45423-1.186-6.17797-3.553-8.16556-2.328-1.98759-5.521-2.97854-9.579-2.97854h-24.552V46.799h24.613c3.132 0 5.815-.521 8.054-1.5572 2.284-1.0816 4.042-2.5709 5.267-4.4735 1.269-1.9423 1.901-4.1904 1.901-6.7386 0-2.248-.549-4.213-1.652-5.8948-1.059-1.6875-2.561-3.0238-4.501-4.0205zM158.654 6.9396h14.907c2.201 0 3.891.53796 5.078 1.61953 1.186 1.08157 1.774 2.61617 1.774 4.60377 0 1.2967-.294 2.4632-.887 3.4995-.549.9909-1.331 1.795-2.345 2.3953-1.015.5606-2.201.8437-3.554.8437h-14.973zm22.651 30.0064c-.632 1.0816-1.563 1.9196-2.794 2.5255-1.186.6059-2.578.9061-4.185.9061h-15.672V25.9265h15.86c1.564 0 2.916.3001 4.058.906 1.186.6059 2.096 1.4496 2.727 2.5256.677 1.0362 1.015 2.2707 1.015 3.692s-.338 2.7634-1.015 3.8902z"></path></g><g><path fill="currentColor" d="M248.558 14.9069c-1.114-2.7011-2.716-5.12468-4.756-7.20287s-4.407-3.71469-7.051-4.85855c-2.739-1.18349-5.643-1.78373-8.637-1.78373-1.652 0-3.298.18686-4.884.55493-1.28.29446-2.539.70784-3.747 1.2288-2.644 1.1382-5.017 2.77469-7.051 4.85855-2.035 2.07819-3.637 4.50177-4.757 7.20287-1.158 2.7917-1.746 5.7646-1.746 8.8168 0 3.2503 1.242 6.3082 3.487 8.6015 2.245 2.2934 5.239 3.5619 8.421 3.5619.737 0 1.48-.068 2.195-.2039-.699-.4983-1.364-1.0589-1.974-1.6818-2.688-2.7464-4.168-6.3931-4.168-10.2721 0-3.8789 1.48-7.5256 4.168-10.272 1.292-1.3194 2.794-2.3613 4.463-3.0918 1.768-.77014 3.653-1.16652 5.593-1.16652 3.797 0 7.367 1.51192 10.056 4.25832s4.169 6.3931 4.169 10.272c0 3.375-.649 6.6537-1.929 9.7455-1.237 2.9842-2.999 5.6569-5.25 7.956-2.023 2.0668-4.346 3.7317-6.918 4.9661 2.938-.017 5.798-.6115 8.509-1.7837 2.644-1.1382 5.017-2.7747 7.051-4.8586 2.035-2.0838 3.637-4.5074 4.756-7.2029 1.159-2.7916 1.747-5.7645 1.747-8.8224 0-3.0578-.588-6.025-1.747-8.8224"></path><path fill="currentColor" d="M238.552 32.6763c1.176-2.8313 1.769-5.8438 1.769-8.9413 0-.419-.022-.8324-.061-1.2401-.272-2.8597-1.497-5.5154-3.515-7.5766-2.306-2.3557-5.366-3.6525-8.625-3.6525-.998 0-1.985.1246-2.938.3625.903.5719 1.746 1.2571 2.511 2.0385 2.627 2.6898 4.08 6.2572 4.08 10.0625 0 3.7997-1.447 7.3728-4.08 10.0626-1.27 1.2967-2.739 2.316-4.368 3.0238-1.73.7588-3.576 1.1382-5.483 1.1382-3.72 0-7.218-1.4779-9.851-4.1677-2.627-2.6841-4.08-6.2516-4.08-10.0512 0-3.341.643-6.5857 1.907-9.6322.726-1.7554 1.641-3.3976 2.728-4.9208.055-.07928.105-.15856.16-.23217.699-.95133 1.464-1.85735 2.295-2.70675 2.223-2.26506 4.812-4.0488 7.695-5.29458.111-.0453.227-.09627.343-.14724h-.011.006a21.1 21.1 0 0 0-1.197-.03397c-3.033 0-5.976.6059-8.754 1.80639-2.677 1.15518-5.083 2.81433-7.145 4.91517-2.062 2.10651-3.681 4.56415-4.812 7.29915-1.175 2.8313-1.768 5.8439-1.768 8.9413 0 .6739.033 1.3477.088 2.0103.2 2.3896.76 4.7113 1.68 6.9311 1.131 2.735 2.75 5.187 4.812 7.2991 2.062 2.1065 4.468 3.76 7.145 4.9152 2.778 1.2005 5.721 1.8064 8.754 1.8064 1.674 0 3.342-.1869 4.95-.5606 1.291-.3001 2.572-.7192 3.797-1.2515 2.678-1.1551 5.078-2.8086 7.146-4.9151 2.062-2.1065 3.681-4.5641 4.811-7.2992z"></path></g><g><path fill="currentColor" d="M264.901.52382h-7.933V46.7933h33.178v-6.546h-25.245z"></path><path fill="currentColor" d="M304.243.52382h-7.933V46.7933h7.933z"></path><path fill="currentColor" d="M348.264 31.5948c-.466 1.829-1.353 3.4089-2.661 4.7396-1.27 1.2911-2.855 2.2877-4.762 2.9956-1.902.7078-4.041 1.0589-6.408 1.0589-3.171 0-5.921-.6852-8.249-2.0612-2.323-1.3704-4.141-3.307-5.455-5.8042-1.269-2.5369-1.901-5.5098-1.901-8.9244 0-1.7044.149-3.307.443-4.8019.338-1.4949.826-2.871 1.458-4.1167.632-1.2911 1.397-2.4123 2.284-3.3693.892-.957 1.901-1.76677 3.043-2.43496 1.187-.70783 2.473-1.2288 3.87-1.55723 1.397-.37374 2.899-.5606 4.507-.5606 2.322 0 4.418.35108 6.28 1.05891 1.863.70784 3.426 1.70447 4.696 2.99558 1.269 1.2911 2.139 2.8256 2.599 4.615h8.377c-.383-2.9955-1.564-5.61732-3.554-7.85973-1.945-2.24808-4.501-3.96953-7.672-5.17568-3.132-1.24578-6.724-1.87433-10.782-1.87433-2.373 0-4.612.24916-6.724.74747-2.118.49832-4.064 1.22881-5.837 2.18579-1.736.91735-3.299 2.06121-4.696 3.43157-1.397 1.33072-2.577 2.87096-3.553 4.61501-.97 1.7045-1.735 3.5788-2.284 5.6174-.51 1.9989-.76 4.162-.76 6.4894 0 4.6151.993 8.6695 2.983 12.1634 1.99 3.4542 4.756 6.1326 8.31 8.0466 3.592 1.914 7.783 2.871 12.561 2.871 4.102 0 7.717-.5833 10.849-1.7498 3.132-1.2061 5.665-2.9332 7.611-5.1757 1.99-2.2877 3.259-5.0114 3.808-8.1712h-8.376z"></path></g></svg>`;
function panelAbout() {
  return `<div class="about"><canvas id="about-mascot" width="360" height="360"></canvas>
      <div class="title"><h2><img class="tb-logo tb-light" src="brand/typeboogie.svg" alt="Typeboogie" draggable="false"><img class="tb-logo tb-dark" src="brand/typeboogie-white.svg" alt="Typeboogie" draggable="false"></h2><span class="badge">${esc(S.version)}</span></div>
      <p class="claim">${t("Un pianoforte che improvvisa mentre scrivi.")}</p>
      <div class="made">${t("fatto con cura da")} <a href="https://symboolic.com" data-url="https://symboolic.com" style="color:inherit">${SYMB_LOGO}</a></div>
      <div class="links"><button class="btn" data-url="https://symboolic.com">symboolic.com</button><button class="btn" data-url="https://github.com/symboolic/typeboogie">GitHub</button></div></div>`
    + section("Privacy", null, `<p class="body">${t("Typeboogie ascolta solo la posizione e il ritmo dei tasti, mai i caratteri che scrivi. In Ensemble passano in rete soltanto le note generate.")}</p>`)
    + section("Riconoscimenti", null, `<p class="body">${lang() === "en" ? "Mascot modelled and animated in Blender · Sounds GeneralUser GS by S. Christian Collins · Synthesis FluidSynth (LGPL-2.1) · Sync Ableton Link (GPL-2.0) · App Tauri (MIT/Apache-2.0) · Fonts Manrope, Zalando Sans, DM Mono, Noto Music, Bravura (SIL OFL)" : "Mascotte modellata e animata in Blender · Suoni GeneralUser GS di S. Christian Collins · Sintesi FluidSynth (LGPL-2.1) · Sincronia Ableton Link (GPL-2.0) · App Tauri (MIT/Apache-2.0) · Caratteri Manrope, Zalando Sans, DM Mono, Noto Music, Bravura (SIL OFL)"}</p>`)
    + `<p class="copyright">${t("© 2026 Symboolic S.r.l. — Tutti i diritti riservati.")}</p>`;
}
const PANELS = { suono: ["Suono", panelSuono], melodia: ["Melodia", panelMelodia], armonia: ["Armonia", panelArmonia], ensemble: ["Ensemble", panelEnsemble], sistema: ["Sistema", panelSistema], about: ["Informazioni", panelAbout] };
function renderPanel() {
  if (openMenu === "pop-style") return renderPop();
  const [title, fn] = PANELS[openMenu];
  const btn = document.querySelector(`.nav-item[data-menu="${openMenu}"]`), W = document.body.clientWidth;
  const p = $("panel"); p.hidden = false; $("scrim").hidden = false; $("pop").hidden = true;
  p.style.left = (btn ? Math.max(20, Math.min(btn.getBoundingClientRect().left - 8, W - 400)) : (W - 380) / 2) + "px";
  const scroll = p.scrollTop;
  setHTML(p, `<div class="p-head"><h2>${esc(t(title))}</h2><button class="close" data-close aria-label="${esc(t("Chiudi"))}">${ICON.close}</button></div>${fn()}`);
  p.scrollTop = scroll;
}
// popover dello stile, sopra il primo chip della barra di stato
function renderPop() {
  const s = S.settings, p = $("pop"), chip = document.querySelector('.schip[data-open="pop-style"]');
  $("panel").hidden = true; $("scrim").hidden = false; p.hidden = false;
  const r = chip.getBoundingClientRect(), app = $("app").getBoundingClientRect();
  p.style.left = (r.left - app.left) + "px"; p.style.bottom = (app.bottom - r.top + 10) + "px";
  setHTML(p, `<span class="eyebrow">${esc(t("Stile"))}</span>` + S.styles.map((x) => `<button class="opt ${x.key === s.style ? "on" : ""}" data-set="style" data-val='${esc(JSON.stringify(x.key))}'>
      <span><b>${esc(styleName(x.key, x.name))}</b><small>${esc(t(STYLE_INFO[x.key] || "{bpm} bpm", { bpm: x.bpm }))}</small></span>${x.key === s.style ? ICON.check : ""}</button>`).join(""));
}
function setMenu(m, force) {
  openMenu = openMenu === m && !force ? null : m;
  if (!openMenu) { $("panel").hidden = true; $("pop").hidden = true; $("scrim").hidden = true; }
  if (S) render();
}

// ------------------------------------------------------------------ interazioni
document.addEventListener("click", (e) => {
  if (e.target.closest("[data-advanced]")) { showAdvanced = !showAdvanced; localStorage.setItem("kp-advanced", showAdvanced ? "open" : "closed"); return renderPanel(); }
  const link = e.target.closest("[data-url]");
  if (link) { e.preventDefault(); return openUrl(link.dataset.url); }
  const b = e.target.closest("button");
  if (e.target.id === "scrim" || (b && b.hasAttribute("data-close"))) return setMenu(null);
  if (!b) return;
  if (b.dataset.langPick) { langPref = b.dataset.langPick; localStorage.setItem("kp-lang", langPref); applyStaticI18n(); send("lang", { value: lang() }); return render(); }
  if (b.dataset.notationPick) { notationPref = b.dataset.notationPick; localStorage.setItem("kp-notation", notationPref); lastStateLine = ""; return render(); }
  if (b.dataset.themePick) { theme = b.dataset.themePick; localStorage.setItem("kp-theme", theme); applyTheme(); return render(); }
  if (b.dataset.menu) return setMenu(b.dataset.menu);
  if (b.dataset.open) return setMenu(b.dataset.open);
  if (b.dataset.set) { set(b.dataset.set, JSON.parse(b.dataset.val)); if (openMenu === "pop-style" && b.dataset.set === "style") setMenu(null); return; }
  if (b.dataset.cmd) return send(b.dataset.cmd);
  if (b.id === "toggle-active") return set("enabled", !(S && S.enabled));
});
// cursori del volume: aggiornano l'etichetta mentre si trascina, inviano il valore al rilascio
document.addEventListener("input", (e) => {
  const r = e.target; if (!r.dataset || !r.dataset.slide) return;
  const pct = Math.round(r.value / r.max * 100); r.style.setProperty("--v", pct + "%"); r.nextElementSibling.textContent = pct + "%";
});
document.addEventListener("change", (e) => {
  if (e.target.id === "name-input") set("player_name", e.target.value.trim());
  if (e.target.dataset && e.target.dataset.slide) set(e.target.dataset.slide, Number(e.target.value));
});
document.addEventListener("keydown", (e) => { if (e.key === "Escape") setMenu(null); });
// avvisi del motore: compaiono per qualche secondo nell'etichetta della mascotte
function toast(text) { toastText = text; toastUntil = performance.now() + 5000; noticeUntil = performance.now() + 2000; if (S) renderMascotChip(); setTimeout(() => S && renderMascotChip(), 5100); }
