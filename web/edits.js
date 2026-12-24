// Keep reversible changes to the graph, never media bytes, running jobs or DOM nodes.
const collections = ['shots', 'materials', 'upscalers'];
const counters = ['serial', 'materialSerial', 'upscaleSerial'];
const cacheKey = 'frame-edits-v1';
const limit = 60;
const cacheBudget = 1_000_000;
const equal = (a, b) => a === b || JSON.stringify(a) === JSON.stringify(b);

function snapshot(board) {
  const { shots, materials, upscalers, serial, materialSerial, upscaleSerial, camera } = board;
  return JSON.parse(
    JSON.stringify({ shots, materials, upscalers, serial, materialSerial, upscaleSerial, camera }),
  );
}

// Describe how to get from "now" back to "before". A changed card only
// contributes the fields edited, so a later output can survive an older move.
function inverse(before, now) {
  const changes = {};
  for (const kind of collections) {
    if (equal(before[kind], now[kind])) continue;
    const added = new Map(now[kind].map((node) => [node.id, node]));
    const insert = [],
      update = [];
    before[kind].forEach((node, index) => {
      const next = added.get(node.id);
      if (!next) {
        insert.push([index, node]);
        return;
      }
      added.delete(node.id);
      const fields = [];
      for (const key of new Set([...Object.keys(node), ...Object.keys(next)])) {
        // Generated results and the asynchronous cache of an unchanged frame
        // input are not user edits. Rewiring an upscaler also changes its output.
        if (kind === 'shots' && key === 'job') continue;
        if (
          key === 'frameLink' &&
          node[key] &&
          next[key] &&
          node[key].source === next[key].source &&
          node[key].pick === next[key].pick
        )
          continue;
        const rewired = kind === 'upscalers' && key === 'job' &&
          (node.source !== next.source || node.slot !== next.slot);
        if (!rewired && equal(node[key], next[key])) continue;
        fields.push(Object.hasOwn(node, key) ? [key, node[key]] : [key]);
      }
      if (fields.length) update.push([node.id, fields]);
    });
    if (added.size || insert.length || update.length)
      changes[kind] = { remove: [...added.keys()], insert, update };
  }
  if (!Object.keys(changes).length) return null;
  for (const key of counters) if (before[key] !== now[key]) changes[key] = before[key];
  if (!equal(before.camera, now.camera)) changes.camera = before.camera ?? null;
  return changes;
}

function apply(state, changes) {
  for (const kind of collections) {
    if (!changes[kind]) continue;
    const { remove, insert, update } = changes[kind];
    const deleted = new Set(remove);
    const items = state[kind].filter((item) => !deleted.has(item.id));
    for (const [index, item] of insert) items.splice(index, 0, item);
    const byId = new Map(items.map((item) => [item.id, item]));
    for (const [id, fields] of update) {
      const item = byId.get(id);
      for (const field of fields) {
        if (field.length === 1) delete item[field[0]];
        else item[field[0]] = field[1];
      }
    }
    state[kind] = items;
  }
  for (const key of [...counters, 'camera']) if (Object.hasOwn(changes, key)) state[key] = changes[key];
  return state;
}

function describe(changes) {
  const { shots, materials, upscalers } = changes;
  if (shots?.insert.length) return '删除镜头';
  if (shots?.remove.length) return '添加镜头';
  if (upscalers?.insert.length || upscalers?.remove.length) return '编辑超分节点';
  const fields = new Set(
    collections.flatMap((k) => changes[k]?.update.flatMap(([, pairs]) => pairs.map(([key]) => key)) || []),
  );
  if (fields.has('materialId') || fields.has('frameLink') || fields.has('source') || fields.has('slot')) return '调整连线';
  if (
    fields.has('refs') ||
    fields.has('clip') ||
    fields.has('audio') ||
    materials?.insert.length ||
    materials?.remove.length
  )
    return '编辑素材';
  if (fields.has('pos')) return '移动节点';
  if (fields.has('prompt')) return '编辑提示词';
  return '调整参数';
}

// Keep a small per-tab cache across project navigation. A changed project
// must never inherit patches based on a different version of its graph.
function sameGraph(a, b) {
  return [...collections, ...counters].every((key) => equal(a[key], b[key]));
}

