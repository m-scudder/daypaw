/* The cat on the floor of the page: a small skeleton, drawn on a canvas.
   Paws stay where they land, a walk turns into a gallop with speed, and at rest it sits, washes, stretches or sleeps.
   Units are pixels at size 1. The ground is y = 0, up is negative, and it is drawn facing right. */
window.DayCat = function (canvas) {
  const c = canvas.getContext('2d'), TAU = Math.PI * 2, rad = d => d * Math.PI / 180, calm = matchMedia('(prefers-reduced-motion:reduce)').matches;
  const cl = (v, a = 0, b = 1) => Math.max(a, Math.min(b, v)), mix = (a, b, t) => a + (b - a) * t, ss = (a, b, v) => { v = cl((v - a) / (b - a)); return v * v * (3 - 2 * v) }, frac = v => v - Math.floor(v);
  const INK = '#2b160d', FUR = '#ee8420', DARK = '#c4600d', FAR = '#cd6c14', CREAM = '#fff0dc';

  /* hip, shoulder, arch of the back, head and its tilt, four paws (near/far, hind/front), flat hind foot, tail angle and curl, ears back, eyes open, sleep */
  const P = {
    stand:   { hx: -27, hy: -45, sx: 25, sy: -44, ar: 2, x: 47, y: -67, r: 2, nhx: -30, nhy: 0, fhx: -22, fhy: 0, nfx: 24, nfy: 0, ffx: 31, ffy: 0, lay: 0, ta: 212, tc: 8, e: 0, o: 1, z: 0 },
    sit:     { hx: -15, hy: -18, sx: 9, sy: -42, ar: 5, x: 21, y: -72, r: 0, nhx: 5, nhy: 0, fhx: 9, fhy: 0, nfx: 17, nfy: 0, ffx: 23, ffy: 0, lay: 1, ta: 168, tc: -3, e: 0, o: 1, z: 0 },
    wash:    { hx: -15, hy: -18, sx: 8, sy: -41, ar: 7, x: 21, y: -65, r: 24, nhx: 5, nhy: 0, fhx: 9, fhy: 0, nfx: 33, nfy: -53, ffx: 21, ffy: 0, lay: 1, ta: 168, tc: -3, e: .1, o: .12, z: 0 },
    wave:    { hx: -15, hy: -18, sx: 7, sy: -43, ar: 4, x: 18, y: -74, r: -6, nhx: 5, nhy: 0, fhx: 9, fhy: 0, nfx: 42, nfy: -56, ffx: 19, ffy: 0, lay: 1, ta: 172, tc: 5, e: 0, o: 1, z: 0 },
    stretch: { hx: -24, hy: -47, sx: 17, sy: -19, ar: -5, x: 37, y: -32, r: -16, nhx: -28, nhy: 0, fhx: -21, fhy: 0, nfx: 47, nfy: 0, ffx: 54, ffy: 0, lay: 0, ta: 236, tc: 8, e: .35, o: .08, z: 0 },
    worry:   { hx: -23, hy: -35, sx: 20, sy: -29, ar: 5, x: 42, y: -36, r: 8, nhx: -24, nhy: 0, fhx: -17, fhy: 0, nfx: 23, nfy: 0, ffx: 30, ffy: 0, lay: .25, ta: 172, tc: 2, e: 1, o: 1.25, z: 0 },
    sleep:   { hx: -15, hy: -15, sx: 10, sy: -14, ar: 6, x: 25, y: -14, r: 16, nhx: 3, nhy: 0, fhx: 6, fhy: 0, nfx: 29, nfy: 0, ffx: 24, ffy: 0, lay: 1, ta: 22, tc: 0, e: .15, o: 0, z: 1 }
  };
  const cur = { ...P.sit };
  let W = 0, H = 0, size = 1, t = 0, last = 0, x = null, tx = 0, v = 0, dir = 1, face = 1, ph = 0, gal = 0, mw = 0, moving = false, still = 0, napping = false, act = null, actEnd = 0, nextIdle = 5, blink = 3, flick = 4, gx = 0, gy = 0, look = 0, lookY = 0;

  function fit() { size = innerWidth < 861 ? .66 : 1; W = 210 * size; H = 132 * size; const d = Math.min(devicePixelRatio || 1, 2.5); canvas.style.width = W + 'px'; canvas.style.height = H + 'px'; canvas.width = Math.round(W * d); canvas.height = Math.round(H * d); c.setTransform(d * size, 0, 0, d * size, 105 * d * size, 116 * d * size) }

  /* ---- drawing helpers ---- */
  const disc = (p, x, y, r) => { p.moveTo(x + r, y); p.arc(x, y, r, 0, TAU) };
  function limb(p, a, r1, b, r2) { const an = Math.atan2(b[1] - a[1], b[0] - a[0]), s = Math.sin(an), k = Math.cos(an); disc(p, a[0], a[1], r1); disc(p, b[0], b[1], r2); p.moveTo(a[0] + s * r1, a[1] - k * r1); p.lineTo(b[0] + s * r2, b[1] - k * r2); p.lineTo(b[0] - s * r2, b[1] + k * r2); p.lineTo(a[0] - s * r1, a[1] + k * r1); p.closePath() }
  function joint(a, b, l1, l2, bend) { const dx = b[0] - a[0], dy = b[1] - a[1], d = cl(Math.hypot(dx, dy), Math.abs(l1 - l2) + .5, l1 + l2 - .3), an = Math.atan2(dy, dx) + bend * Math.acos(cl((l1 * l1 + d * d - l2 * l2) / (2 * l1 * d), -1, 1)); return [a[0] + Math.cos(an) * l1, Math.min(-6.5, a[1] + Math.sin(an) * l1)] }
  const fill = (p, col) => { c.fillStyle = col; c.fill(p, 'nonzero') };
  function paw(x, y, tilt, far) { c.save(); c.translate(x, y); c.rotate(tilt); c.beginPath(); c.ellipse(1.5, -3.1, 6.6, 3.5, 0, 0, TAU); c.fillStyle = far ? '#e6cfae' : CREAM; c.fill(); if (!far) { c.strokeStyle = '#2b160d55'; c.lineWidth = .8; c.beginPath(); c.moveTo(4.2, -4.4); c.lineTo(4.8, -1.6); c.moveTo(6.3, -4); c.lineTo(6.7, -1.8); c.stroke() } c.restore() }

  /* where a paw is during a stride: planted while it carries weight, lifted while it swings */
  function step(off, home, stride, duty, lift) { const p = frac(ph - off), A = stride * duty / 2; if (p < duty) { const k = p / duty; return { x: home + mix(A, -A, k), y: 0, k: 1 - 2 * k, up: 0 } } const s = (p - duty) / (1 - duty), e = s * s * (3 - 2 * s); return { x: home + mix(-A, A, e), y: -lift * Math.sin(Math.PI * Math.pow(s, .8)), k: -1 + 2 * e, up: Math.sin(Math.PI * s) } }

  function hind(hip, f, lay, far) {
    const a = rad(mix(mix(24, 24 + f.k * 24, mw) + f.up * 34, 84, lay)), hock = [f.x - Math.sin(a) * 16, f.y - Math.cos(a) * 16 - 2], knee = joint(hip, hock, 23, 24, -1), p = new Path2D();
    limb(p, hip, mix(12.5, 14.5, lay), knee, 8); limb(p, knee, 7.6, hock, 4); limb(p, hock, 4, [f.x - 1, f.y - 3.4], 3.5); fill(p, far ? FAR : FUR); paw(f.x, f.y, f.up * .9, far);
    if (!far) { c.save(); c.clip(p, 'nonzero'); c.strokeStyle = DARK; c.lineWidth = 3; c.lineCap = 'round'; c.beginPath(); for (const k of [.45, .85]) { const q = [mix(hip[0], knee[0], k), mix(hip[1], knee[1], k)]; c.moveTo(q[0] - 15, q[1] - 1); c.quadraticCurveTo(q[0] - 9, q[1] + 3, q[0] - 3, q[1] + 1) } c.stroke(); c.restore() }
  }
  function fore(sh, f, far, wag) {
    const b = rad(mix(12 + f.k * 10 * mw, -46, f.up)), wrist = [f.x - Math.sin(b) * 9, f.y - Math.cos(b) * 9 - 1], el = joint(sh, wrist, 21, 21, 1), p = new Path2D();
    limb(p, sh, 9.5, el, 6.2); limb(p, el, 6, wrist, 4.1); limb(p, wrist, 4.1, [f.x, f.y - 3.4], 3.6); fill(p, far ? FAR : FUR); paw(f.x, f.y, f.up * .8 + wag, far);
    if (!far) { c.save(); c.clip(p, 'nonzero'); c.strokeStyle = DARK; c.lineWidth = 2.4; c.beginPath(); for (const k of [.3, .62]) { const q = [mix(el[0], wrist[0], k), mix(el[1], wrist[1], k)]; c.moveTo(q[0] - 8, q[1]); c.lineTo(q[0] - .5, q[1] + 1) } c.stroke(); c.restore() }
  }
  function tail(base, front) {
    const n = 15, L = 4.5, amp = mix(5, 3, gal) * (1 - cur.z), pts = [base]; let a = cur.ta - 24 * gal * mw;
    for (let i = 0; i < n; i++) { const w = i / n, wave = Math.sin(t * mix(1.7, 7, mw) - i * .42) * amp * w * 2.2 + Math.sin(t * 5.3) * (i > 10 ? 6 : 0) * (1 - mw) * (1 - cur.z) * ss(.4, .8, Math.sin(t * .7)); a += cur.tc * mix(1, w * 2, .5) * (1 - .55 * gal * mw); const q = pts[i], an = rad(a + wave * 3); let nx = q[0] + Math.cos(an) * L, ny = q[1] + Math.sin(an) * L; if (ny > -3.2) { ny = -3.2; nx = q[0] + (Math.cos(an) < 0 ? -L : L) } pts.push([nx, ny]) }
    const puff = 1 + .7 * ss(.6, 1, cur.e), p = new Path2D(); for (let i = 0; i < n; i++) limb(p, pts[i], mix(4.7, 3.5, i / n) * puff, pts[i + 1], mix(4.7, 3.5, (i + 1) / n) * puff); fill(p, front ? FUR : '#e27a1a');
    const q = new Path2D(); limb(q, pts[n - 2], 3.75 * puff, pts[n], 3.45 * puff); for (const i of [4, 7, 10]) limb(q, pts[i], mix(4.7, 3.5, i / n) * puff, [mix(pts[i][0], pts[i + 1][0], .45), mix(pts[i][1], pts[i + 1][1], .45)], mix(4.7, 3.5, i / n) * puff); fill(q, DARK)
  }
  function head(hx, hy, tilt) {
    c.save(); c.translate(hx, hy); c.rotate(tilt); const e = cur.e, fl = flick < 0 ? Math.sin(-flick * 34) * .22 : 0;
    const ear = (x, y, r, far) => { c.save(); c.translate(x, y); c.rotate(r - e * (far ? .75 : .95) + (far ? 0 : fl)); c.beginPath(); c.moveTo(-6.6, 3); c.quadraticCurveTo(-5.2, -8, .6, -13.4); c.quadraticCurveTo(5.6, -7, 6.4, 3); c.closePath(); c.fillStyle = far ? FAR : FUR; c.fill(); if (!far) { c.beginPath(); c.moveTo(-2.8, 1.5); c.quadraticCurveTo(-1.8, -6, 1, -9.4); c.quadraticCurveTo(3.6, -5, 4, 1.5); c.closePath(); c.fillStyle = '#f0a58b'; c.fill() } c.restore() };
    ear(6.4, -9.2, .34, true);
    const p = new Path2D(); p.ellipse(0, 0, 14.2, 12.6, 0, 0, TAU); p.moveTo(17, 3); p.ellipse(8.6, 3.4, 8.8, 7.4, .1, 0, TAU); fill(p, FUR); ear(-4.6, -9.4, -.22, false);
    c.save(); c.clip(p, 'nonzero'); c.fillStyle = CREAM; c.beginPath(); c.ellipse(12.4, 6.6, 7.6, 5.7, .12, 0, TAU); c.fill(); c.strokeStyle = DARK; c.lineWidth = 2.3; c.lineCap = 'round'; c.beginPath(); c.moveTo(-1.5, -13); c.lineTo(.3, -7.2); c.moveTo(3, -13); c.lineTo(3.8, -8); c.moveTo(7.2, -12); c.lineTo(7, -8.4); c.moveTo(-14, -.5); c.quadraticCurveTo(-9, 1.4, -5.4, .6); c.moveTo(-13, 5.4); c.quadraticCurveTo(-8, 6.6, -4.4, 4.8); c.stroke(); c.restore();
    /* eyes */
    const o = cur.o * (blink < 0 ? Math.abs(blink + .08) / .08 : 1);
    for (const [ex, ey, rx, far] of [[12.2, -2.6, 2, 1], [5.2, -2.2, 3.5, 0]]) { if (o < .22) { c.strokeStyle = INK; c.lineWidth = 1.5; c.beginPath(); c.moveTo(ex - rx, ey); c.quadraticCurveTo(ex, ey + 2.6, ex + rx, ey - .3); c.stroke() } else { const ry = 3.7 * Math.min(1.15, o); c.save(); c.beginPath(); c.ellipse(ex, ey, rx, ry, .12, 0, TAU); c.fillStyle = '#cfdc72'; c.fill(); c.clip(); const w = mix(.42, .8, ss(1, 1.25, cur.o)) * rx; c.fillStyle = INK; c.beginPath(); c.ellipse(ex + look * rx * .3 + .3, ey + lookY, w, ry * .92, 0, 0, TAU); c.fill(); c.fillStyle = '#fff'; c.beginPath(); c.arc(ex + 1, ey - 1.3, .85, 0, TAU); c.fill(); c.restore(); c.strokeStyle = INK; c.lineWidth = 1.15; c.beginPath(); c.ellipse(ex, ey, rx, ry, .12, Math.PI * 1.02, Math.PI * 1.98); c.stroke() } }
    c.fillStyle = '#d9685c'; c.beginPath(); c.moveTo(14.2, 1.5); c.lineTo(18, 1.3); c.quadraticCurveTo(17.6, 3.8, 16.3, 4.1); c.closePath(); c.fill();
    c.strokeStyle = INK; c.lineWidth = 1; c.beginPath(); c.moveTo(16.3, 4.1); c.lineTo(16, 5.7); c.quadraticCurveTo(13.6, 8.3, 10.8, 6.7); c.stroke();
    if (act === 'wash') { c.fillStyle = '#e97f86'; c.beginPath(); c.ellipse(16, 8, 2.2, 1.6 + 1.5 * Math.max(0, Math.sin(t * 9)), .3, 0, TAU); c.fill() }
    if (act === 'stretch' && cur.o < .4) { c.fillStyle = '#7a2a2a'; c.beginPath(); c.ellipse(14.4, 8, 2.8, 3.4, .2, 0, TAU); c.fill(); c.fillStyle = '#e97f86'; c.beginPath(); c.ellipse(14, 9.6, 1.9, 1.5, .2, 0, TAU); c.fill() }
    c.strokeStyle = '#2b160d8c'; c.lineWidth = .7; c.beginPath(); for (const k of [-1, .6, 2.2]) { c.moveTo(11, 5 + k); c.quadraticCurveTo(4, 5.4 + k * 2, -4, 5 + k * 3.8 + e * 3) } for (const k of [-1, 1]) { c.moveTo(17, 5.4 + k); c.lineTo(24, 4.8 + k * 3) } c.stroke(); c.restore()
  }

  function draw() {
    c.save(); c.setTransform(1, 0, 0, 1, 0, 0); c.clearRect(0, 0, canvas.width, canvas.height); c.restore(); c.save();
    const sq = Math.abs(face) < .16 ? .16 * (face < 0 ? -1 : 1) : face, stride = mix(50, 156, gal), duty = mix(.64, .36, gal), g = Math.cos(TAU * ph) * gal * mw, lift = mix(7, 15, gal), breath = Math.sin(t * mix(2.4, 1.5, cur.z));
    c.fillStyle = '#2b160d2e'; c.beginPath(); c.ellipse(0, 1, mix(44, 36, cur.lay), 3.6, 0, 0, TAU); c.fill(); c.scale(sq, 1);
    /* in a gallop the back folds as the hind paws reach forward and opens as they push off */
    const bob = mw * mix(Math.sin(TAU * 2 * ph) * 1.1, -Math.sin(TAU * (ph - .08)) * 4.5 - 2, gal), rock = Math.sin(TAU * (ph + .1)) * 5 * gal * mw;
    const hip = [cur.hx + g * 7, cur.hy + bob + rock], sh = [cur.sx - g * 6 + 3 * gal, cur.sy + bob - rock - breath * .35], ar = cur.ar + g * 10;
    const foot = (off, hx, px, py) => { const q = step(off, hx, stride, duty, lift); return { x: mix(px, q.x, mw), y: Math.min(0, mix(py, q.y, mw)), k: q.k, up: q.up * mw } };
    const nh = foot(0, -27, cur.nhx, cur.nhy), fh = foot(mix(.5, .12, gal), -25, cur.fhx, cur.fhy), nf = foot(mix(.25, .46, gal), 25, cur.nfx, cur.nfy), ff = foot(mix(.75, .6, gal), 27, cur.ffx, cur.ffy);
    let wag = 0; if (act === 'wave') { nf.x += Math.sin(t * 9) * 4 * (1 - mw); wag = -1.2 } if (act === 'wash') { nf.x += Math.sin(t * 4.5) * 2; nf.y += Math.sin(t * 9) * 2.6; wag = -.9 }
    const hd = [cur.x + 4 * gal * mw + (act === 'wash' ? Math.sin(t * 9) * .9 : 0), cur.y + 7 * gal * mw + bob * .35 + breath * .4 + (act === 'wash' ? Math.cos(t * 9) * 1.4 : 0)];
    /* spine: circles from rump to neck make one smooth body */
    const at = k => [mix(hip[0], sh[0], k), mix(hip[1], sh[1], k) - Math.sin(Math.PI * k) * ar], girth = k => (k < .4 ? mix(14.6, 13.2, ss(0, .4, k)) : k < .8 ? mix(13.2, 15.8, ss(.4, .8, k)) : mix(15.8, 13.6, ss(.8, 1, k))) + breath * .35 * Math.sin(Math.PI * k) + cur.z * 1.4;
    const body = new Path2D(); for (let i = 0; i <= 26; i++) { const k = i / 26, q = at(k); disc(body, q[0], q[1], girth(k)) } for (let i = 0; i <= 12; i++) { const k = i / 12, bx = mix(sh[0], hd[0] - 3, k), by = mix(sh[1] - 2, hd[1] + 3, k); disc(body, bx, by, mix(13.2, 10, k)) }
    const base = [hip[0] - 10, hip[1] - 6 + cur.lay * 11]; if (cur.z < .5) tail(base, false);
    hind([hip[0] + 3, hip[1] + 1], fh, cur.lay, true); fore([sh[0] + 3, sh[1] + 4], ff, true, 0);
    const top = Math.min(hip[1], sh[1]) - 17, low = Math.max(hip[1], sh[1]) + 15, gr = c.createLinearGradient(0, top, 0, low); gr.addColorStop(0, '#f6993a'); gr.addColorStop(.45, FUR); gr.addColorStop(1, '#dd7415'); fill(body, gr);
    c.save(); c.clip(body, 'nonzero'); c.fillStyle = '#ffe3c2'; c.beginPath(); c.ellipse(sh[0] + mix(10, 13, cur.lay), sh[1] + 6, 6.5, 13, mix(-.5, .1, cur.lay), 0, TAU); c.fill();
    c.strokeStyle = DARK; c.lineCap = 'round'; for (let i = 0; i < 7; i++) { const k = .04 + i * .145, q = at(k), z = at(k + .02), an = Math.atan2(z[1] - q[1], z[0] - q[0]), r = girth(k); c.save(); c.translate(q[0], q[1]); c.rotate(an); c.lineWidth = 3.1; c.beginPath(); c.moveTo(1, -r - 2); c.quadraticCurveTo(-3.6, -r * .35, i % 2 ? -1 : -2, r * (i % 2 ? .02 : .3)); c.stroke(); c.restore() } c.restore();
    hind(hip, nh, cur.lay, false); fore([sh[0] - 1, sh[1] + 4], nf, false, wag);
    head(hd[0], hd[1], rad(cur.r + 6 * gal * mw) + lookY * .05 * (1 - cur.z)); if (cur.z >= .5) tail([hip[0] - 9, -7], true); c.restore();
  }

  function frame(now) {
    requestAnimationFrame(frame); if (document.hidden) { last = now; return } const dt = Math.min(.04, (now - last) / 1000 || .016); last = now; if (!calm) t += dt; if (x === null) x = tx;
    const d = tx - x, far = Math.abs(d); moving = !calm && far > (moving ? 1.5 : 22 * size);
    /* it has to get up before it can go */
    const up = ss(-26, -40, cur.hy); let want = moving ? Math.sign(d) * cl(far * 2.4, 46 * size, Math.max(720, innerWidth * .75) * size) * up : 0; const acc = 1500 * size * dt; v += cl(want - v, -acc * 1.6, acc);
    if (calm) { x = tx; v = 0 } else if (moving || Math.abs(v) > 1) { x += v * dt; if (!moving) v *= .7 } if (moving && Math.sign(d) !== dir) dir = Math.sign(d);
    const sp = Math.abs(v) / size, e = k => calm ? 1 : 1 - Math.exp(-dt * k); face += (dir - face) * e(14); gal += (ss(190, 430, sp) - gal) * e(7); mw += ((moving && sp > 8 ? 1 : 0) - mw) * e(moving ? 10 : 8); ph = frac(ph + sp * dt / mix(50, 156, gal));
    still = moving ? 0 : still + dt; if (moving) { act = null; nextIdle = 4 + Math.random() * 5 } if (act && t > actEnd) act = null;
    if (!moving && !act && !napping && still > 2) { nextIdle -= dt; if (nextIdle < 0 && !calm) { act = Math.random() < .7 ? 'wash' : 'stretch'; actEnd = t + (act === 'wash' ? 3.4 : 2.2); nextIdle = 7 + Math.random() * 8 } }
    const to = P[moving ? 'stand' : napping ? 'sleep' : act || (still > .7 || calm ? 'sit' : 'stand')], ke = e(moving ? 11 : to === P.sleep ? 3.4 : 6); for (const k in to) cur[k] += (to[k] - cur[k]) * ke;
    blink -= dt; if (blink < -.16) blink = 2 + Math.random() * 4; flick -= dt; if (flick < -.28) flick = 2.5 + Math.random() * 5;
    const r = canvas.getBoundingClientRect(), lx = moving ? 0 : cl((gx - r.left - W / 2) / 300, -1, 1) * dir, ly = moving ? 0 : cl((gy - r.top) / 400, -1, .6); look += (lx - look) * e(6); lookY += (ly * 1.1 - lookY) * e(6);
    canvas.parentNode.style.transform = `translate3d(${x}px,0,0)`; draw();
  }
  fit(); addEventListener('resize', fit); addEventListener('pointermove', e => { gx = e.clientX; gy = e.clientY }, { passive: true });
  requestAnimationFrame(frame);
  return { go: v => { tx = v }, nap: v => { napping = v; if (v) act = null }, do: (a, s = 3) => { if (!moving) { act = a; actEnd = t + s } }, get width() { return W } };
};
