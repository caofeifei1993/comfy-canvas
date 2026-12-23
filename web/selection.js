import { $ } from './ui.js';

// Selection is local to this tab. Neither dragging nor clearing writes to the board.
export function shotSelection(board, panels, workspace) {
  const box = $('#selection-box');
  const bar = $('#selection-bar');
  const copy = $('#copy-selection');
  let ids = new Set();
  let enabled = false;

  function update(next) {
    if (next !== ids && next.size === ids.size && [...next].every((id) => ids.has(id))) return;
    for (const id of new Set([...ids, ...next])) {
      if (ids.has(id) === next.has(id)) continue;
      for (const card of Object.values(panels.get(id) || {})) {
        card.classList.toggle('batch-selected', next.has(id));
      }
    }
    ids = next;
    bar.hidden = !ids.size && !enabled;
    copy.hidden = !ids.size;
    $('#selection-count').textContent = ids.size ? '已选 ' + ids.size + ' 个镜头' : '拖动框选，点镜头增减';
  }
  copy.onclick = () => workspace.copyShots(board.shots.filter((s) => ids.has(s.id)));

  function begin(event, shot) {
    const start = ids;
    const x = event.clientX;
    const y = event.clientY;
    const additive = event.shiftKey;
    const cards = [];
    // Use viewport rectangles for zoomed, panned and stacked layouts. A shot
    // and its output represent a single selectable item.
    for (const [id, group] of panels) {
      for (const el of Object.values(group)) cards.push([id, el.getBoundingClientRect()]);
    }
    let moved = false;
    function move(e) {
      const w = Math.abs(e.clientX - x);
      const h = Math.abs(e.clientY - y);
      if (!moved && Math.max(w, h) < 4) return;
      moved = true;
      const left = Math.min(x, e.clientX);
      const top = Math.min(y, e.clientY);
      box.hidden = false;
      Object.assign(box.style, {
        left: left + 'px',
        top: top + 'px',
        width: w + 'px',
        height: h + 'px',
      });
      const next = new Set(additive ? start : []);
      for (const [id, r] of cards) {
        if (r.right > left && r.left < left + w && r.bottom > top && r.top < top + h) next.add(id);
      }
      update(next);
    }
    function end(e) {
      if (e?.type === 'pointerup') move(e);
      box.hidden = true;
      if (e?.type !== 'pointerup') return update(start);
      if (moved) return;
      if (!shot) return update(additive ? start : new Set());
      const next = new Set(start);
      if (!next.delete(shot.id)) next.add(shot.id);
      update(next);
    }
    return { move, end };
  }

  return {
    begin,
    has: (id) => ids.has(id),
    get size() {
      return ids.size;
    },
    clear: () => {
      if (ids.size) update(new Set());
    },
    enable(value) {
      if (enabled === value) return;
      enabled = value;
      update(ids);
    },
  };
}