function readCache() {
  try {
    const entries = JSON.parse(sessionStorage.getItem(cacheKey));
    return Array.isArray(entries)
      ? entries.filter((item) => item?.state && Array.isArray(item.undo) && Array.isArray(item.redo))
      : [];
  } catch {
    return [];
  }
}

function remember(id, state, undo, redo, importRevision = null) {
  if (!id) return;
  try {
    const previous = readCache().filter((item) => item.id !== id);
    const entry = { id, state, undo: [], redo: [], importRevision };
    // Leave room for pending autosaves. Keep the nearest steps on either stack.
    const size = (value) => JSON.stringify(value).length;
    let room = cacheBudget - size(entry) - 2;
    if (room < 0) {
      sessionStorage.setItem(cacheKey, JSON.stringify(previous));
      return;
    }
    for (let i = 1; room > 0 && i <= Math.max(undo.length, redo.length); i++) {
      for (const [from, to] of [
        [undo, entry.undo],
        [redo, entry.redo],
      ]) {
        if (from.length < i) continue;
        room -= size(from.at(-i)) + 1;
        if (room >= 0) to.unshift(from.at(-i));
      }
    }
    if (entry.undo.length || entry.redo.length || importRevision != null) previous.unshift(entry);
    while (size(previous) > cacheBudget) previous.pop();
    sessionStorage.setItem(cacheKey, JSON.stringify(previous));
  } catch {
    // Storage is optional. In-memory undo remains available.
  }
}

function loadHistory(project, current) {
  const cached = project && readCache().find((item) => item.id === project.id);
  if (cached?.importRevision != null) {
    // An import appends a group on the server. Only compare the two revisions
    // of this exact operation, never fold edits from another tab into it.
    if (project.revision === cached.importRevision) {
      const changes = inverse(cached.state, current);
      if (changes)
        return { undo: [...cached.undo, { name: '跨项目复制镜头', changes }].slice(-limit), redo: [] };
    }
  } else if (cached && sameGraph(cached.state, current)) return cached;
  return { undo: [], redo: [] };
}

export function rememberImport(previous, revision) {
  if (!previous?.board?.shots?.length || !previous.board.materials || !previous.board.upscalers) return;
  const before = snapshot(previous.board);
  remember(previous.id, before, loadHistory(previous, before).undo, [], revision);
}

export function editHistory(board, project, { render, buttons, allowed }) {
  let current = snapshot(board);
  const { undo, redo } = loadHistory(project, current);
  let queued,
    typing,
    restoring = false;
  const notify = () => buttons(undo.at(-1)?.name, redo.at(-1)?.name);

  // Multiple saves in a single gesture (e.g. add + connect + place a shot)
  // produce one undo step. The project's normal autosave remains independent.
  function flush() {
    if (!queued) return;
    const action = queued;
    queued = null;
    const before = current;
    current = snapshot(board);
    const changes = action !== 'sync' && inverse(before, current);
    if (!changes) return;
    const id = action.startsWith('prompt:') ? action.slice(7) : null;
    if (id && typing?.id === id) {
      if (current.shots.find((s) => s.id === id)?.prompt === typing.initial) {
        undo.pop();
        typing = null;
      }
    } else {
      undo.push({ name: action === 'copy' ? '复制镜头' : describe(changes), changes });
      if (undo.length > limit) undo.shift();
      typing = id ? { id, initial: before.shots.find((s) => s.id === id)?.prompt } : null;
    }
    redo.length = 0;
    notify();
  }
  function capture(kind = 'edit') {
    if (restoring) return;
    if (!queued) queueMicrotask(flush);
    if (!queued || kind !== 'sync') queued = kind;
  }
  function travel(forward) {
    flush();
    const [source, target] = forward ? [redo, undo] : [undo, redo];
    const step = source.at(-1);
    if (!step) return;
    const next = apply(snapshot(board), step.changes);
    if (!allowed(next)) return;
    const reverse = inverse(current, next);
    if (!reverse) return;
    typing = null;
    restoring = true;
    try {
      source.pop();
      target.push({ name: step.name, changes: reverse });
      Object.assign(board, next);
      render();
      current = snapshot(board);
      notify();
    } finally {
      restoring = false;
    }
  }
  window.addEventListener('pagehide', () => {
    flush();
    remember(project?.id, current, undo, redo);
  });
  notify();
  return {
    capture,
    travel,
    endTyping: () => {
      typing = null;
    },
  };
}
