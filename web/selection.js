import { $ } from './ui.js';

// Resolve a selection once, in board order. A material with any consumer
// outside the selection stays in place when the group moves.
export function shotGroup(board, shots) {
  const ids = new Set(shots.map((s) => s.id));
  const materials = new Set(shots.map((s) => s.materialId));
  const outside = board.shots.filter((s) => !ids.has(s.id));
  for (const s of outside) materials.delete(s.materialId);
  for (const u of board.upscalers) materials.delete(u.source);
  return {
    shots,
    ids,
    materials: board.materials.filter((m) => materials.has(m.id)),
    upscalers: board.upscalers.filter((u) => ids.has(u.source)),
    downstream: outside.filter((s) => ids.has(s.frameLink?.source)),
  };
}

// Local duplicates share the same material nodes and immutable output files.
// Only edges with both ends in the group change their source.
export function duplicateGroup(board, group, top) {
  const { shots, upscalers } = structuredClone({ shots: group.shots, upscalers: group.upscalers });
  const ids = new Map(shots.map((s) => [s.id, crypto.randomUUID()]));
  const positions = [...shots.flatMap((s) => [s.pos.gen, s.pos.result]), ...upscalers.map((u) => u.pos)];
  const dy = top - Math.min(...positions.map((pos) => pos.y));
  for (const pos of positions) pos.y += dy;
  let serial = board.serial;
  let upscaleSerial = board.upscaleSerial;
  for (const s of shots) {
    s.index = ++serial;
    s.id = ids.get(s.id);
    const link = s.frameLink;
    if (link && ids.has(link.source)) link.source = ids.get(link.source);
  }
  for (const u of upscalers) {
    u.index = ++upscaleSerial;
    u.id = crypto.randomUUID();
    u.source = ids.get(u.source);
  }
  board.serial = serial;
  board.upscaleSerial = upscaleSerial;
  board.shots.push(...shots);
  board.upscalers.push(...upscalers);
  return { shots, upscalers };
}

// The selection itself is local to this tab.
export function shotSelection(board, panels, workspace, actions) {
  const box = $('#selection-box');
  const bar = $('#selection-bar');
  const chosen = () => board.shots.filter((s) => ids.has(s.id));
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
    $('#selection-actions').hidden = !ids.size;
    $('#selection-count').textContent = ids.size ? '已选 ' + ids.size + ' 个镜头' : '拖动框选，点镜头增减';
  }
  $('#queue-selection').onclick = () => actions.enqueue(chosen());
  $('#cut-selection').onclick = () => workspace.cutShots(chosen());
  $('#copy-selection').onclick = () => workspace.copyShots(chosen());
  $('#duplicate-selection').onclick = () => actions.duplicate(chosen());
  $('#delete-selection').onclick = () => actions.remove(chosen());

  function begin(event, shot) {
    const start = ids;
    const x = event.clientX;
    const y = event.clientY;
    const additive = event.shiftKey;
    const moving = !additive && shot && start.has(shot.id) ? actions.move(chosen()) : null;
    const cards = [];
    // Use viewport rectangles for zoomed, panned and stacked layouts. A shot
    // and its output represent a single selectable item.
    if (!moving) {
      for (const [id, group] of panels) {
        for (const el of Object.values(group)) cards.push([id, el.getBoundingClientRect()]);
      }
    }
    let moved = false;
    function move(e) {
      const w = Math.abs(e.clientX - x);
      const h = Math.abs(e.clientY - y);
      if (!moved && Math.max(w, h) < 4) return;
      moved = true;
      if (moving) return moving.preview(e.clientX - x, e.clientY - y);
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
      if (moving && moved) return moving.finish(e?.type === 'pointerup');
      if (e?.type !== 'pointerup') return update(start);
      if (moved) return;
      if (!shot) return update(additive ? start : new Set());
      const next = new Set(start);
      if (!next.delete(shot.id)) next.add(shot.id);
      update(next);
    }
    return { move, end, moving: !!moving };
  }

  return {
    begin,
    replace: (shots) => update(new Set(shots.map((s) => s.id))),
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
