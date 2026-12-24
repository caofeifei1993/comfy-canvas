// Throwaway project with FFmpeg test patterns, never a live canvas.
const assert = require('node:assert/strict');
const { chromium } = require('playwright');
const port = process.argv[2];
assert.ok(port && port !== '8796');
const url = 'http://127.0.0.1:' + port;
const project = '0'.repeat(32), video = 'a'.repeat(32), enhanced = 'b'.repeat(32);
(async () => {
  const browser = await chromium.launch({ channel: 'chrome', headless: true });
  const page = await browser.newPage({ viewport: { width: 1500, height: 940 } });
  const $ = (s) => page.locator(s);
  const errors = [];
  const jobs = async () => (await (await page.request.get(url + '/api/status')).json()).jobs;
  const snap = async (name, el) => {
    if (process.env.QA_DIR) await el.screenshot({ path: process.env.QA_DIR + '/' + name + '.png' });
  };
  page.on('pageerror', (e) => errors.push(e.message));
  page.setDefaultTimeout(7000);
  try {
    await page.goto(url + '/?project=' + project, { waitUntil: 'networkidle' });
    await $('.result video').waitFor();
    await $('.upscale video').waitFor();
    await $('.result [data-action=trash]').click();
    await $('#confirm-trash').waitFor();
    await snap('trash-confirm', $('#modal'));
    await $('#confirm-trash .action').click();
    assert.equal((await jobs()).length, 2);
    await $('#history').click();
    await snap('history', $('#drawer'));
    await $('#job-' + video + ' [data-action=trash]').click();
    await $('#confirm-trash .primary').click();
    await $('#modal').waitFor({ state: 'hidden' });
    await $('.result').waitFor({ state: 'detached' });
    assert.equal(await $('#records .record').count(), 1);
    assert.equal((await jobs())[0].id, enhanced);
    assert.equal((await page.request.get(url + '/p/' + project + '/video/' + video + '.mp4')).status(), 404);
    await $('#trash-toggle').click();
    await $('[data-restore]').waitFor();
    await snap('trash', $('#drawer'));
    await page.reload({ waitUntil: 'networkidle' });
    assert.equal(await $('.result').count(), 0);
    await $('.upscale video').waitFor();
    await $('img[alt="上一幕取帧"]').waitFor();
    assert.equal(await $('.gen [data-do=generate]').last().isDisabled(), false);
    await $('#history').click();
    await $('#trash-toggle').click();
    await $('[data-restore]').click();
    await $('.result video').waitFor();
    assert.equal((await jobs()).length, 2);
    await $('#closeDrawer').click();
    await $('.upscale [data-action=trash]').click();
    await $('#confirm-trash .primary').click();
    await $('.upscale video').waitFor({ state: 'detached' });
    assert.ok(await $('.result video').isVisible());
    await page.setViewportSize({ width: 390, height: 850 });
    await $('#history').click();
    await snap('history-mobile', $('#drawer'));
    await $('#trash-toggle').click();
    await $('[data-purge]').click();
    await $('#confirm-trash .primary').click();
    await $('#trash-list .empty').waitFor();
    await $('#trash-toggle').click();
    assert.equal(await $('#records .record').count(), 1);
    assert.equal((await jobs())[0].id, video);
    assert.deepEqual(errors, []);
    console.log('PASS 视频回收站 · 从节点和生成记录删除、取消、保留取帧和独立超分、刷新恢复、移动端永久删除');
  } catch (error) {
    console.error(await $('#modal').innerText().catch(() => 'dialog closed'), await $('#toast').textContent());
    await snap('trash-error', page.locator('body'));
    throw error;
  } finally {
    await browser.close();
  }
})().catch((e) => { console.error(e); process.exitCode = 1; });
