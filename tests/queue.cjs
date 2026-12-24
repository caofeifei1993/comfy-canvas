// Temporary project server only, scheduler disabled, no ComfyUI.
const { chromium } = require('playwright');
const assert = require('node:assert/strict');
const [port, asset] = process.argv.slice(2);
assert.ok(port && port !== '8796' && asset);
const base = 'http://127.0.0.1:' + port;
const board = {
  title: '生成队列测试', serial: 2, materialSerial: 1,
  materials: [{ id: 'm1', index: 1, mode: 'fl2va', pos: { x: 0, y: 20 }, refs: [asset], frame: 0 }],
  shots: [1, 2].map((i) => ({
    id: 's' + i, index: i, materialId: 'm1', duration: 5, method: 'pika6', mode: 'fl2va',
    pos: { gen: { x: 470, y: 490 * (i - 1) }, result: { x: 960, y: 490 * (i - 1) } },
    seed: i, effects: [], prompt: '镜头缓慢推进，窗外微风吹动树叶。第 ' + i + ' 幕',
  })),
};
(async () => {
  const browser = await chromium.launch({ channel: 'chrome', headless: true });
  const page = await browser.newPage({ viewport: { width: 1440, height: 930 } });
  const $ = (s) => page.locator(s);
  const errors = [];
  page.on('pageerror', (err) => errors.push(err.message));
  page.setDefaultTimeout(6500);
  const queue = async () => (await page.request.get(base + '/api/projects/queue')).json();
  const snapshot = async (name) => {
    if (process.env.QA_DIR) await page.screenshot({ path: process.env.QA_DIR + '/' + name + '.png' });
  };
  try {
    await page.addInitScript((board) => localStorage.setItem('frame-h3-canvas-v2', JSON.stringify(board)), board);
    await page.goto(base, { waitUntil: 'networkidle' });
    const size = $('.gen').last().getByLabel('视频分辨率');
    assert.equal(await size.locator('option').count(), 13);
    await size.selectOption('720x1280');
    await page.waitForFunction(() => document.querySelector('#saved').textContent.includes('已保存'));
    await page.reload({ waitUntil: 'networkidle' });
    assert.equal(await size.inputValue(), '720x1280');
    assert.ok(await $('.gen-foot').last().evaluate((el) => el.scrollWidth <= el.clientWidth));
    await snapshot('video-size');
    await $('#queue').click();
    await $('.executing').getByText('视频采样').waitFor();
    await $('#queue-toggle').click();
    await $('#queue-toggle.paused').waitFor();
    assert.equal((await queue()).running.length, 1);
    await $('#queue-close').click();
    await $('#fit').click();
    await $('#marquee').click();
    const start = await $('.gen').first().boundingBox(), end = await $('.gen').last().boundingBox();
    await page.mouse.move(start.x + 5, start.y + 5);
    await page.mouse.down();
    await page.mouse.move(end.x + end.width - 4, end.y + end.height / 2, { steps: 6 });
    await page.mouse.up();
    assert.equal(await $('.gen.batch-selected').count(), 2);
    await $('#queue-selection').click();
    await $('#dismiss').click();
    assert.deepEqual((await queue()).waiting, []);
    await $('#queue-selection').click();
    await $('#body .primary').click();
    const pending = $('.queue-item:not(.executing)');
    await pending.nth(1).waitFor();
    assert.deepEqual((await queue()).waiting.map((j) => j.seed), [1, 2]);
    assert.deepEqual((await queue()).waiting.map((j) => j.size), ['864x480', '720x1280']);
    assert.match(await pending.last().innerText(), /720 × 1280/);
    await pending.last().locator('[data-queue-action=first]').click();
    await pending.first().getByText(/第 2 幕/).waitFor();
    assert.deepEqual((await queue()).waiting.map((j) => j.seed), [2, 1]);
    await snapshot('queue');
    for (const width of [1120, 860, 674, 390, 320]) {
      await page.setViewportSize({ width, height: 850 });
      assert.ok(await $('header').evaluate((el) => el.scrollWidth <= el.clientWidth), width + ' header');
      assert.ok(await $('#queue-list').evaluate((el) => el.scrollWidth <= el.clientWidth), width + ' panel');
      if (width === 390) await snapshot('queue-mobile');
    }
    await pending.first().locator('[data-queue-action=cancel]').click();
    await $('#body .primary').click();
    await pending.nth(1).waitFor({ state: 'detached' });
    assert.deepEqual((await queue()).waiting.map((j) => j.seed), [1]);
    await $('#queue-toggle').click();
    await $('#queue-toggle:not(.paused)').waitFor();
    await $('#history').click();
    assert.ok(await $('#queue-drawer').isHidden());
    await $('.record').first().waitFor();
    await $('#queue').click();
    assert.ok(await $('#drawer').isHidden());
    await page.keyboard.press('Escape');
    assert.ok(await $('#queue-drawer').isHidden());
    assert.deepEqual(errors, []);
    console.log('PASS 生成队列 · 跨项目进度、暂停、批量入队、置顶、取消、恢复、移动端');
  } finally {
    await browser.close();
  }
})().catch((e) => { console.error(e); process.exitCode = 1; });
