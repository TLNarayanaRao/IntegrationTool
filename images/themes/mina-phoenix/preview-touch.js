// Pointer light for the preview. Only small, separate layers change, never the whole page.
(() => {
  const cards = '.system-node, .launch-buttons > button, .palette-toggle, .activity-group > .group-title';
  let shines = [], boxes = [], stale = true;
  window.pxFit = () => {
    document.querySelectorAll(cards).forEach(card => {
      if (card.querySelector(':scope > .px-shine')) return;
      if (getComputedStyle(card).position === 'static') card.style.position = 'relative';
      const shine = document.createElement('mina-shine'); shine.className = 'px-shine'; shine.setAttribute('aria-hidden', 'true'); card.append(shine);
    });
    shines = [...document.querySelectorAll('.px-shine')]; stale = true;
  };
  const light = document.createElement('div'); light.className = 'px-light'; document.body.append(light);
  window.pxFit();
  const old = () => { stale = true; }; addEventListener('resize', old); addEventListener('scroll', old, { capture: true, passive: true });
  const silk = document.querySelector('.px-silk'); let frame = 0, x = 0, y = 0;
  addEventListener('pointermove', event => {
    x = event.clientX; y = event.clientY;
    frame ||= requestAnimationFrame(() => {
      frame = 0;
      if (stale) { boxes = shines.map(shine => shine.getBoundingClientRect()); stale = false; }
      light.style.opacity = 1; light.style.transform = `translate3d(${x}px,${y}px,0)`;
      silk.style.transform = `translate3d(${(.5 - x / innerWidth) * 36}px,${(.5 - y / innerHeight) * 24}px,0)`;
      shines.forEach((shine, i) => {
        const box = boxes[i], dx = Math.max(box.left - x, 0, x - box.right), dy = Math.max(box.top - y, 0, y - box.bottom);
        const near = box.width ? Math.max(0, 1 - Math.hypot(dx, dy) / 130) : 0;
        if (!near && !shine.pxNear) return;
        shine.pxNear = near; shine.style.setProperty('--near', near.toFixed(2)); shine.style.setProperty('--lx', x - box.left + 'px'); shine.style.setProperty('--ly', y - box.top + 'px');
      });
    });
  }, { passive: true });
  document.documentElement.addEventListener('pointerleave', () => { light.style.opacity = 0; });
})();