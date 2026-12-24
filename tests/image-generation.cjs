// Temporary workspace, loopback API fixture, and no real models or keys.
const assert = require('node:assert/strict');
const { chromium } = require('playwright');
const [port, endpoint] = process.argv.slice(2);
assert.ok(port && port !== '8796');
assert.match(endpoint, /^http:\/\/127\.0\.0\.1:\d+\/v1$/);
const url = 'http://127.0.0.1:' + port;
const project = '0'.repeat(32);
(async () => {
  const browser = await chromium.launch({ channel: 'chrome', headless: true });
  const page = await browser.newPage({ viewport: { width: 1460, height: 910 } });
  const errors = [], requests = [];
  const $ = (s) => page.locator(s);
  page.on('pageerror', (err) => errors.push(err.message));
  await page.route('**/*', (route) => {
    const req = route.request();
    const dest = new URL(req.url());
    if (dest.origin !== url || (req.method() === 'POST' && /\/(models|jobs)$/.test(dest.pathname))) {
      errors.push(dest.pathname);
      return route.abort();
    }
    if (req.method() === 'POST' && dest.pathname.endsWith('/api/images')) requests.push(req.postDataJSON());
    return route.continue();
  });
  const snap = async (name) => {
    if (process.env.QA_DIR) await page.screenshot({ path: process.env.QA_DIR + '/' + name + '.png' });
  };
  const token = 'fake-browser-value';
  page.setDefaultTimeout(8000);
  try {
    await page.goto(url + '/?project=' + project, { waitUntil: 'networkidle' });
    await snap('board');
    await $('#image-new').click();
    await $('#image-form').waitFor();
    const submit = $('#image-form [type=submit]');
    assert.equal(await $('[name=checkpoint]').inputValue(), 'ckpt:sdxl.safetensors');
    await $('[name=checkpoint]').selectOption('zimage');
    assert.equal(await submit.isEnabled(), false);
    await snap('local');
    await $('[name=checkpoint]').selectOption('ckpt:sdxl.safetensors');
    assert.equal(await submit.isEnabled(), true);
    await $('[name=checkpoint]').selectOption('zimage');
    await $('[data-download]').click();
    await $('#setup [data-confirm]').waitFor();
    assert.match(await $('#setup').innerText(), /qwen_3_4b/);
    await $('#dismiss').click();
    await $('#image-new').click();
    await $('[data-provider=api]').click();
    await $('[name=prompt]').fill('清晨的山间湖泊，薄雾与松林');
    await snap('api');
    await $('[name=baseURL]').fill(endpoint);
    await $('[name=model]').fill('local-test');
    await $('[name=token]').fill(token);
    await $('[data-config=save]').click();
    await $('#image-form [type=submit]:enabled').waitFor();
    assert.equal(await $('[name=token]').inputValue(), '');
    assert.equal(requests.length, 0);
    await submit.click();
    const image = $('#records .sr-image');
    await image.waitFor();
    assert.match(await image.getAttribute('src'), /\/images\/[a-f0-9]{32}\.png/);
    assert.doesNotMatch(await $('#records').innerText(), /undefined|NaN/);
    assert.equal(requests.length, 1);
    assert.ok(!JSON.stringify(requests).includes(token));
    assert.ok(!await page.evaluate((k) => JSON.stringify([localStorage, sessionStorage]).includes(k), token));
    await snap('history');
    await $('[data-action=image-use]').click();
    await $('#body .choice').filter({ hasText: '连接 镜头' }).first().click();
    await $('.ref .preview img').waitFor();
    assert.equal(await $('.result').count(), 0);
    await $('#history').click();
    await $('[data-action=image-reuse]').click();
    await $('#image-form').waitFor();
    assert.equal(await $('[name=prompt]').inputValue(), requests[0].prompt);
    assert.equal(await $('[name=token]').inputValue(), '');
    await $('#dismiss').click();
    await $('#history').click();
    await $('[data-action=image-use]').click();
    await $('#body .choice').filter({ hasText: '放到画布' }).click();
    await $('.ref').nth(1).waitFor();
    await $('#history').click();
    await $('[data-action=trash]').click();
    await $('#confirm-trash .primary').click();
    await $('#modal').waitFor({ state: 'hidden' });
    await $('#trash-toggle').click();
    await $('[data-restore]').click();
    await image.waitFor();
    await $('#closeDrawer').click();
    await page.setViewportSize({ width: 390, height: 844 });
    await $('#image-tool').click();
    await $('[data-provider=api]').click();
    await $('.img-api summary').click();
    await snap('mobile');
    assert.ok(await $('#modal').evaluate((el) => el.scrollWidth <= el.clientWidth));
    assert.equal(requests.length, 1);
    assert.deepEqual(errors, []);
    console.log('PASS local selection, download confirmation, API settings, queue, images, material wiring, trash and mobile');
  } catch (e) {
    await snap('failure');
    console.error(errors, (await $('body').innerText()).slice(-500));
    throw e;
  } finally {
    await browser.close();
  }
})().catch((error) => { console.error(error); process.exitCode = 1; });
