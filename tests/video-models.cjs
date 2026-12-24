// Only the temporary, non-executing server in test_video_api.py.
const { chromium } = require('playwright');
const assert = require('node:assert/strict');
const port = process.argv[2];
assert.ok(port && !['8796', '8798'].includes(port));
const base = 'http://127.0.0.1:' + port;
(async () => {
  const browser = await chromium.launch({ channel: 'chrome', headless: true });
  const page = await browser.newPage({ viewport: { width: 1440, height: 930 } });
  const errors = [];
  page.on('pageerror', (err) => errors.push(err.message));
  page.setDefaultTimeout(6500);
  const $ = (q) => page.locator(q).first();
  const snapshot = async (name) => {
    if (process.env.QA_DIR) await page.screenshot({ path: process.env.QA_DIR + '/models-' + name + '.png' });
  };
  try {
    await page.goto(base, { waitUntil: 'networkidle' });
    const model = $('select[name=videoModel]');
    const size = $('select[name=videoSize]');
    const duration = $('select[aria-label="视频时长"]');
    await model.locator('option[value=ref2va]').waitFor({ state: 'attached' });
    await model.selectOption('ref2va');
    assert.equal(await $('.gen [data-do=ref2va]').getAttribute('aria-pressed'), 'true');
    await model.selectOption('turbo4');
    assert.equal(await $('.gen [data-do=fl2va]').getAttribute('aria-pressed'), 'true');
    await $('.gen [data-do=t2va]').click();
    await size.selectOption('480x864');
    await duration.selectOption('11');
    await $('.gen textarea').fill('一艘白色小船缓缓驶过水面。');
    await model.selectOption('configure');
    const provider = $('#video-api select[name=provider]');
    await provider.waitFor();
    assert.equal(await provider.locator('option').count(), 3);
    await provider.selectOption('minimax');
    assert.ok((await $('#video-api [name=models]').inputValue()).includes('MiniMax-H3'));
    await snapshot('settings');
    await provider.selectOption('videos');
    await $('#video-api [name=url]').fill('http://127.0.0.1:12345/v1');
    await $('#video-api [name=models]').fill('sample-1\nsample-2');
    await $('#video-api [name=key]').fill('placeholder-test-credential');
    await $('#video-api .primary').click();
    await $('#modal').waitFor({ state: 'hidden' });
    assert.equal(await size.inputValue(), '720x1280');
    assert.equal(await duration.inputValue(), '12');
    await model.selectOption('pika6');
    assert.equal(await size.inputValue(), '480x864');
    assert.equal(await duration.inputValue(), '11');
    await model.selectOption({label: 'sample-2 · 127.0.0.1:12345'});
    await page.waitForFunction(() => document.querySelector('#saved').textContent.includes('已保存'));
    await page.reload({ waitUntil: 'networkidle' });
    assert.ok((await $('select[name=videoModel] option:checked').textContent()).includes('sample-2'));
    await snapshot('api');
    const queue = async () => (await page.request.get(base + '/api/projects/queue')).json();
    page.once('dialog', async (popup) => {
      assert.ok(popup.message().includes('127.0.0.1:12345'));
      await popup.dismiss();
    });
    await $('.gen [data-do=generate]').click();
    assert.equal((await queue()).waiting.length, 0);
    page.once('dialog', (popup) => popup.accept());
    await $('.gen [data-do=generate]').click();
    await $('.node.result').waitFor();
    const [job] = (await queue()).waiting;
    assert.equal(job.model, 'sample-2');
    assert.equal(job.provider, 'api');
    assert.equal(job.size, '720x1280');
    assert.equal(job.seed, null);
    await page.setViewportSize({width: 390, height: 844});
    await $('.gen [data-do=video-models]').click();
    await $('#video-api').waitFor();
    assert.ok(await $('#video-api').evaluate((el) => el.scrollWidth <= el.clientWidth + 1));
    await snapshot('mobile');
    assert.deepEqual(errors, []);
    console.log('PASS 视频模型 · 切换、配置、刷新、取消确认、排队、窄屏');
  } finally {
    await browser.close();
  }
})().catch((e) => {console.error(e); process.exitCode = 1;});
