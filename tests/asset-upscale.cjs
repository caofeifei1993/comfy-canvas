// Real UI and queue, test_asset_upscale.py provides a temporary, model-free backend.
const assert = require('node:assert/strict');
const { chromium } = require('playwright');
const [port, first, second, clip] = process.argv.slice(2);
assert.ok(port && port !== '8796');
const project = '0'.repeat(32);
const url = 'http://127.0.0.1:' + port;
(async () => {
  const browser = await chromium.launch({ channel: 'chrome', headless: true });
  const page = await browser.newPage({ viewport: { width: 1560, height: 930 } });
  page.setDefaultTimeout(8000);
  const errors = [], requests = [];
  const $ = (s) => page.locator(s);
  const up = (i = 0) => $('.upscale').nth(i);
  const mat = $('.ref');
  const out = mat.locator('[data-socket=out]');
  const drag = async (from, to) => {
    const a = await from.boundingBox(), b = await to.boundingBox();
    await page.mouse.move(a.x + a.width / 2, a.y + a.height / 2);
    await page.mouse.down();
    await page.mouse.move(b.x + b.width / 2, b.y + b.height / 2, { steps: 10 });
    assert.ok(await $('#live-wire').getAttribute('d'));
    await page.mouse.up();
  };
  const snap = async (name) => {
    if (process.env.QA_DIR) await page.screenshot({ path: process.env.QA_DIR + '/asset-' + name + '.png' });
  };
  page.on('pageerror', (e) => errors.push(e.stack));
  page.on('request', (r) => {
    if (r.method() !== 'POST') return;
    if (r.url().endsWith('/api/upscale/asset')) requests.push(r.postDataJSON());
    if (r.url().includes('/api/jobs')) errors.push(r.url());
  });
  try {
    await page.goto(url + '/?project=' + project, { waitUntil: 'networkidle' });
    await $('#add-upscale').click();
    await drag(out, up());
    await up().locator('[data-do=up-start]:enabled').waitFor();
    assert.equal(await $('.upscale-edge').count(), 1);
    assert.match(await up().innerText(), /图 1/);
    await $('#undo').click();
    assert.equal(await $('.upscale-edge').count(), 0);
    await $('#redo').click();
    assert.equal(await $('.upscale-edge').count(), 1);
    await mat.locator('[data-media="1"]').click();
    assert.match(await up().innerText(), /图 1/);
    await up().locator('[data-do=up-source]').click();
    await $('#body .choice').filter({ hasText: '图 2' }).click();
    assert.match(await up().innerText(), /图 2/);
    await $('#undo').click();
    assert.match(await up().innerText(), /图 1/);
    await mat.locator('[data-media="2"]').click();
    await mat.locator('.material-upscale').click();
    await $('#arrange').click();
    assert.match(await up(1).innerText(), /视频超分/);
    await snap('linked');
    assert.deepEqual(requests, []);
    await up().locator('[data-do=up-start]').click();
    await up().locator('.up-complete').waitFor();
    await page.waitForFunction(() => document.querySelector('.upscale img.sr-image')?.naturalWidth === 1728);
    await up().locator('[data-version=original]').click();
    await up().locator('img[src*="/original/"]').waitFor();
    await up(1).locator('[data-do=up-start]').click();
    await up(1).locator('.up-complete').waitFor();
    assert.deepEqual(requests, [
      { asset: first, kind: 'image', upscale: 'general2' },
      { asset: clip, kind: 'video', upscale: 'general2' },
    ]);
    await page.reload({ waitUntil: 'networkidle' });
    await up(1).locator('video[src*="/enhanced/"]').waitFor();
    await up().locator('img[src*="/enhanced/"]').waitFor();
    await $('#history').click();
    assert.doesNotMatch(await $('#records').innerText(), /undefined|NaN/);
    await $('#records .record').filter({ hasText: '图片超分' }).locator('[data-action=trash]').click();
    await $('#confirm-trash .primary').click();
    await $('#modal').waitFor({ state: 'hidden' });
    await $('#trash-toggle').click();
    await $('[data-restore]').click();
    await up().locator('.up-complete').waitFor();
    await $('#closeDrawer').click();
    await mat.locator('[data-media="1"]').click();
    await drag(out, $('#add-upscale'));
    assert.equal(await $('.upscale-edge').count(), 3);
    await $('#arrange').click();
    assert.match(await up(2).innerText(), /图 2/);
    await mat.locator('[data-media="2"]').click();
    await drag(up(2).locator('.upscale-in'), mat);
    assert.match(await up(2).innerText(), /视频超分/);
    await mat.locator('[data-media="0"]').click();
    const chooser = page.waitForEvent('filechooser');
    await mat.locator('[data-do=replace]').click();
    const img = await page.request.get(url + '/p/' + project + '/assets/' + second + '.png');
    await (await chooser).setFiles({ name: 'two.png', mimeType: 'image/png', buffer: await img.body() });
    await up().getByText(/素材已变更/).waitFor();
    assert.equal(await up().locator('.sr-image').count(), 0);
    assert.equal(await up(1).locator('video').count(), 1);
    assert.equal(requests.length, 2);
    await page.setViewportSize({ width: 390, height: 844 });
    await page.waitForFunction(() => document.querySelector('.gen').offsetTop > document.querySelector('.ref').offsetHeight);
    await drag(out, up(2).locator('.upscale-in'));
    assert.match(await up(2).innerText(), /图片超分/);
    assert.equal(requests.length, 2);
    await snap('mobile');
    assert.deepEqual(errors, []);
    console.log('PASS asset wire, toolbar, selection, undo, image/video, reload, trash, replacement and reverse drag');
  } catch (e) {
    console.error(errors, requests, (await $('body').innerText()).slice(-700));
    await snap('failure');
    throw e;
  } finally {
    await browser.close();
  }
})().catch((e) => { console.error(e); process.exitCode = 1; });
