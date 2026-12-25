const { chromium } = require('playwright');
const assert = require('node:assert/strict');
const [url, asset, tail] = process.argv.slice(2);
assert.match(url, /^http:\/\/127\.0\.0\.1:\d+$/);
assert.ok(!url.endsWith(':8796'));
const key = 'frame-h3-canvas-v2';
(async () => {
  const browser = await chromium.launch({ channel: 'chrome', headless: true });
  const page = await browser.newPage({ viewport: { width: 1550, height: 930 } });
  const errors = [];
  page.setDefaultTimeout(7500);
  page.on('pageerror', (e) => errors.push(e.stack));
  let waiting = false;
  await page.route('**/*', async (route) => {
    const req = route.request(),
      path = new URL(req.url()).pathname;
    if (!req.url().startsWith(url + '/') || (req.method() !== 'GET' && !path.startsWith('/api/frames/'))) {
      errors.push(path);
      return route.abort();
    }
    if (path === '/api/status' && waiting) {
      const data = await (await route.fetch()).json();
      Object.assign(
        data.jobs.find((j) => j.id.startsWith('b')),
        { state: 'running', stage: 'mux', started: Date.now() / 1000 },
      );
      return route.fulfill({ json: data });
    }
    return route.continue();
  });
  const $ = (s) => page.locator(s),
    src = $('.result').first(),
    shot = (i) => $('.gen').nth(i);
  const capture = async (n) => {
    if (process.env.QA_DIR) await page.screenshot({ path: process.env.QA_DIR + '/' + n + '.png' });
  };
  const state = () => page.evaluate((key) => JSON.parse(localStorage.getItem(key)), key);
  const frame = async (i) => (await state()).shots[i].frameLink;
  const drag = async (a, b) => {
    const p = await a.boundingBox(),
      q = await b.boundingBox();
    await page.mouse.move(p.x + p.width / 2, p.y + p.height / 2);
    await page.mouse.down();
    await page.mouse.move(q.x + q.width / 2, q.y + q.height / 2, { steps: 6 });
    assert.ok(await $('#live-wire').getAttribute('d'));
    await page.mouse.up();
  };
  const ready = (i) => shot(i).locator('[data-do=pick-frame]:enabled').waitFor();
  const picks = () =>
    page.evaluate(async (key) => {
      const { shots, materials } = JSON.parse(localStorage.getItem(key));
      const { jobInput } = await import('/ref.js');
      return shots.map((s) =>
        jobInput(
          s,
          materials.find((m) => m.id === s.materialId),
        ),
      );
    }, key);
  const pin = async (i, n) => {
    await shot(i).locator('[data-do=pick-frame]').click();
    await $('.frame-picker [type=number]').fill(String(n));
    await $('.frame-picker .primary:enabled').waitFor();
    await $('.frame-picker .primary').click();
    await ready(i);
  };
  try {
    await page.goto(url);
    await $('#new').click();
    await shot(1).locator('[data-do=t2va]').click();
    await shot(1).locator('[data-do=previous-frame]').click();
    const draft = await state();
    assert.equal(draft.shots[1].mode, 'fl2va');
    assert.equal(draft.shots[1].frameLink.source, draft.shots[0].id);
    assert.equal(draft.shots[1].frameLink.pick, null);
    assert.ok(await shot(1).locator('[data-do=generate]').isDisabled());
    assert.equal(await $('.frame-edge').count(), 1);
    await shot(1).locator('[data-do=unlink-frame]').click();
    assert.equal((await frame(1)), undefined);
    await page.evaluate(
      ({ key, asset }) => {
        const b = JSON.parse(localStorage.getItem(key));
        b.shots[0].job = 'a'.repeat(32);
        b.shots[0].prompt = '第一幕';
        b.shots[1].prompt = '转身';
        b.materials.forEach((m) => (m.refs = [asset]));
        localStorage.setItem(key, JSON.stringify(b));
      },
      { key, asset },
    );
    await page.reload();
    await $('.output-port').waitFor();
    await $('#fit').click();
    await drag($('.output-port'), shot(0).locator('.socket'));
    assert.equal(await frame(0), undefined);
    await drag($('.output-port'), shot(1).locator('.socket'));
    await ready(1);
    assert.deepEqual((await picks())[1].refs, [tail, asset]);
    assert.equal((await frame(1)).index, 47);
    assert.equal(await $('.frame-edge').count(), 1);
    await capture('sequence');
    await shot(1).locator('[data-do=ref2va]').click();
    assert.deepEqual((await picks())[1].refs, [asset, tail]);
    assert.equal((await picks())[1].startFrame, tail);
    await shot(1).locator('[data-do=pick-frame]').click();
    await $('.frame-picker [data-prev]').click();
    await $('.frame-picker .primary:enabled').waitFor();
    assert.equal(await $('.frame-picker [type=number]').inputValue(), '47');
    await capture('picker');
    await $('.frame-picker .primary').click();
    await ready(1);
    assert.equal((await frame(1)).index, 46);
    await pin(1, 16);
    const pinned = await frame(1);
    assert.equal(pinned.index, 15);
    await $('#undo').click();
    assert.equal((await frame(1)).index, 46);
    await $('#redo').click();
    assert.deepEqual(await frame(1), pinned);
    await shot(1).locator('.settings').click();
    await $('.sr-line input[value="2"]').check();
    await capture('settings');
    await $('#body .primary').click();
    assert.equal((await picks())[1].upscale, 'general2');
    await page.reload();
    await ready(1);
    assert.deepEqual(await frame(1), pinned);
    await $('.versions [data-version=video]').click();
    assert.match(await $('.result video').getAttribute('src'), /\/video\//);
    await src.locator('[data-action=upscale]').click();
    assert.ok(await $('#modal').isVisible());
    await $('#dismiss').click();
    await src.locator('[data-do=next-shot]').click();
    await ready(2);
    assert.equal((await picks())[2].refs[0], tail);
    await $('#undo').click();
    assert.equal(await $('.gen').count(), 2);
    await $('#redo').click();
    await ready(2);
    assert.equal((await picks())[2].refs[0], tail);
    await capture('next');
    await $('#fit').click();
    await shot(1).locator('[data-do=unlink-frame]').click();
    assert.deepEqual((await picks())[1].refs, [asset]);
    await drag(shot(1).locator('.socket'), $('.output-port'));
    await ready(1);
    await pin(1, 16);
    // Simulate a different completed job replacing shot 1. No queue or inference endpoint exists.
    waiting = true;
    await page.evaluate((key) => {
      const b = JSON.parse(localStorage.getItem(key));
      b.shots[0].job = 'b'.repeat(32);
      localStorage.setItem(key, JSON.stringify(b));
    }, key);
    await page.reload();
    await $('.result[data-state=running]').waitFor();
    assert.ok(await shot(1).locator('[data-do=generate]').isDisabled());
    waiting = false;
    await ready(1);
    await ready(2);
    assert.equal((await frame(1)).job, 'b'.repeat(32));
    assert.equal((await frame(1)).index, 15);
    assert.equal((await frame(2)).index, 23);
    assert.equal((await frame(2)).pick, null);
    assert.notEqual((await frame(2)).asset, tail);
    assert.equal((await picks())[1].prompt, '转身');
    await shot(1).locator('[data-do=pick-frame]').click();
    await $('[data-tail]').click();
    await $('.frame-picker .primary:enabled').click();
    await ready(1);
    assert.equal((await frame(1)).asset, (await frame(2)).asset);
    await $('#fit').click();
    await shot(0).locator('[data-do=menu]').click();
    await $('#body .danger').click();
    await $('#body .primary').click();
    assert.equal(await $('.frame-edge').count(), 0);
    assert.equal(await $('.frame-strip:visible').count(), 0);
    assert.deepEqual(errors, []);
    console.log(
      'PASS drag, manual frame, auto refresh, mode/parameters, persistence, branches, output versions, removal',
    );
  } catch (e) {
    await capture('sequence-failure');
    console.error(errors, (await $('body').innerText()).slice(-1100));
    throw e;
  } finally {
    await browser.close();
  }
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
