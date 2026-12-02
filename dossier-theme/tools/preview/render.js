// Renders mock.html (Steam Game Mode stand-in + the real Dossier CSS) to ../../docs/preview.png.
// node tools/preview/render.js   (needs Playwright with Chromium)
const path = require("path");
const { chromium } = require("playwright");
(async () => {
  const root = path.resolve(__dirname, "../../Dossier");
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1280, height: 720 }, deviceScaleFactor: 2 });
  await page.route("**/themes_custom/Dossier/**", (route) => {
    const rel = decodeURIComponent(new URL(route.request().url()).pathname).replace(/^.*\/themes_custom\/Dossier\//, "");
    route.fulfill({ path: path.join(root, rel) });
  });
  await page.goto("file://" + path.join(__dirname, process.argv[2] || "mock.html"));
  await page.evaluate(() => document.fonts.ready);
  await page.waitForTimeout(300);
  await page.screenshot({ path: process.argv[3] || path.resolve(__dirname, "../../docs/preview.png") });
  await browser.close();
})();
