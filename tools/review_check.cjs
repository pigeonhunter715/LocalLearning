const { chromium }=require('playwright'), {pathToFileURL}=require('node:url'),path=require('node:path'),assert=require('node:assert/strict');
(async()=>{
 const b=await chromium.launch({channel:'msedge',headless:true,args:['--disable-gpu','--disable-background-networking']});
 try{
  const page=await b.newPage({viewport:{width:1280,height:780}});
  const err=[]; page.on('pageerror',e=>err.push(e.message));
  await page.goto(pathToFileURL(path.resolve('reports/demo.html')).href);
  await page.waitForFunction(()=>document.querySelector('video').readyState>=1,null,{timeout:8000});
  assert.equal(await page.locator('.record').count(),12);
  await page.locator('select').selectOption('speech');
  await page.locator('input').fill('分辨率');
  assert.equal(await page.locator('.record:visible').count(),1);
  await page.locator('.record:visible').click();
  await page.waitForFunction(()=>document.querySelector('video').currentTime>=9.8);
  const t=await page.locator('video').evaluate(v=>{v.pause();return v.currentTime});
  assert.ok(t>=9.8&&t<12);
  await page.locator('input').fill('');await page.locator('select').selectOption('frames');
  assert.equal(await page.locator('.record:visible').count(),6);
  for(const width of [1200,375]){
   await page.setViewportSize({width,height:760});assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true)
  }
  assert.deepEqual(err,[]);console.log('PASS 12 segments, 6 frames, voice search, media seek',t,'mobile/desktop width');
 }finally{await b.close()}
})().catch(e=>{console.error(e);process.exit(1)})
