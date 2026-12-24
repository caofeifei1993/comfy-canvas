// Entirely offline. Requests are fulfilled from web/ or fixtures. No canvas server or ComfyUI.
const { chromium } = require('playwright');
const assert = require('node:assert/strict');
const path = require('node:path');
const web = path.resolve(__dirname, '../web');
const origin = 'http://localhost:17639';
const key = 'frame-h3-canvas-v2';
const legacyKey = 'frame-h3-canvas-v1';
const legacy = {
  title: '共享素材测试',
  serial: 2,
  shots: [1, 2].map((index) => ({
    id: 's' + index,
    index,
    prompt: '原提示词' + index,
    mode: 'ref2va',
    method: 'pika6',
    pos: {
      ref: { x: 0, y: (index - 1) * 500 },
      gen: { x: 470, y: (index - 1) * 500 },
      result: { x: 1000, y: (index - 1) * 500 },
    },
    refs: ['a'.repeat(64), 'b'.repeat(64)],
    frame: 1,
    viewMedia: 'image',
    duration: 4 + index,
    seed: index,
    effects: [],
    job: null,
  })),
};
(async () => {
  const browser = await chromium.launch({ channel: 'chrome', headless: true });
  const page = await browser.newPage({ viewport: { width: 1420, height: 960 }, serviceWorkers: 'block' });
  const errors = [];
  const $ = (s) => page.locator(s);
  const shot = (i) => $('.gen').nth(i),
    ref = (i) => $('.ref').nth(i);
  const board = () => page.evaluate((k) => JSON.parse(localStorage.getItem(k)), key);
  const payloads = () =>
    page.evaluate(async (k) => {
      const { shots, materials } = JSON.parse(localStorage.getItem(k));
      const { jobInput } = await import('/ref.js');
      return shots.map(
        (s) =>
          s.materialId &&
          jobInput(
            s,
            materials.find((m) => m.id === s.materialId),
          ),
      );
    }, key);
  let id = 0;
  await page.route('**/*', (route) => {
    const req = route.request(),
      url = new URL(req.url()),
      p = url.pathname;
    if (url.origin === origin) {
      if (req.method() === 'GET') {
        if (p === '/api/status') return route.fulfill({ json: {
          jobs: [], refReady: true, error: '', videoSizes: ['864x480', '720x1280', '768x768'],
          videoModels: { local: ['turbo8', 'pika6', 'turbo4', 'ref2va'].map((id) => ({ id, label: id, ready: true })), api: [] },
        } });
        if (p.startsWith('/assets/')) return route.fulfill({ path: path.join(web, 'scenery.svg') });
        if (p === '/' || /^\/[\w.-]+\.(?:css|js|svg)$/.test(p))
          return route.fulfill({ path: path.join(web, p === '/' ? 'index.html' : p) });
      }
      if (req.method() === 'POST' && (p === '/api/assets/video' || p === '/api/assets/audio')) {
        return route.fulfill({ json: { id: String(++id).padStart(64, '0'), hasAudio: true, duration: 4 } });
      }
      if (req.method() === 'POST' && p === '/api/assets') {
        id++;
        if (req.postData() === 'reject') return route.fulfill({ status: 400, json: { error: '上传失败' } });
        return route.fulfill({ json: { id: String(id).padStart(64, '0') } });
      }
    }
    errors.push('Unexpected request ' + p);
    return route.abort();
  });
  page.setDefaultTimeout(4000);
  page.on('pageerror', (err) => errors.push(err.stack));
  const center = async (locator) => {
    const b = await locator.boundingBox();
    return { x: b.x + b.width / 2, y: b.y + b.height / 2 };
  };
  const drag = async (from, to, cancel = false) => {
    const a = await center(from),
      b = to.boundingBox ? await center(to) : to;
    await page.mouse.move(a.x, a.y);
    await page.mouse.down();
    await page.mouse.move(b.x, b.y, { steps: 6 });
    assert.ok(await $('#live-wire').getAttribute('d'));
    if (cancel) await page.keyboard.press('Escape');
    await page.mouse.up();
    assert.equal(await $('#live-wire').getAttribute('d'), null);
    assert.equal(await $('#modal[open]').count(), 0);
  };
  const replace = async (loc, body) => {
    const result = page.waitForResponse((res) => res.url().endsWith('/api/assets'));
    const chooser = page.waitForEvent('filechooser');
    await loc.locator('[data-do=replace]').click();
    await (await chooser).setFiles({ name: 'test.png', mimeType: 'image/png', buffer: Buffer.from(body) });
    await result;
    await $('.uploading').waitFor({ state: 'detached' });
  };
  const reloadBoard = async () => {
    await page.reload();
    // The canvas loads the workspace and the model list asynchronously.
    await shot(0).getByLabel('视频模型').waitFor();
  };
  const capture = async (name) => {
    if (process.env.QA_DIR) await page.screenshot({ path: path.join(process.env.QA_DIR, name + '.png') });
  };
  try {
    await page.goto(origin);
    await $('.gen .socket').waitFor();
    await page.evaluate(
      ({ legacy, legacyKey, key }) => {
        localStorage.removeItem(key);
        localStorage.setItem(legacyKey, JSON.stringify(legacy));
      },
      { legacy, legacyKey, key },
    );
    await reloadBoard();
    assert.equal((await board()).materials.length, 2);
    assert.deepEqual(await page.evaluate((k) => JSON.parse(localStorage.getItem(k)), legacyKey), legacy);
    assert.equal(await $('.edge').count(), 2);
    await $('#minus').click();
    const material = ref(0).locator('.socket'),
      input = shot(1).locator('.socket');
    await drag(material, input, true);
    assert.notEqual((await board()).shots[0].materialId, (await board()).shots[1].materialId);
    const separate = await board();
    await drag(material, input);
    const joined = await board();
    assert.equal(joined.shots[0].materialId, joined.shots[1].materialId);
    assert.equal(joined.materials.length, 2, 'Previous nonempty material must remain available');
    assert.equal(await ref(0).locator('.source-count').innerText(), '2 个镜头');
    await $('#undo').click();
    assert.deepEqual((await board()).shots, separate.shots);
    await $('#redo').click();
    assert.deepEqual((await board()).shots, joined.shots);
    await shot(0).locator('[data-do=menu]').click();
    await page.getByText('复制镜头', { exact: true }).click();
    const clone = await board();
    assert.equal(clone.shots.length, 3);
    assert.equal(clone.materials.length, 3);
    await $('#undo').click();
    assert.deepEqual((await board()).materials, joined.materials);
    assert.deepEqual((await board()).shots, joined.shots);
    await $('#redo').click();
    assert.deepEqual(await board(), clone);
    await $('#undo').click();
    await shot(1).locator('textarea').fill('抬眼微笑');
    await shot(1).getByLabel('视频时长').selectOption('8');
    const size = shot(1).getByLabel('视频分辨率');
    await size.selectOption('720x1280');
    assert.deepEqual((await payloads()).map((p) => p.size), ['864x480', '720x1280']);
    await $('#undo').click();
    assert.equal(await size.inputValue(), '864x480');
    await $('#redo').click();
    assert.equal(await size.inputValue(), '720x1280');
    await shot(1).locator('.settings').click();
    assert.match(await $('#body').innerText(), /1440×2560/);
    assert.match(await $('#body').innerText(), /2880×5120/);
    await $('#dismiss').click();
    await ref(0).locator('[data-media="0"]').click();
    const initialRefs = await payloads();
    await replace(ref(0), 'first');
    const shared = await payloads();
    assert.deepEqual(
      shared.map((p) => [p.prompt, p.duration, p.seed, p.method]),
      [
        ['原提示词1', 5, 1, 'pika6'],
        ['抬眼微笑', 8, 2, 'pika6'],
      ],
    );
    assert.deepEqual(shared[0].refs, shared[1].refs);
    assert.deepEqual(shared.map((p) => p.size), ['864x480', '720x1280']);
    assert.equal(shared[0].refs[0], String(id).padStart(64, '0'));
    assert.equal(shared[1].refs[1], 'b'.repeat(64));
    assert.equal(await $('.source-chip img[src$="1.png"]').count(), 2);
    await replace(ref(0), 'reject');
    assert.deepEqual(await payloads(), shared, 'Failed upload must leave every shot unchanged');
    const uploads = id;
    await $('#undo').click();
    assert.deepEqual(await payloads(), initialRefs);
    await $('#redo').click();
    assert.deepEqual(await payloads(), shared);
    assert.equal(id, uploads, 'Redo must reuse the stored asset');
    await reloadBoard();
    assert.deepEqual(await payloads(), shared);
    await drag(input, ref(1).locator('.preview'));
    assert.notEqual((await payloads())[1].refs[0], shared[0].refs[0]);
    await shot(1).locator('.source-chip').click();
    await page.getByText('断开连接', { exact: true }).click();
    assert.equal(await $('.edge').count(), 1);
    assert.equal(await shot(1).locator('[data-do=generate]').isDisabled(), true);
    await $('#undo').click();
    assert.equal(await $('.edge').count(), 2);
    await $('#redo').click();
    assert.equal(await $('.edge').count(), 1);
    await reloadBoard();
    assert.equal((await board()).shots[1].materialId, null);
    await drag(input, material);
    assert.deepEqual(await payloads(), shared);
    await shot(1).locator('.source-chip').click();
    await page.getByText('转为独立素材', { exact: true }).click();
    assert.equal((await board()).materials.length, 3);
    await replace(ref(2), 'separate');
    assert.deepEqual((await payloads())[0], shared[0]);
    assert.notDeepEqual((await payloads())[1].refs, shared[1].refs);
    console.log(
      'PASS migration, cancel, rewire, synchronized replacement, atomic failure, disconnect, independent copy',
    );
    await page.evaluate(() => localStorage.clear());
    await reloadBoard();
    await shot(0).locator('[data-do=ref2va]').click();
    const prompt = shot(0).locator('textarea');
    await prompt.pressSequentially('abc');
    const nativeUndo = () => prompt.evaluate((field) =>
      field.dispatchEvent(new KeyboardEvent('keydown', { key: 'z', ctrlKey: true, bubbles: true, cancelable: true })),
    );
    assert.ok(await nativeUndo(), 'Text editing keeps native shortcuts');
    await $('#undo').click();
    assert.equal(await prompt.inputValue(), '');
    await $('#redo').click();
    assert.equal(await prompt.inputValue(), 'abc');
    await $('#undo').click();
    await $('#fit').click();
    assert.ok(await $('#redo').isEnabled());
    await prompt.fill('窗边，人物轻轻转头。');
    assert.ok(await $('#redo').isDisabled(), 'A new edit invalidates redo');
    const choose = page.waitForEvent('filechooser');
    await $('.drop').click();
    await (await choose).setFiles({ name: 'a.png', mimeType: 'image/png', buffer: Buffer.from('new') });
    await $('.ref .preview img').waitFor();
    await $('#new').click();
    await drag(material, shot(1).locator('textarea'));
    assert.equal(await $('.ref').count(), 1);
    assert.equal((await payloads())[1].method, 'pika6');
    await $('#arrange').click();
    await capture('pair');
    const mockMedia = async (type) => {
      const input = page.waitForEvent('filechooser');
      await ref(0)
        .locator('[data-do=' + type + ']')
        .click();
      const file = type === 'video' ? ['clip.mp4', 'video/mp4'] : ['sound.wav', 'audio/wav'];
      await (await input).setFiles({ name: file[0], mimeType: file[1], buffer: Buffer.from('fixture') });
      await ref(0)
        .locator('.preview ' + type)
        .waitFor();
    };
    await mockMedia('video');
    await $('[data-soundtrack]').check();
    assert.equal(await $('.bindings [data-insert="<Audio 1>"]').count(), 2);
    assert.ok((await payloads()).every((p) => p.clip && p.soundtrack));
    const soundtrack = await payloads();
    await mockMedia('audio');
    const narrated = await payloads();
    await $('#undo').click();
    assert.deepEqual(await payloads(), soundtrack);
    await $('#redo').click();
    assert.deepEqual(await payloads(), narrated);
    assert.ok((await payloads()).every((p) => p.audio && p.clip && !p.soundtrack));
    await shot(1).locator('[data-do=t2va]').click();
    const textOnly = await payloads();
    assert.equal(textOnly[1].mode, 't2va');
    assert.deepEqual(textOnly[1].refs, []);
    assert.ok(!textOnly[1].audio && !textOnly[1].clip && !textOnly[1].soundtrack);
    assert.deepEqual(textOnly[0], narrated[0]);
    assert.ok(await shot(1).locator('.socket.in').isHidden());
    await shot(1).locator('[data-do=ref2va]').click();
    assert.deepEqual(await payloads(), narrated);
    console.log('PASS text-only video omits shared assets and restores links when switching back');
    await shot(1).locator('[data-do=fl2va]').click();
    const mixed = await payloads();
    assert.ok(mixed[0].audio && mixed[0].clip);
    assert.ok(!mixed[1].clip && !mixed[1].audio && mixed[1].method === 'turbo8');
    assert.deepEqual(mixed[0].refs, mixed[1].refs);
    await shot(1).locator('[data-do=ref2va]').click();
    await shot(1).locator('textarea').fill('参考 <Audio 1> 的声音。');
    await ref(0).locator('[data-do=remove]').click();
    assert.equal(await $('.binding-warning:visible').count(), 1);
    assert.equal(await shot(1).locator('textarea').inputValue(), '参考 <Audio 1> 的声音。');
    await $('[data-soundtrack]').check();
    assert.equal(await $('.binding-warning:visible').count(), 0);
    await shot(1).locator('textarea').fill('走入画面。');
    await ref(0).locator('[data-media="1"]').click();
    await ref(0).locator('[data-do=remove]').click();
    assert.ok((await payloads()).every((p) => !p.clip && !p.audio && !p.soundtrack));
    console.log('PASS shared video, soundtrack, audio, mixed generation modes and missing references');
    await ref(0).locator('[data-do=branch]').click();
    assert.equal(await $('.gen').count(), 3);
    assert.equal(await $('.ref').count(), 1);
    assert.equal(await $('.edge').count(), 3);
    const edge = $('.edge .hit').first();
    const middle = await edge.evaluate((path) => {
      const p = path.getPointAtLength(path.getTotalLength() / 2).matrixTransform(path.getScreenCTM());
      return { x: p.x, y: p.y };
    });
    await page.mouse.click(middle.x, middle.y);
    assert.equal(await $('#modal[open]').count(), 1);
    await $('#dismiss').click();
    await drag(material, { x: 1180, y: 424 });
    assert.equal(await $('.gen').count(), 4);
    assert.equal(await $('.ref').count(), 1);
    await $('#arrange').click();
    const before = await $('.edge .wire').first().getAttribute('d');
    const start = await center($('.ref .tile'));
    await page.mouse.move(start.x, start.y);
    await page.mouse.down();
    await page.mouse.move(start.x - 30, start.y + 24, { steps: 3 });
    await page.mouse.up();
    const after = await $('.edge .wire').first().getAttribute('d');
    assert.notEqual(after, before);
    await $('#undo').click();
    assert.equal(await $('.edge .wire').first().getAttribute('d'), before);
    await $('#redo').click();
    assert.equal(await $('.edge .wire').first().getAttribute('d'), after);
    await reloadBoard();
    assert.equal(await $('.edge').count(), 4);
    await shot(0).locator('[data-do=menu]').click();
    await $('#body .danger').click();
    await $('#body .primary').click();
    assert.equal(await $('.edge').count(), 3);
    assert.equal(await $('.ref').count(), 1);
    await $('#undo').click();
    assert.equal(await $('.edge').count(), 4);
    await $('#redo').click();
    assert.equal(await $('.edge').count(), 3);
    await replace(ref(0), 'again');
    assert.ok((await payloads()).every((p) => p.refs[0] === String(id).padStart(64, '0')));
    await ref(0).locator('[data-do=remove]').click();
    assert.equal(await $('.bindings button').count(), 0);
    assert.ok((await payloads()).every((p) => p.refs.length === 0));
    await page.setViewportSize({ width: 390, height: 844 });
    // A desktop branch can already be below y=ref.height before the resize event.
    await page.waitForFunction(() => {
      const shot = document.querySelector('.gen');
      const material = document.querySelector('.ref');
      return shot.offsetLeft === 0 && shot.offsetTop > material.offsetTop + material.offsetHeight;
    });
    assert.ok(await shot(0).getByLabel('视频模型').isVisible());
    await capture('narrow');
    const mb = await ref(0).boundingBox();
    assert.ok((await shot(0).boundingBox()).y > mb.y + mb.height);
    await material.click();
    await page.getByText('断开 镜头 02', { exact: true }).click();
    assert.equal(await $('.edge').count(), 2);
    await drag(material, shot(0).locator('.socket'));
    assert.equal(await $('.edge').count(), 3);
    await $('#undo').click();
    assert.equal(await $('.edge').count(), 2);
    await $('#redo').click();
    assert.equal(await $('.edge').count(), 3);
    assert.ok(await $('header').evaluate((el) => el.scrollWidth <= el.clientWidth));
    assert.deepEqual(errors, []);
    console.log(
      'PASS blank drop, shared branch, zoom, link menu, node movement, deletion, narrow layout. No job requests.',
    );
  } catch (e) {
    console.error(errors, (await $('body').innerText()).slice(0, 950));
    await capture('failure');
    throw e;
  } finally {
    await browser.close();
  }
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
