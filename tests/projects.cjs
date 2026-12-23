// A temporary project server with legacy media. No jobs or inference are permitted.
const assert = require('node:assert/strict');
const { chromium } = require('playwright');
const [port, asset] = process.argv.slice(2);
const origin = 'http://127.0.0.1:' + port;
const original = '0'.repeat(32);
const video = 'a'.repeat(32);
const enhanced = 'b'.repeat(32);
const key = 'frame-h3-canvas-v2';
const legacy = {
  title: '旧画布',
  serial: 2,
  materialSerial: 1,
  upscaleSerial: 1,
  materials: [{ id: 'm1', index: 1, mode: 'fl2va', pos: { x: 0, y: 8 }, refs: [asset], frame: 0 }],
  shots: [0, 1].map((i) => ({
    id: 's' + i,
    index: i + 1,
    materialId: 'm1',
    duration: 5,
    method: 'pika6',
    pos: { gen: { x: 470, y: 560 * i }, result: { x: 1000, y: 5 + 560 * i } },
    mode: 'fl2va',
    seed: 6,
    effects: [],
    job: i ? null : video,
    prompt: '镜头 ' + i,
    ...(i ? { frameLink: { source: 's0', job: video, pick: 0, asset, index: 0, count: 24 } } : {}),
  })),
  upscalers: [
    { id: 'u1', index: 1, pos: { x: 1500, y: 0 }, preset: 'general2', source: 's0', job: enhanced },
  ],
};
(async () => {
  assert.ok(port && port !== '8796' && asset);
  const browser = await chromium.launch({ channel: 'chrome', headless: true });
  const page = await browser.newPage({ viewport: { width: 1460, height: 930 } });
  const errors = [];
  page.on('pageerror', (err) => errors.push(err.stack));
  page.setDefaultTimeout(6500);
  const $ = (s) => page.locator(s);
  const id = () => new URL(page.url()).searchParams.get('project');
  const get = async (path) => (await page.request.get(origin + path)).json();
  const row = (name) => $('.project-row').filter({ has: page.getByText(name, { exact: true }) });
  const confirm = async (name) => {
    if (name) await $('#project-form input').fill(name);
    await $('#project-form .primary').click();
  };
  const open = async () => {
    await $('#projects').click();
    await $('#project-list').waitFor();
  };
  const loaded = async (name) => {
    await page.waitForFunction((s) => document.querySelector('#title')?.textContent === s, name);
    await $('textarea').first().waitFor();
  };
  const write = (name) => $('textarea').first().fill(name);
  async function copiedMedia(pid) {
    await $('.upscale video').waitFor();
    assert.equal(await $('.result video').getAttribute('src'), '/p/' + pid + '/video/' + video + '.mp4');
    assert.equal(
      await $('.upscale video').getAttribute('src'),
      '/p/' + pid + '/enhanced/' + enhanced + '.mp4',
    );
    assert.ok((await $('.ref img').first().getAttribute('src')).startsWith('/p/' + pid + '/assets/'));
    assert.equal(await $('.frame-edge').count(), 1);
    assert.equal(await $('.upscale-edge').count(), 1);
    await $('#history').click();
    await $('.record').last().waitFor();
    assert.equal(await $('.record').count(), 2);
    await $('#closeDrawer').click();
  }
  try {
    await page.route('**/*', (route) => {
      const req = route.request();
      if (
        !req.url().startsWith(origin + '/') ||
        (req.method() === 'POST' && !req.url().includes('/api/projects'))
      ) {
        errors.push(req.url());
        return route.abort();
      }
      return route.continue();
    });
    await page.addInitScript(
      ([key, data]) => {
        if (!localStorage.getItem(key)) localStorage.setItem(key, JSON.stringify(data));
      },
      [key, legacy],
    );
    await page.goto(origin);
    await loaded('旧画布');
    assert.equal(id(), original);
    await copiedMedia(original);
    await copyShot(0);
    assert.equal(await $('#copy-target option').count(), 1);
    assert.equal(await $('#copy-target').inputValue(), '');
    assert.ok(await $('#project-form input').isVisible());
    await $('#project-form [type=button]').click();
    assert.equal((await get('/api/projects')).projects.length, 1);
    await write('立即切换前的修改');
    await open();
    await $('[data-create]').click();
    await confirm('新项目');
    await loaded('新项目');
    const next = id();
    assert.notEqual(next, original);
    assert.equal(await $('textarea').inputValue(), '');
    assert.equal(await $('.ref img').count(), 0);
    await $('#history').click();
    await $('#records .empty').waitFor();
    assert.equal(await $('.record').count(), 0);
    await $('#closeDrawer').click();
    await write('第二个项目独有');
    await open();
    await row('旧画布').locator('.project-open').click();
    await loaded('旧画布');
    assert.equal(await $('textarea').first().inputValue(), '立即切换前的修改');
    await open();
    await row('旧画布').locator('[data-project-action=copy]').click();
    await confirm('副本');
    await loaded('副本');
    const clone = id();
    await copiedMedia(clone);
    await write('只修改副本');
    await $('#rename').click();
    await confirm('副本改名');
    await loaded('副本改名');
    await open();
    assert.equal(await $('.project-row').count(), 3);
    if (process.env.QA_DIR) await $('#modal').screenshot({ path: process.env.QA_DIR + '/projects.png' });
    await row('新项目').locator('[data-project-action=rename]').click();
    await confirm('项目乙');
    await row('项目乙').waitFor();
    assert.equal((await get('/api/projects/' + next)).board.shots[0].prompt, '第二个项目独有');
    assert.equal((await get('/api/projects/' + original)).board.shots[0].prompt, '立即切换前的修改');
    assert.equal((await get('/api/projects/' + clone)).board.shots[0].prompt, '只修改副本');
    await row('旧画布').locator('[data-project-action=delete]').click();
    await confirm();
    await $('[data-tab=trash]').click();
    await row('旧画布').locator('[data-project-action=restore]').click();
    await row('副本改名').waitFor();
    await $('#dismiss').click();
    await page.reload();
    await loaded('副本改名');
    await copiedMedia(clone);
    await page.setViewportSize({ width: 375, height: 810 });
    await open();
    if (process.env.QA_DIR) await page.screenshot({ path: process.env.QA_DIR + '/mobile.png' });
    assert.ok(await $('#modal').evaluate((el) => el.scrollWidth <= el.clientWidth));
    assert.ok(await $('header').evaluate((el) => el.scrollWidth <= el.clientWidth));
    await row('副本改名').locator('[data-project-action=delete]').click();
    await confirm();
    await loaded('旧画布');
    await copiedMedia(original);
    assert.equal(await $('textarea').first().inputValue(), '立即切换前的修改');
    assert.deepEqual(await page.evaluate((k) => JSON.parse(localStorage.getItem(k)), key), legacy);
    const index = await get('/api/projects');
    assert.equal(index.projects.length, 2);
    assert.equal(index.trash[0].id, clone);

    async function copyShot(n) {
      await $('#fit').click();
      await $('.gen [data-do=menu]').nth(n).click();
      await page.getByText('复制到其他项目', { exact: true }).click();
      await $('#copy-target').waitFor();
      assert.equal(await $('#copy-target option[value="' + id() + '"]').count(), 0);
    }
    await page.setViewportSize({ width: 1460, height: 930 });
    await $('textarea').nth(1).fill('复制前的最新提示词');
    await copyShot(1);
    assert.deepEqual(await $('.copy-stats strong').allTextContents(), ['2', '1', '1', '1']);
    assert.equal(await $('#copy-target').inputValue(), next);
    const before = await get('/api/projects/' + original);
    if (process.env.QA_DIR) await $('#modal').screenshot({ path: process.env.QA_DIR + '/copy.png' });
    await confirm();
    await page.getByText('打开并定位').waitFor();
    assert.equal(id(), original);
    assert.deepEqual(await get('/api/projects/' + original), before);
    await page.getByText('打开并定位').click();
    await loaded('项目乙');
    await $('.upscale video').waitFor();
    assert.equal(await $('.gen.selected textarea').inputValue(), '复制前的最新提示词');
    assert.equal(await $('.gen textarea').first().inputValue(), '第二个项目独有');
    assert.equal(await $('.gen').count(), 3);
    assert.equal(await $('.frame-edge').count(), 1);
    assert.equal(await $('.upscale-edge').count(), 1);
    const { board } = await get('/api/projects/' + next);
    const job = board.shots[1].job;
    const upscale = board.upscalers[0].job;
    assert.notEqual(job, video);
    assert.notEqual(upscale, enhanced);
    assert.equal(board.shots[2].frameLink.job, job);
    assert.equal(board.shots[2].frameLink.source, board.shots[1].id);
    assert.equal(board.shots[2].materialId, board.shots[1].materialId);
    const records = (await get('/p/' + next + '/api/status')).jobs;
    assert.equal(records.length, 2);
    assert.equal(records.find((item) => item.id === upscale).sourceJob, job);
    for (const [selector, media] of [
      ['.result video', 'video/' + job],
      ['.upscale video', 'enhanced/' + upscale],
    ]) {
      const src = await $(selector).getAttribute('src');
      assert.equal(src, '/p/' + next + '/' + media + '.mp4');
      const response = await page.request.get(origin + src, { headers: { Range: 'bytes=0-7' } });
      assert.equal(response.status(), 206);
      assert.equal((await response.body()).toString('ascii', 4), 'ftyp');
    }
    await page.setViewportSize({ width: 375, height: 810 });
    await copyShot(1);
    await $('#copy-target').selectOption('');
    assert.deepEqual(await $('.copy-stats strong').allTextContents(), ['1', '1', '1', '1']);
    assert.ok(await $('#modal').evaluate((el) => el.scrollWidth <= el.clientWidth));
    if (process.env.QA_DIR) await page.screenshot({ path: process.env.QA_DIR + '/copy-mobile.png' });
    await confirm('镜头片段');
    await page.getByText('留在原项目').click();
    assert.equal(id(), next);
    const dest = (await get('/api/projects')).projects.find((p) => p.name === '镜头片段');
    assert.equal(dest.shots, 1);
    assert.equal(dest.jobs, 2);
    assert.equal((await get('/api/projects/' + dest.id)).board.upscalers.length, 1);
    assert.deepEqual(await get('/api/projects/' + original), before);
    assert.deepEqual(errors, []);
    console.log(
      'PASS cross-project shot copy, upstream frame, independent video & upscale, new project, stay & focus',
    );
    console.log(
      'PASS legacy draft, project switching, autosave, isolated assets/history, frame & upscale links, rename, clone, trash, restore and mobile',
    );
  } catch (err) {
    console.error(page.url(), errors, (await $('body').innerText()).slice(-440));
    throw err;
  } finally {
    await browser.close();
  }
})().catch((err) => {
  console.error(err);
  process.exitCode = 1;
});
