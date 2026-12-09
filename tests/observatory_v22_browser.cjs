/* Optional end-to-end acceptance: playwright + Chromium; no provider or model calls. */
const {chromium} = require('playwright');
const assert = require('node:assert/strict');
const {spawn} = require('node:child_process');
const {resolve} = require('node:path');
const base = 'http://127.0.0.1:18472';
const server = spawn(process.env.PYTHON || 'python3', [
  '-m', 'http.server', '18472', '--bind', '127.0.0.1', '--directory', resolve(__dirname, '../docs')
], {stdio:'ignore'});

async function available() {
  for (let i=0;i<40;i++) {
    try { if ((await fetch(base)).ok) return; } catch {}
    await new Promise(r=>setTimeout(r,100));
  }
  throw new Error('Local browser test server did not start');
}

(async () => {
  await available();
  const browser = await chromium.launch({
    executablePath: process.env.CHROMIUM_PATH || undefined, args:['--no-sandbox']
  });
  try {
    for (const width of [320,390,1440]) {
      const page = await browser.newPage({viewport:{width,height:900},reducedMotion:'reduce'});
      const errors = [];
      page.on('pageerror', error => errors.push(error.message));
      page.on('console', msg => { if (msg.type()==='error') errors.push(msg.text()); });
      page.on('response', r => { if (r.status()>=400) errors.push(`${r.status()} ${r.url()}`); });
      // Preserve offline reproducibility; only the pre-existing remote font origin is isolated.
      await page.route('https://fonts.googleapis.com/**', r=>r.fulfill({contentType:'text/css', body:''}));
      await page.route('https://fonts.gstatic.com/**', r=>r.fulfill({body:''}));
      for (const [path, verify] of [
        ['/', async () => {
          await page.locator('#v22-observatory-kpis').scrollIntoViewIfNeeded();
          await page.locator('.v22-kpis').first().waitFor();
          await page.getByRole('button',{name:'Group by ReleaseUnit'}).click();
          await page.locator('#catalog-release-grouping button[aria-pressed=true]').first().waitFor();
          await page.getByRole('button',{name:'Show All Releases'}).click();
          await page.locator('#compare-trigger').click();
          await page.locator('dialog#arena-compare-modal[open]').waitFor();
          await page.keyboard.press('Escape');
        }],
        ['/timeline.html', async () => {
          const events=page.locator('.timeline-event:visible');
          const displayed=await events.count();
          const group=page.getByRole('button',{name:'Group by ReleaseUnit'});
          await group.click();
          await page.locator('#timeline-release-grouping button:first-child[aria-pressed=true]').waitFor();
          assert.ok(await events.count()<displayed);
          await page.getByRole('button',{name:'Show All Releases'}).click();
          assert.equal(await events.count(),displayed);
        }],
        ['/observatory/index.html', async () => {
          await page.locator('.v22-chart svg').first().waitFor();
          assert.equal(await page.locator('.v22-chart svg').count(),3);
        }],
        ['/observatory/landscape.html', async () => {
          await page.locator('.v22-star-chart svg').waitFor();
          await page.locator('.v22-star-picker > summary').click();
          await page.locator('.v22-star-list button').first().click();
          await page.locator('dialog[open]').waitFor();
          await page.keyboard.press('Escape');
          assert.equal(await page.locator('dialog[open]').count(),0);
        }],
        ['/observatory/radar.html', async () => {
          await page.locator('#maturity-chart svg').waitFor();
          await page.locator('#watch-list button').first().click();
          await page.locator('#trajectory-chart svg').waitFor();
        }],
        ['/observatory/topics.html', async () => {
          await page.locator('[data-brief-id]').first().waitFor();
          assert.equal(await page.locator('[data-brief-id]').count(),2);
          assert.equal(await page.locator('#observatory-briefs svg').count(),5);
        }],
        ['/observatory/corpus.html', async () => {
          const query=page.getByRole('searchbox',{name:'Search source corpus'});
          await query.fill('DeepSeek');
          assert.ok(await page.locator('.v22-corpus-list li').count()>0);
          await query.fill('');
          await page.getByLabel('With verified quotes only').check();
          assert.ok(await page.locator('.v22-corpus-list details').count()>0);
          await page.locator('.v22-corpus-list summary').first().click();
          await page.getByRole('link',{name:'Check the source'}).first().waitFor();
        }],
      ]) {
        await page.goto(base+path);
        await verify();
        assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true,`Overflow ${width} ${path}`);
        if (path.includes('/observatory/')) assert.equal(await page.getByRole('navigation',{name:'Observatory views'}).getByRole('link').count(),5);
      }
      assert.deepEqual(errors,[]);
      console.log(`${width}px · 7 routes · chart SVGs + key interactions · zero local HTTP/JS errors or overflow`);
      await page.close();
    }
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode=1; }).finally(()=>server.kill());
