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
  const lang = frame.locator('.frame-language select');
  const text = (name) => frame.getByText(name, { exact: true }).first();
  const button = (name) => frame.getByRole('button', { name, exact: true }).first();
  async function language(code) {
    await lang.selectOption(code);
    await frame.locator('html[lang="' + code + '"]').waitFor();
    await text(code === 'en' ? 'Background music' : '背景音乐').waitFor();
  }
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
    assert.equal(await lang.inputValue(), 'zh-CN');
    await text('素材库').waitFor();
    await text('主场景').waitFor();
    await button('分割片段').waitFor();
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
    const saved = await store();
    await frame.locator('.frame-title').getByText('Assets', { exact: true }).waitFor();
    await language('en');
    await text('Main scene').waitFor();
    await text('Import').waitFor();
    await button('Split element').waitFor();
    await $('#cut-top').getByText('Split view', { exact: true }).waitFor();
    await capture('oc-en');
    await language('zh-CN');
    await frame.locator('.frame-title').getByText('Assets', { exact: true }).waitFor();
    await text('导入').waitFor();
    await button('剪辑快捷键').click();
    await text('键盘快捷键').waitFor();
    await text('编辑').waitFor();
    await text('播放或暂停').waitFor();
    await capture('oc-shortcuts');
    await page.keyboard.press('Escape');
    await button('设置').click();
    await text('项目信息').waitFor();
    await text('帧率').waitFor();
    await text('背景').click();
    await text('模糊').waitFor();
    await text('轻度').waitFor();
    await language('en');
    await text('Light').waitFor();
    await language('zh-CN');
    await text('轻度').waitFor();
    await capture('oc-settings');
    await button('音效').click();
    await text('本地版未接入在线音效库。可点「背景音乐」或从素材库导入音频。').waitFor();
    await button('贴纸').click();
    await text('形状').waitFor();
    await button('特效').click();
    await text('模糊').waitFor();
    await button('文字').click();
    await text('默认文字').waitFor();
    await button('字幕').click();
    await text('自动检测').waitFor();
    await button('媒体').click();
    assert.deepEqual((await store()).project.scenes, saved.project.scenes);
    assert.deepEqual((await store()).media, saved.media);
    console.log('PASS Chinese default, language switch, shortcut help, tabs, unchanged content');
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
    await text('水平位置').waitFor();
    await language('en');
    await text('Position X').waitFor();
    await language('zh-CN');
    await text('水平位置').waitFor();
    await capture('oc-properties');
    const timecode = frame.getByTitle('点击编辑时间码');
    await timecode.click();
    await frame.locator('input[placeholder*=":"]').fill('00:00:00:12');
    await page.keyboard.press('Enter');
    await page.keyboard.press('s');
    await waitCount(5);
    await page.keyboard.press('Meta+z');
    await waitCount(4);
    await tiles.first().click();
    const handle = await frame.getByLabel('右侧裁剪手柄').first().boundingBox();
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
        .contentDocument.querySelector('[title="点击编辑时间码"]')
        ?.textContent.startsWith('00:00:01'),
    );
    await page.keyboard.press('k');
    console.log('PASS reorder, split, shortcut undo, trim, and continuous preview across a cut');
    await tiles.first().click({ button: 'right' });
    await text('在素材库中显示').waitFor();
    await frame.getByRole('menuitem', { name: /删除片段/ }).waitFor();
    await capture('oc-menu');
    await page.keyboard.press('Escape');
    const chooser = page.waitForEvent('filechooser');
    await frame.getByText('背景音乐', { exact: true }).click();
    await (await chooser).setFiles(path.join(folder, 'music.wav'));
    await until((t) => t.audio[0]?.elements.length === 1);
    await capture('oc-full');
    await language('en');
    await $('#cut-toggle').click();
    await page.reload();
    await $('#cut-expand').click();
    await frame.locator('.frame-head').waitFor();
    assert.equal((await store()).media.length, 3);
    assert.equal(await lang.inputValue(), 'en');
    await text('Saved locally').waitFor();
    await text('Export').click();
    await text('Start export').waitFor();
    await page.keyboard.press('Escape');
    await language('zh-CN');
    await frame.getByText('导出', { exact: true }).click();
    await text('画质').click();
    await text('高画质 · 推荐').waitFor();
    await text('格式').click();
    await text('MP4（H.264）兼容性更好').waitFor();
    await frame.locator('button').filter({ hasText: '开始导出' }).waitFor();
    await capture('oc-export');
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
    await text('暂未选择片段').waitFor();
    await button('文字').click();
    await button('添加到时间线').click();
    const content = frame.locator('textarea').first();
    assert.equal(await content.inputValue(), '默认文字');
    await content.fill('Export');
    await content.blur();
    await language('en');
    assert.equal(await content.inputValue(), 'Export');
    await language('zh-CN');
    assert.equal(await content.inputValue(), 'Export');
    await capture('oc-text');
    console.log('PASS user text preserved in both languages');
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
    if (await $('#cut iframe').count())
      console.error((await frame.locator('body').innerText()).slice(-560));
    throw e;
  } finally {
    await browser.close();
  }
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
