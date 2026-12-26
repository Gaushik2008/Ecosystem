"use strict";
/* Shared speaker for the assistant page (/) and the Command Centre (/hq).
   Settings, mute and the voice itself come from the server, so every client behaves the same.
   Text is spoken sentence by sentence: the first sentence starts while later ones are still being
   written or synthesised. One utterance at a time; anything newer, Escape, mute or another
   speaker empties the queue at once. Nothing runs while nothing is being said. */
function JarvisSpeech({auth, onState = () => {}, onNote = () => {}}) {
  const tts = window.speechSynthesis, ME = "web" + Date.now().toString(36) + Math.random().toString(36).slice(2, 8);
  const v = {me: ME, on: false, sp: null, local: null, speaking: false, playing: false, quietUntil: 0};
  let gen = 0, abort = new AbortController(), actx = null, node = null, queue = [], open = false, pumping = false, wake = null, preview = false, watching = false;

  const call = async (path, body) => {
    const r = await fetch("/v1" + path, {method: body ? "POST" : "GET", cache: "no-store", body: body ? JSON.stringify(body) : undefined,
      headers: {Authorization: "Bearer " + auth(), ...(body ? {"Content-Type": "application/json"} : {})}});
    const j = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(j.error || "Request failed.");
    return j;
  };
  v.call = call;
  v.load = async () => { const s = await call("/voice/status"); v.local = s.available; v.sp = s.speech; v.on = !!s.speech?.settings.enabled; onState(); return s; };
  v.set = async o => { v.sp = await call("/voice/settings", o); v.on = v.sp.settings.enabled; if (!v.on) v.halt(); onState(); };

  /* What is said aloud: no code, no Markdown marks, no table rows, no raw links or file paths. */
  v.clean = t => String(t).replace(/```[\s\S]*?(```|$)/g, " ").replace(/`([^`]*)`/g, "$1")
    .replace(/!?\[([^\]]*)\]\([^)]*\)/g, "$1").replace(/https?:\/\/\S+/g, "a link").replace(/(^|[\s(])(?:~|\.{1,2})?(?:\/[\w.@-]+){2,}\/?/g, "$1a file path")
    .replace(/^\s*\|.*\|\s*$/gm, " ").replace(/^\s{0,3}(#{1,6}|>|[-*+]|\d+[.)])\s+/gm, "")
    .replace(/[*_~]{1,3}/g, "").replace(/\s+/g, " ").trim();
  /* Whole sentences, grouped into pieces of about 120 characters. The first piece is one sentence only,
     so speech starts as soon as possible. */
  const pieces = t => { const out = []; let cur = "";
    for (const part of t.match(/[^.!?\n]+[.!?]*\s*/g) || [t]) { if (cur && ((cur + part).length > 120 || !out.length)) { out.push(cur); cur = ""; } cur += part; }
    if (cur.trim()) out.push(cur);
    return out.map(c => c.trim().slice(0, 700)).filter(c => /[\p{L}\p{N}]/u.test(c)); };

  /* Stop this page's audio now, drop everything queued and cancel requests still on their way. */
  v.halt = () => { gen++; spokenPieces = 0; abort.abort(); abort = new AbortController(); queue = []; open = false; pumping = false; try { node?.stop(); } catch {} node = null; v.playing = false;
    tts?.cancel(); wake?.(); if (v.speaking) { v.speaking = false; onState(); } };

  const play = (buf, volume, my) => new Promise(async (done, fail) => { try {
    actx = actx || new AudioContext();
    if (actx.state !== "running") await Promise.race([actx.resume(), new Promise(r => setTimeout(r, 1500))]);
    if (actx.state !== "running") throw Object.assign(new Error("Sound is blocked until you click or type on this page."), {blocked: true});
    const data = await actx.decodeAudioData(buf);
    if (my !== gen) return done();
    const src = actx.createBufferSource(), gain = actx.createGain();
    gain.gain.value = volume; src.buffer = data; src.connect(gain); gain.connect(actx.destination);
    src.onended = () => { v.playing = false; done(); }; node = src; src.start(); v.playing = true;
  } catch (e) { fail(e); } });
  const browserSay = (t, cfg, my) => new Promise(done => { if (!tts || my !== gen) return done();
    const u = new SpeechSynthesisUtterance(t); u.volume = cfg.volume; u.rate = cfg.rate; u.onend = u.onerror = done;
    setTimeout(done, 4000 + t.length * 150);  /* some engines never report the end */
    tts.speak(u); });
  const fetchAudio = async text => {
    const r = await fetch("/v1/voice/speak", {method: "POST", cache: "no-store", signal: abort.signal,  /* halt() cancels it; the server then skips the work */ headers: {Authorization: "Bearer " + auth(), "Content-Type": "application/json"},
      body: JSON.stringify(preview ? {text, owner: ME, preview: true} : {text, owner: ME})});
    if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || "Speech failed.");
    return r.arrayBuffer();
  };
  /* Plays the queue in order. While one piece plays, the next is already being synthesised. */
  async function pump(my) {
    pumping = true; v.speaking = true; onState();
    const cfg = v.sp.settings; let ahead = null, browser = v.sp.active === "browser";
    try {
      while (my === gen) {
        if (!queue.length) { if (!open) break; await new Promise(r => { wake = r; }); continue; }
        const text = queue.shift();
        if (browser) { await browserSay(text, cfg, my); continue; }
        const cur = ahead && ahead.text === text ? ahead.audio : fetchAudio(text);
        ahead = queue.length ? {text: queue[0], audio: fetchAudio(queue[0])} : null;
        ahead?.audio.catch(() => {});
        try { const buf = await cur; if (my !== gen) break; await play(buf, cfg.volume, my); }
        catch (e) {
          if (my !== gen) break;
          onNote("voice · " + e.message + (e.blocked || cfg.fallback === "none" ? "" : " Using the browser voice."));
          if (e.blocked || cfg.fallback === "none") { queue = []; open = false; break; }
          browser = true; ahead = null; await browserSay(text, cfg, my);
        }
      }
    } finally { if (my === gen) { pumping = false; v.speaking = false; onState(); } }
  }
  /* A long reply is not read out in full: after about a minute of speech the rest stays on screen. */
  const MAX_PIECES = 8; let spokenPieces = 0;
  const enqueue = parts => { if (spokenPieces >= MAX_PIECES) return; if (spokenPieces + parts.length > MAX_PIECES) parts = [...parts.slice(0, MAX_PIECES - spokenPieces), "The rest is on your screen."]; spokenPieces += parts.length;
    if (!parts.length) return; queue.push(...parts); if (queue.length > 60) queue.length = 60; if (pumping) wake?.(); else pump(gen); };
  const allowed = o => { const cfg = v.sp?.settings; return !!cfg && !!v.sp.active && (o?.preview || (v.on && cfg.auto)); };

  /* Speak one finished text. `once` names an announcement that every open window receives: only
     the first window to claim it speaks. */
  v.speak = async (t, o = {}) => {
    if (!t || !allowed(o)) return;
    if (o.once) { try { if (!(await call("/voice/claim", {owner: ME, key: String(o.once).slice(0, 80)})).ok) return; } catch { return; } }
    v.halt(); preview = !!o.preview; enqueue(pieces(v.clean(t)));
  };
  /* Speak a reply while it is still being written: push() takes the whole text so far, end() the
     final text. Only complete sentences outside code blocks are released. */
  v.stream = () => {
    if (!allowed()) return {push() {}, end() {}};
    v.halt(); preview = false; open = true;
    const my = gen; let done = 0;
    const take = (raw, final) => {
      if (my !== gen) return;
      let cut = final ? raw.length : Math.max(raw.lastIndexOf(". "), raw.lastIndexOf("! "), raw.lastIndexOf("? "), raw.lastIndexOf("\n")) + 1;
      /* A slow model takes seconds to finish a long first sentence: start speaking at its first clause. */
      if (!final && !done && !cut && raw.length >= 80 && !raw.includes("```")) cut = Math.max(raw.lastIndexOf(", "), raw.lastIndexOf("; "), raw.lastIndexOf(": ")) + 1;
      if (!final && raw.slice(0, cut).split("```").length % 2 === 0) cut = raw.lastIndexOf("```", cut);  /* inside a code block: wait */
      if (cut > done) { const part = raw.slice(done, cut); done = cut; enqueue(pieces(v.clean(part))); }
      if (final) { open = false; wake?.(); if (!pumping && v.speaking) { v.speaking = false; onState(); } }
    };
    return {push: raw => take(String(raw || ""), false), end: raw => take(String(raw || ""), true)};
  };
  /* Stop everywhere: this page at once, the other clients through the server. */
  v.stop = () => { v.halt(); if (auth()) call("/voice/stop", {owner: ME}).catch(() => {}); return "stopped"; };
  /* Another speaker started, someone pressed stop, or the settings changed. */
  v.onEvent = e => {
    if (e.category === "voice.settings") return v.load().catch(() => {});
    if (e.entity_id === ME) return;
    v.halt(); if (e.state === "speaking") v.quietUntil = Date.now() + 15000;
  };
  /* For a page without its own event stream: follow voice events only. */
  v.watch = async () => {
    if (watching) return; watching = true;
    try { while (auth()) {
      try {
        const r = await fetch("/v1/events", {headers: {Authorization: "Bearer " + auth()}, cache: "no-store"});
        if (!r.ok) throw 0;
        const reader = r.body.getReader(), dec = new TextDecoder(); let buf = "";
        for (;;) { const {value, done} = await reader.read(); if (done) break; buf += dec.decode(value, {stream: true}); let k;
          while ((k = buf.indexOf("\n\n")) >= 0) { const block = buf.slice(0, k); buf = buf.slice(k + 2);
            const data = block.split("\n").filter(l => l.startsWith("data:")).map(l => l.slice(5).trim()).join("");
            if (!data) continue;
            try { const e = JSON.parse(data); if (String(e.category || "").startsWith("voice.")) v.onEvent(e); } catch {} } }
      } catch {}
      await new Promise(r => setTimeout(r, 5000));
    } } finally { watching = false; }
  };
  addEventListener("pagehide", () => { v.halt(); try { actx?.close(); } catch {} actx = null; });
  return v;
}
