"use strict";
// Animated core shown on the empty conversation screen. Decorative only:
// it reads no data and calls no API.
(() => {
  const TAU = Math.PI * 2;
  const calm = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const points = Array.from({length: 420}, (_, i) => {
    const y = 1 - 2 * (i + .5) / 420, r = Math.sqrt(1 - y * y), a = i * 2.39996;
    return [Math.cos(a) * r, y, Math.sin(a) * r];
  });
  function frame(ms) {
    const host = document.querySelector(".welcome .orb");
    if (host && host.clientWidth) {
      let canvas = host.querySelector("canvas");
      if (!canvas) { canvas = document.createElement("canvas"); host.append(canvas); }
      const size = host.clientWidth, ratio = Math.min(devicePixelRatio || 1, 2);
      if (canvas.width !== Math.round(size * ratio)) canvas.width = canvas.height = Math.round(size * ratio);
      const x = canvas.getContext("2d"), t = calm ? 0 : ms / 1000, c = size / 2, s = size * .3;
      x.setTransform(ratio, 0, 0, ratio, 0, 0); x.clearRect(0, 0, size, size);
      x.fillStyle = "#1fa8ff";
      for (const [px, py, pz] of points) {
        const a = t * .35, X = px * Math.cos(a) + pz * Math.sin(a), Z = pz * Math.cos(a) - px * Math.sin(a);
        x.globalAlpha = .2 + (Z + 1) * .35;
        x.fillRect(c + X * s, c + py * s, Z + 1.6, Z + 1.6);
      }
      x.strokeStyle = "#2f5bff"; x.globalAlpha = .7;
      for (const [r, speed, dash] of [[1.3, .5, [50, 16]], [1.5, -.3, [3, 9]]]) {
        x.save(); x.translate(c, c); x.rotate(t * speed); x.setLineDash(dash); x.lineWidth = 2;
        x.beginPath(); x.arc(0, 0, s * r, 0, TAU); x.stroke(); x.restore();
      }
      x.globalAlpha = 1; x.fillStyle = "#eaf8ff"; x.textAlign = "center"; x.textBaseline = "middle";
      x.font = "700 " + Math.max(16, s * .26) + "px system-ui, sans-serif";
      x.fillText("J A R V I S", c, c);
    }
    requestAnimationFrame(frame);
  }
  requestAnimationFrame(frame);
})();
