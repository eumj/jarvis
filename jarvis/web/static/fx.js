/* Small arcade effect kit: pixel particle bursts, screen shake and 8-bit square-wave sounds.
   Used by the level-up overlay (base.html) and the loot box opening (closet.html). */
window.FX = (function () {
  const calm = matchMedia('(prefers-reduced-motion: reduce)').matches;
  let ctx = null;
  function audio() {
    try { ctx = ctx || new (window.AudioContext || window.webkitAudioContext)(); } catch (e) { return null; }
    if (ctx.state === 'suspended') ctx.resume();
    return ctx;
  }
  // seq: [[freqHz, seconds], ...]; freq 0 is a rest
  function tone(seq, type) {
    const a = audio(); if (!a) return;
    let t = a.currentTime + 0.02;
    for (const [f, d] of seq) {
      if (f) {
        const o = a.createOscillator(), g = a.createGain();
        o.type = type || 'square'; o.frequency.value = f;
        g.gain.setValueAtTime(0.07, t); g.gain.setValueAtTime(0.0001, t + d * 0.92);
        o.connect(g).connect(a.destination); o.start(t); o.stop(t + d);
      }
      t += d;
    }
  }
  // square "pixels" flying out from (x, y), snapped to a 4px grid
  function burst(x, y, colors, n, dist) {
    if (calm) return;
    for (let i = 0; i < n; i++) {
      const p = document.createElement('i');
      const ang = Math.random() * Math.PI * 2, r = dist * (0.35 + Math.random() * 0.65);
      const s = [6, 8, 8, 12][Math.floor(Math.random() * 4)];
      p.className = 'fx-px';
      p.style.cssText = `left:${x - s / 2}px;top:${y - s / 2}px;--s:${s}px;--c:${colors[i % colors.length]};` +
        `--dx:${Math.round(Math.cos(ang) * r / 4) * 4}px;--dy:${Math.round(Math.sin(ang) * r / 4) * 4}px;` +
        `--t:${(0.6 + Math.random() * 0.6).toFixed(2)}s`;
      document.body.appendChild(p);
      p.addEventListener('animationend', () => p.remove());
    }
  }
  function shake(el) {
    if (calm) return;
    el = el || document.body; el.classList.remove('shake'); void el.offsetWidth; el.classList.add('shake');
  }
  const isSpace = e => e.code === 'Space' || e.key === ' ';
  function closeOnClick(overlay) {
    const close = () => overlay.remove();
    overlay.addEventListener('click', close);
    document.addEventListener('keydown', function k(e) {
      if (e.key === 'Escape' || e.key === 'Enter' || isSpace(e)) {
        e.preventDefault(); document.removeEventListener('keydown', k); close();
      }
    });
  }

  // Level up: same controls as the loot box. While the intro plays, Space (or a click)
  // skips to the final frame; after that, click / Enter / Space closes it.
  function levelUp(ov) {
    const cx = innerWidth / 2, cy = innerHeight / 2 - 30;
    const gold = ['#ffcd75', '#ef7d57', '#ffffff', '#a7f070', '#73eff7'];
    const INTRO = 1400;   // pop + subtitle + note animations finish by then
    const timers = [];
    let done = false;
    shake(document.body);
    burst(cx, cy, gold, 60, 360);
    timers.push(setTimeout(() => burst(cx, cy, gold, 40, 520), 350));
    timers.push(setTimeout(() => burst(cx - 220, cy + 80, gold, 18, 160), 700));
    timers.push(setTimeout(() => burst(cx + 220, cy + 80, gold, 18, 160), 850));
    tone([[523, .08], [659, .08], [784, .08], [1047, .16], [0, .04], [784, .08], [1047, .32]]);
    function finish(skipped) {
      if (done) return; done = true;
      timers.forEach(clearTimeout);
      document.removeEventListener('keydown', onKey);
      if (skipped) {
        ov.classList.add('skipped');
        document.querySelectorAll('.fx-px').forEach(p => p.remove());
      }
      const hint = ov.querySelector('.fx-hint'); if (hint) hint.textContent = '클릭 · Enter · SPACE로 닫기';
      setTimeout(() => closeOnClick(ov), 400);
    }
    timers.push(setTimeout(() => finish(false), INTRO));
    function onKey(e) { if (isSpace(e)) { e.preventDefault(); finish(true); } }
    document.addEventListener('keydown', onKey);
    ov.addEventListener('click', () => finish(true), { once: true });
  }

  // Loot box: the box rattles and glows in the rarity colour, then bursts open.
  // Rarer grades get a longer build-up, a bigger burst and a longer fanfare.
  function lootBox(ov, box, tier, gc) {
    const charge = [900, 1200, 1500, 1900][tier];
    const colors = [[gc, '#ffffff', '#8a94a6'], [gc, '#ffffff', '#73eff7'], [gc, '#ffffff', '#ef7d57', '#ffcd75'],
                    [gc, '#ffffff', '#ef7d57', '#a7f070', '#73eff7', '#b13e53']][tier];
    const fanfare = [
      [[523, .1], [784, .2]],
      [[523, .08], [659, .08], [784, .22]],
      [[392, .08], [523, .08], [659, .08], [784, .08], [1047, .3]],
      [[523, .07], [659, .07], [784, .07], [1047, .07], [0, .05], [784, .07], [1047, .07], [1319, .4]]][tier];
    let opened = false, ticks = 0;
    const rattle = setInterval(() => tone([[110 + (ticks++ % 2) * 40, .03]]), 160);
    setTimeout(() => box.classList.add('hard'), Math.round(charge / 2));
    function open() {
      if (opened) return; opened = true; clearInterval(rattle);
      box.classList.remove('charging', 'hard');
      const f = document.createElement('div'); f.className = 'fx-flash'; ov.appendChild(f);
      ov.classList.add('opened');
      document.removeEventListener('keydown', onKey);
      const hint = ov.querySelector('.fx-hint'); if (hint) hint.textContent = '클릭 · Enter · SPACE로 닫기';
      const r = box.getBoundingClientRect(), cx = r.left + r.width / 2, cy = r.top + r.height / 3;
      shake(ov);
      burst(cx, cy, colors, [24, 40, 60, 90][tier], [180, 260, 360, 480][tier]);
      if (tier >= 2) setTimeout(() => burst(cx, cy - 80, colors, 40, 420), 300);
      if (tier === 3) { setTimeout(() => burst(cx - 260, cy, colors, 30, 220), 600);
                        setTimeout(() => burst(cx + 260, cy, colors, 30, 220), 750); }
      tone(fanfare);
      setTimeout(() => closeOnClick(ov), 400);
    }
    const auto = setTimeout(open, charge);
    const skip = () => { if (!opened) { clearTimeout(auto); open(); } };
    // Space (or a click) skips the build-up and opens the box at once
    function onKey(e) { if (isSpace(e)) { e.preventDefault(); skip(); } }
    document.addEventListener('keydown', onKey);
    ov.addEventListener('click', skip, { once: true });
  }

  return { tone, burst, shake, closeOnClick, levelUp, lootBox };
})();
