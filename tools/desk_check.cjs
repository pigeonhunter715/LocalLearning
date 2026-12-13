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
    await click('learnlink')
    assert.equal(await p.locator('dialog [name=mode] option').count(), 5)
    await p
      .locator('dialog input[name=url]')
      .fill('https://www.bilibili.com/video/BV1GJ411x7h7?p=2')
    await p.selectOption('dialog [name=mode]', 'inspect')
    await click('close')
    await p.goto('about:blank')
    await p.goto(process.env.DESK_TEST_URL + '/connections')
    await find('pc:key').waitFor()
    await fit()
    await screenshot('platforms')
    await click('pc:key')
    const keyField = p.locator('dialog input[name=key]')
    assert.equal(await keyField.getAttribute('type'), 'password')
    const dummy = 'local-only-test-key-123456789'
    await keyField.fill(dummy)
    await p.click('dialog #ok')
    await find('pc:clear_key').waitFor()
    assert.equal(
      await p
        .locator('body')
        .innerText()
        .then((x) => x.includes(dummy)),
      false,
    )
    await click('pc:clear_key')
    await p.click('dialog #ok')
    await find('pc:clear_key').waitFor({ state: 'detached' })
    await click('pc:login')
    await p.locator('#pc-file').setInputFiles({
      name: 'desktop.json',
      mimeType: 'application/json',
      buffer: Buffer.from(
        JSON.stringify({
          installed: {
            client_id: 'dummy.apps.googleusercontent.com',
            client_secret: 'dummy-only-do-not-send',
          },
        }),
      ),
    })
    await p.waitForFunction(
      () =>
        document.querySelector('dialog input[name=client]')?.value ===
        'dummy.apps.googleusercontent.com',
    )
    await p.click('dialog #ok')
    const auth = p.locator('dialog .auth-next a')
    await auth.waitFor()
    const target = new URL(await auth.getAttribute('href'))
    assert.equal(target.hostname, 'accounts.google.com')
    assert.equal(target.searchParams.get('code_challenge_method'), 'S256')
    assert.equal(target.searchParams.get('client_secret'), null)
    await p.click('dialog #ok')
    await click('pc:cancel')
    await find('pc:login').waitFor()
    await click('connections:bili')
    await find('pc:automatic').waitFor()
    await p.locator('.pc-head h2').getByText('哔哩哔哩').waitFor()
    assert.equal(await find('pc:automatic').getAttribute('aria-checked'), 'false')
    await click('pc:automatic')
    await p.locator('[data-do="pc:automatic"][aria-checked=true]').waitFor()
    await click('pc:enabled')
    await p.locator('[data-do="pc:enabled"][aria-checked=false]').waitFor()
    await click('pc:enabled')
    await find('pc:automatic').waitFor()
    await click('pc:login')
    assert.match(await p.inputValue('dialog [name=callback]'), /127\.0\.0\.1:\d+\/oauth\/bili$/)
    await click('close')
    await p.setViewportSize({ width: 375, height: 812 })
    await fit()
    await p.waitForSelector('#toast', { state: 'hidden' })
    await screenshot('platforms-mobile')
    await p.fill('#pc-url', 'https://www.youtube.com/watch?v=abcdefghijk')
    await click('pc:media')
    await p.locator('#pc-media .issue').waitFor()
    await fit()
    await p.setViewportSize({ width: 1280, height: 850 })
    await click('sc:add')
    await find('sc:vimeo').waitFor()
    await fit()
    await screenshot('add-platform')
    await click('sc:vimeo')
    await p.locator('[name=link]').waitFor()
    assert.equal(await p.inputValue('[name=link]'), 'https://vimeo.com/{id}')
    await click('sc:store')
    await p.fill('#pc-link-url', 'https://vimeo.com/123456?ref=example')
    await click('pc:link')
    await p.locator('#pc-link .success').waitFor()
    const [download] = await Promise.all([p.waitForEvent('download'), click('pc:export')])
    assert.equal(download.suggestedFilename(), 'Vimeo.json')
    assert.equal(
      JSON.parse(require('node:fs').readFileSync(await download.path(), 'utf8')).link,
      'https://vimeo.com/{id}',
    )
    await download.delete()
    await p.locator('[data-do^="sc:edit:"]').click()
    await p.fill('[name=name]', 'Vimeo Test')
    await p.locator('#sc-api summary').click()
    await p.fill('[name=api]', 'https://api.example.org/videos?search={q}')
    await p.fill('[name=identifier]', 'id')
    await p.fill('[name=title]', 'title')
    await click('sc:store')
    await p.locator('.pc-head h2').getByText('Vimeo Test').waitFor()
    await click('pc:automatic')
    await p.locator('[data-do="pc:automatic"][aria-checked=true]').waitFor()
    await click('pc:remove')
    await p.click('dialog #ok')
    await find('pc:key').waitFor()
    await click('connections:@learn')
    const candidates = p.locator('[name="search.max_candidates"]')
    const initial = await candidates.inputValue()
    await candidates.fill('38')
    await click('sc:save')
    await p.locator('#sc-status').getByText('两个资料库共用', { exact: false }).waitFor()
    await screenshot('learning-settings')
    await click('connections:@models')
    await p.locator('[name="models.context"]').waitFor()
    await fit()
    await screenshot('models')
    await click('connections:@learn')
    await candidates.waitFor()
    assert.equal(await candidates.inputValue(), '38')
    await click('sc:reset')
    await p.click('dialog #ok')
    await p.waitForFunction(
      (value) => document.querySelector('[name="search.max_candidates"]')?.value === value,
      initial,
    )
    await click('connections:@storage')
    await find('sc:backup').waitFor()
    await fit()
    await screenshot('storage')
    await click('sc:backup')
    await p.click('dialog #ok')
    await p.locator('#sc-backup-result').getByText('已完成备份', { exact: false }).waitFor()
    await p.setViewportSize({ width: 375, height: 812 })
    await fit()
    await click('connections:@models')
    await p.locator('[name="models.context"]').waitFor()
    await fit()
    await click('connections:@sources')
    await click('sc:add')
    await find('sc:new').waitFor()
    await fit()
    await click('sc:new')
    await p.locator('#sc-file').setInputFiles({
      name: 'example.json',
      mimeType: 'application/json',
      buffer: Buffer.from(JSON.stringify({ name: 'Demo', link: 'https://example.org/video/{id}' })),
    })
    await p.waitForFunction(() => document.querySelector('[name="name"]')?.value === 'Demo')
    await fit()
    await click('sc:store')
    await p.locator('.pc-head h2').getByText('Demo').waitFor()
    await fit()
    await p.setViewportSize({ width: 1280, height: 850 })
    await click('home')
    await click('mode:web')
    await p.locator('#clip').waitFor()
    await p.selectOption('#clip', 'smart')
    await p.selectOption('#clip', 'long-video')
    assert.equal(await p.inputValue('#clip'), 'long-video')
    assert.match(await p.locator('#clip option:checked').innerText(), /超过 [0-9.]+ 分钟/)
    await p.setViewportSize({ width: 375, height: 800 })
    await fit()
    await click('learnlink')
    await fit()
    await click('close')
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
    await click('cache')
    await p.locator('dialog').getByText('完整缓存', { exact: false }).waitFor()
    await click('close')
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
    if (process.env.DESK_LINK_CHECK === '1') {
      await click('connections')
      await click('connections:archive')
      await p.locator('.pc-head h2').getByText('Internet Archive').waitFor()
      await p.fill('#pc-url', 'https://archive.org/details/Flickr-14937607461?ref=sample')
      await click('pc:media')
      await p.getByText('学习这条视频', { exact: true }).click({ timeout: 30000 })
      assert.equal(
        await p.inputValue('dialog input[name=url]'),
        'https://archive.org/details/Flickr-14937607461',
      )
      await click('close')
      await click('home')
      await click('learnlink')
      await p.fill('dialog input[name=url]', 'https://archive.org/details/Flickr-14937607461')
      await p.fill('dialog [name=goal]', 'cloud timelapse')
      await p.selectOption('dialog [name=mode]', 'inspect')
      await p.click('dialog #ok')
      const row = p.locator('.line').filter({ hasText: '指定链接 · cloud timelapse' })
      await row.getByText('预判完成', { exact: true }).waitFor({ timeout: 35000 })
      await row.getByText('查看', { exact: true }).click()
      await p.locator('.estimate').getByText('One more cloud timelapse', { exact: false }).waitFor()
      await fit()
      await p.getByText('选择方式学习', { exact: true }).click()
      assert.equal(
        await p.inputValue('dialog input[name=url]'),
        'https://archive.org/details/Flickr-14937607461',
      )
      assert.equal(await p.inputValue('dialog [name=goal]'), 'cloud timelapse')
      await click('close')
      console.log('PASS Archive URL to queue, inspect and reuse')
    }
    assert.deepEqual(errors, [])
    console.log(
      'PASS settings center, templates, export/import, limits, backup, encrypted key UI, OAuth start/cancel, scope, conflict, citations, seeks, queue, search, mobile',
    )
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
