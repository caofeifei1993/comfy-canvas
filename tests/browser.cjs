const { chromium } = require('playwright');
const assert = require('node:assert/strict');
const url = 'http://127.0.0.1:' + process.argv[2];
const asset = process.argv[3];
(async () => {
  assert.ok(asset && process.argv[2] !== '8796');
  const browser = await chromium.launch({ channel: 'chrome', headless: true });
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
  const errors = [];
  page.on('pageerror', (e) => errors.push(e.message));
  page.on('console', (m) => {
    if (m.type() === 'error') errors.push(m.text());
  });
  page.setDefaultTimeout(11500);
  const $ = (s) => page.locator(s);
  try {
    await page.goto(url, { waitUntil: 'networkidle' });
    assert.equal(await $('#status span').textContent(), 'ComfyUI 就绪');
    const action = await page.request.post(url + '/api/jobs', {
      data: { prompt: 'test' },
      headers: { Origin: 'https://example.invalid', 'X-Canvas': '1' },
    });
    assert.equal(action.status(), 400);
    const badGroup = await page.request.post(url + '/api/models', {
      data: { group: 'ref2va', url: 'https://example.invalid' },
      headers: { 'X-Canvas': '1' },
    });
    assert.equal(badGroup.status(), 400);
    await $('#status').click();
    const service = 'colab://' + 'a'.repeat(24) + '/h3';
    await $('[data-gpu="A100"]').click();
    await $('[data-create]').waitFor();
    await $('[data-create]').click();
    assert.match(await $('[data-confirmation]').innerText(), /10 个计算单元/);
    await $('[data-back]').click();
    await $('[data-address]').fill(service);
    assert.ok((await $('[data-address]').boundingBox()).width > 160);
    await $('[data-connect]').click();
    await $('[data-local]').waitFor();
    await page.waitForFunction(() => document.querySelector('#status span').textContent === 'Colab 就绪');
    assert.match(await $('.colab-panel').innerText(), /Test GPU/);
    assert.equal(await $('[data-group]').count(), 0);
    await $('[data-local]').click();
    await $('[data-group=ref2va]').waitFor();
    await $('#dismiss').click();
    console.log('PASS · Colab 地址、连接、可用模型和切回本机');
    await $('#status').click();
    await $('#setup [data-group=ref2va]').click();
    assert.equal(await $('#setup li').count(), 6);
    assert.match(await $('#setup p').textContent(), /40\.66 GiB/);
    assert.equal((await (await page.request.get(url + '/api/environment')).json()).transfer.state, 'idle');
    await $('#setup [data-confirm]').click();
    await $('#setup progress').waitFor();
    await $('#dismiss').click();
    await $('#status').click();
    await $('#setup [data-stop]').click();
    await page.getByText('模拟下载已停止').waitFor();
    assert.equal((await (await page.request.get(url + '/api/status')).json()).jobs.length, 0);
    await $('#dismiss').click();
    console.log('PASS · 环境检测、下载清单、二次确认、模拟进度与取消');
    await $('#rename').click();
    await $('#body input').fill('静夜');
    await $('#body .primary').click();
    await $('.example').click();
    await $('.choice').first().click();
    assert.ok((await $('textarea').inputValue()).length > 10);
    const file = page.waitForEvent('filechooser');
    await $('.drop').click();
    await (await file).setFiles(asset);
    await $('.preview img').waitFor();
    await $('[data-do=more]').click();
    await $('#file').setInputFiles(asset);
    await $('[data-frame="1"]').waitFor();
    await $('#file').setInputFiles(asset);
    await $('[data-frame="2"]').waitFor();
    await $('[data-frame="1"]').click();
    await $('[data-do=remove]').click();
    assert.equal(await $('[data-frame]').count(), 2);
    await $('textarea').fill('月光下，山间雾气缓缓流动。<b>风声</b>');
    await $('.combo select').selectOption('6');
    await $('.settings').click();
    await $('#body select').selectOption('pika6');
    await $('[value=paint]').check();
    await $('[value=cel]').check();
    assert.equal(await $('[value=paint]').isChecked(), false);
    await $('[name=seed]').fill('123');
    await $('#body .primary').click();
    const rect = await $('.ref').boundingBox();
    await page.mouse.move(rect.x + 90, rect.y + 27);
    await page.mouse.down();
    await page.mouse.move(rect.x + 62, rect.y + 52, { steps: 4 });
    await page.mouse.up();
    assert.equal(Math.round((await $('.ref').boundingBox()).x - rect.x), -28);
    await $('#minus').click();
    assert.notEqual(await $('#scale').textContent(), '100%');
    await $('#fit').click();
    await page.reload({ waitUntil: 'networkidle' });
    assert.equal(await $('#title').innerText(), '静夜');
    assert.match(await $('textarea').inputValue(), /雾气/);
    assert.equal(await $('.combo select').inputValue(), '6');
    await $('[data-do=generate]').click();
    await $('.result').waitFor();
    await page.waitForFunction(() => document.querySelector('.result')?.dataset.state === 'done', null, {
      timeout: 24000,
    });
    const [j] = (await (await page.request.get(url + '/api/status')).json()).jobs;
    assert.deepEqual([j.method, j.seed, j.refs.length, j.effects], ['pika6', 123, 2, ['cel']]);
    const video = $('.result video');
    await video.evaluate((el) => {
      el.muted = true;
      return el.play();
    });
    await page.waitForFunction(() => document.querySelector('video').currentTime > 0);
    await video.evaluate((el) => el.pause());
    assert.equal(await video.evaluate((el) => el.duration), 6);
    const part = await page.request.get(url + '/video/' + j.id + '.mp4', {
      headers: { Range: 'bytes=100-119' },
    });
    assert.equal(part.status(), 206);
    assert.equal((await part.body()).length, 20);
    const dl = page.waitForEvent('download');
    await $('.result a[download]').click();
    assert.equal(await (await dl).failure(), null);
    await $('#history').click();
    assert.equal(await $('.record p b').count(), 0);
    await $('.record [data-action=reuse]').click();
    assert.equal(await $('.ref').count(), 2);
    await $('#arrange').click();
    await $('.gen [data-do=menu]').last().click();
    await $('#body .danger').click();
    await $('#body .primary').click();
    assert.equal(await $('.gen').count(), 1);
    await page.reload({ waitUntil: 'networkidle' });
    await $('.result video').waitFor();
    await $('#new').click();
    const ref = $('.ref').last(),
      gen = $('.gen').last();
    await gen.locator('[data-do=ref2va]').click();
    await gen.locator('.settings').click();
    assert.equal(await $('#body select option').count(), 1);
    assert.equal(await $('#body select').inputValue(), 'pika6');
    await $('#body .primary').click();
    if (process.env.QA_DIR) await page.screenshot({ path: process.env.QA_DIR + '/ref-empty.png' });
    await gen.locator('[data-do=fl2va]').click();
    const chooseMedia = page.waitForEvent('filechooser');
    await ref.locator('.drop').click();
    await (await chooseMedia).setFiles([asset, process.argv[4]]);
    await ref.locator('.ref-preview video').waitFor();
    assert.equal(await gen.locator('[data-do=ref2va]').getAttribute('aria-pressed'), 'true');
    await ref.locator('[data-soundtrack]').check();
    assert.equal(await gen.locator('.bindings button').count(), 3);
    await gen.locator('.bindings button').first().click();
    assert.match(await gen.locator('textarea').inputValue(), /<Picture 1>/);
    await gen.locator('.example').click();
    await $('.choice').first().click();
    assert.match(await gen.locator('textarea').inputValue(), /<Video 1>/);
    await page.reload({ waitUntil: 'networkidle' });
    assert.equal(await ref.locator('[data-soundtrack]').isChecked(), true);
    if (process.env.QA_DIR) await page.screenshot({ path: process.env.QA_DIR + '/ref-active.png' });
    const chooseAudio = page.waitForEvent('filechooser');
    await ref.locator('[data-do=audio]').click();
    await (await chooseAudio).setFiles(process.argv[5]);
    await ref.locator('.ref-preview audio').waitFor();
    assert.equal(await ref.locator('[data-soundtrack]').count(), 0);
    await ref.locator('[data-do=remove]').click();
    await ref.locator('[data-soundtrack]').check();
    await gen.locator('.combo select').selectOption('6');
    await gen.locator('[data-do=generate]').click();
    await page.waitForFunction(
      () => document.querySelectorAll('.result[data-state=done]').length === 2,
      null,
      { timeout: 20000 },
    );
    const [rj] = (await (await page.request.get(url + '/api/status')).json()).jobs;
    assert.deepEqual(
      [rj.mode, rj.method, rj.refs.length, !!rj.clip, rj.soundtrack],
      ['ref2va', 'pika6', 1, true, true],
    );
    await $('#history').click();
    await $('.record [data-action=reuse]').first().click();
    assert.equal(await ref.locator('[data-soundtrack]').isChecked(), true);
    await page.setViewportSize({ width: 390, height: 844 });
    await gen.locator('[data-do=menu]').click();
    await page.getByText('定位到此镜头', { exact: true }).click();
    const bounds = await gen.boundingBox(),
      box = await ref.boundingBox();
    assert.ok(box.y + box.height <= bounds.y);
    if (process.env.QA_DIR) await page.screenshot({ path: process.env.QA_DIR + '/ref-mobile.png' });
    assert.deepEqual(errors, []);
    console.log('PASS · Ref2VA 混合素材、切换、标签、音轨、Pika 6 步限制、打包、复用与窄屏');
    console.log(
      'PASS · 上传/多图/提示词/参数/拖动/缩放/持久化/离线打包/测试音画合成/播放/范围请求/下载/复用/删除',
    );
  } catch (error) {
    console.error(errors, await $('body').innerText());
    console.error(await (await page.request.get(url + '/api/status')).json());
    throw error;
  } finally {
    await browser.close();
  }
})();
