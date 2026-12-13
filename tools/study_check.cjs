const { chromium }=require('playwright'), {pathToFileURL}=require('node:url'),path=require('node:path'),assert=require('node:assert/strict');
(async()=>{
 const b=await chromium.launch({channel:'msedge',headless:true,args:['--disable-gpu','--disable-background-networking']})
 try{
  const p=await b.newPage({viewport:{width:1200,height:800}}),err=[];
  p.on('pageerror',e=>err.push(e.message));await p.route(/^https?:/,r=>r.abort());
  await p.goto(pathToFileURL(path.resolve('reports/demo-study-1.html')).href)
  const links=p.locator('.cite'),all=await links.count();assert.ok(all>0)
  for(const link of await links.all()){
   const h=await link.getAttribute('href');assert.equal(await p.locator(h).count(),1)
  }
  await p.locator('summary').click()
  assert.ok(await p.locator('.candidate').count()>1)
  for(const width of [375,1200]){
   await p.setViewportSize({width,height:800});assert.equal(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true)
  }
  await p.locator('summary').click()
  await p.evaluate(()=>window.scrollTo(0,0));await p.screenshot({path:'logs/study-test.png',fullPage:false})
  const seek=p.locator('a[href*="#ms=10000"]').first();await seek.click()
  await p.waitForFunction(()=>document.querySelector('video')?.currentTime>=9.99,null,{timeout:12000});
  const t=await p.locator('video').evaluate(v=>v.currentTime);assert.ok(t<11)
  assert.deepEqual(err,[]);console.log('PASS references',all,'expand candidates; two widths; review seek',t)
 }finally{await b.close()}
})().catch(e=>{console.error(e);process.exit(1)})

