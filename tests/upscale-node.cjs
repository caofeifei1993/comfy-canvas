// Serve only synthetic media and local app files. All mutations are intercepted here.
const assert = require('node:assert/strict');
const { chromium } = require('playwright');
const [url, asset] = process.argv.slice(2);
assert.match(url, /^http:\/\/127\.0\.0\.1:\d+$/);
assert.ok(!url.endsWith(':8796'));
const key = 'frame-h3-canvas-v2';
const a = 'a'.repeat(32),
  b = 'b'.repeat(32),
  c = 'c'.repeat(32);
(async () => {
  const browser = await chromium.launch({ channel: 'chrome', headless: true });
  const page = await browser.newPage({ viewport: { width: 1560, height: 900 }, serviceWorkers: 'block' });
  page.setDefaultTimeout(5500);
  const errors = [],
    requests = [];
  let child;
  page.on('pageerror', (err) => errors.push(err.stack));
  await page.route('**/*', async (route) => {
    const req = route.request(),
      { origin, pathname } = new URL(req.url());
    if (origin === url && req.method() === 'GET') {
      if (pathname === '/api/status') {
        const data = await (await route.fetch()).json();
        data.upscaleModels = ['general', 'anime'];
        if (child) data.jobs.push(child);
        return route.fulfill({ json: data });
      }
      if (pathname === '/video/' + c + '.mp4' || pathname === '/enhanced/' + c + '.mp4')
        return route.fulfill({ response: await route.fetch({ url: url + pathname.replace(c, a) }) });
      return route.continue();
    }
    if (origin === url && req.method() === 'POST' && pathname === '/api/upscale/' + a) {
      requests.push(req.postDataJSON());
      child = {
        id: requests.length === 1 ? 'd'.repeat(32) : c,
        created: Date.now() / 1000,
        state: 'queued',
        sourceJob: a,
        duration: 2,
        method: 'pika6',
        prompt: '模拟超分',
        upscale: req.postDataJSON().upscale,
      };
      return route.fulfill({ json: child });
    }
    if (
      origin === url &&
      req.method() === 'POST' &&
      child &&
      pathname === '/api/jobs/' + child.id + '/cancel'
    ) {
      child.state = 'cancelled';
      return route.fulfill({ json: child });
    }
    errors.push('Unexpected request ' + pathname);
    return route.abort();
  });
  const $ = (s) => page.locator(s),
    up = (i = 0) => $('.upscale').nth(i),
    out = (i = 0) => $('.result').nth(i);
  const state = () => page.evaluate((k) => JSON.parse(localStorage.getItem(k)), key);
  const capture = async (name) => {
    if (process.env.QA_DIR) await page.screenshot({ path: process.env.QA_DIR + '/' + name + '.png' });
  };
  const center = async (l) => {
    const r = await l.boundingBox();
    return { x: r.x + r.width / 2, y: r.y + r.height / 2 };
  };
  const drag = async (from, to, cancel = false) => {
    const p = await center(from),
      q = to.boundingBox ? await center(to) : to;
    await page.mouse.move(p.x, p.y);
    await page.mouse.down();
    await page.mouse.move(q.x, q.y, { steps: 8 });
    assert.ok(await $('#live-wire').getAttribute('d'));
    if (cancel) await page.keyboard.press('Escape');
    await page.mouse.up();
    assert.equal(await $('#live-wire').getAttribute('d'), null);
  };
  const srPort = (i = 0) => out(i).locator('.upscale-out');
  const start = (i = 0) => up(i).locator('[data-do=up-start]');
  try {
    await page.goto(url);
    await $('#new').click();
    await page.evaluate(
      ({ key, asset, a, b }) => {
        const board = JSON.parse(localStorage.getItem(key));
        delete board.upscalers;
        delete board.upscaleSerial;
        board.shots.forEach((s, i) =>
          Object.assign(s, { job: i === 0 ? a : b, prompt: '镜头 ' + i, upscale: 'off' }),
        );
        board.materials.forEach((m) => (m.refs = [asset]));
        localStorage.setItem(key, JSON.stringify(board));
      },
      { key, asset, a, b },
    );
    await page.reload();
    await srPort(1).waitFor();
    await $('#fit').click();
    const orig = await state();
    const blank = { x: 1455, y: 305 };
    await drag(srPort(), blank, true);
    assert.equal(await $('.upscale').count(), 0);
    await drag(srPort(), blank);
    await start().waitFor();
    assert.equal((await state()).upscalers[0].source, orig.shots[0].id);
    assert.equal(await $('.upscale-edge').count(), 1);
    assert.ok(await start().isEnabled());
    await capture('upscale-link');
    await up().locator('[value="4"]').check();
    await up().locator('[value="anime"]').check();
    await page.keyboard.press('Control+Enter');
    assert.equal((await state()).upscalers[0].preset, 'anime4');
    assert.deepEqual((await state()).shots, orig.shots);
    await page.reload();
    await up().locator('[data-do=up-start]:enabled').waitFor();
    assert.ok(await up().locator('[value="anime"]').isChecked());
    await $('#fit').click();
    await drag(srPort(1), up().locator('.upscale-in'));
    assert.equal((await state()).upscalers[0].source, orig.shots[1].id);
    await up().locator('[data-do=up-unlink]').click();
    assert.ok(await start().isDisabled());
    await drag(up().locator('.upscale-in'), srPort());
    assert.equal((await state()).upscalers[0].source, orig.shots[0].id);
    await $('#add-upscale').click();
    assert.ok(await start(1).isDisabled());
    await drag($('.ref .socket').first(), up(1));
    assert.equal((await state()).upscalers[1].source, orig.materials[0].id);
    assert.equal((await state()).upscalers[1].slot, 'image:0');
    await up(1).locator('[data-do=up-unlink]').click();
    assert.equal((await state()).upscalers[1].source, null);
    await drag(out().locator('.output-port'), up(1));
    assert.equal(await $('.upscale-edge').count(), 2);
    assert.ok(await up(1).locator('[value="general"]').isChecked());
    assert.ok(await up().locator('[value="anime"]').isChecked());
    assert.deepEqual(requests, []);
    await start().click();
    await up().locator('.up-progress [data-action=cancel]').waitFor();
    assert.deepEqual(requests, [{ upscale: 'anime4' }]);
    assert.ok(await start(1).isDisabled());
    assert.ok(await up().locator('[data-do=up-remove]').isDisabled());
    Object.assign(child, { state: 'running', stage: 'upscale', upscaleFrames: 18 });
    await up().locator('progress[value="18"]').waitFor();
    await up().locator('[data-action=cancel]').click();
    await $('#body .primary').click();
    await up().locator('[data-do=up-start]:enabled').waitFor();
    await start(1).click();
    await up(1).locator('.up-progress [data-action=cancel]').waitFor();
    assert.deepEqual(requests, [{ upscale: 'anime4' }, { upscale: 'general2' }]);
    // The last edit wired the second upscaler. Its queued job must stay
    // attached until completion, then redo should reuse the existing result.
    const queued = (await state()).upscalers[1];
    await $('#undo').click();
    assert.deepEqual((await state()).upscalers[1], queued);
    assert.ok(await $('#redo').isDisabled());
    Object.assign(child, { state: 'done', upscaleReady: true });
    await up(1).locator('.up-complete').waitFor();
    await $('#undo').click();
    assert.equal((await state()).upscalers[1].source, null);
    await $('#redo').click();
    assert.deepEqual((await state()).upscalers[1], queued);
    assert.equal(requests.length, 2);
    await $('#arrange').click();
    await capture('upscale-done');
    assert.equal(await up(1).locator('video').getAttribute('src'), '/enhanced/' + c + '.mp4');
    await up(1).locator('[data-version=video]').click();
    assert.equal(
      new URL(await up(1).locator('video').getAttribute('src'), url).pathname,
      '/video/' + c + '.mp4',
    );
    await page.reload();
    await up(1).locator('.up-complete').waitFor();
    // The same shot now points at a different completed original.
    await page.evaluate(
      ({ key, b }) => {
        const board = JSON.parse(localStorage.getItem(key));
        board.shots[0].job = b;
        localStorage.setItem(key, JSON.stringify(board));
      },
      { key, b },
    );
    await page.reload();
    await up(1).locator('[data-do=up-start]:enabled').waitFor();
    assert.match(await up(1).innerText(), /原片已变更/);
    assert.equal(await up(1).locator('video').count(), 0);
    assert.equal(requests.length, 2);
    const previousSource = (await state()).upscalers[1];
    await drag(srPort(1), up(1));
    assert.equal(await up(1).locator('video').count(), 0);
    assert.equal((await state()).upscalers[1].job, null);
    await $('#undo').click();
    assert.deepEqual((await state()).upscalers[1], previousSource);
    await $('#redo').click();
    assert.equal((await state()).upscalers[1].job, null);
    assert.equal(requests.length, 2);
    await up(1).locator('[data-do=up-remove]').click();
    await $('#body .primary').click();
    assert.equal(await $('.upscale').count(), 1);
    await out().locator('[data-do=up-add]').click();
    await up(1).locator('[data-do=up-start]:enabled').waitFor();
    await capture('upscale-card');
    await page.setViewportSize({ width: 390, height: 844 });
    await $('#fit').click();
    await drag(up(1).locator('.upscale-in'), srPort(1));
    assert.equal((await state()).upscalers[1].source, orig.shots[1].id);
    await page.setViewportSize({ width: 1560, height: 900 });
    await $('#arrange').click();
    await $('.gen').first().locator('[data-do=menu]').click();
    await $('#body .danger').click();
    await $('#body .primary').click();
    assert.equal((await state()).upscalers[0].source, null);
    assert.equal(await $('.upscale-edge').count(), 1);
    assert.equal(requests.length, 2);
    assert.deepEqual(errors, []);
    console.log(
      'PASS standalone nodes, manual run only, dragging, rewiring, restore, presets, cancellation, playback, mobile and deletion',
    );
  } catch (e) {
    await capture('upscale-failure');
    console.error(errors, requests, (await state())?.upscalers);
    throw e;
  } finally {
    await browser.close();
  }
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
