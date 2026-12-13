const { chromium } = require('playwright'),
  assert = require('node:assert/strict')
;(async () => {
  const b = await chromium.launch({
    channel: 'msedge',
    headless: true,
    args: ['--disable-gpu', '--disable-background-networking'],
  })
  const p = await b.newPage({ viewport: { width: 1280, height: 850 } })
  p.setDefaultTimeout(9000)
  const errors = [],
    base = process.env.DESK_TEST_URL.split('#')[0]
  const find = (x) => p.locator('[data-do="' + x + '"]').first(),
    click = (x) => find(x).click()
  p.on('pageerror', (e) => {
    errors.push(e.message)
    console.log(e.message)
  })
  p.on('response', (r) => {
    if (r.status() >= 400) errors.push([r.url().split('#')[0], r.status()])
  })
  const screenshot = async (name) =>
    p.screenshot({ path: 'logs/desk-' + name + '.png', fullPage: false })
  const fit = async () =>
    assert.equal(await p.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true)
  try {
    assert.equal((await p.request.get(base + 'api/state?scope=mine')).status(), 403)
    assert.equal((await p.request.get(base + 'media/demo/63/play')).status(), 403)
    await p.goto(process.env.DESK_TEST_URL)
    await find('start').waitFor()
    await p.waitForLoadState('networkidle')
    await screenshot('demo')
    await fit()
    await click('platforms')
    await p.locator('dialog').getByText('Internet Archive', { exact: true }).waitFor()
    await click('close')
    await click('mode:web')
    await p.locator('#clip').waitFor()
    await p.selectOption('#clip', 'long-video')
    assert.equal(await p.inputValue('#clip'), 'long-video')
    assert.match(await p.locator('#clip option:checked').innerText(), /超过 [0-9.]+ 分钟/)
    await p.setViewportSize({ width: 375, height: 800 })
    await fit()
    await p.setViewportSize({ width: 1280, height: 850 })
    await click('mode:notes')
    await click('conflicts')
    await find('task:3').waitFor()
    await click('task:3')
    await p.getByText('来源对照', { exact: false }).first().waitFor()
    await click('back')
    await click('home')
    await click('task:4')
    await find('cite:79').waitFor()
    await click('cite:79')
    await p.locator('#s79 .selected').waitFor()
    await click('source:63:81')
    await p.locator('#r81.selected').waitFor()
    await p.waitForFunction(() => document.querySelector('video')?.currentTime >= 9.95)
    await p.selectOption('#kind', 'deep')
    assert.ok((await p.locator('[data-kind]:visible').count()) >= 8)
    await click('seek:92')
    await p.waitForFunction(() => document.querySelector('video')?.currentTime >= 19.95)
    await click('deep:63')
    await p.getByText('已完成', { exact: true }).first().waitFor({ timeout: 18000 })
    await click('library')
    await p.locator('#query').fill('三角形')
    await click('search')
    await p.getByText('匹配的证据', { exact: true }).waitFor()
    assert.ok((await p.locator('.ev').count()) > 0)
    await click('scope:mine')
    await find('scope:demo').waitFor()
    await p.getByText('从第一项学习任务开始').waitFor()
    await click('pick')
    await p.locator('dialog[open]').waitFor()
    await click('close')
    await p.setViewportSize({ width: 375, height: 800 })
    await fit()
    await click('scope:demo')
    await find('task:4').waitFor()
    await fit()
    await screenshot('mobile')
    for (const item of ['task:4', 'cards', 'library', 'source:63', 'jobs']) {
      await click(item)
      await p.waitForTimeout(250)
      await fit()
    }
    assert.deepEqual(errors, [])
    console.log('PASS auth, scope, views, conflict, citations, two video seeks, queue, search, mobile')
  } catch (err) {
    await screenshot('failure')
    console.log(errors, (await p.locator('body').innerText()).slice(0, 400))
    throw err
  } finally {
    await b.close()
  }
})().catch((e) => {
  console.error(e)
  process.exit(1)
})
