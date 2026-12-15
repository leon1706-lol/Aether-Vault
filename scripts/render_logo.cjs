// Renders the brand SVG to a transparent PNG: node scripts/render_logo.cjs <svg> <png> <size>
const fs = require("fs");
const path = require("path");
const { chromium } = require(path.join(__dirname, "..", "webui", "node_modules", "playwright"));

(async () => {
  const [svgPath, outPath, sizeArg] = process.argv.slice(2);
  const size = Number(sizeArg) || 1024;
  const svg = fs.readFileSync(svgPath, "utf8").replace(/width="\d+" height="\d+"/, `width="${size}" height="${size}"`);
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: size, height: size } });
  await page.setContent(`<body style="margin:0;background:transparent">${svg}</body>`);
  await page.screenshot({ path: outPath, omitBackground: true, clip: { x: 0, y: 0, width: size, height: size } });
  await browser.close();
})();
