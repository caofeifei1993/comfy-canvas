const assert = require('node:assert/strict');
const { chromium } = require('playwright');
const path = require('node:path');
const [, , port, folder] = process.argv;
const origin = 'http://127.0.0.1:' + port,
  project = '0'.repeat(32);
assert.ok(port && port !== '8796');
(async () => {
  const browser = await chromium.launch({
    channel: 'chrome',
    headless: true,
    args: ['--enable-unsafe-swiftshader'],
  });
  const page = await browser.newPage({ viewport: { width: 1440, height: 910 }, acceptDownloads: true });
  const $ = (s) => page.locator(s);
  const errors = [];
  const store = async () => (await page.request.get(origin + '/p/' + project + '/api/opencut')).json();
  const tracks = async () => (await store()).project?.scenes[0].tracks;
  const frame = page.frameLocator('#cut iframe');
  async function until(check) {
    for (let i = 0; i < 100; i++) {
      if (check(await tracks())) return;
      await new Promise((resolve) => setTimeout(resolve, 120));
    }
    throw Error('OpenCut did not persist expected tracks');
  }
  const waitCount = (count) => until((t) => t?.main.elements.length === count);
  const capture = async (name) => {
    if (process.env.QA_DIR) await page.screenshot({ path: path.join(process.env.QA_DIR, name + '.png') });
  };
  page.setDefaultTimeout(8000);
  page.on('pageerror', (e) => errors.push(e.stack));
  page.on('console', (c) => {
    if (c.type() === 'error') console.error(c.text().slice(0, 200));
  });
  await page.route('**/*', (route) => {
    const req = route.request(),
      url = req.url();
    if (
      !url.startsWith(origin + '/') ||
      (req.method() === 'POST' && !/\/api\/(opencut|projects)/.test(url))
    ) {
      errors.push(url);
      return route.abort();
    }
    return route.continue();
  });
  try {
    await page.goto(origin);
    await $('.upscale .cut-source').waitFor();
    await $('#fit').click();
    await capture('oc-closed');
    const player = $('.result video').first();
    await player.dragTo($('#cut-top'));
    await waitCount(1);
    assert.equal((await store()).media[0].source, 'video/' + 'a'.repeat(32) + '.mp4');
    await frame.locator('.frame-head').waitFor();
    await capture('oc-split');
    await $('#cut-toggle').click();
    await $('.upscale .cut-source').dragTo($('#cut'));
    await waitCount(2);
    assert.equal((await store()).media[1].source, 'enhanced/' + 'b'.repeat(32) + '.mp4');
    await $('#cut-toggle').click();
    await $('#marquee').click();
    await $('.gen').nth(0).click();
    await $('.gen').nth(1).click();
    await $('#cut-selection').click();
    await waitCount(4);
    const clips = (await tracks()).main.elements;
    assert.deepEqual(
      clips.map((c) => c.mediaId),
      [clips[0].mediaId, clips[1].mediaId, clips[1].mediaId, clips[0].mediaId],
    );
    assert.deepEqual(
      clips.map((c) => c.startTime),
      [0, 120000, 240000, 360000],
    );
    assert.equal((await store()).media.length, 2);
    await $('#cut-expand').click();
    await frame.getByRole('button', { name: '撤销剪辑' }).click();
    await waitCount(2);
    await frame.getByRole('button', { name: '重做剪辑' }).click();
    await waitCount(4);
    // Real Classic controls, including its own command stack and keyboard shortcuts.
    const tiles = frame.locator('button.absolute.inset-0.flex-col');
    await tiles.first().click();
    await frame.getByRole('button', { name: '片段后移' }).click();
    await until((t) => t.main.elements.find((e) => e.id === clips[0].id)?.startTime === 120000);
    await frame.getByRole('button', { name: '片段前移' }).click();
    await until((t) => t.main.elements.find((e) => e.id === clips[0].id)?.startTime === 0);
    const timecode = frame.getByTitle('Click to edit time');
    await timecode.click();
    await frame.locator('input[placeholder*=":"]').fill('00:00:00:12');
    await page.keyboard.press('Enter');
    await page.keyboard.press('s');
    await waitCount(5);
    await page.keyboard.press('Meta+z');
    await waitCount(4);
    await tiles.first().click();
    const handle = await frame.getByLabel('Right resize handle').first().boundingBox();
    await page.mouse.move(handle.x + 3, handle.y + 14);
    await page.mouse.down();
    await page.mouse.move(handle.x - 70, handle.y + 14, { steps: 10 });
    await page.mouse.up();
    await until((t) => t.main.elements.some((e) => e.duration < 120000));
    await frame.getByRole('button', { name: '撤销剪辑' }).click();
    await until((t) => t.main.elements.every((e) => e.duration === 120000));
    await page.keyboard.press('Home');
    await page.keyboard.press('k');
    await page.waitForFunction(() =>
      document
        .querySelector('#cut iframe')
        .contentDocument.querySelector('[title="Click to edit time"]')
        ?.textContent.startsWith('00:00:01'),
    );
    await page.keyboard.press('k');
    console.log('PASS reorder, split, shortcut undo, trim, and continuous preview across a cut');
    const chooser = page.waitForEvent('filechooser');
    await frame.getByText('背景音乐', { exact: true }).click();
    await (await chooser).setFiles(path.join(folder, 'music.wav'));
    await until((t) => t.audio[0]?.elements.length === 1);
    await capture('oc-full');
    await $('#cut-toggle').click();
    await page.reload();
    await $('#cut-expand').click();
    await frame.locator('.frame-head').waitFor();
    assert.equal((await store()).media.length, 3);
    await frame.getByText('导出', { exact: true }).click();
    const result = page.waitForEvent('download', { timeout: 30000 });
    await frame.getByText('开始导出', { exact: true }).click();
    const download = await result;
    await download.saveAs(path.join(folder, 'film.mp4'));
    await $('#cut-toggle').click();
    await $('#rename').click();
    await $('#project-form input').fill('测试影片');
    await $('#project-form .primary').click();
    await $('#modal').waitFor({ state: 'hidden' });
    assert.equal((await store()).project.metadata.name, '测试影片');
    await $('#projects').click();
    await $('[data-project-action=copy]').first().click();
    await $('#project-form .primary').click();
    await page.waitForURL((url) => url.searchParams.get('project') !== project);
    await $('#cut-expand').click();
    await frame.locator('.frame-head').waitFor();
    const copiedId = new URL(page.url()).searchParams.get('project');
    const copy = await (await page.request.get(origin + '/p/' + copiedId + '/api/opencut')).json();
    assert.equal(copy.project.metadata.id, copiedId);
    assert.equal(copy.media.length, 3);
    assert.deepEqual(copy.project.scenes[0].tracks, await tracks());
    await $('#cut-toggle').click();
    await $('#projects').click();
    await $('[data-create]').click();
    await $('#project-form input').fill('空白工程');
    await $('#project-form .primary').click();
    await page.waitForURL((url) => url.searchParams.get('project') !== copiedId);
    await $('#cut-expand').click();
    await frame.locator('.frame-head').waitFor();
    const emptyId = new URL(page.url()).searchParams.get('project');
    const empty = await (await page.request.get(origin + '/p/' + emptyId + '/api/opencut')).json();
    assert.deepEqual(empty.media, []);
    assert.equal(empty.project.scenes[0].tracks.main.elements.length, 0);
    assert.equal((await tracks()).main.elements.length, 4);
    console.log('PASS rename, full project copy and fresh project isolation');
    assert.deepEqual(errors, []);
    console.log('PASS Classic drag, group append, media reuse, undo/redo, music, reload, download');
  } catch (e) {
    await capture('oc-error');
    console.error(
      errors,
      (await store()).media?.map((m) => m.name),
      (await page.locator('body').innerText()).slice(-320),
    );
    if (await $('#cut iframe').count()) console.error((await frame.locator('body').innerText()).slice(-560));
    throw e;
  } finally {
    await browser.close();
  }
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
