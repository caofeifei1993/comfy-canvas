// Run on the disposable destination from projects.cjs, with all job POSTs blocked.
const assert = require('node:assert/strict');

module.exports = async function localSelection(page, get, project) {
  const $ = (selector) => page.locator(selector);
  const gen = (i) => $('.gen').nth(i);
  const snapshot = async () => {
    await $('#saved').filter({ hasText: '已保存至本地' }).waitFor();
    return (await get('/api/projects/' + project)).board;
  };
  const jobs = async () => (await get('/p/' + project + '/api/status')).jobs;
  const pick = async (...indices) => {
    await $('#fit').click();
    await $('#marquee').click();
    for (const index of indices) await gen(index).click();
    assert.equal(await $('.gen.batch-selected').count(), indices.length);
  };
  async function drag(el, x, y, cancel = false) {
    const box = await el.boundingBox();
    const left = box.x + box.width / 2;
    const top = box.y + 10;
    await page.mouse.move(left, top);
    await page.mouse.down();
    await page.mouse.move(left + x, top + y, { steps: 7 });
    assert.ok(await $('#view.moving').count());
    assert.ok(await $('#selection-box').isHidden());
    if (cancel) await page.keyboard.press('Escape');
    await page.mouse.up();
    const after = await el.boundingBox();
    assert.ok(Math.abs(after.x - box.x - (cancel ? 0 : x)) < 1);
    assert.ok(Math.abs(after.y - box.y - (cancel ? 0 : y)) < 1);
  }
  function shifted(prev, next, dx, dy) {
    assert.ok(Math.abs(next.x - prev.x - dx) < 0.001);
    assert.ok(Math.abs(next.y - prev.y - dy) < 0.001);
  }
  const history = await jobs();
  await pick(1, 2);
  await $('#minus').click();
  const before = await snapshot();
  const wire = $('.frame-edge .wire');
  const path = await wire.getAttribute('d');
  await drag(gen(2), 45, 25, true);
  assert.equal(await wire.getAttribute('d'), path);
  assert.deepEqual(await snapshot(), before);
  await drag($('.result').nth(1), -36, 24);
  assert.notEqual(await wire.getAttribute('d'), path);
  const moved = await snapshot();
  const dx = -36 / before.camera.zoom;
  const dy = 24 / before.camera.zoom;
  for (const i of [1, 2]) {
    for (const key of ['gen', 'result']) shifted(before.shots[i].pos[key], moved.shots[i].pos[key], dx, dy);
  }
  shifted(before.materials[1].pos, moved.materials[1].pos, dx, dy);
  shifted(before.upscalers[1].pos, moved.upscalers[1].pos, dx, dy);
  for (const key of ['shots', 'materials', 'upscalers']) assert.deepEqual(moved[key][0], before[key][0]);
  assert.deepEqual(moved.shots[2].frameLink, before.shots[2].frameLink);

  await $('#duplicate-selection').click();
  await $('.gen').nth(4).waitFor();
  const copied = await snapshot();
  const [a, b] = copied.shots.slice(-2);
  assert.equal(copied.shots.length, 5);
  assert.equal(new Set(copied.shots.map((s) => s.id)).size, 5);
  assert.equal(new Set(copied.shots.map((s) => s.index)).size, 5);
  assert.deepEqual(copied.shots.slice(0, 3), moved.shots);
  assert.deepEqual(copied.materials, moved.materials);
  assert.equal(await $('.ref .source-count').nth(1).innerText(), '4 个镜头');
  assert.equal(a.materialId, moved.shots[1].materialId);
  assert.equal(b.materialId, a.materialId);
  assert.equal(a.job, moved.shots[1].job);
  assert.deepEqual(b.frameLink, { ...moved.shots[2].frameLink, source: a.id });
  assert.equal(copied.upscalers[2].source, a.id);
  assert.notEqual(copied.upscalers[2].id, moved.upscalers[1].id);
  assert.equal(copied.upscalers[2].job, moved.upscalers[1].job);
  const dyCopy = a.pos.gen.y - moved.shots[1].pos.gen.y;
  assert.ok(dyCopy > 0);
  shifted(moved.shots[2].pos.gen, b.pos.gen, 0, dyCopy);
  shifted(moved.upscalers[1].pos, copied.upscalers[2].pos, 0, dyCopy);
  assert.equal(await $('.gen.batch-selected').count(), 2);
  assert.equal(await $('.frame-edge').count(), 2);
  assert.equal(await $('.upscale-edge').count(), 3);
  assert.equal(
    await $('.result video').nth(2).getAttribute('src'),
    '/p/' + project + '/video/' + a.job + '.mp4',
  );
  assert.equal(
    await $('.upscale video').nth(2).getAttribute('src'),
    '/p/' + project + '/enhanced/' + copied.upscalers[2].job + '.mp4',
  );
  await drag(gen(3), 38, -17);
  const shiftedCopy = await snapshot();
  assert.deepEqual(shiftedCopy.materials, moved.materials, 'shared input outside the group must stay put');
  assert.deepEqual(shiftedCopy.shots.slice(0, 3), moved.shots);
  await $('#delete-selection').click();
  await $('#confirm-delete-selection').waitFor();
  assert.match(await $('#project-form p').textContent(), /1 个关联超分/);
  if (process.env.QA_DIR) await $('#modal').screenshot({ path: process.env.QA_DIR + '/delete-group.png' });
  await $('#project-form [type=button]').click();
  assert.deepEqual(await snapshot(), shiftedCopy);
  assert.equal(await $('.gen.batch-selected').count(), 2);
  await page.reload();
  await $('.upscale video').nth(2).waitFor();
  assert.deepEqual(await snapshot(), shiftedCopy);
  await pick(3, 4);
  await page.keyboard.press('Delete');
  await $('#confirm-delete-selection').click();
  const removed = await snapshot();
  for (const field of ['shots', 'materials', 'upscalers']) assert.deepEqual(removed[field], moved[field]);
  assert.equal(await $('.frame-edge').count(), 1);
  assert.equal(await $('.upscale-edge').count(), 2);
  assert.equal(await $('.ref .source-count').nth(1).innerText(), '2 个镜头');
  assert.ok(await $('#selection-bar').isHidden());

  // Each gesture occupies one step, even across a reload. Restoring a
  // group includes shared materials, incoming frame edges and linked outputs.
  const check = async (expected) => {
    const actual = await snapshot();
    for (const key of ['shots', 'materials', 'upscalers', 'serial', 'materialSerial', 'upscaleSerial'])
      assert.deepEqual(actual[key], expected[key], key);
  };
  await page.keyboard.press('Control+z');
  await check(shiftedCopy);
  assert.equal(await $('.frame-edge').count(), 2);
  assert.equal(await $('.upscale-edge').count(), 3);
  await $('#undo').click();
  await check(copied);
  await page.keyboard.press('Meta+z');
  await check(moved);
  await $('#undo').click();
  await check(before);
  await page.keyboard.press('Control+Shift+z');
  await check(moved);
  await page.keyboard.press('Control+y');
  await check(copied);
  await $('#redo').click();
  await check(shiftedCopy);
  await page.keyboard.press('Meta+Shift+z');
  await check(removed);
  assert.ok(await $('#redo').isDisabled());

  // An external input stays connected to the original. An unselected consumer
  // must not be deleted or left with an edge into a removed shot.
  await pick(2);
  await page.keyboard.press('Control+d');
  const one = await snapshot();
  assert.equal(one.shots.length, 4);
  assert.deepEqual(one.shots[3].frameLink, moved.shots[2].frameLink);
  await $('#clear-selection').click();
  await pick(1);
  await page.keyboard.press('Backspace');
  assert.match(await $('#project-form p').textContent(), /2 个未选镜头/);
  await $('#confirm-delete-selection').click();
  const detached = await snapshot();
  assert.equal(detached.shots.length, 3);
  assert.equal(detached.upscalers.length, 1);
  assert.equal(await $('.frame-edge').count(), 0);
  for (const s of detached.shots.slice(1)) {
    assert.ok(!s.frameLink);
    assert.equal(s.materialId, a.materialId);
  }
  await pick(0, 1, 2);
  await $('#delete-selection').click();
  await $('#confirm-delete-selection').click();
  const empty = await snapshot();
  assert.equal(empty.shots.length, 1);
  assert.equal(empty.shots[0].prompt, '');
  assert.ok(empty.materials.some((m) => m.id === a.materialId));
  assert.equal(empty.upscalers.length, 0);
  await $('#undo').click();
  await check(detached);
  await $('#undo').click();
  await check(one);
  assert.equal(await $('.frame-edge').count(), 2);
  await $('#redo').click();
  await check(detached);
  await $('#redo').click();
  await check(empty);
  assert.deepEqual(await jobs(), history);
  console.log('PASS undo/redo group edits, shortcuts, reload, shared links, delete all, preserved jobs');
  console.log(
    'PASS local drag, zoom, rollback, shared input, copy and rewire, outputs, reload, safe deletion and history',
  );
};
