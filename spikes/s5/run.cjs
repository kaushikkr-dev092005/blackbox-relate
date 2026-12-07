const { chromium } = require("playwright-core");
(async()=>{
  const b = await chromium.launch({executablePath:"C:/Program Files/Google/Chrome/Application/chrome.exe"});
  const p = await b.newPage();
  const logs=[]; p.on("console",m=>logs.push(m.type()+": "+m.text()));
  await p.goto("http://localhost:8765/index.html");
  await p.waitForFunction(()=>document.title==="done",null,{timeout:30000});
  console.log(await p.textContent("#out")); console.log(logs.join("\n"));
  console.log("browser:", b.version());
  await b.close();
})();
