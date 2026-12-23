// A temporary server with the queue worker disabled, never the user's canvas.
const assert = require('node:assert/strict');
const { chromium } = require('playwright');
const [port, key] = process.argv.slice(2);
assert.ok(port && port !== '8796' && key);
const url = 'http://127.0.0.1:' + port;
(async () => {
  const browser = await chromium.launch({ channel: 'chrome', headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1440, height: 920 } });
    page.setDefaultTimeout(7000);
    const errors = [], requests = [];
    page.on('pageerror', (e) => errors.push(e.message));
    page.on('request', (r) => {
      if (r.url().endsWith('/resume')) requests.push(r.method());
    });
    const $ = (selector) => page.locator(selector);
    const status = async () => (await (await page.request.get(url + '/api/status')).json()).jobs;
    const [job] = await status();
    assert.equal(job.id, key);
    const board = {
      title: '续跑测试', serial: 1, materialSerial: 1,
      materials: [{ id: 'm1', index: 1, mode: job.mode, pos: { x: 0, y: 8 }, refs: job.refs, frame: 0 }],
      shots: [{
        id: job.shotId, job: key, index: 1, materialId: 'm1', prompt: '镜头有未提交的新提示词',
        mode: job.mode, method: job.method, duration: 5, seed: 9, effects: [],
        pos: { gen: { x: 470, y: 0 }, result: { x: 1000, y: 5 } },
      }],
    };
    await page.addInitScript((board) => localStorage.setItem('frame-h3-canvas-v2', JSON.stringify(board)), board);
    await page.goto(url, { waitUntil: 'networkidle' });
    await $('.result [data-action=resume]').click();
    await $('#modal[open]').waitFor();
    assert.match(await $('#body').innerText(), /跳过\s*编码参考图、视频采样、解码原声.*解码视频 → 合成音画/s);
    if (process.env.QA_DIR) await $('#modal').screenshot({ path: process.env.QA_DIR + '/resume.png' });
    await $('#dismiss').click();
    assert.deepEqual(requests, ['GET']);
    assert.equal((await status()).length, 1);
    await $('#history').click();
    await $('.record [data-action=resume]').click();
    await $('#modal[open] .primary').click();
    await $('.record [data-action=cancel]').waitFor();
    assert.deepEqual(requests, ['GET', 'GET', 'POST']);
    const [next, old] = await status();
    assert.equal(old.state, 'failed');
    assert.equal(next.resumeFrom, key);
    assert.equal(next.prompt, old.prompt);
    assert.equal(next.seed, old.seed);
    assert.equal(next.state, 'queued');
    assert.deepEqual(next.resumeStages, ['encode', 'sample', 'audio']);
    assert.equal(await $('.result').getAttribute('data-id'), next.id);
    assert.deepEqual(errors, []);
    console.log('PASS · 续跑预览、关闭不投递、使用原参数排队、保留旧记录、镜头切换');
  } finally {
    await browser.close();
  }
})().catch((e) => { console.error(e); process.exitCode = 1; });
