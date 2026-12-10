// A small QR code maker for the phone pairing link (byte mode, error correction level M,
// versions 1 to 6: up to 106 bytes). SkeinQR.svg(text) returns an SVG picture of it.
// Written for Skein; it follows the QR code standard (ISO/IEC 18004).
(function () {
  "use strict";
  // Per version at level M: [total codewords, error correction codewords per block, blocks].
  const SPEC = [null, [26, 10, 1], [44, 16, 1], [70, 26, 1], [100, 18, 2], [134, 24, 2], [172, 16, 4]];
  const ALIGN = [null, [], [6, 18], [6, 22], [6, 26], [6, 30], [6, 34]];

  // Arithmetic in GF(256) for the Reed-Solomon error correction.
  const EXP = new Array(512), LOG = new Array(256);
  for (let i = 0, x = 1; i < 255; i++) {
    EXP[i] = x; LOG[x] = i;
    x <<= 1; if (x & 256) x ^= 0x11d;
  }
  for (let i = 255; i < 512; i++) EXP[i] = EXP[i - 255];
  const mul = (a, b) => (a && b ? EXP[LOG[a] + LOG[b]] : 0);
  function eccFor(data, n) {
    let g = [1];
    for (let i = 0; i < n; i++) {
      const next = new Array(g.length + 1).fill(0);
      for (let j = 0; j < g.length; j++) { next[j] ^= g[j]; next[j + 1] ^= mul(g[j], EXP[i]); }
      g = next;
    }
    const msg = data.concat(new Array(n).fill(0));
    for (let i = 0; i < data.length; i++) {
      const c = msg[i];
      if (c) for (let j = 0; j < g.length; j++) msg[i + j] ^= mul(g[j], c);
    }
    return msg.slice(data.length);
  }

  function codewords(bytes) {
    let version = 0;
    for (let v = 1; v <= 6; v++) {
      const [total, ec, blocks] = SPEC[v];
      if (4 + 8 + bytes.length * 8 <= (total - ec * blocks) * 8) { version = v; break; }
    }
    if (!version) throw new Error("too long for a QR code here");
    const [total, ec, blocks] = SPEC[version];
    const capacity = total - ec * blocks;
    const bits = [];
    const put = (value, len) => { for (let i = len - 1; i >= 0; i--) bits.push((value >>> i) & 1); };
    put(0b0100, 4);
    put(bytes.length, 8);
    for (const b of bytes) put(b, 8);
    put(0, Math.min(4, capacity * 8 - bits.length));
    while (bits.length % 8) bits.push(0);
    const data = [];
    for (let i = 0; i < bits.length; i += 8) data.push(bits.slice(i, i + 8).reduce((a, b) => (a << 1) | b, 0));
    for (let pad = 0xec; data.length < capacity; pad ^= 0xec ^ 0x11) data.push(pad);
    // Split into blocks, add error correction, interleave.
    const size = capacity / blocks, parts = [], eccs = [];
    for (let b = 0; b < blocks; b++) { const part = data.slice(b * size, (b + 1) * size); parts.push(part); eccs.push(eccFor(part, ec)); }
    const out = [];
    for (let i = 0; i < size; i++) for (const p of parts) out.push(p[i]);
    for (let i = 0; i < ec; i++) for (const e of eccs) out.push(e[i]);
    return { version, out };
  }

  function build(version, words, mask) {
    const n = 17 + 4 * version;
    const dark = Array.from({ length: n }, () => new Array(n).fill(false));
    const fixed = Array.from({ length: n }, () => new Array(n).fill(false));
    const set = (r, c, on) => { if (r >= 0 && c >= 0 && r < n && c < n) { dark[r][c] = on; fixed[r][c] = true; } };
    // Finder patterns with their white borders.
    for (const [r0, c0] of [[0, 0], [0, n - 7], [n - 7, 0]]) {
      for (let r = -1; r <= 7; r++) for (let c = -1; c <= 7; c++) {
        const ring = Math.max(Math.abs(r - 3), Math.abs(c - 3));
        set(r0 + r, c0 + c, ring !== 2 && ring !== 4);
      }
    }
    // Timing lines.
    for (let i = 8; i < n - 8; i++) { set(6, i, i % 2 === 0); set(i, 6, i % 2 === 0); }
    // Alignment patterns.
    const at = ALIGN[version];
    for (const r of at) for (const c of at) {
      if ((r === 6 && c === 6) || (r === 6 && c === at[at.length - 1]) || (r === at[at.length - 1] && c === 6)) continue;
      for (let dr = -2; dr <= 2; dr++) for (let dc = -2; dc <= 2; dc++) set(r + dr, c + dc, Math.max(Math.abs(dr), Math.abs(dc)) !== 1);
    }
    // Format information (level M = 00, then the mask), twice, and the dark module.
    const fdata = mask; // (0b00 << 3) | mask
    let rem = fdata;
    for (let i = 0; i < 10; i++) rem = (rem << 1) ^ ((rem >>> 9) * 0x537);
    const fbits = ((fdata << 10) | rem) ^ 0x5412;
    const bit = (i) => ((fbits >>> i) & 1) === 1;
    for (let i = 0; i <= 5; i++) set(i, 8, bit(i));
    set(7, 8, bit(6)); set(8, 8, bit(7)); set(8, 7, bit(8));
    for (let i = 9; i < 15; i++) set(8, 14 - i, bit(i));
    for (let i = 0; i < 8; i++) set(8, n - 1 - i, bit(i));
    for (let i = 8; i < 15; i++) set(n - 15 + i, 8, bit(i));
    set(n - 8, 8, true);
    // The data, in two-column zigzags from the bottom right, masked.
    const flip = [
      (r, c) => (r + c) % 2 === 0, (r) => r % 2 === 0, (r, c) => c % 3 === 0, (r, c) => (r + c) % 3 === 0,
      (r, c) => (Math.floor(r / 2) + Math.floor(c / 3)) % 2 === 0, (r, c) => ((r * c) % 2) + ((r * c) % 3) === 0,
      (r, c) => (((r * c) % 2) + ((r * c) % 3)) % 2 === 0, (r, c) => (((r + c) % 2) + ((r * c) % 3)) % 2 === 0,
    ][mask];
    let i = 0;
    const total = words.length * 8;
    for (let right = n - 1; right >= 1; right -= 2) {
      if (right === 6) right = 5;
      for (let vert = 0; vert < n; vert++) {
        for (let j = 0; j < 2; j++) {
          const c = right - j, up = ((right + 1) & 2) === 0, r = up ? n - 1 - vert : vert;
          if (fixed[r][c]) continue;
          const on = i < total ? ((words[i >>> 3] >>> (7 - (i & 7))) & 1) === 1 : false;
          i++;
          dark[r][c] = on !== flip(r, c);
        }
      }
    }
    return dark;
  }

  function penalty(m) {
    const n = m.length;
    let score = 0, darkCount = 0;
    const lines = [];
    for (let r = 0; r < n; r++) { lines.push(m[r]); lines.push(m.map((row) => row[r])); }
    for (const line of lines) {
      let run = 1;
      for (let k = 1; k <= n; k++) {
        if (k < n && line[k] === line[k - 1]) run++;
        else { if (run >= 5) score += run - 2; run = 1; }
      }
      const s = line.map((v) => (v ? "1" : "0")).join("");
      for (const pat of ["10111010000", "00001011101"]) for (let k = s.indexOf(pat); k >= 0; k = s.indexOf(pat, k + 1)) score += 40;
    }
    for (let r = 0; r < n - 1; r++) for (let c = 0; c < n - 1; c++) {
      const v = m[r][c];
      if (v === m[r][c + 1] && v === m[r + 1][c] && v === m[r + 1][c + 1]) score += 3;
    }
    for (const row of m) for (const v of row) if (v) darkCount++;
    score += 10 * Math.floor(Math.abs((darkCount * 100) / (n * n) - 50) / 5);
    return score;
  }

  function matrix(text) {
    const { version, out } = codewords(Array.from(new TextEncoder().encode(String(text))));
    let best = null, bestScore = Infinity;
    for (let mask = 0; mask < 8; mask++) {
      const m = build(version, out, mask), s = penalty(m);
      if (s < bestScore) { best = m; bestScore = s; }
    }
    return best;
  }

  function svg(text, label) {
    const m = matrix(text), n = m.length, q = 4;
    let d = "";
    for (let r = 0; r < n; r++) for (let c = 0; c < n; c++) if (m[r][c]) d += `M${c + q} ${r + q}h1v1h-1z`;
    return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${n + 2 * q} ${n + 2 * q}" shape-rendering="crispEdges" role="img" aria-label="${label || "QR code"}"><rect width="100%" height="100%" fill="#fff"/><path d="${d}" fill="#000"/></svg>`;
  }

  window.SkeinQR = { svg, matrix };
})();
